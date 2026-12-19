"""Shop cancellation after packing (founder 2026-12-18): a customer can't cancel once the order is packed or shipped
(they contact the team); staff cancel a packed order with a reason; only an ADMIN cancels a shipped one — full refund,
courier withdrawn if still possible (else "Return To Origin"), and the stock returns by hand, exactly once."""
import pytest

from app.services import delhivery_service as dlv
from tests.test_shop_cancel_fee import _paid_order
from tests.test_shop_catalog import _admin, _customer_headers, _product
from tests.test_shop_orders import MP, _items, _set, _stock, gw  # noqa: F401 - fixtures
from tests.test_supervisor_rbac import _supervisor
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio

API = "/api/v1"


async def _step(c, h, oid, status, **kw):
    r = await c.post(f"{API}/admin/shop/orders/{oid}/status", json={"status": status, **kw}, headers=h)
    assert r.status_code == 200, r.text


async def test_customer_cannot_cancel_a_packed_or_shipped_order_and_is_told_to_contact_us(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a, oid = await _paid_order(c, db, gw, h, ch)
        await _step(c, h, oid, "packed")
        r = await c.post(f"{API}/shop/orders/{oid}/cancel", json={}, headers=ch)
        assert r.status_code == 409 and "Packed — Contact Us To Cancel" in r.json()["message"]
        await _step(c, h, oid, "shipped")
        r = await c.post(f"{API}/shop/orders/{oid}/cancel", json={}, headers=ch)
        assert r.status_code == 409 and "Shipped — Contact Us To Cancel" in r.json()["message"]
        assert gw.refunds == []


async def test_admin_cancels_a_shipped_order_with_a_reason_full_refund_stock_comes_back_by_hand_once(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a, oid = await _paid_order(c, db, gw, h, ch)
        assert await _stock(db, a["id"]) == 4
        await _step(c, h, oid, "packed")
        await _step(c, h, oid, "shipped", courier="Other Courier", tracking_no="X1")
        no_reason = await c.post(f"{API}/admin/shop/orders/{oid}/cancel", json={"reason": " "}, headers=h)
        assert no_reason.status_code == 400
        done = await c.post(f"{API}/admin/shop/orders/{oid}/cancel", json={"reason": "Customer asked, address wrong"}, headers=h)
        assert done.status_code == 200, done.text
        data = done.json()["data"]
        assert data["status"] == "cancelled" and gw.refunds == [("pay_T1", 30000)]  # the whole amount, no fee
        assert data["needs_rto"] is True and data["stock_pending_return"] is True
        assert await _stock(db, a["id"]) == 4  # the parcel is still out there
        # The customer's own view carries none of this.
        mine = (await c.get(f"{API}/shop/orders/{oid}", headers=ch)).json()["data"]
        assert "needs_rto" not in mine and "stock_pending_return" not in mine

        back = await c.post(f"{API}/admin/shop/orders/{oid}/return-stock", headers=h)
        assert back.status_code == 200 and back.json()["data"]["needs_rto"] is False
        assert await _stock(db, a["id"]) == 5
        again = await c.post(f"{API}/admin/shop/orders/{oid}/return-stock", headers=h)
        assert again.status_code == 409 and await _stock(db, a["id"]) == 5  # exactly once


async def test_a_packed_cancel_needs_a_reason_and_returns_the_stock_straight_away(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a, oid = await _paid_order(c, db, gw, h, ch)
        await _step(c, h, oid, "packed")
        assert (await c.post(f"{API}/admin/shop/orders/{oid}/cancel", json={}, headers=h)).status_code == 400
        done = await c.post(f"{API}/admin/shop/orders/{oid}/cancel", json={"reason": "Out of packing material"}, headers=h)
        assert done.status_code == 200 and done.json()["data"].get("needs_rto") is not True
        assert await _stock(db, a["id"]) == 5 and gw.refunds == [("pay_T1", 30000)]
        assert (await c.post(f"{API}/admin/shop/orders/{oid}/return-stock", headers=h)).status_code == 409


async def test_only_an_admin_cancels_a_shipped_order(db, gw, cleanup):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    _, sup = await _supervisor(db, cleanup, {"shop_orders": {"view": True, "edit": True}})
    async with _client() as c:
        a, oid = await _paid_order(c, db, gw, h, ch)
        await _step(c, h, oid, "packed")
        await _step(c, h, oid, "shipped", courier="Other Courier", tracking_no="X2")
        refused = await c.post(f"{API}/admin/shop/orders/{oid}/cancel", json={"reason": "Staff try"}, headers=sup)
        assert refused.status_code == 403
        assert (await db.shop_orders.find_one({"order_no": (await c.get(f"{API}/shop/orders/{oid}", headers=ch)).json()["data"]["order_no"]}))["status"] == "shipped"
        # a supervisor with shop access can still cancel a packed one (with a reason)
        a2, oid2 = await _paid_order(c, db, gw, h, ch, pay_id="pay_T2")
        await _step(c, h, oid2, "packed")
        assert (await c.post(f"{API}/admin/shop/orders/{oid2}/cancel", json={"reason": "Staff cancel"}, headers=sup)).status_code == 200


async def test_delivered_orders_cannot_be_cancelled_by_anyone(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        _, oid = await _paid_order(c, db, gw, h, ch)
        for s in ("packed", "shipped", "delivered"):
            await _step(c, h, oid, s)
        assert (await c.post(f"{API}/shop/orders/{oid}/cancel", json={}, headers=ch)).status_code == 409
        assert (await c.post(f"{API}/admin/shop/orders/{oid}/cancel", json={"reason": "Late"}, headers=h)).status_code == 409


async def test_cod_shipped_cancel_makes_no_refund_call_and_needs_a_return(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT Cod", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        oid = (await c.post(f"{API}/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod"}, headers=ch)).json()["data"]["order"]["id"]
        await _step(c, h, oid, "packed")
        await _step(c, h, oid, "shipped", courier="Other Courier", tracking_no="X3")
        done = await c.post(f"{API}/admin/shop/orders/{oid}/cancel", json={"reason": "Refused at the door"}, headers=h)
        assert done.status_code == 200 and gw.refunds == []
        assert done.json()["data"]["needs_rto"] is True


async def test_courier_withdrawal_success_clears_rto_and_refusal_keeps_it(db, gw, monkeypatch):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    withdrawn: list[str] = []

    async def ok(waybill):
        withdrawn.append(waybill)

    async def refuse(waybill):
        raise dlv.CourierError("Parcel already picked up", retry=False)

    async with _client() as c:
        for pay_id, wb, action in (("pay_T1", "WB1", ok), ("pay_T2", "WB2", refuse)):
            monkeypatch.setattr(dlv, "cancel_shipment", action)
            _, oid = await _paid_order(c, db, gw, h, ch, pay_id=pay_id)
            await _step(c, h, oid, "packed")
            await _step(c, h, oid, "shipped", courier="Delhivery", tracking_no=wb)
            await db.shop_orders.update_one({"_id": __import__("bson").ObjectId(oid)}, {"$set": {"courier_booking": {"state": "booked", "waybill": wb}}})
            done = (await c.post(f"{API}/admin/shop/orders/{oid}/cancel", json={"reason": "Customer asked"}, headers=h)).json()["data"]
            assert done["status"] == "cancelled"
            if action is ok:
                assert done["courier_cancel"] == "cancelled" and done["needs_rto"] is False and withdrawn == ["WB1"]
            else:
                assert done["courier_cancel"] == "failed" and done["needs_rto"] is True


# ───────────── the admin decides what Blussit keeps on a PREPAID cancel ─────────────
async def _admin_cancel(c, h, oid, fee=None, reason="Customer asked"):
    body = {"reason": reason, **({"cancellation_fee": fee} if fee is not None else {})}
    return await c.post(f"{API}/admin/shop/orders/{oid}/cancel", json=body, headers=h)


async def test_admin_fee_zero_is_a_full_refund_and_records_who_decided(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    admin_id = str((await db.users.find_one({"role": "admin"}))["_id"])
    async with _client() as c:
        _, oid = await _paid_order(c, db, gw, h, ch)
        done = await _admin_cancel(c, h, oid)
        assert done.status_code == 200, done.text
        d = done.json()["data"]
        assert gw.refunds == [("pay_T1", 30000)] and d["cancellation_fee"] == 0 and d["refund_amount"] == 300
        assert d["cancellation_fee_by"] == admin_id
        mine = (await c.get(f"{API}/shop/orders/{oid}", headers=ch)).json()["data"]
        assert "cancellation_fee_by" not in mine


async def test_admin_partial_fee_keeps_part_and_refunds_the_rest(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        _, oid = await _paid_order(c, db, gw, h, ch)
        d = (await _admin_cancel(c, h, oid, fee=120)).json()["data"]
        assert gw.refunds == [("pay_T1", 18000)] and d["cancellation_fee"] == 120 and d["refund_amount"] == 180
        notes = [e.get("note", "") for e in (await db.shop_orders.find_one({"order_no": d["order_no"]}))["timeline"]]
        assert any("₹120 cancellation fee kept; ₹180 refunded" in n for n in notes)


async def test_admin_fee_equal_to_paid_makes_no_refund_call_and_more_than_paid_is_refused(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        _, oid = await _paid_order(c, db, gw, h, ch)
        too_much = await _admin_cancel(c, h, oid, fee=301)
        assert too_much.status_code == 400 and (await db.shop_orders.find_one({"order_no": (await c.get(f"{API}/shop/orders/{oid}", headers=ch)).json()["data"]["order_no"]}))["status"] != "cancelled"
        d = (await _admin_cancel(c, h, oid, fee=300)).json()["data"]
        assert gw.refunds == [] and d["cancellation_fee"] == 300 and d["refund_amount"] == 0


async def test_cod_has_no_fee_path_and_a_non_admin_cannot_keep_a_fee(db, gw, cleanup):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    _, sup = await _supervisor(db, cleanup, {"shop_orders": {"view": True, "edit": True}})
    async with _client() as c:
        a = await _product(c, h, name="ZT Cod2", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        oid = (await c.post(f"{API}/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod"}, headers=ch)).json()["data"]["order"]["id"]
        assert (await _admin_cancel(c, h, oid, fee=50)).status_code == 400  # nothing was paid
        done = await _admin_cancel(c, h, oid)
        d = done.json()["data"]
        assert done.status_code == 200 and "cancellation_fee" not in d and "refund_amount" not in d and gw.refunds == []
        # a staff member who isn't an admin refunds in full and can't keep a fee
        _, oid2 = await _paid_order(c, db, gw, h, ch, pay_id="pay_T9")
        assert (await _admin_cancel(c, sup, oid2, fee=50)).status_code == 403
        full = await _admin_cancel(c, sup, oid2)
        assert full.status_code == 200 and gw.refunds == [("pay_T9", 30000)]


async def test_the_customers_own_cancel_still_uses_the_fixed_shop_fee(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        _, oid = await _paid_order(c, db, gw, h, ch)
        d = (await c.post(f"{API}/shop/orders/{oid}/cancel", json={"cancellation_fee": 0}, headers=ch)).json()["data"]
        assert d["cancellation_fee"] == 100 and d["refund_amount"] == 200 and gw.refunds == [("pay_T1", 20000)]
