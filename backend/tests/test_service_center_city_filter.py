"""Admin -> Service Centers: the City filter on GET /service-centers (2026-12-18).
Matches the stored city with any case, spacing or dots (the project's city_key rule), combines with search / archived /
a supervisor's center scope, and an unknown city is an empty list, never an error."""
import pytest
from bson import ObjectId

from tests.factories import make_service_center
from tests.test_supervisor_rbac import _admin, _supervisor
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio


async def _center(db, cleanup, city: str, name: str | None = None, **fields) -> str:
    cid = await make_service_center(db, name=name)
    cleanup.append(("service_centers", {"_id": ObjectId(cid)}))
    await db.service_centers.update_one({"_id": ObjectId(cid)}, {"$set": {"location.city": city, **fields}})
    return cid


async def _ids(c, h, **params) -> set[str]:
    r = await c.get("/api/v1/service-centers", params={"page_size": 100, **params}, headers=h)
    assert r.status_code == 200, r.text
    return {row["id"] for row in r.json()["data"]}


async def test_city_filter_matches_any_case_spacing_and_dots(db, cleanup):
    _, h = await _admin(db)
    a = await _center(db, cleanup, "Zzcity Alpha")
    b = await _center(db, cleanup, "  zzcity   ALPHA ")
    c_ = await _center(db, cleanup, "Zzcity Beta")
    dotted = await _center(db, cleanup, "Zz. Gamma")
    async with _client() as c:
        alpha = await _ids(c, h, city="zzcity alpha")
        assert alpha == {a, b}
        assert c_ not in alpha
        assert await _ids(c, h, city="ZZCITY BETA") == {c_}
        # "Zz. Gamma" and "zz gamma" are one city
        assert await _ids(c, h, city="zz gamma") == {dotted}
        assert await _ids(c, h, city="Zz.  Gamma") == {dotted}


async def test_unknown_city_is_an_empty_list_and_blank_city_means_all(db, cleanup):
    _, h = await _admin(db)
    a = await _center(db, cleanup, "Zzcity Alpha")
    async with _client() as c:
        assert await _ids(c, h, city="Nowhereville") == set()
        # A blank/space-only value narrows nothing.
        assert a in await _ids(c, h, city="   ")
        # A regex-looking value is a literal city name, not a pattern.
        assert await _ids(c, h, city=".*") == set()


async def test_city_filter_combines_with_search_and_archived_and_paused(db, cleanup):
    _, h = await _admin(db)
    live = await _center(db, cleanup, "Zzcity Delta", name="Delta Live Hub")
    other = await _center(db, cleanup, "Zzcity Delta", name="Delta Other Hub")
    paused = await _center(db, cleanup, "Zzcity Delta", name="Delta Paused Hub", is_active=False)
    archived = await _center(db, cleanup, "Zzcity Delta", name="Delta Archived Hub", is_deleted=True)
    async with _client() as c:
        # Archived stays out unless asked for; paused is a normal (greyed) row.
        base = await _ids(c, h, city="zzcity delta")
        assert base == {live, other, paused}
        assert await _ids(c, h, city="zzcity delta", include_archived=True) == {live, other, paused, archived}
        # Search narrows inside the city.
        assert await _ids(c, h, city="zzcity delta", search="Live") == {live}
        # active_only (pickers for new work) wins over everything.
        assert await _ids(c, h, city="zzcity delta", active_only=True) == {live, other}


async def test_city_filter_stays_inside_a_supervisors_center_scope(db, cleanup):
    mine = await _center(db, cleanup, "Zzcity Echo")
    theirs = await _center(db, cleanup, "Zzcity Echo")
    _, h = await _supervisor(db, cleanup, {"service_centers": {"view": True, "edit": False}}, center_scope=[mine])
    async with _client() as c:
        assert await _ids(c, h, city="zzcity echo") == {mine}
        assert theirs not in await _ids(c, h)
