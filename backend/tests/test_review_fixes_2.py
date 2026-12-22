"""Fixes from the two independent reviews of the 12-22 change (security + money correctness), group A.

  S1  retention never deletes a captain's avatar, a testimonial photo, a WhatsApp campaign header or a catalogue picture —
      only a photo a booking job step CLAIMED
  S2  the tax stamp and the plan-sale bookkeeping never reach a customer or a captain (bookings, passes, checkout view)
  S3  the status timeline sent to a customer / captain carries only status + time (no staff names, amounts, refund decisions)
  S4  Mark As Done judges 'How Was It Paid?' BEFORE the discount is committed — a rejected answer leaves no discount behind
  S5  Record Payment: a replay writes no second audit / history row; two concurrent part payments never book the excess
  S6  an admin edit that completes a booking cannot apply the same payment twice
  S7  a manager reads only HIS city's captain pay rates
  S9  the pre-existing retention windows are kept for GPS points and alert send keys
  C9  CaptainPay._event lets a failure propagate inside a transaction; the finance system entry's audit row joins the session
  C11 a recycle-bin restore re-spends the plan wash, clears the flag and re-stamps its value in ONE transaction
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services import booking_money as bm
from app.services import captain_pay
from app.services import retention_service as rs
from app.services.booking_service import _redact_financials
from app.services.subscription_service import STAFF_ONLY_PASS_FIELDS, strip_staff_pass_fields
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.test_captain_pay import clean_rates  # noqa: F401 — fixture
from tests.test_completed_unpaid import _completed_unpaid, _mark_done  # noqa: F401
from tests.test_discount_entry_points import _today_job

pytestmark = pytest.mark.asyncio

BOOKINGS = "/api/v1/bookings"
TAG = {"_fix2_test": True}


@pytest.fixture(autouse=True)
def _marked_done_on_the_bookings_day(monkeypatch):
    monkeypatch.setattr("app.services.booking_service._ist_today", lambda: "2999-12-31")


# ------------------------------------------------------------------ S1 retention photos


async def test_s1_retention_removes_only_claimed_job_photos(db, monkeypatch):
    from app.core import storage

    rule = next(r for r in rs.RULES if r.key == "uploaded_photos")
    old = datetime.now(timezone.utc) - timedelta(days=rule.days + 10)
    rows = {
        "photos/zzfix2-job.jpg": {"used_by": {"booking_id": "b1", "step": "before", "at": old}},      # a captain's job photo: goes
        "photos/zzfix2-avatar.jpg": {"used_by": None, "role": "captain"},                              # captain profile photo
        "photos/zzfix2-testimonial.jpg": {"used_by": None, "role": "admin"},                           # testimonial from the admin content page
        "photos/zzfix2-campaign.jpg": {"used_by": None, "role": "admin"},                              # WhatsApp campaign header
        "photos/zzfix2-catalogue.jpg": {"used_by": None, "purpose": "catalogue"},                      # website picture
    }
    await db.uploaded_photos.insert_many([{"_id": k, "url": "u", "created_at": old, **v, **TAG} for k, v in rows.items()])
    deleted: list[str] = []

    async def spy(key):
        deleted.append(key)
        return True

    monkeypatch.setattr(storage, "delete_stored_photo", spy)
    try:
        await rs.RetentionService(db)._run_rule(rule, datetime.now(timezone.utc))
        assert deleted == ["photos/zzfix2-job.jpg"]
        left = {d["_id"] async for d in db.uploaded_photos.find(TAG)}
        assert left == set(rows) - {"photos/zzfix2-job.jpg"}, "avatars, testimonials, campaign headers and catalogue pictures survive"
    finally:
        await db.uploaded_photos.delete_many(TAG)


# ------------------------------------------------------------------ S2 staff-only keys never reach a customer or a captain


STAFF_KEYS = ("tax_snapshot", "refund_history", "sale_center_id", "cycle_price_paise", "plan_wash_value_paise", "combo_components", "completed_unpaid")


@pytest.mark.parametrize("role", ["customer", "captain"])
async def test_s2_the_booking_redactor_hides_the_new_staff_keys(role):
    booking = {"id": "b", "status": "completed", **{k: {"x": 1} for k in STAFF_KEYS}}
    out = _redact_financials(dict(booking), role)
    assert not [k for k in STAFF_KEYS if k in out], role
    assert _redact_financials(dict(booking), "admin").get("tax_snapshot")  # staff still see it


async def test_s2_a_customers_pass_never_carries_the_tax_stamp_or_refund_history():
    assert {"tax_snapshot", "refund_history", "sale_center_id", "cycle_price_paise"} <= set(STAFF_ONLY_PASS_FIELDS)
    view = strip_staff_pass_fields({"id": "p", "status": "active", "tax_snapshot": {"gstin": "X"}, "refund_history": [1], "sale_center_id": "c", "cycle_price_paise": 1})
    assert view == {"id": "p", "status": "active"}


async def test_s2_the_checkout_status_pass_view_is_clean(db):
    s = await fb.rig(db)
    sub_id = await fb.pass_for(db, s["cu"]["id"])
    await db.user_subscriptions.update_one({"_id": ObjectId(sub_id)}, {"$set": {"tax_snapshot": {"gstin": "X"}, "refund_history": [{"x": 1}], "sale_center_id": "c1"}})
    from app.services.payment_service import PaymentService

    view = await PaymentService(db)._subscription_view(sub_id)
    assert view and not [k for k in ("tax_snapshot", "refund_history", "sale_center_id") if k in view]


# ------------------------------------------------------------------ S3 status timeline


async def test_s3_the_timeline_for_a_customer_or_captain_is_status_and_time_only():
    rows = [{"status": "completed", "created_at": "2026-12-22T10:00:00", "note": "Payment of ₹100 (cash) recorded by Priyanshu", "changed_by": "u1", "changes": [{"a": 1}]}]
    for role in ("customer", "captain"):
        out = _redact_financials({"id": "b", "status_history": [dict(r) for r in rows]}, role)
        assert out["status_history"] == [{"status": "completed", "created_at": "2026-12-22T10:00:00"}], role
    staff = _redact_financials({"id": "b", "status_history": [dict(r) for r in rows]}, "manager")
    assert staff["status_history"][0]["note"].startswith("Payment of")


async def test_s3_the_customer_booking_read_has_no_staff_note(db):
    s = await fb.rig(db)
    bid, _ = await _completed_unpaid(db, s)
    async with h.client() as c:
        await c.post(f"{BOOKINGS}/{bid}/staff-payment", json={"amount": 10, "method": "cash", "idempotency_key": "s3-a"}, headers=s["mgr"]["h"])
        mine = (await c.get(f"{BOOKINGS}/{bid}", headers=s["cu"]["h"])).json()["data"]
    assert mine.get("status_history") and all(set(r) <= {"status", "created_at"} for r in mine["status_history"])


# ------------------------------------------------------------------ S4 mark done: validate before the discount commits


async def test_s4_a_rejected_payment_answer_leaves_no_discount_behind(db):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s)
    async with h.client() as c:
        # part payment above what is left AFTER the ₹9 discount, then no reason for Not Paid Yet, then cash on a prepaid booking
        bad = await _mark_done(c, s["mgr"]["h"], bid, discount_amount=9, discount_reason="Paid less", payment_outcome="part_paid", amount_received=int(bill))
        assert bad.status_code == 400 and "more than" in bad.text
        assert (await _mark_done(c, s["mgr"]["h"], bid, discount_amount=9, payment_outcome="not_paid")).status_code == 400
    d = await fb.doc(db, bid)
    assert d["status"] != "completed" and (d.get("discount_amount") or 0) == 0 and d["total_amount"] == pytest.approx(bill), "no discount was committed"
    async with h.client() as c:
        ok = await _mark_done(c, s["mgr"]["h"], bid, discount_amount=9, discount_reason="Paid less", payment_outcome="paid_cash")
    assert ok.status_code == 200, ok.text
    d = await fb.doc(db, bid)
    assert d["total_amount"] == pytest.approx(bill - 9) and d["discount_amount"] == 9 and bm.amount_due(d) == 0, "the corrected retry applies the discount once"


# ------------------------------------------------------------------ S5 Record Payment: replay + concurrency


async def test_s5_a_replayed_key_writes_no_second_audit_or_history_row(db):
    s = await fb.rig(db)
    bid, _ = await _completed_unpaid(db, s)
    async with h.client() as c:
        for _ in range(2):
            r = await c.post(f"{BOOKINGS}/{bid}/staff-payment", json={"amount": 50, "method": "cash", "idempotency_key": "s5-replay"}, headers=s["mgr"]["h"])
            assert r.status_code == 200, r.text
    assert await db.audit_logs.count_documents({"action": "STAFF_PAYMENT_RECORDED", "target_id": bid}) == 1
    assert await db.booking_status_history.count_documents({"booking_id": bid, "note": {"$regex": "^Payment of ₹50"}}) == 1
    assert (await fb.doc(db, bid))["amount_paid"] == 50.0


async def test_s5_two_concurrent_part_payments_never_book_the_excess(db):
    s = await fb.rig(db)
    bid, bill = await _completed_unpaid(db, s)
    each = int(bill) - 50  # together they are more than the bill
    async with h.client() as c:
        results = await asyncio.gather(*[
            c.post(f"{BOOKINGS}/{bid}/staff-payment", json={"amount": each, "method": "cash", "idempotency_key": f"s5-conc-{i}"}, headers=s["mgr"]["h"])
            for i in range(2)
        ])
    codes = sorted(r.status_code for r in results)
    assert codes == [200, 400], [r.text for r in results]
    d = await fb.doc(db, bid)
    assert d["amount_paid"] == float(each) and bm.amount_due(d) == pytest.approx(50.0)
    assert not d.get("refund_due_amount"), "the excess is refused, never booked as a refund due"
    assert await db.customer_wallet_ledger.count_documents({"booking_id": bid}) == 0


# ------------------------------------------------------------------ S6 admin edit: one payment, not two


async def test_s6_an_adjustment_plus_an_answer_is_applied_once(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _today_job(db, s, captain_stage="service_started")
    async with h.client() as c:
        r = await c.patch(
            f"/api/v1/admin/bookings/{bid}",
            json={"status": "completed", "force_status": True, "reason": "Captain forgot to close it", "payment_outcome": "paid_cash",
                  "payment_adjustments": [{"delta": bill, "method": "cash", "note": "Cash taken"}]},
            headers=admin["h"],
        )
    assert r.status_code == 200, r.text
    d = await fb.doc(db, bid)
    assert d["amount_paid"] == pytest.approx(bill) and bm.received_by_method(d)[0] == pytest.approx(bill), "the bill was paid once, not twice"
    assert not d.get("refund_due_amount") and not d.get("completed_unpaid")


# ------------------------------------------------------------------ S7 manager reads only his city's rates


async def test_s7_a_manager_reads_only_his_citys_pay_rates(db, clean_rates):
    s = await fb.rig(db)
    admin = await h.admin(db)
    sid = str((await db.services.find_one({}, {"_id": 1}))["_id"])
    center = await db.service_centers.find_one({"_id": ObjectId(s["center_id"])})
    mine = center["location"]["city"]
    body = {"services": {sid: {"default_rupees": 60, "by_city": {mine: 90, "Zzother City": 80}}}, "society_per_wash_rupees": 40}
    async with h.client() as c:
        assert (await c.put("/api/v1/payroll/captain-pay-rates", json=body, headers=admin["h"])).status_code == 200
        mgr = (await c.get("/api/v1/payroll/captain-pay-rates", headers=s["mgr"]["h"])).json()["data"]
        adm = (await c.get("/api/v1/payroll/captain-pay-rates", headers=admin["h"])).json()["data"]
    from app.services.city_pricing import city_key

    assert list(mgr["services"][sid]["by_city"]) == [city_key(mine)] and mgr["services"][sid]["default_rupees"] == 60
    assert len(adm["services"][sid]["by_city"]) == 2


# ------------------------------------------------------------------ S9 pre-existing windows


async def test_s9_gps_points_and_alert_send_keys_keep_their_existing_windows():
    days = {r.key: r.days for r in rs.RULES}
    assert days["captain_gps"] == 30 and days["notification_claims"] == 60


# ------------------------------------------------------------------ C9 events inside a transaction


async def test_c9_a_failed_captain_pay_event_inside_a_transaction_propagates(db, monkeypatch):
    from app.services import money_events

    async def boom(*a, **k):
        raise RuntimeError("insert failed")

    monkeypatch.setattr(money_events, "record_entity_event", boom)
    with pytest.raises(RuntimeError):
        await captain_pay._event(db, object(), "ref1", "accrual", 100, "k1", "c1", "cap1", {})  # a session is active: it must not be swallowed
    await captain_pay._event(db, None, "ref1", "accrual", 100, "k1", "c1", "cap1", {})  # outside a transaction history never breaks the write


async def test_c9_the_system_entry_audit_row_is_written_with_the_callers_session():
    import inspect

    from app.services.finance_service import FinanceService

    for fn in (FinanceService.create_system_entry, FinanceService.void_system_entry):
        assert "session=session" in inspect.getsource(fn).split("log_action", 1)[1], fn.__name__


# ------------------------------------------------------------------ C11 restore re-spends in one transaction


async def test_c11_a_restored_plan_wash_is_respent_flagged_and_restamped_together(db):
    s = await fb.rig(db)
    sub_id = await fb.pass_for(db, s["cu"]["id"], washes=4)
    from app.schemas.booking_schema import BookingCreateRequest
    from app.services.booking_service import BookingService
    from tests.factories import get_hatchback_type_id, get_star_wash_service_id

    svc = BookingService(db)
    booked = await svc.create_booking(s["cu"]["id"], BookingCreateRequest(
        vehicle_type=await get_hatchback_type_id(db), address_id=s["cu"]["address_id"], service_ids=[await get_star_wash_service_id(db)],
        scheduled_date=s["when"], scheduled_slot=s["keys"][0], payment_method="cash", subscription_id=sub_id,
    ), _allow_pinless=True)
    bid = booked["id"]
    stamped = (await fb.doc(db, bid)).get("plan_wash_value_paise")
    assert stamped
    admin = await h.admin(db)
    await svc.soft_delete_booking(bid, admin["id"])  # the delete hands the wash back to the pass
    assert (await fb.doc(db, bid)).get("consumption_restored") is True
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$unset": {"plan_wash_value_paise": ""}})  # a restore must bring the stamp back
    await svc.restore_booking(bid)
    d = await fb.doc(db, bid)
    assert d.get("plan_wash_value_paise") == stamped and d.get("consumption_restored") is False
