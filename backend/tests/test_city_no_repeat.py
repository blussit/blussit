"""WhatsApp city handling after the first answer (founder, 2026-12-19):

* a city already confirmed (first contact, the draft, or the account) is never asked again — it is shown with a
  Change City way out;
* Change City keeps the booking where it was and re-prices it;
* the booking LOCATION beats the chosen city: the team that serves the address does the job at that city's prices
  and every city tag follows; a location nobody serves books nothing and is kept as a coverage lead.
"""
from datetime import timedelta

import pytest
from bson import ObjectId

from app.services.booking_service import BookingService
from app.utils.timezone import now_ist
from tests.factories import make_address, make_service_center
from tests.test_whatsapp_bot import _register_wa_cleanup, last_out, rig, skip_city_ask, wa_payload  # noqa: F401  (rig is a fixture)

pytestmark = pytest.mark.asyncio

WA, PHONE = "918887770441", "8887770441"
FAR_PIN = (12.97, 77.59)  # nowhere near the factory centers (22.7, 75.8)


@pytest.fixture
async def cities(rig, db, cleanup):
    """Indore (the rig center) plus a second served city, "Ztfar", far away, with a price of its own for the wash."""
    default = await db.service_centers.find_one({"is_active": True, "is_deleted": {"$ne": True}}, sort=[("_id", 1)])
    far = await make_service_center(  # the same hours as the rig center, so the slot picked before the pin is valid here too
        db, pincode="560001", latitude=FAR_PIN[0], longitude=FAR_PIN[1],
        working_hours_start=default.get("working_hours_start", "08:00"), working_hours_end=default.get("working_hours_end", "20:00"),
        slot_duration_minutes=default.get("slot_duration_minutes") or 180, default_slot_capacity=5,
    )
    await db.service_centers.update_one({"_id": ObjectId(far)}, {"$set": {"location.city": "Ztfar"}})
    cleanup.append(("service_centers", {"_id": ObjectId(far)}))
    cleanup.append(("slot_capacity", {"service_center_id": far}))
    cleanup.append(("daily_capacity", {"service_center_id": far}))
    before = await db.services.find_one({"_id": ObjectId(rig["foam"])})
    await db.services.update_one({"_id": before["_id"]}, {"$set": {"city_pricing": {"ztfar": {"available": True, "price": 777.0}}}})
    _register_wa_cleanup(cleanup, WA, PHONE)
    cleanup.append(("coverage_leads", {"phone": PHONE}))
    yield {**rig, "far_id": far}
    await db.services.update_one({"_id": before["_id"]}, {"$unset": {"city_pricing": ""}})


async def _customer(bot, db, cleanup, city: str | None = "Indore"):
    """A registered customer whose city was answered at first contact (None = never answered)."""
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


async def _slot(db, rig):
    day = (now_ist().date() + timedelta(days=1)).isoformat()
    slots = await BookingService(db).available_slots(rig["center_id"], day)
    return day, next(s["key"] for s in slots if s["status"] != "full")


async def _texts(db, limit=12):
    rows = await db.whatsapp_outbox.find({"phone": PHONE}).sort("_id", -1).limit(limit).to_list(limit)
    return [r.get("message") or "" for r in rows]


async def test_a_city_known_from_first_contact_is_never_asked_again(cities, db, cleanup):
    bot = WhatsAppBotService_(db)
    await _customer(bot, db, cleanup)
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    out = await last_out(db, PHONE)
    ids = [r["id"] for r in out["options"]]
    assert "Which city" not in out["message"] and "What are we washing" in out["message"] and "Booking for Indore" in out["message"]
    assert f"vt:{cities['hatchback']}" in ids and "bk:city" in ids
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["state"] == "q_type"


async def test_a_city_saved_on_the_account_is_not_asked_either(cities, db, cleanup):
    bot = WhatsAppBotService_(db)
    user = await _customer(bot, db, cleanup, city=None)  # nothing on the chat…
    await db.users.update_one({"_id": user["_id"]}, {"$set": {"preferred_city": "Ztfar"}})  # …but the account knows
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    out = await last_out(db, PHONE)
    assert "Which city" not in out["message"] and "Booking for Ztfar" in out["message"]


async def test_a_truly_unknown_city_is_still_asked_once(cities, db, cleanup):
    bot = WhatsAppBotService_(db)
    await _customer(bot, db, cleanup, city=None)
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    out = await last_out(db, PHONE)
    assert "Which city" in out["message"] and "city:Ztfar" in [r["id"] for r in out["options"]]


async def test_change_city_by_word_keeps_the_vehicle_and_reprices_the_service_list(cities, db, cleanup):
    bot = WhatsAppBotService_(db)
    await _customer(bot, db, cleanup)
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    await bot.handle_webhook(wa_payload(WA, reply=f"vt:{cities['hatchback']}"))
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["state"] == "q_service"

    await bot.handle_webhook(wa_payload(WA, text="change city"))  # a word, in the middle of the booking
    out = await last_out(db, PHONE)
    assert "Which city" in out["message"] and "city:Ztfar" in [r["id"] for r in out["options"]]
    await bot.handle_webhook(wa_payload(WA, reply="city:Ztfar"))
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["state"] == "q_service" and convo["city"] == "Ztfar"
    assert convo["data"]["cur"]["vehicle_type"] == cities["hatchback"]  # the vehicle was kept
    wash = next(r for r in (await last_out(db, PHONE))["options"] if r["id"] == f"svc:{cities['foam']}")
    assert "777" in wash["description"]  # …and the list is the new city's


async def test_change_city_after_the_service_is_priced_re_picks_the_service_at_the_new_prices(cities, db, cleanup):
    bot = WhatsAppBotService_(db)
    await _customer(bot, db, cleanup)
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    await bot.handle_webhook(wa_payload(WA, reply=f"vt:{cities['hatchback']}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"svc:{cities['foam']}"))
    state = (await db.whatsapp_conversations.find_one({"wa_id": WA}))["state"]
    assert state not in ("q_type", "q_service")  # a priced draft now

    await bot.handle_webhook(wa_payload(WA, text="city"))
    await bot.handle_webhook(wa_payload(WA, reply="city:Ztfar"))
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["state"] == "q_service" and not convo["data"].get("lines")
    assert convo["data"]["cur"]["vehicle_type"] == cities["hatchback"]
    assert any("pick your service again" in t for t in await _texts(db))


async def test_a_pin_in_another_served_city_books_that_team_at_its_prices_and_retags(cities, db, cleanup):
    bot = WhatsAppBotService_(db)
    user = await _customer(bot, db, cleanup)  # chose Indore
    day, slot = await _slot(db, cities)
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    await bot.handle_webhook(wa_payload(WA, reply=f"vt:{cities['hatchback']}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"svc:{cities['foam']}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"when:{day}|{slot}"))
    await bot.handle_webhook(wa_payload(WA, location=FAR_PIN))

    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["state"] == "confirm", convo.get("state")
    assert convo["data"]["center_id"] == cities["far_id"] and convo["data"]["city"] == "Ztfar"
    assert convo["city"] == "Ztfar"  # the inbox badge / CRM filter follow the real location
    assert (await db.users.find_one({"_id": user["_id"]}))["preferred_city"] == "Ztfar"
    texts = await _texts(db)
    assert not any("That location is in" in t or "Prices updated" in t for t in texts)  # no separate notice…
    assert "🏙 City: Ztfar" in texts[0] and "Center" not in texts[0] and "777" in texts[0]  # …the confirmation names the city and shows ITS bill

    await bot.handle_webhook(wa_payload(WA, reply="confirm:yes"))
    booking = await db.bookings.find_one({"customer_id": str(user["_id"])})
    assert booking is not None and booking["service_center_id"] == cities["far_id"] and booking.get("service_city") == "Ztfar"


async def test_a_saved_address_in_another_city_routes_the_same_way(cities, db, cleanup):
    bot = WhatsAppBotService_(db)
    user = await _customer(bot, db, cleanup)
    address = await make_address(db, str(user["_id"]), pincode="560001")
    day, slot = await _slot(db, cities)
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    await bot.handle_webhook(wa_payload(WA, reply=f"vt:{cities['hatchback']}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"svc:{cities['foam']}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"when:{day}|{slot}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"addr:{address}"))

    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["state"] == "confirm" and convo["data"]["center_id"] == cities["far_id"] and convo["city"] == "Ztfar"
    texts = await _texts(db)
    assert "🏙 City: Ztfar" in texts[0] and "Center" not in texts[0] and not any("That location is in" in t for t in texts)


async def test_a_pin_outside_every_served_city_books_nothing_keeps_the_city_and_saves_a_lead(cities, db, cleanup):
    bot = WhatsAppBotService_(db)
    user = await _customer(bot, db, cleanup)
    day, slot = await _slot(db, cities)
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    await bot.handle_webhook(wa_payload(WA, reply=f"vt:{cities['hatchback']}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"svc:{cities['foam']}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"when:{day}|{slot}"))
    await bot.handle_webhook(wa_payload(WA, location=(28.0, 70.0)))  # nobody serves this
    assert "pincode" in (await last_out(db, PHONE))["message"].lower()
    await bot.handle_webhook(wa_payload(WA, text="999999"))

    out = await last_out(db, PHONE)
    assert "coming soon" in out["message"]
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["state"] is None and convo["city"] == "Indore"  # the chosen city is untouched
    assert await db.bookings.count_documents({"customer_id": str(user["_id"])}) == 0
    lead = await db.coverage_leads.find_one({"phone": PHONE})
    assert lead and lead["pincode"] == "999999"


def WhatsAppBotService_(db):  # noqa: N802 — imported late so the module-level fixtures above stay cheap
    from app.services.whatsapp_bot_service import WhatsAppBotService

    return WhatsAppBotService(db)


async def _to_address_step(bot, db, cities):
    day, slot = await _slot(db, cities)
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    await bot.handle_webhook(wa_payload(WA, reply=f"vt:{cities['hatchback']}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"svc:{cities['foam']}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"when:{day}|{slot}"))
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["state"] in ("await_location", "q_address")


async def _assert_far_confirmation(db, cities, user):
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["state"] == "confirm", convo.get("state")
    assert convo["data"]["center_id"] == cities["far_id"] and convo["city"] == "Ztfar"
    assert (await db.users.find_one({"_id": user["_id"]}))["preferred_city"] == "Ztfar"
    texts = await _texts(db)
    assert "🏙 City: Ztfar" in texts[0] and "Center" not in texts[0] and "777" in texts[0]
    assert not any("That location is in" in t or "Prices updated" in t for t in texts)


async def test_a_pin_shared_with_a_place_name_and_address_is_read_like_any_pin(cities, db, cleanup):
    bot = WhatsAppBotService_(db)
    user = await _customer(bot, db, cleanup)
    await _to_address_step(bot, db, cities)
    payload = wa_payload(WA, location=FAR_PIN)
    payload["entry"][0]["changes"][0]["value"]["messages"][0]["location"].update({"name": "Ztfar Heights", "address": "MG Road"})
    await bot.handle_webhook(payload)
    await _assert_far_confirmation(db, cities, user)
    assert "Ztfar Heights" in (await _texts(db))[0]  # the place the customer shared is the address shown


async def test_a_typed_address_with_its_pincode_is_routed_by_the_pincode(cities, db, cleanup):
    bot = WhatsAppBotService_(db)
    user = await _customer(bot, db, cleanup)
    await _to_address_step(bot, db, cities)
    await bot.handle_webhook(wa_payload(WA, text="Flat 4, Lake View Apartments, Ztfar 560001"))
    await _assert_far_confirmation(db, cities, user)


async def test_a_bare_pincode_is_enough_too(cities, db, cleanup):
    bot = WhatsAppBotService_(db)
    user = await _customer(bot, db, cleanup)
    await _to_address_step(bot, db, cities)
    await bot.handle_webhook(wa_payload(WA, text="560001"))
    await _assert_far_confirmation(db, cities, user)


async def test_a_typed_address_outside_coverage_books_nothing_and_saves_a_lead(cities, db, cleanup):
    bot = WhatsAppBotService_(db)
    user = await _customer(bot, db, cleanup)
    await _to_address_step(bot, db, cities)
    await bot.handle_webhook(wa_payload(WA, text="Somewhere far 999999"))
    assert "coming soon" in (await last_out(db, PHONE))["message"]
    assert await db.bookings.count_documents({"customer_id": str(user["_id"])}) == 0
    assert (await db.coverage_leads.find_one({"phone": PHONE}))["pincode"] == "999999"
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["city"] == "Indore"


async def test_a_location_arriving_late_never_derails_the_draft_or_asks_the_city(cities, db, cleanup):
    bot = WhatsAppBotService_(db)
    user = await _customer(bot, db, cleanup)
    await _to_address_step(bot, db, cities)
    await bot.handle_webhook(wa_payload(WA, location=FAR_PIN))
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["state"] == "confirm"
    before = await db.whatsapp_outbox.count_documents({"phone": PHONE})
    await bot.handle_webhook(wa_payload(WA, location=(22.7, 75.8)))  # a live-location update, long after the address step
    await bot.handle_webhook(wa_payload(WA, location=(22.7, 75.8)))
    after = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert after["state"] == "confirm" and after["data"]["center_id"] == cities["far_id"] and after["city"] == "Ztfar"
    assert not after["data"].get("strikes")
    assert await db.whatsapp_outbox.count_documents({"phone": PHONE}) == before  # nothing said, nothing asked
    assert await db.whatsapp_conversations.count_documents({"wa_id": WA, "bot_paused": True}) == 0


async def test_a_location_shared_early_in_the_booking_is_used_at_the_address_step(cities, db, cleanup):
    bot = WhatsAppBotService_(db)
    user = await _customer(bot, db, cleanup)
    day, slot = await _slot(db, cities)
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    await bot.handle_webhook(wa_payload(WA, reply=f"vt:{cities['hatchback']}"))
    await bot.handle_webhook(wa_payload(WA, location=FAR_PIN))  # early: kept, acknowledged once
    assert "Got your location" in (await last_out(db, PHONE))["message"]
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["state"] == "q_service"  # still on the service question
    await bot.handle_webhook(wa_payload(WA, reply=f"svc:{cities['foam']}"))
    await bot.handle_webhook(wa_payload(WA, reply=f"when:{day}|{slot}"))
    await _assert_far_confirmation(db, cities, user)  # no location question: the shared pin was the address


async def test_the_website_quote_also_follows_the_address_not_the_chosen_city(cities, db, cleanup):
    """Verified, not changed: the website's quote (and the booking it becomes) takes the city from the center that
    serves the ADDRESS — a visitor who picked Indore but typed a Ztfar address is quoted and booked as Ztfar."""
    from app.schemas.booking_schema import QuickBookingLine

    user = await _customer(WhatsAppBotService_(db), db, cleanup)
    address = await make_address(db, str(user["_id"]), pincode="560001")
    line = QuickBookingLine(vehicle_type=cities["hatchback"], service_ids=[cities["foam"]])
    quote = await BookingService(db).quote_visit(
        customer_id=str(user["_id"]), phone=user["phone"], lines=[line],
        address=await db.addresses.find_one({"_id": ObjectId(address)}), city="Indore",  # the city the visitor had picked
    )
    assert any(float(row["subtotal"]) == 777.0 for row in quote["lines"]), quote["lines"]
