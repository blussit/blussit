"""The Shop's Live switch (2026-12-18): offline = a Coming Soon storefront for customers and guests, everything
still open to the admin (and a supervisor holding a shop section); orders that already exist are never touched."""
import pytest
from bson import ObjectId

from app.services import shop_switch
from tests.test_shop_catalog import COLLS, _admin, _customer_headers, _product
from tests.test_shop_orders import MP, _items, _set
from tests.test_supervisor_rbac import _supervisor
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio

API = "/api/v1"


@pytest.fixture(autouse=True)
async def _clean(db):
    async def wipe():
        for c in (*COLLS, "shop_carts", "shop_wishlists"):
            await db[c].delete_many({})

    await wipe()
    yield
    await wipe()
    await shop_switch.set_shop_live(db, True, None)  # the suite-wide default (conftest)


async def _live(db, on: bool):
    await shop_switch.set_shop_live(db, on, None)


async def test_a_fresh_platform_starts_offline(db):
    await db["settings"].delete_many({"key": shop_switch.SETTING_KEY})
    shop_switch.reset_cache()
    assert await shop_switch.shop_live(db) is False
    async with _client() as c:
        assert (await c.get(f"{API}/features")).json()["data"]["shop_live"] is False


async def test_offline_customers_and_guests_get_nothing(db):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        p = await _product(c, h, name="ZT Hidden", stock_qty=5)
        await _live(db, False)
        for path in ("categories", "home-banners", "collections", "combos", "coupons/public", "offers/public"):
            r = await c.get(f"{API}/shop/{path}")
            assert r.status_code == 200 and r.json()["data"] == [], path
        listing = (await c.get(f"{API}/shop/products")).json()
        assert listing["data"] == [] and listing["meta"]["total"] == 0
        for method, path, body in (
            ("get", f"/shop/products/{p['slug']}", None),
            ("get", f"/shop/products/{p['slug']}/reviews", None),
            ("get", "/shop/combos/x", None),
            ("get", "/shop/collections/x", None),
            ("post", "/shop/cart/quote", {"items": _items((p["id"], 1))}),
        ):
            r = await getattr(c, method)(f"{API}{path}", **({"json": body} if body else {}))
            assert r.status_code == 403 and r.json()["error_code"] == "SHOP_OFFLINE", path
        for method, path, body in (
            ("post", "/shop/orders", {"items": _items((p["id"], 1)), "address": MP, "payment_method": "cod"}),
            ("put", "/shop/cart", {"items": [{"kind": "product", "id": p["id"], "qty": 1}]}),
            ("put", f"/shop/wishlist/{p['id']}", None),
        ):
            r = await getattr(c, method)(f"{API}{path}", headers=ch, **({"json": body} if body else {}))
            assert r.status_code == 403 and r.json()["error_code"] == "SHOP_OFFLINE", path
        assert (await c.get(f"{API}/shop/wishlist", headers=ch)).json()["data"] == {"ids": [], "products": []}


async def test_offline_the_admin_and_a_shop_supervisor_still_see_everything(db, cleanup):
    h = await _admin(db)
    _, inv = await _supervisor(db, cleanup, {"shop_inventory": {"view": True}})
    _, other = await _supervisor(db, cleanup, {"bookings": {"view": True}})
    async with _client() as c:
        p = await _product(c, h, name="ZT Visible To Admin", stock_qty=5)
        await _live(db, False)
        for who in (h, inv):
            listing = (await c.get(f"{API}/shop/products", headers=who)).json()
            assert [x["slug"] for x in listing["data"]] == [p["slug"]]
            assert (await c.get(f"{API}/shop/products/{p['slug']}", headers=who)).status_code == 200
            assert (await c.post(f"{API}/shop/cart/quote", json={"items": _items((p["id"], 1))}, headers=who)).status_code == 200
        assert (await c.get(f"{API}/shop/products", headers=other)).json()["data"] == []  # a supervisor without a shop section is a visitor
        assert (await c.get(f"{API}/admin/shop/products", headers=h)).status_code == 200  # the admin's own routes never depended on it


async def test_orders_that_already_exist_are_never_blocked(db):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=50, free_shipping_above=0, cod_enabled=True, cod_fee=0)
        order = (await c.post(f"{API}/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod"}, headers=ch)).json()["data"]["order"]
        await _live(db, False)
        assert [o["id"] for o in (await c.get(f"{API}/shop/orders", headers=ch)).json()["data"]] == [order["id"]]
        assert (await c.get(f"{API}/shop/orders/{order['id']}", headers=ch)).status_code == 200
        assert (await c.get(f"{API}/shop/orders/{order['id']}/invoice", headers=ch)).json().get("error_code") != "SHOP_OFFLINE"  # its own rule (no bill before delivery), not ours
        cancelled = await c.post(f"{API}/shop/orders/{order['id']}/cancel", json={"reason": "Changed my mind"}, headers=ch)
        assert cancelled.status_code == 200 and cancelled.json()["data"]["status"] == "cancelled"
        # The admin keeps working the shop's orders while it is offline.
        assert (await c.get(f"{API}/admin/shop/orders", headers=h)).status_code == 200


async def test_going_live_opens_it_and_only_the_admin_can_flip_it(db):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        p = await _product(c, h, name="ZT Launch", stock_qty=5)
        await _live(db, False)
        assert (await c.put(f"{API}/admin/shop/live", json={"live": True}, headers=ch)).status_code == 403
        assert (await c.put(f"{API}/admin/shop/live", json={"live": True})).status_code in (401, 403)
        assert (await c.get(f"{API}/shop/products")).json()["data"] == []
        r = await c.put(f"{API}/admin/shop/live", json={"live": True}, headers=h)
        assert r.status_code == 200 and r.json()["data"] == {"shop_live": True}
        assert (await c.get(f"{API}/features")).json()["data"]["shop_live"] is True
        assert [x["slug"] for x in (await c.get(f"{API}/shop/products")).json()["data"]] == [p["slug"]]
        assert (await c.get(f"{API}/admin/shop/live", headers=h)).json()["data"] == {"shop_live": True}
        await c.put(f"{API}/admin/shop/live", json={"live": False}, headers=h)
        assert (await c.get(f"{API}/shop/products")).json()["data"] == []
    actions = [a["action"] async for a in db.audit_logs.find({"target_id": shop_switch.SETTING_KEY}).sort("created_at", -1).limit(2)]
    assert actions == ["SHOP_OFFLINE", "SHOP_LIVE"]
    hist = [x async for x in db["settings_history"].find({"key": shop_switch.SETTING_KEY})]
    assert any(x["changes"].get("shop_live", {}).get("to") is True for x in hist)
