"""WhatsApp bot with ONE center that covers many customer-facing cities (founder, 2026-12-20).

The city list shows the names customers know (Noida, Delhi, …) — never the center's management name; prices come from the
center's own sheet; the booking is told in the customer's own city name:

* scenario (i)  — the location is in the SAME center as the picked city: the picked city stays everywhere;
* scenario (ii) — the location belongs to ANOTHER center: the booking is routed there, the city is corrected to the
                  location's city, prices follow, and there is no separate "location is in …" notice.

Names are unique ("Zz…") so they never collide with other suites' centers. Local Mongo only.
"""
from datetime import timedelta

import pytest
from bson import ObjectId

from app.services.booking_service import BookingService
from app.services.whatsapp_bot_service import WhatsAppBotService
from app.utils.timezone import now_ist
from tests.factories import make_address, make_service_center
from tests.test_whatsapp_bot import _register_wa_cleanup, last_out, rig, skip_city_ask, wa_payload  # noqa: F401  (rig is a fixture)

pytestmark = pytest.mark.asyncio

WA, PHONE = "918887770551", "8887770551"
MGMT = "Zzncr Hub"  # the center's management city (the key of its price sheet) — never shown to a customer
COVERED = ["Zznoida", "Zzdelhi", "Zzgurugram"]
NCR_PIN = (27.3, 79.1)
SOLO_PIN = (28.9, 80.4)
NCR_PRICE, SOLO_PRICE = 555.0, 777.0


async def _center(db, cleanup, default, city: str, pin: tuple, covered: list[str] | None) -> str:
    cid = await make_service_center(  # the same hours as the rig center, so a slot picked before the pin is valid here
        db, pincode="9" + str(abs(hash(city)) % 100000).zfill(5), latitude=pin[0], longitude=pin[1],
        working_hours_start=default.get("working_hours_start", "08:00"), working_hours_end=default.get("working_hours_end", "20:00"),
        slot_duration_minutes=default.get("slot_duration_minutes") or 180, default_slot_capacity=5,
    )
    sets = {"location.city": city}
    if covered is not None:
        sets["location.covered_cities"] = covered
    await db.service_centers.update_one({"_id": ObjectId(cid)}, {"$set": sets})
    cleanup.append(("service_centers", {"_id": ObjectId(cid)}))
    cleanup.append(("slot_capacity", {"service_center_id": cid}))
    cleanup.append(("daily_capacity", {"service_center_id": cid}))
    return cid


@pytest.fixture
async def world(rig, db, cleanup):
    """The rig center (Indore) plus: one center "Zzncr Hub" covering Zznoida / Zzdelhi / Zzgurugram, and one solo center
    "Zzsolo" in a city of its own — with a price of their own for the wash."""
    default = await db.service_centers.find_one({"is_active": True, "is_deleted": {"$ne": True}}, sort=[("_id", 1)])
    ncr = await _center(db, cleanup, default, MGMT, NCR_PIN, COVERED)
    solo = await _center(db, cleanup, default, "Zzsolo", SOLO_PIN, None)
    before = await db.services.find_one({"_id": ObjectId(rig["foam"])})
    sheet = lambda price: {"available": True, "price": price}  # noqa: E731
    await db.services.update_one(
        {"_id": before["_id"]}, {"$set": {"city_pricing": {city_key: sheet(p) for city_key, p in (("zzncr hub", NCR_PRICE), ("zzsolo", SOLO_PRICE))}}},
    )
    _register_wa_cleanup(cleanup, WA, PHONE)
    cleanup.append(("coverage_leads", {"phone": PHONE}))
    yield {**rig, "ncr": ncr, "solo": solo}
    await db.services.update_one({"_id": before["_id"]}, {"$unset": {"city_pricing": ""}})


async def _customer(bot, db, cleanup, city: str | None):
    await skip_city_ask(db, WA)
    if city:
        await db.whatsapp_conversations.update_one({"wa_id": WA}, {"$set": {"city": city}})
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Meena Jain"))
    await bot.handle_webhook(wa_payload(WA, text="Meena Jain"))
    user = await db.users.find_one({"phone": PHONE})
    cid = str(user["_id"])
    for coll, flt in (("users", {"_id": user["_id"]}), ("notifications", {"user_id": cid}), ("addresses", {"owner_id": cid}),
                      ("bookings", {"customer_id": cid}), ("payment_orders", {"customer_id": cid}), ("vehicles", {"owner_id": cid})):
        cleanup.append((coll, flt))
    return user


async def _slot(db, world):
    day = (now_ist().date() + timedelta(days=1)).isoformat()
    slots = await BookingService(db).available_slots(world["center_id"], day)
    return day, next(s["key"] for s in slots if s["status"] != "full")


async def _texts(db, limit=14):
    rows = await db.whatsapp_outbox.find({"phone": PHONE}).sort("_id", -1).limit(limit).to_list(limit)
    return [r.get("message") or "" for r in rows]


async def _to_when(bot, db, world):
    day, slot = await _slot(db, world)
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    await bot.handle_webhook(wa_payload(WA, reply=f"vt:{world['hatchback']}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"svc:{world['foam']}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"when:{day}|{slot}"))


def _pin(lat_lng, name: str | None = None, address: str | None = None):
    payload = wa_payload(WA, location=lat_lng)
    if name or address:
        payload["entry"][0]["changes"][0]["value"]["messages"][0]["location"].update({"name": name or "", "address": address or ""})
    return payload


# ---------------------------------------------------------------- the list customers see

async def test_the_city_list_has_customer_names_and_never_the_center_name(world, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))
    out = await last_out(db, PHONE)
    ids = [r["id"] for r in out["options"]]
    # the list holds at most 9 cities; the NCR names are three of the (few) cities in a clean test DB
    assert f"city:{MGMT}" not in ids and MGMT not in out["message"]
    shown = {i for i in ids if i.startswith("city:") and i != "city:other"}
    assert shown & {f"city:{c}" for c in COVERED}


async def test_a_typed_city_with_a_typo_picks_the_covered_city_and_prices_come_from_the_center_sheet(world, db, cleanup):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))
    await bot.handle_webhook(wa_payload(WA, text="zznoda"))  # a slip of the thumb
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["city"] == "Zznoida"  # the customer's own name for it, not the center's
    await bot.handle_webhook(wa_payload(WA, text="Lead Tester"))
    user = await db.users.find_one({"phone": PHONE})
    for coll, flt in (("users", {"_id": user["_id"]}), ("addresses", {"owner_id": str(user["_id"])}), ("vehicles", {"owner_id": str(user["_id"])})):
        cleanup.append((coll, flt))
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    await bot.handle_webhook(wa_payload(WA, reply=f"vt:{world['hatchback']}"))
    out = await last_out(db, PHONE)
    wash = next(r for r in out["options"] if r["id"] == f"svc:{world['foam']}")
    assert "555" in wash["description"]  # "Noida" reads the Delhi/NCR-style center's sheet
    data = (await db.whatsapp_conversations.find_one({"wa_id": WA}))["data"]
    assert data["city"] == "Zznoida" and data["price_city"] == MGMT


# ---------------------------------------------------------------- scenario (i)

async def test_a_pin_in_the_same_center_keeps_the_picked_city_everywhere(world, db, cleanup):
    bot = WhatsAppBotService(db)
    user = await _customer(bot, db, cleanup, "Zznoida")
    await _to_when(bot, db, world)
    # shared with a place name from ANOTHER city the same center covers: the customer picked Noida, so it stays Noida
    await bot.handle_webhook(_pin(NCR_PIN, name="Sector 5", address="Zzgurugram"))
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["state"] == "confirm", convo.get("state")
    assert convo["data"]["center_id"] == world["ncr"] and convo["data"]["city"] == "Zznoida"
    assert convo["city"] == "Zznoida" and (await db.users.find_one({"_id": user["_id"]}))["preferred_city"] == "Zznoida"
    texts = await _texts(db)
    assert "🏙 City: Zznoida" in texts[0] and "555" in texts[0]
    assert not any(MGMT in t or "Center" in t or "That location is in" in t for t in texts)

    await bot.handle_webhook(wa_payload(WA, reply="confirm:yes"))
    booking = await db.bookings.find_one({"customer_id": str(user["_id"])})
    assert booking["service_center_id"] == world["ncr"] and booking["display_city"] == "Zznoida"
    final = (await _texts(db))[1:]  # newest first: the pay buttons, then the confirmation
    assert any("🎉 Booking confirmed" in t and "🏙 City: Zznoida" in t for t in final)
    assert not any(MGMT in t for t in await _texts(db, 30))


# ---------------------------------------------------------------- scenario (ii)

async def test_a_pin_in_another_center_routes_there_and_corrects_the_city_without_a_notice(world, db, cleanup):
    bot = WhatsAppBotService(db)
    user = await _customer(bot, db, cleanup, "Zzsolo")  # picked the solo center's city …
    await _to_when(bot, db, world)
    await bot.handle_webhook(_pin(NCR_PIN, name="Sector 5", address="Zzgurugram, near the market"))  # … but the pin is in NCR
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["state"] == "confirm", convo.get("state")
    assert convo["data"]["center_id"] == world["ncr"] and convo["data"]["city"] == "Zzgurugram"  # the location's own city
    assert convo["city"] == "Zzgurugram" and (await db.users.find_one({"_id": user["_id"]}))["preferred_city"] == "Zzgurugram"
    texts = await _texts(db)
    assert "🏙 City: Zzgurugram" in texts[0] and "555" in texts[0] and "777" not in texts[0]  # that city's prices
    assert not any(MGMT in t or "Center" in t or "That location is in" in t or "Prices updated" in t for t in texts)

    await bot.handle_webhook(wa_payload(WA, reply="confirm:yes"))
    booking = await db.bookings.find_one({"customer_id": str(user["_id"])})
    assert booking["service_center_id"] == world["ncr"] and booking["display_city"] == "Zzgurugram"
    address = await db.addresses.find_one({"owner_id": str(user["_id"])})
    assert address["city"] == "Zzgurugram"  # the saved address never carries the management name


async def test_a_pin_in_another_center_with_no_city_hint_still_names_one_of_its_cities_never_the_center(world, db, cleanup):
    bot = WhatsAppBotService(db)
    await _customer(bot, db, cleanup, "Zzsolo")
    await _to_when(bot, db, world)
    await bot.handle_webhook(wa_payload(WA, location=NCR_PIN))
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["state"] == "confirm" and convo["data"]["city"] in COVERED and convo["data"]["city"] != MGMT
    assert not any(MGMT in t for t in await _texts(db))


async def test_a_saved_address_in_another_center_routes_and_corrects_the_same_way(world, db, cleanup):
    bot = WhatsAppBotService(db)
    user = await _customer(bot, db, cleanup, "Zzsolo")
    ncr_pincode = (await db.service_centers.find_one({"_id": ObjectId(world["ncr"])}))["location"]["pincode"]
    address = await make_address(db, str(user["_id"]), pincode=ncr_pincode)
    await db.addresses.update_one({"_id": ObjectId(address)}, {"$set": {"city": "Zznoida"}})
    day, slot = await _slot(db, world)
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    await bot.handle_webhook(wa_payload(WA, reply=f"vt:{world['hatchback']}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"svc:{world['foam']}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"when:{day}|{slot}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"addr:{address}"))
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["state"] == "confirm" and convo["data"]["center_id"] == world["ncr"] and convo["city"] == "Zznoida"
    assert "🏙 City: Zznoida" in (await _texts(db))[0]


# ---------------------------------------------------------------- the old management tag, pincodes, unserved cities

async def test_an_old_management_city_tag_is_asked_once_then_never_again(world, db, cleanup):
    bot = WhatsAppBotService(db)
    user = await _customer(bot, db, cleanup, MGMT)  # tagged before the center covered named cities
    await db.users.update_one({"_id": user["_id"]}, {"$set": {"preferred_city": MGMT}})
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    out = await last_out(db, PHONE)
    assert "Which city" in out["message"] and f"city:{MGMT}" not in [r["id"] for r in out["options"]]
    await bot.handle_webhook(wa_payload(WA, reply="city:Zzdelhi"))
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["city"] == "Zzdelhi" and (await db.users.find_one({"_id": user["_id"]}))["preferred_city"] == "Zzdelhi"
    await bot.handle_webhook(wa_payload(WA, text="menu"))
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    out = await last_out(db, PHONE)
    assert "Which city" not in out["message"] and "Booking for Zzdelhi" in out["message"]


async def test_a_pincode_nobody_lists_does_not_block_a_pinned_location(world, db, cleanup):
    bot = WhatsAppBotService(db)
    await _customer(bot, db, cleanup, "Zznoida")
    await _to_when(bot, db, world)
    await bot.handle_webhook(wa_payload(WA, location=NCR_PIN))  # a pin: the map decides, no pincode is asked or checked
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["state"] == "confirm"


async def test_a_typed_pincode_nobody_lists_uses_the_picked_city_when_one_center_covers_it(world, db, cleanup):
    from app.services.zone_service import ZoneService

    if await ZoneService(db).zones_exist():
        pytest.skip("drawn zones need a pin (customer self-service) — covered by the zone tests")
    bot = WhatsAppBotService(db)
    await _customer(bot, db, cleanup, "Zznoida")
    await _to_when(bot, db, world)
    await bot.handle_webhook(wa_payload(WA, text="Flat 4, Sector 5, 999123"))
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["state"] == "confirm" and convo["data"]["center_id"] == world["ncr"] and convo["data"]["city"] == "Zznoida"


async def test_an_unlisted_city_still_becomes_one_lead_and_a_coming_soon_with_a_choose_another_button(world, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))
    await bot.handle_webhook(wa_payload(WA, text="Zzmoon"))
    out = await last_out(db, PHONE)
    assert "coming soon" in out["message"] and "city:change" in [r["id"] for r in out["options"]]
    assert await db.coverage_leads.count_documents({"phone": PHONE, "city_area": "Zzmoon"}) == 1
