"""Renaming a service center's city must never move its prices (founder incident 2026-12-20).

Production-like setup: one center filed under "Noida/Greater Noida" (its price lists), covering several customer-facing
cities; an admin renames the center's city to "Noida" — where an OLDER, different list already exists. The center must
sell at exactly the prices it sold at before, the displaced list is kept in a backup, nothing is destroyed, and a list
that was orphaned by an earlier rename can be adopted again. Test names ("Zzrn...") are unique. Local Mongo only.
"""
import itertools
from datetime import datetime, timezone

import pytest
from bson import ObjectId

from app.services import city_pricing as cp
from app.services.city_rename_service import CityRenameService, unused_lists
from app.services.plan_builder_settings import SETTING_KEY, reset_cache
from tests.factories import make_manager, make_service_center
from tests.test_multi_city_center import _center, _service
from tests.test_supervisor_rbac import _admin, _supervisor
from tests.test_whatsapp_campaigns import _auth, _client

pytestmark = pytest.mark.asyncio
_seq = itertools.count(1)

OLD, NEW = "Zzrn Noida/Greater Noida", "Zzrn Noida"
OLD_KEY, NEW_KEY = cp.city_key(OLD), cp.city_key(NEW)
COVERED = ["Zzrn Delhi", "Zzrn Gurugram", "Zzrn Greater Noida"]
LAT, LNG = 24.1, 82.7  # far from every other test center


def _sheet(price: float, *, available: bool = True, per_type: dict | None = None) -> dict:
    return {
        "available": available, "price": price, "discounted_price": None, "original_price": None,
        "vehicle_type_prices": per_type or {}, "vehicle_type_discounted_prices": {}, "vehicle_type_original_prices": {},
    }


async def _combo(db, cleanup, sheets: dict) -> str:
    res = await db.combo_offers.insert_one({
        "name": f"Zzrn Combo {next(_seq)}", "service_ids": [], "price": 900.0, "discounted_price": None, "is_active": True,
        "is_deleted": False, "city_pricing": sheets,
    })
    cleanup.append(("combo_offers", {"_id": res.inserted_id}))
    return str(res.inserted_id)


@pytest.fixture
async def tiers_restored(db):
    """The plan-builder settings document is shared by the whole run: put it back as it was."""
    before = await db.settings.find_one({"key": SETTING_KEY})
    yield
    await db.settings.delete_many({"key": SETTING_KEY})
    if before:
        await db.settings.insert_one(before)
    reset_cache()


@pytest.fixture
async def rig(db, cleanup, tiers_restored):
    """The center on OLD with its lists, and a stale older list under NEW."""
    cid = await _center(db, cleanup, OLD, COVERED, LAT, LNG)
    star = await _service(db, cleanup, 300.0, {OLD_KEY: _sheet(399.0, per_type={"hatch": 399.0}), NEW_KEY: _sheet(349.0)})
    rat = await _service(db, cleanup, 40.0, {OLD_KEY: _sheet(70.0)})
    windshield = await _service(db, cleanup, 120.0, {NEW_KEY: _sheet(99.0)})  # only the stale list: the center sold it at primary
    hidden = await _service(db, cleanup, 90.0, {OLD_KEY: _sheet(80.0, available=False)})  # switched off for the center
    plain = await _service(db, cleanup, 300.0)
    combo = await _combo(db, cleanup, {OLD_KEY: _sheet(500.0)})
    await db.settings.update_one(
        {"key": SETTING_KEY},
        {"$set": {"value": {"fixed_plans_open": True, "plan_discount_tiers_by_city": {
            OLD_KEY: [{"min_washes": 2, "percent": 7}], NEW_KEY: [{"min_washes": 3, "percent": 1}]}}}},
        upsert=True,
    )
    reset_cache()
    return {"db": db, "cid": cid, "star": star, "rat": rat, "windshield": windshield, "hidden": hidden, "plain": plain, "combo": combo}


async def _put_city(c, h, db, cid: str, city: str, covered: list[str] | None = None):
    doc = await db.service_centers.find_one({"_id": ObjectId(cid)})
    loc = doc["location"]
    location = {
        "address": loc["address"], "city": city, "state": loc["state"], "pincode": loc["pincode"],
        "latitude": loc.get("latitude"), "longitude": loc.get("longitude"), "radius_km": loc.get("radius_km", 6.0),
        "service_pincodes": loc.get("service_pincodes") or [],
    }
    if covered is not None:
        location["covered_cities"] = covered
    return await c.put(f"/api/v1/service-centers/{cid}", json={"location": location}, headers=h)


async def _price_in(c, city: str, service_id: str) -> float | None:
    r = await c.get("/api/v1/services", params={"city": city, "page_size": 100})
    assert r.status_code == 200, r.text
    row = next((s for s in r.json()["data"] if s["id"] == service_id), None)
    return None if row is None else row["price"]


async def _sheets(db, collection: str, item_id: str) -> dict:
    return (await db[collection].find_one({"_id": ObjectId(item_id)})).get("city_pricing") or {}


# ------------------------------------------------------------- the incident


async def test_rename_keeps_the_prices_the_center_was_selling_at(rig, db, cleanup):
    _, h = await _admin(db)
    async with _client() as c:
        assert await _price_in(c, OLD, rig["star"]) == 399.0  # what the center sells at today
        res = await _put_city(c, h, db, rig["cid"], NEW)
        assert res.status_code == 200, res.text

        # Every covered city, the new name and the OLD name (a saved city / an old browser) price from the center's list.
        for name in (*COVERED, NEW, OLD):
            assert await _price_in(c, name, rig["star"]) == 399.0, name
            assert await _price_in(c, name, rig["rat"]) == 70.0, name
        # The item the center had no list for stays at the primary price — the stale list under NEW must not start applying.
        for name in (*COVERED, NEW, OLD):
            assert await _price_in(c, name, rig["windshield"]) == 120.0, name
            assert await _price_in(c, name, rig["plain"]) == 300.0, name
            # Switched off for the center: still not offered (the offered flag moved with the list).
            assert await _price_in(c, name, rig["hidden"]) is None, name

    star = await _sheets(db, "services", rig["star"])
    assert star[NEW_KEY]["price"] == 399.0 and star[NEW_KEY]["vehicle_type_prices"] == {"hatch": 399.0}
    assert OLD_KEY not in star  # a move: the old name's list is gone from the item…
    doc = await db.services.find_one({"_id": ObjectId(rig["star"])})
    # …and the list that was displaced is kept, not destroyed.
    assert [b["sheet"]["price"] for b in doc["city_pricing_backup"][NEW_KEY]] == [349.0]
    assert doc["city_pricing_backup"][NEW_KEY][0]["replaced_by_rename_of"] == OLD
    wind = await db.services.find_one({"_id": ObjectId(rig["windshield"])})
    assert NEW_KEY not in (wind.get("city_pricing") or {}) and wind["city_pricing_backup"][NEW_KEY][0]["sheet"]["price"] == 99.0
    hidden = await _sheets(db, "services", rig["hidden"])
    assert hidden[NEW_KEY]["available"] is False and OLD_KEY not in hidden
    assert (await _sheets(db, "combo_offers", rig["combo"]))[NEW_KEY]["price"] == 500.0

    # City discount tiers move the same way; the displaced tiers are backed up.
    value = (await db.settings.find_one({"key": SETTING_KEY}))["value"]
    assert value["plan_discount_tiers_by_city"][NEW_KEY] == [{"min_washes": 2, "percent": 7}]
    assert OLD_KEY not in value["plan_discount_tiers_by_city"]
    assert value["plan_discount_tiers_by_city_backup"][NEW_KEY][0]["tiers"] == [{"min_washes": 3, "percent": 1}]

    center = await db.service_centers.find_one({"_id": ObjectId(rig["cid"])})
    assert center["location"]["city"] == NEW and center["location"]["previous_cities"] == [OLD]
    audit = await db.audit_logs.find_one({"action": "CENTER_CITY_RENAMED", "target_id": rig["cid"]})
    assert audit is not None
    cleanup.append(("audit_logs", {"action": "CENTER_CITY_RENAMED", "target_id": rig["cid"]}))


async def test_rename_is_idempotent_and_a_second_save_moves_nothing(rig, db, cleanup):
    _, h = await _admin(db)
    async with _client() as c:
        assert (await _put_city(c, h, db, rig["cid"], NEW)).status_code == 200
        snapshot = await db.services.find_one({"_id": ObjectId(rig["star"])})
        assert (await _put_city(c, h, db, rig["cid"], NEW)).status_code == 200  # same name again
        assert (await _put_city(c, h, db, rig["cid"], NEW.upper())).status_code == 200  # spelling only
    again = await db.services.find_one({"_id": ObjectId(rig["star"])})
    assert again["city_pricing"] == snapshot["city_pricing"]
    assert len(again["city_pricing_backup"][NEW_KEY]) == 1  # no second backup
    cleanup.append(("audit_logs", {"action": "CENTER_CITY_RENAMED", "target_id": rig["cid"]}))
    assert await db.audit_logs.count_documents({"action": "CENTER_CITY_RENAMED", "target_id": rig["cid"]}) == 1


async def test_a_spelling_only_change_moves_nothing(rig, db):
    _, h = await _admin(db)
    plan = await CityRenameService(db).plan(await db.service_centers.find_one({"_id": ObjectId(rig["cid"])}), "  zzrn   NOIDA/greater noida ")
    assert plan["changes"] is False and plan["mode"] is None
    async with _client() as c:
        assert (await _put_city(c, h, db, rig["cid"], "ZZRN noida/Greater Noida")).status_code == 200
    star = await db.services.find_one({"_id": ObjectId(rig["star"])})
    assert set(star["city_pricing"]) == {OLD_KEY, NEW_KEY} and "city_pricing_backup" not in star
    center = await db.service_centers.find_one({"_id": ObjectId(rig["cid"])})
    assert "previous_cities" not in center["location"]


async def test_preview_counts_what_moves_and_writes_nothing(rig, db):
    _, h = await _admin(db)
    before = await db.services.find_one({"_id": ObjectId(rig["star"])})
    async with _client() as c:
        r = await c.post(f"/api/v1/service-centers/{rig['cid']}/city-rename/preview", json={"city": NEW}, headers=h)
        assert r.status_code == 200, r.text
        plan = r.json()["data"]
        same = (await c.post(f"/api/v1/service-centers/{rig['cid']}/city-rename/preview", json={"city": OLD.upper()}, headers=h)).json()["data"]
        blank = await c.post(f"/api/v1/service-centers/{rig['cid']}/city-rename/preview", json={"city": "   "}, headers=h)
    assert plan["changes"] is True and plan["mode"] == "move" and plan["new_city"] == NEW and plan["old_city"] == OLD
    # star, rat and hidden have a list under the old name; combo too.
    assert plan["services_moved"] >= 3 and plan["combos_moved"] >= 1
    # star (both lists) and windshield (stale list only) are the displaced ones.
    assert plan["conflicts"] >= 2 and plan["tiers"] == "moves"
    assert same["changes"] is False
    assert blank.status_code == 400
    assert await db.services.find_one({"_id": ObjectId(rig["star"])}) == before  # nothing written


# ----------------------------------------------------- other centers on a name


async def test_another_center_on_the_old_name_keeps_its_lists(rig, db, cleanup):
    other = await _center(db, cleanup, OLD, None, LAT + 3, LNG + 3)
    _, h = await _admin(db)
    plan = await CityRenameService(db).plan(await db.service_centers.find_one({"_id": ObjectId(rig["cid"])}), NEW)
    assert plan["mode"] == "copy" and plan["other_centers_on_old_name"] == 1
    async with _client() as c:
        assert (await _put_city(c, h, db, rig["cid"], NEW)).status_code == 200
    star = await _sheets(db, "services", rig["star"])
    assert star[OLD_KEY]["price"] == 399.0 and star[NEW_KEY]["price"] == 399.0  # copied, the other center's list stays
    assert (await db.service_centers.find_one({"_id": ObjectId(other)}))["location"]["city"] == OLD
    assert (await db.settings.find_one({"key": SETTING_KEY}))["value"]["plan_discount_tiers_by_city"][OLD_KEY]


async def test_joining_a_name_another_center_uses_does_not_overwrite_its_lists(rig, db, cleanup):
    shared = await _center(db, cleanup, NEW, None, LAT + 3, LNG + 3)  # a center already on NEW, with the stale list
    plan = await CityRenameService(db).plan(await db.service_centers.find_one({"_id": ObjectId(rig["cid"])}), NEW)
    assert plan["mode"] == "join" and plan["target_in_use"] is True and plan["services_moved"] == 0
    _, h = await _admin(db)
    async with _client() as c:
        assert (await _put_city(c, h, db, rig["cid"], NEW)).status_code == 200
    star = await _sheets(db, "services", rig["star"])
    assert star[NEW_KEY]["price"] == 349.0 and star[OLD_KEY]["price"] == 399.0  # the shared list is untouched
    assert (await db.service_centers.find_one({"_id": ObjectId(shared)}))["location"]["city"] == NEW


# ------------------------------------------------------------------- the rest


async def test_plans_and_bookings_carrying_the_old_name_are_relabelled(rig, db, cleanup):
    cid = rig["cid"]
    other = await _center(db, cleanup, "Zzrn Elsewhere", None, LAT + 5, LNG + 5)
    mine = await db.bookings.insert_one({"booking_number": f"ZZRN{next(_seq)}A", "service_center_id": cid, "service_city": OLD, "status": "completed", "is_deleted": False})
    theirs = await db.bookings.insert_one({"booking_number": f"ZZRN{next(_seq)}B", "service_center_id": other, "service_city": OLD, "status": "completed", "is_deleted": False})
    sub = await db.user_subscriptions.insert_one({"customer_id": "zzrn", "service_center_id": cid, "service_city": OLD.lower(), "status": "active"})
    plan_doc = await db.custom_plans.insert_one({"customer_id": "zzrn", "service_center_id": cid, "service_city": OLD, "status": "active"})
    cleanup += [("bookings", {"_id": {"$in": [mine.inserted_id, theirs.inserted_id]}}), ("user_subscriptions", {"_id": sub.inserted_id}), ("custom_plans", {"_id": plan_doc.inserted_id})]
    _, h = await _admin(db)
    async with _client() as c:
        assert (await _put_city(c, h, db, cid, NEW)).status_code == 200
    assert (await db.bookings.find_one({"_id": mine.inserted_id}))["service_city"] == NEW
    assert (await db.bookings.find_one({"_id": theirs.inserted_id}))["service_city"] == OLD  # another center's data is never touched
    assert (await db.user_subscriptions.find_one({"_id": sub.inserted_id}))["service_city"] == NEW
    assert (await db.custom_plans.find_one({"_id": plan_doc.inserted_id}))["service_city"] == NEW
    cleanup.append(("audit_logs", {"action": "CENTER_CITY_RENAMED", "target_id": cid}))


async def test_the_old_name_still_resolves_but_never_beats_a_center_that_now_uses_it(rig, db, cleanup):
    _, h = await _admin(db)
    async with _client() as c:
        assert (await _put_city(c, h, db, rig["cid"], NEW)).status_code == 200
    got = await cp.resolve_city(db, OLD)
    assert got["center_ids"] == [rig["cid"]] and got["pricing_city"] == NEW
    assert await cp.price_city_of(db, OLD) == NEW
    # A new center takes the old name: it now means THAT center.
    taker = await _center(db, cleanup, OLD, None, LAT + 4, LNG + 4)
    assert (await cp.resolve_city(db, OLD))["center_ids"] == [taker]
    cleanup.append(("audit_logs", {"action": "CENTER_CITY_RENAMED", "target_id": rig["cid"]}))


async def test_only_an_admin_can_rename_a_centers_city(rig, db, cleanup):
    manager = await make_manager(db, rig["cid"])
    cleanup.append(("users", {"_id": ObjectId(manager)}))
    _, sup_h = await _supervisor(db, cleanup, {"service_centers": {"edit": True}})
    m_h = _auth(manager, "manager", rig["cid"], 0)
    async with _client() as c:
        for h in (m_h, sup_h):
            assert (await _put_city(c, h, db, rig["cid"], NEW)).status_code == 403
            assert (await c.post(f"/api/v1/service-centers/{rig['cid']}/city-rename/preview", json={"city": NEW}, headers=h)).status_code == 403
            assert (await c.get("/api/v1/service-centers/cities/unused-lists", headers=h)).status_code == 403
            assert (await c.post(f"/api/v1/service-centers/cities/{NEW}/copy", json={"source": ""}, headers=h)).status_code == 403
    assert (await db.service_centers.find_one({"_id": ObjectId(rig["cid"])}))["location"]["city"] == OLD  # nothing moved
    assert (await _sheets(db, "services", rig["star"]))[OLD_KEY]["price"] == 399.0


# ---------------------------------------------- recovery for the current state


async def _orphan(rig, db):
    """The production state: the center was renamed WITHOUT carrying its lists (the old behaviour)."""
    await db.service_centers.update_one({"_id": ObjectId(rig["cid"])}, {"$set": {"location.city": NEW}})


async def test_an_orphaned_list_is_offered_and_can_be_adopted_with_a_backup(rig, db, cleanup):
    await _orphan(rig, db)
    _, h = await _admin(db)
    listed = {row["key"]: row for row in await unused_lists(db)}
    assert OLD_KEY in listed and NEW_KEY not in listed  # NEW is a current center city
    assert listed[OLD_KEY]["city"] == "Zzrn Noida/Greater Noida"  # title-cased key when no center remembers the spelling
    assert listed[OLD_KEY]["services"] == 3  # star, rat, combo are sold; `hidden` is switched off
    assert listed[OLD_KEY]["total"] == 4
    async with _client() as c:
        api = (await c.get("/api/v1/service-centers/cities/unused-lists", headers=h)).json()["data"]
        assert any(r["key"] == OLD_KEY for r in api)
        assert await _price_in(c, NEW, rig["star"]) == 349.0  # the flipped state a customer saw
        res = await c.post(f"/api/v1/service-centers/cities/{NEW}/copy", json={"source": "zzrn noida/greater noida"}, headers=h)
        assert res.status_code == 200, res.text
        assert await _price_in(c, NEW, rig["star"]) == 399.0 and await _price_in(c, NEW, rig["rat"]) == 70.0
        bad = await c.post(f"/api/v1/service-centers/cities/{NEW}/copy", json={"source": "No Such List"}, headers=h)
        assert bad.status_code == 400
    star = await db.services.find_one({"_id": ObjectId(rig["star"])})
    assert star["city_pricing"][OLD_KEY]["price"] == 399.0  # the source list stays where it was
    assert [b["sheet"]["price"] for b in star["city_pricing_backup"][NEW_KEY]] == [349.0]  # the replaced list is kept
    assert star["city_pricing_backup"][NEW_KEY][0]["replaced_by_copy_of"] == "Zzrn Noida/Greater Noida"


async def test_a_list_is_not_unused_while_a_center_files_under_it(rig, db):
    assert OLD_KEY not in {r["key"] for r in await unused_lists(db)}  # the rig's center is on OLD
    await _orphan(rig, db)
    assert OLD_KEY in {r["key"] for r in await unused_lists(db)}
    # A paused center still counts as using its name.
    await db.service_centers.update_one({"_id": ObjectId(rig["cid"])}, {"$set": {"location.city": OLD, "is_active": False}})
    assert OLD_KEY not in {r["key"] for r in await unused_lists(db)}


async def test_the_unused_list_spelling_is_remembered_after_a_rename(rig, db):
    _, h = await _admin(db)
    async with _client() as c:
        assert (await _put_city(c, h, db, rig["cid"], NEW)).status_code == 200
    # The renamed center remembers how it spelt the old name; a list left behind by another (partial) change reads that way.
    await db.services.update_one({"_id": ObjectId(rig["rat"])}, {"$set": {f"city_pricing.{OLD_KEY}": _sheet(65.0)}})
    row = next(r for r in await unused_lists(db) if r["key"] == OLD_KEY)
    assert row["city"] == OLD and row["services"] == 1
    await db.audit_logs.delete_many({"action": "CENTER_CITY_RENAMED", "target_id": rig["cid"]})


async def test_covered_cities_still_resolve_to_the_right_list_after_any_rename(rig, db, cleanup):
    _, h = await _admin(db)
    async with _client() as c:
        for target in ("Zzrn Mid", "Zzrn Final"):
            assert (await _put_city(c, h, db, rig["cid"], target)).status_code == 200
            for name in (*COVERED, target):
                assert await _price_in(c, name, rig["star"]) == 399.0, (target, name)
                assert (await cp.resolve_city(db, name))["pricing_city"] == target
    center = await db.service_centers.find_one({"_id": ObjectId(rig["cid"])})
    assert center["location"]["previous_cities"] == [OLD, "Zzrn Mid"]
    # The earlier names still reach the center (saved cities, old links).
    assert await cp.price_city_of(db, OLD) == "Zzrn Final" and await cp.price_city_of(db, "Zzrn Mid") == "Zzrn Final"
    cleanup.append(("audit_logs", {"action": "CENTER_CITY_RENAMED", "target_id": rig["cid"]}))
