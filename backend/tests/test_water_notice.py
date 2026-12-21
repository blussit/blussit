"""The "water and electricity needed at your location" notice (founder, 2026-12-20).

Before the customer confirms (the bot's summary) and in the last message after (the bot's "Booking confirmed" / the prepaid
payment message) — and NOT for a waterless-only visit, which needs neither. One rule (`app/utils/water_notice.py`):
the notice is left out only when the visit has a wash and every wash is `is_waterless`; add-ons never decide it; unsure
always shows it. Names/phones are the bot suite's own. Local Mongo only.
"""
import pytest
from bson import ObjectId

from app.services.whatsapp_bot_service import WhatsAppBotService
from app.utils.water_notice import AFTER_CONFIRM, BEFORE_CONFIRM, KEEP_READY, services_need_water_power, visit_needs_water_power
from tests.test_bot_multi_city import WA, _customer, _pin, _texts, _to_when, NCR_PIN, world  # noqa: F401  (world is a fixture)
from tests.test_whatsapp_bot import rig, wa_payload  # noqa: F401  (rig is a fixture)

pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------- the rule

def test_the_rule_is_data_driven_and_unsure_shows_the_notice():
    wash, waterless = {"is_waterless": False}, {"is_waterless": True}
    addon = {"is_addon": True}
    assert services_need_water_power([wash]) is True
    assert services_need_water_power([waterless]) is False
    assert services_need_water_power([waterless, addon]) is False  # add-ons never decide it
    assert services_need_water_power([wash, waterless]) is True  # one water-based wash is enough
    assert services_need_water_power([addon]) is True and services_need_water_power([]) is True  # unsure → show
    assert services_need_water_power([None, waterless]) is False


async def test_the_rule_reads_the_services_from_the_database(db, cleanup):
    ids = {}
    for key, doc in (("wet", {"is_waterless": False}), ("dry", {"is_waterless": True}), ("addon", {"is_addon": True, "is_waterless": False})):
        row = await db.services.insert_one({"name": f"Zzwater {key}", "is_active": True, **doc})
        ids[key] = str(row.inserted_id)
        cleanup.append(("services", {"_id": row.inserted_id}))
    assert await visit_needs_water_power(db, [ids["wet"]]) is True
    assert await visit_needs_water_power(db, [ids["dry"]]) is False
    assert await visit_needs_water_power(db, [ids["dry"], ids["addon"]]) is False
    assert await visit_needs_water_power(db, [ids["dry"], str(ObjectId())]) is True  # a service we can't see: show it
    assert await visit_needs_water_power(db, []) is True


# ---------------------------------------------------------------- the bot

async def _confirm_flow(world, db, cleanup, *, waterless: bool):
    await db.services.update_one({"_id": ObjectId(world["foam"])}, {"$set": {"is_waterless": waterless}})
    bot = WhatsAppBotService(db)
    await _customer(bot, db, cleanup, "Zznoida")
    await _to_when(bot, db, world)
    await bot.handle_webhook(_pin(NCR_PIN, name="Sector 5", address="Zznoida"))
    before = (await _texts(db))[0]  # the summary just sent (newest first)
    await bot.handle_webhook(wa_payload(WA, reply="confirm:yes"))
    after = await _texts(db, 6)
    return before, after


async def test_the_bot_warns_before_confirming_and_again_in_the_last_message(world, db, cleanup):
    try:
        before, after = await _confirm_flow(world, db, cleanup, waterless=False)
        assert "Confirm your booking" in before and BEFORE_CONFIRM in before
        final = next(t for t in after if "🎉 Booking confirmed" in t)
        assert AFTER_CONFIRM in final
        assert final.index("Our captain's details") < final.index(AFTER_CONFIRM)  # it is the last thing said
    finally:
        await db.services.update_one({"_id": ObjectId(world["foam"])}, {"$unset": {"is_waterless": ""}})


async def test_the_bot_says_nothing_about_water_for_a_waterless_only_visit(world, db, cleanup):
    try:
        before, after = await _confirm_flow(world, db, cleanup, waterless=True)
        assert "Confirm your booking" in before and "Water" not in before and "💧" not in before
        final = next(t for t in after if "🎉 Booking confirmed" in t)
        assert "water" not in final.lower() and "💧" not in final
    finally:
        await db.services.update_one({"_id": ObjectId(world["foam"])}, {"$unset": {"is_waterless": ""}})


# ---------------------------------------------------------------- the generic fallback text

def test_the_shared_wording_carries_the_warning_and_both_emoji():
    assert "water" in KEEP_READY.lower() and "💧" in KEEP_READY and "⚡" in KEEP_READY and "⚠️" in KEEP_READY
    assert "💧" in BEFORE_CONFIRM and "⚡" in BEFORE_CONFIRM and "💧" in AFTER_CONFIRM and "⚡" in AFTER_CONFIRM


# ---------------------------------------------------------------- the thank-you ticket

async def test_the_thank_you_ticket_says_whether_water_and_power_are_needed(db, cleanup):
    from app.controllers.booking_controller import BookingController
    from app.services.purchase_confirmation_service import PurchaseConfirmationService

    wet = (await db.services.insert_one({"name": "Zzwater ticket wet", "is_active": True})).inserted_id
    dry = (await db.services.insert_one({"name": "Zzwater ticket dry", "is_active": True, "is_waterless": True})).inserted_id
    cleanup.append(("services", {"_id": {"$in": [wet, dry]}}))
    controller = BookingController(db)
    for service_id, expected in ((wet, True), (dry, False)):
        booking = await db.bookings.insert_one({"booking_number": f"BKZZ-W{expected:d}", "service_ids": [str(service_id)], "customer_id": "zzwater", "is_deleted": False})
        cleanup.append(("bookings", {"_id": booking.inserted_id}))
        token = await controller._issue_ticket(str(booking.inserted_id), "zzwater", {"booking_number": f"BKZZ-W{expected:d}"})
        cleanup.append(("purchase_confirmations", {"token": token}))
        ticket = await PurchaseConfirmationService(db).redeem(token)
        assert ticket["payload"]["needs_water_power"] is expected and ticket["payload"]["booking_number"] == f"BKZZ-W{expected:d}"
