"""Cart recovery: a signed-in customer's cart mirrored server-side, admin list + WhatsApp reminder."""
import pytest
from bson import ObjectId

from tests.test_shop_catalog import COLLS, _admin, _customer_headers, _product
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def _clean(db):
    async def wipe():
        for c in (*COLLS, "shop_carts", "whatsapp_outbox", "whatsapp_templates"):
            await db[c].delete_many({})

    await wipe()
    yield
    await wipe()


async def test_syncing_an_empty_cart_removes_the_row(db):
    h = await _admin(db)
    ch, cust = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT Shampoo", price=349)
        assert (await c.put("/api/v1/shop/cart", json={"items": [{"kind": "product", "id": a["id"], "qty": 2}]}, headers=ch)).status_code == 200
        listed = (await c.get("/api/v1/admin/shop/carts", headers=h)).json()["data"]
        assert len(listed) == 1 and listed[0]["customer_id"] == str(cust["_id"])
        assert listed[0]["customer_name"] == cust["full_name"] and listed[0]["phone"] == cust["phone"]
        assert listed[0]["items"][0]["name"] == "ZT Shampoo" and listed[0]["items"][0]["qty"] == 2
        assert listed[0]["cart_value"] == 349 * 2
        # IST, never a naive/UTC-looking string the frontend could misread as its own local time
        # (the exact bug class docs/KNOWN_ISSUES.md's "self-inflicted" entry is named for).
        assert listed[0]["updated_at"].endswith("+05:30")

        assert (await c.put("/api/v1/shop/cart", json={"items": []}, headers=ch)).status_code == 200
        assert (await c.get("/api/v1/admin/shop/carts", headers=h)).json()["data"] == []


async def test_only_a_customer_can_sync_a_cart(db):
    h = await _admin(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT Shampoo", price=349)
        assert (await c.put("/api/v1/shop/cart", json={"items": [{"kind": "product", "id": a["id"], "qty": 1}]}, headers=h)).status_code == 403
        assert (await c.put("/api/v1/shop/cart", json={"items": [{"kind": "product", "id": a["id"], "qty": 1}]})).status_code in (401, 403)


async def test_a_gone_product_drops_out_of_the_cart_view_not_the_whole_row(db):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT Stays", price=200)
        b = await _product(c, h, name="ZT Goes", price=100)
        await c.put("/api/v1/shop/cart", json={"items": [{"kind": "product", "id": a["id"], "qty": 1}, {"kind": "product", "id": b["id"], "qty": 1}]}, headers=ch)
        await c.delete(f"/api/v1/admin/shop/products/{b['id']}", headers=h)
        listed = (await c.get("/api/v1/admin/shop/carts", headers=h)).json()["data"]
        assert len(listed) == 1 and [i["name"] for i in listed[0]["items"]] == ["ZT Stays"]

        await c.delete(f"/api/v1/admin/shop/products/{a['id']}", headers=h)
        assert (await c.get("/api/v1/admin/shop/carts", headers=h)).json()["data"] == []


async def test_carts_are_admin_only(db):
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        assert (await c.get("/api/v1/admin/shop/carts", headers=ch)).status_code == 403
        assert (await c.post("/api/v1/admin/shop/carts/x/remind", headers=ch)).status_code == 403


async def test_reminder_is_sent_once_then_cools_down(db):
    h = await _admin(db)
    ch, cust = await _customer_headers(db)
    async with _client() as c:
        empty = await c.post(f"/api/v1/admin/shop/carts/{cust['_id']}/remind", headers=h)
        assert empty.status_code == 404

        a = await _product(c, h, name="ZT Shampoo", price=349)
        await c.put("/api/v1/shop/cart", json={"items": [{"kind": "product", "id": a["id"], "qty": 1}]}, headers=ch)

        sent = await c.post(f"/api/v1/admin/shop/carts/{cust['_id']}/remind", headers=h)
        assert sent.status_code == 200, sent.text
        outbox = await db.whatsapp_outbox.find_one({"phone": cust["phone"]})
        assert outbox is not None and "ZT Shampoo" in outbox["message"] and "/products/zt-shampoo" in outbox["message"]
        assert (await db.shop_carts.find_one({"_id": str(cust["_id"])}))["last_reminded_at"] is not None

        again = await c.post(f"/api/v1/admin/shop/carts/{cust['_id']}/remind", headers=h)
        assert again.status_code == 409 and "hours" in again.json()["message"]


async def test_reminder_respects_marketing_opt_out(db):
    h = await _admin(db)
    ch, cust = await _customer_headers(db)
    async with _client() as c:
        await db.users.update_one({"_id": ObjectId(cust["_id"])}, {"$set": {"marketing_opt_out": True}})
        a = await _product(c, h, name="ZT Shampoo", price=349)
        await c.put("/api/v1/shop/cart", json={"items": [{"kind": "product", "id": a["id"], "qty": 1}]}, headers=ch)
        refused = await c.post(f"/api/v1/admin/shop/carts/{cust['_id']}/remind", headers=h)
        assert refused.status_code == 400 and "opted out" in refused.json()["message"]
