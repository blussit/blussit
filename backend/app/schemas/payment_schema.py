from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator


class CreateOrderRequest(BaseModel):
    """The client only NAMES what it's paying for — the amount is always
    resolved server-side from the stored booking/plan (see
    PaymentService.create_order)."""
    purpose: Literal["booking", "booking_group", "subscription", "society", "custom_plan"]
    booking_id: Optional[str] = None
    # A custom plan (plan builder) cart the customer is paying for at
    # checkout; the amount is the cart's own total, never the client's.
    custom_plan_id: Optional[str] = None
    # Society plans (docs/SOCIETY_PLANS.md): the enrollment being paid for,
    # and whether this is its next-cycle renewal. The amount comes from the
    # enrollment's frozen per-car prices, never from the client.
    society_enrollment_id: Optional[str] = None
    society_renewal: bool = False
    # Renewal only: a coupon the resident applied (validated server-side;
    # a first payment uses the coupon frozen on the request).
    society_coupon_code: Optional[str] = Field(default=None, max_length=32)
    # A multi-vehicle visit is paid for ONCE — the order covers every car on
    # it, and one verified signature settles them all.
    booking_group_id: Optional[str] = None
    plan_id: Optional[str] = None
    # A monthly PASS names the car it belongs to and the one service it
    # covers; those two decide the price (UserSubscriptionService.quote_pass),
    # and the CAR's own type is used — never a type the client claims.
    vehicle_id: Optional[str] = None
    service_id: Optional[str] = None
    # LEGACY tier for pre-pass plans (VehicleType id) — prices the order
    # exactly like resolve_plan_price does at create time.
    vehicle_type: Optional[str] = None
    # Subscription purchases only: set up a Razorpay auto-pay mandate so the
    # plan re-bills itself every cycle instead of lapsing. Ignored for
    # bookings (a one-off wash has nothing to renew). If the gateway can't
    # set a mandate up, create-order transparently falls back to a one-time
    # order and says so (`auto_pay_unavailable`).
    auto_pay: bool = False


class CollectPaymentRequest(BaseModel):
    """Captain doorstep settlement — names the booking being settled.
    `expected_amount` (cash): the amount due the captain's screen showed —
    refused with 409 AMOUNT_DUE_CHANGED when that is no longer what is due
    (never trusted as the amount itself: the server collects amount_due)."""
    booking_id: str = Field(min_length=1, max_length=50)
    expected_amount: Optional[float] = Field(default=None, ge=0, le=1_000_000)
    # The captain's position when he takes the cash — optional, only ever
    # checked against the 200 m boundary AFTER the cash is recorded.
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    accuracy_m: Optional[float] = Field(default=None, ge=0, le=100000)


class VerifyPaymentRequest(BaseModel):
    """Checkout hands back either an ORDER (one-time payment) or a
    SUBSCRIPTION (auto-pay mandate) — exactly one of them, never both, and
    the signature is computed over a different message for each (see
    PaymentService.verify_payment)."""

    razorpay_order_id: Optional[str] = Field(default=None, min_length=1, max_length=100)
    razorpay_subscription_id: Optional[str] = Field(default=None, min_length=1, max_length=100)
    razorpay_payment_id: str = Field(min_length=1, max_length=100)
    razorpay_signature: str = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def exactly_one_reference(self) -> "VerifyPaymentRequest":
        if bool(self.razorpay_order_id) == bool(self.razorpay_subscription_id):
            raise ValueError("Send exactly one of razorpay_order_id or razorpay_subscription_id")
        return self

    @property
    def reference_id(self) -> str:
        """Whichever of the two identifies this payment — for logging/audit."""
        return self.razorpay_order_id or self.razorpay_subscription_id or ""


class PaymentFailureReport(BaseModel):
    """The checkout modal's payment.failed event, forwarded by the browser.
    Display-only: it records why an attempt failed and can never mark
    anything paid or unpaid."""

    razorpay_order_id: Optional[str] = Field(default=None, min_length=1, max_length=100)
    razorpay_subscription_id: Optional[str] = Field(default=None, min_length=1, max_length=100)
    razorpay_payment_id: Optional[str] = Field(default=None, max_length=100)
    code: Optional[str] = Field(default=None, max_length=100)
    description: Optional[str] = Field(default=None, max_length=300)
    reason: Optional[str] = Field(default=None, max_length=100)
    step: Optional[str] = Field(default=None, max_length=100)
    source: Optional[str] = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def exactly_one_reference(self) -> "PaymentFailureReport":
        if bool(self.razorpay_order_id) == bool(self.razorpay_subscription_id):
            raise ValueError("Send exactly one of razorpay_order_id or razorpay_subscription_id")
        return self


class ResolveAttentionRequest(BaseModel):
    """What the admin did about a parked payment (refunded, activated…).
    `outcome="refunded"` records the refund itself: the payment row and the
    booking(s) it paid for then read "refunded" and reports stop counting
    the money — `refund_amount` (rupees) for a partial refund, else all of it. `outcome="wallet"` is the admin's explicit
    "Add To Customer Wallet" (one keyed wallet credit, `refund_amount` or all of it)."""

    note: str = Field(min_length=3, max_length=300)
    outcome: Optional[Literal["refunded", "activated", "other", "wallet"]] = None
    refund_amount: Optional[float] = Field(default=None, gt=0, le=1_000_000)
