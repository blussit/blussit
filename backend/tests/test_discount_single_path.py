"""12-21 (money single-source S1.5 + D7): a discount is built in ONE place. Give Discount (manager / admin), the captain's
on-the-spot discount and an admin edit all call the same pure helpers (`money_after_discount`, `discount_stamp`,
`discount_cap_message`) and the two per-car writers share `_discount_car` / `_discount_row`. The numbers on the booking
are identical whichever door the discount came in by, and the SERVER (`discountable`, `discount_*_open` on every staff
row) is the only authority for the cap — the browser no longer restates it."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from bson import ObjectId

from app.schemas.booking_adjust_schema import AdminBookingEditRequest, BookingDiscountRequest, CaptainDiscountRequest
from app.services import booking_money as bm
from app.services.booking_admin_edit_service import BookingAdminEditService
from app.services.booking_adjust_service import (
    BookingAdjustService, discount_cap_message, discount_state, discount_stamp, discountable_rupees, money_after_discount,
)
from app.services.booking_service import BookingService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h

pytestmark = pytest.mark.asyncio

AMOUNT = 15


async def _complete(db, s: dict, booking_id: str) -> None:
    await db.bookings.update_one({"_id": ObjectId(booking_id)}, {"$set": {
        "captain_id": s["cap"]["id"], "status": "service_started", "vehicle_verified": True,
        "service_started_at": datetime.now(timezone.utc) - timedelta(minutes=30),
    }})
    await BookingService(db).capture_after_photo_and_complete(booking_id, await fb.hb.snap(db, s["cap"]["id"], "after"), s["cap"]["id"])


async def _job(db, s: dict, index: int) -> str:
    """A completed job that still owes cash — each on its own slot so three can exist on one rig."""
    b = await fb.book(db, s["cu"], s["when"], s["keys"][index])
    await _complete(db, s, b["id"])
    return b["id"]


async def _admin(db) -> dict:
    a = await h.admin(db)
    return {"id": a["id"], "role": "admin"}


async def test_the_same_discount_gives_the_same_numbers_through_every_door(db):
    s = await fb.rig(db)
    ids = [await _job(db, s, i) for i in range(3)]
    before = [await fb.doc(db, i) for i in ids]
    # identical jobs: same service, same bill
    assert len({bm.total_of(d) for d in before}) == 1

    admin = await _admin(db)
    svc = BookingAdjustService(db)
    # 1) Give Discount (admin)
    await svc.set_discount(ids[0], BookingDiscountRequest(amount=AMOUNT, reason="Customer asked for a price match"), admin)
    # 2) the admin edit
    await BookingAdminEditService(db).edit(ids[1], AdminBookingEditRequest(reason="Corrected after the customer called", manager_discount=AMOUNT), admin)
    # 3) the captain, on the spot
    await svc.captain_discount(ids[2], CaptainDiscountRequest(amount=AMOUNT, idempotency_key="single-path-1"), {"id": s["cap"]["id"], "role": "captain", "center": s["center_id"]})

    after = [await fb.doc(db, i) for i in ids]
    for b, a in zip(before, after):
        assert a["manager_discount"] == AMOUNT
        assert a["total_amount"] == pytest.approx(b["total_amount"] - AMOUNT)
        assert a["platform_earning"] == pytest.approx(b["platform_earning"] - AMOUNT)
        assert a["captain_earning"] == b["captain_earning"]
        assert a["discount_amount"] == pytest.approx(r2(b.get("discount_amount")) + AMOUNT)
        assert bm.amount_due(a) == pytest.approx(bm.amount_due(b) - AMOUNT)
    # the discount-derived money fields agree across the three doors
    keys = ("manager_discount", "total_amount", "platform_earning", "discount_amount", "amount_due", "payment_status", "amount_paid", "wallet_applied")
    shapes = [{k: round(float(a.get(k)), 2) if isinstance(a.get(k), (int, float)) else a.get(k) for k in keys} for a in after]
    assert shapes[0] == shapes[1] == shapes[2]
    # nothing reached any customer wallet, whichever door
    assert await fb.balance(db, s["cu"]["id"]) == 0
    # every door left exactly one history row for its booking
    for i in ids:
        rows = await db.booking_adjustments.find({"booking_id": i}).to_list(None)
        assert len(rows) == 1 and (rows[0].get("wallet_credit") or 0) == 0


def r2(v) -> float:
    return round(float(v or 0), 2)


async def test_the_pure_helpers_are_the_formula_every_door_uses():
    car = {"manager_discount": 10, "total_amount": 200.0, "platform_earning": 120.0, "captain_discount": 8, "subtotal": 250.0}
    # raising the discount by ₹15 drops the bill and the platform's share by the same ₹15 (the captain's earning is untouched)
    assert money_after_discount(car, 25) == {"total_amount": 185.0, "platform_earning": 105.0}
    # an admin edit that also moved other lines passes the new total and the captain's earning change
    assert money_after_discount(car, 25, total_new=190.0, earning_delta=4.0) == {"total_amount": 190.0, "platform_earning": 120.0 + (190.0 - 200.0) - 4.0}
    when = datetime.now(timezone.utc)
    stamp = discount_stamp(car, 5, by="u1", when=when, reason="why")
    assert stamp["manager_discount"] == 5.0 and stamp["manager_discount_by"] == "u1" and stamp["manager_discount_reason"] == "why"
    assert stamp["captain_discount"] == 5.0  # the part the captain gave can never exceed the discount
    assert "captain_discount" not in discount_stamp(car, 9, by="u1", when=when, reason="why")
    assert discount_cap_message(120) == "The discount can't be more than the bill (₹120)."


async def test_the_cap_message_is_the_same_for_give_discount_and_the_admin_edit(db):
    s = await fb.rig(db)
    bid = (await fb.book(db, s["cu"], s["when"], s["keys"][0]))["id"]
    doc = await fb.doc(db, bid)
    cap = discountable_rupees(doc)
    admin = await _admin(db)
    with pytest.raises(Exception) as give:
        await BookingAdjustService(db).set_discount(bid, BookingDiscountRequest(amount=cap + 1, reason="Customer asked for a price match"), admin)
    with pytest.raises(Exception) as edit:
        await BookingAdminEditService(db).edit(bid, AdminBookingEditRequest(reason="Corrected after the customer called", manager_discount=cap + 1), admin)
    assert str(give.value) == str(edit.value) == discount_cap_message(cap)


async def test_staff_rows_carry_the_servers_discount_rule_and_customers_and_captains_never_see_it(db):
    s = await fb.rig(db)
    bid = (await fb.book(db, s["cu"], s["when"], s["keys"][0]))["id"]
    await fb.assign(db, bid, s)
    doc = await fb.doc(db, bid)
    async with h.client() as c:
        staff = (await c.get(f"/api/v1/bookings/{bid}", headers=s["mgr"]["h"])).json()["data"]
        mine = (await c.get(f"/api/v1/bookings/{bid}", headers=s["cu"]["h"])).json()["data"]
        job = (await c.get(f"/api/v1/bookings/{bid}", headers=s["cap"]["h"])).json()["data"]
    assert staff["discountable"] == discountable_rupees(doc) > 0
    assert staff["discount_admin_open"] is True and staff["discount_manager_open"] is True
    for view in (mine, job):
        for key in ("discountable", "discount_admin_open", "discount_manager_open"):
            assert key not in view


async def test_a_completed_booking_is_open_to_an_admin_only_and_a_cancelled_one_to_nobody(db):
    s = await fb.rig(db)
    done = await fb.doc(db, await _job(db, s, 0))
    state = discount_state(done)
    assert state["discount_admin_open"] is True and state["discount_manager_open"] is False and state["discountable"] > 0
    cancelled = {**done, "status": "cancelled"}
    assert discount_state(cancelled)["discount_admin_open"] is False and discount_state(cancelled)["discount_manager_open"] is False
    assert discount_state({**done, "is_deleted": True})["discount_admin_open"] is False
    # the tip and a carried wallet debt are never discountable (the same rule as before, now only here)
    assert discountable_rupees({"total_amount": 200, "manager_discount": 0, "tip_amount": 30, "wallet_due_carried": 20}) == 150


async def test_the_browser_no_longer_restates_the_discount_rule():
    root = Path(__file__).resolve().parents[2] / "frontend" / "src"
    text = (root / "lib" / "bookingActions.ts").read_text()
    assert "wallet_due_carried" not in text and "tip_amount" not in text  # the cap formula is gone
    assert "discountable" in text and "discount_admin_open" in text and "discount_manager_open" in text
    assert "wallet_due_carried" not in (root / "components" / "shared" / "DiscountDialog.tsx").read_text()
