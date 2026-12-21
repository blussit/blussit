"""Stage 2 — the money EVENT LOG written alongside the old fields (docs/MONEY_SINGLE_SOURCE.md §6, app/services/money_events.py).

  * switch OFF (the default): nothing extra is written, nothing reads events;
  * switch ON: after EVERY step of the seeded cross-screen scenarios `reduce(events)` equals the booking's own money;
  * a legacy booking is opened lazily at its stored numbers (no history invented); a new booking starts at zero;
  * the event insert shares the money transaction (crash ⇒ whole change rolls back), replays write nothing, parallel writes
    keep `seq` unique, events never trip the staff price-change throttle nor show in the adjustment history;
  * boot / deploy never write events; only an admin can flip the switch."""
import asyncio
from copy import deepcopy

import pytest
from bson import ObjectId

from app.schemas.booking_adjust_schema import BookingDiscountRequest
from app.services import booking_money as bm
from app.services import money_events as me
from app.services.booking_adjust_service import BookingAdjustService
from app.services.booking_admin_edit_service import BookingAdminEditService
from app.services.money_service import MoneyService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests import test_money_agreement as agree
# the agreement file's autouse housekeeping (staff throttle off, no rows / bookings / users left behind) applies here too
from tests.test_money_agreement import _leave_no_adjustment_rows_behind, _leave_no_bookings_behind, _no_staff_throttle  # noqa: F401

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def ledger_on(db):
    await me.set_enabled(db, True, None)
    yield
    await me.set_enabled(db, False, None)
    await db.settings.delete_many({"key": me.SETTING_KEY})
    await db.settings_history.delete_many({"key": me.SETTING_KEY})
    me.clear_flag_cache(db)


async def _ledger_rows(db, **extra) -> list[dict]:
    return await db.booking_adjustments.find({"ledger_event": True, **extra}).to_list(length=None)


def _legacy(**kw) -> dict:
    return {"_id": ObjectId(), "booking_number": "LEG-1", "status": "completed", "is_deleted": False, "service_center_id": "c1",
            "customer_id": "u1", **kw}


# ------------------------------------------------------------------------------------------------------------------------
# the switch
# ------------------------------------------------------------------------------------------------------------------------


async def test_with_the_switch_off_nothing_is_written(db):
    assert await me.enabled(db) is False
    ctx = await agree.run_scenario(db, 11, steps=30)
    assert ctx.log
    assert await _ledger_rows(db) == []
    # …and the helper itself is a no-op while off
    doc = _legacy(total_amount=100.0)
    assert await me.record_change(db, None, {}, doc, "t") == []


async def test_the_switch_defaults_off_and_remembers_what_the_admin_chose(db, ledger_on):
    assert await me.enabled(db) is True
    await me.set_enabled(db, False, None)
    assert await me.enabled(db) is False
    await me.set_enabled(db, True, None)
    assert await me.enabled(db) is True


# ------------------------------------------------------------------------------------------------------------------------
# reduce(events) == the booking, after EVERY step of the real money flows
# ------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", agree.SEEDS)
async def test_reduce_of_the_events_equals_the_booking_after_every_step(db, ledger_on, seed, monkeypatch):
    original = agree.audit

    async def audit_plus(ctx):
        out = list(await original(ctx))
        for d in await ctx.docs():
            events = await me.events_of(db, str(d["_id"]))
            if not events:
                out.append(("LEDGER:none", f"{d['booking_number']} has no events at all"))
                continue
            diffs = me.parity(d, events)
            if diffs:
                out.append(("LEDGER:parity", f"{d['booking_number']}: {diffs}"))
        return out

    monkeypatch.setattr(agree, "audit", audit_plus)
    ctx = await agree.run_scenario(db, seed)
    assert len(ctx.log) >= 8, f"scenario barely did anything: {ctx.log} / refused {ctx.refused}"
    assert not ctx.violations, agree._fmt(ctx)


# ------------------------------------------------------------------------------------------------------------------------
# lazy opening: legacy shapes reproduce their stored numbers; a new booking starts at zero
# ------------------------------------------------------------------------------------------------------------------------

LEGACY_SHAPES = {
    "paid_cash_no_wallet_fields": _legacy(total_amount=500.0, payment_status="paid", payment_method="cash"),
    "paid_online_legacy": _legacy(total_amount=800.0, payment_status="paid", payment_method="online"),
    "manager_done": _legacy(total_amount=300.0, payment_status="paid", payment_method="cash", completed_by_role="manager", captain_earning=0.0,
                            platform_earning=300.0),
    "plan_covered": _legacy(total_amount=0.0, subscription_id="sub1", discount_amount=300.0, manager_discount=0.0, payment_status="paid",
                            payment_method="subscription"),
    "group_visit": _legacy(total_amount=400.0, booking_group_id="g1", payment_status="pending", status="pending", amount_paid=100.0, paid_cash=100.0),
    "legacy_tip_bucket": _legacy(total_amount=550.0, tip_amount=50.0, payment_status="paid", payment_method="cash"),
    "with_captain_cash": _legacy(total_amount=450.0, captain_id="cap1", captain_earning=300.0, captain_cash_collected=450.0, amount_paid=450.0,
                                 paid_cash=450.0, payment_status="paid", payment_method="cash"),
}


@pytest.mark.parametrize("name", sorted(LEGACY_SHAPES))
async def test_a_legacy_booking_is_opened_at_its_stored_numbers_then_changes_are_events(db, ledger_on, name):
    before = deepcopy(LEGACY_SHAPES[name])
    after = {**before, "discount_amount": float(before.get("discount_amount") or 0) + 20.0,
             "manager_discount": float(before.get("manager_discount") or 0) + 20.0,
             "total_amount": float(before.get("total_amount") or 0) - 20.0, "money_rev": 1}
    rows = await me.record_change(db, None, before, after, "price_change", actor={"id": "a1", "role": "admin", "name": "Admin"})
    try:
        assert rows[0]["kind"] == "opening"
        assert rows[0]["detail"]["snapshot"]["components"] == me.components(before)  # no history guessed: the stored numbers
        kinds = [r["kind"] for r in rows[1:]]
        assert "discount" in kinds and "charge" not in kinds  # the bill fell by exactly the discount: gross unchanged
        assert me.parity(after, rows) == []
        assert me.reduce(rows)["components"] == me.components(after)
    finally:
        await db.booking_adjustments.delete_many({"booking_id": str(before["_id"])})


async def test_a_new_booking_starts_at_zero_and_its_bill_is_the_first_event(db, ledger_on):
    doc = _legacy(total_amount=700.0, status="pending", payment_status="pending", amount_due=700.0, wallet_applied=0.0, amount_paid=0.0)
    rows = await me.record_change(db, None, {}, doc, "create", actor={"id": "u1", "role": "customer"})
    try:
        assert [r["kind"] for r in rows] == ["charge"] and rows[0]["amount_paise"] == 70000
        assert not any(r["kind"] == "opening" for r in rows)
        assert me.parity(doc, rows) == []
        assert rows[0]["key"] == f"ev:{doc['_id']}:1" and rows[0]["ist_day"] and rows[0]["intent"] == "create"
        assert rows[0]["actor"]["id"] == "u1" and "actor_id" not in rows[0] and "created_at" not in rows[0]
    finally:
        await db.booking_adjustments.delete_many({"booking_id": str(doc["_id"])})


async def test_a_replayed_write_adds_nothing(db, ledger_on):
    doc = _legacy(total_amount=200.0, status="pending", payment_status="pending", amount_paid=0.0, wallet_applied=0.0)
    try:
        first = await me.record_change(db, None, {}, doc, "create")
        again = await me.record_change(db, None, {}, doc, "create")
        assert first and again == []
        assert len(await me.events_of(db, str(doc["_id"]))) == len(first)
    finally:
        await db.booking_adjustments.delete_many({"booking_id": str(doc["_id"])})


async def test_money_state_changes_are_marked(db, ledger_on):
    doc = _legacy(total_amount=200.0, status="pending", payment_status="pending", amount_paid=0.0, wallet_applied=0.0)
    try:
        await me.record_change(db, None, {}, doc, "create")
        done = {**doc, "status": "completed"}
        cancelled = {**doc, "status": "cancelled", "total_amount": 200.0}
        await me.record_change(db, None, doc, done, "complete")
        await me.record_change(db, None, done, cancelled, "cancel")
        rows = await me.events_of(db, str(doc["_id"]))
        assert [r["kind"] for r in rows if r["kind"] in ("completed", "cancelled")] == ["completed", "cancelled"]
        assert me.reduce(rows)["state"]["status"] == "cancelled" and me.parity(cancelled, rows) == []
    finally:
        await db.booking_adjustments.delete_many({"booking_id": str(doc["_id"])})


async def test_a_writer_that_bypassed_the_log_is_brought_level_on_the_next_write(db, ledger_on):
    doc = _legacy(total_amount=300.0, status="pending", payment_status="pending", amount_paid=0.0, wallet_applied=0.0)
    try:
        await me.record_change(db, None, {}, doc, "create")
        quietly_paid = {**doc, "amount_paid": 100.0, "paid_cash": 100.0, "payment_status": "partially_paid"}  # nobody told the log
        assert me.parity(quietly_paid, await me.events_of(db, str(doc["_id"])))  # the gap is visible to the report
        tipped = {**quietly_paid, "tip_amount": 20.0, "tip_method": "cash", "total_amount": 320.0}
        await me.record_change(db, None, quietly_paid, tipped, "tip")
        assert me.parity(tipped, await me.events_of(db, str(doc["_id"]))) == []
    finally:
        await db.booking_adjustments.delete_many({"booking_id": str(doc["_id"])})


# ------------------------------------------------------------------------------------------------------------------------
# the transaction: crash, replay, parallel writes
# ------------------------------------------------------------------------------------------------------------------------


async def _booking(db) -> tuple[dict, str]:
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    return s, b["id"]


async def test_a_failing_event_write_rolls_the_whole_money_change_back(db, ledger_on, monkeypatch):
    s, bid = await _booking(db)
    before = await fb.doc(db, bid)

    async def boom(*a, **k):
        raise RuntimeError("event insert failed")

    monkeypatch.setattr(me, "record_change", boom)
    with pytest.raises(RuntimeError):
        await MoneyService(db).apply_payment([bid], 100.0, method="cash", key=f"crash:{bid}")
    monkeypatch.undo()
    after = await fb.doc(db, bid)
    assert bm.amount_paid_of(after) == bm.amount_paid_of(before) and after.get("paid_cash") == before.get("paid_cash")
    assert after.get("payments") == before.get("payments")
    events = await me.events_of(db, bid)
    assert all(e["intent"] == "create" for e in events), [(e["kind"], e["amount_paise"], e["intent"]) for e in events]  # nothing from the failed payment


async def test_a_payment_writes_its_event_in_the_same_transaction_and_a_replay_adds_none(db, ledger_on):
    s, bid = await _booking(db)
    ms = MoneyService(db)
    await ms.apply_payment([bid], 100.0, method="cash", key=f"once:{bid}")
    first = await me.events_of(db, bid)
    await ms.apply_payment([bid], 100.0, method="cash", key=f"once:{bid}")  # the same idempotency key: the money path ignores it
    assert len(await me.events_of(db, bid)) == len(first)
    assert any(e["kind"] == "payment" and e["amount_paise"] == 10000 and e["detail"]["cash"] == 10000 for e in first)
    assert me.parity(await fb.doc(db, bid), first) == []


async def test_parallel_money_writes_keep_seq_unique_and_the_ledger_level(db, ledger_on):
    s, bid = await _booking(db)
    ms = MoneyService(db)
    results = await asyncio.gather(
        *[ms.apply_payment([bid], 10.0, method="cash", key=f"par:{bid}:{i}") for i in range(6)], return_exceptions=True,
    )
    assert any(not isinstance(r, Exception) for r in results)
    events = await me.events_of(db, bid)
    seqs = [e["seq"] for e in events]
    assert len(seqs) == len(set(seqs))
    assert me.parity(await fb.doc(db, bid), events) == []


# ------------------------------------------------------------------------------------------------------------------------
# readers of booking_adjustments ignore the events
# ------------------------------------------------------------------------------------------------------------------------


async def test_events_never_trip_the_staff_price_change_throttle(db, ledger_on):
    docs = [_legacy(total_amount=100.0, status="pending", payment_status="pending") for _ in range(70)]
    try:
        for d in docs:
            await me.record_change(db, None, {}, d, "create", actor={"id": "throttle-actor", "role": "manager"})
        await BookingAdjustService(db).throttle("throttle-actor", 5)  # 70 events by this actor: still fine
    finally:
        await db.booking_adjustments.delete_many({"booking_id": {"$in": [str(d["_id"]) for d in docs]}})


async def test_the_adjustment_history_shows_only_the_old_rows(db, ledger_on):
    ctx = await agree._fresh(db)
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    ctx.ids.append(b["id"])
    await BookingAdjustService(db).set_discount(b["id"], BookingDiscountRequest(amount=9, reason="Customer asked nicely"), await agree._admin(ctx))
    assert await _ledger_rows(db, booking_id=b["id"])  # the ledger did record it
    history = await BookingAdminEditService(db).history(b["id"])
    assert len(history) == await db.booking_adjustments.count_documents({"booking_id": b["id"], "ledger_event": {"$ne": True}})
    assert history and all(row.get("kind") in ("discount", "admin_edit") for row in history)


# ------------------------------------------------------------------------------------------------------------------------
# boot never writes events; only an admin flips the switch
# ------------------------------------------------------------------------------------------------------------------------


async def test_boot_index_creation_writes_no_events(db):
    from app.core.database import create_indexes

    before = await db.booking_adjustments.count_documents({"ledger_event": True})
    await create_indexes()
    assert await db.booking_adjustments.count_documents({"ledger_event": True}) == before
    names = {i["name"] for i in await db.booking_adjustments.list_indexes().to_list(length=None)}
    assert {"ledger_center_day_kind", "ledger_captain_day", "ledger_customer_ts", "uniq_booking_adjustment_key", "uniq_booking_adjustment_seq"} <= names


async def test_only_an_admin_can_read_or_flip_the_switch(db):
    s = await fb.rig(db)
    adm = await h.admin(db)
    try:
        async with h.client() as c:
            assert (await c.get("/api/v1/payroll/money/ledger", headers=adm["h"])).json()["data"] == {"enabled": False}
            for who in (s["mgr"], s["cu"]):
                assert (await c.get("/api/v1/payroll/money/ledger", headers=who["h"])).status_code == 403
                assert (await c.post("/api/v1/payroll/money/ledger", json={"enabled": True}, headers=who["h"])).status_code == 403
            assert (await c.post("/api/v1/payroll/money/ledger", json={"enabled": "yes please", "x": 1}, headers=adm["h"])).status_code == 422
            on = await c.post("/api/v1/payroll/money/ledger", json={"enabled": True}, headers=adm["h"])
            assert on.status_code == 200 and on.json()["data"] == {"enabled": True}
            assert await me.enabled(db) is True
            assert await db.audit_logs.find_one({"action": "MONEY_LEDGER_ON"})
            off = await c.post("/api/v1/payroll/money/ledger", json={"enabled": False}, headers=adm["h"])
            assert off.json()["data"] == {"enabled": False} and await me.enabled(db) is False
    finally:
        await db.settings.delete_many({"key": me.SETTING_KEY})
        await db.settings_history.delete_many({"key": me.SETTING_KEY})
        me.clear_flag_cache(db)
