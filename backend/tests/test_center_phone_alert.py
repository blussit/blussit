"""
New-booking WhatsApp goes to the center's managers AND to the number registered
on the service center (contact_phone) — once per distinct number — and the
service-done template's "Rate Now" button opens the Google review page.
"""
import pytest
from bson import ObjectId

from app.core.config import settings
from app.services.whatsapp_crm_service import (
    CURRENT_TEMPLATE_DEFS, EVENT_TEMPLATES, EVENT_TEMPLATE_FALLBACKS, GOOGLE_REVIEW_PAGE,
)
from tests.conftest import cleanup, db  # noqa: F401 — fixtures
from tests.test_manager_done_jobs import _create_open_booking, _outbox, rig  # noqa: F401 — fixtures/helpers

CENTER_NUMBER = "9300000111"


async def _set_center_phone(rig, cleanup, phone):
    await rig["db"].service_centers.update_one({"_id": ObjectId(rig["center_id"])}, {"$set": {"contact_phone": phone}})
    cleanup.append(("whatsapp_outbox", {"phone": phone}))
    cleanup.append(("whatsapp_queue", {"user_id": f"center:{rig['center_id']}"}))


@pytest.mark.asyncio
async def test_center_number_gets_the_new_booking_alert(rig, cleanup):
    await _set_center_phone(rig, cleanup, CENTER_NUMBER)
    await _create_open_booking(rig, cleanup, "9666600101")
    rows = await _outbox(rig["db"], CENTER_NUMBER)
    assert len(rows) == 1
    assert "Queue Quentin" in rows[0]["message"]


@pytest.mark.asyncio
async def test_same_number_as_the_manager_is_sent_once(rig, cleanup):
    manager_phone = (await rig["db"].users.find_one({"_id": ObjectId(rig["manager_id"])}))["phone"]
    cleanup.append(("whatsapp_outbox", {"phone": manager_phone}))
    await _set_center_phone(rig, cleanup, f"+91 {manager_phone[:5]} {manager_phone[5:]}")  # same number, other spelling
    await _create_open_booking(rig, cleanup, "9666600102")
    rows = await _outbox(rig["db"], manager_phone)
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_business_number_or_garbage_is_never_used(rig, cleanup, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_BUSINESS_NUMBER", "919300000222")
    await _set_center_phone(rig, cleanup, "9300000222")
    await _create_open_booking(rig, cleanup, "9666600103")
    assert await _outbox(rig["db"], "9300000222") == []
    await _set_center_phone(rig, cleanup, "not a number")
    await _create_open_booking(rig, cleanup, "9666600104")  # must not raise


def test_service_done_template_rate_button_opens_google_review():
    d = next(d for d in CURRENT_TEMPLATE_DEFS if d["name"] == "blussit_service_completed_v6")
    assert d["button_text"] == "Rate Now"
    assert d["button_url"] == GOOGLE_REVIEW_PAGE == "https://g.page/r/CaBw1H7n5WBaEBM/review"
    assert "{{" not in d["button_url"]  # fixed link: no booking id on the button
    assert EVENT_TEMPLATES["service_completed"] == "blussit_service_completed_v6"
    # until v6 is approved the booking-link v5 keeps carrying the message
    assert EVENT_TEMPLATE_FALLBACKS["service_completed"] == ("blussit_service_completed_v5",)
    assert not any(x["name"] == "blussit_service_completed_v5" for x in CURRENT_TEMPLATE_DEFS)
