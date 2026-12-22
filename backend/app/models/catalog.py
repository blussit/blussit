from typing import Optional

from app.models.base import BusinessRecordBase


class CategoryModel(BusinessRecordBase):
    name: str
    slug: str
    description: Optional[str] = None
    icon: Optional[str] = None
    image: Optional[str] = None
    display_order: int = 0
    is_active: bool = True


class ServiceModel(BusinessRecordBase):
    category_id: str
    name: str
    slug: str
    description: Optional[str] = None
    # References to VehicleType docs (see app/models/vehicle_type.py) by id —
    # admin-managed, not a fixed enum, so plain strings rather than a Pydantic
    # Enum type. Empty list = every vehicle type accepted.
    vehicle_types: list[str] = []
    price: float
    discounted_price: Optional[float] = None
    # Per-vehicle-type overrides — a hatchback wash and a 7-seater XUV wash cost
    # genuinely different amounts, not a guessed multiplier. Keys are
    # VehicleType ids; any type not present here falls back to `price` /
    # `discounted_price` above.
    vehicle_type_prices: dict[str, float] = {}
    vehicle_type_discounted_prices: dict[str, float] = {}
    # The struck-through "actual"/MRP price shown beside `price` on the
    # website. Display only — BookingService never charges it.
    original_price: Optional[float] = None
    vehicle_type_original_prices: dict[str, float] = {}
    # Optional extra sold only on top of a main service (exterior polish
    # +₹200, bike polish +₹30). Hidden from the landing cards; the booking
    # wizard offers it after a main service is picked. Priced like any
    # service, so bookings/pricing need no special case.
    is_addon: bool = False
    # Waterless washes are a different job on the ground, and the customer
    # has to prepare differently for them: a WATER-BASED wash needs the
    # customer to supply water and power, a WATERLESS one needs the vehicle
    # in shade and can't clean the inner wheel area. The booking flow shows
    # the right instructions off this flag, so it is a real admin-set field
    # rather than something guessed from the service's name — a wrong guess
    # here means a captain arrives to no water.
    is_waterless: bool = False
    # Sibling variants of one product — Bike Wash for 1/2/3/4 bikes are four
    # services sharing variant_group="bike-wash" with labels "1 bike"…"4
    # bikes". The website shows one card and lets the customer pick a
    # variant; the booking simply carries the chosen variant's id.
    variant_group: Optional[str] = None
    variant_label: Optional[str] = None
    # Offer terms are admin data, never code keyed on a service name (the
    # ₹149 Jet Wash launch offer is just these three set on one service).
    # prepaid_only: must be paid online before the booking is confirmed.
    # charges_travel: the visit pays the customer distance charge
    # (PricingService.travel_quote). offer_tag: short label on the card; the
    # landing popup promotes the first active main service carrying one.
    prepaid_only: bool = False
    charges_travel: bool = False
    offer_tag: Optional[str] = None
    captain_fee: Optional[float] = None
    duration_minutes: int = 30
    image: Optional[str] = None
    # What the service covers / leaves out, as ids of the admin's library of
    # `service_include_items` (a picture + a tag each). None = never set (the
    # website falls back to the description lines); [] = set, and empty.
    include_item_ids: Optional[list[str]] = None
    exclude_item_ids: Optional[list[str]] = None
    is_active: bool = True
    is_featured: bool = False
    display_order: int = 0


class ServiceIncludeItemModel(BusinessRecordBase):
    """One reusable "what's included" tile: a small picture and its tag ("Tyre Polish").
    The admin picks these when adding a service, and can add new ones."""
    name: str
    slug: str
    image: str
    display_order: int = 0
    is_active: bool = True
    # Seeded defaults (their pictures ship with the website). Editable like any other.
    is_system: bool = False


class ComboOfferModel(BusinessRecordBase):
    """A bundle of services sold as one item at its own price — e.g. 'Exterior +
    Interior + Foam Wax' at ₹899, rather than the sum of three separate prices.
    Distinct from a discount rule: this is its own merchandisable, sellable thing."""
    name: str
    slug: str
    description: Optional[str] = None
    service_ids: list[str] = []
    vehicle_types: list[str] = []
    price: float
    discounted_price: Optional[float] = None
    vehicle_type_prices: dict[str, float] = {}
    vehicle_type_discounted_prices: dict[str, float] = {}
    image: Optional[str] = None
    captain_fee: Optional[float] = None  # flat ₹ the captain earns for the whole combo (CaptainPay); None = sum of the services' fees, capped at the price
    is_active: bool = True
    is_featured: bool = False
    display_order: int = 0
