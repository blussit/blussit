"""
THE 200 m RULE (founder, 2026-11-27) — one boundary for every step a captain
takes at the customer's door: service code / arrival, start + before photo,
finish + after photo, collect cash, add-ons.

  * within 200 m (+ at most 50 m of phone accuracy): NOTHING — no red warning,
    no manager notification, no geo_suspect, no flag counter — whatever else is
    "soft" about the fix (weak accuracy, stale, repeated, thin trail, no GPS on
    a later step). Soft signals are only silent rows in geo_events;
  * beyond it: the step still goes through (never blocked) and the manager
    gets ONE red warning with the distance, to Ignore;
  * heading out has no distance rule (the captain leaves from elsewhere).
"""
from datetime import timedelta

import pytest
from bson import ObjectId

from app.schemas.booking_schema import AddServicesRequest, PhotoCaptureRequest
from app.schemas.payment_schema import CollectPaymentRequest
from app.services.booking_service import BookingService
from app.utils.timezone import now_ist
from tests.test_gps_integrity import (  # noqa: F401
    NEAR, _arrive, _north, _on_the_way, _upload, _utc_now, rig,
)

IN, OUT = 199.0, 201.0


def _photo(url: str, at, **meta) -> PhotoCaptureRequest:
    return PhotoCaptureRequest(image_url=url, latitude=at[0], longitude=at[1], fix_at=_utc_now(), **meta)


async def _warn_notes(db, rig) -> int:
    return await db.notifications.count_documents({
        "user_id": rig["manager_id"], "title": {"$regex": "Location Flagged|Suspicious Location"},
    })


async def _doc(db, booking):
    return await db.bookings.find_one({"_id": booking["_id"]})


async def _started(rig, db, at=NEAR) -> dict:
    booking = await _on_the_way(rig, db)
    await _arrive(rig, db, booking, at=at)
    await BookingService(db).capture_before_photo(str(booking["_id"]), _photo(await _upload(db, rig, "b"), at), rig["captain_id"])
    await db.bookings.update_one({"_id": booking["_id"]}, {"$set": {"service_started_at": now_ist() - timedelta(minutes=30)}})
    return await _doc(db, booking)


# ------------------------------------------------------------- the incident


@pytest.mark.asyncio
async def test_a_captain_60_m_away_with_a_weak_stale_repeated_fix_is_never_flagged(rig, db):
    """Weak accuracy (150 m), a 10-minute-old device clock, the SAME fix re-used
    on every step, no trail pings: every one used to raise the red warning."""
    bs = BookingService(db)
    booking = await _on_the_way(rig, db)
    bid = str(booking["_id"])
    at = _north(60)
    stale = _utc_now() - timedelta(minutes=10)
    meta = {"accuracy_m": 150.0, "fix_at": stale}
    await bs.verify_vehicle(bid, __import__("app.schemas.booking_schema", fromlist=["VerifyVehicleRequest"]).VerifyVehicleRequest(
        service_code=booking["service_code"], latitude=at[0], longitude=at[1], **meta), rig["captain_id"])
    await bs.capture_before_photo(bid, PhotoCaptureRequest(image_url=await _upload(db, rig, "b"), latitude=at[0], longitude=at[1], **meta), rig["captain_id"])
    await db.bookings.update_one({"_id": booking["_id"]}, {"$set": {"service_started_at": now_ist() - timedelta(minutes=30)}})
    done = await bs.capture_after_photo_and_complete(bid, PhotoCaptureRequest(image_url=await _upload(db, rig, "a"), latitude=at[0], longitude=at[1], **meta), rig["captain_id"])
    assert done["status"] == "completed"

    final = await _doc(db, booking)
    assert not final.get("location_warning") and not final.get("geo_suspect") and not final.get("geo_refusals")
    assert all(final["geo_checks"][s]["status"] == "verified" and final["geo_checks"][s]["reasons"] == [] for s in ("arrival", "start", "complete"))
    assert not final.get("arrival_flagged") and not final.get("before_photo_flagged") and not final.get("after_photo_flagged")
    assert await _warn_notes(db, rig) == 0
    # The evidence is still there, silently.
    quiet = await db.geo_events.find({"booking_id": bid, "quiet": True}).to_list(None)
    assert quiet and any("stale_fix" in e["reasons"] or "poor_accuracy" in e["reasons"] for e in quiet)


@pytest.mark.asyncio
async def test_no_position_on_start_and_finish_is_a_quiet_note_not_a_warning(rig, db):
    bs = BookingService(db)
    booking = await _on_the_way(rig, db)
    bid = str(booking["_id"])
    await _arrive(rig, db, booking, at=NEAR)
    await bs.capture_before_photo(bid, PhotoCaptureRequest(image_url=await _upload(db, rig, "b")), rig["captain_id"])
    await db.bookings.update_one({"_id": booking["_id"]}, {"$set": {"service_started_at": now_ist() - timedelta(minutes=30)}})
    await bs.capture_after_photo_and_complete(bid, PhotoCaptureRequest(image_url=await _upload(db, rig, "a")), rig["captain_id"])
    final = await _doc(db, booking)
    assert final["status"] == "completed" and not final.get("location_warning")
    assert await _warn_notes(db, rig) == 0


@pytest.mark.asyncio
async def test_no_position_at_all_when_entering_the_code_keeps_the_existing_single_warning(rig, db):
    from app.schemas.booking_schema import VerifyVehicleRequest

    booking = await _on_the_way(rig, db)
    await BookingService(db).verify_vehicle(str(booking["_id"]), VerifyVehicleRequest(service_code=booking["service_code"]), rig["captain_id"])
    doc = await _doc(db, booking)
    assert doc["vehicle_verified"] is True and doc["location_warning"]["reasons"] == ["no_fix"]


# ------------------------------------------------- every step, 199 m / 201 m


@pytest.mark.asyncio
async def test_arrival_199_silent_201_warns(rig, db):
    quiet = await _on_the_way(rig, db)
    await _arrive(rig, db, quiet, at=_north(IN))
    assert not (await _doc(db, quiet)).get("location_warning") and await _warn_notes(db, rig) == 0
    loud = await _on_the_way(rig, db)
    await _arrive(rig, db, loud, at=_north(OUT))
    w = (await _doc(db, loud))["location_warning"]
    assert w["step"] == "arrival" and w["reasons"] == ["outside_geofence"] and 200 < w["distance_m"] < 202 and w["allowed_m"] == 200
    assert await _warn_notes(db, rig) == 1


@pytest.mark.asyncio
async def test_start_and_before_photo_199_silent_201_warns(rig, db):
    bs = BookingService(db)
    a = await _on_the_way(rig, db)
    await _arrive(rig, db, a, at=NEAR)
    await bs.capture_before_photo(str(a["_id"]), _photo(await _upload(db, rig, "b1"), _north(IN)), rig["captain_id"])
    assert not (await _doc(db, a)).get("location_warning") and (await _doc(db, a))["status"] == "service_started"
    assert not (await _doc(db, a)).get("before_photo_flagged") and await _warn_notes(db, rig) == 0
    b = await _on_the_way(rig, db)
    await _arrive(rig, db, b, at=NEAR)
    await bs.capture_before_photo(str(b["_id"]), _photo(await _upload(db, rig, "b2"), _north(OUT)), rig["captain_id"])
    doc = await _doc(db, b)
    assert doc["status"] == "service_started" and doc["before_photo_flagged"] is True  # accepted, flagged
    assert doc["location_warning"]["step"] == "start" and doc["location_warning"]["reasons"] == ["outside_geofence"]
    assert await _warn_notes(db, rig) == 1


@pytest.mark.asyncio
async def test_complete_and_after_photo_199_silent_201_warns(rig, db):
    bs = BookingService(db)
    a = await _started(rig, db)
    await bs.capture_after_photo_and_complete(str(a["_id"]), _photo(await _upload(db, rig, "a1"), _north(IN)), rig["captain_id"])
    d = await _doc(db, a)
    assert d["status"] == "completed" and not d.get("location_warning") and not d.get("after_photo_flagged")
    assert await _warn_notes(db, rig) == 0
    b = await _started(rig, db)
    await bs.capture_after_photo_and_complete(str(b["_id"]), _photo(await _upload(db, rig, "a2"), _north(OUT)), rig["captain_id"])
    d = await _doc(db, b)
    assert d["status"] == "completed" and d["after_photo_flagged"] is True
    assert d["location_warning"]["step"] == "complete" and d["location_warning"]["reasons"] == ["outside_geofence"]
    assert await _warn_notes(db, rig) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("step", ["collect_cash", "add_services"])
async def test_cash_and_add_ons_199_silent_201_warns(rig, db, step):
    bs = BookingService(db)
    a = await _started(rig, db)
    await bs.captain_step_position(str(a["_id"]), rig["captain_id"], step, *_north(IN))
    assert not (await _doc(db, a)).get("location_warning") and await _warn_notes(db, rig) == 0
    b = await _started(rig, db)
    await bs.captain_step_position(str(b["_id"]), rig["captain_id"], step, *_north(OUT))
    w = (await _doc(db, b))["location_warning"]
    assert w["step"] == step and w["reasons"] == ["outside_geofence"] and w["resolved"] is False
    assert w["message"].endswith("away from the customer's address") and ("collected the cash" in w["message"] or "added services" in w["message"])
    assert await _warn_notes(db, rig) == 1
    # Said once: a second far step while the red warning stands adds nothing.
    await bs.captain_step_position(str(b["_id"]), rig["captain_id"], step, *_north(900))
    assert await _warn_notes(db, rig) == 1
    # After Ignore, the next far step warns again.
    await bs.ignore_location_warning(str(b["_id"]), None, rig["manager_id"], "manager", rig["center_id"])
    await bs.captain_step_position(str(b["_id"]), rig["captain_id"], step, *_north(900))
    assert (await _doc(db, b))["location_warning"]["resolved"] is False and await _warn_notes(db, rig) == 2


@pytest.mark.asyncio
async def test_cash_and_add_on_position_checks_never_raise_and_ignore_nonsense(rig, db):
    bs = BookingService(db)
    a = await _started(rig, db)
    for args in ((None, None), (22.7, None), (_north(5000)[0], _north(5000)[1])):
        await bs.captain_step_position(str(a["_id"]), "somebody-else", "collect_cash", *args)  # not his job: nothing
    await bs.captain_step_position("not-an-id", rig["captain_id"], "collect_cash", *_north(5000))  # never raises
    await bs.captain_step_position(str(a["_id"]), rig["captain_id"], "collect_cash", None, None)  # no GPS: quiet
    assert not (await _doc(db, a)).get("location_warning")
    # An unpinned address has nothing to judge against.
    await db.addresses.update_one({"_id": ObjectId(rig["address_id"])}, {"$set": {"latitude": None, "longitude": None}})
    await db.bookings.update_one({"_id": a["_id"]}, {"$unset": {"address_snapshot": ""}})
    await bs.captain_step_position(str(a["_id"]), rig["captain_id"], "add_services", *_north(5000))
    assert not (await _doc(db, a)).get("location_warning")


@pytest.mark.asyncio
async def test_heading_out_has_no_distance_rule(rig, db):
    booking = await _on_the_way(rig, db, at=_north(5000))
    doc = await _doc(db, booking)
    assert doc["status"] == "captain_on_the_way" and not doc.get("location_warning") and await _warn_notes(db, rig) == 0


# ----------------------------------------------------- one rule, no copies


def test_the_cash_and_add_on_requests_accept_a_position_and_the_controllers_check_it():
    import inspect

    from app.controllers.booking_controller import BookingController
    from app.controllers.payment_controller import PaymentController

    assert CollectPaymentRequest(booking_id="b", latitude=22.7, longitude=75.8, accuracy_m=12).latitude == 22.7
    assert AddServicesRequest(service_ids=[str(ObjectId())], latitude=22.7, longitude=75.8).longitude == 75.8
    assert "captain_step_position" in inspect.getsource(PaymentController.collect_cash)
    assert "captain_step_position" in inspect.getsource(BookingController.add_services)


def test_every_step_uses_the_one_boundary_helper():
    import inspect

    from app.services import booking_service, geo_integrity_service

    assert "boundary_check" in inspect.getsource(geo_integrity_service.GeoIntegrityService.evaluate)
    assert "boundary_check" in inspect.getsource(booking_service.BookingService._check_geofence)
    assert "boundary_check" in inspect.getsource(booking_service.BookingService.captain_step_position)
    for name in ("verify_vehicle", "capture_before_photo", "capture_after_photo_and_complete"):
        src = inspect.getsource(getattr(booking_service.BookingService, name))
        assert "photo_geofence_radius_m" not in src and "500" not in src, name
