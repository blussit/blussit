"""Shop product groups (collections) and combos."""
import pytest

from tests.test_shop_catalog import COLLS, _admin, _product
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def _clean(db):
    async def wipe():
        for c in (*COLLS, "shop_collections", "shop_combos"):
            await db[c].delete_many({})

    await wipe()
    yield
    await wipe()


async def test_collection_lifecycle_and_storefront(db):
    h = await _admin(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT Shampoo", price=349)
        b = await _product(c, h, name="ZT Towels", price=299)
        hidden = await _product(c, h, name="ZT Hidden", is_active=False)
        made = await c.post("/api/v1/admin/shop/collections", json={"title": "Wash Day Essentials", "product_ids": [b["id"], a["id"], hidden["id"]], "show_on_home": True}, headers=h)
        assert made.status_code == 200, made.text
        col = made.json()["data"]
        assert col["slug"] == "wash-day-essentials"
        shown = (await c.get("/api/v1/shop/collections")).json()["data"]
        assert [p["name"] for p in shown[0]["products"]] == ["ZT Towels", "ZT Shampoo"]  # the admin's order; hidden product left out
        assert (await c.get("/api/v1/shop/collections?home_only=true")).json()["data"][0]["slug"] == col["slug"]
        bad = await c.post("/api/v1/admin/shop/collections", json={"title": "Ghosts", "product_ids": ["64b000000000000000000000"]}, headers=h)
        assert bad.status_code == 400
        await c.put(f"/api/v1/admin/shop/collections/{col['id']}", json={"is_active": False}, headers=h)
        assert (await c.get("/api/v1/shop/collections")).json()["data"] == []
        assert (await c.get(f"/api/v1/shop/collections/{col['slug']}")).status_code == 404
        assert (await c.delete(f"/api/v1/admin/shop/collections/{col['id']}", headers=h)).status_code == 200


async def test_empty_group_is_not_shown(db):
    h = await _admin(db)
    async with _client() as c:
        await c.post("/api/v1/admin/shop/collections", json={"title": "Nothing Yet"}, headers=h)
        assert (await c.get("/api/v1/shop/collections")).json()["data"] == []


async def test_combo_pricing_rules_and_availability(db):
    h = await _admin(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT Shampoo", price=349, stock_qty=10)
        b = await _product(c, h, name="ZT Towels", price=299, stock_qty=3)
        items = [{"product_id": a["id"], "qty": 1}, {"product_id": b["id"], "qty": 2}]
        too_dear = await c.post("/api/v1/admin/shop/combos", json={"title": "Pricey", "items": items, "price": 1000}, headers=h)
        assert too_dear.status_code == 409  # regular total is 349 + 2*299 = 947
        same = await c.post("/api/v1/admin/shop/combos", json={"title": "Dup", "items": [items[0], items[0]], "price": 300}, headers=h)
        assert same.status_code == 400
        one = await c.post("/api/v1/admin/shop/combos", json={"title": "Single", "items": [items[0]], "price": 300}, headers=h)
        assert one.status_code == 422
        ok = await c.post("/api/v1/admin/shop/combos", json={"title": "Wash Kit", "items": items, "price": 799}, headers=h)
        assert ok.status_code == 200, ok.text
        combo = ok.json()["data"]
        assert combo["regular_total"] == 947 and combo["savings"] == 148 and combo["can_make"] == 1  # towels: 3 // 2
        pub = (await c.get("/api/v1/shop/combos")).json()["data"]
        assert pub[0]["price"] == 799 and pub[0]["in_stock"] is True and "can_make" not in pub[0]
        await c.post(f"/api/v1/admin/shop/products/{b['id']}/stock", json={"delta": -2, "reason": "damage"}, headers=h)  # 1 towel left, kit needs 2
        assert (await c.get(f"/api/v1/shop/combos/{combo['slug']}")).json()["data"]["in_stock"] is False
        raised = await c.put(f"/api/v1/admin/shop/combos/{combo['id']}", json={"price": 900}, headers=h)
        assert raised.status_code == 200 and raised.json()["data"]["price"] == 900  # 900 is still under the 947 regular total
        await c.put(f"/api/v1/admin/shop/products/{a['id']}", json={"is_active": False}, headers=h)
        assert (await c.get("/api/v1/admin/shop/combos", headers=h)).json()["data"][0]["complete"] is False
        assert (await c.delete(f"/api/v1/admin/shop/combos/{combo['id']}", headers=h)).status_code == 200


async def test_bundles_are_admin_only(db):
    from tests.test_shop_catalog import _customer_headers

    ch, _ = await _customer_headers(db)
    async with _client() as c:
        assert (await c.post("/api/v1/admin/shop/collections", json={"title": "Nope"}, headers=ch)).status_code == 403
        assert (await c.get("/api/v1/admin/shop/combos", headers=ch)).status_code == 403
