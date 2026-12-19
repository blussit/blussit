"""
WhatsApp booking bot — end-to-end conversation tests driven through the
exact same webhook payload shapes Meta delivers, all against the log
WhatsApp provider (forced by conftest) whose whatsapp_outbox records let
us assert precisely what the customer was shown.

The centralization guarantees these tests pin down:
  - a WhatsApp booking is a NORMAL booking (source tag aside): it reserves
    the same slot capacity counter web bookings use, and notifies the
    center's manager through the same path;
  - the slots offered in chat are BookingService.available_slots output —
    so an admin closing a slot is reflected in the very next chat message;
  - Meta webhook redeliveries (same wamid) never double-process — a
    retried "Confirm" tap can't create a second booking;
  - a WhatsApp number maps to exactly one customer account: existing
    accounts are linked (and become phone_verified — WhatsApp is proof of
    phone ownership), new numbers get an account auto-created.
"""
import itertools
from datetime import timedelta

import uuid

import pytest
from bson import ObjectId

from app.schemas.booking_schema import BookingCreateRequest
from app.services.booking_service import BookingService
from app.services.whatsapp_bot_service import WhatsAppBotService
from app.utils.timezone import now_ist

from tests.factories import (
    get_star_wash_service_id,
    get_hatchback_type_id,
    make_customer_with_vehicle,
    make_manager,
    make_service_center,
)

_wamid = itertools.count(1)


_RUN_TOKEN = uuid.uuid4().hex[:6]


def wa_payload(wa_id: str, *, text=None, reply=None, location=None, name="WA Tester", wamid=None):
    if text is not None:
        msg = {"type": "text", "text": {"body": text}}
    elif reply is not None:
        msg = {"type": "interactive", "interactive": {"list_reply": {"id": reply, "title": "x"}}}
    elif location is not None:
        msg = {"type": "location", "location": {"latitude": location[0], "longitude": location[1]}}
    else:  # unsupported type (e.g. an image)
        msg = {"type": "image", "image": {"id": "media"}}
    msg["from"] = wa_id
    # Unique PER RUN, not just per call: the bot correctly drops a webhook
    # whose message id it has already seen, so a plain counter restarting at
    # 1 each run collides with rows an earlier (or interrupted) run left in
    # the test DB and the message is silently ignored — which shows up as a
    # baffling "no inbox row" failure in whichever test drew the low number.
    msg["id"] = wamid or f"wamid.TEST{_RUN_TOKEN}{next(_wamid):08d}"
    return {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "entry-id",
            "changes": [{
                "field": "messages",
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"phone_number_id": "test"},
                    "contacts": [{"wa_id": wa_id, "profile": {"name": name}}],
                    "messages": [msg],
                },
            }],
        }],
    }


async def last_out(db, phone: str) -> dict:
    return await db.whatsapp_outbox.find_one({"phone": phone}, sort=[("_id", -1)])


async def skip_city_ask(db, wa_id: str) -> None:
    """These tests exercise booking/payment/CRM behaviour, not the bot's
    first-ever "which city" question (that has its own test) — seed
    city_asked so a test's first "hi" behaves exactly as it did before
    that gate existed."""
    await db.whatsapp_conversations.update_one({"wa_id": wa_id}, {"$set": {"city_asked": True}}, upsert=True)


# Where these suites' customers drop their WhatsApp pin, and the pincode
# their factory-made saved addresses carry (factories.make_address default).
BOT_PIN = (22.701, 75.801)
BOT_PINCODE = "452099"


async def park_competing_centers(db, center_id: str) -> list:
    """Other suites can leave active centers behind on the factory defaults
    (pin 22.7/75.8, pincode 452099). Either kind would win this suite's
    nearest-center / pincode lookups by insertion order, so for the length
    of one test they are switched off — and switched back on by
    unpark_centers. Only centers that would actually compete are touched:
    ones covering BOT_PIN or serving BOT_PINCODE."""
    from app.utils.geo import haversine_km

    parked = []
    async for c in db.service_centers.find({"is_active": True, "is_deleted": {"$ne": True}, "_id": {"$ne": ObjectId(center_id)}}):
        loc = c.get("location") or {}
        covers_pin = loc.get("latitude") is not None and loc.get("longitude") is not None and (
            haversine_km(BOT_PIN[0], BOT_PIN[1], loc["latitude"], loc["longitude"]) <= loc.get("radius_km", 6.0)
        )
        if covers_pin or BOT_PINCODE in (loc.get("service_pincodes") or []):
            parked.append(c["_id"])
    if parked:
        await db.service_centers.update_many({"_id": {"$in": parked}}, {"$set": {"is_active": False}})
    return parked


async def unpark_centers(db, parked: list) -> None:
    if parked:
        await db.service_centers.update_many({"_id": {"$in": parked}}, {"$set": {"is_active": True}})


async def make_default_hours_center(db) -> str:
    """A brand-new chat has no address yet, so the bot's day/time list is
    the default (oldest active) center's grid until the pin resolves the
    real center. Giving the test center the same hours keeps a slot picked
    from that list valid here — the seed's hours are data, not a constant
    this suite may assume.

    The center sits exactly on BOT_PIN, so the pin resolves to it and not
    to a center another suite left behind nearby (the shared factory
    default, 22.7/75.8, is 0.15 km away — a tie with leftovers there was
    broken by insertion order, so the bot tests failed after other suites)."""
    default = await db.service_centers.find_one({"is_active": True, "is_deleted": {"$ne": True}}, sort=[("_id", 1)])
    return await make_service_center(
        db,
        working_hours_start=default.get("working_hours_start", "08:00"),
        working_hours_end=default.get("working_hours_end", "20:00"),
        slot_duration_minutes=default.get("slot_duration_minutes") or 180,
        default_slot_capacity=5,
        latitude=BOT_PIN[0],
        longitude=BOT_PIN[1],
    )


@pytest.fixture
async def rig(db, cleanup):
    hatchback = await get_hatchback_type_id(db)
    foam = await get_star_wash_service_id(db)
    center_id = await make_default_hours_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center_id)}))
    manager_id = await make_manager(db, center_id)
    cleanup.append(("users", {"_id": ObjectId(manager_id)}))
    # Link the manager so create_booking's "notify the center manager"
    # branch fires — that's the "visible to the manager" guarantee.
    await db.service_centers.update_one({"_id": ObjectId(center_id)}, {"$set": {"manager_id": manager_id}})
    cleanup.append(("notifications", {"user_id": manager_id}))
    cleanup.append(("slot_capacity", {"service_center_id": center_id}))
    cleanup.append(("daily_capacity", {"service_center_id": center_id}))
    cleanup.append(("whatsapp_message_dedup", {"wamid": {"$regex": "^wamid.TEST"}}))
    parked = await park_competing_centers(db, center_id)
    yield {"db": db, "center_id": center_id, "manager_id": manager_id, "hatchback": hatchback, "foam": foam}
    await unpark_centers(db, parked)


def _register_wa_cleanup(cleanup, wa_id: str, phone: str):
    cleanup.append(("whatsapp_conversations", {"wa_id": wa_id}))
    cleanup.append(("whatsapp_outbox", {"phone": phone}))


@pytest.mark.asyncio
async def test_full_booking_flow_from_a_brand_new_whatsapp_number(rig, db, cleanup):
    bot = WhatsAppBotService(db)
    wa_id, phone = "918887770001", "8887770001"
    _register_wa_cleanup(cleanup, wa_id, phone)
    await skip_city_ask(db, wa_id)

    # 1. First contact — a brand-new number is asked for their name before
    # anything else (never silently taken from the WhatsApp profile, which
    # can be a nickname/emoji/company name); no account exists yet.
    await bot.handle_webhook(wa_payload(wa_id, text="hi", name="Ravi Kumar"))
    assert await db.users.find_one({"phone": phone}) is None
    out = await last_out(db, phone)
    assert "name" in out["message"].lower()

    # 2. Supplying the name creates the account and only THEN shows the menu.
    await bot.handle_webhook(wa_payload(wa_id, text="Ravi Kumar"))
    user = await db.users.find_one({"phone": phone})
    assert user is not None
    cleanup.append(("users", {"_id": user["_id"]}))
    cleanup.append(("vehicles", {"owner_id": str(user["_id"])}))
    cleanup.append(("addresses", {"owner_id": str(user["_id"])}))
    cleanup.append(("bookings", {"customer_id": str(user["_id"])}))
    cleanup.append(("notifications", {"user_id": str(user["_id"])}))
    cleanup.append(("purchase_confirmations", {"customer_id": str(user["_id"])}))
    assert user["full_name"] == "Ravi Kumar"
    assert user["phone_verified"] is True  # WhatsApp IS the phone proof
    assert not user.get("must_change_password")  # customers log in by OTP — no password gate
    out = await last_out(db, phone)
    assert out["interactive_kind"] == "buttons"
    assert {b["id"] for b in out["options"]} == {"menu:book", "menu:bookings"}  # no history → no "Book again"

    # 2. Book → vehicle-type list (no plates, no saved-vehicle picker).
    await bot.handle_webhook(wa_payload(wa_id, reply="menu:book"))
    out = await last_out(db, phone)
    assert out["interactive_kind"] == "list"
    assert any(r["id"] == f"vt:{rig['hatchback']}" for r in out["options"])

    # 3. Type → service list. No quantity question and no long
    # descriptions in WhatsApp; the row shows the service name + price.
    await bot.handle_webhook(wa_payload(wa_id, reply=f"vt:{rig['hatchback']}"))
    out = await last_out(db, phone)
    assert out["interactive_kind"] == "list"
    assert any(r["id"] == f"svc:{rig['foam']}" for r in out["options"])
    assert all("includes" not in (r.get("description") or "").lower() for r in out["options"])

    # 4. Pick service → day/time in one list.
    await bot.handle_webhook(wa_payload(wa_id, reply=f"svc:{rig['foam']}"))
    out = await last_out(db, phone)
    assert out["interactive_kind"] == "list"

    # 5. Day AND time in one list — exactly the availability the website
    # would show for that center/date (tomorrow always fits in the 10 rows).
    date_str = (now_ist().date() + timedelta(days=1)).isoformat()
    offered = {r["id"] for r in out["options"] if r["id"].startswith(f"when:{date_str}|")}
    web_slots = await BookingService(db).available_slots(rig["center_id"], date_str)
    assert offered == {f"when:{date_str}|{s['key']}" for s in web_slots if s["status"] != "full"}
    slot_key = next(s["key"] for s in web_slots if s["status"] != "full")

    # 6. Pick a time → live-location request (WhatsApp native prompt);
    # sharing the pin is enough, no typed address line.
    await bot.handle_webhook(wa_payload(wa_id, reply=f"when:{date_str}|{slot_key}"))
    out = await last_out(db, phone)
    assert out["interactive_kind"] == "location_request"
    await bot.handle_webhook(wa_payload(wa_id, location=BOT_PIN))
    address = await db.addresses.find_one({"owner_id": str(user["_id"])})
    assert address and address["latitude"] == 22.701
    assert address["line1"] == "Shared WhatsApp location"

    # 7. Location resolves the center, holds the selected slot, then asks
    # for confirmation.
    out = await last_out(db, phone)
    assert out["interactive_kind"] == "buttons"
    assert {b["id"] for b in out["options"]} == {"confirm:yes", "confirm:coupon", "confirm:no"}
    await bot.handle_webhook(wa_payload(wa_id, reply="confirm:yes"))

    booking = await db.bookings.find_one({"customer_id": str(user["_id"])})
    assert booking is not None
    assert booking["source"] == "whatsapp"
    assert booking["service_center_id"] == rig["center_id"]
    assert booking["scheduled_slot"] == slot_key
    # Quick-booking model: a vehicle TYPE, no vehicle record, and the
    # 4-digit code the captain asks for.
    assert booking["vehicle_id"] is None and booking["vehicle_type"] == rig["hatchback"]
    assert booking["service_code"] and len(booking["service_code"]) == 4

    # Centralization: the SAME capacity counter web bookings use went down.
    slot_doc = await db.slot_capacity.find_one({"service_center_id": rig["center_id"], "date": date_str, "slot_key": slot_key})
    assert slot_doc["booked_count"] == 1

    # Visible to the manager: same notification path as a web booking.
    notif = await db.notifications.find_one({"user_id": rig["manager_id"], "reference_id": str(booking["_id"])})
    assert notif is not None

    # The customer got a confirmation with the real booking number AND the
    # service code, followed by the cash-or-online payment choice.
    recent = await db.whatsapp_outbox.find({"phone": phone}, sort=[("_id", -1)]).to_list(length=2)
    assert "How would you like to pay?" in recent[0]["message"]
    assert booking["booking_number"] in recent[1]["message"]
    assert booking["service_code"] in recent[1]["message"]


@pytest.mark.asyncio
async def test_duplicate_webhook_delivery_is_ignored(rig, db, cleanup):
    bot = WhatsAppBotService(db)
    wa_id, phone = "918887770002", "8887770002"
    _register_wa_cleanup(cleanup, wa_id, phone)
    await skip_city_ask(db, wa_id)

    payload = wa_payload(wa_id, text="hi", wamid="wamid.TESTDUPLICATE01")
    first = await bot.handle_webhook(payload)
    second = await bot.handle_webhook(payload)  # Meta redelivery, byte-identical
    assert first["processed"] == 1
    assert second["processed"] == 0
    # The greeting alone never creates an account — only the name reply does.
    assert await db.users.count_documents({"phone": phone}) == 0

    name_payload = wa_payload(wa_id, text="Duplicate Tester", wamid="wamid.TESTDUPLICATE02")
    third = await bot.handle_webhook(name_payload)
    user = await db.users.find_one({"phone": phone})
    cleanup.append(("users", {"_id": user["_id"]}))
    fourth = await bot.handle_webhook(name_payload)  # redelivery of the name message too
    assert third["processed"] == 1
    assert fourth["processed"] == 0
    # And no duplicate side effects: still exactly one account.
    assert await db.users.count_documents({"phone": phone}) == 1


@pytest.mark.asyncio
async def test_existing_customer_is_linked_not_duplicated(rig, db, cleanup):
    customer_id, _, _ = await make_customer_with_vehicle(db, rig["hatchback"], phone_verified=False)
    cleanup.append(("users", {"_id": ObjectId(customer_id)}))
    cleanup.append(("vehicles", {"owner_id": customer_id}))
    cleanup.append(("addresses", {"owner_id": customer_id}))
    customer = await db.users.find_one({"_id": ObjectId(customer_id)})
    wa_id = f"91{customer['phone']}"
    _register_wa_cleanup(cleanup, wa_id, customer["phone"])
    await skip_city_ask(db, wa_id)

    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(wa_id, text="hello"))

    assert await db.users.count_documents({"phone": customer["phone"]}) == 1  # linked, not duplicated
    refreshed = await db.users.find_one({"_id": ObjectId(customer_id)})
    assert refreshed["phone_verified"] is True  # messaging from the number proves ownership

    convo = await db.whatsapp_conversations.find_one({"wa_id": wa_id})
    assert convo["customer_id"] == customer_id


@pytest.mark.asyncio
async def test_admin_slot_closure_is_reflected_in_chat_offers(rig, db, cleanup):
    """Admin closes a slot through the normal admin path → the very next
    chat slot list must not offer it (one centralized system, not two)."""
    customer_id, _, _ = await make_customer_with_vehicle(db, rig["hatchback"])
    cleanup.append(("users", {"_id": ObjectId(customer_id)}))
    cleanup.append(("vehicles", {"owner_id": customer_id}))
    cleanup.append(("addresses", {"owner_id": customer_id}))
    customer = await db.users.find_one({"_id": ObjectId(customer_id)})
    wa_id, phone = f"91{customer['phone']}", customer["phone"]
    _register_wa_cleanup(cleanup, wa_id, phone)

    date_str = (now_ist().date() + timedelta(days=1)).isoformat()
    grid = [s["key"] for s in await BookingService(db).available_slots(rig["center_id"], date_str)]
    open_key, closed_key = grid[0], grid[1]
    await BookingService(db).set_slot_capacity(rig["center_id"], date_str, closed_key, capacity=None, is_closed=True)

    bot = WhatsAppBotService(db)
    await skip_city_ask(db, wa_id)  # this is about slots, not the first "which city" question
    await bot.handle_webhook(wa_payload(wa_id, text="hi"))
    await bot.handle_webhook(wa_payload(wa_id, reply="menu:book"))
    await bot.handle_webhook(wa_payload(wa_id, reply=f"vt:{rig['hatchback']}"))
    await bot.handle_webhook(wa_payload(wa_id, reply=f"svc:{rig['foam']}"))
    out = await last_out(db, phone)
    assert out["interactive_kind"] == "list"
    offered = {r["id"] for r in out["options"]}
    # The customer's saved address resolves THIS center, so its grid is offered.
    assert f"when:{date_str}|{closed_key}" not in offered  # the admin-closed slot
    assert f"when:{date_str}|{open_key}" in offered  # the rest still bookable


@pytest.mark.asyncio
async def test_cancel_resets_the_conversation(rig, db, cleanup):
    bot = WhatsAppBotService(db)
    wa_id, phone = "918887770003", "8887770003"
    _register_wa_cleanup(cleanup, wa_id, phone)
    await skip_city_ask(db, wa_id)

    await bot.handle_webhook(wa_payload(wa_id, text="hi"))
    await bot.handle_webhook(wa_payload(wa_id, text="Cancel Tester"))
    user = await db.users.find_one({"phone": phone})
    cleanup.append(("users", {"_id": user["_id"]}))
    await bot.handle_webhook(wa_payload(wa_id, reply="menu:book"))
    await bot.handle_webhook(wa_payload(wa_id, text="cancel"))

    convo = await db.whatsapp_conversations.find_one({"wa_id": wa_id})
    assert convo["state"] is None
    out = await last_out(db, phone)
    assert "cancelled" in out["message"].lower()


@pytest.mark.asyncio
async def test_webhook_verification_and_signature(monkeypatch, db):
    import hashlib
    import hmac as hmac_mod

    from app.core.config import settings
    from app.core.exceptions import ForbiddenException
    from app.routes.v1.whatsapp_webhook_routes import verify_webhook_signature, verify_webhook_subscription

    monkeypatch.setattr(settings, "WHATSAPP_WEBHOOK_VERIFY_TOKEN", "secret-token")
    assert verify_webhook_subscription("subscribe", "secret-token", "challenge-123") == "challenge-123"
    with pytest.raises(ForbiddenException):
        verify_webhook_subscription("subscribe", "wrong-token", "challenge-123")
    # An unconfigured token must refuse verification, never accept anything.
    monkeypatch.setattr(settings, "WHATSAPP_WEBHOOK_VERIFY_TOKEN", "")
    with pytest.raises(ForbiddenException):
        verify_webhook_subscription("subscribe", "", "challenge-123")

    body = b'{"object":"whatsapp_business_account"}'
    monkeypatch.setattr(settings, "WHATSAPP_APP_SECRET", "app-secret")
    good = "sha256=" + hmac_mod.new(b"app-secret", body, hashlib.sha256).hexdigest()
    assert verify_webhook_signature(body, good) is True
    assert verify_webhook_signature(body, "sha256=deadbeef") is False
    assert verify_webhook_signature(body, None) is False
    # No secret configured: dev keeps the old convenience of accepting
    # unsigned payloads, but production FAILS CLOSED — an unsigned webhook
    # with no secret to check would otherwise let anyone who learns the
    # URL impersonate any customer by phone number.
    monkeypatch.setattr(settings, "WHATSAPP_APP_SECRET", "")
    monkeypatch.setattr(settings, "DEBUG", True)
    assert verify_webhook_signature(body, None) is True
    monkeypatch.setattr(settings, "DEBUG", False)
    assert verify_webhook_signature(body, None) is False


@pytest.mark.asyncio
async def test_delivery_status_webhook_marks_outbox_row(rig, db, cleanup):
    """Meta's `statuses` events are the ONLY place a silent drop is ever
    reported (send API says 200, delivery fails later) — a failed status
    must land on the matching outbox row instead of leaving it looking
    successful."""
    cleanup.append(("whatsapp_outbox", {"wamid": "wamid.TESTSTATUS01"}))
    await db.whatsapp_outbox.insert_one({"phone": "8887770009", "message": "otp", "ok": True, "wamid": "wamid.TESTSTATUS01"})

    bot = WhatsAppBotService(db)
    await bot.handle_webhook({
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp",
            "statuses": [{
                "id": "wamid.TESTSTATUS01",
                "status": "failed",
                "recipient_id": "918887770009",
                "errors": [{"code": 131047, "title": "Re-engagement message", "message": "Re-engagement message"}],
            }],
        }}]}],
    })

    row = await db.whatsapp_outbox.find_one({"wamid": "wamid.TESTSTATUS01"})
    assert row["delivery_status"] == "failed"
    assert row["delivery_errors"][0]["code"] == 131047


@pytest.mark.asyncio
async def test_stateless_pay_buttons_send_link_or_cash_ack(db, cleanup, rig, monkeypatch):
    """The post-confirmation payment buttons work statelessly: cash gets a
    friendly ack; online flips the booking's method and drops a Razorpay
    payment link (stubbed client — no external call) into the chat."""
    from bson import ObjectId as _OID

    from app.services import payment_service as ps
    from app.services.whatsapp_bot_service import WhatsAppBotService

    class _Links:
        def create(self, payload):
            return {"id": "plink_bot_test", "short_url": "https://rzp.io/l/bot-test", **payload}

    class _Client:
        payment_link = _Links()

    monkeypatch.setattr(ps, "_razorpay_client", lambda: _Client())

    wa_id, phone = "919333000111", "9333000111"
    customer_id, _, _ = await make_customer_with_vehicle(db, rig["hatchback"])
    cleanup.append(("users", {"_id": _OID(customer_id)}))
    cleanup.append(("vehicles", {"owner_id": customer_id}))
    cleanup.append(("addresses", {"owner_id": customer_id}))
    cleanup.append(("whatsapp_conversations", {"wa_id": wa_id}))
    cleanup.append(("whatsapp_outbox", {"phone": phone}))
    cleanup.append(("whatsapp_message_dedup", {}))
    cleanup.append(("payment_orders", {"customer_id": customer_id}))
    # The chat's number IS the account's number (the bot refuses a chat linked to an account with another phone).
    await db.users.update_one({"_id": _OID(customer_id)}, {"$set": {"phone": phone}})
    await db.whatsapp_conversations.insert_one({"wa_id": wa_id, "customer_id": customer_id, "state": None, "data": {}, "city_asked": True})

    res = await db.bookings.insert_one({
        "booking_number": "BK-WAPAY", "customer_id": customer_id, "service_center_id": rig["center_id"],
        "status": "pending", "payment_method": "cash", "payment_status": "pending", "total_amount": 349.0,
        "scheduled_date": now_ist().replace(tzinfo=None), "scheduled_slot": "09:00-12:00", "is_deleted": False,
    })
    booking_id = str(res.inserted_id)
    cleanup.append(("bookings", {"_id": res.inserted_id}))

    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(wa_id, reply=f"pay:cash:{booking_id}"))
    out = await last_out(db, phone)
    assert "cash" in out["message"].lower()

    await bot.handle_webhook(wa_payload(wa_id, reply=f"pay:online:{booking_id}"))
    out = await last_out(db, phone)
    assert "https://rzp.io/l/bot-test" in out["message"]
    fresh = await db.bookings.find_one({"_id": res.inserted_id})
    assert fresh["payment_method"] == "online" and fresh["payment_status"] == "pending"


@pytest.mark.asyncio
async def test_cash_button_promotes_an_awaiting_payment_booking(db, cleanup, rig):
    """The naive "just acknowledge cash" reply is only correct for a
    booking that's ALREADY real. An AWAITING_PAYMENT one — an online-pay
    choice that never completed, nothing dispatched, nobody told yet —
    must actually be confirmed (same as the web app's "Pay cash instead"
    button), not just get a friendly text while it silently expires."""
    from bson import ObjectId as _OID

    wa_id, phone = "919333000222", "9333000222"
    customer_id, vehicle_id, address_id = await make_customer_with_vehicle(db, rig["hatchback"])
    cleanup.append(("users", {"_id": _OID(customer_id)}))
    cleanup.append(("vehicles", {"owner_id": customer_id}))
    cleanup.append(("addresses", {"owner_id": customer_id}))
    cleanup.append(("whatsapp_conversations", {"wa_id": wa_id}))
    cleanup.append(("whatsapp_outbox", {"phone": phone}))
    cleanup.append(("whatsapp_message_dedup", {}))
    cleanup.append(("bookings", {"customer_id": customer_id}))
    cleanup.append(("slot_capacity", {"service_center_id": rig["center_id"]}))
    cleanup.append(("daily_capacity", {"service_center_id": rig["center_id"]}))
    # The chat's number IS the account's number (the bot refuses a chat linked to an account with another phone).
    await db.users.update_one({"_id": _OID(customer_id)}, {"$set": {"phone": phone}})
    await db.whatsapp_conversations.insert_one({"wa_id": wa_id, "customer_id": customer_id, "state": None, "data": {}, "city_asked": True})

    bs = BookingService(db)
    when = (now_ist().date() + timedelta(days=2)).isoformat()
    slots = await bs.available_slots(rig["center_id"], when)
    # "low" (<=2 left) is still genuinely bookable — only "full" (0 left)
    # isn't. Skip rather than raising
    # StopIteration out of a coroutine — see test_online_payment_gate.py.
    slot = next((s["key"] for s in slots if s["status"] != "full"), None)
    if slot is None:
        pytest.skip(f"no bookable slot left for {when} at this time of day")
    booking = await bs.create_booking(
        customer_id,
        BookingCreateRequest(
            vehicle_id=vehicle_id, address_id=address_id, service_ids=[rig["foam"]],
            scheduled_date=when, scheduled_slot=slot, payment_method="online",
        ),
    )
    assert booking["status"] == "awaiting_payment"

    bot = WhatsAppBotService(db)
    await bot.handle_webhook(wa_payload(wa_id, reply=f"pay:cash:{booking['id']}"))

    fresh = await db.bookings.find_one({"_id": _OID(booking["id"])})
    assert fresh["status"] == "pending", "cash tap must promote it out of awaiting_payment"
    assert fresh["payment_method"] == "cash"
    out = await last_out(db, phone)
    assert "confirmed" in out["message"].lower()


@pytest.mark.asyncio
async def test_payment_reminder_sends_the_same_stateless_buttons(db, cleanup, rig):
    """The proactive nudge (reminder sweep) reuses the exact pay: button
    ids the post-confirmation message uses — so whichever one the
    customer taps, days later, is handled correctly with zero new
    routing. Verifies both the buttons AND that tapping one afterward
    still works."""
    from bson import ObjectId as _OID

    wa_id, phone = "919333000333", "9333000333"
    customer_id, _, _ = await make_customer_with_vehicle(db, rig["hatchback"])
    cleanup.append(("users", {"_id": _OID(customer_id)}))
    cleanup.append(("vehicles", {"owner_id": customer_id}))
    cleanup.append(("addresses", {"owner_id": customer_id}))
    cleanup.append(("whatsapp_conversations", {"wa_id": wa_id}))
    cleanup.append(("whatsapp_outbox", {"phone": phone}))
    cleanup.append(("whatsapp_message_dedup", {}))
    # The chat's number IS the account's number (the bot refuses a chat linked to an account with another phone).
    await db.users.update_one({"_id": _OID(customer_id)}, {"$set": {"phone": phone}})
    await db.whatsapp_conversations.insert_one({"wa_id": wa_id, "customer_id": customer_id, "state": None, "data": {}, "city_asked": True})

    res = await db.bookings.insert_one({
        "booking_number": "BK-WAREMIND", "customer_id": customer_id, "customer_phone": phone,
        "service_center_id": rig["center_id"], "status": "pending", "payment_method": "cash",
        "payment_status": "pending", "total_amount": 359.0,
        "scheduled_date": now_ist().replace(tzinfo=None), "scheduled_slot": "09:00-12:00", "is_deleted": False,
    })
    cleanup.append(("bookings", {"_id": res.inserted_id}))
    booking = await db.bookings.find_one({"_id": res.inserted_id})

    sent = await WhatsAppBotService(db).send_payment_reminder(booking)
    assert sent is True
    out = await last_out(db, phone)
    assert out["interactive_kind"] == "buttons"
    ids = [b["id"] for b in out["options"]]
    assert ids == [f"pay:online:{res.inserted_id}", f"pay:cash:{res.inserted_id}"]

    # And the buttons genuinely still work when tapped.
    await WhatsAppBotService(db).handle_webhook(wa_payload(wa_id, reply=f"pay:cash:{res.inserted_id}"))
    out = await last_out(db, phone)
    assert "cash" in out["message"].lower()
