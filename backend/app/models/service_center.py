from typing import Optional

from pydantic import BaseModel

from app.models.base import BusinessRecordBase

# The real opening hours (founder, 2026-10-07): 7:00 AM – 7:00 PM. The
# default for a new center and the fallback for one whose stored hours are
# missing — every slot generator reads these, never its own literal.
DEFAULT_WORKING_HOURS_START = "07:00"
DEFAULT_WORKING_HOURS_END = "19:00"


class ServiceCenterLocation(BaseModel):
    address: str
    city: str
    state: str
    pincode: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    service_pincodes: list[str] = []
    radius_km: float = 6.0
    # The city names CUSTOMERS pick and see for this center (empty = its own `city`). `city` stays the management
    # city: the key of its price sheets and city discount tiers (see city_pricing).
    covered_cities: list[str] = []


class ServiceCenterOperation(BaseModel):
    """How the center is run (ARCHITECTURE.md §7.13 D18/D19). Missing on a
    legacy center = self-operated (the boot backfill stamps it)."""

    type: str = "self_operated"  # self_operated | franchise
    partner: Optional[dict] = None  # {name, phone, email} — franchise only
    revenue_share_percent: Optional[float] = None  # the PARTNER's share, franchise only
    franchise_fee_paise: int = 0
    kits_purchased: int = 0  # franchise
    kits_given: int = 0  # self-operated
    captain_pay_managed_by: str = "blussit"  # blussit | franchise
    default_captain_pay: dict = {}  # {basis, salary_monthly_paise, commission_percent}
    effective_from: Optional[str] = None  # IST day


class ServiceCenterModel(BusinessRecordBase):
    name: str
    code: str
    location: ServiceCenterLocation
    manager_id: Optional[str] = None
    contact_phone: Optional[str] = None
    contact_email: Optional[str] = None
    working_hours_start: str = DEFAULT_WORKING_HOURS_START
    working_hours_end: str = DEFAULT_WORKING_HOURS_END
    # Slot duration for THIS center — None falls back to the global
    # booking_policy default (see BookingPolicyService). Slots are always
    # generated from this center's own working_hours_start/end, never the
    # legacy global booking_policy.operating_start/end.
    slot_duration_minutes: Optional[int] = None
    # Optional hard cap on total bookings/day across all this center's
    # slots, independent of (and enforced alongside) each slot's own
    # capacity — None means no separate daily cap, only per-slot capacity
    # applies. See BookingService._reserve_slot_capacity.
    max_bookings_per_day: Optional[int] = None
    # Fallback capacity applied to a slot the FIRST time anyone reserves
    # into it (i.e. before an admin has explicitly set/overridden that
    # exact date+slot's own capacity via the slot_capacity collection).
    # Unconfigured (None, and no capacity policy) FAILS CLOSED: the slot
    # takes no bookings until capacity is set — see
    # BookingService._default_slot_capacity. It used to mean 999 seats.
    default_slot_capacity: Optional[int] = None
    # The customer distance charge of THIS center: km included free and ₹ per km beyond. None = the platform default
    # (pricing_config customer_free_km / customer_per_km_rate) — see PricingService.travel_quote.
    travel_free_km: Optional[float] = None
    travel_per_km_rate: Optional[float] = None
    is_active: bool = True
    operation: Optional[ServiceCenterOperation] = None
    # Append-only: one row per change of type / share % / pay manager
    # ({at, by, effective_from, before, after}).
    operation_history: list[dict] = []
