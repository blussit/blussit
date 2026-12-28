"""Pay (or pay on delivery) with a booking ticket — no login (routes/v1/ticket_pay_routes.py).

A website visitor books with an OTP and has no session; the booking's ticket is
what lets the checkout open at once and lets "Pay On Delivery" turn the held
booking into a cash booking. These tests run the real route handlers against
the real services (gateway stubbed)."""
import pytest
from bson import ObjectId

from app.core.exceptions import BadRequestException, NotFoundException
from app.models.enums import PaymentMethod
from app.routes.v1 import ticket_pay_routes as routes
from app.routes.v1.purchase_confirmation_routes import get_confirmation
from app.schemas.payment_schema import VerifyPaymentRequest
from app.services.purchase_confirmation_service import PurchaseConfirmationService
from tests import test_fix_core_helpers as h
from tests.test_fix_core_payments import _new_booking

pytestmark = pytest.mark.asyncio


async def _ticket(db, booking: dict, customer_id: str) -> str:
    return await PurchaseConfirmationService(db).issue("booking", booking["id"], customer_id, {"booking_number": booking.get("booking_number")})


async def test_a_ticket_opens_an_order_for_its_own_booking(db, monkeypatch):
    h.install_rzp_stub(monkeypatch)
    booking, cu, _cid, _when = await _new_booking(db)
    ticket = await _ticket(db, booking, cu["id"])
    out = await routes.create_order(routes.TicketRequest(ticket=ticket), db)
    data = out["data"]
    assert data["order_id"] and data["key_id"] == "rzp_test_stub"
    assert data["amount"] == round(float(booking["total_amount"]) * 100)


async def test_paying_through_the_ticket_confirms_the_booking(db, monkeypatch):
    h.install_rzp_stub(monkeypatch)
    booking, cu, _cid, _when = await _new_booking(db)
    ticket = await _ticket(db, booking, cu["id"])
    order = (await routes.create_order(routes.TicketRequest(ticket=ticket), db))["data"]
    row = await db.payment_orders.find_one({"razorpay_order_id": order["order_id"]})
    h._CURRENT["stub"].payment.store["pay_tk_1"] = {
        "id": "pay_tk_1", "order_id": order["order_id"], "amount": row["amount_paise"], "currency": "INR", "status": "captured",
    }
    out = await routes.verify(
        routes.TicketVerifyRequest(
            ticket=ticket, razorpay_order_id=order["order_id"], razorpay_payment_id="pay_tk_1",
            razorpay_signature=h.rzp_sig(order["order_id"], "pay_tk_1"),
        ),
        db,
    )
    assert out["data"]["status"] == "paid"
    doc = await db.bookings.find_one({"_id": ObjectId(booking["id"])})
    assert doc["status"] == "pending" and doc["payment_status"] == "paid"
    # The thank-you page now reads "confirmed", not the booking-time snapshot.
    shown = (await get_confirmation(ticket, db))["data"]
    assert shown["payload"]["awaiting_payment"] is False


async def test_pay_on_delivery_turns_the_held_booking_into_a_cash_booking(db, monkeypatch):
    h.install_rzp_stub(monkeypatch)
    booking, cu, _cid, _when = await _new_booking(db)
    ticket = await _ticket(db, booking, cu["id"])
    before = (await routes.state(routes.TicketRequest(ticket=ticket), db))["data"]
    assert before["awaiting_payment"] is True and before["cash_refusal"] is None and before["hold_until"]
    await routes.switch_to_cash(routes.TicketRequest(ticket=ticket), db)
    doc = await db.bookings.find_one({"_id": ObjectId(booking["id"])})
    assert doc["status"] == "pending" and doc["payment_method"] == PaymentMethod.CASH.value
    after = (await routes.state(routes.TicketRequest(ticket=ticket), db))["data"]
    assert after["awaiting_payment"] is False
    shown = (await get_confirmation(ticket, db))["data"]
    assert shown["payload"]["awaiting_payment"] is False and shown["payload"]["payment_method"] == "cash"


async def test_a_prepaid_booking_cannot_be_switched_to_cash_through_a_ticket(db, monkeypatch):
    h.install_rzp_stub(monkeypatch)
    booking, cu, _cid, _when = await _new_booking(db)
    await db.bookings.update_one({"_id": ObjectId(booking["id"])}, {"$set": {"prepaid_only": True}})
    ticket = await _ticket(db, booking, cu["id"])
    state = (await routes.state(routes.TicketRequest(ticket=ticket), db))["data"]
    assert state["cash_refusal"] and "prepaid" in state["cash_refusal"].lower()
    with pytest.raises(BadRequestException):
        await routes.switch_to_cash(routes.TicketRequest(ticket=ticket), db)
    assert (await db.bookings.find_one({"_id": ObjectId(booking["id"])}))["status"] == "awaiting_payment"


async def test_a_made_up_or_expired_ticket_does_nothing(db, monkeypatch):
    h.install_rzp_stub(monkeypatch)
    booking, cu, _cid, _when = await _new_booking(db)
    with pytest.raises(NotFoundException):
        await routes.create_order(routes.TicketRequest(ticket="not-a-real-ticket-123"), db)
    with pytest.raises(NotFoundException):
        await routes.switch_to_cash(routes.TicketRequest(ticket="not-a-real-ticket-123"), db)
    ticket = await _ticket(db, booking, cu["id"])
    from datetime import datetime, timedelta, timezone

    await db.purchase_confirmations.update_one({"token": ticket}, {"$set": {"expires_at": datetime.now(timezone.utc) - timedelta(minutes=1)}})
    with pytest.raises(NotFoundException):
        await routes.create_order(routes.TicketRequest(ticket=ticket), db)


async def test_a_subscription_ticket_cannot_pay_or_switch_a_booking(db, monkeypatch):
    h.install_rzp_stub(monkeypatch)
    booking, cu, _cid, _when = await _new_booking(db)
    ticket = await PurchaseConfirmationService(db).issue("subscription", booking["id"], cu["id"], {})
    with pytest.raises(NotFoundException):
        await routes.create_order(routes.TicketRequest(ticket=ticket), db)
    with pytest.raises(NotFoundException):
        await routes.switch_to_cash(routes.TicketRequest(ticket=ticket), db)


async def test_a_ticket_for_another_customers_booking_is_refused(db, monkeypatch):
    h.install_rzp_stub(monkeypatch)
    booking, _cu, _cid, _when = await _new_booking(db)
    ticket = await PurchaseConfirmationService(db).issue("booking", booking["id"], str(ObjectId()), {})
    with pytest.raises(NotFoundException):
        await routes.create_order(routes.TicketRequest(ticket=ticket), db)
