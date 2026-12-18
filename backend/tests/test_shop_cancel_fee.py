"""Shop cancellation: a customer can cancel until the order is packed; a PREPAID order keeps the ₹100 fee
(the rest goes back), COD / unpaid / store-side cancels cost nothing."""
import pytest

from tests.test_shop_catalog import _admin, _customer_headers, _product
from tests.test_shop_orders import MP, _clean, _items, _set, _sig, _stock, gw  # noqa: F401 - fixtures
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio


async def _paid_order(c, db, gw, h, ch, price=300, pay_id="pay_T1", qty=1):
    a = await _product(c, h, name="ZT A", price=price, stock_qty=5)
    await _set(c, h, shipping_fee=0, cod_enabled=True)
    r = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], qty)), "address": MP}, headers=ch)).json()["data"]
    rid = r["checkout"]["order_id"]
    gw.capture_for(rid, price * qty, pid=pay_id)
    await c.post(f"/api/v1/shop/orders/{r['order']['id']}/verify-payment", json={"razorpay_order_id": rid, "razorpay_payment_id": pay_id, "razorpay_signature": _sig(rid, pay_id)}, headers=ch)
    return a, r["order"]["id"]


async def test_prepaid_customer_cancel_keeps_the_fee(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a, oid = await _paid_order(c, db, gw, h, ch)
        assert (await c.get("/api/v1/shop/settings")).json()["data"]["cancel_fee"] == 100
        done = await c.post(f"/api/v1/shop/orders/{oid}/cancel", json={"reason": "Changed my mind"}, headers=ch)
        assert done.status_code == 200, done.text
        data = done.json()["data"]
        assert gw.refunds == [("pay_T1", 20000)]
        assert data["cancellation_fee"] == 100 and data["refund_amount"] == 200 and data["payment"]["refund_status"] == "refunded"
        assert await _stock(db, a["id"]) == 5
        assert any("₹100 cancellation fee kept" in e.get("note", "") for e in (await db.shop_orders.find_one({"order_no": data["order_no"]}))["timeline"])


async def test_order_at_or_below_the_fee_refunds_nothing(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        _, oid = await _paid_order(c, db, gw, h, ch, price=80)
        done = await c.post(f"/api/v1/shop/orders/{oid}/cancel", json={}, headers=ch)
        assert done.status_code == 200
        data = done.json()["data"]
        assert gw.refunds == [] and data["cancellation_fee"] == 80 and data["refund_amount"] == 0
        assert data["payment"]["status"] == "paid"  # nothing went back


async def test_cod_and_unpaid_orders_cancel_free(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        cod = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod"}, headers=ch)).json()["data"]["order"]["id"]
        unpaid = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP}, headers=ch)).json()["data"]["order"]["id"]
        for oid in (cod, unpaid):
            done = await c.post(f"/api/v1/shop/orders/{oid}/cancel", json={}, headers=ch)
            assert done.status_code == 200 and not done.json()["data"].get("cancellation_fee")
        assert gw.refunds == []


async def test_store_side_cancel_refunds_in_full_even_when_packed(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        _, oid = await _paid_order(c, db, gw, h, ch)
        assert (await c.post(f"/api/v1/admin/shop/orders/{oid}/status", json={"status": "packed"}, headers=h)).status_code == 200
        assert (await c.post(f"/api/v1/shop/orders/{oid}/cancel", json={}, headers=ch)).status_code == 409  # customer: too late once packed
        assert gw.refunds == []
        done = await c.post(f"/api/v1/admin/shop/orders/{oid}/cancel", json={"reason": "Out of stock"}, headers=h)
        assert done.status_code == 200, done.text
        assert gw.refunds == [("pay_T1", 30000)]
        assert not done.json()["data"].get("cancellation_fee")


async def test_admin_can_change_the_fee(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        _, oid = await _paid_order(c, db, gw, h, ch)
        await _set(c, h, cancel_fee=50)
        assert (await c.get("/api/v1/shop/settings")).json()["data"]["cancel_fee"] == 50
        await c.post(f"/api/v1/shop/orders/{oid}/cancel", json={}, headers=ch)
        assert gw.refunds == [("pay_T1", 25000)]
