"""Shop money ACID (money programme P4): SH2 intent-first refund, SH3/SH4 stock + coupon + order in one transaction.
Local Mongo only; the Razorpay SDK is the suite's FakeGateway."""
import asyncio
from datetime import timedelta

import pytest

from app.services import shop_order_service as sos
from app.services.shop_order_service import ShopOrderService
from tests.test_shop_catalog import _admin, _customer_headers, _product
from tests.test_shop_orders import MP, _clean, _items, _set, _sig, _stock, gw  # noqa: F401 - fixtures
from tests.test_shop_cancel_fee import _paid_order
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio


class _Boom(RuntimeError):
    pass


async def _order_doc(db, oid):
    from bson import ObjectId

    return await db.shop_orders.find_one({"_id": ObjectId(oid)})


async def test_the_same_refund_asked_twice_or_at_once_reaches_the_gateway_once(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        _, oid = await _paid_order(c, db, gw, h, ch)
    svc = ShopOrderService(db)
    order = await _order_doc(db, oid)
    await asyncio.gather(*[svc._refund(order, "Test", 300) for _ in range(4)])
    await svc._refund(order, "Test again", 300)
    assert gw.refunds == [("pay_T1", 30000)]
    fresh = await _order_doc(db, oid)
    assert fresh["payment"]["status"] == "refunded" and fresh["payment"]["refund_status"] == "refunded"
    assert fresh["payment"]["refund_amount"] == 300 and fresh["payment"]["refund_partial"] is False


async def test_a_partial_refund_says_so(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        _, oid = await _paid_order(c, db, gw, h, ch)
    await ShopOrderService(db)._refund(await _order_doc(db, oid), "Fee kept", 200)
    pay = (await _order_doc(db, oid))["payment"]
    assert gw.refunds == [("pay_T1", 20000)] and pay["refund_amount"] == 200 and pay["refund_partial"] is True


async def _cut_short(db, oid, *, minutes_ago):
    from bson import ObjectId

    from app.utils.timezone import now_ist  # noqa: F401

    await db.shop_orders.update_one(
        {"_id": ObjectId(oid)},
        {"$set": {"payment.refund_status": "refunding", "payment.refund_started_at": sos.now() - timedelta(minutes=minutes_ago)}},
    )


async def test_a_refund_cut_short_after_the_gateway_took_it_is_finished_without_a_second_refund(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        _, oid = await _paid_order(c, db, gw, h, ch)
    gw.payments["pay_T1"]["amount_refunded"] = 30000  # Razorpay already sent it; the local write never happened
    await _cut_short(db, oid, minutes_ago=30)
    await ShopOrderService(db)._refund(await _order_doc(db, oid), "Retry", 300)
    assert gw.refunds == []  # nothing sent twice
    assert (await _order_doc(db, oid))["payment"]["refund_status"] == "refunded"


async def test_a_refund_cut_short_before_the_gateway_took_it_is_sent_once_on_retry(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        _, oid = await _paid_order(c, db, gw, h, ch)
    await _cut_short(db, oid, minutes_ago=30)
    await ShopOrderService(db)._refund(await _order_doc(db, oid), "Retry", 300)
    assert gw.refunds == [("pay_T1", 30000)]
    assert (await _order_doc(db, oid))["payment"]["status"] == "refunded"


async def test_a_refund_still_in_flight_is_left_alone(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        _, oid = await _paid_order(c, db, gw, h, ch)
    await _cut_short(db, oid, minutes_ago=0)
    await ShopOrderService(db)._refund(await _order_doc(db, oid), "Concurrent", 300)
    assert gw.refunds == []
    assert (await _order_doc(db, oid))["payment"]["refund_status"] == "refunding"


async def test_placing_an_order_that_fails_after_the_stock_is_taken_leaves_no_trace(db, gw, monkeypatch):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    real = ShopOrderService._take_stock

    async def take_then_crash(self, lines, order_no, session=None):
        await real(self, lines, order_no, session=session)
        raise _Boom("crash after the stock was taken")

    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        monkeypatch.setattr(ShopOrderService, "_take_stock", take_then_crash)
        failed = await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 2)), "address": MP}, headers=ch)
        assert failed.status_code == 500
        # Stock, stock log and order all rolled back together.
        assert await _stock(db, a["id"]) == 5
        assert await db.shop_orders.count_documents({}) == 0
        assert await db.shop_stock_moves.count_documents({"reason": "sale"}) == 0
        monkeypatch.setattr(ShopOrderService, "_take_stock", real)
        ok = await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 2)), "address": MP}, headers=ch)
        assert ok.status_code == 200 or ok.status_code == 201, ok.text
        assert await _stock(db, a["id"]) == 3
        assert await db.shop_stock_moves.count_documents({"reason": "sale"}) == 1
