"""Old combined city tags ("Noida/Greater Noida") count under EACH city they name (founder, 2026-12-20).

Read-time only: nothing here rewrites stored data. Pure helpers, the CRM / customer / campaign filters, the customer-facing
booking city, and the admin-visible rule that a center with covered cities hides its own name until it is listed.
"""
import re

import pytest
from bson import ObjectId

from app.services import city_pricing as cp

pytestmark = pytest.mark.asyncio

PUBLIC = ["Delhi", "Faridabad", "Ghaziabad", "Greater Noida", "Gurugram", "Indore"]


def test_parts_of_a_combined_tag():
    assert cp.city_tag_parts("Noida/Greater Noida") == ["Noida", "Greater Noida"]
    assert cp.city_tag_parts(" noida , greater  noida & delhi ") == ["noida", "greater noida", "delhi"]
    assert cp.city_tag_parts("Noida and Delhi") == ["Noida", "Delhi"]
    assert cp.city_tag_parts("Anand") == ["Anand"]  # a name that merely contains "and" is one city
    assert cp.city_tag_parts("") == [] and cp.city_tag_parts(None) == []


def test_only_parts_that_customers_can_pick_count():
    assert cp.legacy_city_parts("Noida/Greater Noida", PUBLIC) == ["Greater Noida"]  # Noida is not listed (yet)
    assert cp.legacy_city_parts("Noida/Greater Noida", [*PUBLIC, "Noida"]) == ["Noida", "Greater Noida"]
    assert cp.legacy_city_parts("greater noida", PUBLIC) == ["Greater Noida"]
    assert cp.legacy_city_parts("Delhi/NCR", PUBLIC) == ["Delhi"]
    assert cp.legacy_city_parts("Zzz/Qqq", PUBLIC) == []


def test_a_tag_counts_under_every_part_and_nothing_else():
    assert cp.city_tag_matches("Noida/Greater Noida", "Greater Noida")
    assert cp.city_tag_matches("Noida/Greater Noida", "noida")
    assert not cp.city_tag_matches("Noida/Greater Noida", "Delhi")
    assert not cp.city_tag_matches("Noida", "Greater Noida")  # a plain tag is itself only
    assert cp.city_tag_matches("Greater Noida", "Greater Noida")
    assert not cp.city_tag_matches("Noida/Greater Noida", "")


def test_the_campaign_regex_matches_the_city_or_a_combined_tag_that_lists_it():
    rx = cp.city_tag_regex("Noida")
    hit = lambda tag: bool(re.match(rx, tag, re.IGNORECASE))  # noqa: E731
    assert hit("Noida") and hit("noida") and hit("Noida/Greater Noida") and hit("Greater Noida/Noida")
    assert not hit("Greater Noida") and not hit("Noida West") and not hit("Delhi")


def test_a_customer_sees_a_covered_city_never_the_management_name():
    center = {"location": {"city": "Noida", "covered_cities": ["Greater Noida", "Delhi", "Gurugram"]}}
    assert cp.display_city_for(center, "Noida/Greater Noida", None) == "Greater Noida"  # the legacy tag names a covered city
    booking = {"service_city": "Noida/Greater Noida", "address_snapshot": {"city": "Gurugram"}}
    assert cp.booking_display_city(booking, center) == "Gurugram"  # the address' own city is the closest truth
    assert cp.booking_display_city({"service_city": "Noida/Greater Noida"}, center) == "Greater Noida"
    assert cp.booking_display_city({"display_city": "Delhi", "service_city": "Noida"}, center) == "Delhi"  # stored wins


async def test_a_center_with_covered_cities_hides_its_own_name_until_it_is_listed(db, cleanup):
    cid = ObjectId()
    await db.service_centers.insert_one({
        "_id": cid, "name": "Zzhide Hub", "is_active": True, "is_deleted": False,
        "location": {"city": "Zzmgmt Hub", "covered_cities": ["Zzone", "Zztwo"], "latitude": 1.0, "longitude": 1.0},
    })
    cleanup.append(("service_centers", {"_id": cid}))
    names = await cp.public_cities(db)
    assert "Zzone" in names and "Zztwo" in names and "Zzmgmt Hub" not in names
    await db.service_centers.update_one({"_id": cid}, {"$set": {"location.covered_cities": ["Zzmgmt Hub", "Zzone", "Zztwo"]}})
    assert "Zzmgmt Hub" in await cp.public_cities(db)


async def test_inbox_and_customer_and_campaign_filters_include_the_legacy_tag_without_double_counting(db, cleanup):
    from app.services.user_service import UserService
    from app.services.whatsapp_campaign_service import AudienceFilter, filter_conditions
    from app.services.whatsapp_crm_service import WhatsAppCrmService
    from app.utils.timezone import now_ist

    tag = "Zzoldnoida/Zzgreater"
    when = now_ist()
    convos = [("919100000001", tag), ("919100000002", "Zzgreater"), ("919100000003", "Zzoldnoida"), ("919100000004", "Zzelsewhere")]
    for wa, city in convos:
        await db.whatsapp_conversations.insert_one({"wa_id": wa, "city": city, "last_message_at": when, "unread_count": 0})
        cleanup.append(("whatsapp_conversations", {"wa_id": wa}))
    crm = WhatsAppCrmService(db)

    async def ids(city):
        return {r["wa_id"] for r in await crm.list_conversations(city=city, limit=50)}

    assert await ids("Zzgreater") == {"919100000001", "919100000002"}  # the plain chat AND the combined one
    assert await ids("Zzoldnoida") == {"919100000001", "919100000003"}
    assert await ids("Zzelsewhere") == {"919100000004"}
    # nothing is stored differently: the combined chat still carries its own tag (one record, shown under both filters)
    assert (await db.whatsapp_conversations.find_one({"wa_id": "919100000001"}))["city"] == tag
    all_rows = {r["wa_id"] for r in await crm.list_conversations(limit=200)} & {w for w, _ in convos}
    assert len(all_rows) == 4  # unfiltered: each chat once

    users = []
    for i, city in enumerate([tag, "Zzgreater", "Zzoldnoida", "Zzelsewhere"]):
        res = await db.users.insert_one({
            "full_name": f"Legacy City {i}", "phone": f"91000000{i:02d}", "role": "customer", "status": "active",
            "is_deleted": False, "home_city": city,
        })
        users.append(res.inserted_id)
    cleanup.append(("users", {"_id": {"$in": users}}))
    rows, total = await UserService(db).list_users("customer", 1, 50, None, city="Zzgreater")
    assert {r["full_name"] for r in rows} == {"Legacy City 0", "Legacy City 1"} and total == 2
    names: set[str] = set()
    for page in range(1, 60):  # the shared test database can hold many customers left by other files: walk the pages
        rows, total = await UserService(db).list_users("customer", page, 50, None)
        names |= {r["full_name"] for r in rows}
        if {"Legacy City 0", "Legacy City 1", "Legacy City 2", "Legacy City 3"} <= names or not rows:
            break
    assert {"Legacy City 0", "Legacy City 1", "Legacy City 2", "Legacy City 3"} <= names

    conds = await filter_conditions(db, AudienceFilter(city="Zzgreater"))
    found = {u["full_name"] async for u in db.users.find({"$and": conds, "home_city": {"$ne": None}}, {"full_name": 1}) if u["full_name"].startswith("Legacy City")}
    assert found == {"Legacy City 0", "Legacy City 1"}
