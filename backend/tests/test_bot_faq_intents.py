"""The bot answers the basic questions customers type — in the middle of a booking too — and keeps the draft:

prices (the chat's city, or a city named in the question), which cities / do you serve X, change city, what services
and what's included, cancellation policy, payment, how it works, timings. Every answer is built from live data and is
followed by the step the customer was on.
"""
import pytest
from bson import ObjectId

from app.services.whatsapp_bot_service import WhatsAppBotService
from tests.test_bot_multi_city import COVERED, MGMT, NCR_PRICE, SOLO_PRICE, WA, PHONE, _customer, _texts, world  # noqa: F401  (world is a fixture)
from tests.test_whatsapp_bot import last_out, rig, wa_payload  # noqa: F401  (rig is a fixture `world` builds on)

pytestmark = pytest.mark.asyncio


async def _at_service_step(bot, db, world, cleanup, city="Zznoida"):
    await _customer(bot, db, cleanup, city)
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    await bot.handle_webhook(wa_payload(WA, reply=f"vt:{world['hatchback']}"))
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["state"] == "q_service"
    return convo["data"]


async def _ask(bot, db, text):
    await bot.handle_webhook(wa_payload(WA, text=text))
    return await _texts(db, 6)  # newest first


async def _kept_the_draft(db, world):
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["state"] == "q_service" and convo["data"]["cur"]["vehicle_type"] == world["hatchback"]
    out = await last_out(db, PHONE)  # …and the step was offered again
    assert f"svc:{world['foam']}" in [r["id"] for r in out["options"]]


# ---------------------------------------------------------------- cities

async def test_which_cities_lists_public_names_only_and_keeps_the_draft(world, db, cleanup):
    bot = WhatsAppBotService(db)
    await _at_service_step(bot, db, world, cleanup)
    texts = await _ask(bot, db, "which cities do you operate in?")
    answer = next(t for t in texts if "We Serve" in t)
    assert all(c in answer for c in COVERED) and MGMT not in answer
    await _kept_the_draft(db, world)


async def test_do_you_serve_a_served_city_says_yes(world, db, cleanup):
    bot = WhatsAppBotService(db)
    await _at_service_step(bot, db, world, cleanup, city="Zzsolo")
    texts = await _ask(bot, db, "do you serve Zzgurugram?")
    assert any("Yes — we serve *Zzgurugram*" in t and "change city" in t.lower() for t in texts)
    await _kept_the_draft(db, world)  # nothing was switched without being asked


async def test_do_you_serve_an_unserved_city_says_coming_soon_and_keeps_one_lead(world, db, cleanup):
    cleanup.append(("coverage_leads", {"phone": PHONE}))
    bot = WhatsAppBotService(db)
    await _at_service_step(bot, db, world, cleanup)
    for _ in range(2):
        texts = await _ask(bot, db, "do you serve Zzmoon?")
    assert any("not in Zzmoon yet" in t and "coming soon" in t for t in texts)
    assert await db.coverage_leads.count_documents({"phone": PHONE, "city_area": "Zzmoon"}) == 1  # asked twice, one lead
    await _kept_the_draft(db, world)


async def test_change_city_in_a_sentence_reopens_the_list_and_keeps_the_vehicle(world, db, cleanup):
    bot = WhatsAppBotService(db)
    await _at_service_step(bot, db, world, cleanup, city="Zzsolo")
    await bot.handle_webhook(wa_payload(WA, text="can you change my city please"))
    out = await last_out(db, PHONE)
    assert "Which city" in out["message"] and "city:Zznoida" in [r["id"] for r in out["options"]]
    await bot.handle_webhook(wa_payload(WA, reply="city:Zznoida"))
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["city"] == "Zznoida" and convo["state"] == "q_service" and convo["data"]["cur"]["vehicle_type"] == world["hatchback"]
    wash = next(r for r in (await last_out(db, PHONE))["options"] if r["id"] == f"svc:{world['foam']}")
    assert "555" in wash["description"]  # re-priced from the new city's center


async def test_which_cities_before_a_city_is_picked_answers_then_asks_again(world, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))
    await bot.handle_webhook(wa_payload(WA, text="which cities do you serve?"))
    texts = await _texts(db, 4)
    assert any("We Serve" in t and "Zznoida" in t and MGMT not in t for t in texts)
    out = await last_out(db, PHONE)
    assert "Which city" in out["message"]  # still asking, nothing booked, nothing guessed
    await bot.handle_webhook(wa_payload(WA, text="do you serve Zzdelhi?"))
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["city"] == "Zzdelhi"  # a served city named in the question is the answer


# ---------------------------------------------------------------- prices

async def test_price_in_a_named_city_uses_that_citys_sheet_and_leaves_the_chat_city_alone(world, db, cleanup):
    bot = WhatsAppBotService(db)
    await _at_service_step(bot, db, world, cleanup, city="Zzsolo")
    texts = await _ask(bot, db, "Zznoida price")
    answer = next(t for t in texts if "Our Prices" in t)
    assert "Zznoida" in answer and f"{NCR_PRICE:g}" in answer and f"{SOLO_PRICE:g}" not in answer
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["city"] == "Zzsolo"
    await _kept_the_draft(db, world)


async def test_the_price_list_for_the_chats_own_city_reads_the_centers_sheet(world, db, cleanup):
    bot = WhatsAppBotService(db)
    await _customer(bot, db, cleanup, "Zznoida")
    await bot.handle_webhook(wa_payload(WA, text="hatchback price"))
    out = await last_out(db, PHONE)
    rows = {r["id"]: r for r in out["options"]}
    assert f"{NCR_PRICE:g}" in rows[f"ps:{world['hatchback']}:{world['foam']}"]["description"]


# ---------------------------------------------------------------- services, policy, payment, how, timings

async def test_services_lists_the_live_catalogue_and_a_named_service_says_whats_included(world, db, cleanup):
    bot = WhatsAppBotService(db)
    await _at_service_step(bot, db, world, cleanup)
    texts = await _ask(bot, db, "what services do you provide")
    assert any("Our Services" in t and "Zznoida" in t for t in texts)
    await _kept_the_draft(db, world)
    foam = await db.services.find_one({"_id": ObjectId(world["foam"])})
    await db.services.update_one({"_id": foam["_id"]}, {"$set": {"description": "Exterior foam wash, tyre shine"}})
    try:
        texts = await _ask(bot, db, f"what's included in {foam['name']}")
        assert any("Exterior foam wash, tyre shine" in t for t in texts)
    finally:
        await db.services.update_one({"_id": foam["_id"]}, {"$set": {"description": foam.get("description")}})
    await _kept_the_draft(db, world)


async def test_cancellation_policy_comes_from_the_admin_policy_not_from_cancelling_the_draft(world, db, cleanup):
    bot = WhatsAppBotService(db)
    await _at_service_step(bot, db, world, cleanup)
    texts = await _ask(bot, db, "what is your cancellation policy?")
    answer = next(t for t in texts if "Cancellation" in t)
    from app.services.booking_policy_service import DEFAULT_BOOKING_POLICY as DEFAULT_POLICY

    assert f"₹{DEFAULT_POLICY['cancellation_fee_1_to_4h']}" in answer and f"₹{DEFAULT_POLICY['cancellation_fee_under_1h']}" in answer
    await _kept_the_draft(db, world)  # a policy question never cancelled or reset the booking


async def test_payment_how_it_works_and_timings_keep_the_draft(world, db, cleanup):
    bot = WhatsAppBotService(db)
    await _at_service_step(bot, db, world, cleanup)
    assert any("Payment" in t and "cash" in t.lower() for t in await _ask(bot, db, "what are the payment options"))
    await _kept_the_draft(db, world)
    assert any("How It Works" in t for t in await _ask(bot, db, "how does it work"))
    await _kept_the_draft(db, world)
    assert any("work between" in t or "time slot" in t for t in await _ask(bot, db, "timings"))
    await _kept_the_draft(db, world)


async def test_talk_to_a_person_still_hands_off(world, db, cleanup):
    bot = WhatsAppBotService(db)
    await _at_service_step(bot, db, world, cleanup)
    await _ask(bot, db, "talk to a person")
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo.get("bot_paused") is True


async def test_a_question_from_a_number_with_no_account_is_answered_and_not_taken_as_a_name(world, db, cleanup):
    cleanup.append(("coverage_leads", {"phone": PHONE}))
    bot = WhatsAppBotService(db)
    from tests.test_whatsapp_bot import skip_city_ask

    await skip_city_ask(db, WA)
    await db.whatsapp_conversations.update_one({"wa_id": WA}, {"$set": {"city": "Zznoida"}})
    await bot.handle_webhook(wa_payload(WA, text="hi", name="New Person"))  # asks the name
    assert await db.users.find_one({"phone": PHONE}) is None
    texts = await _ask(bot, db, "which cities do you serve")
    assert any("We Serve" in t for t in texts)
    assert await db.users.find_one({"phone": PHONE}) is None  # the question was not saved as the person's name
