"""
Pay (or switch to cash) for the booking a confirmation ticket belongs to —
no login needed.

A website visitor books with a phone-OTP and has no session. The ticket the
booking call hands back is the proof that "this browser just made this
booking", so it can open the Razorpay checkout straight away and, if the
payment doesn't happen, turn the held booking into a cash booking.

What a ticket can do is deliberately narrow: pay for ITS OWN booking/visit,
and switch THAT booking to cash. Every rule (price resolved server-side,
signature check, prepaid / plan-extras / no-cash items, payment window)
is the existing one — these routes only replace "who is calling" and then
call the same services the logged-in routes call.
"""
from datetime import timedelta

from fastapi import APIRouter, Depends
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, Field

from app.controllers.booking_controller import BookingController
from app.controllers.payment_controller import PaymentController
from app.core.dependencies import CurrentUser, get_db
from app.core.exceptions import NotFoundException
from app.core.responses import success
from app.schemas.payment_schema import CreateOrderRequest, PaymentFailureReport, VerifyPaymentRequest
from app.core.authz import account_switched_off
from app.utils.timezone import now_ist
from app.services.booking_service import BookingService
from app.services.purchase_confirmation_service import PurchaseConfirmationService

router = APIRouter(prefix="/pay-ticket", tags=["Pay With Booking Ticket"])

_GONE = "This payment session has expired. Open your booking from the WhatsApp message to pay."


class TicketRequest(BaseModel):
    ticket: str = Field(min_length=8, max_length=128)


class TicketVerifyRequest(VerifyPaymentRequest):
    ticket: str = Field(min_length=8, max_length=128)


class TicketFailureRequest(PaymentFailureReport):
    ticket: str = Field(min_length=8, max_length=128)


class TicketStatusRequest(TicketRequest):
    order_id: str | None = Field(default=None, max_length=100)


async def _resolve(db: AsyncIOMotorDatabase, ticket: str) -> tuple[CurrentUser, dict]:
    """The ticket's customer (as a CurrentUser) and its booking — or a 404 for
    anything that isn't a live booking ticket of an account in good standing."""
    record = await PurchaseConfirmationService(db).redeem(ticket)
    if not record or record.get("type") != "booking" or not record.get("customer_id") or not record.get("reference_id"):
        raise NotFoundException(_GONE)
    booking = await BookingService(db).repo.find_by_id(record["reference_id"])
    if not booking or booking.get("is_deleted") or booking.get("customer_id") != record["customer_id"]:
        raise NotFoundException(_GONE)
    from bson import ObjectId

    if not ObjectId.is_valid(record["customer_id"]):
        raise NotFoundException(_GONE)
    user = await db.users.find_one({"_id": ObjectId(record["customer_id"])})
    if not user or user.get("is_deleted") or account_switched_off(user) or user.get("role") != "customer":
        raise NotFoundException(_GONE)
    return CurrentUser(id=str(user["_id"]), role="customer", email=user.get("email"), phone=user.get("phone")), booking


@router.post("/create-order")
async def create_order(payload: TicketRequest, db: AsyncIOMotorDatabase = Depends(get_db)):
    """A Razorpay order for the ticket's visit (every car on it, one order)."""
    user, booking = await _resolve(db, payload.ticket)
    group_id = booking.get("booking_group_id")
    order = (
        CreateOrderRequest(purpose="booking_group", booking_group_id=group_id)
        if group_id
        else CreateOrderRequest(purpose="booking", booking_id=str(booking["_id"]))
    )
    return await PaymentController(db).create_order(user, order)


@router.post("/verify")
async def verify(payload: TicketVerifyRequest, db: AsyncIOMotorDatabase = Depends(get_db)):
    """Signature check — the same one the logged-in route runs."""
    user, _ = await _resolve(db, payload.ticket)
    body = VerifyPaymentRequest(**payload.model_dump(exclude={"ticket"}))
    return await PaymentController(db).verify(user, body)


@router.post("/failure")
async def report_failure(payload: TicketFailureRequest, db: AsyncIOMotorDatabase = Depends(get_db)):
    user, _ = await _resolve(db, payload.ticket)
    body = PaymentFailureReport(**payload.model_dump(exclude={"ticket"}))
    return await PaymentController(db).report_failure(user, body)


@router.post("/status")
async def status(payload: TicketStatusRequest, db: AsyncIOMotorDatabase = Depends(get_db)):
    """Polled while a paid checkout is being confirmed."""
    user, _ = await _resolve(db, payload.ticket)
    return await PaymentController(db).status(user, payload.order_id, None)


@router.post("/state")
async def state(payload: TicketRequest, db: AsyncIOMotorDatabase = Depends(get_db)):
    """What the pay-or-cash choice needs: is it still waiting on payment, may
    it be paid in cash, and when does the held slot go."""
    _, booking = await _resolve(db, payload.ticket)
    service = BookingService(db)
    policy = await service.policy_service.get_policy()
    window = int(policy.get("payment_window_minutes", 30))
    created = booking.get("created_at")
    hold_until = (created + timedelta(minutes=window)).isoformat() if created else None
    awaiting = booking.get("status") == "awaiting_payment"
    return success(
        {
            "awaiting_payment": awaiting,
            "payment_status": booking.get("payment_status"),
            "status": booking.get("status"),
            "payment_method": booking.get("payment_method"),
            "cash_refusal": (await service.cash_refusal_reason(booking)) if awaiting else None,
            "hold_until": hold_until,
            "hold_minutes": window,
            "now": now_ist().isoformat(),
        }
    )


@router.post("/switch-to-cash")
async def switch_to_cash(payload: TicketRequest, db: AsyncIOMotorDatabase = Depends(get_db)):
    """"Pay on delivery": the held booking becomes a normal cash booking and is
    confirmed. Refused (with the reason) for prepaid / plan-extras / no-cash items."""
    user, booking = await _resolve(db, payload.ticket)
    controller = BookingController(db)
    group_id = booking.get("booking_group_id")
    if group_id:
        return await controller.switch_group_to_cash(user, group_id)
    return await controller.switch_to_cash(user, str(booking["_id"]))
