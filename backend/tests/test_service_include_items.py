"""The "what's included" tile library (a small picture + a tag) and a service's included / not-included lists."""
import pytest
from bson import ObjectId

from app.services.service_include_service import DEFAULT_ITEMS, seed_default_include_items
from tests.factories import make_customer
from tests.test_whatsapp_campaigns import _auth, _client

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def _clean(db):
    async def wipe():
        await db.service_include_items.delete_many({"name": {"$regex": "^ZT "}})
        await db.services.delete_many({"name": {"$regex": "^ZT "}})

    await wipe()
    yield
    await wipe()


async def _admin(db):
    admin = await db.users.find_one({"role": "admin"})
    return _auth(str(admin["_id"]), "admin", None, admin.get("token_version", 0))


async def _category(db):
    cat = await db.categories.find_one({"is_deleted": {"$ne": True}})
    assert cat, "seeded catalogue has a category"
    return str(cat["_id"])


async def test_defaults_are_seeded_once_and_never_overwrite_an_edit(db):
    await seed_default_include_items(db)
    n = await db.service_include_items.count_documents({"is_system": True})
    assert n >= len(DEFAULT_ITEMS)
    await db.service_include_items.update_one({"slug": "tyre-polish"}, {"$set": {"name": "Tyre Shine Edited"}})
    assert await seed_default_include_items(db) == 0
    assert (await db.service_include_items.find_one({"slug": "tyre-polish"}))["name"] == "Tyre Shine Edited"
    await db.service_include_items.update_one({"slug": "tyre-polish"}, {"$set": {"name": "Tyre Polish"}})


async def test_admin_adds_edits_hides_and_deletes_a_tile(db):
    h = await _admin(db)
    async with _client() as c:
        made = await c.post("/api/v1/service-includes", json={"name": "ZT Wheel Arch", "image": "https://cdn.example.com/arch.png"}, headers=h)
        assert made.status_code == 200, made.text
        item = made.json()["data"]
        assert item["slug"] == "zt-wheel-arch" and item["is_active"] and not item["is_system"]
        listed = (await c.get("/api/v1/service-includes", headers=h)).json()["data"]
        assert listed[-1]["id"] == item["id"], "a new tile goes last"
        dup = await c.post("/api/v1/service-includes", json={"name": "zt wheel arch", "image": "https://cdn.example.com/x.png"}, headers=h)
        assert dup.status_code == 409
        upd = await c.put(f"/api/v1/service-includes/{item['id']}", json={"name": "ZT Wheel Arch Clean", "image": "https://cdn.example.com/arch2.png"}, headers=h)
        assert upd.json()["data"]["name"] == "ZT Wheel Arch Clean"
        # the public list shows active ones only; switching off hides it from visitors but not from admins
        await c.put(f"/api/v1/service-includes/{item['id']}", json={"is_active": False}, headers=h)
        public = [i["name"] for i in (await c.get("/api/v1/service-includes")).json()["data"]]
        assert "ZT Wheel Arch Clean" not in public
        admin_all = [i["name"] for i in (await c.get("/api/v1/service-includes?active_only=false", headers=h)).json()["data"]]
        assert "ZT Wheel Arch Clean" in admin_all
        gone = await c.delete(f"/api/v1/service-includes/{item['id']}", headers=h)
        assert gone.status_code == 200
        assert (await c.delete(f"/api/v1/service-includes/{item['id']}", headers=h)).status_code == 404


async def test_only_an_admin_can_change_the_library(db):
    cust = _auth(await make_customer(db), "customer")
    async with _client() as c:
        assert (await c.get("/api/v1/service-includes")).status_code == 200  # visitors read it
        r = await c.post("/api/v1/service-includes", json={"name": "ZT Nope", "image": "https://cdn.example.com/n.png"}, headers=cust)
        assert r.status_code in (401, 403)
        assert (await c.post("/api/v1/service-includes", json={"name": "ZT Nope", "image": "https://cdn.example.com/n.png"})).status_code in (401, 403)


async def test_service_carries_its_lists_and_checks_them(db):
    await seed_default_include_items(db)
    h = await _admin(db)
    items = {i["slug"]: str(i["_id"]) async for i in db.service_include_items.find({"is_system": True})}
    cat = await _category(db)
    base = {"category_id": cat, "name": "ZT Quick Shine", "price": 449, "duration_minutes": 60, "image": "https://cdn.example.com/s.png"}
    async with _client() as c:
        ok = await c.post("/api/v1/services", json={**base, "include_item_ids": [items["exterior-foam-wash"], items["tyre-polish"], items["exterior-foam-wash"]], "exclude_item_ids": [items["seat-cleaning"]]}, headers=h)
        assert ok.status_code == 200, ok.text
        svc = ok.json()["data"]
        assert svc["include_item_ids"] == [items["exterior-foam-wash"], items["tyre-polish"]]  # de-duplicated, order kept
        assert svc["exclude_item_ids"] == [items["seat-cleaning"]]
        # an item can't be both
        both = await c.put(f"/api/v1/services/{svc['id']}", json={"exclude_item_ids": [items["exterior-foam-wash"]]}, headers=h)
        assert both.status_code == 400
        # moving one across in a single save works
        moved = await c.put(f"/api/v1/services/{svc['id']}", json={"include_item_ids": [items["exterior-foam-wash"]], "exclude_item_ids": [items["seat-cleaning"], items["tyre-polish"]]}, headers=h)
        assert moved.status_code == 200, moved.text
        assert moved.json()["data"]["exclude_item_ids"] == [items["seat-cleaning"], items["tyre-polish"]]
        # unknown / malformed ids are refused
        assert (await c.put(f"/api/v1/services/{svc['id']}", json={"include_item_ids": [str(ObjectId())]}, headers=h)).status_code == 400
        assert (await c.put(f"/api/v1/services/{svc['id']}", json={"include_item_ids": ["nope"]}, headers=h)).status_code == 400
        # the public catalogue shows the lists (visitors need them for the popup)
        got = await c.get("/api/v1/services?page_size=100")
        mine = next(s for s in got.json()["data"] if s["id"] == svc["id"])
        assert mine["include_item_ids"] == [items["exterior-foam-wash"]]
        # an old service that never set them reads back None (the site falls back to its description)
        legacy = next(s for s in got.json()["data"] if s["id"] != svc["id"])
        assert "include_item_ids" in legacy
        # a tile in use can't be deleted
        r = await c.delete(f"/api/v1/service-includes/{items['seat-cleaning']}", headers=h)
        assert r.status_code == 400 and "ZT Quick Shine" in r.text
        # an empty list is a real answer (nothing included), distinct from never set
        empty = await c.put(f"/api/v1/services/{svc['id']}", json={"exclude_item_ids": []}, headers=h)
        assert empty.json()["data"]["exclude_item_ids"] == []


PNG = (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa75\x81\x84\x00\x00\x00\x00IEND\xaeB`\x82")


async def test_admin_uploads_a_service_or_tile_picture(db):
    h = await _admin(db)
    cust = _auth(await make_customer(db), "customer")
    async with _client() as c:
        ok = await c.post("/api/v1/services/image", files={"file": ("a.png", PNG, "image/png")}, headers=h)
        assert ok.status_code == 200, ok.text
        assert ok.json()["data"]["url"]
        assert (await c.post("/api/v1/services/image", files={"file": ("a.gif", b"GIF89a", "image/gif")}, headers=h)).status_code == 400
        assert (await c.post("/api/v1/services/image", files={"file": ("a.png", b"<html>not an image</html>", "image/png")}, headers=h)).status_code == 400
        assert (await c.post("/api/v1/services/image", files={"file": ("a.png", b"", "image/png")}, headers=h)).status_code == 400
        assert (await c.post("/api/v1/services/image", files={"file": ("a.png", PNG, "image/png")}, headers=cust)).status_code in (401, 403)
    await db.uploaded_photos.delete_many({"url": ok.json()["data"]["url"]})
