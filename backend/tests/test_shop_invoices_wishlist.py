"""Customer bills (PDF invoices) and the wishlist."""
import pytest
from bson import ObjectId

from app.services.shop_invoice_service import build_invoice_data, inr
from tests.test_shop_catalog import _admin, _customer_headers, _product
from tests.test_shop_orders import ALL, MP, _items, _set, gw  # noqa: F401  (gw is a fixture)
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def _clean(db):
    async def wipe():
        for c in (*ALL, "shop_wishlists"):
            await db[c].delete_many({})

    await wipe()
    yield
    await wipe()


async def _deliver(c, h, order_id):
    for st in ("packed", "shipped", "delivered"):
        r = await c.post(f"/api/v1/admin/shop/orders/{order_id}/status", json={"status": st}, headers=h)
        assert r.status_code == 200, r.text


async def _cod_order(c, h, ch, product_id, qty=2, deliver=True, **kw):
    """A COD order; delivered by default, because a bill only exists once the order is delivered."""
    await _set(c, h, cod_enabled=True, shipping_fee=50, free_shipping_above=0, **kw)
    r = await c.post("/api/v1/shop/orders", json={"items": _items((product_id, qty)), "address": MP, "payment_method": "cod"}, headers=ch)
    assert r.status_code == 200, r.text
    order = r.json()["data"]["order"]
    if deliver:
        await _deliver(c, h, order["id"])
    return order


async def test_plain_invoice_without_a_gstin_and_it_is_frozen_once_issued(db):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=9)
        order = await _cod_order(c, h, ch, a["id"], legal_name="Blussit Car Care", address="Office, Indore", phone="9999900000")
        assert (await c.get(f"/api/v1/shop/orders/{order['id']}", headers=ch)).json()["data"]["has_invoice"] is True and order["invoice"] is None  # delivered, but the number is issued only when someone asks
        r = await c.get(f"/api/v1/shop/orders/{order['id']}/invoice", headers=ch)
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content[:5] == b"%PDF-" and len(r.content) > 2000
        assert 'filename="Blussit-Invoice-BLS-000001.pdf"' in r.headers["content-disposition"]
        row = await db.shop_orders.find_one({"order_no": order["order_no"]})
        assert row["invoice"]["tax_mode"] == "plain" and row["invoice"]["gstin"] is None and row["invoice"]["legal_name"] == "Blussit Car Care"
        again = await c.get(f"/api/v1/shop/orders/{order['id']}/invoice", headers=ch)
        assert 'BLS-000001' in again.headers["content-disposition"]  # same number every time
        # Registering for GST later must not rewrite the bill the customer already holds.
        await _set(c, h, gstin="23ABCDE1234F1Z5", legal_name="Blussit Pvt Ltd")
        row2 = await db.shop_orders.find_one({"order_no": order["order_no"]})
        assert row2["invoice"] == row["invoice"]
        shown = (await c.get(f"/api/v1/shop/orders/{order['id']}", headers=ch)).json()["data"]
        assert shown["invoice"]["number"] == "BLS-000001"
        data = build_invoice_data(row2, row2["invoice"])
        assert data["tax_mode"] is False and data["tax_total"] == 0 and data["total"] == 650


async def test_tax_invoice_splits_inclusive_gst_after_a_gstin_is_saved(db):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT Taxed", price=118, stock_qty=9, gst_rate=18, hsn_code="3405")
        await _set(c, h, gstin="23ABCDE1234F1Z5", delivery_states=[])
        order = await _cod_order(c, h, ch, a["id"], qty=1)
        await c.get(f"/api/v1/shop/orders/{order['id']}/invoice", headers=ch)
        row = await db.shop_orders.find_one({"order_no": order["order_no"]})
        assert row["invoice"]["tax_mode"] == "tax" and row["items"][0]["hsn"] == "3405"
        d = build_invoice_data(row, row["invoice"])
        item = d["rows"][0]
        assert item["taxable"] == 100.0 and item["tax"] == 18.0 and d["intra"] is True  # Indore -> Indore: CGST + SGST
        assert abs(d["cgst"] - d["sgst"]) <= 0.01 and round(d["cgst"] + d["sgst"], 2) == d["tax_total"]  # the two halves always add up to the tax
        assert d["extras"][0]["name"] == "Shipping" and d["extras"][0]["rate"] == 18.0  # shipping follows the goods
        assert d["total"] == 118 + 50


async def test_invoice_access_rules(db):
    h = await _admin(db)
    ch1, _ = await _customer_headers(db)
    ch2, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=9)
        order = await _cod_order(c, h, ch1, a["id"])
        assert (await c.get(f"/api/v1/shop/orders/{order['id']}/invoice", headers=ch2)).status_code == 404  # someone else's bill
        assert (await c.get(f"/api/v1/shop/orders/{order['id']}/invoice")).status_code in (401, 403)
        admin_copy = await c.get(f"/api/v1/admin/shop/orders/{order['id']}/invoice", headers=h)
        assert admin_copy.status_code == 200 and admin_copy.content[:4] == b"%PDF"
        assert (await c.get(f"/api/v1/admin/shop/orders/{order['id']}/invoice", headers=ch1)).status_code == 403
        gone = await _cod_order(c, h, ch1, a["id"], qty=1, deliver=False)
        await c.post(f"/api/v1/shop/orders/{gone['id']}/cancel", json={}, headers=ch1)
        assert (await c.get(f"/api/v1/shop/orders/{gone['id']}/invoice", headers=ch1)).status_code == 409  # a cancelled order has no bill


async def test_unpaid_online_order_has_no_bill_yet(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=9)
        r = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP}, headers=ch)).json()["data"]["order"]
        assert r["has_invoice"] is False
        assert (await c.get(f"/api/v1/shop/orders/{r['id']}/invoice", headers=ch)).status_code == 409


async def test_invoice_numbers_are_unique_across_orders(db):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=9)
        o1 = await _cod_order(c, h, ch, a["id"], qty=1)
        o2 = await _cod_order(c, h, ch, a["id"], qty=1)
        r1 = await c.get(f"/api/v1/shop/orders/{o1['id']}/invoice", headers=ch)
        r2 = await c.get(f"/api/v1/shop/orders/{o2['id']}/invoice", headers=ch)
        assert "BLS-000001" in r1.headers["content-disposition"] and "BLS-000002" in r2.headers["content-disposition"]


async def test_money_formatting_uses_indian_grouping():
    assert inr(1234567) == "₹12,34,567" and inr(999) == "₹999" and inr(1234.5) == "₹1,234.50"


async def test_wishlist_add_remove_list_and_privacy(db):
    h = await _admin(db)
    ch1, _ = await _customer_headers(db)
    ch2, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=9)
        b = await _product(c, h, name="ZT B", price=200, stock_qty=9)
        hid = await _product(c, h, name="ZT Hidden", price=100, stock_qty=9)
        assert (await c.get("/api/v1/shop/wishlist")).status_code in (401, 403)
        assert (await c.put(f"/api/v1/shop/wishlist/{a['id']}", headers=ch1)).json()["data"] == [a["id"]]
        await c.put(f"/api/v1/shop/wishlist/{a['id']}", headers=ch1)  # adding twice does nothing
        await c.put(f"/api/v1/shop/wishlist/{b['id']}", headers=ch1)
        await c.put(f"/api/v1/shop/wishlist/{hid['id']}", headers=ch1)
        await c.put(f"/api/v1/admin/shop/products/{hid['id']}", json={"is_active": False}, headers=h)
        wl = (await c.get("/api/v1/shop/wishlist", headers=ch1)).json()["data"]
        assert wl["ids"] == [a["id"], b["id"], hid["id"]] and [p["name"] for p in wl["products"]] == ["ZT B", "ZT A"]  # newest first, hidden one not shown
        assert "stock_qty" not in wl["products"][0]
        assert (await c.get("/api/v1/shop/wishlist/ids", headers=ch2)).json()["data"] == []  # nobody else's list
        assert (await c.delete(f"/api/v1/shop/wishlist/{a['id']}", headers=ch1)).json()["data"] == [b["id"], hid["id"]]
        assert (await c.put(f"/api/v1/shop/wishlist/{ObjectId()}", headers=ch1)).status_code == 404


async def test_last_address_is_reused_for_the_next_order(db):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=9)
        assert (await c.get("/api/v1/shop/orders/last-address/me", headers=ch)).json()["data"] is None
        await _cod_order(c, h, ch, a["id"])
        got = (await c.get("/api/v1/shop/orders/last-address/me", headers=ch)).json()["data"]
        assert got["pincode"] == "452001" and got["city"] == "Indore"


async def test_the_bill_exists_only_once_the_order_is_delivered(db):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=9)
        order = await _cod_order(c, h, ch, a["id"], deliver=False)
        url = f"/api/v1/shop/orders/{order['id']}/invoice"
        admin_url = f"/api/v1/admin/shop/orders/{order['id']}/invoice"
        for step in ("confirmed", "packed", "shipped"):
            if step != "confirmed":
                await c.post(f"/api/v1/admin/shop/orders/{order['id']}/status", json={"status": step}, headers=h)
            shown = (await c.get(f"/api/v1/shop/orders/{order['id']}", headers=ch)).json()["data"]
            assert shown["has_invoice"] is False, step
            assert (await c.get(url, headers=ch)).status_code == 409, step
            assert (await c.get(admin_url, headers=h)).status_code == 409, step  # not for the admin either: no number is issued early
        assert await db.shop_counters.find_one({"_id": "invoice"}) is None  # nothing was numbered
        await c.post(f"/api/v1/admin/shop/orders/{order['id']}/status", json={"status": "delivered"}, headers=h)
        assert (await c.get(f"/api/v1/shop/orders/{order['id']}", headers=ch)).json()["data"]["has_invoice"] is True
        assert (await c.get(url, headers=ch)).status_code == 200
        # A return after delivery keeps the bill the customer already has.
        await c.post(f"/api/v1/admin/shop/orders/{order['id']}/status", json={"status": "returned", "restock": True}, headers=h)
        assert (await c.get(url, headers=ch)).status_code == 200


async def test_returned_before_delivery_has_no_bill(db):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=9)
        order = await _cod_order(c, h, ch, a["id"], deliver=False)
        for st in ("shipped", "returned"):  # came back undelivered
            await c.post(f"/api/v1/admin/shop/orders/{order['id']}/status", json={"status": st}, headers=h)
        assert (await c.get(f"/api/v1/shop/orders/{order['id']}/invoice", headers=ch)).status_code == 409
