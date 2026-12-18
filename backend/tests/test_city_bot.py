"""The WhatsApp bot asks the city first once washes are offered in more than one, and prices the chat by it."""
import pytest
from bson import ObjectId

from app.services.whatsapp_bot_service import WhatsAppBotService
from tests.factories import make_service_center
from tests.test_whatsapp_bot import _register_wa_cleanup, last_out, rig, skip_city_ask, wa_payload  # noqa: F401  (rig is a fixture)

pytestmark = pytest.mark.asyncio

WA, PHONE = "918887770331", "8887770331"


@pytest.fixture
async def two_cities(rig, db, cleanup):
    """A second served city, and a price of its own there for the wash."""
    other = await make_service_center(db, pincode="452391")
    await db.service_centers.update_one({"_id": ObjectId(other)}, {"$set": {"location.city": "Ztbhopal"}})
    cleanup.append(("service_centers", {"_id": ObjectId(other)}))
    before = await db.services.find_one({"_id": ObjectId(rig["foam"])})
    await db.services.update_one({"_id": before["_id"]}, {"$set": {"city_pricing": {"ztbhopal": {"available": True, "price": 777.0}}}})
    _register_wa_cleanup(cleanup, WA, PHONE)
    cleanup.append(("coverage_leads", {"phone": PHONE}))
    yield rig
    await db.services.update_one({"_id": before["_id"]}, {"$unset": {"city_pricing": ""}})


async def _customer(bot, db, cleanup):
    await skip_city_ask(db, WA)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Meena Jain"))
    await bot.handle_webhook(wa_payload(WA, text="Meena Jain"))
    user = await db.users.find_one({"phone": PHONE})
    cleanup.append(("users", {"_id": user["_id"]}))
    cleanup.append(("notifications", {"user_id": str(user["_id"])}))
    return user


async def test_city_is_asked_first_and_prices_follow_it(two_cities, db, cleanup):
    rig, bot = two_cities, WhatsAppBotService(db)
    await _customer(bot, db, cleanup)
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    out = await last_out(db, PHONE)
    ids = [r["id"] for r in out["options"]]
    assert "Which city" in out["message"] and "city:Ztbhopal" in ids and ids[-1] == "city:other"

    await bot.handle_webhook(wa_payload(WA, reply="city:Ztbhopal"))
    assert any(r["id"] == f"vt:{rig['hatchback']}" for r in (await last_out(db, PHONE))["options"])
    assert (await db.users.find_one({"phone": PHONE}))["preferred_city"] == "Ztbhopal"

    await bot.handle_webhook(wa_payload(WA, reply=f"vt:{rig['hatchback']}"))
    rows = (await last_out(db, PHONE))["options"]
    wash = next(r for r in rows if r["id"] == f"svc:{rig['foam']}")
    assert "777" in wash["description"]


async def test_an_unlisted_city_is_noted_and_told_we_are_coming(two_cities, db, cleanup):
    bot = WhatsAppBotService(db)
    await _customer(bot, db, cleanup)
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    await bot.handle_webhook(wa_payload(WA, reply="city:other"))
    assert "city name" in (await last_out(db, PHONE))["message"]
    await bot.handle_webhook(wa_payload(WA, text="nashik"))
    assert "coming to your city soon" in (await last_out(db, PHONE))["message"]
    lead = await db.coverage_leads.find_one({"phone": PHONE})
    assert lead["city_area"] == "Nashik" and lead["name"] == "Meena Jain"
