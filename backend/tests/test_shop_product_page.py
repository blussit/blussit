"""Product page content (ordered pictures and videos, how-to-use, details table, pack-size options) and order follow-up
(courier + tracking on the order, help requests with a reply from the team)."""
import pytest
from bson import ObjectId

from app.core import storage
from tests.test_shop_catalog import _admin, _customer_headers, _product
from tests.test_shop_orders import ALL, MP, _items
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio

MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41" + b"\x00" * 200
WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 200
MOV = b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00qt  " + b"\x00" * 200


@pytest.fixture(autouse=True)
async def _clean(db):
    for c in (*ALL, "notifications"):
        await db[c].delete_many({})
    yield
    for c in (*ALL, "notifications"):
        await db[c].delete_many({})


@pytest.fixture
def vault(tmp_path, monkeypatch):
    """Uploads go to a throwaway folder, never the dev uploads directory."""
    monkeypatch.setattr(storage, "upload_root", lambda: tmp_path)
    monkeypatch.setattr(storage.settings, "STORAGE_PROVIDER", "local")
    return tmp_path


async def _upload_video(c, h, data: bytes, name="clip.mp4", mime="video/mp4"):
    return await c.post("/api/v1/admin/shop/video", files={"file": (name, data, mime)}, headers=h)


async def test_video_upload_accepts_mp4_and_webm_only(db, vault):
    h = await _admin(db)
    async with _client() as c:
        ok = await _upload_video(c, h, MP4)
        assert ok.status_code == 200 and ok.json()["data"]["url"].endswith(".mp4")
        assert (await _upload_video(c, h, WEBM, "c.webm", "video/webm")).json()["data"]["url"].endswith(".webm")
        # the stored type comes from the bytes: a script labelled video/mp4 is refused, and so is a phone .mov
        assert (await _upload_video(c, h, b"<script>alert(1)</script>" * 20)).status_code == 400
        assert (await _upload_video(c, h, MOV, "c.mov", "video/quicktime")).status_code == 400
        assert (await _upload_video(c, h, b"")).status_code == 400


async def test_video_upload_size_cap_and_admin_only(db, vault, monkeypatch):
    monkeypatch.setattr(storage, "MAX_VIDEO_BYTES", 1024)
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        assert (await _upload_video(c, h, MP4 + b"\x00" * 2000)).status_code == 400
        assert (await _upload_video(c, ch, MP4)).status_code == 403


async def test_media_order_is_kept_and_images_follow_it(db, vault):
    h = await _admin(db)
    async with _client() as c:
        v = (await _upload_video(c, h, MP4)).json()["data"]["url"]
        media = [
            {"type": "image", "url": "https://img.example.com/b.jpg"},
            {"type": "video", "url": v},
            {"type": "youtube", "url": "https://youtu.be/dQw4w9WgXcQ?t=5"},
            {"type": "image", "url": "https://img.example.com/a.jpg"},
        ]
        p = await _product(c, h, media=media)
        assert [m["type"] for m in p["media"]] == ["image", "video", "youtube", "image"]
        assert p["media"][2]["url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        assert p["images"] == ["https://img.example.com/b.jpg", "https://img.example.com/a.jpg"]
        # the admin reorders: the video first, a picture last
        new = [media[1], media[3], media[0]]
        r = await c.put(f"/api/v1/admin/shop/products/{p['id']}", json={"media": new}, headers=h)
        assert r.status_code == 200
        shown = (await c.get(f"/api/v1/shop/products/{p['slug']}")).json()["data"]
        assert [m["type"] for m in shown["media"]] == ["video", "image", "image"]
        assert shown["images"] == ["https://img.example.com/a.jpg", "https://img.example.com/b.jpg"]


async def test_media_rejects_foreign_videos_and_bad_links(db, vault):
    h = await _admin(db)
    async with _client() as c:
        for bad in ({"type": "video", "url": "https://evil.example.com/x.mp4"}, {"type": "youtube", "url": "https://example.com/watch"}, {"type": "image", "url": "javascript:alert(1)"}):
            r = await c.post("/api/v1/admin/shop/products", json={"name": "ZT Bad", "price": 10, "weight_grams": 500, "media": [bad]}, headers=h)
            assert r.status_code == 422, bad


async def test_older_products_and_image_only_edits_still_work(db, vault):
    h = await _admin(db)
    async with _client() as c:
        v = (await _upload_video(c, h, MP4)).json()["data"]["url"]
        p = await _product(c, h, images=["https://img.example.com/one.jpg"])
        assert p["media"] == [{"type": "image", "url": "https://img.example.com/one.jpg"}]
        await c.put(f"/api/v1/admin/shop/products/{p['id']}", json={"media": [{"type": "image", "url": "https://img.example.com/one.jpg"}, {"type": "video", "url": v}]}, headers=h)
        # an older client that only sends `images` must not lose the video
        r = await c.put(f"/api/v1/admin/shop/products/{p['id']}", json={"images": ["https://img.example.com/two.jpg"]}, headers=h)
        assert [m["type"] for m in r.json()["data"]["media"]] == ["image", "video"]
        # a product saved before media existed still shows its pictures
        await db.shop_products.update_one({"_id": ObjectId(p["id"])}, {"$unset": {"media": ""}, "$set": {"images": ["https://img.example.com/old.jpg"]}})
        shown = (await c.get(f"/api/v1/shop/products/{p['slug']}")).json()["data"]
        assert shown["media"] == [{"type": "image", "url": "https://img.example.com/old.jpg"}]


async def test_how_to_use_and_details_table_show_on_the_page(db):
    h = await _admin(db)
    async with _client() as c:
        p = await _product(c, h, how_to_use="Shake well\nSpray on a cool panel\nWipe with a microfibre cloth", specs=[{"label": "Finish", "value": "Gloss"}, {"label": "Pack Size", "value": "500 ml"}])
        shown = (await c.get(f"/api/v1/shop/products/{p['slug']}")).json()["data"]
        assert shown["how_to_use"].splitlines()[1] == "Spray on a cool panel"
        assert shown["specs"] == [{"label": "Finish", "value": "Gloss"}, {"label": "Pack Size", "value": "500 ml"}]
        bad = await c.put(f"/api/v1/admin/shop/products/{p['id']}", json={"specs": [{"label": " ", "value": "x"}]}, headers=h)
        assert bad.status_code == 422


async def test_pack_size_options_link_products_of_one_group(db):
    h = await _admin(db)
    async with _client() as c:
        small = await _product(c, h, name="ZT Shampoo", size_label="250 ml", price=199, mrp=None, option_group="ZT Shampoo")
        big = await _product(c, h, name="ZT Shampoo Large", size_label="1 L", price=599, mrp=None, option_group="zt shampoo", stock_qty=0)
        solo = await _product(c, h, name="ZT Solo", price=99, mrp=None)
        page = (await c.get(f"/api/v1/shop/products/{small['slug']}")).json()["data"]
        assert [(o["label"], o["price"], o["current"], o["in_stock"]) for o in page["options"]] == [("250 ml", 199, True, True), ("1 L", 599, False, False)]
        assert "option_group" not in page
        assert (await c.get(f"/api/v1/shop/products/{solo['slug']}")).json()["data"]["options"] == []
        # hiding one size leaves a single product, so no chooser is shown
        await c.put(f"/api/v1/admin/shop/products/{big['id']}", json={"is_active": False}, headers=h)
        assert (await c.get(f"/api/v1/shop/products/{small['slug']}")).json()["data"]["options"] == []
        # clearing the group removes the link
        await c.put(f"/api/v1/admin/shop/products/{big['id']}", json={"is_active": True, "option_group": ""}, headers=h)
        assert (await c.get(f"/api/v1/shop/products/{small['slug']}")).json()["data"]["options"] == []


async def _cod_order(c, h, ch):
    a = await _product(c, h, name="ZT Wax", price=300, stock_qty=10)
    await c.put("/api/v1/admin/shop/settings", json={"shipping_fee": 0, "cod_enabled": True}, headers=h)
    r = await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod"}, headers=ch)
    return r.json()["data"]["order"]["id"]


async def test_shipping_details_reach_the_customer_and_can_be_edited(db):
    h = await _admin(db)
    ch, cust = await _customer_headers(db)
    async with _client() as c:
        oid = await _cod_order(c, h, ch)
        assert (await c.get(f"/api/v1/shop/orders/{oid}", headers=ch)).json()["data"]["shipment"] is None
        step = lambda s, **kw: c.post(f"/api/v1/admin/shop/orders/{oid}/status", json={"status": s, **kw}, headers=h)
        assert (await step("packed")).status_code == 200
        sh = await step("shipped", courier="Delhivery", tracking_no="1234567890", expected_delivery="2026-12-20", note="internal only")
        assert sh.status_code == 200
        mine = (await c.get(f"/api/v1/shop/orders/{oid}", headers=ch)).json()["data"]["shipment"]
        assert mine["courier"] == "Delhivery" and mine["expected_delivery"] == "2026-12-20"
        assert mine["shipped_at"].endswith(("Z", "+00:00", "+05:30"))  # always carries a zone, so browsers agree on the moment
        assert mine["tracking_url"] == "https://www.delhivery.com/track/package/1234567890"  # worked out from the courier
        # a customer is told in the bell, and the internal note stays internal
        bell = await db.notifications.find_one({"user_id": str(cust["_id"]), "title": "Your order is on the way"})
        assert bell and "Delhivery" in bell["message"]
        assert "internal only" not in str((await c.get(f"/api/v1/shop/orders/{oid}", headers=ch)).json()["data"])
        # fixing a wrong number later
        up = await c.put(f"/api/v1/admin/shop/orders/{oid}/shipment", json={"courier": "Local Rider", "tracking_no": "", "tracking_url": "https://track.example.com/x"}, headers=h)
        assert up.status_code == 200 and up.json()["data"]["shipment"]["courier"] == "Local Rider" and up.json()["data"]["shipment"]["shipped_at"]
        assert (await c.put(f"/api/v1/admin/shop/orders/{oid}/shipment", json={"tracking_url": "javascript:alert(1)"}, headers=h)).status_code == 422
        await step("delivered")
        assert await db.notifications.find_one({"user_id": str(cust["_id"]), "title": "Your order was delivered"})
        assert (await c.put(f"/api/v1/admin/shop/orders/{oid}/shipment", json={"courier": "x"}, headers=h)).status_code == 409
        assert (await c.put(f"/api/v1/admin/shop/orders/{oid}/shipment", json={"courier": "x"}, headers=ch)).status_code == 403


async def test_help_request_reply_and_resolve(db):
    h = await _admin(db)
    ch, cust = await _customer_headers(db)
    other, _ = await _customer_headers(db)
    async with _client() as c:
        oid = await _cod_order(c, h, ch)
        ask = {"topic": "where_is_my_order", "message": "It has been four days, any update please?"}
        r = await c.post(f"/api/v1/shop/orders/{oid}/help", json=ask, headers=ch)
        assert r.status_code == 200 and r.json()["data"]["help"][0]["status"] == "open" and r.json()["data"]["help"][0]["topic_label"] == "Where Is My Order"
        assert (await c.post(f"/api/v1/shop/orders/{oid}/help", json=ask, headers=ch)).status_code == 409  # same topic already open
        assert (await c.post(f"/api/v1/shop/orders/{oid}/help", json={"topic": "other", "message": "hi"}, headers=ch)).status_code == 422
        assert (await c.post(f"/api/v1/shop/orders/{oid}/help", json=ask, headers=other)).status_code == 404  # someone else's order
        assert (await c.post(f"/api/v1/shop/orders/{oid}/help", json=ask)).status_code in (401, 403)
        # the team sees it in the list and the counters
        assert [o["order_no"] for o in (await c.get("/api/v1/admin/shop/orders?status=help", headers=h)).json()["data"]] == ["ORD-000001"]
        assert (await c.get("/api/v1/admin/shop/sales?days=7", headers=h)).json()["data"]["help_open"] == 1
        hid = r.json()["data"]["help"][0]["id"]
        assert (await c.post(f"/api/v1/admin/shop/orders/{oid}/help/{hid}/reply", json={"message": "", "resolve": False}, headers=h)).status_code == 400
        rep = await c.post(f"/api/v1/admin/shop/orders/{oid}/help/{hid}/reply", json={"message": "It ships today with a tracking link.", "resolve": True}, headers=h)
        assert rep.status_code == 200 and rep.json()["data"]["help_open"] == 0
        mine = (await c.get(f"/api/v1/shop/orders/{oid}", headers=ch)).json()["data"]["help"][0]
        assert mine["status"] == "resolved" and mine["reply"].startswith("It ships today")
        assert await db.notifications.find_one({"user_id": str(cust["_id"]), "title": "Reply from Blussit"})
        assert (await c.get("/api/v1/admin/shop/orders?status=help", headers=h)).json()["data"] == []
        # resolved, so a new question on the same topic is fine
        assert (await c.post(f"/api/v1/shop/orders/{oid}/help", json=ask, headers=ch)).status_code == 200
