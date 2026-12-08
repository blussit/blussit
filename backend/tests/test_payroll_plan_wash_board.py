"""A plan-covered wash a captain did stays on his board (Commissions + My Pay) with a
manager-set amount, through every later edit of the completed booking."""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services import booking_money as bm
from app.services.booking_service import BookingService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.payroll_helpers import API, dues, make_payroll, rig

pytestmark = pytest.mark.asyncio


async def plan_wash(db, s) -> dict:
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await db.bookings.update_one({"_id": ObjectId(b["id"])}, {"$set": {
        "subscription_id": "sub1", "subtotal": 1000.0, "discount_amount": 1000.0, "manager_discount": 0.0, "total_amount": 0.0,
        "travel_charge": 0.0, "wallet_due_carried": 0.0, "tip_amount": 0.0, "amount_due": 0.0, "captain_id": s["cap"]["id"],
        "status": "service_started", "vehicle_verified": True, "service_started_at": datetime.now(timezone.utc) - timedelta(minutes=30),
    }})
    await BookingService(db).capture_after_photo_and_complete(b["id"], await fb.hb.snap(db, s["cap"]["id"], "after"), s["cap"]["id"])
    return await fb.doc(db, b["id"])


async def board(c, s, month=None):
    """What the captain sees on his own board, and what the manager sees."""
    me = (await c.get(f"{API}/me", headers=s["cap"]["h"])).json()["data"]
    mgr = (await c.get(f"{API}/captains/{s['cap']['id']}/commissions", headers=s["mgr"]["h"])).json()["data"]
    return me["commissions"], mgr


async def test_a_zero_value_plan_wash_shows_on_the_captains_board_not_set_then_with_the_managers_amount_and_after_edits(db):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 50})
        d = await plan_wash(db, s)
        bid = str(d["_id"])
        assert d["total_amount"] == 0 and bm.plan_covered_base_paise(d) == 100000
        mine, theirs = await board(c, s)
        assert [r["booking_id"] for r in mine] == [bid] == [r["booking_id"] for r in theirs]
        assert mine[0]["not_set"] is True and mine[0]["plan_covered"] is True
        # The manager adds the commission by hand.
        assert (await c.put(f"{API}/bookings/{bid}/commission", json={"amount_paise": 15000, "reason": "Plan wash"}, headers=s["mgr"]["h"])).status_code == 200
        mine, _ = await board(c, s)
        assert mine[0]["amount_paise"] == 15000 and mine[0]["not_set"] is False
        assert await dues(db, s["cap"]["id"]) == 15000
        # Edited after completion in every way staff can: admin edit (notes, price), discount, tip — still on the board with the same amount.
        r = await c.patch(f"/api/v1/admin/bookings/{bid}", json={"admin_notes": "checked", "reason": "Note for the record"}, headers=s["admin"]["h"])
        assert r.status_code == 200, r.text
        r = await c.patch(f"/api/v1/admin/bookings/{bid}", json={"tip_amount": 50, "tip_method": "cash", "reason": "Customer tipped"}, headers=s["admin"]["h"])
        assert r.status_code == 200, r.text
        r = await c.patch(f"/api/v1/admin/bookings/{bid}", json={"customer_notes": "x", "reason": "Fix the note"}, headers=s["admin"]["h"])
        assert r.status_code == 200, r.text
        mine, theirs = await board(c, s)
        assert [x["booking_id"] for x in mine] == [bid] and mine[0]["amount_paise"] == 15000 and mine[0]["not_set"] is False
        assert theirs[0]["amount_paise"] == 15000
        d = await fb.doc(db, bid)
        assert d["commission_state"] == "accrued" and d["commission_captain_id"] == s["cap"]["id"]
        assert await dues(db, s["cap"]["id"]) == 15000


async def test_a_plan_wash_that_missed_its_commission_posting_still_shows_up_and_can_be_set(db):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 50})
        d = await plan_wash(db, s)
        bid = str(d["_id"])
        # As if a path had completed / edited it without running the commission sync.
        await db.bookings.update_one({"_id": d["_id"]}, {"$unset": {"commission_captain_id": "", "commission_state": ""}, "$set": {"commission_posted_paise": 0}})
        mine, theirs = await board(c, s)
        assert [r["booking_id"] for r in mine] == [bid] == [r["booking_id"] for r in theirs]
        assert mine[0]["not_set"] is True and mine[0]["plan_covered"] is True and mine[0]["amount_paise"] == 0
        assert (await c.put(f"{API}/bookings/{bid}/commission", json={"amount_paise": 12000, "reason": "Plan wash"}, headers=s["mgr"]["h"])).status_code == 200
        mine, _ = await board(c, s)
        assert mine[0]["amount_paise"] == 12000 and mine[0]["not_set"] is False
        assert await dues(db, s["cap"]["id"]) == 12000
        d = await fb.doc(db, bid)
        assert d["commission_captain_id"] == s["cap"]["id"] and d["commission_state"] == "accrued"
