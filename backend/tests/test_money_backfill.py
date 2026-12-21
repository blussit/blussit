"""Stage 3 — the admin-run BACKFILL of the money history (docs/MONEY_SINGLE_SOURCE.md §4 stage 3, app/services/money_backfill_service.py).

  * a dry run (and a preview) write nothing and save no place;
  * a run opens every older booking with ONE `opening` line (amount 0) holding the numbers it already has → `reduce(events)` equals the
    booking's own money, for modern and legacy shapes; a second run changes nothing; a stop mid-way resumes where it stopped;
  * it works whether or not Money History (the switch) is on, never writes a number, never touches a wallet;
  * the script refuses a remote database without `--allow-remote`; boot / deploy never import it; only an admin can call the routes."""
import copy
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from bson import ObjectId

from app.core.config import settings
from app.services import money_backfill_service as mb
from app.services import money_events as me
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.test_captain_due_refresh import _cash_job, _stale_job
from tests.test_money_agreement import _leave_no_adjustment_rows_behind, _leave_no_bookings_behind, _no_staff_throttle  # noqa: F401

pytestmark = pytest.mark.asyncio

PAYROLL = "/api/v1/payroll/money"
BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
async def _tidy(db):
    yield
    await db.booking_adjustments.delete_many({"ledger_event": True})
    await db.settings.delete_many({"key": {"$in": [mb.STATE_KEY, me.SETTING_KEY]}})  # the switch too: it must not stay on for the next test
    await db.settings_history.delete_many({"key": me.SETTING_KEY})
    me.clear_flag_cache(db)


async def _events(db, bid):
    return await db.booking_adjustments.find({"booking_id": bid, "ledger_event": True}).sort("seq", 1).to_list(length=None)


async def _clone(db, bid: str, **over) -> str:
    """A second booking in the same center: the same money shape, its own slot / visit / number (the unique indexes allow it)."""
    d = copy.deepcopy(await db.bookings.find_one({"_id": ObjectId(bid)}))
    d.pop("_id")
    for k in ("holds_seat", "seat_key"):
        d.pop(k, None)
    d.update({"booking_number": f"CLN-{uuid.uuid4().hex[:8]}", "booking_group_id": uuid.uuid4().hex, "scheduled_slot": over.pop("scheduled_slot", "07:00-09:00"), **over})
    return str((await db.bookings.insert_one(d)).inserted_id)


# ------------------------------------------------------------------ dry run / preview write nothing


async def test_preview_and_a_dry_run_write_nothing_and_save_no_place(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _ = await _stale_job(db, s, admin)
    svc = mb.MoneyBackfillService(db)

    pre = await svc.preview(center_id=s["center_id"])
    assert pre["to_open"] >= 1 and pre["bookings"] >= 1 and any(r["booking_id"] == bid for r in pre["samples"])
    dry = await svc.run({"id": admin["id"], "role": "admin"}, center_id=s["center_id"], apply=False)
    assert dry["dry_run"] and dry["slice"]["opened"] >= 1 and dry["done"]
    assert await _events(db, bid) == []
    assert await svc.state() == {}  # a dry run saves no place


# ------------------------------------------------------------------ apply: one opening per booking, at its stored numbers


async def test_apply_opens_each_booking_once_at_its_own_numbers_and_a_second_run_changes_nothing(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _stale_job(db, s, admin)  # the ₹1,809 / ₹1,800 shape: the backfill must NOT fix it, only record it
    before = await fb.doc(db, bid)
    svc = mb.MoneyBackfillService(db)
    assert not await me.enabled(db)  # works with Money History off

    res = await svc.run({"id": admin["id"], "role": "admin"}, center_id=s["center_id"])
    assert res["slice"]["opened"] >= 1 and res["slice"]["errors"] == 0 and res["done"]
    ev = await _events(db, bid)
    assert [e["kind"] for e in ev] == ["opening"] and ev[0]["amount_paise"] == 0 and ev[0]["detail"]["at"] == "backfill"
    assert ev[0]["key"] == f"ev:{bid}:{ev[0]['seq']}" and ev[0]["intent"] == "backfill"
    assert me.parity(await fb.doc(db, bid), ev) == []  # the history adds up to the booking's own money
    after = await fb.doc(db, bid)
    # NOT A SINGLE NUMBER MOVED (the stale cash is still stale: fixing it is an admin's approval, never the backfill's)
    for k in ("total_amount", "amount_paid", "paid_cash", "paid_online", "amount_due", "captain_cash_collected", "payment_status", "money_rev"):
        assert after.get(k) == before.get(k), k
    assert after["captain_cash_collected"] == pytest.approx(bill)

    again = await svc.run({"id": admin["id"], "role": "admin"}, center_id=s["center_id"], restart=True)
    assert again["slice"]["opened"] == 0 and again["slice"]["skipped"] >= 1
    assert len(await _events(db, bid)) == 1


async def test_a_booking_already_opened_by_a_live_money_change_is_skipped(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _ = await _cash_job(db, s)
    svc = mb.MoneyBackfillService(db)
    await me.set_enabled(db, True, None)
    me.clear_flag_cache(db)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"tip_amount": 0}})
    # a live write opens it (the switch is on): the backfill then finds a history and leaves it alone
    doc = await fb.doc(db, bid)
    async def _live(s_):
        await me.record_change(db, s_, None, doc, "test")
    from app.services.customer_wallet_service import in_transaction

    await in_transaction(db, _live)
    n = len(await _events(db, bid))
    assert n >= 1
    res = await svc.open_booking(bid, actor={"id": admin["id"], "role": "admin"})
    assert res == "skipped" and len(await _events(db, bid)) == n


# ------------------------------------------------------------------ resumable


async def test_a_stop_mid_way_resumes_where_it_stopped(db, cleanup):
    s = await fb.rig(db)
    admin = await h.admin(db)
    first, _ = await _cash_job(db, s)
    ids = [first, await _clone(db, first), await _clone(db, first, scheduled_slot="09:00-12:00")]
    cleanup.append(("bookings", {"_id": {"$in": [ObjectId(i) for i in ids[1:]]}}))
    svc = mb.MoneyBackfillService(db)
    me_actor = {"id": admin["id"], "role": "admin"}

    one = await svc.run(me_actor, limit=1, center_id=s["center_id"])
    assert one["slice"]["scanned"] == 1 and not one["done"] and one["state"]["cursor"]
    saved = await svc.state()
    assert saved["cursor"] == one["state"]["cursor"] and saved["opened"] == 1
    # "stop" here, later run again: continues after the saved place instead of starting over
    seen = {one["state"]["cursor"]}
    total_opened = one["slice"]["opened"]
    for _ in range(10):
        nxt = await svc.run(me_actor, limit=1, center_id=s["center_id"])
        assert nxt["state"]["cursor"] not in seen or nxt["done"]
        seen.add(nxt["state"]["cursor"])
        total_opened += nxt["slice"]["opened"]
        if nxt["done"]:
            break
    assert nxt["done"] and total_opened >= 3
    for i in ids:
        assert len(await _events(db, i)) == 1, i
    status = await svc.status()
    assert status["state"]["done"] and status["state"]["opened"] >= 3


# ------------------------------------------------------------------ legacy shapes open at their stored numbers, then reduce == derive


async def test_legacy_shapes_open_at_stored_numbers(db, cleanup):
    center = str(ObjectId())
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    def raw(**kw):
        return {"service_center_id": center, "customer_id": str(ObjectId()), "booking_number": f"LEG-{uuid.uuid4().hex[:8]}", "status": "completed", "is_deleted": False,
                "scheduled_date": now, "scheduled_slot": "09:00-12:00", "created_at": now, **kw}

    shapes = {
        "pre_wallet_cash": raw(total_amount=500.0, payment_method="cash", payment_status="paid", amount_paid=500.0, captain_cash_collected=500.0, captain_id="c1"),
        "online_only": raw(total_amount=800.0, payment_method="online", payment_status="paid", amount_paid=800.0, paid_online=800.0, paid_cash=0.0),
        "manager_done": raw(total_amount=300.0, payment_method="cash", payment_status="paid", amount_paid=300.0, completed_by_role="manager", captain_earning=0.0),
        "plan_covered": raw(total_amount=0.0, payment_method="cash", payment_status="paid", subscription_id=str(ObjectId()), discount_amount=400.0),
        "tip_legacy": raw(total_amount=500.0, tip_amount=50.0, payment_method="cash", payment_status="paid", amount_paid=550.0),
        "partial": raw(total_amount=700.0, payment_method="cash", payment_status="partially_paid", amount_paid=200.0, paid_cash=200.0, status="pending"),
        "cancelled_prepaid": raw(total_amount=600.0, status="cancelled", payment_method="online", payment_status="refund_due", amount_paid=600.0, paid_online=600.0, refund_due_amount=600.0),
    }
    ids = {}
    for name, d in shapes.items():
        ids[name] = str((await db.bookings.insert_one(d)).inserted_id)
    cleanup.append(("bookings", {"service_center_id": center}))
    svc = mb.MoneyBackfillService(db)
    res = await svc.run({"id": "a", "role": "admin"}, center_id=center)
    assert res["slice"]["opened"] == len(shapes) and res["slice"]["errors"] == 0
    for name, bid in ids.items():
        doc = await db.bookings.find_one({"_id": ObjectId(bid)})
        ev = await _events(db, bid)
        assert len(ev) == 1 and ev[0]["kind"] == "opening", name
        assert me.parity(doc, ev) == [], name  # reduce(events) == the booking's own money


# ------------------------------------------------------------------ safety: the script, boot, the routes


async def test_the_script_refuses_a_remote_database_without_allow_remote(monkeypatch):
    from app.scripts import backfill_money_events as script

    monkeypatch.setattr(type(settings), "mongo_is_local", property(lambda self: False))
    with pytest.raises(SystemExit) as exc:
        await script.main(True, False, 500, None, False, None, 0.0)
    assert "not on this machine" in str(exc.value)


def test_boot_and_deploy_never_import_the_backfill():
    for rel in ("app/main.py", "app/seed.py", "app/core/database.py"):
        src = (BACKEND / rel).read_text()
        assert "money_backfill" not in src and "backfill_money_events" not in src, rel
    boot_dir = BACKEND / "app" / "core"
    assert not [p for p in boot_dir.glob("*.py") if "money_backfill" in p.read_text()]


async def test_the_backfill_routes_are_admin_only(db, cleanup):
    from tests.test_money_check import _supervisor

    s = await fb.rig(db)
    admin = await h.admin(db)
    _, sup = await _supervisor(db, cleanup, {"finance": {"view": True, "edit": True}})
    body = {"center_id": s["center_id"]}
    async with h.client() as c:
        for who in (s["mgr"]["h"], s["cap"]["h"], s["cu"]["h"], sup):
            assert (await c.post(f"{PAYROLL}/backfill/preview", json=body, headers=who)).status_code == 403
            assert (await c.post(f"{PAYROLL}/backfill/run", json=body, headers=who)).status_code == 403
            assert (await c.get(f"{PAYROLL}/backfill/status", headers=who)).status_code == 403
        assert (await c.post(f"{PAYROLL}/backfill/preview", json=body)).status_code in (401, 403)
        assert (await c.post(f"{PAYROLL}/backfill/run", json={"limit": 9999}, headers=admin["h"])).status_code == 422  # bounded slices
        assert (await c.post(f"{PAYROLL}/backfill/run", json={"center_id": "not-an-id"}, headers=admin["h"])).status_code == 422
        pre = await c.post(f"{PAYROLL}/backfill/preview", json=body, headers=admin["h"])
        assert pre.status_code == 200 and pre.json()["data"]["bookings"] >= 0
        run = await c.post(f"{PAYROLL}/backfill/run", json={**body, "limit": 50}, headers=admin["h"])
        assert run.status_code == 200, run.text
        assert (await c.get(f"{PAYROLL}/backfill/status", headers=admin["h"])).status_code == 200
    entry = await db.audit_logs.find_one({"action": "MONEY_BACKFILL_RUN", "actor_id": admin["id"]})
    assert entry and entry["actor_role"] == "admin" and "scanned" in entry["details"]  # the admin who ran it is named
