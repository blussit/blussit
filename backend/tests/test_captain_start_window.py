"""
Spec Section 7: captain start-time window adapted to slots — the existing
30-minute pre-start rule is preserved, anchored to the booking's own
estimated_start_at, and enforced on the backend (not just disabled in the
UI). Also exercises Section 10's automatic delay flagging.
"""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.core.exceptions import BadRequestException
from app.schemas.booking_schema import BookingAssignCaptainRequest, BookingCreateRequest, HeadingRequest
from app.services.booking_service import BookingService

from tests.factories import get_star_wash_service_id, get_hatchback_type_id, make_captain, make_customer_with_vehicle, make_service_center


@pytest.fixture
async def rig(db, cleanup):
    hatchback = await get_hatchback_type_id(db)
    foam = await get_star_wash_service_id(db)
    center_id = await make_service_center(db, working_hours_start="00:00", working_hours_end="23:59", slot_duration_minutes=180, default_slot_capacity=20)
    cleanup.append(("service_centers", {"_id": ObjectId(center_id)}))
    cleanup.append(("slot_capacity", {"service_center_id": center_id}))
    cleanup.append(("daily_capacity", {"service_center_id": center_id}))
    captain_id = await make_captain(db, center_id)
    cleanup.append(("users", {"_id": ObjectId(captain_id)}))
    cleanup.append(("captain_wallets", {"captain_id": captain_id}))
    customer_id, vehicle_id, address_id = await make_customer_with_vehicle(db, hatchback)
    cleanup.append(("users", {"_id": ObjectId(customer_id)}))
    cleanup.append(("vehicles", {"owner_id": customer_id}))
    cleanup.append(("addresses", {"owner_id": customer_id}))
    cleanup.append(("bookings", {"customer_id": customer_id}))
    return {"db": db, "center_id": center_id, "foam": foam, "captain_id": captain_id, "customer_id": customer_id, "vehicle_id": vehicle_id, "address_id": address_id}


def _find_slot_far_in_future(now: datetime) -> tuple[datetime, str]:
    """A slot key whose start is comfortably more than 30 minutes from
    now, on a date far enough out that scheduling math never crosses
    midnight awkwardly for this 24h-hours test center."""
    target_date = now + timedelta(days=1)
    return target_date, "09:00-12:00"


@pytest.mark.asyncio
async def test_heading_before_window_is_rejected(rig):
    bs = BookingService(rig["db"])
    now = datetime.now(timezone.utc)
    target_date, slot_key = _find_slot_far_in_future(now)
    booking = await bs.create_booking(rig["customer_id"], BookingCreateRequest(vehicle_id=rig["vehicle_id"], address_id=rig["address_id"], service_ids=[rig["foam"]], scheduled_date=target_date, scheduled_slot=slot_key))
    await bs.assign_captain(booking["id"], BookingAssignCaptainRequest(captain_id=rig["captain_id"]), "system", "admin", None)

    # The slot starts far in the future (tomorrow 09:00) — heading out now
    # is well outside the 30-minute pre-start window.
    with pytest.raises(BadRequestException, match="Too early"):
        await bs.start_heading(booking["id"], HeadingRequest(latitude=22.7, longitude=75.8, equipment_used=[]), rig["captain_id"])


@pytest.mark.asyncio
async def test_heading_within_30_minutes_of_start_succeeds(rig):
    """A booking whose estimated_start_at is only 20 minutes from now must
    be headable (inside the 30-minute pre-start window). The document's
    estimated_start_at is set directly rather than via assign_captain's
    payload, the same "backdate the timestamp directly" pattern used for
    the late-start case below — assign_captain's own validation legitimately
    restricts a manager-chosen estimated_start_at to fall inside the
    booking's slot window, which isn't what this test is exercising."""
    bs = BookingService(rig["db"])
    now = datetime.now(timezone.utc)
    target_date, slot_key = _find_slot_far_in_future(now)
    booking = await bs.create_booking(rig["customer_id"], BookingCreateRequest(vehicle_id=rig["vehicle_id"], address_id=rig["address_id"], service_ids=[rig["foam"]], scheduled_date=target_date, scheduled_slot=slot_key))
    await bs.assign_captain(booking["id"], BookingAssignCaptainRequest(captain_id=rig["captain_id"]), "system", "admin", None)

    from app.utils.timezone import now_ist

    soon = now_ist() + timedelta(minutes=20)
    await rig["db"].bookings.update_one({"_id": ObjectId(booking["id"])}, {"$set": {"estimated_start_at": soon}})

    result = await bs.start_heading(booking["id"], HeadingRequest(latitude=22.7, longitude=75.8, equipment_used=[]), rig["captain_id"])
    assert result["status"] == "captain_on_the_way"
    assert result["captain_start_stage"] == "early"
    assert result["heading_at"] is not None


@pytest.mark.asyncio
async def test_late_start_is_flagged_with_penalty(rig):
    """Starting well after the slot window but still well inside the
    captain_start_lockout_hours threshold (simulated via a backdated
    estimated_start_at, the codebase's own established pattern for testing
    time-based sweep logic — see the plan's test_captain_start_window.py
    entry) incurs the late-start stage/penalty and does not crash — a late
    start alone must still be ALLOWED, just penalized."""
    bs = BookingService(rig["db"])
    now = datetime.now(timezone.utc)
    target_date, slot_key = _find_slot_far_in_future(now)
    booking = await bs.create_booking(rig["customer_id"], BookingCreateRequest(vehicle_id=rig["vehicle_id"], address_id=rig["address_id"], service_ids=[rig["foam"]], scheduled_date=target_date, scheduled_slot=slot_key))
    assigned = await bs.assign_captain(booking["id"], BookingAssignCaptainRequest(captain_id=rig["captain_id"]), "system", "admin", None)

    # Backdate estimated_start_at directly on the document to simulate
    # "now" being well past the slot's end + grace period (foam-wash is
    # 40 minutes, +30 min grace = 70 min window_end — 2 hours past that is
    # solidly "severely_late" but nowhere near the default 4h lockout).
    from app.utils.timezone import now_ist

    far_past = now_ist() - timedelta(hours=2)
    # assigned_at is backdated too — a fresh assignment to a past slot now
    # earns the late-ASSIGNMENT grace instead (the booking was late, not
    # the captain; see _effective_start_anchor), which is not this test's
    # scenario.
    await rig["db"].bookings.update_one({"_id": ObjectId(booking["id"])}, {"$set": {"estimated_start_at": far_past, "assigned_at": far_past - timedelta(hours=1)}})

    result = await bs.start_heading(booking["id"], HeadingRequest(latitude=22.7, longitude=75.8, equipment_used=[]), rig["captain_id"])
    assert result["captain_start_stage"] == "severely_late"
    assert result["late_penalty_pct"] > 0


@pytest.mark.asyncio
async def test_start_heading_not_blocked_once_window_missed_by_days(rig):
    """Founder: punctuality is tracked (the penalty below, KPIs, payroll) —
    the job itself is never held up over it. A captain can always start
    heading out and get the work done, however long the booking has sat
    unstarted; the manager queue still sees it (flag_late_to_start escalates
    to captain_missed_window — see the sweep tests below) but that's
    visibility, not a gate on this action."""
    bs = BookingService(rig["db"])
    now = datetime.now(timezone.utc)
    target_date, slot_key = _find_slot_far_in_future(now)
    booking = await bs.create_booking(rig["customer_id"], BookingCreateRequest(vehicle_id=rig["vehicle_id"], address_id=rig["address_id"], service_ids=[rig["foam"]], scheduled_date=target_date, scheduled_slot=slot_key))
    await bs.assign_captain(booking["id"], BookingAssignCaptainRequest(captain_id=rig["captain_id"]), "system", "admin", None)

    from app.utils.timezone import now_ist

    days_past = now_ist() - timedelta(days=2)
    # Backdate the assignment along with the slot (see the comment in
    # test_late_start_is_flagged_with_penalty).
    await rig["db"].bookings.update_one({"_id": ObjectId(booking["id"])}, {"$set": {"estimated_start_at": days_past, "assigned_at": days_past - timedelta(hours=1)}})

    result = await bs.start_heading(booking["id"], HeadingRequest(latitude=22.7, longitude=75.8, equipment_used=[]), rig["captain_id"])
    assert result["status"] == "captain_on_the_way"
    assert result["captain_start_stage"] == "severely_late"
    assert result["late_penalty_pct"] > 0


@pytest.mark.asyncio
async def test_start_heading_not_blocked_by_open_missed_window_flag(rig):
    """The sweep's own captain_missed_window flag (set purely to alert the
    manager — see test_sweep_flags_missed_window_distinctly_once_locked_out)
    must not then block the very action that resolves it."""
    bs = BookingService(rig["db"])
    now = datetime.now(timezone.utc)
    target_date, slot_key = _find_slot_far_in_future(now)
    booking = await bs.create_booking(rig["customer_id"], BookingCreateRequest(vehicle_id=rig["vehicle_id"], address_id=rig["address_id"], service_ids=[rig["foam"]], scheduled_date=target_date, scheduled_slot=slot_key))
    await bs.assign_captain(booking["id"], BookingAssignCaptainRequest(captain_id=rig["captain_id"]), "system", "admin", None)

    from app.utils.timezone import now_ist

    days_past = now_ist() - timedelta(days=2)
    await rig["db"].bookings.update_one({"_id": ObjectId(booking["id"])}, {"$set": {"estimated_start_at": days_past, "assigned_at": days_past - timedelta(hours=1)}})
    fresh = await rig["db"].bookings.find_one({"_id": ObjectId(booking["id"])})
    await bs.flag_late_to_start(fresh)
    flagged = await rig["db"].bookings.find_one({"_id": ObjectId(booking["id"])})
    assert flagged["issue_flag"] == "captain_missed_window"

    result = await bs.start_heading(booking["id"], HeadingRequest(latitude=22.7, longitude=75.8, equipment_used=[]), rig["captain_id"])
    assert result["status"] == "captain_on_the_way"
    # The "hasn't started" flag is gone — superseded by "started, but late"
    # (its own penalty, asserted in test_late_start_is_flagged_with_penalty),
    # which is itself exempt everywhere too, so this never chains into a
    # second block.
    assert result["issue_flag"] == "captain_late_start"
    assert result["late_penalty_pct"] > 0


@pytest.mark.asyncio
async def test_sweep_flags_missed_window_distinctly_once_locked_out(rig):
    """flag_late_to_start (the automated sweep behind main.py's reminder
    loop) must switch from the "nudge the captain" flag to a distinct
    "needs a manager decision" flag once the same lockout threshold is
    crossed — this is what the manager queue's Flagged Issues section
    reads to explain WHY a booking needs reschedule/reassign rather than
    just "hasn't started yet"."""
    bs = BookingService(rig["db"])
    now = datetime.now(timezone.utc)
    target_date, slot_key = _find_slot_far_in_future(now)
    booking = await bs.create_booking(rig["customer_id"], BookingCreateRequest(vehicle_id=rig["vehicle_id"], address_id=rig["address_id"], service_ids=[rig["foam"]], scheduled_date=target_date, scheduled_slot=slot_key))
    assigned = await bs.assign_captain(booking["id"], BookingAssignCaptainRequest(captain_id=rig["captain_id"]), "system", "admin", None)

    from app.utils.timezone import now_ist

    days_past = now_ist() - timedelta(days=2)
    # Backdate the assignment along with the slot (see the comment in
    # test_late_start_is_flagged_with_penalty).
    await rig["db"].bookings.update_one({"_id": ObjectId(booking["id"])}, {"$set": {"estimated_start_at": days_past, "assigned_at": days_past - timedelta(hours=1)}})

    fresh = await rig["db"].bookings.find_one({"_id": ObjectId(booking["id"])})
    await bs.flag_late_to_start(fresh)

    flagged = await rig["db"].bookings.find_one({"_id": ObjectId(booking["id"])})
    assert flagged["issue_flag"] == "captain_missed_window"
    assert flagged["issue_resolved"] is False


@pytest.mark.asyncio
async def test_sweep_does_not_reflag_once_a_manager_has_resolved_it(rig):
    """Founder-reported bug: flag_issue always resets issue_resolved=False
    and pings the manager fresh — since find_bookings_late_to_start
    deliberately re-calls flag_late_to_start every LATE_START_NUDGE_MINUTES
    with no issue_flag filter at all, a manager clicking Resolve on
    "captain hasn't started" used to get silently undone by the very next
    sweep tick, re-flagging (and re-notifying) the identical still-ongoing
    situation. Once resolved, it must stay quiet unless the situation
    genuinely escalates (a DIFFERENT flag, e.g. captain_missed_window)."""
    bs = BookingService(rig["db"])
    now = datetime.now(timezone.utc)
    target_date, slot_key = _find_slot_far_in_future(now)
    booking = await bs.create_booking(rig["customer_id"], BookingCreateRequest(vehicle_id=rig["vehicle_id"], address_id=rig["address_id"], service_ids=[rig["foam"]], scheduled_date=target_date, scheduled_slot=slot_key))
    await bs.assign_captain(booking["id"], BookingAssignCaptainRequest(captain_id=rig["captain_id"]), "system", "admin", None)

    from app.utils.timezone import now_ist

    # Late enough to trip the nudge, nowhere near the lockout threshold.
    far_past = now_ist() - timedelta(hours=1)
    await rig["db"].bookings.update_one(
        {"_id": ObjectId(booking["id"])},
        {"$set": {"estimated_start_at": far_past, "assigned_at": far_past - timedelta(minutes=5)}},
    )

    fresh = await rig["db"].bookings.find_one({"_id": ObjectId(booking["id"])})
    await bs.flag_late_to_start(fresh)
    flagged = await rig["db"].bookings.find_one({"_id": ObjectId(booking["id"])})
    assert flagged["issue_flag"] == "captain_not_started"

    # The manager clicks Resolve — the real method, so it also stamps
    # resolved_issue_flag exactly like production would.
    await bs.resolve_issue(booking["id"], "test-manager", "Called captain, on the way now", "manager", rig["center_id"])

    # The next sweep tick still finds it "late" (nothing else changed) —
    # must NOT re-flag the identical, already-acknowledged situation.
    resolved = await rig["db"].bookings.find_one({"_id": ObjectId(booking["id"])})
    await bs.flag_late_to_start(resolved)
    still = await rig["db"].bookings.find_one({"_id": ObjectId(booking["id"])})
    assert still["issue_flag"] is None
    assert still["issue_resolved"] is True


@pytest.mark.asyncio
async def test_late_start_sweep_excludes_self_assigned_bookings(rig):
    """A manager who self-assigned a booking never goes through the
    captain heading-out flow this nudge is about (self_assign sets
    self_assigned=True) — find_bookings_late_to_start must not even
    consider it a candidate, however late it looks."""
    bs = BookingService(rig["db"])
    now = datetime.now(timezone.utc)
    target_date, slot_key = _find_slot_far_in_future(now)
    booking = await bs.create_booking(rig["customer_id"], BookingCreateRequest(vehicle_id=rig["vehicle_id"], address_id=rig["address_id"], service_ids=[rig["foam"]], scheduled_date=target_date, scheduled_slot=slot_key))
    await bs.assign_captain(booking["id"], BookingAssignCaptainRequest(captain_id=rig["captain_id"]), "system", "admin", None)

    from app.utils.timezone import now_ist

    far_past = now_ist() - timedelta(hours=1)
    await rig["db"].bookings.update_one(
        {"_id": ObjectId(booking["id"])},
        {"$set": {"estimated_start_at": far_past, "assigned_at": far_past - timedelta(minutes=5), "self_assigned": True}},
    )

    due = await bs.find_bookings_late_to_start()
    assert booking["id"] not in {str(b["_id"]) for b in due}


@pytest.mark.asyncio
async def test_heading_opens_ninety_minutes_before_the_visit(rig):
    """Long distances: the Start Heading button opens 90 minutes ahead (was 30). 80 minutes out is allowed and
    is an "early" start with no penalty; 100 minutes out is still too early."""
    from app.utils.timezone import now_ist

    bs = BookingService(rig["db"])
    target_date, slot_key = _find_slot_far_in_future(datetime.now(timezone.utc))
    booking = await bs.create_booking(rig["customer_id"], BookingCreateRequest(vehicle_id=rig["vehicle_id"], address_id=rig["address_id"], service_ids=[rig["foam"]], scheduled_date=target_date, scheduled_slot=slot_key))
    await bs.assign_captain(booking["id"], BookingAssignCaptainRequest(captain_id=rig["captain_id"]), "system", "admin", None)

    await rig["db"].bookings.update_one({"_id": ObjectId(booking["id"])}, {"$set": {"estimated_start_at": now_ist() + timedelta(minutes=100)}})
    with pytest.raises(BadRequestException, match="90 minutes"):
        await bs.start_heading(booking["id"], HeadingRequest(latitude=22.7, longitude=75.8, equipment_used=[]), rig["captain_id"])

    await rig["db"].bookings.update_one({"_id": ObjectId(booking["id"])}, {"$set": {"estimated_start_at": now_ist() + timedelta(minutes=80)}})
    result = await bs.start_heading(booking["id"], HeadingRequest(latitude=22.7, longitude=75.8, equipment_used=[]), rig["captain_id"])
    assert result["status"] == "captain_on_the_way"
    assert result["captain_start_stage"] == "early" and result["late_penalty_pct"] == 0


@pytest.mark.asyncio
async def test_an_early_departure_is_not_flagged_as_taking_too_long(rig):
    """Left 100 minutes ago but the job only starts in 30: not "unusually long on the way". Left 100 minutes ago
    for a job that started 100 minutes ago: it is."""
    from app.utils.timezone import now_ist

    bs = BookingService(rig["db"])
    target_date, slot_key = _find_slot_far_in_future(datetime.now(timezone.utc))
    booking = await bs.create_booking(rig["customer_id"], BookingCreateRequest(vehicle_id=rig["vehicle_id"], address_id=rig["address_id"], service_ids=[rig["foam"]], scheduled_date=target_date, scheduled_slot=slot_key))
    await bs.assign_captain(booking["id"], BookingAssignCaptainRequest(captain_id=rig["captain_id"]), "system", "admin", None)
    now = now_ist()
    await rig["db"].bookings.update_one(
        {"_id": ObjectId(booking["id"])},
        {"$set": {"status": "captain_on_the_way", "heading_at": now - timedelta(minutes=100), "estimated_start_at": now + timedelta(minutes=30), "issue_flag": None,
                  "scheduled_date": datetime(now.year, now.month, now.day)}},
    )
    assert booking["id"] not in [str(b["_id"]) for b in await bs.find_bookings_stuck_on_the_way()]
    await rig["db"].bookings.update_one({"_id": ObjectId(booking["id"])}, {"$set": {"estimated_start_at": now - timedelta(minutes=100)}})
    assert booking["id"] in [str(b["_id"]) for b in await bs.find_bookings_stuck_on_the_way()]
