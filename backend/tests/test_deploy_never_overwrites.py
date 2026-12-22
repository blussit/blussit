"""
DEPLOY SAFETY (founder rule, 2026-12-20): a deploy never changes what the business owns.

Prices, offers (offer_tag, MRP, per-city offer prices, coupons), services, "what's included" lists and tiles, add-ons,
plans and tiers, policy / pricing / business settings, FAQs and banners, service-center fields (covered cities, hours,
capacity, km rates), vehicle types, shop products and captain pay terms live in the database and are written only by an
admin. This module takes a database whose admin has customised ALL of that on purpose (values that differ from every
shipped default, including an "old default" the retired geofence migration used to rewrite), runs EVERYTHING a worker
boot runs — the boot backfills in `main._run_boot_backfills` (which walks `_OPTIONAL_BOOT_TASKS`, so a task added later
is covered with no edit here) plus the index build and the include-tile seed — twice, and asserts the admin-owned
collections are byte-for-byte unchanged, and that nothing an admin deleted or renamed comes back.

Adding a boot task that touches a new collection? Add that collection to ADMIN_OWNED below.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from bson import ObjectId

pytestmark = pytest.mark.asyncio

# Everything an admin edits. A boot step may INSERT a missing row/field into these, never change one that is there.
ADMIN_OWNED = [
    "services", "combo_offers", "categories", "vehicle_types", "subscription_plans", "coupons", "coupon_bundles",
    "settings", "faqs", "testimonials", "holidays", "service_centers", "service_include_items", "shop_products",
    "shop_categories", "shop_offers", "shop_settings", "societies",
    # The money event log (Stage 2): boot / deploy never write an event — only a money transaction or the admin backfill does.
    "booking_adjustments",
]

# Settings an admin owns; each is stored with numbers/flags that differ from the shipped defaults.
CUSTOM_SETTINGS = {
    "pricing_config": {"per_km_rate": 9.0, "default_captain_service_fee": 61.0, "customer_free_km": 3.0, "customer_per_km_rate": 7.0},
    "booking_policy": {
        # 300 m is an "old default" the retired boot migration used to rewrite to 200 — an admin who chose it keeps it.
        "photo_geofence_radius_m": 300, "free_cancel_hours": 6, "cancellation_fee_1_to_4h": 55, "cancellation_fee_under_1h": 85,
        "cancellation_fee_after_captain_left": 125, "slot_duration_minutes": 180, "max_advance_days": 9,
    },
    "plan_builder": {"fixed_plans_open": True, "tiers": [{"washes": 3, "percent": 7}, {"washes": 6, "percent": 12}], "tiers_by_city": {"noida": [{"washes": 2, "percent": 4}]}},
    "homepage_config": {"banner_active": True, "banner_text": "ZD Festival Banner", "hero_headline": "ZD Custom Headline"},
    "business_settings": {"rent": 12345, "marketing": 6789},
    # SEO city pages: the admin's words for each city (intro, extra questions, areas, on/off) — never seeded or rewritten.
    "city_pages": {"cities": {"delta": {"enabled": False, "intro": "ZD Custom City Intro", "areas": ["ZD Area"], "extra_faqs": []}}},
}


async def _everything(db, names=ADMIN_OWNED) -> dict:
    out = {}
    for name in names:
        out[name] = await db[name].find({}).sort("_id", 1).to_list(length=None)
    out["captain_pay"] = {
        str(u["_id"]): u.get("pay") async for u in db.users.find({"role": "captain"}, {"pay": 1}).sort("_id", 1)
    }
    return out


def _diff(before: dict, after: dict) -> list[str]:
    problems: list[str] = []
    for name in before:
        if name == "captain_pay":
            if before[name] != after[name]:
                problems.append("captain pay terms changed")
            continue
        was = {str(d["_id"]): d for d in before[name]}
        now = {str(d["_id"]): d for d in after[name]}
        for _id in was.keys() - now.keys():
            problems.append(f"{name}: row {_id} was DELETED ({was[_id].get('slug') or was[_id].get('name') or was[_id].get('key')})")
        for _id in now.keys() - was.keys():
            problems.append(f"{name}: row {_id} was ADDED ({now[_id].get('slug') or now[_id].get('name') or now[_id].get('key')})")
        for _id in was.keys() & now.keys():
            if was[_id] != now[_id]:
                fields = sorted(k for k in set(was[_id]) | set(now[_id]) if was[_id].get(k) != now[_id].get(k))
                problems.append(f"{name}: row {_id} ({was[_id].get('slug') or was[_id].get('name') or was[_id].get('key')}) changed fields {fields}")
    return problems


@pytest_asyncio.fixture(scope="module")
async def boot(db):
    """Customise the admin-owned data, run a worker's whole boot twice, hand back (before, after, extras).
    Every admin-owned collection is restored to what it held on entry afterwards, so other suites are unaffected."""
    from app import main
    from app.core.database import create_indexes
    from app.services import booking_policy_service
    from app.services.service_include_service import DEFAULT_ITEMS, seed_default_include_items
    from app.utils.text import slugify

    original = {name: await db[name].find({}).to_list(length=None) for name in ADMIN_OWNED}
    original_users_pay = {u["_id"]: u.get("pay") async for u in db.users.find({"role": "captain"}, {"pay": 1})}
    original_markers = await db.migrations.find({"_id": "include_items_seeded_v1"}).to_list(length=None)
    now = datetime.now(timezone.utc)
    try:
        # Settle: the fill-in-what's-missing backfills (a center without `operation`, a coupon without `applies_to`, a
        # product without `cod_allowed`, a tombstone for a deleted vehicle type ...) do their one legitimate write first.
        await seed_default_include_items(db)
        await main._run_boot_backfills(db)

        # ---- the admin customises everything (values differ from every shipped default) ----------------------
        extras: dict = {}
        star = await db.services.find_one({"slug": "star-wash"})
        assert star, "the seeded catalogue has Star Wash"
        await db.services.update_one({"_id": star["_id"]}, {"$set": {
            "price": 555.0, "discounted_price": 499.0, "original_price": 777.0, "offer_tag": "ZD Offer", "display_order": 77,
            "vehicle_type_prices": {"a1": 600.0}, "vehicle_type_discounted_prices": {"a1": 520.0},
            "city_pricing": {"noida": {"available": True, "price": 401.0, "discounted_price": 351.0, "vehicle_type_prices": {"a1": 411.0},
                                       "prepaid_only": True, "include_item_ids": ["x1"], "exclude_item_ids": ["x2"], "description": "ZD Included Text"},
                             "indore": {"available": False}},
        }})
        category = await db.categories.find_one({})
        for slug, addon in (("zd-custom-wash", False), ("zd-custom-addon", True)):
            await db.services.insert_one({
                "name": slug.replace("-", " ").title(), "slug": slug, "category_id": str(category["_id"]), "price": 111.0,
                "discounted_price": 99.0, "original_price": 150.0, "is_addon": addon, "variant_group": "zd-group" if addon else None,
                "variant_label": "2 bikes" if addon else None, "offer_tag": "ZD Tag", "is_active": True, "is_deleted": False,
                "display_order": 91, "include_item_ids": ["a", "b"], "exclude_item_ids": ["c"], "vehicle_type_prices": {"b1": 123.0},
                "city_pricing": {"noida": {"available": True, "price": 109.0, "discounted_price": 95.0}}, "created_at": now,
            })
        await db.combo_offers.insert_one({"name": "ZD Combo", "price": 777.0, "discounted_price": 700.0, "service_ids": [], "is_active": True, "is_deleted": False, "city_pricing": {"noida": {"available": True, "price": 650.0}}, "created_at": now})
        monthly = await db.subscription_plans.find_one({"slug": "monthly-shine"})
        await db.subscription_plans.update_one({"_id": monthly["_id"]}, {"$set": {"price": 123.0, "discounted_price": 111.0, "total_service_count": 7}})
        await db.coupons.insert_one({
            "code": "ZDOFFER", "description": "ZD offer", "coupon_type": "flat", "value": 77.0, "min_order_value": 5.0, "is_active": True,
            "is_deleted": False, "applies_to": ["services"], "applicable_service_ids": [], "applicable_vehicle_types": [], "applicable_center_ids": [],
            "first_booking_only": False, "new_customers_only": False, "allowed_customer_phones": [], "allowed_weekdays": [],
            "time_window_start": None, "time_window_end": None, "stackable_with_offers": False, "combine_with_plan": False,
            "total_used": 3, "valid_from": now, "valid_until": now + timedelta(days=30), "created_at": now,
        })
        # The retired launch offer: an admin deleted it. Nothing may bring it back.
        await db.coupons.update_one({"code": "FREEBIKE"}, {"$set": {"is_deleted": True, "is_active": False}})
        # The admin's captain pay rates (plan wash / society wash pay): admin-owned data, never written by a boot.
        await db.settings.insert_one({"key": "captain_pay_rates", "value": {"services": {"zdsvc": {"default_paise": 7000, "by_city": {"zd city": 9000}}}, "society_per_wash_paise": 5000}, "is_deleted": False})
        # The company's tax settings (GSTIN, rate, history of rates): admin-owned data, never written by a boot.
        await db.settings.insert_one({"key": "tax_settings", "value": {"gstin": "23ABCDE1234F1Z5", "default_service_rate_percent": 18.0, "sac": "998714", "state_code": "23", "effective_from": "2026-12-01", "history": [{"effective_from": "2026-06-01", "gstin": None, "default_service_rate_percent": 0.0}]}, "is_deleted": False})
        await db.faqs.insert_one({"question": "ZD Custom Question?", "answer": "ZD custom answer.", "display_order": 5, "is_active": True, "is_deleted": False})
        await db.testimonials.insert_one({"name": "ZD Reviewer", "text": "ZD great", "rating": 5, "is_active": True, "is_deleted": False})
        center = await db.service_centers.find_one({"code": "IND-0001"})
        await db.service_centers.update_one({"_id": center["_id"]}, {"$set": {
            "location.city": "ZD City", "location.covered_cities": ["ZD One", "ZD Two"], "travel_free_km": 2.5, "travel_per_km_rate": 11.0,
            "working_hours_start": "08:30", "working_hours_end": "17:30", "slot_duration_minutes": 120, "default_slot_capacity": 4, "max_bookings_per_day": 33,
        }})
        vt = await db.vehicle_types.find_one({"slug": "sedan"})
        await db.vehicle_types.update_one({"_id": vt["_id"]}, {"$set": {"name": "ZD Sedan Renamed", "display_order": 42}})
        await db.shop_products.insert_one({"name": "ZD Wax", "slug": "zd-wax", "price": 499.0, "offer_price": 399.0, "stock": 17, "cod_allowed": False, "is_active": True, "is_deleted": False, "created_at": now})
        await db.shop_products.insert_one({"name": "ZD Wax Two", "slug": "zd-wax-two", "price": 299.0, "stock": 4, "cod_allowed": True, "is_active": True, "is_deleted": False, "created_at": now})
        await db.shop_offers.insert_one({"name": "ZD Shop Offer", "percent": 12, "is_active": True, "is_deleted": False, "created_at": now})
        await db.shop_settings.update_one({"_id": "singleton"}, {"$set": {"cancel_fee": 175, "free_shipping_over": 1234}}, upsert=True)
        captain = await db.users.find_one({"role": "captain"})
        pay = {"basis": "monthly", "monthly_salary": 18500, "start_date": "2026-01-01", "end_date": None, "effective_from": "2026-01-01", "pay_history": [{"note": "zd"}]}
        await db.users.update_one({"_id": captain["_id"]}, {"$set": {"pay": pay}})
        for key, value in CUSTOM_SETTINGS.items():
            await db.settings.update_one({"key": key}, {"$set": {"key": key, "value": value, "is_deleted": False}}, upsert=True)
        booking_policy_service._POLICY_CACHE["value"] = None

        # "What's included" tiles: one renamed (its slug changes), one switched off, one deleted, one re-pictured.
        renamed = await db.service_include_items.find_one({"slug": "tyre-polish"})
        await db.service_include_items.update_one({"_id": renamed["_id"]}, {"$set": {"name": "ZD Tyre Shine", "slug": slugify("ZD Tyre Shine"), "image": "https://cdn.example.com/zd.png"}})
        hidden = await db.service_include_items.find_one({"slug": "seat-cleaning"})
        await db.service_include_items.update_one({"_id": hidden["_id"]}, {"$set": {"is_active": False}})
        deleted = await db.service_include_items.find_one({"slug": "exterior-foam-wash"})
        await db.service_include_items.update_one({"_id": deleted["_id"]}, {"$set": {"is_deleted": True}})
        extras.update(renamed_slug="tyre-polish", deleted_slug="exterior-foam-wash")

        before = await _everything(db)
        # ---- two full worker boots ------------------------------------------------------------------------
        for _ in range(2):
            await create_indexes()
            await seed_default_include_items(db)
            await main._run_boot_backfills(db)
        after_boots = await _everything(db)
        # A database from BEFORE the done-marker existed (what production holds today): same customised state, no marker.
        await db.migrations.delete_many({"_id": "include_items_seeded_v1"})
        await seed_default_include_items(db)
        await main._run_boot_backfills(db)
        after_unmarked = await _everything(db)
        yield {"before": before, "after": after_boots, "after_unmarked": after_unmarked, "extras": extras, "db": db}
    finally:
        for name in ADMIN_OWNED:
            await db[name].delete_many({})
            if original[name]:
                await db[name].insert_many(deepcopy(original[name]))
        for _id, pay in original_users_pay.items():
            if pay is None:
                await db.users.update_one({"_id": _id}, {"$unset": {"pay": ""}})
            else:
                await db.users.update_one({"_id": _id}, {"$set": {"pay": pay}})
        await db.migrations.delete_many({"_id": "include_items_seeded_v1"})
        if original_markers:
            await db.migrations.insert_many(original_markers)
        booking_policy_service._POLICY_CACHE["value"] = None


# ---------------------------------------------------------------------------- the guarantee


async def test_two_full_boots_change_nothing_the_admin_owns(boot):
    problems = _diff(boot["before"], boot["after"])
    assert not problems, "A deploy must never change admin-owned data:\n  " + "\n  ".join(problems)


async def test_a_database_without_the_done_marker_is_also_untouched(boot):
    """Production today has no include-tile marker: the first boot after this deploy must not recreate renamed/deleted tiles."""
    problems = _diff(boot["after"], boot["after_unmarked"])
    # the only difference allowed is the marker write itself, which lives in `migrations`, not in an admin collection
    assert not problems, "\n  ".join(problems)


async def test_prices_offers_and_city_sheets_are_exactly_what_the_admin_set(boot):
    db = boot["db"]
    star = await db.services.find_one({"slug": "star-wash"})
    assert (star["price"], star["discounted_price"], star["original_price"], star["offer_tag"]) == (555.0, 499.0, 777.0, "ZD Offer")
    assert star["city_pricing"]["noida"]["price"] == 401.0 and star["city_pricing"]["noida"]["discounted_price"] == 351.0
    assert star["city_pricing"]["noida"]["include_item_ids"] == ["x1"] and star["city_pricing"]["noida"]["prepaid_only"] is True
    assert star["city_pricing"]["indore"] == {"available": False}
    addon = await db.services.find_one({"slug": "zd-custom-addon"})
    assert addon["is_addon"] is True and addon["variant_group"] == "zd-group" and addon["price"] == 111.0
    combo = await db.combo_offers.find_one({"name": "ZD Combo"})
    assert combo["price"] == 777.0 and combo["city_pricing"]["noida"]["price"] == 650.0
    plan = await db.subscription_plans.find_one({"slug": "monthly-shine"})
    assert (plan["price"], plan["discounted_price"], plan["total_service_count"]) == (123.0, 111.0, 7)
    coupon = await db.coupons.find_one({"code": "ZDOFFER"})
    assert coupon["value"] == 77.0 and coupon["stackable_with_offers"] is False and coupon["total_used"] == 3


async def test_settings_keep_the_admins_numbers_including_an_old_default(boot):
    db = boot["db"]
    for key, value in CUSTOM_SETTINGS.items():
        stored = (await db.settings.find_one({"key": key}))["value"]
        assert stored == value, f"{key} was rewritten by a boot"
    assert (await db.settings.find_one({"key": "booking_policy"}))["value"]["photo_geofence_radius_m"] == 300


async def test_center_fields_keep_covered_cities_hours_capacity_and_km_rates(boot):
    center = await boot["db"].service_centers.find_one({"code": "IND-0001"})
    assert center["location"]["city"] == "ZD City" and center["location"]["covered_cities"] == ["ZD One", "ZD Two"]
    assert (center["travel_free_km"], center["travel_per_km_rate"]) == (2.5, 11.0)
    assert (center["working_hours_start"], center["working_hours_end"], center["slot_duration_minutes"]) == ("08:30", "17:30", 120)
    assert (center["default_slot_capacity"], center["max_bookings_per_day"]) == (4, 33)


async def test_deleted_and_renamed_defaults_do_not_come_back(boot):
    db = boot["db"]
    # the launch coupon an admin deleted stays deleted and is not duplicated
    freebike = await db.coupons.find({"code": "FREEBIKE"}).to_list(length=None)
    assert len(freebike) == 1 and freebike[0]["is_deleted"] is True and freebike[0]["is_active"] is False
    # a default tile an admin deleted / renamed is not recreated (with or without the marker)
    for state in ("after", "after_unmarked"):
        slugs = [d.get("slug") for d in boot[state]["service_include_items"]]
        assert slugs.count("exterior-foam-wash") == 1, f"deleted default tile came back ({state})"
        assert "tyre-polish" not in slugs, f"renamed default tile came back under its old name ({state})"
        assert slugs.count("zd-tyre-shine") == 1
    tile = await db.service_include_items.find_one({"slug": "zd-tyre-shine"})
    assert tile["name"] == "ZD Tyre Shine" and tile["image"] == "https://cdn.example.com/zd.png"
    assert (await db.service_include_items.find_one({"slug": "seat-cleaning"}))["is_active"] is False


async def test_shop_cod_choices_and_captain_pay_terms_survive(boot):
    db = boot["db"]
    assert (await db.shop_products.find_one({"slug": "zd-wax"}))["cod_allowed"] is False
    assert (await db.shop_products.find_one({"slug": "zd-wax"}))["price"] == 499.0
    captain = await db.users.find_one({"role": "captain", "pay.monthly_salary": 18500})
    assert captain and captain["pay"]["basis"] == "monthly"


# ---------------------------------------------------------------------------- the boot list itself


def test_every_boot_task_resolves_so_none_is_silently_skipped():
    from app import main

    missing = [label for label, candidates in main._OPTIONAL_BOOT_TASKS if main._resolve_optional(candidates) is None]
    assert not missing, f"boot tasks that resolve to nothing in this build (typo?): {missing}"


def test_the_settings_rewriting_migration_is_not_a_boot_task():
    from app import main

    functions = [candidates[0][1] for _label, candidates in main._OPTIONAL_BOOT_TASKS]
    assert "migrate_geofence_radius_to_200" not in functions


# ---------------------------------------------------------------------------- tools that must not overwrite


async def test_the_seed_script_refuses_a_non_local_database_that_has_data(boot, monkeypatch):
    """`python -m app.seed` used to $set the demo catalogue over existing services (prices, offers). It now refuses on any
    non-local database that already has data, and changes nothing."""
    import app.seed as seed_module
    from app.core.config import Settings

    async def _noop(*_a, **_k):
        return None

    monkeypatch.setattr(seed_module, "connect_to_mongo", _noop)
    monkeypatch.setattr(seed_module, "close_mongo_connection", _noop)
    monkeypatch.setattr(Settings, "mongo_is_local", property(lambda self: False))
    db = boot["db"]
    before = await _everything(db)
    with pytest.raises(SystemExit) as stopped:
        await seed_module.seed()
    assert "Refusing to seed" in str(stopped.value)
    assert not _diff(before, await _everything(db))


async def test_the_template_sync_never_resets_an_admins_switch(db, monkeypatch):
    """The hourly Meta sync mirrors Meta's fields; an admin's `disabled` switch on a template is theirs."""
    from app.services.whatsapp_crm_service import WhatsAppCrmService

    name = "zd_deploy_safety_probe"
    await db.whatsapp_templates.delete_many({"name": name})
    await db.whatsapp_templates.insert_one({"name": name, "disabled": True, "status": "PENDING", "created_at": datetime.now(timezone.utc)})
    service = WhatsAppCrmService(db)

    async def _list():
        return [{"name": name, "status": "APPROVED", "category": "UTILITY", "language": "en", "components": [{"type": "BODY", "text": "Hi {{1}}"}]}]

    monkeypatch.setattr(service.wa, "list_templates", _list)
    try:
        await service.sync_templates()
        row = await db.whatsapp_templates.find_one({"name": name})
        assert row["status"] == "APPROVED" and row["disabled"] is True
    finally:
        await db.whatsapp_templates.delete_many({"name": name})
