"""Shop home page banner carousel: admin-managed slides with an optional heading, subheading and
one button to a category."""
import pytest

from tests.test_shop_catalog import COLLS, _admin, _customer_headers
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def _clean(db):
    async def wipe():
        for c in (*COLLS, "shop_home_banners"):
            await db[c].delete_many({})

    await wipe()
    yield
    await wipe()


async def _category(c, h, name="ZT Wash Care"):
    r = await c.post("/api/v1/admin/shop/categories", json={"name": name}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["data"]


async def test_banner_lifecycle_and_storefront_order(db):
    h = await _admin(db)
    async with _client() as c:
        cat = await _category(c, h)
        made = await c.post(
            "/api/v1/admin/shop/home-banners",
            json={"image": "/img/wash-day.jpg", "heading": "Wash Day\nEssentials", "subheading": "Shampoo, towels and more.", "button_label": "Shop Wash Care", "category_id": cat["id"], "display_order": 2},
            headers=h,
        )
        assert made.status_code == 200, made.text
        banner = made.json()["data"]
        assert banner["category_slug"] == cat["slug"] and banner["button_label"] == "Shop Wash Care"

        plain = await c.post("/api/v1/admin/shop/home-banners", json={"image": "/img/offer.jpg", "display_order": 1}, headers=h)
        assert plain.status_code == 200, plain.text
        plain_banner = plain.json()["data"]
        assert plain_banner["heading"] == "" and plain_banner["button_label"] == "" and plain_banner["category_slug"] is None

        listed = (await c.get("/api/v1/admin/shop/home-banners", headers=h)).json()["data"]
        assert [b["id"] for b in listed] == [plain_banner["id"], banner["id"]]  # display_order 1 before 2

        shown = (await c.get("/api/v1/shop/home-banners")).json()["data"]
        assert [b["id"] for b in shown] == [plain_banner["id"], banner["id"]]
        assert shown[1]["category_name"] == cat["name"] and "category_id" not in shown[1]  # storefront view has no internal id

        await c.put(f"/api/v1/admin/shop/home-banners/{banner['id']}", json={"is_active": False}, headers=h)
        shown_after = (await c.get("/api/v1/shop/home-banners")).json()["data"]
        assert [b["id"] for b in shown_after] == [plain_banner["id"]]

        assert (await c.delete(f"/api/v1/admin/shop/home-banners/{plain_banner['id']}", headers=h)).status_code == 200
        still_listed = (await c.get("/api/v1/admin/shop/home-banners", headers=h)).json()["data"]
        assert [b["id"] for b in still_listed] == [banner["id"]] and still_listed[0]["is_active"] is False  # inactive, not deleted, so it still lists for admin
        assert (await c.get("/api/v1/shop/home-banners")).json()["data"] == []


async def test_button_needs_both_label_and_category(db):
    h = await _admin(db)
    async with _client() as c:
        cat = await _category(c, h)
        label_no_cat = await c.post("/api/v1/admin/shop/home-banners", json={"image": "/img/a.jpg", "button_label": "Shop Now"}, headers=h)
        assert label_no_cat.status_code == 422
        cat_no_label = await c.post("/api/v1/admin/shop/home-banners", json={"image": "/img/a.jpg", "category_id": cat["id"]}, headers=h)
        assert cat_no_label.status_code == 422
        ghost = await c.post("/api/v1/admin/shop/home-banners", json={"image": "/img/a.jpg", "button_label": "Shop Now", "category_id": "64b000000000000000000000"}, headers=h)
        assert ghost.status_code == 404

        banner = (await c.post("/api/v1/admin/shop/home-banners", json={"image": "/img/a.jpg", "button_label": "Shop Now", "category_id": cat["id"]}, headers=h)).json()["data"]
        strip_cat_keep_label = await c.put(f"/api/v1/admin/shop/home-banners/{banner['id']}", json={"clear_category": True}, headers=h)
        assert strip_cat_keep_label.status_code == 400  # would leave a label with no category to open
        both_cleared = await c.put(f"/api/v1/admin/shop/home-banners/{banner['id']}", json={"clear_category": True, "button_label": ""}, headers=h)
        assert both_cleared.status_code == 200, both_cleared.text
        assert both_cleared.json()["data"]["category_slug"] is None and both_cleared.json()["data"]["button_label"] == ""


async def test_deleted_category_hides_the_button_not_the_banner(db):
    h = await _admin(db)
    async with _client() as c:
        cat = await _category(c, h)
        banner = (await c.post("/api/v1/admin/shop/home-banners", json={"image": "/img/a.jpg", "button_label": "Shop Now", "category_id": cat["id"]}, headers=h)).json()["data"]
        await c.delete(f"/api/v1/admin/shop/categories/{cat['id']}", headers=h)
        shown = (await c.get("/api/v1/shop/home-banners")).json()["data"]
        assert len(shown) == 1 and shown[0]["id"] == banner["id"]
        assert shown[0]["category_slug"] is None and shown[0]["button_label"] == ""


async def test_banners_are_admin_only(db):
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        assert (await c.get("/api/v1/admin/shop/home-banners", headers=ch)).status_code == 403
        assert (await c.post("/api/v1/admin/shop/home-banners", json={"image": "/img/a.jpg"}, headers=ch)).status_code == 403
