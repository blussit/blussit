"""
2026-12-18 Meta template rewire: booking_confirmed → v8 (v7 is a burned name), the captain_* events carry the
service code as their LAST parameter, the arrival message sends it, the newest APPROVED version of a mapped name
wins, and a staff temp password goes out through the AUTHENTICATION template with its Copy Code button.
"""
import re
from pathlib import Path

import pytest
from bson import ObjectId

from app.core.config import settings
from app.models.enums import NotificationType
from app.services import whatsapp_service
from app.services.booking_service import BookingService
from app.services.notification_service import NotificationService
from app.services.whatsapp_crm_service import (
    CURRENT_TEMPLATE_DEFS,
    EVENT_TEMPLATE_FALLBACKS,
    EVENT_TEMPLATES,
    SUPERSEDED_TEMPLATE_NAMES,
    WhatsAppCrmService,
)
from app.services.whatsapp_service import SendOutcome, WhatsAppService

pytestmark = pytest.mark.asyncio

MARK = {"rewire_dec18": True}


def _def(name):
    return next(d for d in CURRENT_TEMPLATE_DEFS if d["name"] == name)


def _slots(body):
    return len(set(re.findall(r"\{\{(\d+)\}\}", body)))


async def test_mapping_points_at_the_new_versions_and_v7_is_burned():
    assert EVENT_TEMPLATES["booking_confirmed"] == "blussit_booking_confirmed_v8"
    assert EVENT_TEMPLATES["captain_assigned"] == "blussit_captain_assigned_v6"
    assert EVENT_TEMPLATES["captain_on_the_way"] == "blussit_captain_on_the_way_v8"
    assert EVENT_TEMPLATES["captain_arrived"] == "blussit_captain_arrived_v3"
    assert EVENT_TEMPLATES["captain_released"] == "blussit_captain_released_v6"
    assert EVENT_TEMPLATE_FALLBACKS["booking_confirmed"] == ("blussit_booking_confirmed_v6", "blussit_booking_confirmed_v5")
    for burned in ("blussit_booking_confirmed_v7", "blussit_captain_on_the_way_v7", "blussit_captain_arrived_v2"):
        assert burned in SUPERSEDED_TEMPLATE_NAMES
        assert all(d["name"] != burned for d in CURRENT_TEMPLATE_DEFS)
        assert burned not in EVENT_TEMPLATES.values() and all(burned not in names for names in EVENT_TEMPLATE_FALLBACKS.values())


async def test_no_code_path_names_blussit_booking_confirmed_v7():
    """Only the burned-names list may mention it — a send or a submit with it can never be approved."""
    app_dir = Path(__file__).resolve().parents[1] / "app"
    hits = []
    for path in app_dir.rglob("*.py"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "booking_confirmed_v7" in line and "SUPERSEDED" not in line and not line.lstrip().startswith(("#", '"blussit_booking_confirmed_v7"')):
                hits.append(f"{path.name}:{n}")
    assert not hits, hits


async def test_definitions_match_what_was_submitted_to_meta():
    confirmed = _def("blussit_booking_confirmed_v8")
    assert _slots(confirmed["body"]) == 7 and "water and electricity" not in confirmed["body"]
    assert confirmed["footer"] == "Please keep water and electricity ready."
    # The captain messages carry the code as the last parameter, in a sentence (a bare "Service code:" line was rejected).
    assert _slots(_def("blussit_captain_assigned_v6")["body"]) == 7
    assert _slots(_def("blussit_captain_on_the_way_v8")["body"]) == 6
    assert "service code for this booking is {{6}}" in _def("blussit_captain_arrived_v3")["body"]
    assert _slots(_def("blussit_captain_released_v6")["body"]) == 5
    for name in ("blussit_captain_on_the_way_v8", "blussit_captain_arrived_v3"):
        assert "Service code:" not in _def(name)["body"]


async def _row(db, cleanup, name, status, params, category="UTILITY"):
    await db.whatsapp_templates.update_one(
        {"name": name},
        {"$set": {"status": status, "category": category, "param_count": params, "has_url_param": True, "disabled": False,
                  "language": "en_US", **MARK}},
        upsert=True,
    )
    cleanup.append(("whatsapp_templates", {"name": name, **MARK}))


async def test_the_newest_approved_version_of_the_mapped_name_carries_the_event(db, cleanup):
    crm = WhatsAppCrmService(db)
    await _row(db, cleanup, "blussit_captain_on_the_way_v6", "APPROVED", 5)
    await _row(db, cleanup, "blussit_captain_on_the_way_v8", "PENDING", 6)
    assert (await crm.event_template_if_ready("captain_on_the_way"))["name"] == "blussit_captain_on_the_way_v6"  # v8 still in review
    await _row(db, cleanup, "blussit_captain_on_the_way_v8", "APPROVED", 6)
    assert (await crm.event_template_if_ready("captain_on_the_way"))["name"] == "blussit_captain_on_the_way_v8"


async def test_arrival_message_sends_the_service_code_last(db, monkeypatch):
    seen = {}

    async def spy(self, user_id, title, message, *a, **kw):
        seen.update(kw=kw, title=title, message=message)

    monkeypatch.setattr(NotificationService, "notify", spy)
    booking = {"_id": ObjectId(), "customer_id": "c1", "booking_number": "BK1042", "service_code": "4821",
               "scheduled_slot": "09:00-12:00", "scheduled_date": None}
    await BookingService(db)._notify_captain_arrived(booking, [booking])
    params = seen["kw"]["wa_params"]
    assert seen["kw"]["wa_event"] == "captain_arrived"
    assert len(params) == 6 and params[5] == "4821"
    # The in-app text is also the plain-text WhatsApp fallback — since 2026-12-20 it carries the code as well.
    assert seen["message"] == "Your captain has arrived for BK1042. Your service code is 4821 — tell it to the captain."


async def _send_arrived(db, cleanup, monkeypatch, phone, params):
    sent = {}

    async def fake(self, phone_, name, p, button_param=None, queue_id=None, language=None):
        sent.update(name=name, params=list(p))
        return SendOutcome(True)

    monkeypatch.setattr(WhatsAppService, "send_event_template_outcome", fake)
    uid = str((await db.users.insert_one({"full_name": "Arrival Cust", "phone": phone, "role": "customer", "is_deleted": False})).inserted_id)
    cleanup.append(("users", {"_id": ObjectId(uid)}))
    cleanup.append(("notifications", {"user_id": uid}))
    cleanup.append(("whatsapp_outbox", {"phone": phone}))
    await NotificationService(db).notify(
        uid, "Captain arrived", "msg", NotificationType.BOOKING, str(ObjectId()),
        wa_event="captain_arrived", wa_params=["Star Wash", "BK1042", "19 Dec 2026", "9:00 AM – 12:00 PM", "Hatchback", "4821"],
    )
    return sent


async def test_arrival_template_with_a_code_slot_gets_all_six_parameters(db, cleanup, monkeypatch):
    await _row(db, cleanup, "blussit_captain_arrived_v3", "APPROVED", 6)
    sent = await _send_arrived(db, cleanup, monkeypatch, "6000000881", None)
    assert sent["name"] == "blussit_captain_arrived_v3" and sent["params"][-1] == "4821" and len(sent["params"]) == 6


async def test_an_older_arrival_template_without_the_slot_gets_the_first_five(db, cleanup, monkeypatch):
    await _row(db, cleanup, "blussit_captain_arrived_v1", "APPROVED", 5)
    # Only the v1 row exists here (the later versions aren't in this database), and the plain-text update (which now
    # carries the code) is refused — v1 is the last resort, trimmed to what it declares.
    async def refused(self, *a, **kw):
        return SendOutcome(False, reason="rejected")

    monkeypatch.setattr(WhatsAppService, "send_generic_outcome", refused)
    sent = await _send_arrived(db, cleanup, monkeypatch, "6000000882", None)
    assert sent["name"] == "blussit_captain_arrived_v1" and len(sent["params"]) == 5 and "4821" not in sent["params"]


async def _temp_password_service(db, cleanup, monkeypatch, category):
    monkeypatch.setattr(settings, "WHATSAPP_TEMP_PASSWORD_TEMPLATE_NAME", "rewire_login_code")
    await _row(db, cleanup, "rewire_login_code", "APPROVED", 1, category=category)
    service = WhatsAppService(db)
    calls = []

    async def fake(phone, name, language, params, button_param=None, extra=None, otp_button=False):
        calls.append({"name": name, "params": params, "otp_button": otp_button})
        return SendOutcome(True)

    monkeypatch.setattr(service.provider, "send_template_outcome", fake)
    return service, calls


async def test_temp_password_uses_the_authentication_template_with_its_copy_code_button(db, cleanup, monkeypatch):
    service, calls = await _temp_password_service(db, cleanup, monkeypatch, "AUTHENTICATION")
    outcome = await service.send_temp_password_outcome("9876543290", "Xk29pQr7Lm")
    assert outcome.ok and calls == [{"name": "rewire_login_code", "params": ["Xk29pQr7Lm"], "otp_button": True}]


async def test_a_password_that_cannot_fit_the_code_template_never_goes_through_it(db, cleanup, monkeypatch):
    service, calls = await _temp_password_service(db, cleanup, monkeypatch, "AUTHENTICATION")
    free_text = []

    async def fake_text(phone, text, extra=None):
        free_text.append(text)
        return SendOutcome(True)

    monkeypatch.setattr(service.provider, "send_outcome", fake_text)
    for password in ("Xk29pQr7LmAbCdEf", "Xk29-pQr7!"):  # 16 characters / symbols
        outcome = await service.send_temp_password_outcome("9876543291", password)
        assert isinstance(outcome, SendOutcome)
    assert calls == []  # never through the code template (it would truncate or fail at Meta)
    assert len(free_text) == 2 and "Xk29pQr7LmAbCdEf" in free_text[0]  # the open-chat free-text path carries the whole password


async def test_a_plain_utility_temp_password_template_is_sent_without_the_button(db, cleanup, monkeypatch):
    service, calls = await _temp_password_service(db, cleanup, monkeypatch, "UTILITY")
    assert (await service.send_temp_password_outcome("9876543292", "Xk29pQr7Lm")).ok
    assert calls[0]["otp_button"] is False


async def test_sender_module_still_exposes_the_outcome_type():
    assert whatsapp_service.SendOutcome is SendOutcome
