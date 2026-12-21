from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from app.models.base import BusinessRecordBase
from app.models.enums import BookingPriority, BookingStatus, PaymentMethod, PaymentStatus


class GeoPoint(BaseModel):
    latitude: float
    longitude: float


class PhotoProof(BaseModel):
    """A camera-captured photo with its geo-tagged metadata. Never a file upload —
    the frontend enforces capture-from-camera-only so this can only come from a live camera."""
    image_url: str
    latitude: float
    longitude: float
    captured_at: datetime


class EquipmentUsedItem(BaseModel):
    inventory_item_id: str
    item_name: str
    quantity: float


class BookingModel(BusinessRecordBase):
    booking_number: str
    customer_id: str
    # Quick-booking model (2026-09): a booking is for a VEHICLE TYPE ("SUV",
    # "Bike"), not a registered vehicle record — the customer never types a
    # plate or brand/model. vehicle_id is kept only for bookings created
    # through the older saved-vehicle paths and is None on every new one.
    vehicle_id: Optional[str] = None
    # VehicleType id + its display name, snapshotted at creation. This is
    # what prices the booking, what the captain sees ("SUV · Foam Wash") and
    # what a pass is matched against.
    vehicle_type: Optional[str] = None
    vehicle_label: Optional[str] = None
    # The unique-index key that stops the same customer double-submitting
    # the same car into the same slot: the vehicle_id when there is one,
    # otherwise "<vehicle_type>#<line index within the visit>" — so two
    # SUVs on one visit are two distinct keys while a double-tapped
    # single-car booking is still one.
    visit_line_key: Optional[str] = None
    # 4-digit code shared with the customer on confirmation; the captain
    # enters it on arrival instead of typing the registration plate. One
    # code per visit (every car on a multi-car visit carries the same one).
    service_code: Optional[str] = None
    address_id: str
    service_center_id: str
    captain_id: Optional[str] = None
    service_ids: list[str] = []
    # Only counts above 1 are stored — {service_id: 3} means "×3".
    service_quantities: dict[str, int] = {}
    # Set when the booking was sold as a combo bundle; service_ids above is
    # that bundle's expansion. None for an ordinary pick-your-services booking.
    combo_id: Optional[str] = None
    subscription_id: Optional[str] = None
    # Exactly what consume_for_services deducted at creation time (see
    # UserSubscriptionService.plan_consumption/commit_consumption) — snapshotted
    # here so cancel_booking can restore precisely this much, without having to
    # recompute it from service_ids later (which could resolve differently if a
    # service was edited/deleted in the meantime).
    subscription_consumption: Optional[dict] = None

    scheduled_date: datetime
    # The admin-generated slot's key, e.g. "09:00-12:00" (see
    # app/utils/slots.py) for new bookings. Historical bookings created
    # before slots existed may hold a plain "HH:MM" exact-time string —
    # _slot_start_datetime() in booking_service.py already handles both
    # (splits on "-", takes the first half), so no backfill of this
    # column itself is needed.
    scheduled_slot: str
    # Denormalized snapshot of the CUSTOMER-FACING capacity bucket's own
    # start/end, set once at creation from the admin slot config — this is
    # a shared window many customers can book into, NOT a specific
    # captain's expected start time. Never use these two for per-captain
    # conflict/lateness math; see estimated_start_at below for that.
    slot_start: Optional[datetime] = None
    slot_end: Optional[datetime] = None
    # Explicit seat ownership (audit BOOK-01..06): True while THIS booking
    # holds one unit of the slot counter named by seat_key
    # {service_center_id, date "YYYY-MM-DD", slot_key}. Set in the same
    # transaction as the counter increment; every release is a guarded claim
    # True -> False in the same transaction as the decrement. A visit holds
    # one seat (on one car); a manager-logged job never holds one. See
    # BookingService._take_seat / _release_seat / reconcile_slot_counters.
    holds_seat: bool = False
    seat_key: Optional[dict] = None
    # The actual expected instant THIS booking's captain starts THIS job —
    # set at assign_captain/reassign_captain time (defaults to slot_start
    # if the manager doesn't pick a finer time within the slot window).
    # This — not slot_start — is what _captain_conflict/_ensure_schedulable/
    # start_heading's lateness math key off of, because multiple bookings
    # legitimately share the same slot_start/slot_end bucket and must be
    # distinguishable for one captain's schedule.
    estimated_start_at: Optional[datetime] = None
    priority: BookingPriority = BookingPriority.MEDIUM
    # Booking channel: "app" (customer self-service), "whatsapp" (the chat
    # booking bot), "staff" (manager/admin on behalf). Metadata only — a
    # booking behaves identically regardless of where it came from.
    source: str = "app"
    duration_minutes: int = 60  # planned/estimated, summed from service durations at creation
    actual_duration_minutes: Optional[int] = None  # actual before-photo -> after-photo elapsed time, set on completion
    # How many minutes actual_duration_minutes ran past
    # (duration_minutes + policy delay_tolerance_minutes), computed and
    # stored at completion. None if not delayed (or not yet completed).
    delay_minutes: Optional[int] = None

    # When this booking most recently entered a "needs a captain" state (set
    # at creation, reset on reschedule) — drives the repeating "still
    # unassigned" manager reminder, independent of how far off the scheduled
    # slot itself still is. See BookingService.find_bookings_unassigned_too_long.
    awaiting_assignment_since: Optional[datetime] = None
    unassigned_reminder_sent_at: Optional[datetime] = None  # throttles that reminder to once per interval

    # Throttles the "assigned but captain hasn't started heading, and the
    # scheduled start time has already passed" repeating nudge — see
    # BookingService.find_bookings_late_to_start.
    late_start_reminder_sent_at: Optional[datetime] = None

    # Several vehicles wash on ONE visit share a group id. They are real,
    # separate bookings — each keeps its own plate verification, before/after
    # photos, pass redemption and review — but they were created together,
    # occupy ONE slot seat between them (same address, no travel in between),
    # are paid for together and are assigned to one captain.
    booking_group_id: Optional[str] = None
    # Minutes after the slot start this car is expected to begin — the summed
    # duration of the cars before it on the same visit. 0 for the first car
    # and for every single-car booking.
    group_offset_minutes: int = 0
    status: BookingStatus = BookingStatus.PENDING
    payment_status: PaymentStatus = PaymentStatus.PENDING
    payment_method: PaymentMethod = PaymentMethod.CASH

    subtotal: float = 0
    discount_amount: float = 0
    tax_amount: float = 0
    # Customer distance charge, once per visit on its first car, already
    # inside total_amount; travel_charge_km is the ROAD distance it was
    # priced on (route_service.charge_road_km — "google", or
    # "straight_line" when Google was unavailable / the address had no pin).
    # travel_distance_km below is the captain's traffic-aware ETA estimate.
    travel_charge: float = 0
    travel_charge_km: Optional[float] = None
    travel_charge_source: Optional[str] = None
    # What the serving center charged for that distance: km free and ₹ per km beyond.
    travel_free_km: Optional[float] = None
    travel_per_km_rate: Optional[float] = None
    # Staff-set variable amount for a request that isn't on the price list; inside total_amount.
    extra_charge: float = 0
    extra_charge_note: Optional[str] = None
    # A prepaid_only service (not plan-covered) is on this visit: online only.
    prepaid_only: bool = False
    total_amount: float = 0
    coupon_code: Optional[str] = None

    # Snapshotted at creation time so fraud checks (first-time-offer eligibility,
    # vehicle-on-arrival verification) never need a join and stay accurate even
    # if the customer edits their profile/vehicle later.
    vehicle_registration_number: Optional[str] = None
    customer_phone: Optional[str] = None
    vehicle_verified: bool = False
    vehicle_verified_at: Optional[datetime] = None
    # GPS captured when the captain presses "I've reached" (the vehicle
    # verification step) — geofence-checked against the customer's address
    # exactly like the before/after photos: flags, never blocks.
    arrival_location: Optional[GeoPoint] = None
    arrival_flagged: bool = False
    arrival_distance_m: Optional[float] = None
    # The manager's red location warning (never blocks anything); see BookingService._build_location_warning.
    location_warning: Optional[dict] = None

    distance_km: Optional[float] = None
    # Real-road distance/ETA snapshot from creation (Routes API, haversine
    # fallback) — written since the travel-status feature, declared here so
    # the model matches what's actually stored.
    travel_distance_km: Optional[float] = None
    travel_eta_minutes: Optional[float] = None
    travel_estimate_source: Optional[str] = None
    captain_travel_pay: Optional[float] = None
    captain_service_pay: Optional[float] = None
    captain_earning: Optional[float] = None
    platform_earning: Optional[float] = None
    wallet_settled: bool = False

    customer_notes: Optional[str] = None
    # Optional stand-in contact for this specific visit (e.g. a family member
    # or a driver who'll actually be present at the address) — purely
    # informational for the captain/manager, never used for login or account
    # matters.
    alternate_contact_name: Optional[str] = None
    alternate_contact_phone: Optional[str] = None
    cancellation_reason: Optional[str] = None
    cancelled_by_role: Optional[str] = None

    equipment_used: list[EquipmentUsedItem] = []
    heading_at: Optional[datetime] = None
    heading_location: Optional[GeoPoint] = None
    # Which timing stage the captain started in, and what it cost them — see
    # BookingService.start_heading(). "early"/"on_time" = no penalty,
    # "late"/"severely_late" = a slice of the service fee shifts to the
    # platform and the manager gets notified.
    captain_start_stage: Optional[str] = None
    late_penalty_pct: float = 0
    # Generic issue flag surfaced to the manager — auto-set by the background
    # sweep (captain never started, captain stuck heading out) or by a late
    # start. Cleared automatically when the manager reassigns/reschedules, or
    # explicitly via resolve_issue().
    issue_flag: Optional[str] = None
    issue_notes: Optional[str] = None
    issue_flagged_at: Optional[datetime] = None
    issue_resolved: bool = True
    # Which flag value resolve_issue() most recently cleared — issue_flag
    # itself goes back to None on resolve, so this is the only way to tell
    # "captain_not_started was already acknowledged" from "never flagged at
    # all" (both look identical as issue_flag=None, issue_resolved=True).
    # See BookingService.flag_late_to_start's already_acknowledged check.
    resolved_issue_flag: Optional[str] = None
    reminder_sent: bool = False

    before_photo: Optional[PhotoProof] = None
    before_photo_flagged: bool = False
    before_photo_distance_m: Optional[float] = None
    service_started_at: Optional[datetime] = None

    after_photo: Optional[PhotoProof] = None
    after_photo_flagged: bool = False
    after_photo_distance_m: Optional[float] = None
    completed_at: Optional[datetime] = None

    previous_captain_ids: list[str] = []

    is_rated: bool = False

    # Operational timeline additions — the rest of the timeline is already
    # covered by existing fields above (heading_at = heading,
    # vehicle_verified_at = arrived, service_started_at, completed_at).
    assigned_at: Optional[datetime] = None
    manager_notified_at: Optional[datetime] = None
    closed_at: Optional[datetime] = None  # set on completion or cancellation


class BookingStatusHistoryModel(BusinessRecordBase):
    booking_id: str
    status: BookingStatus
    changed_by: Optional[str] = None
    note: Optional[str] = None


class SlotCapacityModel(BusinessRecordBase):
    """One document per (service_center_id, date, slot_key) — the atomic
    reservation counter for a single admin-generated booking slot on a
    single calendar date. See BookingService._reserve_slot_capacity /
    _release_slot_capacity, built on BaseRepository.get_or_init/increment_if."""
    service_center_id: str
    date: str  # "YYYY-MM-DD"
    slot_key: str  # e.g. "09:00-12:00"
    capacity: int
    booked_count: int = 0
    is_closed: bool = False  # admin override — blocks NEW reservations only


class DailyCapacityModel(BusinessRecordBase):
    """One document per (service_center_id, date) — the optional
    center-wide daily cap, layered on top of per-slot capacity. Only
    consulted when the center has max_bookings_per_day configured."""
    service_center_id: str
    date: str  # "YYYY-MM-DD"
    capacity: int
    booked_count: int = 0
