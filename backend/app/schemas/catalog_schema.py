from typing import Optional

from pydantic import BaseModel, Field, field_validator


def _clean_offer_tag(value):
    if not isinstance(value, str):
        return value
    return value.strip() or None


class CategoryCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: Optional[str] = None
    icon: Optional[str] = None
    image: Optional[str] = Field(default=None, max_length=500, description="Category picture (uploaded first, then its URL here)")
    display_order: int = 0
    is_active: bool = True


class CategoryUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    icon: Optional[str] = None
    image: Optional[str] = Field(default=None, max_length=500, description="A new picture URL; an empty string removes it")
    display_order: Optional[int] = None
    is_active: Optional[bool] = None


class CityPrice(BaseModel):
    """One city's own prices for a service or combo (see services/city_pricing). `price` empty = primary prices."""
    available: bool = True
    price: Optional[float] = Field(default=None, gt=0)
    discounted_price: Optional[float] = Field(default=None, ge=0)
    original_price: Optional[float] = Field(default=None, ge=0)
    vehicle_type_prices: dict[str, float] = Field(default_factory=dict)
    vehicle_type_discounted_prices: dict[str, float] = Field(default_factory=dict)
    vehicle_type_original_prices: dict[str, float] = Field(default_factory=dict)


class ServiceCreateRequest(BaseModel):
    category_id: str
    name: str = Field(min_length=2, max_length=120)
    description: Optional[str] = None
    vehicle_types: list[str] = Field(default_factory=list)
    city_pricing: dict[str, CityPrice] = Field(default_factory=dict)
    price: float = Field(gt=0)
    discounted_price: Optional[float] = Field(default=None, ge=0)
    vehicle_type_prices: dict[str, float] = Field(default_factory=dict, description="Per-vehicle-type price overrides; falls back to `price` for any type not listed")
    vehicle_type_discounted_prices: dict[str, float] = Field(default_factory=dict, description="Per-vehicle-type first-time price overrides; falls back to `discounted_price`")
    original_price: Optional[float] = Field(default=None, ge=0, description="Struck-through 'actual' price shown on the website; display only, never charged")
    vehicle_type_original_prices: dict[str, float] = Field(default_factory=dict, description="Per-vehicle-type original-price overrides; falls back to `original_price`")
    is_addon: bool = Field(default=False, description="Optional extra sold only on top of a main service; hidden from landing cards")
    is_waterless: bool = Field(default=False, description="Waterless wash — needs shade; no water/power from the customer.")
    variant_group: Optional[str] = Field(default=None, max_length=60, description="Services sharing a group are variants of one product (e.g. Bike Wash 1–4 bikes)")
    variant_label: Optional[str] = Field(default=None, max_length=40, description="Short label for this variant, e.g. '2 bikes'")
    prepaid_only: bool = Field(default=False, description="Must be paid online before the booking is confirmed")
    charges_travel: bool = Field(default=False, description="The visit pays the customer distance charge")
    offer_tag: Optional[str] = Field(default=None, max_length=30, description="Offer label on the service card; blank = none")
    captain_fee: Optional[float] = Field(default=None, ge=0, description="Flat ₹ paid to captain for this service; falls back to admin default if unset")
    duration_minutes: int = Field(default=30, gt=0)
    image: Optional[str] = None
    include_item_ids: Optional[list[str]] = Field(default=None, max_length=24, description="Library items this service covers, in display order")
    exclude_item_ids: Optional[list[str]] = Field(default=None, max_length=24, description="Library items this service leaves out")
    is_active: bool = True
    is_featured: bool = False
    display_order: int = 0

    _offer_tag = field_validator("offer_tag", mode="before")(_clean_offer_tag)


class ServiceUpdateRequest(BaseModel):
    category_id: Optional[str] = None
    name: Optional[str] = None
    description: Optional[str] = None
    vehicle_types: Optional[list[str]] = None
    # Same floor as create: an edit could save a ₹0 / 0-minute service.
    city_pricing: Optional[dict[str, CityPrice]] = None
    price: Optional[float] = Field(default=None, gt=0)
    discounted_price: Optional[float] = Field(default=None, ge=0)
    vehicle_type_prices: Optional[dict[str, float]] = None
    vehicle_type_discounted_prices: Optional[dict[str, float]] = None
    original_price: Optional[float] = Field(default=None, ge=0)
    vehicle_type_original_prices: Optional[dict[str, float]] = None
    is_addon: Optional[bool] = None
    is_waterless: Optional[bool] = None
    variant_group: Optional[str] = Field(default=None, max_length=60)
    variant_label: Optional[str] = Field(default=None, max_length=40)
    prepaid_only: Optional[bool] = None
    charges_travel: Optional[bool] = None
    # Sent blank (or null) = clear the tag; omitted = leave it alone.
    offer_tag: Optional[str] = Field(default=None, max_length=30)
    captain_fee: Optional[float] = Field(default=None, ge=0)
    duration_minutes: Optional[int] = Field(default=None, gt=0)
    image: Optional[str] = None
    include_item_ids: Optional[list[str]] = Field(default=None, max_length=24)
    exclude_item_ids: Optional[list[str]] = Field(default=None, max_length=24)
    is_active: Optional[bool] = None
    is_featured: Optional[bool] = None
    display_order: Optional[int] = None

    _offer_tag = field_validator("offer_tag", mode="before")(_clean_offer_tag)


class IncludeItemCreateRequest(BaseModel):
    """A new "what's included" tile: the tag and a small picture (uploaded first, then its URL here)."""
    name: str = Field(min_length=2, max_length=60)
    image: str = Field(min_length=1, max_length=500)
    display_order: int = 0


class IncludeItemUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=60)
    image: Optional[str] = Field(default=None, min_length=1, max_length=500)
    is_active: Optional[bool] = None
    display_order: Optional[int] = None


class ComboOfferCreateRequest(BaseModel):
    name: str
    description: Optional[str] = None
    service_ids: list[str] = Field(min_length=2, description="A combo bundles 2+ services sold together at one price")
    vehicle_types: list[str] = Field(default_factory=list)
    city_pricing: dict[str, CityPrice] = Field(default_factory=dict)
    price: float = Field(gt=0)
    discounted_price: Optional[float] = Field(default=None, ge=0)
    vehicle_type_prices: dict[str, float] = Field(default_factory=dict)
    vehicle_type_discounted_prices: dict[str, float] = Field(default_factory=dict)
    image: Optional[str] = None
    is_active: bool = True
    is_featured: bool = False
    display_order: int = 0


class ComboOfferUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    service_ids: Optional[list[str]] = None
    vehicle_types: Optional[list[str]] = None
    city_pricing: Optional[dict[str, CityPrice]] = None
    price: Optional[float] = Field(default=None, gt=0)
    discounted_price: Optional[float] = Field(default=None, ge=0)
    vehicle_type_prices: Optional[dict[str, float]] = None
    vehicle_type_discounted_prices: Optional[dict[str, float]] = None
    image: Optional[str] = None
    is_active: Optional[bool] = None
    is_featured: Optional[bool] = None
    display_order: Optional[int] = None
