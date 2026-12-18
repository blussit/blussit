"""Shop orders: server-side pricing, where we ship, stock held and returned, COD and online payment, cancel/refund, status flow."""
import hashlib
import hmac
from datetime import timedelta
from types import SimpleNamespace

import pytest
from bson import ObjectId

from app.services import shop_order_service as sos
from tests.test_shop_catalog import COLLS, _admin, _customer_headers, _product
from tests.test_whatsapp_campaigns import _auth, _client

pytestmark = pytest.mark.asyncio

ALL = (*COLLS, "shop_collections", "shop_combos", "shop_counters", "shop_addresses")
MP = {"name": "Rita Shah", "phone": "9876543210", "line1": "12", "line2": "Palasia Main Road", "city": "Indore", "state": "Madhya Pradesh", "pincode": "452001"}
SECRET = "s3cret"


class FakeGateway:
    """Stands in for the Razorpay SDK: no network, and tests decide what the gateway says."""

    def __init__(self):
        self.payments: dict[str, dict] = {}
        self.order_payments: dict[str, list] = {}
        self.refunds: list[tuple] = []
        self.n = 0
        gw = self
        self.order = SimpleNamespace(create=lambda body: gw._order(body), payments=lambda oid: {"items": gw.order_payments.get(oid, [])})
        self.payment = SimpleNamespace(fetch=lambda pid: gw.payments[pid], capture=lambda pid, amt, cur: gw.payments[pid], refund=lambda pid, body: gw._refund(pid, body))

    def _order(self, body):
        self.n += 1
        return {"id": f"order_T{self.n}", "amount": body["amount"]}

    def _refund(self, pid, body):
        self.refunds.append((pid, body["amount"]))
        return {"id": f"rfnd_{len(self.refunds)}"}

    def capture_for(self, rz_order: str, amount_rupees: int, pid: str = "pay_T1", status: str = "captured") -> dict:
        self.payments[pid] = {"id": pid, "order_id": rz_order, "status": status, "amount": amount_rupees * 100}
        return self.payments[pid]


def _sig(order_id: str, pay_id: str) -> str:
    return hmac.new(SECRET.encode(), f"{order_id}|{pay_id}".encode(), hashlib.sha256).hexdigest()


@pytest.fixture
async def gw(monkeypatch):
    fake = FakeGateway()

    async def run(call, *args):
        return call(*args)

    monkeypatch.setattr(sos, "_razorpay_client", lambda: fake)
    monkeypatch.setattr(sos, "_rzp", run)
    monkeypatch.setattr("app.services.payment_service.settings.RAZORPAY_KEY_SECRET", SECRET)
    return fake


@pytest.fixture(autouse=True)
async def _clean(db):
    async def wipe():
        for c in ALL:
            await db[c].delete_many({})

    await wipe()
    yield
    await wipe()


async def _set(c, h, **kw):
    r = await c.put("/api/v1/admin/shop/settings", json=kw, headers=h)
    assert r.status_code == 200, r.text


def _items(*pairs):
    return [{"kind": "product", "id": i, "qty": q} for i, q in pairs]


async def _stock(db, pid):
    return (await db.shop_products.find_one({"_id": ObjectId(pid)}))["stock_qty"]


async def test_quote_prices_from_the_database_and_applies_shipping_rules(db):
    h = await _admin(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=50, free_shipping_above=500)
        q = (await c.post("/api/v1/shop/cart/quote", json={"items": [{"kind": "product", "id": a["id"], "qty": 1, "price": 1}]})).json()["data"]
        assert q["subtotal"] == 300 and q["shipping_fee"] == 50 and q["total"] == 350  # a price sent by the browser is ignored
        q2 = (await c.post("/api/v1/shop/cart/quote", json={"items": _items((a["id"], 2))})).json()["data"]
        assert q2["subtotal"] == 600 and q2["shipping_fee"] == 0 and q2["total"] == 600
        over = (await c.post("/api/v1/shop/cart/quote", json={"items": _items((a["id"], 6))})).json()["data"]
        assert over["can_order"] is False and "only 5 left" in over["issues"][0]["message"]
        assert (await c.post("/api/v1/shop/cart/quote", json={"items": _items((str(ObjectId()), 1))})).status_code == 400


async def test_cart_level_offer_needs_the_minimum(db):
    h = await _admin(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=400, stock_qty=9)
        await c.post("/api/v1/admin/shop/offers", json={"title": "Spend 700", "badge_text": "Flat 100 Off", "kind": "flat", "value": 100, "min_cart_value": 700}, headers=h)
        small = (await c.post("/api/v1/shop/cart/quote", json={"items": _items((a["id"], 1))})).json()["data"]
        big = (await c.post("/api/v1/shop/cart/quote", json={"items": _items((a["id"], 2))})).json()["data"]
        assert small["discount"] == 0 and big["discount"] == 100 and big["discount_label"] == "Flat 100 Off"


async def test_ships_across_india_unless_states_are_ticked(db):
    h = await _admin(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=5)
        body = lambda **addr: {"items": _items((a["id"], 1)), **addr}
        quote = lambda state, pin: c.post("/api/v1/shop/cart/quote", json=body(state=state, pincode=pin))
        for state, pin in (("Madhya Pradesh", "452001"), ("Maharashtra", "400001"), ("Delhi", "110001")):  # no GSTIN on file
            assert (await quote(state, pin)).json()["data"]["can_order"] is True
        assert len((await c.get("/api/v1/shop/settings")).json()["data"]["delivery_states"]) > 30
        # A pincode and state that disagree are still caught.
        assert "not in Madhya Pradesh" in (await quote("Madhya Pradesh", "110001")).json()["data"]["delivery_error"]
        assert "choose Madhya Pradesh" in (await quote("Delhi", "452001")).json()["data"]["delivery_error"]
        await _set(c, h, delivery_states=["Madhya Pradesh"])
        other = (await quote("Maharashtra", "400001")).json()["data"]
        assert other["can_order"] is False and "only within Madhya Pradesh" in other["delivery_error"]
        await _set(c, h, delivery_states=["Madhya Pradesh", "Maharashtra"])
        assert (await quote("Maharashtra", "400001")).json()["data"]["can_order"] is True
        assert (await quote("Delhi", "110001")).json()["data"]["can_order"] is False


async def test_cod_order_takes_stock_and_cancel_returns_it(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=50, free_shipping_above=0)
        no_cod = await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod"}, headers=ch)
        assert no_cod.status_code == 400
        await _set(c, h, cod_enabled=True, cod_fee=30)
        r = await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 2)), "address": MP, "payment_method": "cod"}, headers=ch)
        assert r.status_code == 200, r.text
        order = r.json()["data"]["order"]
        assert order["status"] == "confirmed" and order["total"] == 600 + 50 + 30 and order["order_no"] == "ORD-000001"
        assert "stock_lines" not in order and "customer_id" not in order  # internals are not sent to the customer
        assert await _stock(db, a["id"]) == 3
        cancelled = await c.post(f"/api/v1/shop/orders/{order['id']}/cancel", json={"reason": "Changed my mind"}, headers=ch)
        assert cancelled.json()["data"]["status"] == "cancelled" and await _stock(db, a["id"]) == 5
        again = await c.post(f"/api/v1/shop/orders/{order['id']}/cancel", json={}, headers=ch)
        assert again.status_code == 409 and await _stock(db, a["id"]) == 5  # no double give-back


async def test_cod_can_be_switched_off_per_product(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT Trusted", price=300, stock_qty=5)
        b = await _product(c, h, name="ZT Not Yet On COD", price=200, stock_qty=5, cod_allowed=False)
        await _set(c, h, cod_enabled=True, cod_fee=30)
        quote = lambda *pairs: c.post("/api/v1/shop/cart/quote", json={"items": _items(*pairs), "payment_method": "cod"})
        only_a = (await quote((a["id"], 1))).json()["data"]
        assert only_a["cod_available"] is True and only_a["cod_unavailable_reason"] is None
        only_b = (await quote((b["id"], 1))).json()["data"]
        assert only_b["cod_available"] is False and "ZT Not Yet On COD" in only_b["cod_unavailable_reason"]
        mixed = (await quote((a["id"], 1), (b["id"], 1))).json()["data"]
        assert mixed["cod_available"] is False  # one non-COD item blocks the whole cart

        combo = (await c.post("/api/v1/admin/shop/combos", json={"title": "Mix Kit", "items": [{"product_id": a["id"], "qty": 1}, {"product_id": b["id"], "qty": 1}], "price": 450}, headers=h)).json()["data"]
        combo_quote = (await c.post("/api/v1/shop/cart/quote", json={"items": [{"kind": "combo", "id": combo["id"], "qty": 1}], "payment_method": "cod"})).json()["data"]
        assert combo_quote["cod_available"] is False  # a combo containing a non-COD product is itself non-COD

        blocked_order = await c.post("/api/v1/shop/orders", json={"items": _items((b["id"], 1)), "address": MP, "payment_method": "cod"}, headers=ch)
        assert blocked_order.status_code == 400 and "ZT Not Yet On COD" in blocked_order.json()["message"]
        ok_order = await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod"}, headers=ch)
        assert ok_order.status_code == 200, ok_order.text


async def test_online_order_is_held_then_confirmed_by_a_verified_payment(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=0)
        r = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP}, headers=ch)).json()["data"]
        order, checkout = r["order"], r["checkout"]
        assert order["status"] == "pending_payment" and checkout["amount"] == 30000 and checkout["order_id"].startswith("order_T")
        assert await _stock(db, a["id"]) == 4  # held while the customer pays
        bad = await c.post(f"/api/v1/shop/orders/{order['id']}/verify-payment", json={"razorpay_order_id": checkout["order_id"], "razorpay_payment_id": "pay_T1", "razorpay_signature": "0" * 64}, headers=ch)
        assert bad.status_code == 400
        gw.capture_for(checkout["order_id"], 300)
        good = {"razorpay_order_id": checkout["order_id"], "razorpay_payment_id": "pay_T1", "razorpay_signature": _sig(checkout["order_id"], "pay_T1")}
        ok = await c.post(f"/api/v1/shop/orders/{order['id']}/verify-payment", json=good, headers=ch)
        assert ok.status_code == 200, ok.text
        assert ok.json()["data"]["status"] == "confirmed" and ok.json()["data"]["payment"]["status"] == "paid"
        replay = await c.post(f"/api/v1/shop/orders/{order['id']}/verify-payment", json=good, headers=ch)
        assert replay.status_code == 200 and await _stock(db, a["id"]) == 4  # idempotent
        assert len((await db.shop_orders.find_one({"order_no": order["order_no"]}))["timeline"]) == 2


async def test_wrong_amount_payment_is_not_applied(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=0)
        r = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP}, headers=ch)).json()["data"]
        gw.capture_for(r["checkout"]["order_id"], 10)  # captured far less than the order
        rid = r["checkout"]["order_id"]
        resp = await c.post(f"/api/v1/shop/orders/{r['order']['id']}/verify-payment", json={"razorpay_order_id": rid, "razorpay_payment_id": "pay_T1", "razorpay_signature": _sig(rid, "pay_T1")}, headers=ch)
        assert resp.status_code == 409
        row = await db.shop_orders.find_one({"order_no": r["order"]["order_no"]})
        assert row["status"] == "pending_payment" and "refund" in row["needs_attention"]


async def test_last_unit_cannot_be_sold_twice(db, gw):
    h = await _admin(db)
    ch1, _ = await _customer_headers(db)
    ch2, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT Last", price=300, stock_qty=1)
        first = await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "online"}, headers=ch1)
        second = await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "online"}, headers=ch2)
        assert first.status_code == 200 and second.status_code == 409
        assert await _stock(db, a["id"]) == 0
        assert await db.shop_orders.count_documents({}) == 1  # the refused order left nothing behind


async def test_only_customers_order_and_only_their_own_orders_are_visible(db, gw):
    h = await _admin(db)
    ch1, _ = await _customer_headers(db)
    ch2, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=5)
        await _set(c, h, cod_enabled=True)
        assert (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod"}, headers=h)).status_code == 403  # an admin token
        assert (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod"})).status_code in (401, 403)
        oid = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod"}, headers=ch1)).json()["data"]["order"]["id"]
        assert (await c.get(f"/api/v1/shop/orders/{oid}", headers=ch2)).status_code == 404
        assert (await c.post(f"/api/v1/shop/orders/{oid}/cancel", json={}, headers=ch2)).status_code == 404
        assert len((await c.get("/api/v1/shop/orders", headers=ch1)).json()["data"]) == 1 and (await c.get("/api/v1/shop/orders", headers=ch2)).json()["data"] == []
        bad_addr = {**MP, "phone": "12345"}
        assert (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": bad_addr, "payment_method": "cod"}, headers=ch1)).status_code == 422


async def test_expiry_sweep_returns_stock_unless_the_gateway_says_paid(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=0)
        unpaid = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP}, headers=ch)).json()["data"]
        paid = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 2)), "address": MP}, headers=ch)).json()["data"]
        assert await _stock(db, a["id"]) == 2
        past = sos.now() - timedelta(minutes=1)
        await db.shop_orders.update_many({}, {"$set": {"held_until": past}})
        gw.order_payments[paid["checkout"]["order_id"]] = [gw.capture_for(paid["checkout"]["order_id"], 600, pid="pay_P")]
        assert await sos.ShopOrderService(db).expire_unpaid() == 1
        assert (await db.shop_orders.find_one({"order_no": unpaid["order"]["order_no"]}))["status"] == "cancelled"
        assert (await db.shop_orders.find_one({"order_no": paid["order"]["order_no"]}))["status"] == "confirmed"
        assert await _stock(db, a["id"]) == 3  # only the abandoned order's unit came back


async def test_paid_after_expiry_is_revived_or_refunded(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=1)
        await _set(c, h, shipping_fee=0)
        r = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP}, headers=ch)).json()["data"]
        svc = sos.ShopOrderService(db)
        await svc.cancel(r["order"]["id"], "expired", actor="system")
        row = await db.shop_orders.find_one({"order_no": r["order"]["order_no"]})
        await svc.settle_from_webhook(row, gw.capture_for(r["checkout"]["order_id"], 300))
        assert (await db.shop_orders.find_one({"_id": row["_id"]}))["status"] == "confirmed" and await _stock(db, a["id"]) == 0  # stock was still free, order revived
        # Second case: the unit is gone by the time the late payment lands -> refund.
        b = await _product(c, h, name="ZT B", price=200, stock_qty=1)
        r2 = (await c.post("/api/v1/shop/orders", json={"items": _items((b["id"], 1)), "address": MP}, headers=ch)).json()["data"]
        await svc.cancel(r2["order"]["id"], "expired", actor="system")
        await db.shop_products.update_one({"_id": ObjectId(b["id"])}, {"$set": {"stock_qty": 0}})
        row2 = await db.shop_orders.find_one({"order_no": r2["order"]["order_no"]})
        await svc.settle_from_webhook(row2, gw.capture_for(r2["checkout"]["order_id"], 200, pid="pay_L"))
        assert (await db.shop_orders.find_one({"_id": row2["_id"]}))["status"] == "cancelled" and gw.refunds == [("pay_L", 20000)]


async def test_cancelling_a_paid_online_order_refunds_it(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=0)
        r = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP}, headers=ch)).json()["data"]
        rid = r["checkout"]["order_id"]
        gw.capture_for(rid, 300)
        await c.post(f"/api/v1/shop/orders/{r['order']['id']}/verify-payment", json={"razorpay_order_id": rid, "razorpay_payment_id": "pay_T1", "razorpay_signature": _sig(rid, "pay_T1")}, headers=ch)
        done = await c.post(f"/api/v1/shop/orders/{r['order']['id']}/cancel", json={"reason": "Wrong item"}, headers=ch)
        assert done.status_code == 200 and gw.refunds == [("pay_T1", 20000)] and await _stock(db, a["id"]) == 5  # ₹100 cancellation fee kept
        assert done.json()["data"]["payment"]["refund_status"] == "refunded"


async def test_admin_status_flow_returns_and_sales(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=10)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        oid = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 2)), "address": MP, "payment_method": "cod"}, headers=ch)).json()["data"]["order"]["id"]
        step = lambda s, **kw: c.post(f"/api/v1/admin/shop/orders/{oid}/status", json={"status": s, **kw}, headers=h)
        assert (await step("delivered")).status_code == 409  # cannot skip packing and shipping
        assert (await step("packed")).status_code == 200 and (await step("shipped")).status_code == 200
        done = await step("delivered")
        assert done.json()["data"]["payment"]["status"] == "cod_collected"
        assert (await c.post(f"/api/v1/shop/orders/{oid}/cancel", json={}, headers=ch)).status_code == 409  # too late to cancel
        sales = (await c.get("/api/v1/admin/shop/sales?days=7", headers=h)).json()["data"]
        assert sales["orders"] == 1 and sales["revenue"] == 600 and sales["top_products"][0] == {"product_id": a["id"], "name": "ZT A", "units": 2}
        ret = await step("returned", note="Unopened", restock=True)
        assert ret.status_code == 200 and await _stock(db, a["id"]) == 10
        assert (await c.get("/api/v1/admin/shop/sales?days=7", headers=h)).json()["data"]["orders"] == 0  # returned orders are not sales
        listed = (await c.get("/api/v1/admin/shop/orders?status=returned", headers=h)).json()["data"]
        assert [o["order_no"] for o in listed] == ["ORD-000001"]
        assert (await c.get("/api/v1/admin/shop/orders", headers=ch)).status_code == 403


async def test_combo_order_takes_the_component_stock(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=349, stock_qty=10)
        b = await _product(c, h, name="ZT B", price=299, stock_qty=10)
        combo = (await c.post("/api/v1/admin/shop/combos", json={"title": "ZT Kit", "items": [{"product_id": a["id"], "qty": 1}, {"product_id": b["id"], "qty": 2}], "price": 799}, headers=h)).json()["data"]
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        lines = [{"kind": "combo", "id": combo["id"], "qty": 2}]
        q = (await c.post("/api/v1/shop/cart/quote", json={"items": lines})).json()["data"]
        assert q["subtotal"] == 1598
        r = await c.post("/api/v1/shop/orders", json={"items": lines, "address": MP, "payment_method": "cod"}, headers=ch)
        assert r.status_code == 200, r.text
        assert await _stock(db, a["id"]) == 8 and await _stock(db, b["id"]) == 6
        await c.post(f"/api/v1/shop/orders/{r.json()['data']['order']['id']}/cancel", json={}, headers=ch)
        assert await _stock(db, a["id"]) == 10 and await _stock(db, b["id"]) == 10
