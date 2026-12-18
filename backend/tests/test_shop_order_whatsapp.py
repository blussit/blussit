"""Shop order WhatsApp messages (2026-12-17) — their own events/templates,
separate from every wash-booking one, wired only in ShopOrderService, never
touching whatsapp_conversations.state (so they can't interrupt a booking
chat in progress)."""
import pytest
from bson import ObjectId

from tests.test_shop_catalog import _admin, _customer_headers, _product
from tests.test_shop_orders import MP, _clean, _items, _set, gw  # noqa: F401 — fixtures
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio


async def _last_wa(db, phone: str) -> dict:
    return await db.whatsapp_outbox.find_one({"phone": phone}, sort=[("_id", -1)])


async def test_cod_order_confirms_and_cancel_notifies_over_whatsapp(db, gw):  # noqa: F811
    h = await _admin(db)
    ch, cust = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT WA Order", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        r = await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod"}, headers=ch)
        order = r.json()["data"]["order"]

        confirmed = await _last_wa(db, cust["phone"])
        assert confirmed and order["order_no"] in confirmed["message"] and "confirmed" in confirmed["message"].lower()

        await c.post(f"/api/v1/shop/orders/{order['id']}/cancel", json={"reason": "Changed my mind"}, headers=ch)
        cancelled = await _last_wa(db, cust["phone"])
        assert cancelled is not confirmed
        assert order["order_no"] in cancelled["message"] and "cancelled" in cancelled["message"].lower()


async def test_online_order_confirms_over_whatsapp_once_paid(db, gw):  # noqa: F811
    import hashlib
    import hmac

    h = await _admin(db)
    ch, cust = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT WA Online", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=0)
        placed = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP}, headers=ch)).json()["data"]
        order, checkout = placed["order"], placed["checkout"]
        assert await _last_wa(db, cust["phone"]) is None  # pending_payment — nothing sent yet

        pay_id = "pay_WA1"
        gw.capture_for(checkout["order_id"], 300, pid=pay_id)
        sig = hmac.new(b"s3cret", f"{checkout['order_id']}|{pay_id}".encode(), hashlib.sha256).hexdigest()
        verified = await c.post(
            f"/api/v1/shop/orders/{order['id']}/verify-payment",
            json={"razorpay_order_id": checkout["order_id"], "razorpay_payment_id": pay_id, "razorpay_signature": sig},
            headers=ch,
        )
        assert verified.status_code == 200, verified.text
        confirmed = await _last_wa(db, cust["phone"])
        assert confirmed and order["order_no"] in confirmed["message"] and "confirmed" in confirmed["message"].lower()


async def test_shipped_and_delivered_notify_over_whatsapp(db, gw):  # noqa: F811
    h = await _admin(db)
    ch, cust = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT WA Ship", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        order = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod"}, headers=ch)).json()["data"]["order"]
        step = lambda s, **kw: c.post(f"/api/v1/admin/shop/orders/{order['id']}/status", json={"status": s, **kw}, headers=h)

        assert (await step("packed")).status_code == 200
        assert await _last_wa(db, cust["phone"]) and "confirmed" in (await _last_wa(db, cust["phone"]))["message"].lower()  # packed itself says nothing new

        assert (await step("shipped")).status_code == 200
        shipped = await _last_wa(db, cust["phone"])
        assert order["order_no"] in shipped["message"] and "shipped" in shipped["message"].lower()

        assert (await step("delivered")).status_code == 200
        delivered = await _last_wa(db, cust["phone"])
        assert order["order_no"] in delivered["message"] and "delivered" in delivered["message"].lower()


async def test_shop_order_events_are_their_own_never_the_booking_ones(db):
    from app.services.whatsapp_crm_service import EVENT_TEMPLATES

    shop_events = {k: v for k, v in EVENT_TEMPLATES.items() if k.startswith("shop_order_")}
    assert shop_events == {
        "shop_order_confirmed": "blussit_shop_order_confirmed_v1",
        "shop_order_shipped": "blussit_shop_order_shipped_v1",
        "shop_order_delivered": "blussit_shop_order_delivered_v1",
        "shop_order_cancelled": "blussit_shop_order_cancelled_v1",
    }
    # None of the booking events point at a shop template, and vice versa.
    assert not any(name.startswith("blussit_shop_order_") for event, name in EVENT_TEMPLATES.items() if not event.startswith("shop_order_"))


async def test_shipped_order_cannot_be_cancelled_by_the_customer_only_admin_can_act(db, gw):  # noqa: F811
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT WA Locked", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        order = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod"}, headers=ch)).json()["data"]["order"]
        step = lambda s, **kw: c.post(f"/api/v1/admin/shop/orders/{order['id']}/status", json={"status": s, **kw}, headers=h)
        assert (await step("packed")).status_code == 200
        assert (await step("shipped")).status_code == 200

        # The customer can no longer cancel once shipped (blocked even earlier, at packed).
        refused = await c.post(f"/api/v1/shop/orders/{order['id']}/cancel", json={"reason": "no longer needed"}, headers=ch)
        assert refused.status_code == 409

        # Admin still acts on it — marks it returned instead of a plain cancel.
        returned = await step("returned", note="Refused at the door", restock=True)
        assert returned.status_code == 200 and returned.json()["data"]["status"] == "returned"
