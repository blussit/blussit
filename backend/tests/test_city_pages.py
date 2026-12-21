"""SEO city landing pages: one page per served customer city, the words owned by the admin in the database.

The public list is what the frontend build turns into /car-wash-in-<slug> pages and sitemap URLs, so it must: list only
customer-facing names (a center's management name never), be computed on read (a GET never writes), honour the admin's
intro / questions / areas / on-off switch, and refuse everyone but admin and a supervisor with the Website section."""
import pytest
from bson import ObjectId

from app.core.permissions import clean_permissions
from app.services.city_pages_service import CityPagesService, clean_entry, default_intro, slugify
from tests.factories import make_manager, make_service_center
from tests.test_whatsapp_campaigns import _auth, _client

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def rig(db, cleanup):
    """A center whose management city is "Alphaville Hub" covering Betaton and Gammaton, and a center of its own for
    Deltaburg — unique names, so the rest of the suite's centers don't matter."""
    hub = await make_service_center(db, working_hours_start="07:00", working_hours_end="19:00")
    await db.service_centers.update_one(
        {"_id": ObjectId(hub)}, {"$set": {"location.city": "Alphaville Hub", "location.covered_cities": ["Betaton", "Gammaton"]}},
    )
    solo = await make_service_center(db, working_hours_start="08:00", working_hours_end="18:00")
    await db.service_centers.update_one({"_id": ObjectId(solo)}, {"$set": {"location.city": "Deltaburg"}})
    zones = await db.service_zones.insert_many([
        {"name": "Old Town", "service_center_id": solo, "is_active": True, "is_deleted": False},
        {"name": "Lake Side", "service_center_id": solo, "is_active": True, "is_deleted": False},
        {"name": "Hidden Zone", "service_center_id": solo, "is_active": False, "is_deleted": False},
        {"name": "Hub Zone", "service_center_id": hub, "is_active": True, "is_deleted": False},
    ])
    cleanup.extend([
        ("service_centers", {"_id": {"$in": [ObjectId(hub), ObjectId(solo)]}}),
        ("service_zones", {"_id": {"$in": zones.inserted_ids}}),
        ("settings", {"key": "city_pages"}),
        ("settings_history", {"key": "city_pages"}),
    ])
    await db.settings.delete_many({"key": "city_pages"})
    return {"hub": hub, "solo": solo}


async def _admin_h(db):
    admin = await db.users.find_one({"role": "admin"})
    return _auth(str(admin["_id"]), "admin", None, admin.get("token_version", 0))


async def _supervisor(db, cleanup, permissions: dict) -> dict:
    res = await db.users.insert_one({
        "full_name": "Sam Supervisor", "phone": f"9{str(ObjectId())[-9:]}", "role": "supervisor", "status": "active",
        "is_deleted": False, "permissions": clean_permissions(permissions), "center_scope": None, "token_version": 0,
    })
    cleanup.append(("users", {"_id": res.inserted_id}))
    return _auth(str(res.inserted_id), "supervisor", None, 0)


def _by_slug(rows: list[dict]) -> dict:
    return {r["slug"]: r for r in rows}


def test_slugs_are_lowercase_hyphenated():
    assert slugify("Greater Noida") == "greater-noida"
    assert slugify("  Delhi/NCR ") == "delhi-ncr"
    assert slugify("Gurugram") == "gurugram"
    assert slugify("") == ""


async def test_public_list_has_customer_cities_only_and_defaults(db, rig):
    async with _client() as c:
        res = await c.get("/api/v1/content/city-pages")
    assert res.status_code == 200
    pages = _by_slug(res.json()["data"])
    # The center's management name is never a page; each covered city and the single-city center are.
    assert "alphaville-hub" not in pages
    assert {"betaton", "gammaton", "deltaburg"} <= set(pages)
    beta = pages["betaton"]
    assert beta["path"] == "/car-wash-in-betaton" and beta["name"] == "Betaton" and beta["enabled"] is True
    assert beta["custom_intro"] is False and "Betaton" in beta["intro"] and "7:00 AM – 7:00 PM" in beta["intro"]
    assert beta["hours"] == "7:00 AM – 7:00 PM" and pages["deltaburg"]["hours"] == "8:00 AM – 6:00 PM"
    # A center covering several cities has zones for all of them: none is shown on one city's page.
    assert beta["areas"] == [] and pages["gammaton"]["areas"] == []
    # A center that serves only this city: its active zones are the areas.
    assert pages["deltaburg"]["areas"] == ["Lake Side", "Old Town"]


async def test_reading_never_writes_the_setting(db, rig):
    async with _client() as c:
        await c.get("/api/v1/content/city-pages")
        await c.get("/api/v1/content/city-pages/admin", headers=await _admin_h(db))
    assert await db.settings.count_documents({"key": "city_pages"}) == 0


async def test_admin_edit_is_stored_and_served(db, rig):
    h = await _admin_h(db)
    body = {
        "intro": "  Betaton  has <b>many</b> societies.  Park in the basement or on the lane.  ",
        "extra_faqs": [{"q": "Do you wash in basements?", "a": "Yes, if a tap and a socket are within reach."}],
        "areas": ["Sector 1", "sector 1", "Lakeview Society", ""],
    }
    async with _client() as c:
        res = await c.put("/api/v1/content/city-pages/betaton", headers=h, json=body)
        assert res.status_code == 200, res.text
        saved = res.json()["data"]
        assert saved["custom_intro"] is True
        assert saved["intro"] == "Betaton has bmany/b societies. Park in the basement or on the lane."
        assert saved["areas"] == ["Sector 1", "Lakeview Society"]
        assert saved["extra_faqs"] == [{"q": "Do you wash in basements?", "a": "Yes, if a tap and a socket are within reach."}]
        public = _by_slug((await c.get("/api/v1/content/city-pages")).json()["data"])
        assert public["betaton"]["intro"] == saved["intro"]
        # Another city is untouched and still on its computed default.
        assert public["gammaton"]["custom_intro"] is False
    stored = (await db.settings.find_one({"key": "city_pages"}))["value"]["cities"]
    assert set(stored) == {"betaton"}
    # An empty list is a real override (no areas), unlike a city that was never edited.
    async with _client() as c:
        res = await c.put("/api/v1/content/city-pages/deltaburg", headers=h, json={"areas": []})
        assert res.json()["data"]["areas"] == []
        # Clearing the intro goes back to the computed one.
        res = await c.put("/api/v1/content/city-pages/betaton", headers=h, json={"intro": ""})
        assert res.json()["data"]["custom_intro"] is False and "Betaton" in res.json()["data"]["intro"]


async def test_switching_a_city_off_removes_its_public_page(db, rig):
    h = await _admin_h(db)
    async with _client() as c:
        await c.put("/api/v1/content/city-pages/gammaton", headers=h, json={"enabled": False})
        public = _by_slug((await c.get("/api/v1/content/city-pages")).json()["data"])
        admin = _by_slug((await c.get("/api/v1/content/city-pages/admin", headers=h)).json()["data"])
        assert "gammaton" not in public and admin["gammaton"]["enabled"] is False
        await c.put("/api/v1/content/city-pages/gammaton", headers=h, json={"enabled": True})
        public = _by_slug((await c.get("/api/v1/content/city-pages")).json()["data"])
        assert public["gammaton"]["enabled"] is True


async def test_only_served_cities_have_a_page_to_edit_and_input_is_strict(db, rig):
    h = await _admin_h(db)
    async with _client() as c:
        assert (await c.put("/api/v1/content/city-pages/atlantis", headers=h, json={"enabled": True})).status_code == 404
        assert (await c.put("/api/v1/content/city-pages/alphaville-hub", headers=h, json={"enabled": True})).status_code == 404
        assert (await c.put("/api/v1/content/city-pages/Bad_Slug", headers=h, json={"enabled": True})).status_code == 422
        assert (await c.put("/api/v1/content/city-pages/betaton", headers=h, json={"price": 1})).status_code == 422
        assert (await c.put("/api/v1/content/city-pages/betaton", headers=h, json={"intro": "x" * 801})).status_code == 422
        too_many = {"extra_faqs": [{"q": f"Question number {i}?", "a": "An answer."} for i in range(7)]}
        assert (await c.put("/api/v1/content/city-pages/betaton", headers=h, json=too_many)).status_code == 422


async def test_who_can_read_and_edit(db, rig, cleanup):
    manager = _auth(await make_manager(db, rig["hub"]), "manager", rig["hub"])
    viewer = await _supervisor(db, cleanup, {"website": {"view": True}})
    editor = await _supervisor(db, cleanup, {"website": {"view": True, "edit": True}})
    other = await _supervisor(db, cleanup, {"bookings": {"view": True, "edit": True}})
    async with _client() as c:
        assert (await c.get("/api/v1/content/city-pages")).status_code == 200  # public
        assert (await c.get("/api/v1/content/city-pages/admin")).status_code == 401
        assert (await c.put("/api/v1/content/city-pages/betaton", json={"enabled": False})).status_code == 401
        for h in (manager, other):
            assert (await c.get("/api/v1/content/city-pages/admin", headers=h)).status_code == 403
            assert (await c.put("/api/v1/content/city-pages/betaton", headers=h, json={"enabled": False})).status_code == 403
        assert (await c.get("/api/v1/content/city-pages/admin", headers=viewer)).status_code == 200
        assert (await c.put("/api/v1/content/city-pages/betaton", headers=viewer, json={"enabled": False})).status_code == 403
        assert (await c.put("/api/v1/content/city-pages/betaton", headers=editor, json={"intro": "Betaton is served."})).status_code == 200
    assert await db.audit_logs.count_documents({"action": "UPDATE_CITY_PAGE", "target_id": "city_pages:betaton"}) >= 1
    await db.audit_logs.delete_many({"action": "UPDATE_CITY_PAGE", "target_id": "city_pages:betaton"})


async def test_the_generic_settings_endpoint_cannot_write_it(db, rig):
    async with _client() as c:
        res = await c.put("/api/v1/settings", headers=await _admin_h(db), json={"key": "city_pages", "value": {"cities": {}}})
    assert res.status_code == 400 and "dedicated endpoint" in res.text


async def test_a_stored_page_survives_a_city_leaving_the_list(db, rig):
    """The admin's words are kept if a city is dropped from Cities Covered and added back later."""
    h = await _admin_h(db)
    async with _client() as c:
        await c.put("/api/v1/content/city-pages/betaton", headers=h, json={"intro": "Betaton is served."})
    await db.service_centers.update_one({"_id": ObjectId(rig["hub"])}, {"$set": {"location.covered_cities": ["Gammaton"]}})
    assert "betaton" not in _by_slug(await CityPagesService(db).public_pages())
    await db.service_centers.update_one({"_id": ObjectId(rig["hub"])}, {"$set": {"location.covered_cities": ["Betaton", "Gammaton"]}})
    assert _by_slug(await CityPagesService(db).public_pages())["betaton"]["intro"] == "Betaton is served."


def test_default_intro_and_entry_cleaning():
    assert "Betaton" in default_intro("Betaton", None) and "open" not in default_intro("Betaton", None).lower()
    assert clean_entry({"enabled": None, "intro": None}) == {}
    assert clean_entry({"extra_faqs": [{"q": "", "a": "x"}, {"q": "Real?", "a": "Yes."}]}) == {"extra_faqs": [{"q": "Real?", "a": "Yes."}]}
