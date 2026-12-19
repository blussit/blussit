"""A service's "What's Included" / "Not Included" lists can be set per city, same idea as the city price:
a city without its own follows Primary, an empty list is a real list, copy_city carries them, and the public
catalogue shows each city its own."""
from datetime import datetime
from urllib.parse import quote

import pytest
from bson import ObjectId

from tests.factories import make_service_center
from tests.test_service_reorder import _admin_headers
from tests.test_supervisor_rbac import _client, _supervisor

pytestmark = pytest.mark.asyncio


async def _tiles(db, cleanup, n: int = 4) -> list[str]:
    ids = []
    for i in range(n):
        res = await db.service_include_items.insert_one({
            "name": f"Zi Tile {i} {ObjectId()}"[:40], "slug": f"zi-tile-{ObjectId()}", "image": "/img/includes/foam-wash.svg",
            "is_active": True, "is_deleted": False, "is_system": False, "display_order": 900 + i,
        })
        cleanup.append(("service_include_items", {"_id": res.inserted_id}))
        ids.append(str(res.inserted_id))
    return ids


async def _svc(db, cleanup, include, exclude, *, addon: bool = False, city_pricing: dict | None = None) -> str:
    category = await db.categories.find_one({"slug": "car-care"})
    names = {str(r["_id"]): r["name"] for r in await db.service_include_items.find({"_id": {"$in": [ObjectId(i) for i in include]}}).to_list(50)}
    res = await db.services.insert_one({
        "category_id": str(category["_id"]), "name": "Zi Wash", "slug": f"zi-wash-{ObjectId()}", "vehicle_types": [],
        "price": 100.0, "discounted_price": None, "vehicle_type_prices": {}, "vehicle_type_discounted_prices": {},
        "duration_minutes": 30, "is_addon": addon, "is_active": True, "is_deleted": False, "display_order": 0,
        "include_item_ids": include, "exclude_item_ids": exclude, "description": "\n".join(names[i] for i in include),
        "city_pricing": city_pricing or {}, "created_at": datetime(2030, 1, 1),
    })
    cleanup.append(("services", {"_id": res.inserted_id}))
    return str(res.inserted_id)


async def _city(db, cleanup, name: str, pincode: str) -> str:
    center = await make_service_center(db, pincode=pincode)
    await db.service_centers.update_one({"_id": ObjectId(center)}, {"$set": {"location.city": name}})
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    return name


async def _public(c, sid: str, city: str | None) -> dict:
    rows = (await c.get("/api/v1/services", params={"page_size": 100, **({"city": city} if city else {})})).json()["data"]
    return next(r for r in rows if r["id"] == sid)


async def _put(c, headers, sid, city, body):
    return await c.put(f"/api/v1/services/{sid}/cities/{quote(city, safe='')}", json=body, headers=headers)


async def test_a_city_can_have_its_own_lists_while_others_keep_primary(db, cleanup):
    a, b, c_, d = await _tiles(db, cleanup)
    sid = await _svc(db, cleanup, [a, b], [c_])
    city = await _city(db, cleanup, "Zi Gwalior", "474001")
    other = await _city(db, cleanup, "Zi Jabalpur", "482001")
    headers = await _admin_headers(db)
    async with _client() as c:
        r = await _put(c, headers, sid, city, {"available": True, "include_item_ids": [b, d], "exclude_item_ids": [a]})
        assert r.status_code == 200, r.text
        mine = await _public(c, sid, city)
        assert mine["include_item_ids"] == [b, d] and mine["exclude_item_ids"] == [a]
        assert "\n" in mine["description"] and "city_pricing" not in mine  # the included names as text; raw sheets stay private
        for seen in (await _public(c, sid, other), await _public(c, sid, None)):
            assert seen["include_item_ids"] == [a, b] and seen["exclude_item_ids"] == [c_]
        # the admin's raw view keeps the primary lists and the city's own
        raw = next(x for x in (await c.get("/api/v1/services", params={"page_size": 100}, headers=headers)).json()["data"] if x["id"] == sid)
        assert raw["include_item_ids"] == [a, b]
        sheet = raw["city_pricing"][city.lower()]
        assert sheet["include_item_ids"] == [b, d] and sheet["exclude_item_ids"] == [a]


async def test_a_city_with_no_lists_of_its_own_follows_primary(db, cleanup):
    a, b, c_, _ = await _tiles(db, cleanup)
    sid = await _svc(db, cleanup, [a, b], [c_])
    city = await _city(db, cleanup, "Zi Sagar", "470001")
    headers = await _admin_headers(db)
    async with _client() as c:
        assert (await _put(c, headers, sid, city, {"available": True})).status_code == 200
        seen = await _public(c, sid, city)
        assert seen["include_item_ids"] == [a, b] and seen["exclude_item_ids"] == [c_]
    stored = (await db.services.find_one({"_id": ObjectId(sid)})).get("city_pricing") or {}
    assert not stored  # nothing of its own, nothing stored


async def test_an_empty_list_is_a_real_override(db, cleanup):
    a, b, c_, _ = await _tiles(db, cleanup)
    sid = await _svc(db, cleanup, [a, b], [c_])
    city = await _city(db, cleanup, "Zi Rewa", "486001")
    headers = await _admin_headers(db)
    async with _client() as c:
        assert (await _put(c, headers, sid, city, {"available": True, "include_item_ids": [], "exclude_item_ids": None})).status_code == 200
        seen = await _public(c, sid, city)
        assert seen["include_item_ids"] == [] and seen["description"] == ""
        assert seen["exclude_item_ids"] == [c_]  # that list still follows primary
        # sending null brings the city back to primary
        assert (await _put(c, headers, sid, city, {"available": True, "include_item_ids": None, "exclude_item_ids": None})).status_code == 200
        assert (await _public(c, sid, city))["include_item_ids"] == [a, b]


async def test_unknown_ids_are_ignored_and_duplicates_dropped(db, cleanup):
    a, b, c_, d = await _tiles(db, cleanup)
    sid = await _svc(db, cleanup, [a], [c_])
    city = await _city(db, cleanup, "Zi Satna", "485001")
    headers = await _admin_headers(db)
    async with _client() as c:
        r = await _put(c, headers, sid, city, {"available": True, "include_item_ids": [b, str(ObjectId()), "not-an-id", b, d], "exclude_item_ids": [a]})
        assert r.status_code == 200, r.text
        seen = await _public(c, sid, city)
        assert seen["include_item_ids"] == [b, d] and seen["exclude_item_ids"] == [a]
        # an item can't be on both lists (counting the primary list for the list the city doesn't override)
        bad = await _put(c, headers, sid, city, {"available": True, "include_item_ids": [c_]})  # c_ is primary-excluded and the city's exclude list was [a]
        assert bad.status_code == 200
        clash = await _put(c, headers, sid, city, {"available": True, "include_item_ids": [a]})  # a is on the city's own exclude list
        assert clash.status_code == 400


async def test_price_and_lists_are_edited_independently(db, cleanup):
    a, b, c_, d = await _tiles(db, cleanup)
    sid = await _svc(db, cleanup, [a], [c_])
    city = await _city(db, cleanup, "Zi Ujjain Test", "456001")
    headers = await _admin_headers(db)
    async with _client() as c:
        assert (await _put(c, headers, sid, city, {"available": True, "price": 250, "include_item_ids": [b], "exclude_item_ids": []})).status_code == 200
        # a price-only edit (lists not sent) leaves the lists alone
        assert (await _put(c, headers, sid, city, {"available": True, "price": 300})).status_code == 200
        seen = await _public(c, sid, city)
        assert seen["price"] == 300 and seen["include_item_ids"] == [b] and seen["exclude_item_ids"] == []
        # a lists-only edit leaves the price (and availability) alone
        assert (await _put(c, headers, sid, city, {"include_item_ids": [b, d]})).status_code == 200
        seen = await _public(c, sid, city)
        assert seen["price"] == 300 and seen["include_item_ids"] == [b, d]
        # switching the city off and back on keeps both
        assert (await _put(c, headers, sid, city, {"available": False, "price": 300, "include_item_ids": [b, d]})).status_code == 200
        assert (await _put(c, headers, sid, city, {"available": True, "price": 300, "include_item_ids": [b, d]})).status_code == 200
        assert (await _public(c, sid, city))["include_item_ids"] == [b, d]


async def test_copy_city_carries_a_source_citys_own_lists(db, cleanup):
    a, b, c_, d = await _tiles(db, cleanup)
    sid = await _svc(db, cleanup, [a, b], [c_])
    src = await _city(db, cleanup, "Zi Dewas", "455001")
    dst = await _city(db, cleanup, "Zi Khandwa", "450001")
    headers = await _admin_headers(db)
    async with _client() as c:
        assert (await _put(c, headers, sid, src, {"available": True, "include_item_ids": [d], "exclude_item_ids": []})).status_code == 200
        copied = await c.post(f"/api/v1/service-centers/cities/{quote(dst, safe='')}/copy", json={"source": src}, headers=headers)
        assert copied.status_code == 200, copied.text
        seen = await _public(c, sid, dst)
        assert seen["include_item_ids"] == [d] and seen["exclude_item_ids"] == []
        # a city that keeps its own lists isn't wiped by a price copy from Primary
        again = await c.post(f"/api/v1/service-centers/cities/{quote(dst, safe='')}/copy", json={"source": ""}, headers=headers)
        assert again.status_code == 200, again.text
        assert (await _public(c, sid, dst))["include_item_ids"] == [d]
        # copying from a city that follows Primary gives no lists of its own
        fresh = await _city(db, cleanup, "Zi Betul", "460001")
        assert (await c.post(f"/api/v1/service-centers/cities/{quote(fresh, safe='')}/copy", json={"source": ""}, headers=headers)).status_code == 200
        assert (await _public(c, sid, fresh))["include_item_ids"] == [a, b]


async def test_an_addon_can_have_city_lists_too(db, cleanup):
    a, b, *_ = await _tiles(db, cleanup)
    sid = await _svc(db, cleanup, [], [], addon=True)
    city = await _city(db, cleanup, "Zi Katni", "483501")
    headers = await _admin_headers(db)
    async with _client() as c:
        assert (await _put(c, headers, sid, city, {"available": True, "include_item_ids": [a, b]})).status_code == 200
        assert (await _public(c, sid, city))["include_item_ids"] == [a, b]


async def test_combos_never_carry_city_lists(db, cleanup):
    a, *_ = await _tiles(db, cleanup)
    s1 = await _svc(db, cleanup, [], [])
    s2 = await _svc(db, cleanup, [], [])
    res = await db.combo_offers.insert_one({
        "name": "Zi Combo", "slug": f"zi-combo-{ObjectId()}", "service_ids": [s1, s2], "vehicle_types": [], "price": 150.0,
        "is_active": True, "is_deleted": False, "display_order": 0, "city_pricing": {}, "created_at": datetime(2030, 1, 1),
    })
    cleanup.append(("combo_offers", {"_id": res.inserted_id}))
    city = await _city(db, cleanup, "Zi Mandla", "481661")
    headers = await _admin_headers(db)
    async with _client() as c:
        r = await c.put(f"/api/v1/combo-offers/{res.inserted_id}/cities/{quote(city, safe='')}", json={"available": True, "price": 140, "include_item_ids": [a]}, headers=headers)
        assert r.status_code == 200, r.text
    sheet = ((await db.combo_offers.find_one({"_id": res.inserted_id})).get("city_pricing") or {}).get(city.lower()) or {}
    assert "include_item_ids" not in sheet and sheet.get("price") == 140


async def test_a_tile_only_a_city_uses_cannot_be_deleted(db, cleanup):
    a, b, *_ = await _tiles(db, cleanup)
    sid = await _svc(db, cleanup, [], [])
    city = await _city(db, cleanup, "Zi Seoni", "480661")
    headers = await _admin_headers(db)
    async with _client() as c:
        assert (await _put(c, headers, sid, city, {"available": True, "include_item_ids": [b]})).status_code == 200
        refused = await c.delete(f"/api/v1/service-includes/{b}", headers=headers)
        assert refused.status_code == 400 and "still in use" in refused.text
        assert (await c.delete(f"/api/v1/service-includes/{a}", headers=headers)).status_code in (200, 204)


async def test_supervisor_services_edit_may_set_city_lists_view_may_not(db, cleanup):
    a, b, *_ = await _tiles(db, cleanup)
    sid = await _svc(db, cleanup, [a], [])
    city = await _city(db, cleanup, "Zi Chhindwara", "480001")
    _, edit_h = await _supervisor(db, cleanup, {"services": {"view": True, "edit": True}})
    _, view_h = await _supervisor(db, cleanup, {"services": {"view": True}})
    _, none_h = await _supervisor(db, cleanup, {"bookings": {"view": True, "edit": True}})
    async with _client() as c:
        assert (await _put(c, edit_h, sid, city, {"available": True, "include_item_ids": [b]})).status_code == 200
        assert (await _put(c, view_h, sid, city, {"available": True, "include_item_ids": [a]})).status_code == 403
        assert (await _put(c, none_h, sid, city, {"available": True, "include_item_ids": [a]})).status_code == 403
        assert (await _public(c, sid, city))["include_item_ids"] == [b]
