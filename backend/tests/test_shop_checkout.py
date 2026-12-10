"""What the one-page checkout is told: the original (MRP) total and the coupons that fit the cart."""
import pytest

from tests.test_shop_catalog import _admin, _customer_headers, _product
from tests.test_shop_orders import ALL, MP, _items, _set
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def _clean(db):
    async def wipe():
        for c in (*ALL, "shop_coupons", "shop_offers"):
            await db[c].delete_many({})

    await wipe()
    yield
    await wipe()


async def test_mrp_total_and_coupon_strip(db):
    async with _client() as c:
        ah = await _admin(db)
        await _set(c, ah, cod_enabled=True)
        marked = await _product(c, ah, price=399, mrp=499, opening_stock=10, stock_qty=10)
        plain = await _product(c, ah, name="ZT Cloth", price=100, mrp=None, opening_stock=10, stock_qty=10)
        for body in ({"code": "SAVE50", "title": "Flat 50", "kind": "flat", "value": 50}, {"code": "BIG", "title": "Big cart", "kind": "flat", "value": 200, "min_cart_value": 5000},
                     {"code": "SECRET", "title": "Private", "kind": "flat", "value": 10, "is_public": False}):
            assert (await c.post("/api/v1/admin/shop/coupons", headers=ah, json={"is_public": True, **body})).status_code == 200
        items = _items((marked["id"], 2), (plain["id"], 1))
        q = (await c.post("/api/v1/shop/cart/quote", json={"items": items})).json()["data"]
        assert (q["mrp_total"], q["subtotal"]) == (499 * 2 + 100, 399 * 2 + 100) and q["coupons"] == []
        offered = (await c.post("/api/v1/shop/cart/quote", json={"items": items, "with_coupons": True, "coupon_code": "SAVE50"})).json()["data"]
        assert [(x["code"], x["discount"]) for x in offered["coupons"]] == [("SAVE50", 50), ("BIG", 0)]
        assert "more" in offered["coupons"][1]["reason"] and offered["coupon_discount"] == 50
        ch, _ = await _customer_headers(db)
        order = (await c.post("/api/v1/shop/orders", headers=ch, json={"items": items, "address": MP, "payment_method": "cod"})).json()["data"]["order"]
        assert order["mrp_total"] == 1098

        once = {"code": "ONCE", "title": "One time", "kind": "flat", "value": 500, "per_user_limit": 1, "is_public": True}
        assert (await c.post("/api/v1/admin/shop/coupons", headers=ah, json=once)).status_code == 200
        await c.post("/api/v1/shop/orders", headers=ch, json={"items": items, "address": MP, "payment_method": "cod", "coupon_code": "ONCE"})
        mine = (await c.post("/api/v1/shop/cart/quote", headers=ch, json={"items": items, "with_coupons": True})).json()["data"]["coupons"]
        assert [(x["code"], x["used"]) for x in mine] == [("SAVE50", False), ("BIG", False), ("ONCE", True)]  # usable first, used last


async def test_product_page_says_returns_only_when_set_and_lists_its_offers(db):
    async with _client() as c:
        ah = await _admin(db)
        await _set(c, ah, return_days=None, replace_days=None)
        a = await _product(c, ah, price=399, mrp=499, opening_stock=5)
        b = await _product(c, ah, name="ZT Other", price=100, mrp=None, opening_stock=5)
        await c.post("/api/v1/admin/shop/coupons", headers=ah, json={"code": "ONLYA", "title": "On polish", "kind": "flat", "value": 20, "scope": "product", "target_ids": [a["id"]], "is_public": True})
        await c.post("/api/v1/admin/shop/coupons", headers=ah, json={"code": "HIDDEN", "title": "Private", "kind": "flat", "value": 20, "is_public": False})
        page = lambda p: c.get(f"/api/v1/shop/products/{p['slug']}")
        got = (await page(a)).json()["data"]
        assert got["return_days"] is None and got["replace_days"] is None  # nothing promised until the admin says so
        assert [o["code"] for o in got["offers_here"]] == ["ONLYA"]
        assert (await page(b)).json()["data"]["offers_here"] == []
        await _set(c, ah, return_days=7, replace_days=10)
        await c.put(f"/api/v1/admin/shop/products/{b['id']}", headers=ah, json={"return_days": 0})
        assert ((await page(a)).json()["data"]["return_days"], (await page(a)).json()["data"]["replace_days"]) == (7, 10)
        assert ((await page(b)).json()["data"]["return_days"], (await page(b)).json()["data"]["replace_days"]) == (0, 10)
        await _set(c, ah, return_days=None)  # the admin can take the promise back
        assert (await page(a)).json()["data"]["return_days"] is None
