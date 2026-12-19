"""An admin who sends a booking BACK (in progress / done → Pending or Assigned)
found something wrong, so the old captain must not stay fixed on it: Pending
releases him (money reversed, progress archived, stock returned, the job is
assignable again — by the manager AND the admin — even though its slot has
passed); Assigned keeps him but starts the job over. A multi-car visit moves
together."""
from datetime import timedelta

import pytest
from bson import ObjectId

from app.core.exceptions import ForbiddenException, NotFoundException
from app.schemas.booking_adjust_schema import AdminBookingEditRequest
from app.schemas.booking_schema import BookingAssignCaptainRequest, ReassignCaptainRequest
from app.services.booking_admin_edit_service import BookingAdminEditService
from app.services.booking_service import BookingService
from app.utils.timezone import now_ist
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h

pytestmark = pytest.mark.asyncio


async def edit(db, booking_id, reason="Something was wrong with this job", **fields):
    a = await h.admin(db)
    return await BookingAdminEditService(db).edit(booking_id, AdminBookingEditRequest(reason=reason, **fields), {"id": a["id"], "role": "admin"})


async def in_progress(db, booking_id, captain_id, **extra):
    """The captain is mid-job: heading, verified, started, with a before photo."""
    now = now_ist()
    await db.bookings.update_one({"_id": ObjectId(booking_id)}, {"$set": {
        "status": "service_started", "captain_id": captain_id, "heading_at": now, "vehicle_verified": True, "vehicle_verified_at": now,
        "arrival_location": {"latitude": 22.7, "longitude": 75.8}, "service_started_at": now,
        "before_photo": {"image_url": "https://x.test/before.jpg", "latitude": 22.7, "longitude": 75.8, "captured_at": now},
        "captain_start_stage": "late", "late_penalty_pct": 10, **extra,
    }})


async def test_revert_to_pending_releases_the_captain_and_keeps_the_evidence(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    await in_progress(db, b["id"], s["cap"]["id"])
    out = await edit(db, b["id"], status="pending", force_status=True)

    back = await fb.doc(db, b["id"])
    assert back["status"] == "pending" and back["captain_id"] is None
    assert back["assigned_at"] is None and back["estimated_start_at"] is None
    assert back["vehicle_verified"] is False and back["heading_at"] is None and back["service_started_at"] is None
    assert back["before_photo"] is None and back["captain_start_stage"] is None and back["late_penalty_pct"] == 0
    assert s["cap"]["id"] in back["previous_captain_ids"]
    # nothing is lost: the photo, times and who/when/why are archived on the booking
    archive = back["progress_archive"][-1]
    assert archive["captain_id"] == s["cap"]["id"] and archive["before_photo"]["image_url"] == "https://x.test/before.jpg"
    assert archive["from_status"] == "service_started" and archive["to_status"] == "pending" and archive["released"] is True
    assert archive["reverted_by"] and archive["reverted_at"]
    assert any(c["field"] == "captain_released" for c in out["changes"])
    # the old captain and the manager are told
    assert await fb.bell(db, s["cap"]["id"], "Job Changed")
    assert await fb.bell(db, s["mgr"]["id"], f"Needs A New Captain — {back['booking_number']}")
    assert await db.booking_status_history.count_documents({"booking_id": b["id"]}) >= 1


async def test_released_job_can_be_assigned_by_manager_and_by_admin_even_after_its_slot(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    await in_progress(db, b["id"], s["cap"]["id"])
    # the slot is long gone (the job ran last week)
    gone = now_ist() - timedelta(days=3)
    await db.bookings.update_one({"_id": ObjectId(b["id"])}, {"$set": {"slot_start": gone, "slot_end": gone + timedelta(hours=3)}})
    await edit(db, b["id"], status="pending", force_status=True)
    svc = BookingService(db)
    other = await h.captain(db, s["center_id"], wallet=500.0)

    # manager of this center
    done = await svc.assign_captain(b["id"], BookingAssignCaptainRequest(captain_id=other["id"]), s["mgr"]["id"], "manager", s["center_id"])
    assert done["status"] == "assigned" and done["captain_id"] == other["id"]
    # admin can move it again (reassign) — any center
    third = await h.captain(db, s["center_id"], wallet=500.0)
    admin = await h.admin(db)
    again = await svc.reassign_captain(b["id"], ReassignCaptainRequest(captain_id=third["id"]), admin["id"], "admin", None)
    assert again["captain_id"] == third["id"]
    # and the admin can assign a released job outright too
    b2 = await fb.book(db, s["cu"], s["when"], s["keys"][1])
    await fb.assign(db, b2["id"], s)
    await in_progress(db, b2["id"], s["cap"]["id"])
    await db.bookings.update_one({"_id": ObjectId(b2["id"])}, {"$set": {"slot_start": gone, "slot_end": gone + timedelta(hours=3)}})
    await edit(db, b2["id"], status="pending", force_status=True)
    mine = await svc.assign_captain(b2["id"], BookingAssignCaptainRequest(captain_id=other["id"]), admin["id"], "admin", None)
    assert mine["captain_id"] == other["id"]


async def test_an_ordinary_expired_booking_is_still_refused(db):
    """The slot-passed exception is only for a job an admin sent back."""
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    gone = now_ist() - timedelta(days=3)
    await db.bookings.update_one({"_id": ObjectId(b["id"])}, {"$set": {"slot_start": gone, "slot_end": gone + timedelta(hours=3)}})
    with pytest.raises(Exception) as exc:
        await fb.assign(db, b["id"], s)
    assert "already passed" in str(exc.value)


async def test_revert_of_a_done_job_reverses_the_captains_money(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    await fb.pay_online(db, b["id"])
    start = await db.captain_wallets.find_one({"captain_id": s["cap"]["id"]})
    await edit(db, b["id"], status="completed", force_status=True)
    earned = await db.captain_wallets.find_one({"captain_id": s["cap"]["id"]})
    assert earned["balance"] > start["balance"]
    await edit(db, b["id"], status="pending", force_status=True)
    back = await fb.doc(db, b["id"])
    assert back["status"] == "pending" and back["captain_id"] is None and back["completed_at"] is None
    wallet = await db.captain_wallets.find_one({"captain_id": s["cap"]["id"]})
    assert round(wallet["balance"], 2) == round(start["balance"], 2)


async def test_late_start_penalty_goes_back_with_the_released_captain(db):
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
    await edit(db, b["id"], status="pending", force_status=True)
    back = await fb.doc(db, b["id"])
    assert back["late_penalty_amount"] == 0
    assert round(back["captain_earning"], 2) == round(float(before.get("captain_earning") or 0), 2)
    assert round(back["platform_earning"], 2) == round(float(before.get("platform_earning") or 0), 2)


async def test_revert_to_assigned_keeps_the_captain_but_starts_the_job_over(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    await in_progress(db, b["id"], s["cap"]["id"])
    out = await edit(db, b["id"], status="assigned", force_status=True)
    back = await fb.doc(db, b["id"])
    assert back["status"] == "assigned" and back["captain_id"] == s["cap"]["id"]
    assert back["assigned_at"] and back["estimated_start_at"]
    assert back["vehicle_verified"] is False and back["before_photo"] is None and back["service_started_at"] is None
    assert back["progress_archive"][-1]["released"] is False and back["progress_archive"][-1]["before_photo"]
    assert any(c["field"] == "progress_reset" for c in out["changes"])
    assert await fb.bell(db, s["cap"]["id"], "Job Sent Back")
    # reassigning to somebody else is open to the manager
    other = await h.captain(db, s["center_id"], wallet=500.0)
    moved = await BookingService(db).reassign_captain(
        b["id"], ReassignCaptainRequest(captain_id=other["id"]), s["mgr"]["id"], "manager", s["center_id"],
    )
    assert moved["captain_id"] == other["id"]


async def test_pending_with_a_named_captain_is_refused(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    await in_progress(db, b["id"], s["cap"]["id"])
    other = await h.captain(db, s["center_id"], wallet=500.0)
    with pytest.raises(Exception) as exc:
        await edit(db, b["id"], status="pending", force_status=True, captain_id=other["id"])
    assert "Pending means no captain" in str(exc.value)
    assert (await fb.doc(db, b["id"]))["status"] == "service_started"


async def test_stock_the_captain_took_out_goes_back(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    item = await db.inventory.insert_one({"service_center_id": s["center_id"], "name": "Shampoo", "quantity_available": 5, "is_deleted": False})
    await in_progress(db, b["id"], s["cap"]["id"], equipment_used=[{"inventory_item_id": str(item.inserted_id), "quantity": 2}])
    await edit(db, b["id"], status="pending", force_status=True)
    assert (await db.inventory.find_one({"_id": item.inserted_id}))["quantity_available"] == 7
    assert (await fb.doc(db, b["id"]))["equipment_used"] == []


async def test_a_multi_car_visit_goes_back_together(db):
    s = await fb.rig(db)
    async with h.client() as c:
        _gid, ids = await h.group(c, db, s["cu"], s["when"], s["keys"][0], cars=2)
    await BookingService(db).assign_captain(
        ids[0], BookingAssignCaptainRequest(captain_id=s["cap"]["id"]), s["mgr"]["id"], "manager", s["center_id"],
    )
    for i in ids:
        await in_progress(db, i, s["cap"]["id"])
    await edit(db, ids[0], status="pending", force_status=True)
    for i in ids:
        car = await fb.doc(db, i)
        assert car["status"] == "pending" and car["captain_id"] is None and car["before_photo"] is None
        assert car["progress_archive"][-1]["from_status"] == "service_started"
    # one assignment hands the whole visit to a new captain
    other = await h.captain(db, s["center_id"], wallet=500.0)
    await BookingService(db).assign_captain(
        ids[1], BookingAssignCaptainRequest(captain_id=other["id"]), s["mgr"]["id"], "manager", s["center_id"],
    )
    for i in ids:
        car = await fb.doc(db, i)
        assert car["status"] == "assigned" and car["captain_id"] == other["id"]


async def test_another_centers_manager_cannot_assign_a_reverted_job(db):
    s = await fb.rig(db)
    other_center = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    await in_progress(db, b["id"], s["cap"]["id"])
    await edit(db, b["id"], status="pending", force_status=True)
    with pytest.raises((ForbiddenException, NotFoundException)):
        await BookingService(db).assign_captain(
            b["id"], BookingAssignCaptainRequest(captain_id=other_center["cap"]["id"]), other_center["mgr"]["id"], "manager", other_center["center_id"],
        )
    assert (await fb.doc(db, b["id"]))["captain_id"] is None


async def test_customer_never_sees_the_archive(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    await in_progress(db, b["id"], s["cap"]["id"])
    await edit(db, b["id"], status="pending", force_status=True)
    async with h.client() as c:
        r = await c.get(f"/api/v1/bookings/{b['id']}", headers=s["cu"]["h"])
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert "progress_archive" not in data and "admin_reopened_at" not in data
