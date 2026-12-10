"""The app's city button: saving a customer's city, the served-city list and the "coming soon" request."""
import pytest

from tests.test_shop_catalog import _customer_headers
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio


async def test_city_is_saved_on_the_profile(db):
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        assert (await c.get("/api/v1/auth/me", headers=ch)).json()["data"]["preferred_city"] is None
        r = await c.put("/api/v1/users/me", headers=ch, json={"preferred_city": "  Pune "})
        assert r.status_code == 200 and r.json()["data"]["preferred_city"] == "Pune"
        assert (await c.get("/api/v1/auth/me", headers=ch)).json()["data"]["preferred_city"] == "Pune"
        assert (await c.put("/api/v1/users/me", headers=ch, json={"preferred_city": "<script>"})).status_code == 422


async def test_served_cities_come_from_working_centers(db):
    await db.service_centers.insert_many([
        {"name": "ZT Paused", "location": {"city": "Ztpausedville"}, "is_active": False},
        {"name": "ZT Gone", "location": {"city": "Ztgoneville"}, "is_deleted": True},
        {"name": "ZT Dup", "location": {"city": "indore "}, "is_active": True},
    ])
    try:
        async with _client() as c:
            cities = (await c.get("/api/v1/service-centers/cities")).json()["data"]
        lowered = [x.lower() for x in cities]
        assert lowered.count("indore") == 1 and "ztpausedville" not in lowered and "ztgoneville" not in lowered
    finally:
        await db.service_centers.delete_many({"name": {"$regex": "^ZT "}})


async def test_a_city_only_request_needs_no_pincode(db):
    await db.coverage_leads.delete_many({"phone": "9811100000"})
    base = {"name": "Rita Shah", "phone": "9811100000"}
    async with _client() as c:
        for city in ("Pune", "Pune", "Surat"):
            assert (await c.post("/api/v1/coverage-leads", json={**base, "city_area": city})).status_code == 200
        assert (await c.post("/api/v1/coverage-leads", json=base)).status_code == 422
    rows = await db.coverage_leads.find({"phone": "9811100000"}).to_list(10)
    assert [(r["city_area"], r["pincode"], r["requests_count"]) for r in rows] == [("Surat", "", 3)]  # latest city, one record
    await db.coverage_leads.delete_many({"phone": "9811100000"})
