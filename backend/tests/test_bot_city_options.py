"""The bot's city pickers list EVERY city customers can pick (founder, 2026-12-20).

A center that covers many cities must never show "two options": all covered names appear in every picker, a long list is
paged behind a "More Cities" row (WhatsApp lists hold 10 rows), a combined legacy tag is asked ONCE between just the cities
it names (or adopted silently when it names one), and a city typed by its center's own name still counts as served.
Local Mongo only; names are unique ("Zz…") so other suites' centers never collide.
"""
import pytest
from bson import ObjectId

from app.services.city_pricing import public_cities
from app.services.whatsapp_bot_service import WhatsAppBotService
from tests.factories import make_service_center
from tests.test_bot_multi_city import _center, _register_wa_cleanup, rig, wa_payload  # noqa: F401  (rig is a fixture)
from tests.test_whatsapp_bot import last_out, skip_city_ask  # noqa: F401

pytestmark = pytest.mark.asyncio

WA, PHONE = "918887770552", "8887770552"
MANY = [f"Zzc{n:02d}" for n in range(1, 13)]  # 12 covered cities: more than one WhatsApp list page


@pytest.fixture
async def ncr(rig, db, cleanup):
    """The production shape: a center whose management name is a real city ("Zzmgmt") with several covered cities, plus
    the rig's own center."""
    default = await db.service_centers.find_one({"is_active": True, "is_deleted": {"$ne": True}}, sort=[("_id", 1)])
    cid = await _center(db, cleanup, default, "Zzmgmt", (27.3, 79.1), ["Zzaa", "Zzbb", "Zzcc", "Zzdd", "Zzee"])
    _register_wa_cleanup(cleanup, WA, PHONE)
    return {**rig, "ncr": cid}


async def _customer(bot, db, cleanup, city: str | None):
    await skip_city_ask(db, WA)
    if city:
        await db.whatsapp_conversations.update_one({"wa_id": WA}, {"$set": {"city": city}})
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Meena Jain"))
    await bot.handle_webhook(wa_payload(WA, text="Meena Jain"))
    user = await db.users.find_one({"phone": PHONE})
    cid = str(user["_id"])
    for coll, flt in (("users", {"_id": user["_id"]}), ("notifications", {"user_id": cid}), ("addresses", {"owner_id": cid}),
                      ("bookings", {"customer_id": cid}), ("vehicles", {"owner_id": cid})):
        cleanup.append((coll, flt))
    return user


async def _texts(db, limit=14):
    rows = await db.whatsapp_outbox.find({"phone": PHONE}).sort("_id", -1).limit(limit).to_list(limit)
    return [r.get("message") or "" for r in rows]


def _ids(out) -> list[str]:
    return [r["id"] for r in (out.get("options") or [])]


async def _walk_pages(bot, db, first_out) -> set[str]:
    """Open every page of the list the customer is shown; the union of the city rows."""
    seen, out, guard = set(), first_out, 0
    while out and guard < 10:
        guard += 1
        ids = _ids(out)
        seen |= {i for i in ids if i.startswith("city:") and i not in ("city:other",) and not i.startswith("city:more:")}
        more = next((i for i in ids if i.startswith("city:more:")), None)
        if not more:
            break
        assert len(ids) <= 10  # a WhatsApp list never exceeds 10 rows
        await bot.handle_webhook(wa_payload(WA, reply=more))
        out = await last_out(db, PHONE)
    return seen


async def test_the_first_list_shows_every_covered_city(ncr, db):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))
    out = await last_out(db, PHONE)
    shown = await _walk_pages(bot, db, out)
    assert shown == {f"city:{c}" for c in await public_cities(db)}
    assert {"city:Zzaa", "city:Zzbb", "city:Zzcc", "city:Zzdd", "city:Zzee"} <= shown
    assert "city:Zzmgmt" not in shown  # the center lists covered cities and left its own name out


async def test_a_long_city_list_is_paged_and_loses_nothing(db, rig, cleanup):
    default = await db.service_centers.find_one({"is_active": True, "is_deleted": {"$ne": True}}, sort=[("_id", 1)])
    await _center(db, cleanup, default, "Zzbig", (27.4, 79.2), MANY)
    _register_wa_cleanup(cleanup, WA, PHONE)
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))
    first = await last_out(db, PHONE)
    ids = _ids(first)
    assert len(ids) == 10 and ids[-1] == "city:other" and ids[-2].startswith("city:more:")  # 8 cities + More + Not Listed
    assert all(len(r["title"]) <= 24 for r in first["options"])
    shown = await _walk_pages(bot, db, first)
    assert shown == {f"city:{c}" for c in await public_cities(db)}  # every name reachable
    assert {f"city:{c}" for c in MANY} <= shown


async def test_change_city_and_the_booking_time_picker_show_all_cities_too(ncr, db, cleanup):
    bot = WhatsAppBotService(db)
    await _customer(bot, db, cleanup, "Zzaa")
    await bot.handle_webhook(wa_payload(WA, text="change city"))
    out = await last_out(db, PHONE)
    shown = await _walk_pages(bot, db, out)
    assert {"city:Zzaa", "city:Zzbb", "city:Zzcc", "city:Zzdd", "city:Zzee"} <= shown
    await bot.handle_webhook(wa_payload(WA, text="which cities do you serve"))
    texts = await _texts(db, 3)
    assert any("Zzaa" in t and "Zzee" in t for t in texts)  # the answer names them all


async def test_an_old_combined_tag_naming_two_cities_is_asked_once_between_just_those(ncr, db, cleanup):
    bot = WhatsAppBotService(db)
    await _customer(bot, db, cleanup, "Zzaa/Zzbb")
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    out = await last_out(db, PHONE)
    assert _ids(out) == ["city:Zzaa", "city:Zzbb"]  # not the whole list
    await bot.handle_webhook(wa_payload(WA, reply="city:Zzbb"))
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert convo["city"] == "Zzbb"  # the answer replaces the old tag; never asked again
    await bot.handle_webhook(wa_payload(WA, text="change city"))
    assert len(_ids(await last_out(db, PHONE))) > 2  # an explicit change still gets the full list


async def test_an_old_combined_tag_naming_one_pickable_city_is_adopted_silently(ncr, db, cleanup):
    bot = WhatsAppBotService(db)
    await _customer(bot, db, cleanup, "Zzaa/Zzunserved")
    await bot.handle_webhook(wa_payload(WA, reply="menu:book"))
    out = await last_out(db, PHONE)
    ids = _ids(out)
    assert not any(i.startswith("city:") for i in ids)  # straight to the vehicle type: no city question
    assert any(i.startswith("vt:") for i in ids)


async def test_a_city_typed_by_its_centers_own_name_is_still_served(ncr, db, cleanup):
    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(WA, text="hi", name="Lead Tester"))
    await bot.handle_webhook(wa_payload(WA, text="Zzmgmt"))
    assert await db.coverage_leads.find_one({"phone": PHONE}) is None  # not a "coming soon" lead
    convo = await db.whatsapp_conversations.find_one({"wa_id": WA})
    assert (convo or {}).get("city") == "Zzmgmt"
