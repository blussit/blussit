"""GET /service-centers/cities/center — the website booking page asks which center serves the city a visitor picked, so
it shows THAT center's time slots before any address exists (founder 2026-12-20: slots did not follow the city).

Unique "Zzcs..." names so nothing collides with other suites' centers. Local Mongo only.
"""
import itertools

import pytest
from bson import ObjectId

from tests.factories import make_service_center

pytestmark = pytest.mark.asyncio
_seq = itertools.count(1)


def _client():
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _center(db, cleanup, city: str, covered: list[str] | None, **fields) -> str:
    cid = await make_service_center(db, pincode=f"8{next(_seq):05d}", latitude=26.1 + next(_seq) * 0.01, longitude=78.1)
    cleanup.append(("slot_capacity", {"service_center_id": cid}))
    cleanup.append(("daily_capacity", {"service_center_id": cid}))
    cleanup.append(("service_centers", {"_id": ObjectId(cid)}))
    sets = {"location.city": city, **fields}
    if covered is not None:
        sets["location.covered_cities"] = covered
    await db.service_centers.update_one({"_id": ObjectId(cid)}, {"$set": sets})
    return cid


async def _ask(city: str) -> dict:
    async with _client() as c:
        r = await c.get("/api/v1/service-centers/cities/center", params={"city": city})
    assert r.status_code == 200
    return r.json()["data"]


async def test_a_covered_city_resolves_to_its_center_without_the_management_name(db, cleanup):
    hub = await _center(db, cleanup, "Zzcs Hub", ["Zzcs Noida", "Zzcs Delhi"])
    got = await _ask("Zzcs Noida")
    assert got == {"center_id": hub, "display": "Zzcs Noida", "ambiguous": False}
    assert "Zzcs Hub" not in str(got)  # the management city is never in the answer


async def test_it_is_case_and_spacing_insensitive(db, cleanup):
    hub = await _center(db, cleanup, "Zzcs Hub2", ["Zzcs Greater Noida"])
    for typed in ("zzcs greater noida", "  ZZCS   Greater  Noida ", "Zzcs.Greater.Noida".replace(".", " ")):
        got = await _ask(typed)
        assert got["center_id"] == hub and got["display"] == "Zzcs Greater Noida", typed


async def test_a_center_without_covered_cities_resolves_by_its_own_city(db, cleanup):
    solo = await _center(db, cleanup, "Zzcs Solo", None)
    got = await _ask("zzcs solo")
    assert got["center_id"] == solo and got["ambiguous"] is False


async def test_two_centers_covering_one_city_is_ambiguous_with_no_id(db, cleanup):
    await _center(db, cleanup, "Zzcs North", ["Zzcs Twin"])
    await _center(db, cleanup, "Zzcs South", ["Zzcs Twin"])
    got = await _ask("Zzcs Twin")
    assert got["center_id"] is None and got["ambiguous"] is True and got["display"] == "Zzcs Twin"


async def test_an_unknown_blank_or_paused_city_has_no_center(db, cleanup):
    paused = await _center(db, cleanup, "Zzcs Paused", ["Zzcs Sleepy"], is_active=False)
    assert paused
    for name in ("Zzcs Nowhere", "", "   ", "Zzcs Sleepy"):
        got = await _ask(name)
        assert got == {"center_id": None, "display": "", "ambiguous": False}, name


async def test_each_picked_city_gets_its_own_centers_slot_list(db, cleanup):
    """Two cities, two centers with different hours: the slots API for the center the city resolves to is that
    center's own grid (the booking page asks this endpoint for the id, then the slots)."""
    from datetime import timedelta

    from app.utils.timezone import now_ist

    early = await _center(db, cleanup, "Zzcs Early", ["Zzcs Dawn"], working_hours_start="06:00", working_hours_end="12:00")
    late = await _center(db, cleanup, "Zzcs Late", ["Zzcs Dusk"], working_hours_start="13:00", working_hours_end="19:00")
    day = (now_ist() + timedelta(days=2)).strftime("%Y-%m-%d")
    grids = {}
    async with _client() as c:
        for city, want in (("Zzcs Dawn", early), ("Zzcs Dusk", late)):
            picked = (await c.get("/api/v1/service-centers/cities/center", params={"city": city})).json()["data"]
            assert picked["center_id"] == want
            rows = (await c.get(f"/api/v1/service-centers/{picked['center_id']}/slots", params={"date": day})).json()["data"]
            grids[city] = [(r["start"], r["end"]) for r in rows]
    assert grids["Zzcs Dawn"] and grids["Zzcs Dusk"]
    assert min(s for s, _ in grids["Zzcs Dawn"]) == "06:00" and max(e for _, e in grids["Zzcs Dawn"]) <= "12:00"
    assert min(s for s, _ in grids["Zzcs Dusk"]) >= "13:00"
    assert not set(grids["Zzcs Dawn"]) & set(grids["Zzcs Dusk"])


async def test_the_bot_offers_the_picked_citys_center_not_the_oldest(db, cleanup):
    from app.services.whatsapp_bot_service import WhatsAppBotService

    await _center(db, cleanup, "Zzcs First", ["Zzcs Alpha"])
    second = await _center(db, cleanup, "Zzcs Second", ["Zzcs Beta"])
    bot = WhatsAppBotService(db)
    assert await bot._slot_center_id({"city": "Zzcs Beta"}) == second
    # An address-decided center still wins over the city.
    assert await bot._slot_center_id({"city": "Zzcs Beta", "center_id": "abc"}) == "abc"
