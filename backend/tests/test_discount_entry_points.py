"""A discount must be enterable at the moment it is true (founder 12-21): 'Discount (If Any)' on Mark As Done and Complete For
Captain (admin + manager), on a new staff booking and on Log A Done Job (both roles), and the captain's shortfall at the door.

The point: a discount is never money anyone received. It is on the bill BEFORE the completion payment is recorded, so received
money, the captain's cash and the commission base are all worked out on the discounted price from the start — no later
'discount to make the counts match' and no stale pre-discount copy in another field."""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.schemas.booking_schema import ManagerQuickBookingRequest, QuickBookingRequest
from app.services import booking_money as bm
from app.services.booking_service import BookingService
from app.services.money_service import MoneyService
from app.services.payment_service import PaymentService
from tests import test_fix_core_helpers as h
from tests import test_feat_booking_helpers as fb
from tests.test_captain_onspot_discount import _cap, _give, _job, _limit
from tests.factories import get_hatchback_type_id, get_star_wash_service_id

pytestmark = pytest.mark.asyncio

BOOKINGS = "/api/v1/bookings"


@pytest.fixture(autouse=True)
def _marked_done_on_the_bookings_day(monkeypatch):
    """A booking can be marked done on (or after) its own day, never before: these bookings are for a few days ahead, so the
    staff action happens 'on the day' (same trick as tests/test_manager_done_jobs.py)."""
    monkeypatch.setattr("app.services.booking_service._ist_today", lambda: "2999-12-31")


async def _today_job(db, s: dict, *, captain_stage: str | None = None) -> tuple[str, float]:
    """A booking dated today that no captain has finished. captain_stage: None = pending, else the captain is on his way."""
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    set_: dict = {}
    if captain_stage:
        set_.update({"captain_id": s["cap"]["id"], "status": captain_stage})
    if set_:
        await db.bookings.update_one({"_id": ObjectId(b["id"])}, {"$set": set_})
    d = await fb.doc(db, b["id"])
    return b["id"], bm.amount_due(d)


async def _no_wallet_rows(db, booking_id: str) -> int:
    return await db.customer_wallet_ledger.count_documents({"booking_id": booking_id})


# ------------------------------------------------------------------ Mark As Done (a job the manager did himself)


@pytest.mark.parametrize("who", ["manager", "admin"])
async def test_mark_done_with_a_discount_records_the_discounted_bill(db, who):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s)
    headers = s["mgr"]["h"] if who == "manager" else (await h.admin(db))["h"]
    async with h.client() as c:
        r = await c.post(f"{BOOKINGS}/{bid}/mark-done", json={"send_whatsapp": False, "discount_amount": 9, "discount_reason": "Paid less at the door", "payment_outcome": "paid_cash"}, headers=headers)
    assert r.status_code == 200, r.text
    d = await fb.doc(db, bid)
    assert d["status"] == "completed" and d["manager_discount"] == 9
    assert d["total_amount"] == pytest.approx(bill - 9)
    # received, due and by-method money are all the DISCOUNTED bill — nothing was ever recorded at the old price
    assert d["amount_paid"] == pytest.approx(bill - 9) and bm.amount_due(d) == 0
    assert d["paid_cash"] == pytest.approx(bill - 9) and (d.get("paid_online") or 0) == 0
    assert (d.get("captain_cash_collected") or 0) == 0  # the manager took it, never a captain's cash
    assert await db.booking_adjustments.count_documents({"booking_id": bid, "kind": "discount", "ledger_event": {"$ne": True}}) == 1
    assert await _no_wallet_rows(db, bid) == 0


async def test_mark_done_discount_over_the_bill_is_refused_and_nothing_closes(db):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s)
    async with h.client() as c:
        r = await c.post(f"{BOOKINGS}/{bid}/mark-done", json={"send_whatsapp": False, "discount_amount": int(bill) + 500}, headers=s["mgr"]["h"])
    assert r.status_code == 400 and "can't be more than the bill" in r.text
    d = await fb.doc(db, bid)
    assert d["status"] != "completed" and (d.get("manager_discount") or 0) == 0 and d["total_amount"] == pytest.approx(bill)


async def test_mark_done_without_a_discount_is_unchanged(db):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s)
    async with h.client() as c:
        r = await c.post(f"{BOOKINGS}/{bid}/mark-done", json={"send_whatsapp": False, "payment_outcome": "paid_cash"}, headers=s["mgr"]["h"])
    assert r.status_code == 200
    d = await fb.doc(db, bid)
    assert d["total_amount"] == pytest.approx(bill) and d["amount_paid"] == pytest.approx(bill) and not d.get("manager_discount")


async def test_mark_done_retry_never_doubles_the_discount(db):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s)
    # the discount goes on first; a retry of the same request finds it already there
    from app.services.booking_adjust_service import BookingAdjustService

    actor = {"id": s["mgr"]["id"], "role": "manager", "center": s["center_id"]}
    await BookingAdjustService(db).add_discount(bid, 9, "Paid less at the door", actor, scope="visit")
    await BookingAdjustService(db).add_discount(bid, 9, "Paid less at the door", actor, scope="visit")  # same request, same key
    d = await fb.doc(db, bid)
    assert d["manager_discount"] == 9 and d["total_amount"] == pytest.approx(bill - 9)  # the same request twice = one discount
    assert await db.booking_adjustments.count_documents({"booking_id": bid, "kind": "discount", "ledger_event": {"$ne": True}}) == 1


# ------------------------------------------------------------------ Complete For Captain — ONE transaction


@pytest.mark.parametrize("who", ["manager", "admin"])
async def test_complete_for_captain_with_a_discount_is_one_transaction_on_the_discounted_bill(db, who):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s, captain_stage="captain_on_the_way")
    headers = s["mgr"]["h"] if who == "manager" else (await h.admin(db))["h"]
    async with h.client() as c:
        r = await c.post(
            f"{BOOKINGS}/{bid}/complete-for-captain",
            json={"reason": "His phone died at the door", "payment": "cash", "discount_amount": 9, "discount_reason": "Customer paid less"}, headers=headers,
        )
    assert r.status_code == 200, r.text
    d = await fb.doc(db, bid)
    assert d["status"] == "completed" and d["manager_discount"] == 9 and d["total_amount"] == pytest.approx(bill - 9)
    assert d["amount_paid"] == pytest.approx(bill - 9) and d["paid_cash"] == pytest.approx(bill - 9)
    assert (d.get("captain_cash_collected") or 0) == 0
    assert await _no_wallet_rows(db, bid) == 0


async def test_complete_for_captain_discount_and_completion_roll_back_together(db, monkeypatch):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s, captain_stage="captain_on_the_way")

    async def boom(*a, **k):
        raise RuntimeError("payment write failed")

    monkeypatch.setattr(MoneyService, "apply_payment", boom)
    async with h.client() as c:
        r = await c.post(
            f"{BOOKINGS}/{bid}/complete-for-captain",
            json={"reason": "His phone died at the door", "payment": "cash", "discount_amount": 9}, headers=s["mgr"]["h"],
        )
    assert r.status_code == 500  # the payment write failed: the whole commit — discount included — is rolled back
    d = await fb.doc(db, bid)
    assert d["status"] == "captain_on_the_way" and not d.get("manager_discount") and d["total_amount"] == pytest.approx(bill)
    assert await db.booking_adjustments.count_documents({"booking_id": bid, "kind": "discount", "ledger_event": {"$ne": True}}) == 0


async def test_complete_for_captain_saying_how_is_judged_on_the_discounted_amount(db):
    """A visit whose whole due is discounted away needs no 'how was it paid' answer; the old rule judged the pre-discount due."""
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s, captain_stage="captain_on_the_way")
    async with h.client() as c:
        r = await c.post(f"{BOOKINGS}/{bid}/complete-for-captain", json={"reason": "His phone died at the door", "discount_amount": 9}, headers=s["mgr"]["h"])
    assert r.status_code == 400 and "still to be collected" in r.text  # ₹bill-9 is still due: say how
    assert f"{bill - 9:g}" in r.text


# ------------------------------------------------------------------ RBAC


async def test_customers_and_captains_cannot_use_the_staff_discount_fields(db):
    s = await fb.rig(db)
    bid, _ = await _today_job(db, s)
    async with h.client() as c:
        for headers in (s["cu"]["h"], s["cap"]["h"]):
            assert (await c.post(f"{BOOKINGS}/{bid}/mark-done", json={"discount_amount": 5}, headers=headers)).status_code == 403
            assert (await c.post(f"{BOOKINGS}/{bid}/complete-for-captain", json={"reason": "Nothing to see", "discount_amount": 5}, headers=headers)).status_code == 403
            assert (await c.post(f"{BOOKINGS}/manager-quick", json={"discount_amount": 5}, headers=headers)).status_code in (403, 422)
    assert not (await fb.doc(db, bid)).get("manager_discount")


async def test_a_manager_of_another_center_cannot_discount_through_mark_done(db):
    s = await fb.rig(db)
    other = await fb.rig(db)
    bid, _ = await _today_job(db, s)
    async with h.client() as c:
        r = await c.post(f"{BOOKINGS}/{bid}/mark-done", json={"discount_amount": 5}, headers=other["mgr"]["h"])
    assert r.status_code in (403, 404)
    assert not (await fb.doc(db, bid)).get("manager_discount")


async def test_the_public_booking_request_has_no_discount_field_the_staff_one_has():
    assert "discount_amount" not in QuickBookingRequest.model_fields
    assert "discount_amount" in ManagerQuickBookingRequest.model_fields


# ------------------------------------------------------------------ a new staff booking, admin and manager


async def _quick_body(db, s: dict, phone: str, **extra) -> dict:
    return {
        "customer_name": "Walk In Wanda", "customer_phone": phone,
        "address": {"line1": f"{phone} Discount Lane, Indore", "pincode": s["pin"]},
        "lines": [{"vehicle_type": await get_hatchback_type_id(db), "quantity": 1, "service_ids": [await get_star_wash_service_id(db)]}],
        "scheduled_date": s["when"], "scheduled_slot": s["keys"][0], "payment_method": "cash", **extra,
    }


@pytest.mark.parametrize("who", ["manager", "admin"])
async def test_a_new_staff_booking_with_a_discount(db, cleanup, who):
    s = await fb.rig(db)
    phone = "9777700961" if who == "manager" else "9777700962"
    cleanup.append(("users", {"phone": phone}))
    cleanup.append(("bookings", {"customer_phone": phone}))
    cleanup.append(("addresses", {"line1": {"$regex": "Discount Lane"}}))
    headers = s["mgr"]["h"] if who == "manager" else (await h.admin(db))["h"]
    extra = {"service_center_id": s["center_id"]} if who == "admin" else {}
    async with h.client() as c:
        base = await c.post(f"{BOOKINGS}/quote", json={"lines": [{"vehicle_type": await get_hatchback_type_id(db), "quantity": 1, "service_ids": [await get_star_wash_service_id(db)]}],
                                                       "customer_phone": phone, "service_center_id": s["center_id"]}, headers=headers)
        r = await c.post(f"{BOOKINGS}/manager-quick", json=await _quick_body(db, s, phone, discount_amount=9, discount_reason="Regular customer", **extra), headers=headers)
    assert r.status_code == 200, r.text
    ids = [b["id"] for b in r.json()["data"]["bookings"]]
    d = await fb.doc(db, ids[0])
    assert d["manager_discount"] == 9 and d["status"] in ("pending", "assigned", "confirmed")
    if base.status_code == 200:
        assert d["total_amount"] == pytest.approx(base.json()["data"]["total_amount"] - 9)
    assert await _no_wallet_rows(db, ids[0]) == 0
    assert r.json()["data"].get("discount_applied") == 9


async def test_a_staff_booking_with_too_big_a_discount_is_still_created_and_says_why(db, cleanup):
    s = await fb.rig(db)
    phone = "9777700963"
    cleanup.append(("users", {"phone": phone}))
    cleanup.append(("bookings", {"customer_phone": phone}))
    cleanup.append(("addresses", {"line1": {"$regex": "Discount Lane"}}))
    async with h.client() as c:
        r = await c.post(f"{BOOKINGS}/manager-quick", json=await _quick_body(db, s, phone, discount_amount=99999), headers=s["mgr"]["h"])
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data.get("discount_error") and "can't be more than the bill" in data["discount_error"]
    assert not (await fb.doc(db, data["bookings"][0]["id"])).get("manager_discount")


# ------------------------------------------------------------------ Log A Done Job — both roles


@pytest.mark.parametrize("who", ["manager", "admin"])
async def test_log_a_done_job_honours_the_discount_for_both_roles(db, cleanup, who):
    s = await fb.rig(db)
    phone = "9777700964" if who == "manager" else "9777700965"
    cleanup.append(("users", {"phone": phone}))
    cleanup.append(("bookings", {"customer_phone": phone}))
    cleanup.append(("addresses", {"line1": {"$regex": "Logged Lane"}}))
    headers = s["mgr"]["h"] if who == "manager" else (await h.admin(db))["h"]
    yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    body = {
        "customer_name": "Walk In Wanda", "customer_phone": phone, "address_line": "Logged Lane 7, Vijay Nagar",
        "lines": [{"vehicle_type": await get_hatchback_type_id(db), "quantity": 1, "service_ids": [await get_star_wash_service_id(db)]}],
        "scheduled_date": yesterday, "service_time": "10:30", "send_whatsapp": False, "discount_amount": 9, "payment_method": "cash",
        **({"service_center_id": s["center_id"]} if who == "admin" else {}),
    }
    async with h.client() as c:
        plain = await c.post(f"{BOOKINGS}/manager-log-completed", json={**body, "discount_amount": 0, "customer_phone": phone}, headers=headers)
        assert plain.status_code == 200, plain.text
        bill = (await fb.doc(db, plain.json()["data"]["bookings"][0]["id"]))["total_amount"]
        await db.bookings.delete_many({"customer_phone": phone})
        r = await c.post(f"{BOOKINGS}/manager-log-completed", json=body, headers=headers)
    assert r.status_code == 200, r.text
    d = await fb.doc(db, r.json()["data"]["bookings"][0]["id"])
    assert d["manager_discount"] == 9 and d["total_amount"] == pytest.approx(bill - 9)
    assert d["amount_paid"] == pytest.approx(bill - 9) and d["paid_cash"] == pytest.approx(bill - 9)  # received = the discounted bill
    assert await _no_wallet_rows(db, str(d["_id"])) == 0


# ------------------------------------------------------------------ the captain's shortfall at the door


async def test_captain_shortfall_discount_then_collect_the_discounted_amount(db):
    await db.settings.delete_many({"key": "pricing_config"})
    s = await fb.rig(db)
    bid, due = await _job(db, s)
    # the customer is giving ₹9 less than the screen says: the captain adds the shortfall, THEN collects what is now due
    shortfall = 9
    res = await _give(db, s, bid, shortfall)
    assert res["amount_due_after"] == pytest.approx(due - shortfall)
    await PaymentService(db).captain_collect_cash(bid, s["cap"]["id"], due - shortfall)
    d = await fb.doc(db, bid)
    assert d["total_amount"] == pytest.approx(due - shortfall) and d["amount_paid"] == pytest.approx(due - shortfall)
    assert d["paid_cash"] == pytest.approx(due - shortfall) and d["captain_cash_collected"] == pytest.approx(due - shortfall)
    assert bm.amount_due(d) == 0 and await _no_wallet_rows(db, bid) == 0


async def test_captain_shortfall_above_the_limit_is_refused_and_no_wrong_cash_is_taken(db):
    s = await fb.rig(db)
    await _limit(db, 5)
    bid, due = await _job(db, s)
    from app.core.exceptions import BadRequestException

    with pytest.raises(BadRequestException):
        await _give(db, s, bid, 9)  # ask the manager for the rest
    d = await fb.doc(db, bid)
    assert not d.get("manager_discount") and bm.amount_due(d) == pytest.approx(due)
    await _limit(db, 20)


async def test_captain_cannot_discount_a_gateway_paid_visit(db):
    """Prepaid online through the gateway = real money: nothing is owed at the door, so the on-the-spot block never opens."""
    s = await fb.rig(db)
    bid, _ = await _job(db, s)
    await fb.pay_online(db, bid, gateway=True)  # the customer paid the whole bill online
    state = await __import__("app.services.booking_adjust_service", fromlist=["x"]).BookingAdjustService(db).captain_discount_state([await fb.doc(db, bid)])
    assert state["can_give"] is False
