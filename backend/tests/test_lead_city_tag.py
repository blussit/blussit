"""
The bot's first-ever question to any WhatsApp number — "which city are you
in?" — before name, before the menu, before anything else (founder's call,
2026-12-17): every lead gets a city label the CRM inbox can filter/show, and
an agent can edit it by hand. Picking a real city carries straight on to
booking; "My City Isn't Listed" asks the city, saves it as a coverage lead, and says
we're coming soon with a button to pick another city.
"""
import pytest

from app.services.whatsapp_bot_service import WhatsAppBotService
from app.services.whatsapp_crm_service import WhatsAppCrmService

from tests.test_whatsapp_bot import _register_wa_cleanup, last_out, rig, wa_payload  # noqa: F401  (rig is a fixture)

pytestmark = pytest.mark.asyncio

WA, PHONE = "918887773001", "8887773001"


@pytest.fixture
async def convo(rig, db, cleanup):  # noqa: ANN001
    _register_wa_cleanup(cleanup, WA, PHONE)
    cleanup.append(("coverage_leads", {"phone": PHONE}))
    yield rig


async def test_city_is_the_very_first_question(convo, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))
    out = await last_out(db, PHONE)
    assert "Which city are you in" in out["message"] and "city:Indore" in [r["id"] for r in out["options"]]
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["city_asked"] is True
    assert await db.users.count_documents({"phone": PHONE}) == 0  # no account yet — name comes after the city


async def test_picking_a_city_tags_it_and_carries_on_to_the_name(convo, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))
    await bot.handle_webhook(wa_payload(WA, reply="city:Indore"))
    convo_doc = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo_doc["city"] == "Indore"
    out = await last_out(db, PHONE)
    assert "your name" in out["message"].lower() and convo_doc["state"] == "collect_name"

    # Supplying the name now creates the account and shows the menu, exactly
    # as it always has — the city step changed nothing downstream.
    await bot.handle_webhook(wa_payload(WA, text="Lead Tester"))
    user = await db.users.find_one({"phone": PHONE})
    assert user is not None
    db_cleanup = [("users", {"_id": user["_id"]}), ("vehicles", {"owner_id": str(user["_id"])}),
                  ("addresses", {"owner_id": str(user["_id"])}), ("notifications", {"user_id": str(user["_id"])})]
    for coll, flt in db_cleanup:
        await db[coll].delete_many(flt)


async def test_an_existing_number_is_linked_before_the_city_answer_so_nothing_else_breaks(convo, db, cleanup):
    """A phone that already has an account (booked on the website, never
    messaged WhatsApp before) must be linked to the conversation on this
    very first turn — otherwise its NEXT message (e.g. a bare word) would
    see no customer_id yet."""
    from app.services.auth_service import AuthService

    customer = await AuthService(db).ensure_customer_by_phone(PHONE, "Already A Customer")
    cleanup.append(("users", {"_id": customer["_id"]}))
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi"))
    convo_doc = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo_doc.get("customer_id"), "an existing account must be linked even though only the city was asked"


async def test_other_asks_the_city_then_saves_a_lead_and_says_coming_soon(convo, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))
    await bot.handle_webhook(wa_payload(WA, reply="city:other"))
    out = await last_out(db, PHONE)
    assert "Which city are you in" in out["message"]
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["state"] == "await_lead_city"

    await bot.handle_webhook(wa_payload(WA, text="  jabalpur 😀 "))
    out = await last_out(db, PHONE)
    assert "Jabalpur" in out["message"] and "coming soon" in out["message"]
    assert out["options"] == [{"id": "city:change", "title": "Choose Another City"}]
    convo_doc = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo_doc["lead_city"] == "Jabalpur" and convo_doc.get("city") is None and convo_doc["state"] == "await_lead_city"
    lead = await db.coverage_leads.find_one({"phone": PHONE})
    assert lead["city_area"] == "Jabalpur" and lead["service_interest"] == "Asked on WhatsApp" and lead["seen_at"] is None
    assert lead["name"]

    # Changing their mind re-opens the list, and a real pick still works.
    await bot.handle_webhook(wa_payload(WA, reply="city:change"))
    out = await last_out(db, PHONE)
    assert "city:Indore" in [r["id"] for r in out["options"]]
    await bot.handle_webhook(wa_payload(WA, reply="city:Indore"))
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["city"] == "Indore"


async def test_typing_a_served_city_carries_on_instead_of_saving_a_lead(convo, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi"))
    await bot.handle_webhook(wa_payload(WA, reply="city:other"))
    await bot.handle_webhook(wa_payload(WA, text="indoer"))  # a typo of Indore
    convo_doc = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo_doc["city"] == "Indore" and convo_doc["state"] == "collect_name"
    assert await db.coverage_leads.count_documents({"phone": PHONE}) == 0


async def test_the_same_unserved_city_twice_is_one_lead(convo, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi"))
    for _ in range(2):
        await bot.handle_webhook(wa_payload(WA, reply="city:other"))
        await bot.handle_webhook(wa_payload(WA, text="Jabalpur"))
    assert await db.coverage_leads.count_documents({"phone": PHONE}) == 1
    assert (await db.coverage_leads.find_one({"phone": PHONE}))["requests_count"] == 1


async def _list_ids(db):
    out = await last_out(db, PHONE)
    return out, [r["id"] for r in (out.get("options") or [])]


async def test_garbage_greeting_or_service_word_always_gets_the_city_list_again(convo, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi"))
    await bot.handle_webhook(wa_payload(WA, reply="city:other"))
    for junk in ("😀😀", "???", "hello", "wash", "I want a car wash", "what are your prices?", "452001", "menu"):
        await bot.handle_webhook(wa_payload(WA, text=junk))
        out, ids = await _list_ids(db)
        assert "Which city" in out["message"] and "city:Indore" in ids, junk
        convo_doc = await db.whatsapp_conversations.find_one({"wa_id": WA})
        assert convo_doc["state"] == "await_lead_city" and convo_doc.get("city") is None, junk
    assert await db.coverage_leads.count_documents({"phone": PHONE}) == 0


async def test_typing_after_the_coming_soon_message_never_starts_booking(convo, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))
    await bot.handle_webhook(wa_payload(WA, reply="city:other"))
    await bot.handle_webhook(wa_payload(WA, text="Jabalpur"))
    assert (await last_out(db, PHONE))["options"] == [{"id": "city:change", "title": "Choose Another City"}]

    # A different unlisted city, typed: the same template again, one lead per phone (latest city).
    await bot.handle_webhook(wa_payload(WA, text="Nagpur"))
    out = await last_out(db, PHONE)
    assert "Nagpur" in out["message"] and "coming soon" in out["message"]
    assert out["options"] == [{"id": "city:change", "title": "Choose Another City"}]
    assert await db.coverage_leads.count_documents({"phone": PHONE}) == 1
    assert (await db.coverage_leads.find_one({"phone": PHONE}))["city_area"] == "Nagpur"

    # The same city typed again: the template again, no second lead or count bump.
    before = (await db.coverage_leads.find_one({"phone": PHONE}))["requests_count"]
    await bot.handle_webhook(wa_payload(WA, text="nagpur"))
    assert "coming soon" in (await last_out(db, PHONE))["message"]
    assert (await db.coverage_leads.find_one({"phone": PHONE}))["requests_count"] == before
    assert await db.coverage_leads.count_documents({"phone": PHONE}) == 1

    # A greeting / service word is not a city: back to the list, never the menu or booking.
    for junk in ("hi", "book a wash"):
        await bot.handle_webhook(wa_payload(WA, text=junk))
        out, ids = await _list_ids(db)
        assert "Which city" in out["message"] and "city:Indore" in ids
        assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["state"] == "await_lead_city"


async def test_typing_a_served_city_after_the_coming_soon_message_continues(convo, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))
    await bot.handle_webhook(wa_payload(WA, reply="city:other"))
    await bot.handle_webhook(wa_payload(WA, text="Jabalpur"))
    await bot.handle_webhook(wa_payload(WA, text="in Indore city please"))
    convo_doc = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo_doc["city"] == "Indore" and convo_doc["state"] == "collect_name" and convo_doc["city_pending"] is False


async def test_typing_instead_of_tapping_the_first_list_is_read_as_the_city(convo, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))  # the list goes out; the user types instead of tapping
    await bot.handle_webhook(wa_payload(WA, text="wash"))
    out, ids = await _list_ids(db)
    assert "Which city" in out["message"] and "city:Indore" in ids  # not the booking flow
    await bot.handle_webhook(wa_payload(WA, text="Indore 452001"))
    convo_doc = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo_doc["city"] == "Indore" and convo_doc["state"] == "collect_name"


async def test_global_words_still_work_at_the_city_step_and_tapped_flows_are_unchanged(convo, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi"))
    await bot.handle_webhook(wa_payload(WA, reply="city:other"))
    await bot.handle_webhook(wa_payload(WA, text="cancel"))  # the global escape still answers
    assert "nothing" in (await last_out(db, PHONE))["message"].lower()
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["state"] is None
    await bot.handle_webhook(wa_payload(WA, text="hi"))  # still no city: the list, not the menu
    out, ids = await _list_ids(db)
    assert "city:Indore" in ids
    await bot.handle_webhook(wa_payload(WA, reply="city:Indore"))  # a tap works exactly as before
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["city"] == "Indore"


async def test_booking_time_picker_reads_typed_text_as_a_city_too(convo, db, cleanup):
    from bson import ObjectId
    from tests.factories import make_service_center

    other = await make_service_center(db, pincode="452392")
    await db.service_centers.update_one({"_id": ObjectId(other)}, {"$set": {"location.city": "Ztbhopal2"}})
    cleanup.append(("service_centers", {"_id": ObjectId(other)}))
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))
    await bot.handle_webhook(wa_payload(WA, reply="city:Indore"))
    await bot.handle_webhook(wa_payload(WA, text="Lead Tester"))
    user = await db.users.find_one({"phone": PHONE})
    for coll, flt in (("users", {"_id": user["_id"]}), ("vehicles", {"owner_id": str(user["_id"])}),
                      ("addresses", {"owner_id": str(user["_id"])}), ("notifications", {"user_id": str(user["_id"])})):
        cleanup.append((coll, flt))
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))  # the city was already answered at first contact: never asked again
    assert "Which city" not in (await last_out(db, PHONE))["message"]
    await bot.handle_webhook(wa_payload(WA, reply="bk:city"))  # the customer changing it on purpose re-opens the picker
    assert "Which city" in (await last_out(db, PHONE))["message"]
    await bot.handle_webhook(wa_payload(WA, reply="city:other"))
    await bot.handle_webhook(wa_payload(WA, text="Jabalpur"))
    out = await last_out(db, PHONE)
    assert "coming soon" in out["message"] and out["options"] == [{"id": "city:change", "title": "Choose Another City"}]
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["state"] == "await_city"
    await bot.handle_webhook(wa_payload(WA, text="book a wash"))  # not a city: the city list, never the vehicle-type step
    out, ids = await _list_ids(db)
    assert "Which city" in out["message"] and "city:Ztbhopal2" in ids
    await bot.handle_webhook(wa_payload(WA, text="ztbhopal2"))  # a served city, typed
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["state"] == "q_type"


async def test_the_booking_time_city_picker_still_works_once_city_is_already_tagged(convo, db, cleanup):
    """A city answered at first contact is used for booking without a second question; the customer
    can still change it (the row on the vehicle list), and the new choice sticks."""
    from bson import ObjectId
    from tests.factories import make_service_center

    other = await make_service_center(db, pincode="452392")
    await db.service_centers.update_one({"_id": ObjectId(other)}, {"$set": {"location.city": "Ztbhopal2"}})
    cleanup.append(("service_centers", {"_id": ObjectId(other)}))

    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))
    await bot.handle_webhook(wa_payload(WA, reply="city:Indore"))  # the lead tag, answered once
    await bot.handle_webhook(wa_payload(WA, text="Lead Tester"))  # creates the account
    user = await db.users.find_one({"phone": PHONE})
    cleanup.append(("users", {"_id": user["_id"]}))
    cleanup.append(("vehicles", {"owner_id": str(user["_id"])}))
    cleanup.append(("addresses", {"owner_id": str(user["_id"])}))
    cleanup.append(("notifications", {"user_id": str(user["_id"])}))

    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))  # two cities are served, but Indore was already chosen
    out = await last_out(db, PHONE)
    ids = [r["id"] for r in out["options"]]
    assert "Which city" not in out["message"] and "Booking for Indore" in out["message"]
    assert "bk:city" in ids and any(i.startswith("vt:") for i in ids)
    assert (await db.whatsapp_conversations.find_one({"wa_id": WA}))["state"] == "q_type"

    await bot.handle_webhook(wa_payload(WA, reply="bk:city"))
    out = await last_out(db, PHONE)
    assert "Which city" in out["message"] and "city:Ztbhopal2" in [r["id"] for r in out["options"]]
    await bot.handle_webhook(wa_payload(WA, reply="city:Ztbhopal2"))
    convo_doc = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo_doc["state"] == "q_type" and convo_doc["city"] == "Ztbhopal2"  # the picker resumed the booking and the tag follows
    assert "Booking for Ztbhopal2" in (await last_out(db, PHONE))["message"]
    assert (await db.users.find_one({"phone": PHONE}))["preferred_city"] == "Ztbhopal2"


async def test_crm_set_city_normalises_to_the_served_spelling_and_filters(convo, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi"))
    crm = WhatsAppCrmService(db)
    out = await crm.set_city(WA, "indore")  # typed loosely, matched to the real spelling
    assert out["city"] == "Indore"
    rows = await crm.list_conversations(city="Indore")
    assert any(r["wa_id"] == WA for r in rows)
    assert not await crm.list_conversations(city="Nowhere City")

    cleared = await crm.set_city(WA, "")
    assert cleared["city"] is None
    assert not any(r["wa_id"] == WA for r in await crm.list_conversations(city="Indore"))
    row = next(r for r in await crm.list_conversations() if r["wa_id"] == WA)
    assert row["city"] is None
