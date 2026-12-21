"""The captain's "Add Discount" on the final payment page (12-20): a small on-the-spot discount, given BEFORE he takes the
money, through the same money path as a manager's discount. Whole rupees, capped per visit by the admin's
`captain_onspot_discount_limit` (default ₹20, 0 = off), only the assigned captain, only a completed job that still owes
cash, idempotent per tap, counted under the captain in Discounts Given."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId
from httpx import ASGITransport, AsyncClient

from app.core.exceptions import BadRequestException, NotFoundException
from app.schemas.booking_adjust_schema import BookingDiscountRequest, CaptainDiscountRequest
from app.schemas.pricing_schema import PricingConfigRequest
from app.services import booking_money as bm
from app.services.booking_adjust_service import BookingAdjustService
from app.services.booking_service import BookingService
from app.services.discount_report_service import report
from app.services.payment_service import PaymentService
from app.services.pricing_service import PricingService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h

pytestmark = pytest.mark.asyncio


async def _complete(db, s: dict, booking_id: str) -> None:
    await db.bookings.update_one({"_id": ObjectId(booking_id)}, {"$set": {
        "captain_id": s["cap"]["id"], "status": "service_started", "vehicle_verified": True,
        "service_started_at": datetime.now(timezone.utc) - timedelta(minutes=30),
    }})
    await BookingService(db).capture_after_photo_and_complete(booking_id, await fb.hb.snap(db, s["cap"]["id"], "after"), s["cap"]["id"])


async def _job(db, s: dict) -> tuple[str, float]:
    """A completed job that still owes cash. Returns (id, due)."""
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await _complete(db, s, b["id"])
    return b["id"], bm.amount_due(await fb.doc(db, b["id"]))


_n = iter(range(1, 10_000))


def _req(amount: int, key: str | None = None, **kw) -> CaptainDiscountRequest:
    return CaptainDiscountRequest(amount=amount, idempotency_key=key or f"tap-{next(_n):05d}", **kw)


def _cap(s: dict) -> dict:
    return {"id": s["cap"]["id"], "role": "captain", "center": s["center_id"]}


async def _give(db, s, booking_id: str, amount: int, key: str | None = None, **kw) -> dict:
    return await BookingAdjustService(db).captain_discount(booking_id, _req(amount, key, **kw), _cap(s))


async def _limit(db, value: int) -> None:
    await PricingService(db).set_pricing_config(5.0, 40.0, captain_onspot_discount_limit=value)


async def test_the_default_limit_is_read_from_code_until_an_admin_sets_one(db):
    await db.settings.delete_many({"key": "pricing_config"})
    assert await PricingService(db).captain_onspot_discount_limit() == 20
    assert (await PricingService(db).get_pricing_config())["captain_onspot_discount_limit"] == 20
    assert await db.settings.count_documents({"key": "pricing_config"}) == 0  # reading it never writes it
    await _limit(db, 35)
    assert await PricingService(db).captain_onspot_discount_limit() == 35
    # saving only the captain-pay fields keeps the stored limit (an older client can't wipe it)
    await PricingService(db).set_pricing_config(6.0, 41.0)
    assert await PricingService(db).captain_onspot_discount_limit() == 35
    await _limit(db, 0)
    assert await PricingService(db).captain_onspot_discount_limit() == 0
    assert PricingConfigRequest(per_km_rate=5, default_captain_service_fee=40, captain_onspot_discount_limit=0).captain_onspot_discount_limit == 0
    with pytest.raises(ValueError):
        PricingConfigRequest(per_km_rate=5, default_captain_service_fee=40, captain_onspot_discount_limit=-1)


async def test_the_captain_gives_a_discount_and_the_cash_he_takes_is_the_new_bill(db):
    await db.settings.delete_many({"key": "pricing_config"})
    s = await fb.rig(db)
    bid, due = await _job(db, s)
    before = await fb.doc(db, bid)

    result = await _give(db, s, bid, 9)
    assert result["amount"] == 9 and result["amount_due_before"] == pytest.approx(due) and result["amount_due_after"] == pytest.approx(due - 9)
    assert result["given"] == 9 and result["remaining"] == 11 and result["already_applied"] is False

    d = await fb.doc(db, bid)
    assert d["manager_discount"] == 9 and d["captain_discount"] == 9 and d["captain_discount_by"] == s["cap"]["id"]
    assert d["total_amount"] == pytest.approx(before["total_amount"] - 9) and bm.amount_due(d) == pytest.approx(due - 9)
    assert d["discount_amount"] == pytest.approx(float(before.get("discount_amount") or 0) + 9)
    # the platform bears it: the captain's per-job earning is exactly what it was
    assert d["platform_earning"] == pytest.approx(before["platform_earning"] - 9) and d["captain_earning"] == before["captain_earning"]
    # one immutable row, an audit entry, history, the customer's in-app note and the manager's notice
    row = await db.booking_adjustments.find_one({"booking_id": bid, "kind": "discount"})
    assert row["actor_role"] == "captain" and row["actor_id"] == s["cap"]["id"] and row["source"] == "captain_onspot"
    assert await db.audit_logs.find_one({"action": "CAPTAIN_GIVE_DISCOUNT", "target_id": bid})
    assert [r for r in (await BookingService(db).get_booking_with_history(bid, s["mgr"]["id"], "manager", s["center_id"]))["status_history"]
            if "on-the-spot discount" in (r.get("note") or "")]
    assert await fb.bell(db, s["cu"]["id"], "Discount Applied")
    note = await fb.bell(db, s["mgr"]["id"], f"Captain Discount — {before['booking_number']}")
    assert note and "gave a ₹9 discount at the door" in note[0]["message"]

    # collecting afterwards: exactly the new due, and the cash he holds IS that number (nothing stale to fix later)
    out = await PaymentService(db).captain_collect_cash(bid, s["cap"]["id"], due - 9)
    assert out["amount"] == pytest.approx(due - 9)
    done = await fb.doc(db, bid)
    assert done["captain_cash_collected"] == pytest.approx(due - 9) and bm.amount_due(done) == 0


async def test_the_cap_is_per_visit_in_total_and_the_admin_can_change_it(db):
    await db.settings.delete_many({"key": "pricing_config"})
    s = await fb.rig(db)
    bid, due = await _job(db, s)
    with pytest.raises(BadRequestException) as exc:
        await _give(db, s, bid, 21)  # default ₹20
    assert "₹20" in exc.value.message
    await _give(db, s, bid, 12)
    with pytest.raises(BadRequestException) as exc:
        await _give(db, s, bid, 9)  # 12 + 9 > 20
    assert "₹8 more" in exc.value.message
    await _give(db, s, bid, 8)
    with pytest.raises(BadRequestException):
        await _give(db, s, bid, 1)
    assert (await fb.doc(db, bid))["captain_discount"] == 20

    await _limit(db, 50)  # the admin raised it
    out = await _give(db, s, bid, 30)
    assert out["given"] == 50 and out["remaining"] == 0


async def test_zero_switches_the_feature_off(db):
    s = await fb.rig(db)
    bid, _due = await _job(db, s)
    await _limit(db, 0)
    with pytest.raises(BadRequestException) as exc:
        await _give(db, s, bid, 5)
    assert "switched off" in exc.value.message
    state = await BookingAdjustService(db).captain_discount_state([await fb.doc(db, bid)])
    assert state["enabled"] is False and state["can_give"] is False and state["remaining"] == 0


async def test_only_the_assigned_captain_and_only_at_the_final_payment(db):
    await db.settings.delete_many({"key": "pricing_config"})
    s = await fb.rig(db)
    other = await h.captain(db, s["center_id"], wallet=500.0)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])

    # not finished yet (it is only booked / assigned): no discount at the door
    await db.bookings.update_one({"_id": ObjectId(b["id"])}, {"$set": {"captain_id": s["cap"]["id"], "status": "assigned"}})
    with pytest.raises(BadRequestException) as exc:
        await _give(db, s, b["id"], 5)
    assert "Finish the service first" in exc.value.message

    await _complete(db, s, b["id"])
    with pytest.raises(NotFoundException):  # someone else's job looks like it doesn't exist
        await BookingAdjustService(db).captain_discount(b["id"], _req(5), {"id": other["id"], "role": "captain", "center": s["center_id"]})
    assert (await fb.doc(db, b["id"])).get("captain_discount") is None

    # cash already taken: nothing left to discount
    due = bm.amount_due(await fb.doc(db, b["id"]))
    await PaymentService(db).captain_collect_cash(b["id"], s["cap"]["id"], due)
    with pytest.raises(BadRequestException) as exc:
        await _give(db, s, b["id"], 5)
    assert "Nothing is due" in exc.value.message
    assert (await fb.doc(db, b["id"])).get("captain_discount") is None


async def test_prepaid_and_plan_covered_visits_get_no_door_discount(db):
    s = await fb.rig(db)
    bid, _due = await _job(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"prepaid_only": True}})
    with pytest.raises(BadRequestException) as exc:
        await _give(db, s, bid, 5)
    assert "prepaid" in exc.value.message
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"prepaid_only": False, "cash_blocked": True}})
    with pytest.raises(BadRequestException) as exc:
        await _give(db, s, bid, 5)
    assert "no cash on service" in exc.value.message
    # a plan wash with nothing due
    b2 = await fb.book(db, s["cu"], s["when"], s["keys"][1])
    await _complete(db, s, b2["id"])
    await db.bookings.update_one({"_id": ObjectId(b2["id"])}, {"$set": {"amount_due": 0, "amount_paid": bm.total_of(await fb.doc(db, b2["id"])), "payment_status": "paid"}})
    with pytest.raises(BadRequestException) as exc:
        await _give(db, s, b2["id"], 5)
    assert "Nothing is due" in exc.value.message


async def test_the_customer_always_pays_something(db):
    s = await fb.rig(db)
    bid, due = await _job(db, s)
    await _limit(db, 1000)
    with pytest.raises(BadRequestException) as exc:
        await _give(db, s, bid, int(due))  # the whole bill
    assert "still pays" in exc.value.message
    out = await _give(db, s, bid, int(due) - 1)  # all but ₹1 is allowed
    assert out["amount_due_after"] == pytest.approx(1)


async def test_a_double_tap_gives_it_once_and_parallel_taps_cannot_pass_the_cap(db):
    await db.settings.delete_many({"key": "pricing_config"})
    s = await fb.rig(db)
    bid, due = await _job(db, s)
    first = await _give(db, s, bid, 10, key="same-tap-0001")
    again = await _give(db, s, bid, 10, key="same-tap-0001")  # the same tap, retried
    assert first["already_applied"] is False and again["already_applied"] is True
    assert (await fb.doc(db, bid))["captain_discount"] == 10
    assert await db.booking_adjustments.count_documents({"booking_id": bid, "kind": "discount"}) == 1

    # two devices, different taps, 6 + 6 against a cap with 10 left: only one can win
    outcomes = await asyncio.gather(
        _give(db, s, bid, 6, key="device-a-0001"), _give(db, s, bid, 6, key="device-b-0001"), return_exceptions=True,
    )
    wins = [o for o in outcomes if isinstance(o, dict)]
    assert len(wins) == 1, outcomes
    d = await fb.doc(db, bid)
    assert d["captain_discount"] == 16 and d["captain_discount"] <= 20 and bm.amount_due(d) == pytest.approx(due - 16)


async def test_discounts_given_counts_it_under_the_captain_and_keeps_the_managers_own(db):
    await db.settings.delete_many({"key": "pricing_config"})
    s = await fb.rig(db)
    bid, due = await _job(db, s)
    admin = await h.admin(db)
    await BookingAdjustService(db).set_discount(
        bid, BookingDiscountRequest(amount=30, reason="Waited a long time for the captain"), {"id": admin["id"], "role": "admin", "center": None},
    )
    await _give(db, s, bid, 10)
    d = await fb.doc(db, bid)
    assert d["manager_discount"] == 40 and d["captain_discount"] == 10  # the whole discount, and the captain's part of it

    now = datetime.now(timezone.utc)
    out = await report(db, {"$gte": now - timedelta(days=1), "$lt": now + timedelta(days=1)}, service_center_id=s["center_id"])
    rows = {r["staff_id"]: r for r in out["by_staff"]}
    assert rows[s["cap"]["id"]]["role"] == "captain" and rows[s["cap"]["id"]]["booking_discount"] == 10
    assert rows[admin["id"]]["booking_discount"] == 30
    assert out["bookings"]["amount"] == 40 and out["total_given"] == 40  # nothing counted twice
    centre = {r["service_center_id"]: r for r in out["by_center"]}[s["center_id"]]
    assert centre["booking_discount"] == 40
    only_captain = await report(db, {"$gte": now - timedelta(days=1), "$lt": now + timedelta(days=1)}, service_center_id=s["center_id"], staff_id=s["cap"]["id"])
    assert only_captain["bookings"]["amount"] == 10


async def test_an_admin_lowering_the_discount_takes_the_captains_part_with_it(db):
    await db.settings.delete_many({"key": "pricing_config"})
    s = await fb.rig(db)
    bid, _due = await _job(db, s)
    await _give(db, s, bid, 10)
    admin = await h.admin(db)
    await BookingAdjustService(db).set_discount(
        bid, BookingDiscountRequest(amount=4, reason="Corrected by the admin"), {"id": admin["id"], "role": "admin", "center": None},
    )
    d = await fb.doc(db, bid)
    assert d["manager_discount"] == 4 and d["captain_discount"] == 4
    await BookingAdjustService(db).set_discount(
        bid, BookingDiscountRequest(amount=0, reason="Removed by the admin"), {"id": admin["id"], "role": "admin", "center": None},
    )
    assert (await fb.doc(db, bid))["captain_discount"] == 0


async def test_the_final_payment_status_tells_the_screen_whether_to_show_the_block(db):
    await db.settings.delete_many({"key": "pricing_config"})
    s = await fb.rig(db)
    bid, due = await _job(db, s)
    st = (await PaymentService(db).captain_check_payment(bid, s["cap"]["id"]))["discount"]
    assert st["can_give"] is True and st["limit"] == 20 and st["remaining"] == 20 and st["given"] == 0 and st["amount_due"] == pytest.approx(due)
    await _give(db, s, bid, 15)
    st = (await PaymentService(db).captain_check_payment(bid, s["cap"]["id"]))["discount"]
    assert st["remaining"] == 5 and st["given"] == 15
    await PaymentService(db).captain_collect_cash(bid, s["cap"]["id"], due - 15)
    st = (await PaymentService(db).captain_check_payment(bid, s["cap"]["id"]))["discount"]
    assert st["can_give"] is False and st["remaining"] == 0


async def test_the_route_is_for_the_assigned_captain_only(db):
    from app.core.security import create_access_token
    from app.main import app

    await db.settings.delete_many({"key": "pricing_config"})
    s = await fb.rig(db)
    bid, due = await _job(db, s)

    def auth(user: dict, role: str) -> dict:
        return {"Authorization": f"Bearer {create_access_token(user['id'], role, {'service_center_id': s['center_id'], 'tv': 0})}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        body = {"amount": 7, "idempotency_key": "route-tap-0001"}
        as_manager = await client.post(f"/api/v1/bookings/{bid}/captain-discount", json=body, headers=auth(s["mgr"], "manager"))
        as_customer = await client.post(f"/api/v1/bookings/{bid}/captain-discount", json=body, headers=auth(s["cu"], "customer"))
        assert as_manager.status_code == 403 and as_customer.status_code in (401, 403)  # a customer's token never gets in
        bad = await client.post(f"/api/v1/bookings/{bid}/captain-discount", json={"amount": 0, "idempotency_key": "route-tap-0002"}, headers=auth(s["cap"], "captain"))
        assert bad.status_code == 422
        ok = await client.post(f"/api/v1/bookings/{bid}/captain-discount", json=body, headers=auth(s["cap"], "captain"))
        assert ok.status_code == 200, ok.text
        assert ok.json()["data"]["amount_due_after"] == pytest.approx(due - 7)
        # the same tap again changes nothing
        again = await client.post(f"/api/v1/bookings/{bid}/captain-discount", json=body, headers=auth(s["cap"], "captain"))
        assert again.status_code == 200 and again.json()["data"]["already_applied"] is True
    assert (await fb.doc(db, bid))["captain_discount"] == 7
