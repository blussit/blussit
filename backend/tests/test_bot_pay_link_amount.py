"""D4 (docs/MONEY_SINGLE_SOURCE.md §5.7): the WhatsApp "Pay online" message must name the amount the link
CHARGES (what is still due — part-paid / wallet-applied visits included), not the bill total."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from bson import ObjectId

from app.services import payment_service
from app.services.whatsapp_bot_service import WhatsAppBotService
from tests.factories import make_service_center
from tests.test_fix_notify_bot import _Links, _RUN, _customer, _payload

pytestmark = pytest.mark.asyncio


async def test_pay_link_message_states_the_amount_the_link_charges(db, cleanup, monkeypatch):
    links = _Links()

    class _Client:
        payment_link = links

    monkeypatch.setattr(payment_service, "_razorpay_client", lambda: _Client())
    uid, phone = await _customer(db, cleanup)
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    await db.whatsapp_conversations.insert_one({"wa_id": f"91{phone}", "customer_id": uid, "state": None, "data": {}, "city_asked": True})
    # Bill ₹1,000: ₹150 from the customer's wallet, ₹250 already paid → the link must charge ₹600.
    res = await db.bookings.insert_one({
        "booking_number": f"BK-PAYAMT{_RUN}", "customer_id": uid, "customer_phone": phone, "service_center_id": center,
        "status": "pending", "payment_method": "cash", "payment_status": "partially_paid", "total_amount": 1000.0,
        "wallet_applied": 150.0, "amount_paid": 250.0, "paid_cash": 250.0, "paid_online": 0.0,
        "scheduled_date": datetime.now(timezone.utc).replace(tzinfo=None), "scheduled_slot": "09:00-12:00", "is_deleted": False,
    })
    await WhatsAppBotService(db).handle_webhook(_payload(f"91{phone}", reply=f"pay:online:{res.inserted_id}"))
    order = await db.payment_orders.find_one({"kind": "link", "booking_id": str(res.inserted_id)})
    assert order and order["amount_paise"] == 60000
    text = (await db.whatsapp_outbox.find_one({"phone": phone, "message": {"$regex": "secure payment link"}}))["message"]
    assert "₹600" in text and "₹1000" not in text and "₹1,000" not in text
