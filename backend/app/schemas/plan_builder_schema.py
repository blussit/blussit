"""Build Your Plan — request bodies (founder 2026-12-18).

The customer (or staff) only sends WHAT the plan holds: one car type, services
and how many washes of each, and WHERE (a service center for staff, an address
for everyone) — the server resolves the center, takes that city's prices and
the discount tier, and computes every rupee. A client total is only ever
compared (`expected_total`), never charged."""
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.utils.phone import validate_indian_mobile

_ObjectId = Annotated[str, Field(pattern=r"^[0-9a-fA-F]{24}$")]


class PlanBuildItem(BaseModel):
    service_id: _ObjectId
    count: int = Field(ge=1, le=30)


class PlanBuildAddress(BaseModel):
    """A pin and/or pincode — resolved to the serving center like a booking's."""

    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    pincode: Optional[str] = Field(default=None, max_length=10)


class PlanBuildQuoteRequest(BaseModel):
    vehicle_type_id: _ObjectId
    items: list[PlanBuildItem] = Field(min_length=1, max_length=8)
    # Staff only (a manager is always their own center; a customer's center
    # always comes from the address). Ignored for a customer.
    service_center_id: Optional[_ObjectId] = None
    address_id: Optional[_ObjectId] = None
    address: Optional[PlanBuildAddress] = None
    # The visitor's chosen city — prices a quote BEFORE any address is known
    # (used only when no center/address is given; a purchase is always priced
    # by the center that serves the address).
    city: Optional[str] = Field(default=None, max_length=60)
    # Staff only — an extra discount on top of the city's tier %: a percent
    # off what is left after the tier and/or rupees off. A customer / visitor
    # who sends either is refused (PlanBuilderService._staff_extras).
    extra_discount_percent: int = Field(default=0, ge=0, le=100)
    extra_discount_amount: int = Field(default=0, ge=0, le=1_000_000)

    @field_validator("city")
    @classmethod
    def _city(cls, v: Optional[str]) -> Optional[str]:
        v = " ".join((v or "").split())
        return v or None

    @model_validator(mode="after")
    def _unique(self):
        ids = [i.service_id for i in self.items]
        if len(set(ids)) != len(ids):
            raise ValueError("List each service once, with its count.")
        return self


class _CarMixin(BaseModel):
    """The one car the plan is for: a saved car, or its plate."""

    vehicle_id: Optional[_ObjectId] = None
    registration_number: Optional[str] = Field(default=None, max_length=20)

    @field_validator("registration_number")
    @classmethod
    def _plate(cls, v: Optional[str]) -> Optional[str]:
        v = " ".join((v or "").split()).upper()
        return v or None

    @model_validator(mode="after")
    def _car(self):
        if not self.vehicle_id and not self.registration_number:
            raise ValueError("Pick the car, or enter its number plate.")
        return self


class PlanBuildCreateRequest(PlanBuildQuoteRequest, _CarMixin):
    """Customer: reprice, save the plan, open the Razorpay checkout.

    A visitor who isn't signed in sends name + mobile + the plate + an address
    and proves the mobile with the booking OTP (`phone_otp` or
    `phone_access_token`, exactly like a quick booking); the plan is then paid
    through a Razorpay payment link instead of the in-page modal."""

    expected_total: int = Field(ge=0, le=10_000_000)
    customer_name: Optional[str] = Field(default=None, max_length=80)
    customer_phone: Optional[str] = None
    phone_otp: Optional[str] = Field(default=None, max_length=8)
    phone_access_token: Optional[str] = Field(default=None, max_length=4000)

    @field_validator("customer_name")
    @classmethod
    def _name(cls, v: Optional[str]) -> Optional[str]:
        v = " ".join((v or "").split())
        return v or None

    @field_validator("customer_phone")
    @classmethod
    def _guest_phone(cls, v: Optional[str]) -> Optional[str]:
        if not v:
            return None
        phone = validate_indian_mobile(v)
        if not phone:
            raise ValueError("Enter a valid 10-digit mobile number")
        return phone


class PlanBuildStaffRequest(PlanBuildQuoteRequest, _CarMixin):
    """Manager / admin sells the plan: link (WhatsApp) or cash."""

    expected_total: int = Field(ge=0, le=10_000_000)
    customer_id: Optional[_ObjectId] = None
    customer_phone: Optional[str] = None
    customer_name: Optional[str] = Field(default=None, max_length=80)
    payment: Literal["link", "cash"] = "link"
    send_whatsapp: bool = True
    note: Optional[str] = Field(default=None, max_length=300)

    @field_validator("customer_phone")
    @classmethod
    def _phone(cls, v: Optional[str]) -> Optional[str]:
        if not v:
            return None
        phone = validate_indian_mobile(v)
        if not phone:
            raise ValueError("Enter a valid 10-digit mobile number")
        return phone

    @model_validator(mode="after")
    def _customer(self):
        if not self.customer_id and not self.customer_phone:
            raise ValueError("Pick the customer, or enter their phone number.")
        return self


class PlanBuildSettingsRequest(BaseModel):
    """Admin: the discount tiers (default and/or per city) and/or the fixed-plans switch."""

    plan_discount_tiers: Optional[list[dict]] = Field(default=None, max_length=10)
    # {city: tiers} sets a city's own tiers; {city: null} puts it back on the default.
    plan_discount_tiers_by_city: Optional[dict[str, Optional[list[dict]]]] = Field(default=None, max_length=100)
    fixed_plans_open: Optional[bool] = None

    @model_validator(mode="after")
    def _something(self):
        if self.plan_discount_tiers is None and self.plan_discount_tiers_by_city is None and self.fixed_plans_open is None:
            raise ValueError("Nothing to change.")
        return self
