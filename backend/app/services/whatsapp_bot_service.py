"""
The WhatsApp booking bot — a full conversational booking flow driven by
Meta webhook messages, deliberately built as a thin CLIENT of the exact
same service layer the web app and manager portal use, never a parallel
system:

  - Slot availability shown in chat comes from BookingService.
    available_slots — the same per-date counters the website shows, so an
    admin capacity/policy change (or a slot filling up on the web) is
    reflected in the very next chat message.
  - The booking itself is created through BookingService.create_booking —
    the same atomic capacity reservation (increment_if), same fraud
    checks, same slot validation, same manager notification. A WhatsApp
    booking therefore reduces the same capacity pool web bookings do, and
    two customers (one on the site, one on WhatsApp) can never overbook
    the same last spot.
  - It lands in the same bookings collection, so it appears in the manager
    queue / admin drill-down automatically — only tagged source="whatsapp"
    so staff can see where it came from.

Account management per WhatsApp number: the sender's wa_id IS a verified
phone number (Meta verified it when the WhatsApp account was created), so
the bot links it to the existing customer account with that phone. For a
brand-new number, it asks for the customer's name before creating the
account (no usable password — customers log in to the website by OTP).

The booking conversation (quick-booking model, 2026-09) is deliberately
short: vehicle type → service + price → day/time → location → confirm.
WhatsApp takes one vehicle per booking. No quantity question, no "add
another", no plates, no brand/model, no OTP — the same
BookingService.create_quick_booking the website uses.

Conversation state lives in the whatsapp_conversations collection (one doc
per wa_id); processed message ids are recorded in whatsapp_message_dedup
(unique index + TTL) because Meta redelivers webhooks on retry and a
retried "Confirm" tap must not create a second booking.
"""
import difflib
import logging
import random
import re
import string
import unicodedata
from datetime import datetime, timedelta, timezone

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from app.core.exceptions import AppException
from app.models.enums import UserRole, UserStatus
from app.repositories.address_repository import AddressRepository
from app.repositories.booking_repository import BookingRepository
from app.repositories.catalog_repository import ServiceRepository
from app.repositories.user_repository import UserRepository
from app.repositories.vehicle_repository import VehicleRepository
from app.services.addon_rules import addon_allowed
from app.services.city_pricing import CityCatalogue, center_city, city_key, display_city_for, display_cities, legacy_city_parts, price_city_of, public_cities, resolve_city
from app.services.coverage_lead_service import CoverageLeadService
from app.services.auth_service import AuthService
from app.repositories.vehicle_type_repository import VehicleTypeRepository
from app.schemas.booking_schema import BookingCancelRequest, BookingRescheduleRequest, QuickBookingLine, QuickBookingRequest
from app.schemas.profile_schema import AddressCreateRequest
from app.services.booking_service import BookingService
from app.services.coupon_service import ignore_ip_scope
from app.services import whatsapp_intent as intent
from app.services.holiday_service import HolidayException, HolidayService, friendly_message, friendly_refusal
from app.services.profile_service import AddressService
from app.services.whatsapp_service import (
    MARKETING_OPT_OUT_ERROR, WhatsAppService, inbound_session, mask_phone, set_marketing_opt_out, undeliverable_code,
)
from app.utils.slots import format_slot_12h, format_time_12h
from app.utils.timezone import now_ist
from app.utils.water_notice import AFTER_CONFIRM, BEFORE_CONFIRM, visit_needs_water_power

logger = logging.getLogger(__name__)

# A conversation left idle this long starts over on the next message —
# a customer replying to yesterday's half-finished flow shouldn't land in
# the middle of a stale slot pick.
CONVERSATION_TTL_MINUTES = 30

# "WhatsApp customer needs help" pings to the admins (in-app + WhatsApp, up
# to 3 admins each): at most one per conversation per this many hours —
# and again once the CRM thread is resolved. Every chat message is already
# in the inbox; the ping only has to make sure someone looks.
ADMIN_PING_COOLDOWN_HOURS = 12

# Same limit as every other name field in the app (UserCreate.full_name,
# QuickBookingRequest.customer_name).
NAME_MAX_LENGTH = 100

_RESET_WORDS = {"cancel", "stop", "restart", "reset"}
_GREETING_WORDS = {"hi", "hello", "hey", "menu", "start", "namaste"}
# WhatsApp's own opt-out words (NTF-05): they also stop our marketing
# messages (offers, "book again"); booking updates keep coming. "stop" still
# resets the chat as before.
_OPT_OUT_WORDS = {"stop", "unsubscribe", "opt out", "optout", "stop offers", "stop promotions"}
_OPT_IN_WORDS = {"subscribe", "start offers", "resume offers"}

# Typed at a city step, these are never a city: greetings, service words and
# question words go back to the city list, never into booking or the menu.
_CITY_FILLER = {
    "in", "at", "from", "i", "am", "im", "i'm", "my", "city", "is", "the", "main", "mai", "me", "mein", "mei", "se", "ka", "ki",
    "ke", "hu", "hoon", "hun", "to", "near", "town", "please", "pls", "sir", "bhai", "mp", "india", "location", "live", "living",
}
_NOT_A_CITY = {
    "hi", "hii", "hiii", "hello", "hey", "namaste", "menu", "start", "back", "wash", "washing", "car", "cars", "bike", "bikes",
    "book", "booking", "bookings", "price", "prices", "rate", "rates", "cost", "help", "yes", "no", "ok", "okay", "thanks", "thank",
    "service", "services", "plan", "plans", "offer", "offers", "where", "what", "how", "why", "when", "who", "which", "can", "do",
    "does", "are", "want", "need", "agent", "human", "support", "clean", "cleaning", "interior", "exterior", "polish", "chahiye",
    "karna", "karwana", "krwana", "hai", "kitna", "kya", "nahi", "bhi", "pls", "thanks",
}

# A staff member's own phone messaging the business number (AUTH-05): told
# once per this many hours that the booking assistant is for customers;
# every message still lands in the CRM inbox for a human.
STAFF_NOTICE_COOLDOWN_HOURS = 12

_LIVE_STATUSES = ["awaiting_payment", "pending", "assigned", "captain_on_the_way", "service_started", "rescheduled"]

# A new booking being built (vehicle type -> confirm). Free-text questions
# asked here are answered and the same step is offered again, never lost.
_DRAFT_STATES = {"q_city", "await_city", "await_lead_city", "q_type", "q_service", "q_plan", "q_extras_ask", "q_extras", "q_address", "await_location", "await_addr_pincode", "q_when", "confirm", "q_coupon"}
# Price-lookup taps (vehicle type -> service -> that price). Stateless: every id carries
# its own context, so they work from any point of the chat.
_PRICE_PREFIXES = ("pt:", "ps:", "pbook:", "ptypes")
# Managing an existing booking.
_MANAGE_STATES = {"bookings_list", "booking_detail", "resched_date", "resched_slot", "cancel_confirm"}
# Questions answered for a number that has no account yet (then the name is asked),
# and the intents that are never someone's name (a one-word "cancel"/"thanks" is a
# command; "Cancel Tester" is a person).
_ANSWERABLE_BEFORE_SIGNUP = {
    intent.PRICE, intent.OFFER, intent.PLAN_BUY, intent.HELP, intent.TIMING, intent.ADDRESS,
    intent.CITIES, intent.SERVICES, intent.POLICY, intent.PAYMENT, intent.HOW,
}
_NOT_A_NAME = {
    intent.PRICE, intent.OFFER, intent.PLAN_BUY, intent.PLAN_STATUS, intent.BOOK, intent.HELP,
    intent.CITIES, intent.CHANGE_CITY, intent.SERVICES, intent.POLICY, intent.PAYMENT, intent.HOW,
}
# Words around a "do you serve <city>?" question that are not the city itself.
_CITY_QUESTION_WORDS = _CITY_FILLER | {
    "do", "does", "you", "your", "serve", "serves", "serving", "operate", "operates", "operating", "cover", "covers", "covering",
    "available", "service", "services", "kya", "aap", "hai", "ho", "hain", "also", "too", "there", "any", "can", "come", "provide",
    "work", "working", "present", "which", "what", "cities", "areas", "area", "coverage", "an", "a", "of", "list", "all", "kaun",
    "kis", "si", "ko", "ya", "or", "available", "yes", "tell", "me", "us", "we", "are", "have", "also", "wash", "car", "bike",
}
_NOT_A_ONE_WORD_NAME = {intent.THANKS, intent.CANCEL, intent.RESCHEDULE, intent.STATUS, intent.HUMAN}


def _short(text: str, limit: int = 24) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _looks_like_name(text: str) -> bool:
    """A person's name, not a sentence: 1-4 words made of letters (any script,
    so Hindi works) with at most a dot, hyphen or apostrophe inside — no digits,
    links, emoji or other symbols."""
    words = text.split()
    if not 1 <= len(words) <= 4:
        return False
    for word in words:
        if not any(unicodedata.category(ch).startswith("L") for ch in word):
            return False
        for ch in word:
            cat = unicodedata.category(ch)
            if not (cat[0] in ("L", "M") or ch in ".'’-" or ch in "\u200c\u200d"):
                return False
    return True


def _clean_name(text: str) -> str:
    """A typed name as stored: control characters (newlines, NULs, bells)
    become spaces, whitespace runs collapse, capped at NAME_MAX_LENGTH."""
    spaced = "".join(" " if unicodedata.category(ch) == "Cc" else ch for ch in text)
    return " ".join(spaced.split())[:NAME_MAX_LENGTH].strip()


class WhatsAppBotService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.conversations = db["whatsapp_conversations"]
        self.dedup = db["whatsapp_message_dedup"]
        self.wa = WhatsAppService(db)
        self.users = UserRepository(db)
        self.vehicles = VehicleRepository(db)
        self.addresses = AddressRepository(db)
        self.services = CityCatalogue(ServiceRepository(db))  # priced as the chat's city sells it
        self.vehicle_types = VehicleTypeRepository(db)
        self.bookings = BookingRepository(db)
        self.booking_service = BookingService(db)
        self.address_service = AddressService(db)

    # ------------------------------------------------------------------
    # Webhook entry point
    # ------------------------------------------------------------------

    async def handle_webhook(self, payload: dict) -> dict:
        """Processes one Meta webhook POST. Never raises — Meta retries
        non-200 responses for up to 7 days, so an internal error must be
        swallowed (logged + apologetic chat reply) rather than turned into
        an endless redelivery loop of the same crashing message."""
        processed = 0
        with ignore_ip_scope():
            return await self._handle_webhook(payload, processed)

    async def _handle_webhook(self, payload: dict, processed: int) -> dict:
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                if change.get("field") != "messages":
                    await self._handle_account_event(change.get("field"), value)
                    continue
                # Delivery receipts for OUR outbound messages — the only
                # place Meta ever reports a silent drop (e.g. free-form
                # text to a number with no open 24h session: the send API
                # returns 200, then a `failed` status with error 131047
                # arrives here). Written back onto the matching outbox row
                # so "accepted but never delivered" is visible instead of
                # masquerading as success.
                for status in value.get("statuses") or []:
                    wamid = status.get("id")
                    if not wamid:
                        continue
                    update: dict = {"delivery_status": status.get("status")}
                    if status.get("errors"):
                        update["delivery_errors"] = [
                            {"code": e.get("code"), "title": e.get("title"), "message": e.get("message")} for e in status["errors"]
                        ]
                        logger.warning("WhatsApp delivery failed for %s: %s", wamid, update["delivery_errors"])
                    await self.db.whatsapp_outbox.update_one({"wamid": wamid}, {"$set": update})
                    # ...and onto the delivery queue row, so a message Meta
                    # accepted and then failed to deliver stops counting as
                    # "sent" in delivery health (never raises).
                    from app.services.notification_service import NotificationService

                    await NotificationService(self.db).apply_delivery_status(wamid, status.get("status"), status.get("errors"))
                    from app.services.whatsapp_campaign_service import apply_status as apply_campaign_status

                    await apply_campaign_status(self.db, wamid, status.get("status"), status.get("errors"))
                    if status.get("status") == "failed" and undeliverable_code(status.get("errors")):
                        await self._otp_sms_fallback(wamid)
                    if any(e.get("code") == MARKETING_OPT_OUT_ERROR for e in status.get("errors") or []):
                        # The recipient stopped our marketing messages (NTF-05).
                        recipient = status.get("recipient_id")
                        if not recipient:
                            row = await self.db.whatsapp_outbox.find_one({"wamid": wamid}, {"phone": 1})
                            recipient = (row or {}).get("phone")
                        if recipient:
                            await set_marketing_opt_out(self.db, recipient, True, "meta_131050")
                contacts = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in value.get("contacts") or []}
                for message in value.get("messages") or []:
                    wa_id = message.get("from")
                    wamid = message.get("id")
                    if not wa_id or not wamid:
                        continue
                    if not await self._first_time_seeing(wamid):
                        continue  # Meta redelivery — already handled
                    # CRM inbox recording happens FIRST and independently:
                    # an agent must see the message even if the bot's
                    # state machine errors on it. record_inbound never
                    # raises (see WhatsAppCrmService).
                    from app.services.whatsapp_crm_service import WhatsAppCrmService

                    crm = WhatsAppCrmService(self.db)
                    await crm.record_inbound(wa_id, contacts.get(wa_id), message)
                    paused = await crm.is_bot_paused(wa_id)
                    if paused and not self._is_pay_tap(message):
                        # A human owns this thread (an agent's message, or
                        # the bot's own handoff still within its quiet
                        # period) — the bot stays silent instead of talking
                        # over them.
                        processed += 1
                        continue
                    # This number just messaged us: its 24-hour window is
                    # open, so the replies below are allowed free text.
                    with inbound_session(wa_id):
                        try:
                            if paused:
                                # The stateless pay buttons (sent after booking
                                # and by the payment-reminder sweep) still work
                                # — ownership-checked, and a prepaid booking
                                # expires unpaid otherwise.
                                await self._handle_pay_tap_while_paused(wa_id, message)
                            else:
                                await self._handle_message(wa_id, contacts.get(wa_id), message)
                            processed += 1
                        except Exception:  # noqa: BLE001 — see docstring
                            logger.exception("WhatsApp bot failed handling %s from %s", wamid, mask_phone(wa_id))
                            await self._safe_reply(wa_id, "Sorry, something went wrong on our side. Type *hi* to start again.")
                            await self._set_state(wa_id, None, {})
        return {"processed": processed}

    async def _otp_sms_fallback(self, wamid: str) -> None:
        """A WhatsApp login code Meta accepted and then failed to deliver (not
        on WhatsApp / undeliverable): the same live code goes out by SMS, once
        (AuthService.otp_whatsapp_failed). Never raises (webhook path)."""
        try:
            row = await self.db.whatsapp_outbox.find_one({"wamid": wamid, "kind": "otp"}, {"phone": 1, "created_at": 1})
            if not row or not row.get("phone"):
                return
            from app.services.auth_service import AuthService

            await AuthService(self.db).otp_whatsapp_failed(row["phone"], row.get("created_at"))
        except Exception:  # noqa: BLE001
            logger.exception("OTP SMS fallback after a WhatsApp delivery failure raised")

    async def _handle_account_event(self, field: str | None, value: dict) -> None:
        """Webhook fields other than messages. Never raises (see
        handle_webhook): template review results (DEP-04 — a paused or
        rejected template stops being used at once, an approved one starts)
        and the customer's marketing preference (NTF-05)."""
        try:
            if field in ("message_template_status_update", "template_category_update"):
                from app.services.whatsapp_crm_service import WhatsAppCrmService

                await WhatsAppCrmService(self.db).apply_template_event(field, value)
            elif field == "user_preferences":
                for pref in value.get("user_preferences") or []:
                    if pref.get("category") != "marketing_messages" or not pref.get("wa_id"):
                        continue
                    choice = str(pref.get("value") or "").lower()
                    if choice in ("stop", "resume"):
                        await set_marketing_opt_out(self.db, pref["wa_id"], choice == "stop", "meta_user_preferences")
        except Exception:  # noqa: BLE001
            logger.exception("WhatsApp webhook %s event could not be applied", field)

    @classmethod
    def _is_pay_tap(cls, message: dict) -> bool:
        kind, value = cls._extract_input(message)
        return kind == "reply" and str(value).startswith("pay:")

    async def _handle_pay_tap_while_paused(self, wa_id: str, message: dict) -> None:
        """A pay button on a paused thread: settle it, touch nothing else
        (no chat state, no account creation, no menu)."""
        _, value = self._extract_input(message)
        if await self._staff_account(wa_id):
            return  # a staff phone never pays as a customer (AUTH-05)
        convo = await self.conversations.find_one({"wa_id": wa_id}, {"customer_id": 1}) or {}
        customer_id = await self._live_customer_id(wa_id, convo.get("customer_id"))
        if not customer_id:
            phone = self._local_phone(wa_id)
            user = await self.users.find_by_phone(phone) or (await self.users.find_by_phone(wa_id) if phone != wa_id else None)
            customer_id = str(user["_id"]) if user else None
        if customer_id:
            await self._on_pay_choice(self._local_phone(wa_id), customer_id, str(value))

    async def _live_customer_id(self, wa_id: str, customer_id: str | None) -> str | None:
        """The conversation's linked account, or None when that account no
        longer exists (an admin hard-deleted it) — the dead link is dropped
        so the number is resolved (or signed up) afresh."""
        if not customer_id:
            return None
        user = await self.db.users.find_one({"_id": ObjectId(customer_id)}, {"phone": 1}) if ObjectId.is_valid(customer_id) else None
        # The sender's WhatsApp number IS the proof of who is booking: a
        # chat linked to an account whose phone is a DIFFERENT number (the
        # account's number was changed since, or the link is stale) books
        # nothing for it — the number is resolved afresh instead.
        if user and self._same_number(user.get("phone"), wa_id):
            return customer_id
        await self.conversations.update_one({"wa_id": wa_id, "customer_id": customer_id}, {"$unset": {"customer_id": ""}})
        return None

    @classmethod
    def _same_number(cls, stored: str | None, wa_id: str) -> bool:
        """The account phone and the sender's wa_id are the same number
        (bare 10-digit vs 91-prefixed forms alike)."""
        if not stored:
            return False
        return cls._local_phone(str(stored)) == cls._local_phone(wa_id)

    async def _first_time_seeing(self, wamid: str) -> bool:
        try:
            await self.dedup.insert_one({"wamid": wamid, "created_at": datetime.now(timezone.utc)})
            return True
        except DuplicateKeyError:
            return False

    async def _safe_reply(self, wa_id: str, text: str) -> None:
        try:
            await self.wa.send_text(self._local_phone(wa_id), text)
        except Exception:  # noqa: BLE001
            logger.exception("Failed sending WhatsApp reply to %s", mask_phone(wa_id))

    async def _staff_account(self, wa_id: str) -> dict | None:
        """The staff account (admin / manager / captain) this number belongs
        to, if any. Messaging us proves nothing about a STAFF account — the
        bot must never adopt, "prove" or book for one (AUTH-05)."""
        phone = self._local_phone(wa_id)
        user = await self.users.find_by_phone(phone)
        if not user and phone != wa_id:
            user = await self.users.find_by_phone(wa_id)
        if user and user.get("role") != UserRole.CUSTOMER.value:
            return user
        return None

    async def _route_staff_to_inbox(self, wa_id: str, phone: str, staff: dict) -> None:
        """No customer flow for a staff phone: drop any link the old bug
        made, keep the chat stateless, and say why — once per cooldown, not
        on every line. The message itself is already in the CRM inbox
        (record_inbound ran first), where a human can answer it."""
        now = datetime.now(timezone.utc)
        await self.conversations.update_one(
            {"wa_id": wa_id},
            {"$set": {"state": None, "data": {}, "staff_account": True, "updated_at": now},
             "$unset": {"customer_id": ""}, "$setOnInsert": {"wa_id": wa_id}},
            upsert=True,
        )
        claimed = await self.conversations.update_one(
            {
                "wa_id": wa_id,
                "$or": [
                    {"staff_notice_at": None},
                    {"staff_notice_at": {"$lte": now - timedelta(hours=STAFF_NOTICE_COOLDOWN_HOURS)}},
                ],
            },
            {"$set": {"staff_notice_at": now}},
        )
        logger.info("WhatsApp message from a %s's phone %s routed to the inbox only", staff.get("role"), mask_phone(phone))
        if claimed.modified_count:
            await self.wa.send_text(
                phone,
                "This number belongs to a BLUSSIT staff account, so booking here is off. Our team will reply in this chat.",
            )

    # ------------------------------------------------------------------
    # Conversation plumbing
    # ------------------------------------------------------------------

    @staticmethod
    def _local_phone(wa_id: str) -> str:
        """wa_id arrives as E.164 digits (e.g. 91XXXXXXXXXX). The app stores
        Indian numbers as bare 10-digit strings — strip the 91 country
        code when that's what this is, otherwise keep as-is."""
        digits = "".join(ch for ch in wa_id if ch.isdigit())
        if len(digits) == 12 and digits.startswith("91"):
            return digits[2:]
        return digits

    async def _load_conversation(self, wa_id: str) -> dict:
        convo = await self.conversations.find_one({"wa_id": wa_id})
        if convo:
            updated_at = convo.get("updated_at")
            if updated_at and updated_at.tzinfo is None:
                updated_at = updated_at.replace(tzinfo=timezone.utc)
            if updated_at and datetime.now(timezone.utc) - updated_at > timedelta(minutes=CONVERSATION_TTL_MINUTES):
                convo["timed_out"] = convo.get("state") in _DRAFT_STATES
                convo["state"], convo["data"] = None, {}
            return convo
        return {"wa_id": wa_id, "state": None, "data": {}, "customer_id": None}

    async def _set_state(self, wa_id: str, state: str | None, data: dict, customer_id: str | None = None) -> None:
        update: dict = {"state": state, "data": data, "updated_at": datetime.now(timezone.utc)}
        if customer_id:
            update["customer_id"] = customer_id
            update["phone"] = self._local_phone(wa_id)
        await self.conversations.update_one({"wa_id": wa_id}, {"$set": update, "$setOnInsert": {"wa_id": wa_id}}, upsert=True)

    async def _ensure_customer(self, wa_id: str, profile_name: str | None, supplied_name: str | None = None) -> tuple[str | None, bool]:
        """Links this WhatsApp number to its customer account. A brand-new
        number is created only after the customer has typed their name.
        Either way, the account ends up phone_verified because messaging
        us from that number proves phone ownership."""
        phone = self._local_phone(wa_id)
        user = await self.users.find_by_phone(phone)
        if not user and phone != wa_id:
            user = await self.users.find_by_phone(wa_id)
        if user:
            if user.get("role") != UserRole.CUSTOMER.value:
                # Never adopt or "prove" a staff account (AUTH-05) —
                # _handle_message routes staff phones away before this.
                raise AppException("This number belongs to a staff account.")
            # Messaging us from this number IS live proof of ownership —
            # every chat refreshes the 90-day verification window (and the
            # first one evicts anything set up on it without proof).
            await AuthService(self.db).mark_phone_proven(user)
            return str(user["_id"]), False

        name = (supplied_name or "").strip()
        if not name:
            return None, True
        prefix = "".join(ch for ch in name.upper() if ch.isalpha())[:4] or "USER"
        try:
            created = await self.users.create({
                "full_name": name,
                "phone": phone,
                "password_hash": None,
                "role": UserRole.CUSTOMER.value,
                "status": UserStatus.ACTIVE.value,
                "referral_code": f"{prefix}{''.join(random.choices(string.digits, k=4))}",
                # No password: customers log in by phone OTP (quick-booking
                # model), so there is nothing to "change" and no gate to trip.
                "phone_verified": True,
                "phone_verified_at": datetime.now(timezone.utc),
                "account_source": "whatsapp",
            })
        except DuplicateKeyError:
            user = await self.users.find_by_phone(phone)
            if not user and phone != wa_id:
                user = await self.users.find_by_phone(wa_id)
            if user and user.get("role") == UserRole.CUSTOMER.value:
                await AuthService(self.db).mark_phone_proven(user)
                return str(user["_id"]), False
            raise
        return str(created["_id"]), True

    @staticmethod
    def _extract_input(message: dict) -> tuple[str, object]:
        """Returns (kind, value): ("text", str) | ("reply", row-or-button
        id) | ("location", (lat, lng, label)) | ("ignore", "") | ("unsupported", "")."""
        mtype = message.get("type")
        if mtype == "text":
            return "text", (message.get("text") or {}).get("body", "").strip()
        if mtype == "interactive":
            inter = message.get("interactive") or {}
            reply = inter.get("list_reply") or inter.get("button_reply") or {}
            return "reply", reply.get("id", "")
        if mtype == "location":
            loc = message.get("location") or {}
            label = " ".join(str(x) for x in (loc.get("name"), loc.get("address")) if x)  # a pin shared "with a place" carries its name/address
            return "location", (loc.get("latitude"), loc.get("longitude"), " ".join(label.split())[:120])
        if mtype == "button":
            # A template's quick-reply button arrives as its own message type.
            button = message.get("button") or {}
            return "text", str(button.get("text") or button.get("payload") or "").strip()
        if mtype in ("reaction", "system", "ephemeral", "request_welcome"):
            return "ignore", ""  # an emoji reaction is not a message to answer
        return "unsupported", ""

    # ------------------------------------------------------------------
    # The state machine
    # ------------------------------------------------------------------

    async def _handle_message(self, wa_id: str, profile_name: str | None, message: dict) -> None:
        phone = self._local_phone(wa_id)
        kind, value = self._extract_input(message)
        if kind == "ignore":
            return  # a reaction (👍 on our message) is already in the inbox; replying to it would be noise
        staff = await self._staff_account(wa_id)
        if staff:
            await self._route_staff_to_inbox(wa_id, phone, staff)
            return
        convo = await self._load_conversation(wa_id)

        # The very first thing any chat is asked, before name, before the
        # menu, before anything else — a CRM label for every lead (not
        # gated on a second city existing yet, unlike the booking-time
        # _ask_city below) so admin can filter/reach leads by city, and so
        # pricing is right from the first screen once multiple cities sell.
        # Both features reuse the same "city:" row-id shape, so a reply
        # only ever belongs here when the booking-time picker (q_city /
        # await_city) isn't the one that's actually open right now.
        if kind == "reply" and str(value).startswith("city:") and convo.get("state") not in ("q_city", "await_city"):
            await self._on_lead_city(wa_id, phone, profile_name, convo, str(value))
            return
        # Until a served city is confirmed, anything typed (or tapped from a
        # stale menu) is an answer to "which city?" — never a booking, a menu
        # request or a free-text intent. Only the global escape words (cancel,
        # stop, reset, restart, offers on/off) still go through.
        city_open = convo.get("state") == "await_lead_city" or (
            bool(convo.get("city_pending")) and not convo.get("city") and convo.get("state") not in ("q_city", "await_city")
        )
        if city_open:
            word = " ".join(str(value).lower().split()) if kind == "text" else ""
            if not (word in _RESET_WORDS or word in _OPT_OUT_WORDS or word in _OPT_IN_WORDS):
                await self._on_lead_city_text(wa_id, phone, profile_name, convo, kind, value)
                return
        if not convo.get("city_asked"):
            # An already-registered phone (booked on the website, never
            # messaged us before) must still be linked to this conversation
            # on this very first turn — otherwise the next message (e.g. a
            # bare "cancel") would see no customer_id and be misread as a
            # global reset instead of a real booking command. A genuinely
            # new number stays unlinked (no name yet) exactly as before.
            existing_id = await self._live_customer_id(wa_id, convo.get("customer_id"))
            if not existing_id:
                existing_id, _ = await self._ensure_customer(wa_id, profile_name)
            if existing_id:
                await self._set_state(wa_id, convo.get("state"), convo.get("data") or {}, customer_id=existing_id)
            await self._send_lead_city_ask(wa_id, phone)
            return

        await self._dispatch(wa_id, phone, profile_name, convo, kind, value, message)

    # WhatsApp lists hold 10 rows. Up to 9 cities fit with "My City Isn't Listed"; more are paged, 8 at a time, behind
    # a "More Cities" row (its id carries where the next page starts), so a center that covers many cities never loses one.
    _CITY_ROWS_ONE_PAGE = 9
    _CITY_ROWS_PER_PAGE = 8

    @classmethod
    def _city_rows(cls, served: list[str], offset: int = 0) -> list[dict]:
        offset = max(0, min(int(offset or 0), max(len(served) - 1, 0)))
        rest = served[offset:]
        if len(rest) <= cls._CITY_ROWS_ONE_PAGE:
            shown, more = rest, False
        else:
            shown, more = rest[: cls._CITY_ROWS_PER_PAGE], True
        rows = [{"id": f"city:{c}", "title": _short(c)} for c in shown]
        if more:
            rows.append({"id": f"city:more:{offset + cls._CITY_ROWS_PER_PAGE}", "title": "More Cities ➡️"})
        rows.append({"id": "city:other", "title": "My City Isn't Listed"})
        return rows

    async def _send_city_list(self, phone: str, body: str, offset: int = 0, served: list[str] | None = None) -> None:
        """The city list: every city customers can pick (the names a center covers), paged when there are many."""
        served = served if served is not None else await public_cities(self.db)
        await self.wa.send_list(phone, body, "Choose City", self._city_rows(served, offset))

    async def _typed_management_city(self, name: str | None) -> str:
        """A city a customer TYPED that is a working center's own city name but is not on the pick list (the center
        lists other covered cities and left its own name out): still served — never "coming soon" and a lost lead.
        "" = not served."""
        found = await resolve_city(self.db, name) if name else None
        return found["display"] if found else ""

    async def _legacy_choices(self, wa_id: str, data: dict, served: list[str]) -> list[str]:
        """The pickable cities named by an OLD combined tag on this chat or customer ("Noida/Greater Noida"). Only
        returned when there are 2+ (one is adopted silently by _known_city; none means a plain unknown city)."""
        if data.get("city"):
            return []
        convo = await self.conversations.find_one({"wa_id": wa_id}) or {}
        for candidate in (convo.get("city"), await self._saved_city(convo.get("customer_id"))):
            parts = legacy_city_parts(candidate, served) if candidate else []
            if len(parts) >= 2:
                return parts
        return []

    async def _send_lead_city_ask(self, wa_id: str, phone: str, keep_open: bool = False) -> None:
        """The city list. keep_open=True also parks the chat on the city step,
        so typed text keeps being read as a city until one is chosen."""
        await self._send_city_list(phone, "Welcome to Blussit! 👋\nWhich city are you in? 📍")
        await self.conversations.update_one({"wa_id": wa_id}, {"$set": {"city_asked": True, "city_pending": True}, "$setOnInsert": {"wa_id": wa_id}}, upsert=True)
        if keep_open:
            await self._set_state(wa_id, "await_lead_city", {})

    @staticmethod
    def _city_candidate(kind: str, value) -> tuple[str, bool]:
        """What a typed message says about the city: (cleaned name, usable).
        'in indore city', 'Indore 452001' and 'indore mein' all clean to
        'indore'. usable=False means it is not a plausible NEW city (a
        greeting, a service word, a question, digits, a long sentence) — the
        name is still returned so a served city inside a sentence can match."""
        if kind != "text":
            return "", False
        raw = str(value or "")
        text = re.sub(r"\b\d{5,6}\b", " ", raw.lower())
        text = " ".join(re.sub(r"[^\w\s.'&-]", " ", text).split())
        tokens = [t for t in text.split() if t.strip(".") not in _CITY_FILLER]
        name = " ".join(tokens)[:60]
        usable = (
            bool(tokens) and len(tokens) <= 3 and "?" not in raw and len(raw.split()) <= 6
            and not any(t in _NOT_A_CITY for t in tokens)
            and len(name) >= 2 and not any(ch.isdigit() for ch in name) and any(ch.isalpha() for ch in name)
        )
        return name, usable

    @staticmethod
    def _match_served(name: str, served: list[str]) -> str | None:
        """A served city for the typed name — spacing/case/typos tolerated; a
        longer phrase also matches on any one word of it."""
        keys = {city_key(c): c for c in served}
        key = city_key(name)
        if key in keys:
            return keys[key]
        close = difflib.get_close_matches(key, list(keys), n=1, cutoff=0.8)
        if close:
            return keys[close[0]]
        for token in name.split():
            if len(token) < 4:
                continue
            tkey = city_key(token)
            if tkey in keys:
                return keys[tkey]
            close = difflib.get_close_matches(tkey, list(keys), n=1, cutoff=0.85)
            if close:
                return keys[close[0]]
        return None

    async def _save_city_lead(self, phone: str, name: str | None, city: str) -> None:
        """One coverage lead per phone, showing the latest city asked for."""
        digits = "".join(ch for ch in str(phone) if ch.isdigit())[-10:]
        known = await self.db["coverage_leads"].find_one({"phone": digits, "pincode": "", "is_deleted": {"$ne": True}}, {"city_area": 1})
        if not known or city_key(known.get("city_area")) != city_key(city):
            await CoverageLeadService(self.db).capture(name or "WhatsApp customer", digits, "", city, "Asked on WhatsApp")

    async def _send_coming_soon(self, phone: str, city: str) -> None:
        await self.wa.send_buttons(
            phone,
            f"We're not in {_short(city, 40)} yet — but we're coming soon! 🎉 We'll message you the day we launch.",
            [{"id": "city:change", "title": "Choose Another City"}],
        )

    async def _on_lead_city(self, wa_id: str, phone: str, profile_name: str | None, convo: dict, value: str) -> None:
        typed = value.split(":", 1)[1]
        if typed == "change":
            await self._send_lead_city_ask(wa_id, phone, keep_open=True)
            return
        if typed == "other":
            await self.wa.send_text(phone, "Which city are you in?")
            await self._set_state(wa_id, "await_lead_city", {})
            return
        if typed.startswith("more:"):  # the next page of the city list
            await self._send_city_list(phone, "Which city are you in? 📍", int(typed.split(":", 1)[1] or 0) if typed.split(":", 1)[1].isdigit() else 0)
            if convo.get("state") != "await_lead_city":
                await self._set_state(wa_id, "await_lead_city", {})
            return
        served = await public_cities(self.db)
        match = next((c for c in served if city_key(c) == city_key(typed)), None) or await self._typed_management_city(typed) or None
        if not match:  # a stale row for a city that isn't served (any more): read it like typed text
            await self._on_lead_city_text(wa_id, phone, profile_name, convo, "text", typed)
            return
        # The customer's own city name is what the chat is tagged with; the prices come from the center that covers it
        # (resolved on every message — see _city_for).
        await self.conversations.update_one({"wa_id": wa_id}, {"$set": {"city": match, "city_asked": True, "city_pending": False}}, upsert=True)
        if convo.get("state") == "await_lead_city":
            await self._set_state(wa_id, None, {})
            convo = {**convo, "state": None, "data": {}}
        convo = {**convo, "city": match}
        # Picked a real city: carry straight on to booking — a brand-new
        # number is asked its name next, an existing one sees the menu.
        await self._dispatch(wa_id, phone, profile_name, convo, "text", "hi", {"type": "text", "text": {"body": "hi"}})

    async def _on_lead_city_text(self, wa_id: str, phone: str, profile_name: str | None, convo: dict, kind: str, value) -> None:
        """Anything typed while no served city is confirmed: a served city
        (typos tolerated) carries on as if picked from the list; another
        plausible city is saved as a coverage lead and answered with the
        coming-soon message; everything else gets the city list again."""
        name, usable = self._city_candidate(kind, value)
        served = await public_cities(self.db)
        match = (self._match_served(name, served) or await self._typed_management_city(name)) if name else None
        if match:
            await self._on_lead_city(wa_id, phone, profile_name, convo, f"city:{match}")
            return
        found = intent.detect_intent(str(value)) if kind == "text" else None
        if found == intent.CITIES:
            # "Which cities do you serve?" / "Do you serve Noida?" before any city is picked: answer it, then the list.
            asked, sent = await self._answer_cities(phone, profile_name, str(value), served)
            if asked:  # a served city named in the question is the answer to "which city?"
                await self._on_lead_city(wa_id, phone, profile_name, convo, f"city:{asked}")
                return
            if sent:  # an unserved city: the coming-soon message (with its Choose Another City button) is the reply
                await self._set_state(wa_id, "await_lead_city", {"coming_soon": True})
                return
            await self._send_lead_city_ask(wa_id, phone, keep_open=True)
            return
        if usable:
            city = name.title()
            await self._save_city_lead(phone, profile_name, city)
            await self.conversations.update_one({"wa_id": wa_id}, {"$set": {"lead_city": city, "city_asked": True, "city_pending": True}}, upsert=True)
            await self._set_state(wa_id, "await_lead_city", {"coming_soon": True})
            await self._send_coming_soon(phone, city)
            return
        await self._send_lead_city_ask(wa_id, phone, keep_open=True)

    async def _dispatch(self, wa_id: str, phone: str, profile_name: str | None, convo: dict, kind: str, value, message: dict) -> None:
        text_lower = " ".join(value.lower().split()) if kind == "text" else ""

        # Marketing opt-in/out by keyword ("STOP" also resets the chat below).
        if kind == "text" and text_lower in _OPT_IN_WORDS:
            await set_marketing_opt_out(self.db, wa_id, False, "whatsapp_keyword")
            await self.wa.send_text(phone, "Done — you'll get our offers again. Type *hi* to book.")
            return
        opted_out = kind == "text" and text_lower in _OPT_OUT_WORDS
        if opted_out:
            await set_marketing_opt_out(self.db, wa_id, True, "whatsapp_keyword")

        # A bare "cancel" with no booking being built is about an EXISTING
        # booking (handled below as the cancel intent) — not an escape hatch.
        manage_cancel = text_lower == "cancel" and convo.get("state") in (None, "menu", "bookings_list", "booking_detail") and bool(convo.get("customer_id"))
        # Global escape hatches beat whatever state we were in.
        if kind == "text" and (text_lower in _RESET_WORDS or opted_out) and not manage_cancel:
            drafting = convo.get("state") in _DRAFT_STATES
            await self._release_draft_hold(convo)
            await self._set_state(wa_id, None, {})
            if opted_out:
                await self.wa.send_text(phone, "Okay, stopped. No more offers from us — booking updates still come here. Type *hi* to book.")
            elif drafting:
                await self.wa.send_text(phone, "Okay, cancelled — nothing was booked. 👍\nType *hi* to start again, or *my bookings* to manage a booking.")
            else:
                await self.wa.send_text(phone, "Okay — nothing was changed. Type *hi* whenever you want to book.")
            return
        # "back"/"menu" from anywhere returns to the main menu — the
        # universal recovery from a mis-tap without losing the account.
        if kind == "text" and text_lower in ("back", "menu", "start over", "restart"):
            await self._release_draft_hold(convo)
            await self._send_menu(wa_id, phone)
            return

        # The price lookup's taps are stateless (see _on_price_pick): a price
        # question never disturbs a booking in progress and works for a number
        # that has no account yet.
        if kind == "reply" and str(value).startswith(_PRICE_PREFIXES):
            await self._on_price_pick(wa_id, phone, convo, str(value))
            return

        # A link to an account that no longer exists (hard-deleted by an
        # admin) is dropped and the number resolved afresh — else the dead
        # id would fail every booking from this number, forever.
        customer_id = await self._live_customer_id(wa_id, convo.get("customer_id"))
        if convo.get("customer_id") and not customer_id:
            # Any half-built flow belonged to the deleted account.
            convo["state"], convo["data"], convo["customer_id"] = None, {}, None
        if not customer_id:
            customer_id, is_new = await self._ensure_customer(wa_id, profile_name)
            if not customer_id:
                data = convo.get("data") or {}
                found = intent.detect_intent(str(value)) if kind == "text" else None
                if found in _ANSWERABLE_BEFORE_SIGNUP:
                    # A question ("kitna rate hai", "plan lena hai") from a number
                    # with no account yet: just answer it. The name is asked when
                    # they start booking — not right after a question, where the
                    # next free-text line would be saved as their name. (Already
                    # asked for it? Answer, then ask again.)
                    awaiting_name = convo.get("state") == "collect_name"
                    await self._answer_before_signup(phone, found, str(value), ask_name=awaiting_name)
                    if awaiting_name:
                        await self._set_state(wa_id, "collect_name", data)
                    return
                if convo.get("state") == "collect_name":
                    name_text = _clean_name(str(value))
                    if (
                        kind != "text" or len(name_text) < 2 or name_text.lower() in _GREETING_WORDS
                        or intent.is_greeting(name_text) or found in _NOT_A_NAME
                        or (found in _NOT_A_ONE_WORD_NAME and len(name_text.split()) == 1)
                        or not _looks_like_name(name_text)
                    ):
                        await self.wa.send_text(phone, "Please reply with your name so we can save your booking correctly.")
                        await self._set_state(wa_id, "collect_name", data)
                        return
                    customer_id, is_new = await self._ensure_customer(wa_id, profile_name, name_text)
                    convo["customer_id"] = customer_id
                    await self._set_state(wa_id, None, {}, customer_id=customer_id)
                    await self.wa.send_text(phone, f"Thanks {name_text.split()[0]}! Your WhatsApp number is verified. ✅")
                    # They tapped Book Now under a price: carry on with that
                    # vehicle and service rather than starting over at the menu.
                    if await self._resume_price_booking(wa_id, phone, customer_id, data.get("price_book")):
                        return
                    await self._send_menu(wa_id, phone)
                    return
                await self._set_state(wa_id, "collect_name", {})
                await self.wa.send_text(phone, "Welcome to Blussit! Please tell us your name to get started.")
                return
            convo["customer_id"] = customer_id
            # Persist the number→account link on the conversation doc
            # itself, immediately — this IS the per-WhatsApp-number account
            # record, and without writing it here every later message
            # would re-resolve the account and the doc would never say
            # which customer this number belongs to.
            await self._set_state(wa_id, convo.get("state"), convo.get("data") or {}, customer_id=customer_id)
            if is_new:
                await self.wa.send_text(
                    phone,
                    "Welcome to Blussit! Your WhatsApp number is verified. ✅",
                )

        state = convo.get("state")
        data = convo.get("data") or {}
        # `city` is what the customer calls it (Noida); the prices are read from the center that covers it (Delhi/NCR).
        self._current_display_city = await self._city_for(data, customer_id, convo.get("city"))
        self.services.city = await self._pricing_for(data, self._current_display_city)

        # Stateless payment buttons ("pay:online:<id>" / "pay:cash:<id>") —
        # sent right after a booking confirms, but honored whenever tapped,
        # whatever flow state the chat has moved to since.
        if kind == "reply" and str(value).startswith("pay:"):
            await self._on_pay_choice(phone, customer_id, str(value))
            return

        # WhatsApp keeps old list messages tappable. If the customer taps a
        # different service after we've already moved to time/address/confirm,
        # accept the latest tap as the real choice and continue from the
        # current point in the booking flow.
        if kind == "reply" and str(value).startswith("svc:") and state != "q_service":
            if await self._on_late_service_choice(wa_id, phone, customer_id, data, state, str(value)):
                return

        # An explicit greeting ("hi", "Hello 🙏", "namaste") → main menu.
        if kind == "text" and (text_lower in _GREETING_WORDS or intent.is_greeting(str(value))):
            await self._release_draft_hold(convo)
            await self._send_menu(wa_id, phone)
            return

        # "Change City": a row on the vehicle list, a button on the menu, or the word itself — any time before the
        # booking is placed, and never while a city question is already open (there it is just the answer).
        if self._is_change_city(kind, value) and state not in ("q_city", "await_city", "await_lead_city", "q_coupon", "bookings_list", "booking_detail", "resched_date", "resched_slot", "cancel_confirm"):
            await self._change_city(wa_id, phone, customer_id, state, data)
            return

        # A location that arrives where no address is expected (a late/live-location update, an early share): never a
        # strike and never a reason to ask the city again. Before the address step it is kept for that step.
        if kind == "location" and state not in ("q_address", "await_location", "await_addr_pincode"):
            await self._on_stray_location(wa_id, phone, state, data, value)
            return

        # A photo, voice note, sticker or file: say what the bot can read,
        # make sure a human sees it, and keep the customer where they were.
        if kind == "unsupported":
            await self._on_unsupported(wa_id, phone, customer_id, state, data, str(message.get("type") or "file"))
            return

        # A tap on a button/list row from a conversation that timed out (or
        # moved on): the menu's own buttons still work; anything else says so
        # instead of silently showing a menu.
        if state is None and kind == "reply":
            if str(value).startswith("menu:"):
                await self._on_menu(wa_id, phone, customer_id, data, kind, value)
                return
            await self.wa.send_text(phone, "That option has expired — no problem, let's start fresh. 👇")
            await self._send_menu(wa_id, phone)
            return

        # Free text: understood by keywords (prices, plans, my bookings,
        # cancel, timing, a typed car type or "yes") BEFORE the state
        # machine's fallback — and without losing the booking in progress.
        # A coupon code is the one free-text answer taken as-is.
        if kind == "text" and state not in ("q_coupon", "q_city", "await_city"):
            if await self._on_free_text(wa_id, phone, customer_id, state, data, str(value)):
                return

        # No active flow → main menu.
        if state is None:
            if convo.get("timed_out"):
                await self.wa.send_text(phone, "It's been a while, so I've cleared that unfinished booking — let's start fresh. 👇")
            await self._send_menu(wa_id, phone)
            return

        handler = {
            "menu": self._on_menu,
            "q_city": self._on_city,
            "await_city": self._on_city,
            "q_type": self._on_type,
            "q_service": self._on_service,
            "q_plan": self._on_plan,
            "q_extras_ask": self._on_extras_ask,
            "q_extras": self._on_extras,
            "q_address": self._on_address,
            "await_location": self._on_await_location,
            "await_addr_pincode": self._on_await_addr_pincode,
            "q_when": self._on_when,
            "confirm": self._on_confirm,
            "q_coupon": self._on_coupon,
            "bookings_list": self._on_bookings_list,
            "booking_detail": self._on_booking_detail,
            "resched_date": self._on_resched_date,
            "resched_slot": self._on_resched_slot,
            "cancel_confirm": self._on_cancel_confirm,
        }.get(state)
        if handler is None:
            await self._send_menu(wa_id, phone)
            return
        await handler(wa_id, phone, customer_id, data, kind, value)

    # -- confusion handling / admin handoff ---------------------------

    async def _nudge(self, wa_id: str, phone: str, state: str, data: dict, message: str, user_text: str = "") -> None:
        """Re-asks once; a SECOND consecutive invalid input means the
        customer is out of the bot's depth — hand the thread to a human
        (CRM inbox) instead of looping the same prompt forever."""
        strikes = int(data.get("strikes", 0)) + 1
        if strikes >= 2:
            await self._handoff_to_admin(wa_id, phone, user_text or message)
            return
        data["strikes"] = strikes
        await self._set_state(wa_id, state, data)
        await self.wa.send_text(phone, message + "\n\n(Or type *menu* to start over.)")

    async def _handoff_to_admin(self, wa_id: str, phone: str, context_text: str) -> None:
        """Pauses the bot for this thread and pings the admins — the
        conversation continues with a human in the admin WhatsApp inbox.
        Marked as the BOT's pause: if no agent takes it over, the bot
        answers again after the quiet period (WhatsAppCrmService.
        is_bot_paused), instead of ignoring this customer forever."""
        from app.services.whatsapp_crm_service import PAUSED_BY_BOT

        now = datetime.now(timezone.utc)
        await self.conversations.update_one(
            {"wa_id": wa_id},
            {"$set": {
                "bot_paused": True, "bot_paused_by": PAUSED_BY_BOT, "bot_paused_at": now,
                "state": None, "data": {}, "updated_at": now,
            }},
            upsert=True,
        )
        await self.wa.send_text(
            phone,
            "Let me get a real person to help you with this. 👤 Our team has been notified and will reply right here shortly.",
        )
        await self._ping_admins(wa_id, phone, context_text)

    async def _ping_admins(self, wa_id: str, phone: str, context_text: str) -> None:
        """At most once per conversation per ADMIN_PING_COOLDOWN_HOURS (and
        again after the thread is resolved) — claimed atomically on the
        conversation, so a chatty customer (or two racing messages) can't
        page up to 3 admins on every line they type."""
        try:
            from app.models.enums import NotificationType
            from app.services.notification_service import NotificationService

            now = datetime.now(timezone.utc)
            claimed = await self.conversations.update_one(
                {
                    "wa_id": wa_id,
                    "$or": [
                        {"admin_pinged_at": None},
                        {"admin_pinged_at": {"$lte": now - timedelta(hours=ADMIN_PING_COOLDOWN_HOURS)}},
                    ],
                },
                {"$set": {"admin_pinged_at": now}},
            )
            if not claimed.modified_count:
                return
            notifications = NotificationService(self.db)
            async for admin in self.db.users.find({"role": "admin", "is_deleted": {"$ne": True}}).limit(3):
                await notifications.notify(
                    str(admin["_id"]),
                    "WhatsApp customer needs help",
                    f"+{wa_id}: {_short(context_text, 120)} — reply from the admin WhatsApp inbox.",
                    NotificationType.SYSTEM,
                )
        except Exception:  # noqa: BLE001 — a failed ping must not break the chat
            logger.exception("Failed pinging admins for WhatsApp handoff")

    # -- free text: intents, typed answers, re-offering the step ---------
    #
    # whatsapp_intent turns a typed line (English / Hindi / Hinglish) into
    # one intent; here each intent is answered from live data and the step
    # the customer was on is offered again, so asking a price in the middle
    # of a booking never costs them the booking.

    async def _release_draft_hold(self, convo: dict) -> None:
        """Gives the seat held for a half-built booking back at once."""
        stale = convo.get("data") or {}
        if convo.get("customer_id") and stale.get("center_id") and stale.get("date") and stale.get("slot"):
            await self.booking_service.release_hold(convo["customer_id"], stale["center_id"], stale["date"], stale["slot"])

    async def _on_unsupported(self, wa_id, phone, customer_id, state, data, mtype: str) -> None:
        await self._ping_admins(wa_id, phone, f"(sent a {mtype} message)")
        await self.wa.send_text(
            phone,
            "Thanks for sharing! I can read text, buttons and a shared location here — I can't open photos, voice notes or files. "
            "Our team can see it and will reply here. 👤",
        )
        await self._reoffer(wa_id, phone, customer_id, state, data)

    async def _on_free_text(self, wa_id, phone, customer_id, state, data, text: str) -> bool:
        """True when the line was understood and answered."""
        found = intent.detect_intent(text)
        if await self._typed_answer(wa_id, phone, customer_id, state, data, text, found):
            return True
        if found is None:
            if state in (None, "menu"):
                # A car type named on its own ("sedan") starts a booking for it.
                types = await self._active_types()
                hits = intent.match_names(text, {str(t["_id"]): t.get("name", "") for t in types})
                if len(hits) == 1:
                    vt = next(t for t in types if str(t["_id"]) == hits[0])
                    await self._begin_with_type(wa_id, phone, vt)
                    return True
            return False
        return await self._answer_intent(wa_id, phone, customer_id, state, data, found, text)

    async def _active_types(self) -> list[dict]:
        return await self.vehicle_types.find_all_no_paginate({"is_active": True}, sort_by="display_order", sort_order=1)

    async def _begin_with_type(self, wa_id, phone, vt: dict) -> None:
        name = vt.get("name") or "vehicle"
        data = {"lines": [], "cur": {"vehicle_type": str(vt["_id"]), "type_name": name, "count": 1}}
        await self._start_service_step(wa_id, phone, data)

    async def _typed_answer(self, wa_id, phone, customer_id, state, data, text: str, found: str | None) -> bool:
        """A typed answer to the question a button / list asked: "yes" at
        the summary, "sedan" at the vehicle list, "foam wash" at the service
        list, "cancel" on a booking's page. Only when it is unambiguous."""
        answer = intent.yes_no(text)
        if state == "confirm":
            if intent.wants_coupon(text):
                await self._on_confirm(wa_id, phone, customer_id, data, "reply", "confirm:remove" if data.get("coupon_code") else "confirm:coupon")
                return True
            if answer:
                await self._on_confirm(wa_id, phone, customer_id, data, "reply", f"confirm:{answer}")
                return True
        elif state == "q_plan":
            choice = intent.plan_answer(text)
            options = data.get("plan_options") or []
            if choice == "normal":
                await self._on_plan(wa_id, phone, customer_id, data, "reply", "plan:none")
                return True
            if choice == "use" and len(options) == 1:
                await self._on_plan(wa_id, phone, customer_id, data, "reply", f"plan:{options[0]}")
                return True
        elif state == "q_extras_ask":
            if answer in ("yes", "no"):
                await self._on_extras_ask(wa_id, phone, customer_id, data, "reply", f"ext:{answer}")
                return True
            hit = await self._typed_extra(data, text)
            if hit:
                await self._on_extras(wa_id, phone, customer_id, data, "reply", f"ext:{hit}")
                return True
        elif state == "q_extras":
            if intent.wants_extras_done(text) or answer == "no":
                await self._on_extras(wa_id, phone, customer_id, data, "reply", "ext:done")
                return True
            hit = await self._typed_extra(data, text)
            if hit:
                await self._on_extras(wa_id, phone, customer_id, data, "reply", f"ext:{hit}")
                return True
        elif state == "cancel_confirm" and answer:
            await self._on_cancel_confirm(wa_id, phone, customer_id, data, "reply", "cxl:yes" if answer == "yes" else "cxl:no")
            return True
        elif state == "booking_detail" and found in (intent.CANCEL, intent.RESCHEDULE):
            await self._on_booking_detail(wa_id, phone, customer_id, data, "reply", "bkact:cancel" if found == intent.CANCEL else "bkact:resched")
            return True
        elif state == "q_type" and found in (None, intent.BOOK):
            types = await self._active_types()
            hits = intent.match_names(text, {str(t["_id"]): t.get("name", "") for t in types})
            if len(hits) == 1:
                await self._on_type(wa_id, phone, customer_id, data, "reply", f"vt:{hits[0]}")
                return True
        elif state == "q_service" and found in (None, intent.BOOK):
            vt = (data.get("cur") or {}).get("vehicle_type")
            options = await self._service_options(vt) if vt else []
            hits = intent.match_names(text, {str(s["_id"]): self._display_name(s) for s in options})
            if len(hits) == 1:
                await self._on_service(wa_id, phone, customer_id, data, "reply", f"svc:{hits[0]}")
                return True
        elif state == "bookings_list":
            match = re.search(r"\b[A-Za-z]{2,5}-?\d{3,}\b", text)
            if match:
                number = match.group().upper()
                booking = await self.bookings.collection.find_one({"customer_id": customer_id, "booking_number": number, "is_deleted": {"$ne": True}})
                if booking:
                    await self._show_booking_detail(wa_id, phone, customer_id, str(booking["_id"]))
                    return True
        return False

    async def _answer_intent(self, wa_id, phone, customer_id, state, data, found: str, text: str) -> bool:
        started = state in _DRAFT_STATES
        if found == intent.HUMAN:
            await self._release_draft_hold({"customer_id": customer_id, "data": data})
            await self._handoff_to_admin(wa_id, phone, text)
            return True
        if found == intent.BOOK:
            if started:
                await self.wa.send_text(phone, "You're already booking a wash — just pick from the options below. 👇")
                await self._reoffer(wa_id, phone, customer_id, state, data)
            else:
                await self._start_type_step(wa_id, phone, customer_id, {"lines": []})
            return True
        if found in (intent.CANCEL, intent.RESCHEDULE, intent.STATUS):
            return await self._manage_booking_intent(wa_id, phone, customer_id, state, data, found)
        if found == intent.THANKS:
            await self.wa.send_text(phone, "You're welcome! 😊" + ("" if started else " Type *hi* any time you need a wash."))
            if started:
                await self._reoffer(wa_id, phone, customer_id, state, data)
            return True
        if found in (intent.PRICE, intent.OFFER):
            # "Noida price" from a chat in another city: that city's list, at its own prices (the chat's city is not
            # changed — "change city" does that).
            named, _ = await self._asked_city(text, await public_cities(self.db))
            if named and city_key(named) != city_key(data.get("city") or self._chat_city()) and len(await public_cities(self.db)) >= 2:
                await self._send_prices(phone, None, text, offer=found == intent.OFFER, city=named)
                if started:
                    await self._reoffer(wa_id, phone, customer_id, state, data)
                return True
            if not started:
                await self._price_question(phone, text, offer=found == intent.OFFER)
                return True
            await self._price_question_mid_booking(phone, state, text, offer=found == intent.OFFER)
        elif found == intent.PLAN_BUY:
            await self.wa.send_text(phone, await self._plan_buy_text(customer_id))
        elif found == intent.PLAN_STATUS:
            await self.wa.send_text(phone, await self._plan_status_text(customer_id))
        elif found == intent.TIMING:
            await self.wa.send_text(phone, await self._timing_text(data, customer_id))
        elif found == intent.ADDRESS:
            await self.wa.send_text(phone, await self._area_text())
        elif found == intent.HELP:
            await self.wa.send_text(phone, self._help_text())
        elif found == intent.CITIES:
            user = await self.users.find_by_id(customer_id) if customer_id else None
            await self._answer_cities(phone, (user or {}).get("full_name"), text, mid_flow=True, current_city=data.get("city") or self._chat_city())
        elif found == intent.CHANGE_CITY:
            if state in ("q_coupon", *_MANAGE_STATES):
                await self.wa.send_text(phone, "You can change the city before you confirm a new booking — type *menu*, then *Change City*.")
            else:
                await self._change_city(wa_id, phone, customer_id, state, data)
                return True
        elif found == intent.SERVICES:
            await self._send_texts(phone, await self._services_text(text, data))
        elif found == intent.POLICY:
            await self.wa.send_text(phone, await self._policy_text())
        elif found == intent.PAYMENT:
            await self.wa.send_text(phone, self._payment_text())
        elif found == intent.HOW:
            await self.wa.send_text(phone, self._how_text())
        else:
            return False
        await self._reoffer(wa_id, phone, customer_id, state, data)
        return True

    async def _answer_before_signup(self, phone: str, found: str, text: str, ask_name: bool = False) -> None:
        if found in (intent.PRICE, intent.OFFER):
            await self._price_question(phone, text, offer=found == intent.OFFER)
        elif found == intent.PLAN_BUY:
            await self.wa.send_text(phone, await self._plan_buy_text(None))
        elif found == intent.TIMING:
            await self.wa.send_text(phone, await self._timing_text({}, None))
        elif found == intent.ADDRESS:
            await self.wa.send_text(phone, await self._area_text())
        elif found == intent.CITIES:
            await self._answer_cities(phone, None, text, mid_flow=True)
        elif found == intent.SERVICES:
            await self._send_texts(phone, await self._services_text(text, {}))
        elif found == intent.POLICY:
            await self.wa.send_text(phone, await self._policy_text())
        elif found == intent.PAYMENT:
            await self.wa.send_text(phone, self._payment_text())
        elif found == intent.HOW:
            await self.wa.send_text(phone, self._how_text())
        else:
            await self.wa.send_text(phone, self._help_text())
        if ask_name:
            await self.wa.send_text(phone, "To book, please tell me your name 🙂")

    async def _live_bookings(self, customer_id: str, page_size: int = 5) -> list[dict]:
        items, _ = await self.bookings.find_many(
            {"customer_id": customer_id, "status": {"$in": _LIVE_STATUSES}},
            page=1, page_size=page_size, sort_by="scheduled_date", sort_order=1,
        )
        return items

    async def _manage_booking_intent(self, wa_id, phone, customer_id, state, data, found: str) -> bool:
        """"cancel my booking" / "reschedule" / "kab aayega" / "my bookings":
        straight to the booking (or the list to pick from). A booking being
        built with a seat already held is not thrown away on a keyword — the
        customer is told how to leave it."""
        if state in _DRAFT_STATES and (data.get("date") or data.get("slot")):
            await self.wa.send_text(
                phone,
                "You're in the middle of a new booking. To manage an existing booking, type *menu* first and tap *My Bookings* — "
                "or carry on with this one below. 👇",
            )
            await self._reoffer(wa_id, phone, customer_id, state, data)
            return True
        items = await self._live_bookings(customer_id)
        if not items:
            await self.wa.send_text(phone, "You have no upcoming bookings right now. Tap *Book A Service* to make one!")
            await self._send_menu(wa_id, phone)
            return True
        verb = {intent.CANCEL: "cancel", intent.RESCHEDULE: "reschedule"}.get(found)
        if len(items) == 1:
            if verb:
                await self.wa.send_text(phone, f"Here's your booking — tap *{'Cancel Booking' if verb == 'cancel' else 'Reschedule'}* below.")
            await self._show_booking_detail(wa_id, phone, customer_id, str(items[0]["_id"]))
            return True
        await self._send_bookings_list(wa_id, phone, items, lead=f"Which booking do you want to {verb}? Tap one:" if verb else None)
        return True

    # -- the answers --

    def _chat_city(self) -> str:
        """The chat's city as the customer calls it, for answers outside a draft ("" when unknown)."""
        return getattr(self, "_current_display_city", "") or ""

    async def _send_texts(self, phone: str, messages: list[str] | str) -> None:
        for message in ([messages] if isinstance(messages, str) else messages):
            await self.wa.send_text(phone, message)

    async def _asked_city(self, text: str, served: list[str]) -> tuple[str | None, str | None]:
        """The city a question names: (a city customers can pick, None) or (None, a city nobody serves). Both None =
        no city named ("which cities do you serve?")."""
        hay = f" {intent.normalize(text)} "
        for city in sorted(served, key=len, reverse=True):
            if f" {intent.normalize(city)} " in hay:
                return city, None
        name, _usable = self._city_candidate("text", text)
        close = self._match_served(name, served) if name else None
        if close:
            return close, None
        rest = [t for t in intent.normalize(text).split() if t not in _CITY_QUESTION_WORDS]
        if 1 <= len(rest) <= 2 and not any(t in _NOT_A_CITY for t in rest) and all(t.isalpha() and len(t) >= 3 for t in rest):
            return None, " ".join(rest).title()
        return None, None

    async def _answer_cities(
        self, phone: str, name: str | None, text: str, served: list[str] | None = None, *, mid_flow: bool = False, current_city: str = "",
    ) -> tuple[str | None, bool]:
        """"Which cities do you serve?" / "Do you serve Noida?" — from the live list of cities customers can pick.
        Returns (the served city the question named, whether a coming-soon message with its own button was sent).
        An unserved city is kept as ONE coverage lead. `mid_flow`: a draft is open, so a plain-text coming-soon line
        (the button would restart the chat) and the caller re-offers the step."""
        served = served if served is not None else await public_cities(self.db)
        hit, other = await self._asked_city(text, served)
        if hit:
            line = f"Yes — we serve *{_short(hit, 40)}* ✅"
            if mid_flow and current_city and city_key(current_city) != city_key(hit):
                line += " Type *change city* to book there."
            await self.wa.send_text(phone, line)
            return hit, False
        if other:
            await self._save_city_lead(phone, name, other)
            if mid_flow:
                await self.wa.send_text(phone, f"We're not in {_short(other, 40)} yet — but we're coming soon! 🎉 We'll message you the day we launch.")
                return None, False
            await self._send_coming_soon(phone, other)
            return None, True
        if served:
            shown = ", ".join(served[:40]) + (" and more" if len(served) > 40 else "")
            await self.wa.send_text(phone, f"📍 *We Serve*\n{shown}\n\nTell me your city to check, or type *change city*.")
        else:
            await self.wa.send_text(phone, "We're launching soon — we'll message you the day we start. 🎉")
        return None, False

    async def _services_text(self, text: str, data: dict) -> list[str]:
        """What we offer, from the live catalogue as the customer's city sells it. A service named in the question gets
        its own "what's included"; otherwise one short list."""
        services = await self.services.find_all_no_paginate({"is_active": True}, sort_by="display_order", sort_order=1)
        if not services:
            return ["Services aren't available right now — please try again in a bit, or type *agent*."]
        named = intent.match_names(text, {str(s["_id"]): self._display_name(s) for s in services})
        if len(named) == 1:
            svc = next(s for s in services if str(s["_id"]) == named[0])
            about = " ".join(str(svc.get("description") or "").split())
            out = f"*{self._display_name(svc)}*" + (f" · {int(svc['duration_minutes'])} min" if svc.get("duration_minutes") else "")
            out += f"\n✅ {_short(about, 600)}" if about else "\nType *price* to see what it costs."
            return [out + "\n\nType *price* for prices, or *book* to start."]
        washes: dict[str, dict] = {}
        for s in services:
            if not s.get("is_addon"):
                washes.setdefault(s.get("variant_group") or str(s["_id"]), s)
        addons = [self._display_name(s) for s in services if s.get("is_addon")]
        city = data.get("city") or self._chat_city()
        head = "🧽 *Our Services*" + (f" · {_short(city, 40)}" if city and len(await public_cities(self.db)) >= 2 else "")
        rows = [
            f"• {self._display_name(s)}" + (f" · {int(s['duration_minutes'])} min" if s.get("duration_minutes") else "")
            for s in list(washes.values())[:12]
        ]
        blocks = [head + "\n" + "\n".join(rows)]
        if addons:
            blocks.append("*Add-Ons*\n" + ", ".join(dict.fromkeys(addons[:12])))
        blocks.append("Type *price* for prices, a service name for what's included, or *book* to start.")
        return intent.split_messages(blocks)

    async def _policy_text(self) -> str:
        """The cancellation policy, from the same admin-edited booking policy the website quotes."""
        from app.services.booking_service import CUSTOMER_CANCEL_LOCK_HOURS

        policy = await self.booking_service.policy_service.get_policy()
        hours = CUSTOMER_CANCEL_LOCK_HOURS

        def fee(key: str) -> str:
            value = int(policy.get(key) or 0)
            return f"₹{value}" if value else "Free"

        return (
            "❌ *Cancellation*\n"
            f"• More than {hours} hours before your slot: Free\n"
            f"• 1–{hours} hours before: {fee('cancellation_fee_1_to_4h')}\n"
            f"• Under 1 hour before: {fee('cancellation_fee_under_1h')}\n"
            f"• After the captain has left: {fee('cancellation_fee_after_captain_left')}\n"
            "Any charge goes through your Blussit wallet. To cancel or reschedule, type *my bookings*."
        )

    @staticmethod
    def _payment_text() -> str:
        return (
            "💳 *Payment*\n"
            "• Pay cash after the wash, or online (UPI / card) — you choose right after you book.\n"
            "• Prepaid offers and plans are paid online.\n"
            "You always see the final price before you confirm."
        )

    @staticmethod
    def _how_text() -> str:
        return (
            "🚗 *How It Works*\n"
            "1. Pick your vehicle and service\n"
            "2. Share your location 📍\n"
            "3. Choose a day and time\n"
            "4. A captain comes to your doorstep — share the service code with them\n"
            "5. Pay cash or online\n"
            "Type *book* to start."
        )

    def _help_text(self) -> str:
        return (
            "Here's what I can do right here 👇\n\n"
            "📅 *Book A Wash* — type *book*\n"
            "💰 *Prices* — type *price* (or *sedan price*)\n"
            "🧾 *Your bookings, cancel or reschedule* — type *my bookings*\n"
            "🎟 *Plans* — type *plan*\n"
            "👤 *A real person* — type *agent*"
        )

    async def _plan_views(self, customer_id: str) -> list[dict]:
        """The customer's own plans that can pay for a wash right now (the
        same usability the booking uses), as {name, left, last, plate}."""
        from app.services.subscription_service import UserSubscriptionService, pass_covers_rows

        out: list[dict] = []
        if not customer_id:
            return out
        try:
            views = await UserSubscriptionService(self.db).list_my_subscriptions(customer_id)
        except Exception:  # noqa: BLE001 — an answer without plan detail beats a broken chat
            logger.exception("Could not read the customer's plans for a WhatsApp question")
            return out
        for view in views:
            if view.get("customer_id") not in (None, customer_id) or not view.get("usable"):
                continue
            left = sum(int(r.get("remaining") or 0) for r in pass_covers_rows(view))
            if left < 1:
                continue
            out.append({"name": view.get("plan_name") or "Your plan", "left": left, "last": view.get("last_booking_day_label"),
                        "plate": view.get("registration_number")})
        return out

    async def _plan_buy_text(self, customer_id: str | None) -> str:
        """Plans are bought on the website, never in chat: a short friendly
        line and the link (login first, then the plans page)."""
        have = await self._plan_views(customer_id)
        text = (
            "🎟 Plans are bought on our website — it takes a minute:\n"
            f"{intent.plan_link()}\n\n"
            "Log in with this mobile number, pick your plan and pay securely. Your plan then works for bookings here too."
        )
        if have:
            first = have[0]
            text += (
                f"\n\nYou already have *{_short(first['name'], 40)}* with {first['left']} wash{'' if first['left'] == 1 else 'es'} left"
                " — tap *Book Now* and I'll use it."
            )
        return text

    async def _plan_status_text(self, customer_id: str) -> str:
        have = await self._plan_views(customer_id)
        if not have:
            return f"You don't have an active plan with washes left right now.\n\nTo buy or renew one: {intent.plan_link()}"
        lines = []
        for p in have[:5]:
            bits = f"{p['left']} wash{'' if p['left'] == 1 else 'es'} left"
            if p.get("plate"):
                bits += f" · {p['plate']}"
            if p.get("last"):
                bits += f" · book by {p['last']}"
            lines.append(f"🎟 *{_short(p['name'], 40)}* — {bits}")
        return "\n".join(lines) + f"\n\nTap *Book Now* and I'll use your plan for the wash. To renew or buy another: {intent.plan_link()}"

    async def _timing_text(self, data: dict, customer_id: str | None) -> str:
        center_id = await self._slot_center_id(data, customer_id)
        center = await self.booking_service.center_repo.find_by_id(center_id) if center_id else None
        start, end = (center or {}).get("working_hours_start"), (center or {}).get("working_hours_end")
        if start and end:
            return f"⏰ Our captains work between *{format_time_12h(start)}* and *{format_time_12h(end)}*. Pick any free slot when you book — holidays, if any, are shown there."
        return "⏰ Pick any free time slot when you book — I only show the times that are open."

    async def _area_text(self) -> str:
        cities = await public_cities(self.db)  # the names customers know — never a center's management name
        where = f" across {', '.join(cities[:6])}{' and more' if len(cities) > 6 else ''}" if cities else ""
        return (
            f"📍 We come to you — your home, office or society parking{where}. No need to visit us.\n"
            "Share your location pin when you book and I'll check your area."
        )

    # -- the price lookup: vehicle type -> service -> that service's price --
    # Stateless on purpose. Every row id carries its own context
    # (pt:<type>[:o], ps:<type>:<service|addons>[:o], pbook:<type>:<service>;
    # a trailing :o means the customer asked for OFFERS), so a price question
    # works from anywhere — at the menu, mid-booking, or before the number has
    # an account — and never changes the conversation state.

    async def _price_question(self, phone: str, text: str, offer: bool = False) -> None:
        """"price" / "offers": ask the vehicle type first, then the service —
        one short step each, never the whole catalogue in one message. A
        type already named ("sedan price") skips the first question."""
        types = await self._active_types()
        named = intent.match_names(text, {str(t["_id"]): t.get("name", "") for t in types})
        if len(named) == 1:
            await self._ask_price_service(phone, next(t for t in types if str(t["_id"]) == named[0]), offer)
        else:
            await self._ask_price_type(phone, offer)

    async def _price_question_mid_booking(self, phone: str, state: str | None, text: str, offer: bool = False) -> None:
        """A price question while a booking is being built: answer without
        derailing it — the same step is offered again right after (the caller)."""
        if intent.match_names(text, {str(t["_id"]): t.get("name", "") for t in await self._active_types()}):
            await self._send_prices(phone, None, text, offer=offer)  # that one vehicle's short list
        elif state in ("q_type", "q_service", "q_plan", "q_extras_ask", "q_extras"):
            await self.wa.send_text(phone, "The price is shown with each option below 👇")
        else:
            await self.wa.send_text(phone, "You'll see the final price before you confirm. Here's where we were 👇")

    async def _ask_price_type(self, phone: str, offer: bool = False) -> None:
        types = await self._active_types()
        if not types:
            await self.wa.send_text(phone, "Prices aren't available right now — please try again in a bit, or type *agent*.")
            return
        suffix = ":o" if offer else ""
        rows = [{"id": f"pt:{t['_id']}{suffix}", "title": _short(t.get("name", "Type"))} for t in types[:10]]
        body = "Which vehicle would you like today's offers for? 👇" if offer else "Which vehicle would you like prices for? 👇"
        await self.wa.send_list(phone, body, "Vehicle Type", rows)

    async def _price_addons(self, tid: str, is_bike: bool) -> list[dict]:
        services = await self.services.find_all_no_paginate({"is_active": True}, sort_by="display_order", sort_order=1)
        washes = self._washes_for(services, tid)
        return [
            s for s in services
            if s.get("is_addon") and (not s.get("vehicle_types") or tid in s["vehicle_types"])
            and (is_bike or not BookingService._BIKE_WORD.search(s.get("name") or ""))  # a bike extra is not a car one
            and addon_allowed(s, washes, tid)
        ]

    def _washes_for(self, services: list[dict], tid: str) -> dict[str, str]:
        """{id: name} of the washes on sale for a vehicle type — what an add-on rule is checked against."""
        return {
            str(s["_id"]): self._display_name(s) for s in services
            if not s.get("is_addon") and (not s.get("vehicle_types") or tid in s["vehicle_types"])
        }

    async def _ask_price_service(self, phone: str, vt: dict, offer: bool = False) -> None:
        tid = str(vt["_id"])
        name = vt.get("name") or "vehicle"
        options = await self._service_options(tid)
        addons = await self._price_addons(tid, bool(BookingService._BIKE_WORD.search(name)))
        if not options and not addons:
            await self.wa.send_text(phone, f"Sorry — no services are available for {name} right now.")
            await self._ask_price_type(phone, offer)
            return
        suffix = ":o" if offer else ""
        first_time = await self.booking_service._first_time_eligible(phone)
        rows = [
            {"id": f"ps:{tid}:{s['_id']}{suffix}", "title": _short(self._display_name(s)), "description": self._price_text(s, tid, first_time)}
            for s in options[: 9 if addons else 10]
        ]
        if addons:
            rows.append({"id": f"ps:{tid}:addons{suffix}", "title": "Add-Ons", "description": "Extras you can add to a wash"})
        await self.wa.send_list(phone, f"Which service for your {name}? Tap one to see its price 👇", "Choose Service", rows)

    async def _on_price_pick(self, wa_id: str, phone: str, convo: dict, value: str) -> None:
        parts = value.split(":")
        offer = parts[-1] == "o"
        if offer:
            parts = parts[:-1]
        if parts[0] == "ptypes":
            await self._ask_price_type(phone, offer)
            return
        vt = await self.vehicle_types.find_by_id(parts[1]) if len(parts) > 1 else None
        if not vt or not vt.get("is_active", True):
            await self.wa.send_text(phone, "That vehicle type isn't available any more — please pick again.")
            await self._ask_price_type(phone, offer)
            return
        pick = parts[2] if len(parts) > 2 else ""
        if parts[0] == "pt":
            await self._ask_price_service(phone, vt, offer)
        elif parts[0] == "ps":
            await self._send_service_price(phone, vt, pick, offer)
        elif parts[0] == "pbook":
            await self._price_book(wa_id, phone, convo, vt, pick)

    async def _send_service_price(self, phone: str, vt: dict, pick: str, offer: bool = False) -> None:
        tid = str(vt["_id"])
        type_name = vt.get("name") or "vehicle"
        suffix = ":o" if offer else ""
        first_time = await self.booking_service._first_time_eligible(phone)
        more = [{"id": f"pt:{tid}{suffix}", "title": "Other Service"}, {"id": f"ptypes{suffix}", "title": "Other Vehicle"}]
        if pick == "addons":
            addons = await self._price_addons(tid, bool(BookingService._BIKE_WORD.search(type_name)))
            washes = self._washes_for(await self.services.find_all_no_paginate({"is_active": True}), tid)

            def only_with(addon: dict) -> str:
                names = dict.fromkeys(washes[r["service_id"]] for r in addon.get("addon_rules") or [] if r.get("service_id") in washes)
                return f" (with {', '.join(names)})" if names else ""

            lines = [f"• {self._display_name(a)} — {self._price_text(a, tid, first_time)}{only_with(a)}" for a in addons[:12]]
            await self.wa.send_buttons(phone, f"*Add-Ons* · {type_name}\n" + ("\n".join(lines) or "No add-ons right now.") + "\n\nAdd these while booking.", more)
            return
        service = await self.services.find_by_id(pick)
        if not service or not service.get("is_active", True) or service.get("is_addon") or (service.get("vehicle_types") and tid not in service["vehicle_types"]):
            await self.wa.send_text(phone, "That service isn't available any more — please pick again.")
            await self._ask_price_service(phone, vt, offer)
            return
        group = service.get("variant_group")
        members = [service]
        if group:
            members = [m for m in await self.services.find_all_no_paginate({"is_active": True, "variant_group": group}) if not m.get("vehicle_types") or tid in m["vehicle_types"]] or [service]
            members.sort(key=self._variant_count)
        if len(members) > 1:
            body = "\n".join(f"• {m.get('name') or 'Service'} — {self._price_text(m, tid, first_time)}" for m in members)
        else:
            body = f"💰 {self._price_text(service, tid, first_time)}"
        foot = []
        if any(m.get("prepaid_only") for m in members):
            foot.append("Prepaid offers are confirmed once paid online.")
        # No distance-charge line here: it depends on where the customer is, so
        # it is shown with the booking summary once their location is known.
        if offer:
            foot.append("🏷 Have a coupon code? Tap *Have A Coupon Code* on the final summary.")
        text = f"*{self._display_name(service)}* · {type_name}\n{body}" + ("\n\n" + "\n".join(foot) if foot else "")
        await self.wa.send_buttons(phone, text, [{"id": f"pbook:{tid}:{service['_id']}", "title": "Book Now"}, *more])

    async def _price_book(self, wa_id: str, phone: str, convo: dict, vt: dict, service_id: str) -> None:
        """"Book Now" under a price: starts a booking with that vehicle and
        service already chosen — unless one is already being built."""
        customer_id = await self._live_customer_id(wa_id, convo.get("customer_id"))
        if not customer_id:
            # Remember the choice: once the name is in, the booking carries on
            # from it (see _resume_price_booking) instead of restarting.
            await self.wa.send_text(phone, "To book, please tell me your name 🙂")
            await self._set_state(wa_id, "collect_name", {"price_book": {"vt": str(vt["_id"]), "service": service_id}})
            return
        state, data = convo.get("state"), convo.get("data") or {}
        if state in _DRAFT_STATES:
            await self.wa.send_text(phone, "You're already booking a wash — just pick from the options below. 👇")
            await self._reoffer(wa_id, phone, customer_id, state, data)
            return
        await self._start_price_booking(wa_id, phone, customer_id, vt, service_id)

    async def _start_price_booking(self, wa_id: str, phone: str, customer_id: str, vt: dict, service_id: str) -> None:
        service = await self.services.find_by_id(service_id)
        if not service or not service.get("is_active", True):
            await self.wa.send_text(phone, "That service isn't available any more — please pick again.")
            await self._ask_price_service(phone, vt)
            return
        data = {"lines": [], "cur": {"vehicle_type": str(vt["_id"]), "type_name": vt.get("name") or "vehicle", "count": 1}}
        await self._set_state(wa_id, "q_service", data)
        await self._on_service(wa_id, phone, customer_id, data, "reply", f"svc:{service['_id']}")

    async def _resume_price_booking(self, wa_id: str, phone: str, customer_id: str, pending: dict | None) -> bool:
        """After a new customer's name: continue the booking they started from a
        price (vehicle + service already chosen). False → nothing to resume."""
        if not isinstance(pending, dict) or not pending.get("vt") or not pending.get("service"):
            return False
        vt = await self.vehicle_types.find_by_id(pending["vt"])
        if not vt or not vt.get("is_active", True):
            return False
        await self._start_price_booking(wa_id, phone, customer_id, vt, pending["service"])
        return True

    # -- the full price list (one vehicle's, used mid-booking) --

    async def _send_prices(self, phone: str, customer_id: str | None, text: str, offer: bool = False, city: str | None = None) -> None:
        """`city`: a city the customer named — its list at ITS prices (read from the center that covers it)."""
        keep = self.services.city
        try:
            if city:
                self.services.city = await price_city_of(self.db, city)
            messages = await self._price_messages(phone, text, offer=offer, city_label=city or "")
        finally:
            self.services.city = keep
        for message in messages:
            await self.wa.send_text(phone, message)

    async def _price_messages(self, phone: str, text: str = "", offer: bool = False, city_label: str = "") -> list[str]:
        """The live price list, grouped by vehicle type (display order). The
        numbers are BookingService.price_view's — what a booking would charge
        this customer (first-wash price when it applies, the struck MRP is
        display-only). One car type named in the text ("sedan ka rate")
        narrows it to that type. Split in two when over WhatsApp's cap."""
        types = await self._active_types()
        if not types:
            return ["Prices aren't available right now — please try again in a bit, or type *agent*."]
        named = intent.match_names(text, {str(t["_id"]): t.get("name", "") for t in types})
        if named:
            shown = [t for t in types if str(t["_id"]) in named]
        else:
            # Cars first: a bike type is listed only when asked for.
            cars = [t for t in types if not BookingService._BIKE_WORD.search(t.get("name") or "")]
            shown = cars or types
        services = await self.services.find_all_no_paginate({"is_active": True}, sort_by="display_order", sort_order=1)
        first_time = await self.booking_service._first_time_eligible(phone)

        def for_type(tid: str, addons: bool) -> list[dict]:
            return [s for s in services if bool(s.get("is_addon")) == addons and (not s.get("vehicle_types") or tid in s["vehicle_types"])]

        def line(s: dict, tid: str, from_: bool = False) -> str:
            view = BookingService.price_view(s, tid, first_time)
            out = f"• {self._display_name(s)} — {'from ' if from_ else ''}{intent.money(view['price'])}"
            if view["struck"]:
                out += f" (was {intent.money(view['struck'])})"
            extras = ["first wash"] if view["first_time"] else []
            if (s.get("offer_tag") or "").strip():
                extras.append(s["offer_tag"].strip())
            if s.get("prepaid_only"):
                extras.append("prepaid")
            return out + (f" · {' · '.join(extras)}" if extras else "")

        blocks = [("🏷 *Current Offers & Prices*" if offer else "💰 *Our Prices*") + (f" · {_short(city_label, 40)}" if city_label else "")]
        any_prepaid = any_first = False
        for t in shown:
            tid = str(t["_id"])
            groups: dict[str, list[dict]] = {}
            for s in for_type(tid, False):
                groups.setdefault(s.get("variant_group") or str(s["_id"]), []).append(s)
            rows = []
            for members in groups.values():
                low = min(members, key=self._variant_count)
                rows.append(line(low, tid, from_=len(members) > 1))
                any_prepaid = any_prepaid or any(m.get("prepaid_only") for m in members)
                any_first = any_first or BookingService.price_view(low, tid, first_time)["first_time"]
            if rows:
                blocks.append(f"*{t.get('name') or 'Vehicle'}*\n" + "\n".join(rows))
        is_bike_shown = any(BookingService._BIKE_WORD.search(t.get("name") or "") for t in shown)
        addon_prices: dict[str, tuple[dict, list[float]]] = {}
        for t in shown:
            tid = str(t["_id"])
            washes = self._washes_for(services, tid)
            for a in for_type(tid, True):
                if not addon_allowed(a, washes, tid):
                    continue
                if not is_bike_shown and BookingService._BIKE_WORD.search(a.get("name") or ""):
                    continue  # "Extra Bike Wash" is a bike add-on, not a car one
                addon_prices.setdefault(str(a["_id"]), (a, []))[1].append(BookingService.price_view(a, tid, first_time)["price"])
        addon_rows = [
            f"• {self._display_name(a)} — {'from ' if min(p) != max(p) else ''}{intent.money(min(p))}"
            for a, p in addon_prices.values()
        ]
        if addon_rows:
            blocks.append("*Add-Ons*\n" + "\n".join(addon_rows[:12]))
        foot = []
        if any_first:
            foot.append("First-wash prices apply to your first booking with us.")
        if any_prepaid:
            foot.append("Prepaid offers are confirmed once paid online.")
        if offer:
            foot.append("🏷 Have a coupon code? Tap *Have A Coupon Code* on the final summary.")
        if not named and len(shown) < len(types):
            foot.append("Bike prices: type *bike price*.")
        if foot:
            blocks.append("\n".join(foot))
        return intent.split_messages(blocks)

    # -- re-offering the current step --

    async def _reoffer(self, wa_id, phone, customer_id, state, data) -> None:
        """Sends the question the customer was on again (state and draft
        untouched), so an answered side question never leaves them without
        a next step."""
        try:
            if state in (None, "menu"):
                await self._send_menu(wa_id, phone)
            elif state in ("q_city", "await_city"):
                data.pop("city", None)
                await self._ask_city(wa_id, phone, data, data.get("then") or "type", force=True)
            elif state == "q_type":
                await self._start_type_step(wa_id, phone, customer_id, data)
            elif state == "q_service":
                await self._start_service_step(wa_id, phone, data)
            elif state == "q_plan":
                await self._start_plan_choice(wa_id, phone, customer_id, data, force=True)
            elif state == "q_extras_ask":
                await self._start_extras_ask(wa_id, phone, customer_id, data)
            elif state == "q_extras":
                await self._send_extras_list(wa_id, phone, data)
            elif state == "q_address":
                await self._start_address_step(wa_id, phone, customer_id, data)
            elif state == "await_location":
                await self._request_location(wa_id, phone, data)
            elif state == "await_addr_pincode":
                await self.wa.send_text(phone, "Please type the 6-digit area pincode.")
            elif state == "q_when":
                await self._start_when_step(wa_id, phone, data, quiet_holiday=True)
            elif state in ("confirm", "q_coupon"):
                await self._send_confirm(wa_id, phone, data, await self._visit_quote(customer_id, data))
            elif state == "booking_detail":
                await self._show_booking_detail(wa_id, phone, customer_id, data.get("booking_id", ""))
            elif state == "bookings_list":
                items = await self._live_bookings(customer_id)
                await (self._send_bookings_list(wa_id, phone, items) if items else self._send_menu(wa_id, phone))
            elif state == "resched_date":
                await self._offer_resched_days(wa_id, phone, data)
            elif state == "resched_slot":
                await self._on_resched_date(wa_id, phone, customer_id, data, "reply", f"rdate:{data.get('resched_date')}")
            elif state == "cancel_confirm":
                await self._on_booking_detail(wa_id, phone, customer_id, data, "reply", "bkact:cancel")
            else:
                await self._send_menu(wa_id, phone)
        except Exception:  # noqa: BLE001 — a failed re-offer must not turn an answer into an apology
            logger.exception("Could not re-offer the %s step", state)
            await self._send_menu(wa_id, phone)

    # -- menu ----------------------------------------------------------

    async def _send_menu(self, wa_id: str, phone: str) -> None:
        buttons = [{"id": "menu:book", "title": "📅 Book A Service"}, {"id": "menu:bookings", "title": "🧾 My Bookings"}]
        # A returning customer's fastest path: replay the last visit (same
        # vehicles, services and address) and only pick a new time.
        convo = await self.conversations.find_one({"wa_id": wa_id}) or {}
        if convo.get("customer_id") and await self._last_visit(convo["customer_id"]):
            buttons.insert(0, {"id": "menu:again", "title": "🔁 Book Again"})
        if len(buttons) < 3 and len(await public_cities(self.db)) >= 2:
            buttons.append({"id": "menu:city", "title": "🔄 Change City"})
        await self.wa.send_buttons(phone, "What would you like to do?", buttons)
        await self._set_state(wa_id, "menu", {})

    async def _on_menu(self, wa_id, phone, customer_id, data, kind, value):
        choice = value if kind == "reply" else f"menu:{value.lower()}" if kind == "text" else ""
        if choice in ("menu:book", "menu:book a service", "menu:book service", "menu:1"):
            await self._start_type_step(wa_id, phone, customer_id, {"lines": []})
        elif choice in ("menu:again", "menu:book again", "menu:repeat"):
            await self._book_again(wa_id, phone, customer_id, {"lines": []})
        elif choice in ("menu:bookings", "menu:my bookings", "menu:2"):
            items = await self._live_bookings(customer_id)
            if not items:
                await self.wa.send_text(phone, "You have no upcoming bookings. Tap *Book A Service* to make one!")
                await self._send_menu(wa_id, phone)
                return
            await self._send_bookings_list(wa_id, phone, items)
        else:
            # Free text that isn't a menu action = a question the bot
            # can't answer. Ping the admins (throttled per conversation —
            # see _ping_admins), keep the menu available, and let a human
            # pick it up in the inbox.
            courtesy = {"ok", "okay", "thanks", "thank you", "thx", "great", "good", "cool", "👍", "🙏", "yes", "no"}
            if kind == "text" and len(value.strip()) > 2 and value.strip().lower() not in courtesy:
                await self._ping_admins(wa_id, phone, value)
                await self.wa.send_text(
                    phone,
                    "I can help with *bookings*, *prices* and your *plan* right here — for anything else, "
                    "our team has been notified and will reply to you shortly. 👤",
                )
            await self._send_menu(wa_id, phone)

    # -- my bookings: readable list + per-booking actions --------------

    async def _service_names_for(self, booking: dict) -> str:
        names = []
        for sid in booking.get("service_ids") or []:
            svc = await self.booking_service.service_repo.find_by_id(sid)
            if svc:
                names.append(svc.get("name", ""))
        return ", ".join(n for n in names if n) or "Service"

    @staticmethod
    def _day_label(date_str) -> str:
        """"2026-10-30" -> "Fri 30 Oct" (a raw ISO date reads like a bug)."""
        try:
            return datetime.strptime(str(date_str)[:10], "%Y-%m-%d").strftime("%a %d %b")
        except ValueError:
            return str(date_str or "")

    @staticmethod
    def _fmt_date(booking: dict) -> str:
        d = booking.get("scheduled_date")
        try:
            return d.strftime("%a %d %b")
        except AttributeError:
            return str(d)[:10]

    async def _send_bookings_list(self, wa_id: str, phone: str, items: list[dict], lead: str | None = None) -> None:
        rows = []
        for b in items[:10]:
            names = await self._service_names_for(b)
            rows.append({
                "id": f"bk:{b['_id']}",
                "title": _short(f"{b['booking_number']} · {self._fmt_date(b)}"),
                "description": _short(f"{format_slot_12h(b.get('scheduled_slot'))} · {names} · {b.get('status', '').replace('_', ' ').title()}", 72),
            })
        await self.wa.send_list(phone, lead or "Your upcoming bookings — tap one for details:", "My Bookings", rows)
        await self._set_state(wa_id, "bookings_list", {})

    async def _on_bookings_list(self, wa_id, phone, customer_id, data, kind, value):
        if kind != "reply" or not value.startswith("bk:"):
            await self._nudge(wa_id, phone, "bookings_list", data, "Please tap a booking from the list above 👆", str(value))
            return
        await self._show_booking_detail(wa_id, phone, customer_id, value.split(":", 1)[1])

    async def _show_booking_detail(self, wa_id, phone, customer_id, booking_id: str) -> None:
        booking = await self.bookings.find_by_id(booking_id)
        if not booking or booking.get("customer_id") != customer_id:
            await self.wa.send_text(phone, "That booking isn't on your account any more.")
            await self._send_menu(wa_id, phone)
            return
        names = await self._service_names_for(booking)
        status = booking.get("status", "").replace("_", " ").title()
        lines = [
            f"🧾 *{booking['booking_number']}*",
            f"📌 Status: *{status}*",
            "",
            f"📅 {self._fmt_date(booking)} · ⏰ {format_slot_12h(booking.get('scheduled_slot'))}",
            f"🧽 {names}",
        ]
        vehicle = await self.vehicles.find_by_id(booking.get("vehicle_id", "")) if booking.get("vehicle_id") else None
        if vehicle:
            lines.append(f"🚗 {vehicle.get('brand', '')} {vehicle.get('model', '')} · {vehicle.get('registration_number', '')}".strip())
        # The booking's own snapshot first (spec 1.3) — a later edit of the
        # saved address doesn't move this booking.
        address = booking.get("address_snapshot") or (
            await self.addresses.find_by_id(booking.get("address_id", "")) if booking.get("address_id") else None
        )
        if address:
            addr_bits = ", ".join(x for x in (address.get("line1"), address.get("city"), address.get("pincode")) if x)
            lines.append(f"📍 {_short(addr_bits, 90)}")
        if booking.get("captain_id"):
            captain = await self.users.find_by_id(booking["captain_id"])
            if captain:
                lines.append(f"🧑‍🔧 Captain: {captain.get('full_name', 'Assigned')}")
        else:
            lines.append("🧑‍🔧 Captain: not assigned yet")
        lines.append(f"💰 {self._pay_text(booking)}")
        source = booking.get("source")
        if source and source != "app":
            lines.append(f"🏷 Booked via {'WhatsApp' if source == 'whatsapp' else 'our team'}")
        detail = "\n".join(lines)
        # An unpaid booking can't be rescheduled — paying is its next step.
        first = {"id": f"pay:online:{booking_id}", "title": "💳 Pay Now"} if booking.get("status") == "awaiting_payment" else {"id": "bkact:resched", "title": "🔁 Reschedule"}
        await self.wa.send_buttons(phone, detail, [
            first,
            {"id": "bkact:cancel", "title": "❌ Cancel Booking"},
            {"id": "bkact:back", "title": "⬅️ Back"},
        ])
        await self._set_state(wa_id, "booking_detail", {"booking_id": booking_id})

    @staticmethod
    def _pay_text(booking: dict) -> str:
        total = float(booking.get("total_amount") or 0)
        if total <= 0:
            return "Covered by your plan" if booking.get("payment_method") == "subscription" else "₹0"
        if booking.get("payment_status") == "paid":
            return f"₹{total:g} · paid ✅"
        if booking.get("status") == "awaiting_payment" or booking.get("prepaid_only"):
            return f"₹{total:g} · pay online"
        return f"₹{total:g} · pay after service"

    async def _on_booking_detail(self, wa_id, phone, customer_id, data, kind, value):
        if kind != "reply" or not value.startswith("bkact:"):
            await self._nudge(wa_id, phone, "booking_detail", data, "Tap one of the buttons above 👆", str(value))
            return
        action = value.split(":", 1)[1]
        if action == "back":
            await self._send_menu(wa_id, phone)
            return
        booking = await self.bookings.find_by_id(data.get("booking_id", ""))
        if not booking or booking.get("customer_id") != customer_id:
            await self._send_menu(wa_id, phone)
            return
        if action == "cancel":
            # What the website's cancel dialog shows first (the same
            # cancellation_charge_preview): the charge, the plan wash and the
            # wallet effect — a customer never learns the price AFTER.
            note = ""
            try:
                preview = await self.booking_service.cancellation_charge_preview(data["booking_id"], customer_id, "customer", None)
            except AppException:
                preview = None
            if preview:
                if not preview.get("can_cancel"):
                    await self.wa.send_text(phone, f"{preview.get('refusal') or 'This booking can no longer be cancelled.'}")
                    await self._show_booking_detail(wa_id, phone, customer_id, data["booking_id"])
                    return
                note = self._cancel_note(preview)
            await self.wa.send_buttons(
                phone,
                f"Cancel booking *{booking['booking_number']}* ({self._fmt_date(booking)} · {format_slot_12h(booking.get('scheduled_slot'))})?"
                + (f"\n\n{note}" if note else ""),
                [{"id": "cxl:yes", "title": "Yes, Cancel It"}, {"id": "cxl:no", "title": "Keep Booking"}],
            )
            await self._set_state(wa_id, "cancel_confirm", data)
            return
        # Reschedule — same policy checks as the website, enforced by
        # BookingService.reschedule_booking at the end of this flow.
        data["resched_center_id"] = booking["service_center_id"]
        await self._offer_resched_days(wa_id, phone, data)

    @staticmethod
    def _cancel_note(preview: dict) -> str:
        """The cancel dialog's money lines, from cancellation_charge_preview."""
        out = []
        amount = float(preview.get("amount") or 0)
        if amount > 0:
            out.append(f"⚠️ Cancelling now costs ₹{amount:g}, taken from your Blussit wallet.")
        if preview.get("plan_wash_forfeited_count"):
            out.append("🎟 This plan wash will be used up.")
        elif preview.get("plan_wash_returned"):
            out.append("🎟 Your plan wash goes back to your plan.")
        credit = float(preview.get("wallet_credit") or 0)
        if credit > 0:
            out.append(f"👛 ₹{credit:g} of your wallet balance goes back to your wallet.")
        refund = float(preview.get("refund_due") or 0)
        if refund > 0:
            out.append(f"💸 ₹{refund:g} you paid will be refunded after we review it.")
        return "\n".join(out)

    async def _offer_resched_days(self, wa_id, phone, data, quiet_note: str | None = None) -> None:
        """The next days with a free slot — holiday days skipped, and said
        so (the website's slot picker greys them out the same way)."""
        center_id = data["resched_center_id"]
        days, notes, _ = await self._scan_days(center_id, want_days=3)
        if not days:
            await self.wa.send_text(phone, (quiet_note or (notes[0] if notes else "There's no free day coming up 😔")) + "\n\nType *hi* for the menu.")
            await self._set_state(wa_id, None, {})
            return
        buttons = [{"id": f"rdate:{d['date']}", "title": d["short_label"]} for d in days[:3]]
        lead = quiet_note or (notes[0] if notes else None)
        await self.wa.send_buttons(phone, (f"{lead}\n\n" if lead else "") + "Pick the new day:", buttons)
        await self._set_state(wa_id, "resched_date", data)

    async def _on_resched_date(self, wa_id, phone, customer_id, data, kind, value):
        if kind != "reply" or not value.startswith("rdate:"):
            await self._nudge(wa_id, phone, "resched_date", data, "Please pick the new day using the buttons above 👆", str(value))
            return
        data["resched_date"] = value.split(":", 1)[1]
        try:
            slots = await self.booking_service.available_slots(data["resched_center_id"], data["resched_date"])
        except AppException as exc:
            await self.wa.send_text(phone, f"{exc.message}")
            await self._offer_resched_days(wa_id, phone, data)
            return
        if slots and all(x.get("holiday") for x in slots):
            note = await self._holiday_note(data["resched_center_id"], data["resched_date"], slots[0]["key"])
            await self._offer_resched_days(wa_id, phone, data, quiet_note=note)
            return
        open_slots = [x for x in slots if x["status"] != "full"]
        if not open_slots:
            await self._offer_resched_days(wa_id, phone, data, quiet_note="That day is fully booked 😔 — pick another day.")
            return
        rows = [{"id": f"rslot:{x['key']}", "title": format_slot_12h(x["key"]),
                 "description": "Available" if x["status"] == "available" else f"Only {x['remaining']} spot(s) left"}
                for x in open_slots[:10]]
        await self.wa.send_list(phone, "Pick the new time slot:", "New Slot", rows)
        await self._set_state(wa_id, "resched_slot", data)

    async def _on_resched_slot(self, wa_id, phone, customer_id, data, kind, value):
        if kind != "reply" or not value.startswith("rslot:"):
            await self._nudge(wa_id, phone, "resched_slot", data, "Please pick a time slot from the list above 👆", str(value))
            return
        slot = value.split(":", 1)[1]
        try:
            updated = await self.booking_service.reschedule_booking(
                data["booking_id"],
                BookingRescheduleRequest(scheduled_date=datetime.strptime(data["resched_date"], "%Y-%m-%d"), scheduled_slot=slot),
                actor_id=customer_id,
                actor_role="customer",
            )
        except HolidayException as exc:
            await self._offer_resched_days(wa_id, phone, data, quiet_note=friendly_refusal(exc))
            return
        except AppException as exc:
            # The booking is unchanged — say so and keep its page open so
            # the customer can pick another time or cancel.
            await self.wa.send_text(phone, f"Couldn't reschedule: {exc.message}\nYour booking is unchanged.")
            await self._show_booking_detail(wa_id, phone, customer_id, data.get("booking_id", ""))
            return
        await self._set_state(wa_id, None, {})
        await self.wa.send_text(
            phone,
            f"✅ Rescheduled!\n\n🧾 *{updated['booking_number']}*\n📅 {self._day_label(data['resched_date'])} · {format_slot_12h(slot)}\n\n"
            "Your captain will see the new time. Type *my bookings* to review it, or *hi* for the menu.",
        )

    async def _on_cancel_confirm(self, wa_id, phone, customer_id, data, kind, value):
        if kind != "reply" or not value.startswith("cxl:"):
            await self._nudge(wa_id, phone, "cancel_confirm", data, "Tap *Yes, Cancel It* or *Keep Booking* above 👆", str(value))
            return
        if value == "cxl:no":
            await self._show_booking_detail(wa_id, phone, customer_id, data.get("booking_id", ""))
            return
        booking = await self.bookings.find_by_id(data.get("booking_id", "")) or {}
        try:
            result = await self.booking_service.cancel_booking(
                data["booking_id"], BookingCancelRequest(reason="Cancelled by customer via WhatsApp"),
                actor_id=customer_id, actor_role="customer",
            )
        except AppException as exc:
            await self.wa.send_text(phone, f"Couldn't cancel: {exc.message}\nYour booking is unchanged.")
            await self._show_booking_detail(wa_id, phone, customer_id, data.get("booking_id", ""))
            return
        await self._set_state(wa_id, None, {})
        wallet_line = ((result or {}).get("wallet") or {}).get("wallet_line")
        which = f" *{booking['booking_number']}* ({self._fmt_date(booking)} · {format_slot_12h(booking.get('scheduled_slot'))})" if booking.get("booking_number") else ""
        await self.wa.send_text(
            phone,
            f"✅ Booking{which} is cancelled." + (f"\n{wallet_line}" if wallet_line else "") + "\nType *hi* any time to book again.",
        )

    # -- vehicles: type → service, single booking ------------------------
    #
    # Quick-booking model (2026-09): no saved vehicles, no plate, no
    # brand/model. WhatsApp takes one vehicle per booking, deliberately:
    # the web app/manager portal can still create multi-vehicle visits.

    @staticmethod
    def _variant_count(service: dict) -> int:
        m = re.search(r"\d+", service.get("variant_label") or "")
        return int(m.group()) if m else 1

    @staticmethod
    def _price_for(service: dict, vehicle_type: str) -> float:
        return float((service.get("vehicle_type_prices") or {}).get(vehicle_type, service.get("price") or 0))

    @staticmethod
    def _price_text(service: dict, vehicle_type: str, first_time: bool) -> str:
        """One list-row line from the admin's own fields — price for this
        vehicle type (first-wash price when it applies), the struck MRP,
        the offer tag and the prepaid rule. Same numbers the website shows."""
        view = BookingService.price_view(service, vehicle_type, first_time)
        parts = [f"₹{view['price']:g}" + (f" (was ₹{view['struck']:g})" if view["struck"] else "")]
        if view["first_time"]:
            parts.append("first wash")
        tag = (service.get("offer_tag") or "").strip()
        if tag:
            parts.append(tag)
        if service.get("prepaid_only"):
            parts.append("prepaid")
        return _short(" · ".join(parts), 72)

    @staticmethod
    def _display_name(service: dict) -> str:
        name = service.get("name") or "Service"
        return name.split("(")[0].strip() if service.get("variant_group") else name

    # -- which city: asked first, once washes are offered in more than one --

    async def _city_for(self, data: dict, customer_id: str | None, convo_city: str | None = None) -> str:
        """The chat's chosen city; the only served city; the one picked at first contact; else the one saved on the account."""
        if data.get("city"):
            return data["city"]
        served = await public_cities(self.db)
        if len(served) == 1:
            return served[0]
        for candidate in (convo_city, await self._saved_city(customer_id)):
            match = next((c for c in served if candidate and city_key(c) == city_key(candidate)), None)
            if match:
                return match
            parts = legacy_city_parts(candidate, served) if candidate else []
            if len(parts) == 1:
                return parts[0]
        return ""

    async def _pricing_for(self, data: dict, display: str) -> str:
        """The city whose price sheet the chat reads: the one stored with the draft's city, else what the customer's
        city name means (Noida -> Delhi/NCR). A name nobody covers passes through unchanged."""
        if not display:
            return ""
        if data.get("city") == display and data.get("price_city"):
            return data["price_city"]
        return await price_city_of(self.db, display)

    async def _apply_city(self, data: dict, display: str, pricing: str | None = None) -> None:
        """The chat's city: `display` is the customer's own word for it (kept everywhere they read or the CRM shows),
        `pricing` the city whose sheet prices it."""
        pricing = pricing or await price_city_of(self.db, display)
        data["city"], data["price_city"] = display, pricing
        self.services.city = pricing

    @staticmethod
    def _city_in_text(center: dict, text: str) -> str:
        """A city this center covers named inside free text ("Sector 62, Noida", a shared place name), longest name
        first so "Greater Noida" is not read as "Noida". "" = none."""
        haystack = f" {intent.normalize(text)} "
        for name in sorted(display_cities(center), key=len, reverse=True):
            key = intent.normalize(name)
            if key and f" {key} " in haystack:
                return name
        return ""

    async def _saved_city(self, customer_id: str | None) -> str:
        user = await self.users.find_by_id(customer_id) if customer_id else None
        return str((user or {}).get("preferred_city") or "")

    async def _known_city(self, wa_id: str, data: dict) -> str:
        """A SERVED city this chat or customer already confirmed — in the draft, at first contact, or saved on the
        account. "" only when it is truly unknown: that is the one time the bot asks."""
        if data.get("city"):
            return data["city"]
        # Only a city customers can pick counts: an old tag that is a center's management name ("Delhi/NCR", once the
        # center covers named cities) is asked ONCE and replaced by the answer — never looped.
        served = await public_cities(self.db)
        convo = await self.conversations.find_one({"wa_id": wa_id}) or {}
        for candidate in (convo.get("city"), await self._saved_city(convo.get("customer_id"))):
            match = next((c for c in served if candidate and city_key(c) == city_key(candidate)), None)
            if match:
                return match
            # An old combined tag naming exactly ONE city customers can pick is that city; naming 2+ is asked once.
            parts = legacy_city_parts(candidate, served) if candidate else []
            if len(parts) == 1:
                return parts[0]
        return ""

    async def _tag_city(self, wa_id: str, city: str, customer_id: str | None = None) -> None:
        """Keep every city tag on this chat and customer in step with the city the booking really is in (inbox badge,
        CRM filters, the next booking's default)."""
        if not city:
            return
        await self.conversations.update_one(
            {"wa_id": wa_id}, {"$set": {"city": city, "city_asked": True, "city_pending": False}, "$setOnInsert": {"wa_id": wa_id}}, upsert=True,
        )
        if not customer_id:
            customer_id = ((await self.conversations.find_one({"wa_id": wa_id}, {"customer_id": 1})) or {}).get("customer_id")
        if customer_id:
            await self.users.update_by_id(customer_id, {"preferred_city": city})

    async def _ask_city(self, wa_id, phone, data, then: str, force: bool = False) -> bool:
        """True = the question went out and the caller stops here. With one served city there is nothing to choose, and a
        city already confirmed (draft, first contact, account) is never asked again — `force` is only for the customer
        explicitly changing it, or a typed non-answer to the question that is already open."""
        served = await public_cities(self.db)
        if len(served) < 2:
            return False
        if not force:
            known = await self._known_city(wa_id, data)
            if known:
                await self._apply_city(data, known)
                return False
        data["then"] = then
        if not force:
            # An old combined tag ("Noida/Greater Noida") that names 2+ cities customers can pick: ask ONCE, between
            # just those, instead of the whole list.
            parts = await self._legacy_choices(wa_id, data, served)
            if len(parts) >= 2:
                rows = [{"id": f"city:{c}", "title": _short(c)} for c in parts[:10]]
                await self.wa.send_list(phone, "Which one are you in? 📍", "Choose City", rows)
                await self._set_state(wa_id, "q_city", data)
                return True
        await self._send_city_list(phone, "Which city are you in? 📍")
        await self._set_state(wa_id, "q_city", data)
        return True

    async def _on_city(self, wa_id, phone, customer_id, data, kind, value):
        typed = str(value).split(":", 1)[1] if kind == "reply" and str(value).startswith("city:") else str(value)
        then = data.get("then") or "type"
        if kind == "reply" and typed == "change":  # "Choose Another City" under the coming-soon message
            data.pop("city", None)
            if not await self._ask_city(wa_id, phone, data, then, force=True):
                await self._start_type_step(wa_id, phone, customer_id, data)
            return
        if typed == "other":
            await self.wa.send_text(phone, "Please type your city name.")
            await self._set_state(wa_id, "await_city", data)
            return
        if kind == "reply" and typed.startswith("more:"):  # the next page of the city list
            tail = typed.split(":", 1)[1]
            await self._send_city_list(phone, "Which city are you in? 📍", int(tail) if tail.isdigit() else 0)
            data["then"] = then
            await self._set_state(wa_id, "q_city", data)
            return
        served = await public_cities(self.db)
        name, usable = self._city_candidate("text" if kind in ("text", "reply") else kind, typed)
        match = next((c for c in served if city_key(c) == city_key(typed)), None) or (self._match_served(name, served) if name else None)
        if not match and name:
            match = await self._typed_management_city(name)
        if not match and kind == "text" and intent.detect_intent(typed) == intent.CITIES:
            # "Which cities do you serve?" / "Do you serve Bhopal?" at the city question: answered, then asked again.
            user = await self.users.find_by_id(customer_id) if customer_id else None
            match, sent = await self._answer_cities(phone, (user or {}).get("full_name"), typed, served)
            if not match:
                data["then"] = then
                if sent:
                    await self._set_state(wa_id, "await_city", data)
                else:
                    data.pop("city", None)
                    await self._ask_city(wa_id, phone, data, then, force=True)
                return
        if match:
            await self._apply_city(data, match)
            await self._tag_city(wa_id, match, customer_id)
            then = data.pop("then", "type")
            if then == "resume":
                await self._resume_after_city(wa_id, phone, customer_id, data, match)
            elif then == "service":
                await self._start_service_step(wa_id, phone, data)
            else:
                await self._start_type_step(wa_id, phone, customer_id, data)
            return
        if not usable:  # a greeting, a service word, an emoji…: the same city list again, never the booking
            data.pop("city", None)
            if not await self._ask_city(wa_id, phone, data, then, force=True):
                await self._start_type_step(wa_id, phone, customer_id, data)
            return
        user = await self.users.find_by_id(customer_id) if customer_id else None
        city = name.title()
        await self._save_city_lead(phone, (user or {}).get("full_name"), city)
        data["then"] = then
        await self._set_state(wa_id, "await_city", data)
        await self._send_coming_soon(phone, city)

    _CHANGE_CITY_WORDS = {"city", "change city", "change my city", "city change", "choose city", "change the city"}

    @classmethod
    def _is_change_city(cls, kind: str, value) -> bool:
        if kind == "reply":
            return str(value) in ("bk:city", "menu:city")
        return kind == "text" and (
            " ".join(str(value).lower().split()) in cls._CHANGE_CITY_WORDS or intent.detect_intent(str(value)) == intent.CHANGE_CITY
        )

    async def _change_city(self, wa_id, phone, customer_id, state, data) -> None:
        """Re-opens the served-city list; the answer resumes this same booking (see _resume_after_city)."""
        served = await public_cities(self.db)
        if len(served) < 2:
            await self.wa.send_text(phone, f"We only serve {served[0] if served else 'one city'} right now — you're all set. 👍")
            await self._reoffer(wa_id, phone, customer_id, state, data)
            return
        if data.get("center_id") and data.get("date") and data.get("slot") and customer_id:
            await self.booking_service.release_hold(customer_id, data["center_id"], data["date"], data["slot"])
            data.pop("date", None), data.pop("slot", None)
        data["resume"] = state if state in _DRAFT_STATES else None
        data.pop("city", None)
        await self._ask_city(wa_id, phone, data, "resume", force=True)

    async def _resume_after_city(self, wa_id, phone, customer_id, data, city: str) -> None:
        """Back to the booking where it was. Anything already priced is re-priced: the vehicle stays, the service is
        picked again from the new city's list, and the address (it decides the team) is asked again."""
        resume = data.pop("resume", None)
        lines = data.get("lines") or []
        if resume in (None, "menu", "q_type", "q_service") or not (lines or data.get("cur")):
            if resume == "q_service" and data.get("cur"):
                await self._start_service_step(wa_id, phone, data)
            else:
                await self._start_type_step(wa_id, phone, customer_id, data)
            return
        first = lines[0] if lines else (data.get("cur") or {})
        keep = {"vehicle_type": first.get("vehicle_type"), "type_name": first.get("type_name"), "count": first.get("count") or 1}
        for key in ("lines", "date", "slot", "center_id", "center_name", "address_id", "address_label", "coupon_code", "latitude", "longitude", "addr_line1"):
            data.pop(key, None)
        data["cur"] = keep if keep["vehicle_type"] else {}
        await self.wa.send_text(phone, f"Booking for {city} ✅ Prices are {city} prices — please pick your service again.")
        if data["cur"]:
            await self._start_service_step(wa_id, phone, data)
        else:
            await self._start_type_step(wa_id, phone, customer_id, data)

    async def _start_type_step(self, wa_id, phone, customer_id, data):
        data.pop("strikes", None)
        data.pop("cur", None)
        if await self._ask_city(wa_id, phone, data, "type"):
            return
        types = await self.vehicle_types.find_all_no_paginate({"is_active": True}, sort_by="display_order", sort_order=1)
        prompt = "What are we washing? Pick the vehicle type:"
        # The city is never asked again once known — it is shown, with a way to change it.
        if len(await public_cities(self.db)) >= 2 and data.get("city"):
            rows = [{"id": f"vt:{t['_id']}", "title": _short(t.get("name", "Type"))} for t in types[:9]]
            rows.append({"id": "bk:city", "title": "🔄 Change City", "description": _short(f"Now: {data['city']}", 72)})
            prompt += f"\n📍 Booking for {_short(data['city'], 40)}"
        else:
            rows = [{"id": f"vt:{t['_id']}", "title": _short(t.get("name", "Type"))} for t in types[:10]]
        await self.wa.send_list(phone, prompt, "Vehicle Type", rows)
        await self._set_state(wa_id, "q_type", data)

    async def _on_type(self, wa_id, phone, customer_id, data, kind, value):
        if kind != "reply" or not value.startswith("vt:"):
            await self._nudge(wa_id, phone, "q_type", data, "Please pick the vehicle type from the list above 👆", str(value))
            return
        vt = await self.vehicle_types.find_by_id(value.split(":", 1)[1])
        if not vt or not vt.get("is_active", True):
            await self.wa.send_text(phone, "That type isn't available any more — please pick again.")
            await self._start_type_step(wa_id, phone, customer_id, data)
            return
        name = vt.get("name") or "vehicle"
        data["cur"] = {"vehicle_type": str(vt["_id"]), "type_name": name, "count": 1}
        await self._start_service_step(wa_id, phone, data)

    async def _service_options(self, vt: str | None) -> list[dict]:
        """The services offered for a vehicle type, in the website's card
        order, read fresh each time — an admin's price/offer edit shows in
        the very next chat."""
        services = await self.services.find_all_no_paginate({"is_active": True}, sort_by="display_order", sort_order=1)
        eligible = [s for s in services if not s.get("is_addon") and (not s.get("vehicle_types") or vt in s["vehicle_types"])]
        # One row per product: bike-wash variants ("1 bike"… "4 bikes")
        # collapse to the smallest — the count already asked decides the rest.
        groups: dict[str, dict] = {}
        for s in eligible:
            key = s.get("variant_group") or str(s["_id"])
            if key not in groups or self._variant_count(s) < self._variant_count(groups[key]):
                groups[key] = s
        return list(groups.values())[:10]

    async def _start_service_step(self, wa_id, phone, data):
        data.pop("strikes", None)
        if await self._ask_city(wa_id, phone, data, "service"):
            return
        cur = data.get("cur") or {}
        vt = cur.get("vehicle_type")
        options = await self._service_options(vt)
        if not options:
            await self.wa.send_text(phone, "Sorry — no services are available for this vehicle type right now. Type *hi* to start over.")
            await self._set_state(wa_id, None, {})
            return
        first_time = await self.booking_service._first_time_eligible(phone)
        rows = []
        for s in options:
            rows.append({
                "id": f"svc:{s['_id']}",
                "title": _short(self._display_name(s)),
                "description": self._price_text(s, vt, first_time),
            })
        who = f"your {cur.get('type_name', 'vehicle')}"
        await self.wa.send_list(phone, f"Which service for {who}?", "Choose Service", rows)
        await self._set_state(wa_id, "q_service", data)

    async def _build_line(self, cur: dict, service: dict) -> dict:
        """A booking line from a type, a count and the chosen service —
        mirrors the website's QuickBookFlow line maths."""
        vt = cur["vehicle_type"]
        count = int(cur.get("count") or 1)
        is_bike = bool(BookingService._BIKE_WORD.search(cur.get("type_name") or ""))
        service_ids = [str(service["_id"])]
        quantities: dict[str, int] = {}
        subtotal = self._price_for(service, vt)
        name = service.get("name") or "Service"
        quantity = count
        if is_bike and count > 1:
            quantity = 1
            exact = None
            group = service.get("variant_group")
            if group:
                for s in await self.services.find_all_no_paginate({"is_active": True, "variant_group": group}):
                    if self._variant_count(s) == count:
                        exact = s
            if exact:
                service_ids = [str(exact["_id"])]
                subtotal = self._price_for(exact, vt)
                name = exact.get("name") or name
            else:
                addons = await self.services.find_all_no_paginate({"is_active": True, "is_addon": True})
                add_bike = next((a for a in addons if BookingService._BIKE_WORD.search(a.get("name", "")) and "polish" not in a.get("name", "").lower() and addon_allowed(a, service_ids, vt)), None)
                extra = count - self._variant_count(service)
                if add_bike and extra > 0:
                    service_ids.append(str(add_bike["_id"]))
                    quantities[str(add_bike["_id"])] = extra
                    subtotal += self._price_for(add_bike, vt) * extra
                elif not add_bike:
                    quantity = count  # no per-bike line in the catalogue: N separate bookings
        return {
            "vehicle_type": vt,
            "type_name": cur.get("type_name") or "Vehicle",
            "count": count,
            "quantity": quantity,
            "service_ids": service_ids,
            "service_quantities": quantities,
            "service_name": self._display_name({"name": name, "variant_group": service.get("variant_group")}) if quantity > 1 else name,
            "subtotal": round(subtotal * quantity, 2),
        }

    @staticmethod
    def _lines_summary(lines: list[dict]) -> str:
        out = []
        for line in lines:
            count = int(line.get("count") or 1)
            prefix = f"{count} × " if count > 1 else ""
            if line.get("plan_covered"):
                # The plan pays for the wash itself; add-ons are listed apart.
                out.append(f"• {prefix}{line['type_name']} · {line['service_name']} — Covered by plan")
            else:
                # The extras (if any) are listed on their own lines below.
                base = round(float(line["subtotal"]) - sum(float(e["amount"]) for e in line.get("extras") or []), 2)
                out.append(f"• {prefix}{line['type_name']} · {line['service_name']} — ₹{base:g}")
            for extra in line.get("extras") or []:
                qty = f" ×{int(extra['qty'])}" if int(extra.get("qty") or 1) > 1 else ""
                out.append(f"   ➕ {extra['name']}{qty} — ₹{float(extra['amount']):g}")
        return "\n".join(out)

    async def _on_service(self, wa_id, phone, customer_id, data, kind, value):
        if kind != "reply" or not value.startswith("svc:"):
            await self._nudge(wa_id, phone, "q_service", data, "Please pick a service from the list above 👆", str(value))
            return
        service = await self.services.find_by_id(value.split(":", 1)[1])
        if not service or not service.get("is_active"):
            await self.wa.send_text(phone, "That service isn't available any more — please pick another.")
            await self._start_service_step(wa_id, phone, data)
            return
        cur = data.get("cur") or {}
        if not cur.get("vehicle_type"):
            await self._start_type_step(wa_id, phone, customer_id, data)
            return
        line = await self._build_line(cur, service)
        data["lines"] = [line]
        data["cur"] = {
            "vehicle_type": line["vehicle_type"],
            "type_name": line["type_name"],
            "count": line.get("count") or 1,
        }
        await self._start_plan_choice(wa_id, phone, customer_id, data)

    # -- plans: "Use My Plan" -----------------------------------------------
    #
    # The customer's plans are read through UserSubscriptionService (the
    # same views the website's plan lists use) and judged by the SAME
    # pass_usability rules: standard car-bound / type passes, society and
    # custom multi-car passes, a pass inside its Last Booking Day extension
    # are usable; a scheduled renewal, an exhausted or ended pass is not.
    # The chosen pass is named on the booking line exactly like the website
    # names it (subscription_id, plus the car for a car-bound one), so quote
    # and booking consume it through the one BookingService path — no
    # payment link, the wash goes back on cancel.

    async def _plan_options(self, customer_id: str, line: dict) -> tuple[list[dict], str | None]:
        """(usable plans for this line, one note about a plan that matches
        but can't be used). Own plans only — list_my_subscriptions is keyed
        by the customer id."""
        from app.services.subscription_service import UserSubscriptionService, pass_covers_rows

        views = await UserSubscriptionService(self.db).list_my_subscriptions(customer_id)
        wanted = set(line.get("service_ids") or [])
        vehicle_type = line.get("vehicle_type")
        usable: list[dict] = []
        blocked: list[dict] = []
        cars: dict[str, dict | None] = {}
        for view in views:
            if view.get("customer_id") not in (None, customer_id):
                continue
            rows = [r for r in pass_covers_rows(view) if r.get("service_id") in wanted]
            if not rows:
                continue
            car_id = view.get("vehicle_id") or None
            if car_id and car_id not in cars:
                cars[car_id] = await self.vehicles.find_by_id(car_id)
            pass_type = (cars.get(car_id) or {}).get("vehicle_type") if car_id else view.get("vehicle_type")
            if (pass_type or view.get("vehicle_type")) != vehicle_type:
                continue
            left = sum(int(r.get("remaining") or 0) for r in rows)
            name = view.get("plan_name") or "Your plan"
            if view.get("usable") and left >= 1:
                usable.append({
                    "id": str(view.get("id") or view.get("_id")), "name": name, "left": left,
                    "last_label": view.get("last_booking_day_label"), "last_day": view.get("last_bookable_day"),
                    "vehicle_id": car_id, "plate": view.get("registration_number"),
                    "_sort": (bool(car_id), -left, str(view.get("usable_until") or "9999"), str(view.get("id") or "")),
                })
            elif view.get("unusable_reason") not in (None, "Cancelled", "Refunded"):
                blocked.append({"name": name, "reason": view["unusable_reason"], "until": str(view.get("usable_until") or "9999"),
                                "scheduled": view.get("effective_status") == "scheduled"})
        usable.sort(key=lambda o: o["_sort"])
        note = None
        if not usable:
            # A usable plan that is for ANOTHER car type / wash: say what it
            # covers instead of silently offering nothing.
            service = UserSubscriptionService(self.db)
            fit = await service.plan_fit_note(views, vehicle_type, list(wanted))
            note = f"ℹ️ {fit}" if fit else None
        if not usable and blocked and not note:
            # A plan that ended long ago is history, not news.
            cutoff = (now_ist() - timedelta(days=30)).isoformat()
            recent = [b for b in blocked if b["scheduled"] or b["until"] >= cutoff]
            if recent:
                pick = next((b for b in recent if b["scheduled"]), max(recent, key=lambda b: b["until"]))
                note = f"ℹ️ {pick['name']}: {pick['reason']}. This wash is at the normal price."
        return usable, note

    async def _start_plan_choice(self, wa_id, phone, customer_id, data, force: bool = False) -> None:
        """After the service is picked: offer the customer's usable plan(s)
        for it, else go straight on to the day."""
        line = (data.get("lines") or [None])[0]
        if not line:
            await self._start_type_step(wa_id, phone, customer_id, {"lines": []})
            return
        for key in ("subscription_id", "plan_vehicle_id", "plan_declined", "plan_name", "plan_last_day", "plan_last_label"):
            line.pop(key, None)
        data.pop("plan_options", None)
        options: list[dict] = []
        note = None
        if int(line.get("quantity") or 1) == 1:
            try:
                options, note = await self._plan_options(customer_id, line)
            except Exception:  # noqa: BLE001 — no plan offer beats a broken chat
                logger.exception("Could not read the customer's plans for the WhatsApp booking")
        if not options:
            if note and not force:
                await self.wa.send_text(phone, note)
            await self._start_when_step(wa_id, phone, data)
            return
        data["plan_options"] = [o["id"] for o in options]
        none_row = {"id": "plan:none", "title": "Pay Normal Price"}
        if len(options) == 1:
            o = options[0]
            last = f" · Last Booking Day: {o['last_label']}" if o.get("last_label") else ""
            await self.wa.send_buttons(
                phone,
                f"🎟 *{_short(o['name'], 60)}* — {o['left']} wash{'' if o['left'] == 1 else 'es'} left{last}\n\nUse it for this wash?",
                [{"id": f"plan:{o['id']}", "title": "Use My Plan"}, none_row],
            )
        else:
            rows = []
            for o in options[:9]:
                bits = [f"{o['left']} left"]
                if o.get("plate"):
                    bits.append(o["plate"])
                if o.get("last_label"):
                    bits.append(f"Last Booking Day {o['last_label']}")
                rows.append({"id": f"plan:{o['id']}", "title": _short(o["name"]), "description": _short(" · ".join(bits), 72)})
            rows.append(none_row)
            await self.wa.send_list(phone, "You have more than one plan for this wash 🎟 Which one should we use?", "Choose Plan", rows)
        await self._set_state(wa_id, "q_plan", data)

    async def _on_plan(self, wa_id, phone, customer_id, data, kind, value):
        if kind != "reply" or not str(value).startswith("plan:"):
            await self._nudge(wa_id, phone, "q_plan", data, "Please choose from the options above 👆", str(value))
            return
        line = (data.get("lines") or [None])[0]
        if not line:
            await self._start_type_step(wa_id, phone, customer_id, {"lines": []})
            return
        choice = str(value).split(":", 1)[1]
        if choice == "none":
            for key in ("subscription_id", "plan_vehicle_id", "plan_name", "plan_last_day", "plan_last_label"):
                line.pop(key, None)
            line["plan_declined"] = True
            data.pop("strikes", None)
            await self._start_when_step(wa_id, phone, data)
            return
        # Re-judged now (an old button can be tapped later): the plan must
        # still be one of this customer's usable plans for this wash.
        options, _ = await self._plan_options(customer_id, line)
        chosen = next((o for o in options if o["id"] == choice), None)
        if not chosen:
            await self.wa.send_text(phone, "That plan can't be used for this wash any more.")
            await self._start_plan_choice(wa_id, phone, customer_id, data, force=True)
            return
        line.pop("plan_declined", None)
        line["subscription_id"] = chosen["id"]
        line["plan_vehicle_id"] = chosen.get("vehicle_id")
        line["plan_name"] = chosen["name"]
        line["plan_last_day"] = chosen.get("last_day")
        line["plan_last_label"] = chosen.get("last_label")
        data.pop("strikes", None)
        # The plan pays for the wash; anything extra is optional and paid.
        await self._start_extras_ask(wa_id, phone, customer_id, data)

    # -- extras (add-ons) on a plan wash --------------------------------------
    #
    # A plan pays for the wash only. After "Use My Plan" the customer is asked
    # "Want To Add Extras?" and may pick add-ons from the LIVE catalogue (the
    # vehicle type's own, at its prices): they ride on the same line, the
    # quote shows "Plan covers … / Add-ons ₹Y / You pay ₹Y", and only the
    # add-on amount is charged (cash after the wash or a payment link, like
    # any bot booking). Same booking path, same server rules.

    async def _extras_options(self, line: dict) -> list[dict]:
        """Add-ons offered to this line's vehicle type that are not on it
        yet: active add-ons listed for the type (or for every type); the
        add-a-bike line is the bike counter, never a pick."""
        vt = line.get("vehicle_type")
        have = set(line.get("service_ids") or [])
        addons = await self.services.find_all_no_paginate({"is_active": True, "is_addon": True}, sort_by="display_order", sort_order=1)
        return [
            a for a in addons
            if str(a["_id"]) not in have and not BookingService._adds_bikes(a) and (not a.get("vehicle_types") or vt in a["vehicle_types"])
            and addon_allowed(a, have, vt)
        ]

    def _extra_qty(self, line: dict, addon: dict) -> int:
        """Bike polish is per bike; every other add-on is one per vehicle."""
        is_bike = bool(BookingService._BIKE_WORD.search(line.get("type_name") or ""))
        return int(line.get("count") or 1) if is_bike and "polish" in (addon.get("name") or "").lower() else 1

    async def _typed_extra(self, data: dict, text: str) -> str | None:
        """The one add-on a typed line names ("polish"), else None."""
        line = (data.get("lines") or [None])[0]
        if not line:
            return None
        options = await self._extras_options(line)
        hits = intent.match_names(text, {str(a["_id"]): a.get("name", "") for a in options})
        if len(hits) == 1:
            return hits[0]
        # A single distinctive word ("polish") is enough.
        word = intent.normalize(text)
        if len(word) >= 4:
            near = [str(a["_id"]) for a in options if word in intent.normalize(a.get("name", "")).split()]
            if len(near) == 1:
                return near[0]
        return None

    async def _start_extras_ask(self, wa_id, phone, customer_id, data) -> None:
        line = (data.get("lines") or [None])[0]
        options = await self._extras_options(line) if line else []
        if not line or not line.get("subscription_id") or not options:
            await self._start_when_step(wa_id, phone, data)
            return
        await self.wa.send_buttons(
            phone,
            "Want To Add Extras? 🧽\n\nYour plan covers the wash. Extras are optional and paid separately.",
            [{"id": "ext:yes", "title": "Yes, Add Extras"}, {"id": "ext:no", "title": "No, Continue"}],
        )
        await self._set_state(wa_id, "q_extras_ask", data)

    async def _on_extras_ask(self, wa_id, phone, customer_id, data, kind, value):
        if kind != "reply" or str(value) not in ("ext:yes", "ext:no"):
            if kind == "reply" and str(value).startswith("ext:"):
                await self._on_extras(wa_id, phone, customer_id, data, kind, value)
                return
            await self._nudge(wa_id, phone, "q_extras_ask", data, "Tap *Yes, Add Extras* or *No, Continue* above 👆", str(value))
            return
        data.pop("strikes", None)
        if value == "ext:no":
            await self._start_when_step(wa_id, phone, data)
            return
        await self._send_extras_list(wa_id, phone, data)

    async def _send_extras_list(self, wa_id, phone, data, header: str | None = None) -> None:
        line = (data.get("lines") or [None])[0]
        options = (await self._extras_options(line))[:9] if line else []
        if not options:
            await self._start_when_step(wa_id, phone, data)
            return
        vt = line["vehicle_type"]
        rows = []
        for a in options:
            view = BookingService.price_view(a, vt, False)
            qty = self._extra_qty(line, a)
            note = f"₹{view['price']:g}" + (f" per bike × {qty}" if qty > 1 else "")
            rows.append({"id": f"ext:{a['_id']}", "title": _short(a.get("name") or "Extra"), "description": _short(note, 72)})
        rows.append({"id": "ext:done", "title": "Done, Continue", "description": "No more extras"})
        body = header or "Pick an extra to add (paid separately from your plan):"
        await self.wa.send_list(phone, body, "Choose Extras", rows)
        await self._set_state(wa_id, "q_extras", data)

    async def _on_extras(self, wa_id, phone, customer_id, data, kind, value):
        if kind != "reply" or not str(value).startswith("ext:") or str(value) in ("ext:yes", "ext:no"):
            if kind == "reply" and str(value) in ("ext:yes", "ext:no"):
                await self._on_extras_ask(wa_id, phone, customer_id, data, kind, value)
                return
            await self._nudge(wa_id, phone, "q_extras", data, "Please pick an extra from the list above 👆, or tap *Done, Continue*.", str(value))
            return
        data.pop("strikes", None)
        line = (data.get("lines") or [None])[0]
        if not line:
            await self._start_type_step(wa_id, phone, customer_id, {"lines": []})
            return
        choice = str(value).split(":", 1)[1]
        if choice == "done":
            extras = line.get("extras") or []
            if extras:
                total = sum(float(e["amount"]) for e in extras)
                await self.wa.send_text(phone, f"➕ Extras: {', '.join(e['name'] for e in extras)} — ₹{total:g} (you pay this; the plan covers the wash).")
            await self._start_when_step(wa_id, phone, data)
            return
        # Re-judged now: it must still be an offered, active add-on for this
        # vehicle (an old list row can be tapped later).
        options = await self._extras_options(line)
        addon = next((a for a in options if str(a["_id"]) == choice), None)
        if not addon:
            await self.wa.send_text(phone, "That extra isn't available any more — please pick again.")
            await self._send_extras_list(wa_id, phone, data)
            return
        qty = self._extra_qty(line, addon)
        unit = BookingService.price_view(addon, line["vehicle_type"], False)["price"]
        sid = str(addon["_id"])
        line["service_ids"] = [*line.get("service_ids", []), sid]
        if qty > 1:
            line["service_quantities"] = {**(line.get("service_quantities") or {}), sid: qty}
        line["extras"] = [*(line.get("extras") or []), {"id": sid, "name": addon.get("name") or "Extra", "qty": qty, "amount": round(float(unit) * qty, 2)}]
        total = sum(float(e["amount"]) for e in line["extras"])
        left = await self._extras_options(line)
        if not left:
            await self.wa.send_text(phone, f"✅ Added *{addon.get('name')}* — ₹{float(unit) * qty:g}. Extras so far: ₹{total:g}.")
            await self._start_when_step(wa_id, phone, data)
            return
        await self._send_extras_list(
            wa_id, phone, data,
            header=f"✅ Added *{_short(addon.get('name') or 'Extra', 40)}* — ₹{float(unit) * qty:g}. Extras so far: ₹{total:g}.\nAdd another or tap *Done, Continue*.",
        )

    def _current_vehicle_context(self, data: dict) -> dict:
        cur = data.get("cur") or {}
        if cur.get("vehicle_type"):
            return cur
        line = (data.get("lines") or [{}])[0] or {}
        if not line.get("vehicle_type"):
            return {}
        return {
            "vehicle_type": line.get("vehicle_type"),
            "type_name": line.get("type_name") or "Vehicle",
            "count": line.get("count") or 1,
        }

    async def _on_late_service_choice(self, wa_id, phone, customer_id, data, state: str | None, value: str) -> bool:
        cur = self._current_vehicle_context(data)
        if not cur.get("vehicle_type"):
            return False
        service = await self.services.find_by_id(value.split(":", 1)[1])
        if not service or not service.get("is_active"):
            await self.wa.send_text(phone, "That service isn't available any more — pick another from the list.")
            await self._start_service_step(wa_id, phone, data)
            return True

        line = await self._build_line(cur, service)
        data["lines"] = [line]
        data["cur"] = {
            "vehicle_type": line["vehicle_type"],
            "type_name": line["type_name"],
            "count": line.get("count") or 1,
        }
        data.pop("strikes", None)

        if state == "q_when":
            await self.wa.send_text(phone, f"Updated to {line['service_name']} ✅")
            await self._start_plan_choice(wa_id, phone, customer_id, data)
            return True
        # Past the day pick: a plan the customer could use for the NEW
        # service is offered first (the old choice belonged to the old
        # service), so the day is picked again; with none to offer the
        # booking carries on where it was.
        try:
            options, _ = await self._plan_options(customer_id, line) if int(line.get("quantity") or 1) == 1 else ([], None)
        except Exception:  # noqa: BLE001
            options = []
        if options and state in {"q_address", "await_location", "await_addr_pincode", "confirm"}:
            if data.get("center_id") and data.get("date") and data.get("slot"):
                await self.booking_service.release_hold(customer_id, data["center_id"], data["date"], data["slot"])
            data.pop("date", None), data.pop("slot", None)
            await self.wa.send_text(phone, f"Updated to {line['service_name']} ✅")
            await self._start_plan_choice(wa_id, phone, customer_id, data)
            return True
        if state in {"q_address", "await_location", "await_addr_pincode"}:
            await self.wa.send_text(phone, f"Updated to {line['service_name']} ✅")
            await self._set_state(wa_id, state, data)
            return True
        if state == "confirm":
            await self.wa.send_text(phone, f"Updated to {line['service_name']} ✅")
            await self._hold_and_confirm(wa_id, phone, customer_id, data)
            return True
        return False

    # -- address / live location --------------------------------------

    async def _start_address_step(self, wa_id, phone, customer_id, data):
        data.pop("strikes", None)
        pin = data.pop("pin", None)
        if pin:  # shared earlier in this same booking: that is the address
            await self._on_await_location(wa_id, phone, customer_id, data, "location", (pin["lat"], pin["lng"], pin.get("label") or ""))
            return
        addresses = await self.addresses.find_all_no_paginate({"owner_id": customer_id})
        if not addresses:
            await self._request_location(wa_id, phone, data)
            return
        rows = [
            {"id": f"addr:{a['_id']}", "title": _short(a.get("label", "Address")), "description": _short(a.get("line1", ""), 72)}
            for a in addresses[:9]
        ]
        rows.append({"id": "addr:new", "title": "📍 Share A New Location"})
        await self.wa.send_list(phone, "Where should the captain come?", "Choose Address", rows)
        await self._set_state(wa_id, "q_address", data)

    async def _on_address(self, wa_id, phone, customer_id, data, kind, value):
        if kind == "location":
            # Customer skipped the list and just shared a pin — accept it.
            await self._on_await_location(wa_id, phone, customer_id, data, kind, value)
            return
        if kind == "text" and await self._on_typed_address(wa_id, phone, customer_id, data, str(value)):
            return
        if kind != "reply" or not value.startswith("addr:"):
            await self._nudge(wa_id, phone, "q_address", data, "Please pick an address from the list above 👆", str(value))
            return
        if value == "addr:new":
            await self._request_location(wa_id, phone, data)
            return
        address_id = value.split(":", 1)[1]
        address = await self.addresses.find_by_id(address_id)
        if not address or address.get("owner_id") != customer_id:
            await self.wa.send_text(phone, "That address isn't on your account — please pick again.")
            await self._start_address_step(wa_id, phone, customer_id, data)
            return
        data["address_id"] = address_id
        data["address_label"] = _short(address.get("line1") or address.get("label") or "your address", 60)
        if not await self._resolve_center_for(wa_id, phone, data, address):
            return
        await self._hold_and_confirm(wa_id, phone, customer_id, data)

    async def _on_stray_location(self, wa_id, phone, state, data, value) -> None:
        if value[0] is None or state not in ("q_type", "q_service", "q_plan", "q_extras_ask", "q_extras"):
            return  # idle, menu, city step, when/confirm…: nothing to do, nothing to say
        data["pin"] = {"lat": float(value[0]), "lng": float(value[1]), "label": value[2] if len(value) > 2 else ""}
        await self.wa.send_text(phone, "Got your location 📍 — we'll use it for this booking.")
        await self._set_state(wa_id, state, data)

    async def _request_location(self, wa_id, phone, data):
        await self.wa.send_location_request(phone, "Please share your location 📍 so we can send the captain to your doorstep.")
        await self._set_state(wa_id, "await_location", data)

    async def _on_await_location(self, wa_id, phone, customer_id, data, kind, value):
        if kind == "text" and await self._on_typed_address(wa_id, phone, customer_id, data, str(value)):
            return
        if kind != "location" or value[0] is None:
            # A typed address can't be checked against our service area — the
            # pin is needed. Explain how, once; a second miss goes to a human.
            await self._nudge(
                wa_id, phone, "await_location", data,
                "I need your location pin to check your area 📍 Tap *Send Location* above — or tap the 📎 attach icon → *Location* → "
                "*Send your current location*.",
                str(value),
            )
            return
        data["latitude"], data["longitude"] = float(value[0]), float(value[1])
        data["addr_line1"] = (value[2] if len(value) > 2 and value[2] else "") or "Shared WhatsApp location"
        probe = {"latitude": data.get("latitude"), "longitude": data.get("longitude")}
        try:
            center, _ = await self.booking_service._resolve_service_center(probe, city=data.get("city"))
        except AppException:
            await self.wa.send_text(phone, "Please share the area pincode too (6 digits).")
            await self._set_state(wa_id, "await_addr_pincode", data)
            return
        await self._save_new_address(wa_id, phone, customer_id, data, center, "")

    async def _on_typed_address(self, wa_id, phone, customer_id, data, text: str) -> bool:
        """An address typed at the address step. With its 6-digit pincode it is checked against the service area like
        any pin-less address (when drawn zones exist a pin is still required, as everywhere); True = handled."""
        match = re.search(r"(?<!\d)(\d{6})(?!\d)", text)
        if not match:
            return False
        pincode = match.group(1)
        line = " ".join(text.split())[:200]
        if len(line.replace(pincode, "").strip(" ,.-")) < 3:
            line = f"Area pincode {pincode}"
        try:
            center, _ = await self.booking_service._resolve_service_center({"pincode": pincode}, city=data.get("city"))
        except AppException as exc:
            if "PIN_REQUIRED" in (exc.message or "") or "not yet available at this exact location" in (exc.message or ""):
                await self.wa.send_text(phone, "I need your location pin to confirm your area 📍 Tap the 📎 attach icon → *Location* → *Send your current location*.")
                await self._set_state(wa_id, "await_location", data)
            else:
                await self._outside_coverage(wa_id, phone, customer_id, data, pincode)
            return True
        data.pop("latitude", None), data.pop("longitude", None)
        data["addr_line1"] = line
        await self._save_new_address(wa_id, phone, customer_id, data, center, pincode)
        return True

    async def _on_await_addr_pincode(self, wa_id, phone, customer_id, data, kind, value):
        if kind == "location" and value[0] is not None:  # a (new) pin while a pincode was awaited: the pin wins
            await self._on_await_location(wa_id, phone, customer_id, data, kind, value)
            return
        pincode = str(value).strip() if kind == "text" else ""
        if not (pincode.isascii() and pincode.isdigit() and len(pincode) == 6):  # the address record needs exactly 6 digits
            await self._nudge(wa_id, phone, "await_addr_pincode", data, "That doesn't look like a pincode — please type the 6-digit area pincode.", str(value))
            return
        probe = {"latitude": data.get("latitude"), "longitude": data.get("longitude"), "pincode": pincode}
        try:
            center, _ = await self.booking_service._resolve_service_center(probe, city=data.get("city"))
        except AppException:
            await self._outside_coverage(wa_id, phone, customer_id, data, pincode)
            return
        await self._save_new_address(wa_id, phone, customer_id, data, center, pincode)

    async def _save_new_address(self, wa_id, phone, customer_id, data, center: dict, pincode: str) -> None:
        location = center.get("location") or {}
        shown = self._shown_city(center, data, str(data.get("addr_line1") or ""))
        # The same pin (~60 m) as an address the customer already has is
        # that address — sharing the location again never adds a copy.
        incoming = {"latitude": data.get("latitude"), "longitude": data.get("longitude"), "pincode": pincode or None}
        if data.get("latitude") is None:
            incoming["line1"] = data.get("addr_line1")  # a typed address matches a saved one by its line, never a pin share
        same, _ = await self.address_service.find_same_place(customer_id, incoming)
        address = {"id": str(same["_id"])} if same else await self.address_service.create(
            customer_id,
            AddressCreateRequest(
                label="WhatsApp",
                line1=data.get("addr_line1") or "Shared location",
                city=shown or location.get("city") or "—",  # the customer's own city name, never the center's management name
                state=location.get("state") or "—",
                pincode=pincode or str(location.get("pincode") or "000000"),
                latitude=data.get("latitude"),
                longitude=data.get("longitude"),
                is_default=True,
            ),
        )
        data["address_id"] = address["id"]
        data["address_label"] = _short(data.get("addr_line1") or "your location", 60)
        data["center_id"] = str(center["_id"])
        await self._follow_center_city(phone, data, center, wa_id, customer_id, place_text=str(data.get("addr_line1") or ""))
        for key in ("addr_line1", "latitude", "longitude"):
            data.pop(key, None)
        await self._hold_and_confirm(wa_id, phone, customer_id, data)

    def _shown_city(self, center: dict, data: dict, place_text: str = "", address_city: str = "") -> str:
        """The city the customer is told the booking is in. Same center as their pick (even if the pin is physically in
        another city it covers) -> exactly the city they picked; a location that belongs to ANOTHER center -> the right
        city for that location (a city of that center named in the address text, else what it covers). Never the
        center's own management name."""
        hint = address_city if address_city and city_key(address_city) != "—" else self._city_in_text(center, place_text)
        return display_city_for(center, data.get("city"), {"city": hint} if hint else None) or center_city(center)

    async def _follow_center_city(
        self, phone, data, center: dict, wa_id: str | None = None, customer_id: str | None = None, place_text: str = "", address_city: str = "",
    ) -> None:
        """The location beats the city that was picked: the team that serves the address does the job, at THAT center's
        prices, and every city tag follows (the corrected city when the pick was another center's). Silent: the
        confirmation shows the city and its prices, which is where the customer reads it — no separate notice."""
        pricing = center_city(center)
        shown = self._shown_city(center, data, place_text, address_city)
        if not (pricing or shown):
            return
        await self._apply_city(data, shown or pricing, pricing or None)
        if wa_id:
            await self._tag_city(wa_id, shown or pricing, customer_id)

    async def _outside_coverage(self, wa_id, phone, customer_id, data, pincode: str = "") -> None:
        """A location no served city covers: nothing is booked, the request is kept as a coverage lead, the chosen city
        stays as it was, and the chat is reset."""
        user = await self.users.find_by_id(customer_id) if customer_id else None
        digits = "".join(ch for ch in str(phone) if ch.isdigit())[-10:]
        try:
            await CoverageLeadService(self.db).capture(
                (user or {}).get("full_name") or "WhatsApp customer", digits, pincode or "", None, "Asked on WhatsApp",
                latitude=data.get("latitude"), longitude=data.get("longitude"),
            )
        except Exception:  # noqa: BLE001 — the lead is a bonus; the customer still gets the answer
            logger.exception("Could not save the out-of-coverage lead")
        if data.get("center_id") and data.get("date") and data.get("slot") and customer_id:
            await self.booking_service.release_hold(customer_id, data["center_id"], data["date"], data["slot"])
        await self.wa.send_text(phone, "We're not at that location yet — but we're coming soon! 🎉 We'll message you the day we launch. Type *hi* to start over.")
        await self._set_state(wa_id, None, {})

    async def _resolve_center_for(self, wa_id, phone, data, address: dict) -> bool:
        try:
            center, _ = await self.booking_service._resolve_service_center(address, allow_pinless=True, city=data.get("city"))
        except AppException:
            await self._outside_coverage(wa_id, phone, address.get("owner_id"), data, str(address.get("pincode") or ""))
            return False
        data["center_id"] = str(center["_id"])
        await self._follow_center_city(
            phone, data, center, wa_id, address.get("owner_id"),
            place_text=" ".join(str(address.get(k) or "") for k in ("line1", "line2", "landmark")), address_city=str(address.get("city") or ""),
        )
        return True

    # -- when: day + slot in ONE pick -----------------------------------

    async def _slot_center_id(self, data: dict, customer_id: str | None = None) -> str | None:
        """Whose slot grid to offer before the address is confirmed: the
        chosen address's center, else the center of the customer's saved
        default address, else the oldest active center (single-center
        launch). The real center is re-checked when the slot is held."""
        if data.get("center_id"):
            return data["center_id"]
        # The city the chat picked belongs to one center (its hours, slot length, capacity): offer ITS slots — not the
        # oldest center's. Two centers covering one name: the address decides, so fall through.
        if data.get("city"):
            found = await resolve_city(self.db, data["city"])
            if found and len(found["center_ids"]) == 1:
                return found["center_ids"][0]
        if customer_id:
            saved = await self.addresses.find_all_no_paginate({"owner_id": customer_id}, sort_by="is_default", sort_order=-1)
            for address in saved[:1]:
                try:
                    center, _ = await self.booking_service._resolve_service_center(address, allow_pinless=True)
                    return str(center["_id"])
                except AppException:
                    pass
        centers = await self.booking_service.center_repo.find_all_no_paginate({"is_active": {"$ne": False}}, sort_by="_id", sort_order=1)
        return str(centers[0]["_id"]) if centers else None

    async def _holiday_note(self, center_id: str, date_str: str, slot_key: str) -> str | None:
        """The warm holiday text for that slot at that center (None when it
        isn't on a holiday) — HolidayService's own dates and reopening day,
        plus the admin's note."""
        try:
            holidays = HolidayService(self.db)
            holiday = await holidays.holiday_for_slot(center_id, date_str, slot_key)
            if holiday is None:
                return None
            exc = await holidays.refusal(holiday, center_id)
            return friendly_message(exc.details["dates_label"], exc.details["resume_label"], holiday.get("message"))
        except Exception:  # noqa: BLE001 — the booking still refuses on its own
            logger.exception("Could not build the holiday note")
            return None

    async def _scan_days(self, center_id: str, *, want_days: int = 3, last_day=None) -> tuple[list[dict], list[str], bool]:
        """The next `want_days` bookable days at a center that have a free
        slot, read from BookingService.available_slots (the website's own
        numbers). A holiday day (whole or part) is skipped and does not
        count as one of the days — so the customer is offered the next open
        days instead — and its warm holiday text is collected (one per
        holiday). `last_day`: a plan's Last Booking Day; later days are not
        offered (third value says the plan cut the list)."""
        policy = await self.booking_service.policy_service.get_policy()
        window = int(policy.get("max_advance_days", 7))
        today = now_ist().date()
        days: list[dict] = []
        notes: list[str] = []
        noted: set[str] = set()
        considered = 0
        cut = False
        for i in range(window):
            d = today + timedelta(days=i)
            if last_day is not None and d > last_day:
                cut = True
                break
            try:
                slots = await self.booking_service.available_slots(center_id, d.isoformat())
            except AppException:
                break
            blocked = [x for x in slots if x.get("holiday")]
            if blocked:
                note = await self._holiday_note(center_id, d.isoformat(), blocked[0]["key"])
                if note and note not in noted:
                    noted.add(note)
                    notes.append(note)
                if len(blocked) == len(slots):
                    continue  # the whole day is closed — not one of the offered days
            considered += 1
            open_slots = [x for x in slots if x["status"] != "full"]
            if open_slots:
                days.append({
                    "date": d.isoformat(),
                    "label": "Today" if i == 0 else "Tomorrow" if i == 1 else d.strftime("%a %d %b"),
                    "short_label": "Today" if i == 0 else "Tomorrow" if i == 1 else d.strftime("%a %d %b"),
                    "slots": open_slots,
                })
            if considered >= want_days:
                break
        return days, notes, cut

    async def _plan_last_day(self, customer_id: str | None, data: dict):
        """The chosen plan's Last Booking Day as a date, if the booking uses one."""
        line = (data.get("lines") or [{}])[0] or {}
        if not line.get("subscription_id") or not line.get("plan_last_day"):
            return None
        try:
            return datetime.strptime(line["plan_last_day"], "%Y-%m-%d").date()
        except ValueError:
            return None

    async def _start_when_step(self, wa_id, phone, data, quiet_holiday: bool = False):
        data.pop("strikes", None)
        # THE centralization point: identical availability to the website —
        # per-slot counters + admin capacity policy + closures + cutoffs +
        # HOLIDAYS all come from the same BookingService.available_slots. In
        # the new short WhatsApp flow this comes before location, so use the
        # customer's likely center for the early picker and revalidate after
        # location resolves the actual service center.
        convo = await self.conversations.find_one({"wa_id": wa_id}, {"customer_id": 1}) or {}
        center_id = await self._slot_center_id(data, convo.get("customer_id"))
        if not center_id:
            await self.wa.send_text(phone, "Please share your location first so we can show available times.")
            await self._request_location(wa_id, phone, data)
            return
        data["slot_center_id"] = center_id
        last_day = await self._plan_last_day(convo.get("customer_id"), data)
        days, notes, cut = await self._scan_days(center_id, want_days=3, last_day=last_day)
        rows: list[dict] = []
        for day in days:
            for s in day["slots"]:
                rows.append({
                    "id": f"when:{day['date']}|{s['key']}",
                    "title": _short(f"{day['label']} · {format_slot_12h(s['key'], compact=True)}"),
                    "description": "Available" if s["status"] == "available" else f"Only {s['remaining']} spot(s) left",
                })
                if len(rows) >= 10:
                    break
            if len(rows) >= 10:
                break
        if not rows:
            if cut:
                # The plan's Last Booking Day leaves nothing to pick.
                line = (data.get("lines") or [{}])[0]
                await self.wa.send_text(
                    phone,
                    f"Your plan can be used for bookings up to {line.get('plan_last_label') or 'its Last Booking Day'}, and nothing is free by then 😔 "
                    "Tap *Pay Normal Price* to book a later day.",
                )
                await self._start_plan_choice(wa_id, phone, convo.get("customer_id"), data, force=True)
                return
            # A holiday says so (and when to come back) instead of "booked".
            if notes:
                await self.wa.send_text(phone, f"{notes[0]}\n\nType *hi* for the menu.")
                await self._set_state(wa_id, None, {})
                return
            await self.wa.send_text(phone, "Everything's booked for the next 3 days 😔 — please try again tomorrow, or type *hi* for the menu.")
            await self._set_state(wa_id, None, {})
            return
        lead = f"{notes[0]}\n\nHere are the next open days 👇\n" if notes and not quiet_holiday else ""
        await self.wa.send_list(phone, f"{lead}When should we come?", "Pick A Time", rows)
        await self._set_state(wa_id, "q_when", data)

    async def _on_when(self, wa_id, phone, customer_id, data, kind, value):
        if kind != "reply" or not str(value).startswith("when:") or "|" not in str(value):
            await self._nudge(wa_id, phone, "q_when", data, "Please pick a time from the list above 👆", str(value))
            return
        date_str, slot = str(value).split(":", 1)[1].split("|", 1)
        # An old list can still be tapped: a day that became a holiday since
        # is refused here, warmly, before anything else is asked.
        center_id = data.get("center_id") or data.get("slot_center_id")
        if center_id:
            note = await self._holiday_note(center_id, date_str, slot)
            if note:
                await self.wa.send_text(phone, note)
                await self._start_when_step(wa_id, phone, data, quiet_holiday=True)
                return
        last_day = await self._plan_last_day(customer_id, data)
        try:
            picked = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            picked = None
        if last_day and picked and picked > last_day:
            line = data["lines"][0]
            await self.wa.send_text(
                phone,
                f"Your plan covers bookings up to {line.get('plan_last_label') or 'its Last Booking Day'}. "
                "Pick an earlier day, or choose *Pay Normal Price*.",
            )
            await self._start_plan_choice(wa_id, phone, customer_id, data, force=True)
            return
        data["date"], data["slot"] = date_str, slot
        await self._start_address_step(wa_id, phone, customer_id, data)

    async def _hold_and_confirm(self, wa_id, phone, customer_id, data):
        if not data.get("center_id") or not data.get("date") or not data.get("slot"):
            await self._start_when_step(wa_id, phone, data)
            return
        # Theater-seat hold: claim the seat NOW so nobody else can take it
        # while this customer reads the confirmation message. Expiry frees
        # it automatically if they walk away.
        try:
            await self.booking_service.hold_slot(customer_id, data["center_id"], data["date"], data["slot"])
        except HolidayException as exc:
            # The real center (from the address) is on a holiday that day.
            await self.wa.send_text(phone, friendly_refusal(exc))
            data.pop("date", None), data.pop("slot", None)
            await self._start_when_step(wa_id, phone, data, quiet_holiday=True)
            return
        except AppException as exc:
            await self.wa.send_text(phone, f"{exc.message}")
            await self._start_when_step(wa_id, phone, data)
            return
        lines = data.get("lines") or []
        try:
            quote = await self._visit_quote(customer_id, data)
        except AppException as exc:
            # The catalogue changed under the chat (service retired, mix no
            # longer valid) — the booking would be refused the same way.
            await self.booking_service.release_hold(customer_id, data["center_id"], data["date"], data["slot"])
            await self.wa.send_text(phone, f"{exc.message} Let's pick again.")
            await self._start_type_step(wa_id, phone, customer_id, {"lines": []})
            return
        await self._send_confirm(wa_id, phone, data, quote)

    async def _send_confirm(self, wa_id, phone, data, quote, header: str = "Confirm your booking:") -> None:
        """The final summary with THREE buttons: Confirm / Have A Coupon Code
        (or Remove Coupon once one is applied) / Cancel."""
        lines = data.get("lines") or []
        summary = (
            f"{header}\n\n"
            f"{self._lines_summary(lines)}\n\n"
            f"📍 {data.get('address_label') or 'your address'}\n"
            f"{self._city_line(data)}"
            f"📅 {self._day_label(data.get('date'))} · {format_slot_12h(data.get('slot'))}\n"
            f"{self._bill_extras(quote)}"
            f"💰 ₹{self._quote_total(lines, quote):g}"
            f"{await self._water_note(lines, BEFORE_CONFIRM)}"
        )
        coupon_button = (
            {"id": "confirm:remove", "title": "Remove Coupon"} if data.get("coupon_code") else {"id": "confirm:coupon", "title": "Have A Coupon Code"}
        )
        await self.wa.send_buttons(
            phone, summary, [{"id": "confirm:yes", "title": "✅ Confirm"}, coupon_button, {"id": "confirm:no", "title": "❌ Cancel"}],
        )
        data.pop("strikes", None)
        await self._set_state(wa_id, "confirm", data)

    async def _water_note(self, lines: list[dict], text: str) -> str:
        """The "water and electricity needed" line as its own paragraph ("" for a waterless-only visit)."""
        ids = [sid for l in lines or [] for sid in l.get("service_ids") or []]
        return f"\n\n{text}" if await visit_needs_water_power(self.db, ids) else ""

    @staticmethod
    def _city_line(data: dict) -> str:
        """"City: Noida" — the city the booking is in, as the customer calls it (or the right city for their location
        when it belongs to another team), named where they confirm and see the prices. Never a center's own name."""
        city = _short(data.get("city") or "", 40)
        return f"🏙 City: {city}\n" if city else ""

    @staticmethod
    def _quote_total(lines: list[dict], quote: dict) -> float:
        # What's left to pay after wallet credit (the total already carries
        # any previous balance due).
        if "amount_payable" in quote:
            return float(quote["amount_payable"])
        if "total_amount" in quote:
            return float(quote["total_amount"])
        return round(sum(float(l.get("subtotal") or 0) for l in lines), 2)

    @staticmethod
    def _bill_extras(quote: dict) -> str:
        """The rows between the vehicles and the total — only what moves it."""
        out = ""
        if quote.get("coupon_discount"):
            out += f"🏷 Coupon {quote.get('coupon_code') or ''}: −₹{quote['coupon_discount']:g}\n".replace("Coupon :", "Coupon:")
        if quote.get("plan_discount"):
            out += f"✅ Your plan covers: −₹{quote['plan_discount']:g}\n"
            if quote.get("plan_extras_total"):
                out += f"➕ Add-ons (paid): ₹{quote['plan_extras_total']:g}\n"
        travel = quote.get("travel")
        if travel and travel["charge"] > 0:
            free = f" · first {travel['free_km']:g} km free" if travel.get("free_km") else ""
            out += f"🚗 Distance charge ({travel['distance_km']:g} km{free}): ₹{travel['charge']:g}\n"
        # Wallet (spec 1.1): money owed from before rides on this booking;
        # credit is spent on it.
        if quote.get("previous_balance_due"):
            out += f"⚠️ Previous Balance Due: ₹{quote['previous_balance_due']:g}\n"
        if quote.get("wallet_applied"):
            out += f"👛 Wallet Credit: −₹{quote['wallet_applied']:g}\n"
        if quote.get("online_only"):
            name = quote.get("prepaid_service")
            out += f"💳 Prepaid — pay online to confirm (no cash on service for {name})\n" if name else "💳 Prepaid — pay online to confirm\n"
        return out

    @staticmethod
    def _quick_lines(lines: list[dict]) -> list[QuickBookingLine]:
        return [
            QuickBookingLine(
                vehicle_type=l["vehicle_type"],
                quantity=int(l.get("quantity") or 1),
                service_ids=list(l.get("service_ids") or []),
                service_quantities={k: int(v) for k, v in (l.get("service_quantities") or {}).items()},
                # "Pay Normal Price": the customer chose not to spend a wash.
                use_subscription=not l.get("plan_declined"),
                # A plan the customer picked is named exactly (with its car,
                # for a car-bound one) — society / custom passes need that.
                vehicle_id=l.get("plan_vehicle_id") or None,
                subscription_id=l.get("subscription_id") or None,
            )
            for l in lines
        ]

    async def _visit_quote(self, customer_id: str, data: dict) -> dict:
        """THE bill for the summary, from BookingService.quote_visit — the
        same passes, first-wash price, distance charge and prepaid rule the
        booking will apply. Each line's shown price is refreshed from it.
        A business refusal raises (AppException); anything else just falls
        back to the list prices (the booking still applies the real ones)."""
        lines = data.get("lines") or []
        if not lines:
            return {}
        try:
            customer = await self.users.find_by_id(customer_id)
            address = await self.addresses.find_by_id(data.get("address_id") or "") if data.get("address_id") else None
            quote = await self.booking_service.quote_visit(
                customer_id=customer_id,
                phone=(customer or {}).get("phone"),
                lines=self._quick_lines(lines),
                address=address,
                source="whatsapp",
                # The chosen day: a pass covers only washes inside its own
                # period, exactly as the booking will check it.
                scheduled_date=data.get("date"),
                # A code the customer typed at the summary (previewed, not used).
                coupon_code=data.get("coupon_code") or None,
                city=self.services.city or None,
            )
        except AppException:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("Could not quote the visit for the WhatsApp summary")
            return {}
        for line, row in zip(lines, quote.get("lines") or []):
            line["subtotal"] = row["subtotal"]
            line["plan_covered"] = row["plan_covered"]
        return quote

    # -- book again -----------------------------------------------------

    async def _last_visit(self, customer_id: str) -> list[dict]:
        """The customer's most recent non-cancelled booking and its visit
        siblings — what "Book again" replays."""
        last = await self.bookings.collection.find_one(
            {"customer_id": customer_id, "is_deleted": {"$ne": True}, "status": {"$ne": "cancelled"}},
            sort=[("created_at", -1)],
        )
        if not last:
            return []
        return await self.booking_service._visit_cars(last)

    async def _display_of_booking(self, booking: dict, pricing: str) -> str:
        """The city a past booking was told to the customer as: its stored display city when it is still one customers
        can pick, else what its center covers for that address, else the pricing city."""
        public = await public_cities(self.db)
        stored = booking.get("display_city")
        if stored and any(city_key(c) == city_key(stored) for c in public):
            return stored
        center = await self.booking_service.center_repo.find_by_id(booking["service_center_id"], include_deleted=True) if booking.get("service_center_id") else None
        shown = display_city_for(center, None, booking.get("address_snapshot")) if center else ""
        return shown or pricing

    async def _book_again(self, wa_id, phone, customer_id, data):
        cars = await self._last_visit(customer_id)
        if not cars:
            await self._start_type_step(wa_id, phone, customer_id, {"lines": []})
            return
        # WhatsApp bookings stay single-vehicle. If the last website/staff
        # visit had several vehicles, replay just the first one here.
        cars = cars[:1]
        # Same place as last time, so the same city: not asked again.
        city = await self.booking_service._city_of_booking(cars[0])
        if city:
            await self._apply_city(data, await self._display_of_booking(cars[0], city), city)
        types = {str(t["_id"]): t.get("name") for t in await self.vehicle_types.find_all_no_paginate({})}
        merged: dict[tuple, dict] = {}
        for c in cars:
            vt = c.get("vehicle_type")
            if not vt and c.get("vehicle_id"):
                v = await self.vehicles.find_by_id(c["vehicle_id"])
                vt = (v or {}).get("vehicle_type")
            if not vt:
                continue
            # Replay only what is still on sale — a retired add-on is
            # dropped rather than failing the whole booking at confirm.
            services = [await self.services.find_by_id(sid) for sid in (c.get("service_ids") or [])]
            services = [s for s in services if s and s.get("is_active")]
            washes = [str(s["_id"]) for s in services if not s.get("is_addon")]
            services = [s for s in services if not s.get("is_addon") or addon_allowed(s, washes, vt)]
            if not services or not any(not s.get("is_addon") for s in services):
                continue
            service_ids = [str(s["_id"]) for s in services]
            quantities = {sid: q for sid, q in (c.get("service_quantities") or {}).items() if sid in service_ids}
            key = (vt, tuple(sorted(service_ids)), tuple(sorted(quantities.items())))
            base = next(s for s in services if not s.get("is_addon"))
            is_bike = bool(BookingService._BIKE_WORD.search(types.get(vt) or ""))
            bikes = self._variant_count(base) + sum(int(q) for sid, q in quantities.items() if any(str(s["_id"]) == sid and BookingService._BIKE_WORD.search(s.get("name", "")) and "polish" not in s.get("name", "").lower() for s in services))
            subtotal = sum(self._price_for(s, vt) * int(quantities.get(str(s["_id"]), 1)) for s in services)
            if key in merged:
                merged[key]["quantity"] += 1
                merged[key]["count"] += 1
                merged[key]["subtotal"] = round(merged[key]["subtotal"] + subtotal, 2)
            else:
                merged[key] = {
                    "vehicle_type": vt,
                    "type_name": types.get(vt) or c.get("vehicle_label") or "Vehicle",
                    "count": bikes if is_bike else 1,
                    "quantity": 1,
                    "service_ids": service_ids,
                    "service_quantities": quantities,
                    "service_name": self._display_name(base) if is_bike else base.get("name"),
                    "subtotal": round(subtotal, 2),
                }
        lines = list(merged.values())
        if not lines:
            await self._start_type_step(wa_id, phone, customer_id, {"lines": []})
            return
        data["lines"] = lines
        address = await self.addresses.find_by_id(cars[0].get("address_id") or "")
        if not address or address.get("owner_id") != customer_id:
            await self._start_address_step(wa_id, phone, customer_id, data)
            return
        data["address_id"] = str(address["_id"])
        data["address_label"] = _short(address.get("line1") or address.get("label") or "your address", 60)
        if not await self._resolve_center_for(wa_id, phone, data, address):
            return
        try:
            await self._visit_quote(customer_id, data)  # today's prices, not last visit's
        except AppException:
            await self._start_type_step(wa_id, phone, customer_id, {"lines": []})
            return
        await self.wa.send_text(phone, f"Same as last time 👍\n\n{self._lines_summary(lines)}\n📍 {data['address_label']}")
        await self._start_plan_choice(wa_id, phone, customer_id, data)

    # -- payment choice (stateless — booking id rides in the button id) --

    async def _on_pay_choice(self, phone: str, customer_id: str, value: str) -> None:
        try:
            _, choice, booking_id = value.split(":", 2)
        except ValueError:
            return
        booking = await self.booking_service.repo.find_by_id(booking_id)
        if not booking or booking.get("customer_id") != customer_id:
            await self.wa.send_text(phone, "Hmm, I couldn't find that booking. Type *hi* for the menu.")
            return
        if booking.get("payment_status") == "paid":
            await self.wa.send_text(phone, f"Booking *{booking['booking_number']}* is already paid ✅")
            return
        if booking.get("status") == "cancelled":
            await self.wa.send_text(phone, f"Booking *{booking['booking_number']}* was cancelled — nothing to pay.")
            return

        # A multi-vehicle visit is paid as ONE: amount and settlement cover
        # every car on it.
        cars = await self.booking_service._visit_cars(booking)
        # What is still owed on the visit (amount_due — the same figure the pay link charges and the captain collects),
        # so a part-paid or wallet-applied visit is never told the full bill.
        from app.services import booking_money as _bm

        visit_total = round(sum(_bm.amount_due(c) for c in cars), 2)
        if choice == "cash":
            if any(c.get("prepaid_only") for c in cars):
                await self.wa.send_buttons(
                    phone,
                    f"*{booking['booking_number']}* is prepaid — it can only be paid online.",
                    [{"id": f"pay:online:{booking_id}", "title": "💳 Pay Online Now"}],
                )
                return
            no_cash = await self.booking_service.no_cash_items(booking)
            if no_cash:
                await self.wa.send_buttons(
                    phone,
                    f"{no_cash} doesn't allow cash on service — *{booking['booking_number']}* is paid online.",
                    [{"id": f"pay:online:{booking_id}", "title": "💳 Pay Online Now"}],
                )
                return
            if booking.get("status") == "awaiting_payment":
                # This booking isn't real yet — nothing was dispatched, no
                # one was told. Choosing cash here is the actual promotion
                # step (same one the web app's "Pay cash instead" button
                # triggers): it confirms the booking, enters the manager's
                # queue, and sends the normal booking-confirmed message.
                try:
                    # notify_background=False — the very next line sends
                    # this thread's own confirmation text, which must not
                    # race the announcement's WhatsApp send.
                    if booking.get("booking_group_id"):
                        await self.booking_service.switch_group_to_cash(booking["booking_group_id"], customer_id, notify_background=False)
                    else:
                        await self.booking_service.switch_to_cash(booking_id, customer_id, notify_background=False)
                except AppException as exc:
                    await self.wa.send_text(phone, f"Couldn't switch this to cash: {exc.message}")
                    return
                await self._void_links_for_cash(cars)
                await self.wa.send_text(
                    phone,
                    f"Booking *{booking['booking_number']}* is confirmed ✅ — pay the captain "
                    f"*₹{visit_total:g}* in cash after the wash.",
                )
                return
            # Back to cash after an earlier "Pay online" tap: the unpaid
            # cars are cash again (the captain collects; no online-payment
            # chasing). Already-paid cars keep how they were actually paid.
            for car in cars:
                if car.get("payment_status") != "paid" and car.get("payment_method") == "online":
                    await self.booking_service.repo.update_by_id(str(car["_id"]), {"payment_method": "cash"})
            await self._void_links_for_cash(cars)
            await self.wa.send_text(
                phone,
                f"Noted 💵 — pay the captain *₹{visit_total:g}* in cash after the wash. "
                "Changed your mind? Just tap *Pay Online Now* above any time before the service.",
            )
            return

        # Online: flip the booking to the online method (so the web app's
        # "Pay online" button also works for it) and drop a Razorpay
        # Payment Link right here in the chat. The link is marked paid by
        # the signature-verified browser callback or the reminder-loop
        # sweep — whichever lands first; the chat gets a ✅ then.
        from app.services.payment_service import PaymentService

        try:
            unpaid = [c for c in cars if c.get("payment_status") != "paid"]
            # Only what's still owed turns online — a car already paid in
            # cash keeps saying so (the captain's cash ledger reads it).
            for car in unpaid:
                if car.get("payment_method") == "cash":
                    await self.booking_service.repo.update_by_id(str(car["_id"]), {"payment_method": "online"})
            link = await self._open_payment_link(booking_id, unpaid or [booking])
            if not link:
                link = await PaymentService(self.db).create_payment_link(
                    booking, contact_phone=phone, name=booking.get("customer_name"), cars=unpaid or None
                )
        except AppException as exc:
            await self.wa.send_text(phone, f"Couldn't set up the payment: {exc.message}")
            return
        # What the link charges — the SAME sum link creation uses (amount_due, so a part-paid or wallet-applied visit is right).
        due = PaymentService._rupees_to_paise(unpaid or [booking]) / 100
        await self.wa.send_text(
            phone,
            f"Here's your secure payment link for *₹{due:g}* "
            f"(UPI, cards, netbanking — powered by Razorpay):\n\n{link['short_url']}\n\n"
            "I'll confirm right here the moment it's received ✅",
        )

    async def _void_links_for_cash(self, cars: list[dict]) -> None:
        """Cash replaces online (PAY-06): the payment link sent for these
        cars must stop being payable, or the customer can pay twice (the
        second payment parked for a refund). Best effort — a link Razorpay
        won't cancel stays for the paid-twice safety net."""
        from app.services.payment_service import PaymentService

        unpaid = [str(c["_id"]) for c in cars if c.get("_id") and c.get("payment_status") != "paid"]
        if not unpaid:
            return
        try:
            await PaymentService(self.db).void_open_links(unpaid, "customer chose cash on WhatsApp")
        except Exception:  # noqa: BLE001
            logger.exception("Could not void the open payment link(s) for %s", unpaid)

    async def _open_payment_link(self, booking_id: str, unpaid: list[dict]) -> dict | None:
        """A still-open link for exactly these cars and this amount — a
        second "Pay online" tap (or a reminder's button) re-sends it rather
        than minting another live link for the same money. Same lookup as
        PaymentService.captain_payment_link."""
        from app.services.payment_service import PaymentService

        existing = await self.db.payment_orders.find_one(
            {
                "kind": "link", "status": "created", "amount_paise": PaymentService._rupees_to_paise(unpaid),
                "short_url": {"$exists": True},
                "$or": [{"booking_id": booking_id, "booking_ids": {"$exists": False}}, {"booking_ids": [str(c["_id"]) for c in unpaid]}],
            }
        )
        return {"short_url": existing["short_url"]} if existing else None

    async def send_payment_reminder(self, booking: dict) -> bool:
        """A proactive "still hasn't paid" nudge with the SAME tappable
        buttons _on_confirm sends right after booking — called from the
        reminder sweep (main.py), not the webhook dispatcher. Stateless by
        design: whichever button gets tapped, whenever, is handled by the
        "pay:" intercept above exactly as if it just arrived — including
        promoting an AWAITING_PAYMENT booking to real (see the cash branch
        above), so this is safe to send for a booking still waiting to be
        confirmed, not just an already-real one that's merely unpaid.

        This is a plain interactive message, not an approved template —
        it only actually reaches the customer within WhatsApp's 24h
        session window. The caller (find_bookings_payment_reminder_due's
        sweep) already sends the approved wa_event="payment_pending"
        template alongside this, which is the one guaranteed to land
        outside that window; this is the nicer, tappable version for
        whenever the window is open. Best-effort — a failed send here
        must never be treated as the reminder itself having failed."""
        phone = booking.get("customer_phone")
        if not phone or float(booking.get("total_amount") or 0) < 1:
            return False
        amount = booking.get("total_amount")
        booking_id = str(booking.get("_id") or booking.get("id"))
        if await self.booking_service.visit_is_online_only(booking):
            return await self.wa.send_buttons(
                phone,
                f"⏳ *{booking.get('booking_number')}* is still waiting on payment — *₹{amount}*.\nPay online to confirm it.",
                [{"id": f"pay:online:{booking_id}", "title": "💳 Pay Online Now"}],
            )
        return await self.wa.send_buttons(
            phone,
            f"⏳ *{booking.get('booking_number')}* is still waiting on payment — *₹{amount}*.\n"
            "Pay online now, or choose cash and we'll confirm it straight away.",
            [
                {"id": f"pay:online:{booking_id}", "title": "💳 Pay Online Now"},
                {"id": f"pay:cash:{booking_id}", "title": "💵 Cash After Wash"},
            ],
        )

    # -- confirm & create ---------------------------------------------

    async def _booked_already(self, customer_id: str, data: dict, lines: list[dict]) -> dict | None:
        """This customer's live booking for the same vehicle type(s), day
        and slot — what a second Confirm tap collides with."""
        try:
            day = datetime.strptime(str(data.get("date")), "%Y-%m-%d")
        except ValueError:
            return None
        types = [l.get("vehicle_type") for l in lines if l.get("vehicle_type")]
        return await self.bookings.collection.find_one(
            {
                "customer_id": customer_id,
                "scheduled_date": day,
                "scheduled_slot": data.get("slot"),
                "status": {"$in": _LIVE_STATUSES},
                "is_deleted": {"$ne": True},
                **({"vehicle_type": {"$in": types}} if types else {}),
            },
            sort=[("created_at", -1)],
        )

    async def _on_coupon_button(self, wa_id, phone, customer_id, data, value: str) -> None:
        """"Have A Coupon Code" asks for the code; "Remove Coupon" drops it."""
        if value == "confirm:remove":
            data.pop("coupon_code", None)
            try:
                quote = await self._visit_quote(customer_id, data)
            except AppException as exc:
                await self.wa.send_text(phone, f"{exc.message} Type *hi* to start again.")
                await self._set_state(wa_id, None, {})
                return
            await self._send_confirm(wa_id, phone, data, quote, header="Coupon removed. Confirm your booking:")
            return
        data.pop("strikes", None)
        await self._set_state(wa_id, "q_coupon", data)
        await self.wa.send_text(phone, "Please type your coupon code 🏷\n\n(Or type *cancel* to stop.)")

    async def _on_coupon(self, wa_id, phone, customer_id, data, kind, value):
        """The typed code (any case or spacing). Valid -> the summary again
        with the discount and the new total; invalid -> "Invalid Coupon
        Code" with the three buttons. Checked by the same quote the booking
        uses; nothing is consumed until Confirm creates the booking."""
        if kind == "reply" and str(value).startswith("confirm:"):
            # A stale button from the summary above: treat it as that tap.
            await self._on_confirm(wa_id, phone, customer_id, data, kind, value)
            return
        if kind != "text":
            await self._nudge(wa_id, phone, "q_coupon", data, "Please *type* your coupon code, or type *cancel* to stop.", str(value))
            return
        if intent.yes_no(str(value)) == "no" or intent.normalize(str(value)) in ("skip", "no coupon", "none", "no code", "back"):
            # "No coupon" — back to the summary, nothing applied.
            try:
                quote = await self._visit_quote(customer_id, data)
            except AppException as exc:
                await self.wa.send_text(phone, f"{exc.message} Type *hi* to start again.")
                await self._set_state(wa_id, None, {})
                return
            await self._send_confirm(wa_id, phone, data, quote)
            return
        code = "".join(str(value).split()).upper()
        if not code or len(code) > 40:
            await self._coupon_invalid(wa_id, phone, data, "Invalid Coupon Code")
            return
        trial = {**data, "coupon_code": code}
        try:
            quote = await self._visit_quote(customer_id, trial)
        except AppException as exc:
            await self.wa.send_text(phone, f"{exc.message} Type *hi* to start again.")
            await self._set_state(wa_id, None, {})
            return
        if quote.get("coupon_error") or not quote.get("coupon_code"):
            reason = quote.get("coupon_error") or ""
            generic = not reason or reason.lower().startswith("invalid coupon")
            await self._coupon_invalid(wa_id, phone, data, "Invalid Coupon Code" if generic else f"Invalid Coupon Code\n{reason}")
            return
        data["coupon_code"] = quote["coupon_code"]
        await self._send_confirm(
            wa_id, phone, data, quote,
            header=f"Coupon applied ✅ You save ₹{float(quote.get('coupon_discount') or 0):g}.\nConfirm your booking:",
        )

    async def _coupon_invalid(self, wa_id, phone, data, text: str) -> None:
        data.pop("coupon_code", None)
        data.pop("strikes", None)
        await self.wa.send_buttons(
            phone, text,
            [{"id": "confirm:coupon", "title": "Have A Coupon Code"}, {"id": "confirm:yes", "title": "✅ Confirm"}, {"id": "confirm:no", "title": "❌ Cancel"}],
        )
        await self._set_state(wa_id, "confirm", data)

    async def _on_confirm(self, wa_id, phone, customer_id, data, kind, value):
        if kind != "reply" or not value.startswith("confirm:"):
            await self._nudge(wa_id, phone, "confirm", data, "Tap *Confirm* or *Cancel* above 👆", str(value))
            return
        if value in ("confirm:coupon", "confirm:remove"):
            await self._on_coupon_button(wa_id, phone, customer_id, data, value)
            return
        if value == "confirm:no":
            # Give the held seat back immediately instead of waiting for expiry.
            if data.get("center_id") and data.get("date") and data.get("slot"):
                await self.booking_service.release_hold(customer_id, data["center_id"], data["date"], data["slot"])
            await self._set_state(wa_id, None, {})
            await self.wa.send_text(phone, "No problem — nothing was booked. Type *hi* any time.")
            return
        customer = await self.users.find_by_id(customer_id)
        lines = data.get("lines") or []
        if not customer or not lines or not data.get("address_id") or not data.get("date") or not data.get("slot"):
            await self.wa.send_text(phone, "Hmm, that booking got lost along the way — let's start again. Type *hi*.")
            await self._set_state(wa_id, None, {})
            return
        from app.services.notification_service import whatsapp_muted_for

        try:
            # This chat answers the customer itself, right below ("🎉
            # Booking confirmed!" with the service code + pay buttons), so
            # the announcement's WhatsApp template to the same customer
            # would be a second confirmation — muted for them only; the
            # in-app row and the manager's alert are untouched.
            with whatsapp_muted_for(customer_id):
                result = await self.booking_service.create_quick_booking(
                    QuickBookingRequest(
                        customer_name=_clean_name(customer.get("full_name") or "") or "Customer",
                        customer_phone=customer.get("phone") or phone,
                        address_id=data["address_id"],
                        lines=self._quick_lines(lines),
                        scheduled_date=data["date"],
                        scheduled_slot=data["slot"],
                        customer_notes="Booked via WhatsApp",
                        coupon_code=data.get("coupon_code") or None,
                        city=data.get("city") or None,  # the booking stores the city as the customer knows it
                    ),
                    customer=customer,
                    # The bot confirms first and offers a pay link right after —
                    # so the visit is created REAL (cash), never parked
                    # awaiting payment (source != "app") — unless it is a
                    # PREPAID visit, which is parked and paid by the link below.
                    # The pin the customer shared is trusted (allow_pinless for
                    # the rare typed-only address).
                    source="whatsapp",
                    allow_pinless=True,
                    # The bot's own "confirmed" text follows immediately — the
                    # announcement's WhatsApp send must finish first.
                    notify_background=False,
                )
        except HolidayException as exc:
            # A holiday declared since the seat was held: nothing was booked.
            if data.get("center_id"):
                await self.booking_service.release_hold(customer_id, data["center_id"], data["date"], data["slot"])
            await self.wa.send_text(phone, friendly_refusal(exc))
            data.pop("date", None), data.pop("slot", None)
            await self._start_when_step(wa_id, phone, data, quiet_holiday=True)
            return
        except AppException as exc:
            # A double-tapped Confirm: the first tap booked it, this one hit
            # the one-booking-per-slot guard. Say so, don't offer new times.
            existing = await self._booked_already(customer_id, data, lines)
            if existing:
                await self._set_state(wa_id, None, {})
                await self.wa.send_text(
                    phone,
                    f"✅ You're already booked — *{existing['booking_number']}* · {self._day_label(data.get('date'))} · "
                    f"{format_slot_12h(data.get('slot'))}. Type *hi* for the menu.",
                )
                return
            # The coupon stopped working between the preview and the tap (the
            # last use was taken, it expired): say so and show the summary
            # again without it, the seat still held.
            if data.get("coupon_code"):
                dropped = data.pop("coupon_code")
                try:
                    requote = await self._visit_quote(customer_id, data)
                except AppException:
                    requote = {}
                if requote:
                    await self._send_confirm(
                        wa_id, phone, data, requote, header=f"Coupon {dropped} can't be used any more ({exc.message.rstrip('.')}).\nConfirm your booking:",
                    )
                    return
            # Most common real cause: the slot filled up (web + WhatsApp
            # draw from the same capacity pool) between listing and
            # confirming — offer a fresh pick rather than dead-ending.
            await self.wa.send_text(phone, f"Couldn't complete the booking: {exc.message}")
            await self._start_when_step(wa_id, phone, data)
            return
        await self._set_state(wa_id, None, {})
        numbers = " + ".join(result.get("booking_numbers") or [])
        total = float(result.get("total_amount") or 0)
        code = result.get("service_code")
        travel_charge = float(result.get("travel_charge") or 0)
        travel_line = f"🚗 Distance charge: ₹{travel_charge:g}\n" if travel_charge > 0 else ""
        first = (result.get("bookings") or [{}])[0]
        if result.get("prepaid_only") and result.get("awaiting_payment"):
            # Prepaid: nothing is confirmed until it's paid — the link is the
            # only way forward (no cash button), and settlement confirms it.
            window = int((await self.booking_service.policy_service.get_policy()).get("payment_window_minutes", 30))
            link = result.get("payment_link")
            await self.wa.send_text(
                phone,
                "💳 Almost done — this booking is prepaid.\n\n"
                f"🧾 *{numbers}*\n"
                f"{self._lines_summary(lines)}\n"
                f"{self._city_line(data)}"
                f"📅 {self._day_label(data.get('date'))} · {format_slot_12h(data.get('slot'))}\n"
                f"{travel_line}"
                f"💰 Total: ₹{total:g}\n\n"
                + (f"Pay within {window} min to confirm:\n{link}" if link else f"Pay within {window} min to confirm.")
                + await self._water_note(lines, AFTER_CONFIRM),
            )
            if not link and first.get("id"):
                await self.wa.send_buttons(phone, "Tap to get your payment link.", [{"id": f"pay:online:{first['id']}", "title": "💳 Pay Online Now"}])
            return
        plan_line = ""
        total_label = "Total"
        if first.get("id"):
            booked = await self.bookings.find_by_id(first["id"])
            if booked and booked.get("subscription_id") and ObjectId.is_valid(booked["subscription_id"]):
                sub = await self.db.user_subscriptions.find_one({"_id": ObjectId(booked["subscription_id"])}, {"remaining_service_count": 1})
                left = int((sub or {}).get("remaining_service_count") or 0)
                plan_line = f"🎟 Covered by your plan — {left} wash{'' if left == 1 else 'es'} left\n"
                extras_total = round(sum(float(e["amount"]) for l in lines for e in l.get("extras") or []), 2)
                if extras_total > 0:
                    plan_line += f"➕ Add-ons (paid): ₹{extras_total:g}\n"
                    total_label = "You pay"
        await self.wa.send_text(
            phone,
            "🎉 Booking confirmed!\n\n"
            f"🧾 *{numbers}*\n"
            f"{self._lines_summary(lines)}\n"
            f"{self._city_line(data)}"
            f"📅 {self._day_label(data.get('date'))} · {format_slot_12h(data.get('slot'))}\n"
            f"{plan_line}"
            f"{travel_line}"
            f"💰 {total_label}: ₹{total:g}\n\n"
            + (f"🔐 Your service code: *{code}*\nShare it with the captain when they arrive.\n\n" if code else "")
            + "Our captain's details will be shared here once assigned."
            + await self._water_note(lines, AFTER_CONFIRM),
        )
        # Founder rule: every service booking takes cash OR online. The
        # buttons are stateless (booking id rides in the button id), so
        # the customer can tap them any time later too — see the "pay:"
        # intercept in the dispatcher. One button pair for the whole visit.
        if total >= 1 and first.get("id"):
            await self.wa.send_buttons(
                phone,
                "How would you like to pay?",
                [
                    {"id": f"pay:online:{first['id']}", "title": "💳 Pay Online Now"},
                    {"id": f"pay:cash:{first['id']}", "title": "💵 Cash After Wash"},
                ],
            )
