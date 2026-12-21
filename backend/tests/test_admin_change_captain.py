"""An admin can change the captain of a booking at ANY status — assigned, on the way, started, even
completed — and move a job's status forward or back (PATCH /admin/bookings/{id}, admin only).

  * in progress: the same job continues with a new person — progress, photos and times stay; the old
    captain's late-start penalty goes back to him; both are told;
  * completed: the old captain's EARNING is reversed and the new one credited (conservation holds);
    cash the old captain physically took stays his to hand over (never moved to the new captain);
    what was already paid is clawed back through the payroll recovery line, never refused;
  * a job the manager / admin did personally (`completed_by_role: manager`) has no captain_id — its
    washer is the commission captain: set / change / clear him with the commission reversed and
    re-posted; Admin vs Manager is recorded honestly while "manager" stays the money marker.
"""
import pytest
from bson import ObjectId

from app.core.exceptions import ForbiddenException
from app.schemas.booking_adjust_schema import AdminBookingEditRequest
from app.services.booking_admin_edit_service import BookingAdminEditService
from app.services.booking_service import BookingService
from app.utils.timezone import now_ist
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.payroll_helpers import ledger, wallet

pytestmark = pytest.mark.asyncio


async def edit(db, booking_id, reason="Wrong captain was recorded", **fields):
    a = await h.admin(db)
    return await BookingAdminEditService(db).edit(booking_id, AdminBookingEditRequest(reason=reason, **fields), {"id": a["id"], "role": "admin"})


async def in_progress(db, booking_id, captain_id, **extra):
    now = now_ist()
    await db.bookings.update_one({"_id": ObjectId(booking_id)}, {"$set": {
        "status": "service_started", "captain_id": captain_id, "heading_at": now, "vehicle_verified": True, "vehicle_verified_at": now,
        "service_started_at": now, "before_photo": {"image_url": "https://x.test/before.jpg", "captured_at": now},
        "captain_start_stage": "late", "late_penalty_pct": 10, **extra,
    }})


async def commission_captain(db, center_id, percent=40):
    cap = await h.captain(db, center_id, wallet=500.0)
    await db.users.update_one({"_id": ObjectId(cap["id"])}, {"$set": {"pay": {
        "basis": "commission", "commission": {"mode": "percent", "percent": percent}, "salary_monthly_paise": 0, "weekly_off": 6,
        "paid_leaves_per_month": 1, "petrol_per_day_paise": 0, "extra_day_on_off": False, "deposit_expected_paise": 0,
        "kit": {"provided": False, "items": []}, "pay_history": [], "start_date": "2026-01-01",
    }}})
    return cap


# ---------------------------------------------------------------- not finished yet

async def test_change_captain_when_only_assigned(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    other = await h.captain(db, s["center_id"], wallet=500.0)
    out = await edit(db, b["id"], captain_id=other["id"])
    car = await fb.doc(db, b["id"])
    assert car["captain_id"] == other["id"] and car["status"] == "assigned"
    assert s["cap"]["id"] in car["previous_captain_ids"]
    assert any(c["field"] == "captain_id" for c in out["changes"])
    assert await fb.bell(db, s["cap"]["id"], "Job Changed") and await fb.bell(db, other["id"], "New Job")
    log = car["captain_change_log"][-1]
    assert log["from"] == s["cap"]["id"] and log["to"] == other["id"] and log["reason"]


async def test_change_captain_while_started_keeps_the_progress_and_hands_back_his_penalty(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    before = await fb.doc(db, b["id"])
    await in_progress(
        db, b["id"], s["cap"]["id"], late_penalty_amount=12.0,
        captain_earning=round(float(before.get("captain_earning") or 0) - 12.0, 2),
        captain_service_pay=round(float(before.get("captain_service_pay") or 0) - 12.0, 2),
        platform_earning=round(float(before.get("platform_earning") or 0) + 12.0, 2),
    )
    other = await h.captain(db, s["center_id"], wallet=500.0)
    await edit(db, b["id"], captain_id=other["id"])
    car = await fb.doc(db, b["id"])
    # the same job continues: nothing about its progress was reset
    assert car["status"] == "service_started" and car["captain_id"] == other["id"]
    assert car["vehicle_verified"] is True and car["before_photo"]["image_url"] == "https://x.test/before.jpg"
    assert car["heading_at"] and car["service_started_at"]
    # the late-start penalty was the old captain's: it does not pass to the new one
    assert car["late_penalty_amount"] == 0 and car["captain_start_stage"] is None
    assert round(car["captain_earning"], 2) == round(float(before.get("captain_earning") or 0), 2)
    assert round(car["platform_earning"], 2) == round(float(before.get("platform_earning") or 0), 2)
    assert s["cap"]["id"] in car["previous_captain_ids"]


async def test_change_captain_on_the_way(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    await db.bookings.update_one({"_id": ObjectId(b["id"])}, {"$set": {"status": "captain_on_the_way", "heading_at": now_ist()}})
    other = await h.captain(db, s["center_id"], wallet=500.0)
    await edit(db, b["id"], captain_id=other["id"])
    car = await fb.doc(db, b["id"])
    assert car["captain_id"] == other["id"] and car["status"] == "captain_on_the_way" and car["heading_at"]


async def test_a_multi_car_visit_changes_captain_together(db):
    s = await fb.rig(db)
    async with h.client() as c:
        _gid, ids = await h.group(c, db, s["cu"], s["when"], s["keys"][0], cars=2)
    from app.schemas.booking_schema import BookingAssignCaptainRequest

    await BookingService(db).assign_captain(
        ids[0], BookingAssignCaptainRequest(captain_id=s["cap"]["id"]), s["mgr"]["id"], "manager", s["center_id"],
    )
    for i in ids:
        await in_progress(db, i, s["cap"]["id"])
    other = await h.captain(db, s["center_id"], wallet=500.0)
    await edit(db, ids[0], captain_id=other["id"])
    for i in ids:
        car = await fb.doc(db, i)
        assert car["captain_id"] == other["id"] and car["status"] == "service_started" and car["before_photo"]


# ---------------------------------------------------------------- finished jobs

async def _completed_by(db, s, cash: float | None = None):
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    await fb.pay_online(db, b["id"])
    if cash:
        await db.bookings.update_one({"_id": ObjectId(b["id"])}, {"$set": {"captain_cash_collected": cash}})
    await edit(db, b["id"], status="completed", force_status=True, reason="Captain forgot to close it")
    return b["id"]


async def test_completed_job_is_re_attributed_with_the_money_following(db):
    s = await fb.rig(db)
    start_old = await wallet(db, s["cap"]["id"])
    bid = await _completed_by(db, s)
    done = await fb.doc(db, bid)
    earning = round(float(done["captain_earning"]), 2)
    assert earning > 0 and round(await wallet(db, s["cap"]["id"]), 2) == round(start_old + earning, 2)
    other = await h.captain(db, s["center_id"], wallet=500.0)
    start_new = await wallet(db, other["id"])
    out = await edit(db, bid, captain_id=other["id"])
    car = await fb.doc(db, bid)
    assert car["captain_id"] == other["id"] and car["status"] == "completed"
    # the old captain loses it, the new one gets it — once
    assert round(await wallet(db, s["cap"]["id"]), 2) == round(start_old, 2)
    assert round(await wallet(db, other["id"]), 2) == round(start_new + earning, 2)
    # conservation: captain + platform = total, and the times did not move
    assert round(car["captain_earning"] + car["platform_earning"], 2) == round(car["total_amount"], 2)
    assert car["completed_at"] == done["completed_at"] and car["service_started_at"] == done["service_started_at"]
    assert any(c["field"] == "captain_id" for c in out["changes"])
    assert await fb.bell(db, other["id"], "Job Credited To You")


async def test_the_cash_a_captain_took_stays_with_him_when_the_job_is_re_attributed(db):
    s = await fb.rig(db)
    start_old = await wallet(db, s["cap"]["id"])
    bid = await _completed_by(db, s, cash=100.0)
    earning = round(float((await fb.doc(db, bid))["captain_earning"]), 2)
    # he holds ₹100 for the business: his wallet is earning − 100
    assert round(await wallet(db, s["cap"]["id"]), 2) == round(start_old + earning - 100.0, 2)
    other = await h.captain(db, s["center_id"], wallet=500.0)
    start_new = await wallet(db, other["id"])
    await edit(db, bid, captain_id=other["id"])
    # the earning moved; the ₹100 debt did NOT — it is still the old captain's
    assert round(await wallet(db, s["cap"]["id"]), 2) == round(start_old - 100.0, 2)
    assert round(await wallet(db, other["id"]), 2) == round(start_new + earning, 2)
    car = await fb.doc(db, bid)
    assert car["prev_cash_holders"][-1]["captain_id"] == s["cap"]["id"] and car["prev_cash_holders"][-1]["amount"] == 100.0
    # and changing it back never counts that cash twice
    await edit(db, bid, captain_id=s["cap"]["id"], reason="It was the first captain after all")
    assert round(await wallet(db, s["cap"]["id"]), 2) == round(start_old + earning - 100.0, 2)
    assert round(await wallet(db, other["id"]), 2) == round(start_new, 2)


async def test_a_job_whose_pay_is_on_a_paid_invoice_is_changed_not_refused(db):
    s = await fb.rig(db)
    bid = await _completed_by(db, s)
    await db.payroll_invoices.insert_one({"captain_id": s["cap"]["id"], "status": "paid", "number": "INV-T-1", "key": f"t-inv-{bid}", "ledger_id": f"t-led-{bid}", "lines": [{"booking_id": bid}]})
    other = await h.captain(db, s["center_id"], wallet=500.0)
    await edit(db, bid, captain_id=other["id"])   # the payroll recovery line handles what was paid — no refusal
    car = await fb.doc(db, bid)
    assert car["captain_id"] == other["id"] and s["cap"]["id"] in car["previous_captain_ids"]


async def test_a_tip_shared_with_the_old_captain_must_be_removed_first(db):
    s = await fb.rig(db)
    bid = await _completed_by(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"tip_captain_share": 20.0}})
    other = await h.captain(db, s["center_id"], wallet=500.0)
    with pytest.raises(Exception) as exc:
        await edit(db, bid, captain_id=other["id"])
    assert "tip shared" in str(exc.value)


# ---------------------------------------------------------------- who may

async def test_only_an_admin_may_change_the_captain(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    other = await h.captain(db, s["center_id"], wallet=500.0)
    with pytest.raises(ForbiddenException):
        await BookingAdminEditService(db).edit(
            b["id"], AdminBookingEditRequest(reason="I would like another captain", captain_id=other["id"]), {"id": s["mgr"]["id"], "role": "manager"},
        )
    async with h.client() as c:
        for who in (s["mgr"]["h"], s["cap"]["h"], s["cu"]["h"]):
            r = await c.patch(f"/api/v1/admin/bookings/{b['id']}", json={"reason": "Trying to swap the captain", "captain_id": other["id"]}, headers=who)
            assert r.status_code in (401, 403), r.text
    assert (await fb.doc(db, b["id"]))["captain_id"] == s["cap"]["id"]


async def test_another_centers_captain_is_refused(db):
    s = await fb.rig(db)
    elsewhere = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    with pytest.raises(Exception) as exc:
        await edit(db, b["id"], captain_id=elsewhere["cap"]["id"])
    assert "different service center" in str(exc.value)


async def test_the_captain_cannot_be_cleared_on_a_job_already_in_progress(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    await in_progress(db, b["id"], s["cap"]["id"])
    with pytest.raises(Exception) as exc:
        await edit(db, b["id"], clear_captain=True)
    assert "Pending" in str(exc.value)


# ---------------------------------------------------------------- status moves

async def test_assigned_to_completed_settles_once_and_notifies_once(db):
    s = await fb.rig(db)
    start = await wallet(db, s["cap"]["id"])
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    await fb.pay_online(db, b["id"])
    out = await edit(db, b["id"], status="completed", force_status=True, reason="Captain finished but could not upload photos")
    car = await fb.doc(db, b["id"])
    assert car["status"] == "completed" and car["completed_by_role"] == "admin" and car["completed_at"]
    # the steps he skipped got the times the rest of the system reads
    assert car["heading_at"] and car["service_started_at"] and car["vehicle_verified"] is True and car["admin_forced"] is True
    # money settled exactly once
    assert round(await wallet(db, s["cap"]["id"]), 2) == round(start + float(car["captain_earning"]), 2)
    assert round(car["captain_wallet_posted"], 2) == round(car["captain_earning"], 2)
    assert len(await fb.bell(db, s["cu"]["id"], "Booking Updated")) == 1
    hist = await db.booking_status_history.find({"booking_id": b["id"]}).to_list(None)
    assert any("forced" in (r.get("note") or r.get("message") or "") for r in hist) or out["changes"]


async def test_a_forward_move_needs_a_captain(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    with pytest.raises(Exception) as exc:
        await edit(db, b["id"], status="completed", force_status=True)
    assert "captain" in str(exc.value).lower()


# ---------------------------------------------------------------- a job the manager / admin did personally

async def _admin_marked_done(db, s, washer, amount_paise=5000):
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.pay_online(db, b["id"])
    admin = await h.admin(db)
    await BookingService(db).manager_mark_done(
        b["id"], admin["id"], "admin", None, send_whatsapp=False, captain_id=washer["id"], commission_amount_paise=amount_paise,
    )
    return b["id"], admin


async def test_admin_mark_done_records_who_and_the_washer_honestly(db, monkeypatch):
    monkeypatch.setattr("app.services.booking_service._ist_today", lambda: "2999-12-31")
    s = await fb.rig(db)
    a = await commission_captain(db, s["center_id"])
    bid, admin = await _admin_marked_done(db, s, a)
    raw = await fb.doc(db, bid)
    assert raw["completed_by_role"] == "manager"            # the MONEY marker is unchanged
    assert raw["completed_by_actor_role"] == "admin" and raw["completed_by_id"] == admin["id"]
    assert raw["commission_captain_id"] == a["id"] and raw["captain_id"] is None
    shown = (await BookingService(db)._enrich_bookings([raw]))[0]
    assert shown["done_by"]["role"] == "admin" and shown["done_by"]["name"]
    assert shown["washer"]["id"] == a["id"] and shown["washer"]["full_name"]
    assert sum(r["amount_paise"] for r in await ledger(db, a["id"], kind="commission")) == 5000


async def test_changing_the_washer_reverses_the_old_commission_and_credits_the_new(db, monkeypatch):
    monkeypatch.setattr("app.services.booking_service._ist_today", lambda: "2999-12-31")
    s = await fb.rig(db)
    a = await commission_captain(db, s["center_id"])
    b2 = await commission_captain(db, s["center_id"])
    bid, _ = await _admin_marked_done(db, s, a)
    await edit(db, bid, captain_id=b2["id"], reason="B did it, not A")
    car = await fb.doc(db, bid)
    assert car["commission_captain_id"] == b2["id"]
    assert sum(r["amount_paise"] for r in await ledger(db, a["id"], kind="commission")) == 0
    assert sum(r["amount_paise"] for r in await ledger(db, b2["id"], kind="commission")) == 5000  # the amount carried over
    shown = (await BookingService(db)._enrich_bookings([car]))[0]
    assert shown["washer"]["id"] == b2["id"]
    assert await fb.bell(db, a["id"], "Job Changed") and await fb.bell(db, b2["id"], "Job Credited To You")
    # the amount can be changed too
    await edit(db, bid, commission_amount_paise=4000, reason="Agreed ₹40")
    assert sum(r["amount_paise"] for r in await ledger(db, b2["id"], kind="commission")) == 4000


async def test_clearing_the_washer_means_done_personally(db, monkeypatch):
    monkeypatch.setattr("app.services.booking_service._ist_today", lambda: "2999-12-31")
    s = await fb.rig(db)
    a = await commission_captain(db, s["center_id"])
    bid, _ = await _admin_marked_done(db, s, a)
    await edit(db, bid, clear_captain=True, reason="Nobody else was there")
    car = await fb.doc(db, bid)
    assert car["commission_captain_id"] is None and car["completed_by_role"] == "manager"
    assert sum(r["amount_paise"] for r in await ledger(db, a["id"], kind="commission")) == 0
    shown = (await BookingService(db)._enrich_bookings([car]))[0]
    assert shown["washer"] is None and shown["done_by"]["role"] == "admin"


async def test_a_washer_whose_commission_is_on_a_paid_invoice_keeps_what_he_was_paid(db, monkeypatch):
    """Paid payroll is never touched: the old washer keeps the 5,000 he was paid; the booking follows the new washer, who
    earns the amount; what the old captain keeps is a Payroll Difference for an admin to decide (no silent recovery)."""
    from app.services.payroll_difference import payroll_difference_map

    monkeypatch.setattr("app.services.booking_service._ist_today", lambda: "2999-12-31")
    s = await fb.rig(db)
    a = await commission_captain(db, s["center_id"])
    b2 = await commission_captain(db, s["center_id"])
    bid, _ = await _admin_marked_done(db, s, a)
    await db.payroll_invoices.insert_one({"captain_id": a["id"], "status": "paid", "number": "INV-T-2", "key": f"t-inv-{bid}", "ledger_id": f"t-led-{bid}", "lines": [{"booking_id": bid}]})
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"commission_settled_by": {a["id"]: 5000}, "commission_settled_paise": 5000}})
    await edit(db, bid, captain_id=b2["id"])
    car = await fb.doc(db, bid)
    assert car["commission_captain_id"] == b2["id"]
    # the paid captain's 5000 is NOT reversed behind his back; the new one earns from 0
    assert sum(r["amount_paise"] for r in await ledger(db, a["id"], kind="commission")) == 5000
    assert sum(r["amount_paise"] for r in await ledger(db, b2["id"], kind="commission")) == 5000
    assert int(car.get("commission_settled_paise") or 0) == 0
    diff = (await payroll_difference_map(db, [bid]))[bid]
    assert {i["captain_id"]: i["difference_paise"] for i in diff["items"]}[a["id"]] == -5000


async def test_a_manager_cannot_change_the_washer(db, monkeypatch):
    monkeypatch.setattr("app.services.booking_service._ist_today", lambda: "2999-12-31")
    s = await fb.rig(db)
    a = await commission_captain(db, s["center_id"])
    b2 = await commission_captain(db, s["center_id"])
    bid, _ = await _admin_marked_done(db, s, a)
    with pytest.raises(ForbiddenException):
        await BookingAdminEditService(db).edit(
            bid, AdminBookingEditRequest(reason="Changing who washed it", captain_id=b2["id"]), {"id": s["mgr"]["id"], "role": "manager"},
        )
    assert (await fb.doc(db, bid))["commission_captain_id"] == a["id"]


async def test_the_customer_never_sees_who_marked_it_done_or_the_washer(db, monkeypatch):
    monkeypatch.setattr("app.services.booking_service._ist_today", lambda: "2999-12-31")
    s = await fb.rig(db)
    a = await commission_captain(db, s["center_id"])
    bid, _ = await _admin_marked_done(db, s, a)
    async with h.client() as c:
        r = await c.get(f"/api/v1/bookings/{bid}", headers=s["cu"]["h"])
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    for hidden in ("done_by", "washer", "completed_by_actor_role", "captain_change_log", "prev_cash_holders", "admin_forced"):
        assert hidden not in data


# ------------------------------------------------ paid commission comes back as a deduction (payroll recovery line)

async def _paid_commission_job(db):
    """A captain job completed under commission pay and PAID on a real invoice; returns (rig, booking id, amount)."""
    from tests import payroll_helpers as ph
    from tests.test_payroll_invoices import pay_commission, pct

    s = await ph.rig(db)
    async with h.client() as c:
        await ph.make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 40})
        b = await ph.complete_job(db, s)
        from app.services import booking_money as bm

        amount = pct(bm.commission_base_paise(b), 40)
        assert (await pay_commission(c, s)).status_code == 200
    return s, str(b["_id"]), amount


async def _pay_terms(db, captain_id, **pay):
    base = {"basis": "commission", "commission": {"mode": "percent", "percent": 20}, "salary_monthly_paise": 0, "weekly_off_days": [5, 6],
            "paid_leaves_per_month": 0, "petrol_per_day_paise": 0, "extra_day_on_off": False, "deposit_expected_paise": 0,
            "kit": {"provided": False, "items": []}, "pay_history": [], "start_date": "2026-01-01"}
    base.update(pay)
    await db.users.update_one({"_id": ObjectId(captain_id)}, {"$set": {"pay": base}})


async def test_invoice_then_change_then_reconcile_is_clean(db):
    from app.core.dependencies import CurrentUser
    from app.services.payroll_difference import add_dated_entry
    from tests.payroll_helpers import API

    from tests.test_payroll_invoices import preview, reconcile, today

    s, bid, amount = await _paid_commission_job(db)
    cap2 = await h.captain(db, s["center_id"], wallet=100.0)
    await _pay_terms(db, cap2["id"])
    await edit(db, bid, captain_id=cap2["id"])
    from tests.payroll_helpers import dues

    # paid payroll is frozen: nothing is clawed back automatically …
    assert await dues(db, s["cap"]["id"]) == 0
    assert (await fb.doc(db, bid))["commission_captain_id"] == s["cap"]["id"]
    # … the admin moves the earning to the new captain and recovers from the old one with two dated entries
    admin = CurrentUser(id=s["admin"]["id"], role="admin")
    await add_dated_entry(db, bid, cap2["id"], admin, "Washed by the other captain")
    await add_dated_entry(db, bid, s["cap"]["id"], admin, "Recover what was paid for a job he did not do")
    assert await dues(db, s["cap"]["id"]) == -amount           # a deduction on his next pay, by the admin's decision
    async with h.client() as c:
        pv = (await preview(c, s, kind="commission", **{"from": today(), "to": today()})).json()["data"]
        assert [(l["booking_id"], l["amount_paise"]) for l in pv["lines"]] == [(bid, -amount)]
        pv2 = (await c.get(f"{API}/captains/{cap2['id']}/pay-preview", params={"kind": "commission", "from": today(), "to": today()}, headers=s["mgr"]["h"])).json()["data"]
        assert len(pv2["lines"]) == 1 and pv2["lines"][0]["amount_paise"] > 0
        assert (await reconcile(c, s))["ok"] is True
    assert (await fb.doc(db, bid))["commission_settled_paise"] == 0


async def test_changing_back_and_forth_never_double_counts(db):
    from tests.payroll_helpers import dues
    from tests.test_payroll_invoices import reconcile

    s, bid, amount = await _paid_commission_job(db)
    cap2 = await h.captain(db, s["center_id"], wallet=100.0)
    await _pay_terms(db, cap2["id"], commission={"mode": "percent", "percent": 40})
    await edit(db, bid, captain_id=cap2["id"])
    await edit(db, bid, captain_id=s["cap"]["id"], reason="It was the first captain after all")
    # the paid captain was never touched (the move to the second captain was frozen) and the change back posts nothing → net 0 owed
    assert await dues(db, s["cap"]["id"]) == 0
    assert await dues(db, cap2["id"]) == 0
    assert sum(r["amount_paise"] for r in await ledger(db, cap2["id"], kind="commission")) == 0
    async with h.client() as c:
        assert (await reconcile(c, s))["ok"] is True


async def test_a_partly_settled_commission_keeps_what_was_paid_and_only_the_unpaid_rest_is_reversed(db):
    from tests.payroll_helpers import dues

    s, bid, amount = await _paid_commission_job(db)
    cap2 = await h.captain(db, s["center_id"], wallet=100.0)
    await _pay_terms(db, cap2["id"])
    # only a part of it was settled by hand (e.g. an earlier partial payout)
    part = amount // 2
    await db.payroll_settlements.delete_many({"booking_id": bid})      # (the invoice that really paid it all is taken out of the picture,
    await db.payroll_invoices.delete_many({"lines.booking_id": bid})   #  so only the hand-written partial settlement below is left)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"commission_settled_by": {s["cap"]["id"]: part}, "commission_settled_paise": part}})
    await edit(db, bid, captain_id=cap2["id"])
    car = await fb.doc(db, bid)
    # the paid part is frozen with the old captain; only the unpaid rest of his posting is reversed; the new captain waits for an admin
    assert car["commission_captain_id"] == s["cap"]["id"] and car["commission_target_captain_id"] == cap2["id"]
    assert sum(r["amount_paise"] for r in await ledger(db, s["cap"]["id"], kind="commission")) == part
    assert await dues(db, s["cap"]["id"]) < 0            # he was paid `amount` against `part` earned — his difference is for an admin to decide
    # (no reconcile here: the partial settlement is written by hand without a real payment behind it)


async def test_a_job_moved_to_a_salary_captain_earns_him_no_commission(db):
    s, bid, amount = await _paid_commission_job(db)
    salary = await h.captain(db, s["center_id"], wallet=100.0)
    await _pay_terms(db, salary["id"], basis="salary", salary_monthly_paise=1_500_000, commission={"mode": "percent", "percent": 0})
    await edit(db, bid, captain_id=salary["id"])
    car = await fb.doc(db, bid)
    assert car["captain_id"] == salary["id"]
    assert sum(r["amount_paise"] for r in await ledger(db, salary["id"], kind="commission")) == 0    # salary pay isn't per booking
    assert sum(r["amount_paise"] for r in await ledger(db, s["cap"]["id"], kind="commission")) == amount   # the paid captain keeps it (a Payroll Difference, not a silent recovery)
