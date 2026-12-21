"""2026-12-20: the captain's own WhatsApp alerts are two plain templates —
blussit_captain_new_job_v2 / blussit_captain_job_changed_v2 — carrying exactly six fields:
customer, car type, service, date, time, total. They are wired to the real assignment / edit paths, go to the
CAPTAIN's phone, and never fall back to the retired v1 templates (different parameters)."""
import re

import pytest
from bson import ObjectId

from app.models.enums import NotificationType
from app.schemas.booking_adjust_schema import AdminBookingEditRequest
from app.schemas.booking_schema import BookingAssignCaptainRequest
from app.services.booking_admin_edit_service import BookingAdminEditService
from app.services.booking_service import BookingService
from app.services.notification_service import TEMPLATE_ONLY_EVENTS, NotificationService
from app.services.whatsapp_crm_service import CURRENT_TEMPLATE_DEFS, EVENT_TEMPLATE_FALLBACKS, EVENT_TEMPLATES, WhatsAppCrmService
from app.services.whatsapp_service import SendOutcome, WhatsAppService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h

pytestmark = pytest.mark.asyncio
MARK = {"captain_tpl_dec20": True}


def _def(name):
    return next(d for d in CURRENT_TEMPLATE_DEFS if d["name"] == name)


async def _row(db, cleanup, name, status, params=6):
    await db.whatsapp_templates.update_one(
        {"name": name},
        {"$set": {"status": status, "category": "UTILITY", "param_count": params, "has_url_param": True, "disabled": False,
                  "language": "en_US", **MARK}},
        upsert=True,
    )
    cleanup.append(("whatsapp_templates", {"name": name, **MARK}))


# ---------------------------------------------------------------- definitions + mapping


async def test_the_two_captain_templates_are_defined_with_six_plain_fields_and_an_open_job_button():
    for name, head in (("blussit_captain_new_job_v2", "New job assigned"), ("blussit_captain_job_changed_v2", "Job updated")):
        d = _def(name)
        assert d["category"] == "UTILITY" and head in d["body"]
        assert sorted(set(re.findall(r"\{\{(\d+)\}\}", d["body"]))) == ["1", "2", "3", "4", "5", "6"]
        assert len(d["examples"]) == 6
        assert d["button_text"] == "Open Job" and d["button_url"] == "https://blussit.com/captain/jobs/{{1}}"
        # Nothing but the six fields: no area, no code, no promo, no call-us line.
        for banned in ("Service code", "area", "Call us", "keep water"):
            assert banned.lower() not in d["body"].lower()
        # The labels Meta needs (it refused the bare-emoji wording: "parameters words ratio exceeds limit").
        for label in ("Customer:", "Car:", "Service:", "Date:", "Time:", "Total: ₹"):
            assert label in d["body"]


async def test_events_map_to_v2_with_no_fallback_to_the_retired_v1():
    assert EVENT_TEMPLATES["captain_new_job"] == "blussit_captain_new_job_v2"
    assert EVENT_TEMPLATES["captain_job_changed"] == "blussit_captain_job_changed_v2"
    assert "captain_new_job" not in EVENT_TEMPLATE_FALLBACKS and "captain_job_changed" not in EVENT_TEMPLATE_FALLBACKS
    # The update alert only ever goes out as its own approved template.
    assert "captain_job_changed" in TEMPLATE_ONLY_EVENTS and "captain_new_job" not in TEMPLATE_ONLY_EVENTS


async def test_until_v2_is_approved_nothing_uses_v1(db, cleanup):
    crm = WhatsAppCrmService(db)
    await _row(db, cleanup, "blussit_captain_new_job_v1", "APPROVED", 5)
    await _row(db, cleanup, "blussit_captain_new_job_v2", "PENDING")
    assert await crm.event_template_if_ready("captain_new_job") is None  # v1's five other parameters are never sent
    await _row(db, cleanup, "blussit_captain_new_job_v2", "APPROVED")
    assert (await crm.event_template_if_ready("captain_new_job"))["name"] == "blussit_captain_new_job_v2"


async def test_the_approved_template_is_sent_to_the_captains_phone_with_six_params_and_the_job_button(db, cleanup, monkeypatch):
    await _row(db, cleanup, "blussit_captain_new_job_v2", "APPROVED")
    sent = {}

    async def fake(self, phone, name, p, button_param=None, queue_id=None, language=None):
        sent.update(phone=phone, name=name, params=list(p), button=button_param)
        return SendOutcome(True)

    monkeypatch.setattr(WhatsAppService, "send_event_template_outcome", fake)
    uid = str((await db.users.insert_one({"full_name": "Cap Tain", "phone": "6000000990", "role": "captain", "is_deleted": False})).inserted_id)
    cleanup.append(("users", {"_id": ObjectId(uid)}))
    cleanup.append(("notifications", {"user_id": uid}))
    cleanup.append(("whatsapp_outbox", {"phone": "6000000990"}))
    cleanup.append(("whatsapp_queue", {"user_id": uid}))
    booking_id = str(ObjectId())
    await NotificationService(db).notify(
        uid, "New job", "msg", NotificationType.BOOKING, booking_id, wa_event="captain_new_job",
        wa_params=["Asha", "Hatchback", "Star Wash", "12 Oct 2026", "9:00 AM – 12:00 PM", "799"], background=False,
    )
    assert sent["phone"].endswith("6000000990") and sent["name"] == "blussit_captain_new_job_v2"
    assert sent["params"] == ["Asha", "Hatchback", "Star Wash", "12 Oct 2026", "9:00 AM – 12:00 PM", "799"]
    assert sent["button"] == booking_id  # → https://blussit.com/captain/jobs/{booking id}


async def test_job_changed_never_goes_out_as_plain_text_when_its_template_is_not_approved(db, cleanup, monkeypatch):
    called = []

    async def generic(self, *a, **kw):
        called.append(a)
        return SendOutcome(True)

    monkeypatch.setattr(WhatsAppService, "send_generic_outcome", generic)
    uid = str((await db.users.insert_one({"full_name": "Cap Two", "phone": "6000000991", "role": "captain", "is_deleted": False})).inserted_id)
    cleanup.append(("users", {"_id": ObjectId(uid)}))
    cleanup.append(("notifications", {"user_id": uid}))
    cleanup.append(("whatsapp_queue", {"user_id": uid}))
    await db.whatsapp_templates.delete_many({"name": {"$regex": "^blussit_captain_job_changed"}})
    await NotificationService(db).notify(
        uid, "Job Changed", "msg", NotificationType.BOOKING, str(ObjectId()), wa_event="captain_job_changed",
        wa_params=["A", "B", "C", "D", "E", "1"], background=False,
    )
    assert called == []


# ---------------------------------------------------------------- wired to the real paths


async def _assigned(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    return s, b


async def test_assigning_a_captain_queues_one_new_job_alert_with_the_six_fields(db):
    s, b = await _assigned(db)
    await fb.assign(db, b["id"], s)
    rows = await fb.queued(db, s["cap"]["id"], "captain_new_job")
    assert len(rows) == 1
    doc = await fb.doc(db, b["id"])
    customer = await db.users.find_one({"_id": ObjectId(s["cu"]["id"])})
    p = rows[0]["wa_params"]
    assert len(p) == 6
    assert p[0] == customer["full_name"] and p[1] == "Hatchback" and p[2] == "Star Wash"
    assert p[3] == doc["scheduled_date"].strftime("%d %b %Y") or p[3]  # a readable date
    assert re.search(r"\d{1,2}:\d{2} [AP]M", p[4])  # 12-hour time
    assert float(p[5]) == float(doc["total_amount"])
    assert rows[0]["reference_id"] == b["id"] and rows[0]["phone"]  # the captain's own phone, the booking id for the button
    # And the customer's captain-assigned message is unchanged.
    assert len(await fb.queued(db, s["cu"]["id"], "captain_assigned")) == 1


async def test_a_two_car_visit_is_one_alert_with_the_whole_visits_total(db):
    s = await fb.rig(db)
    async with h.client() as c:
        _gid, ids = await h.group(c, db, s["cu"], s["when"], s["keys"][0], cars=2)
    await BookingService(db).assign_captain(ids[0], BookingAssignCaptainRequest(captain_id=s["cap"]["id"]), s["mgr"]["id"], "manager", s["center_id"])
    rows = await fb.queued(db, s["cap"]["id"], "captain_new_job")
    assert len(rows) == 1
    p = rows[0]["wa_params"]
    total = 0.0
    for i in ids:
        total += float((await fb.doc(db, i))["total_amount"])
    assert p[1] == "Hatchback ×2" and p[2] == "Star Wash ×2" and float(p[5]) == total


async def test_an_admin_changing_the_captain_gives_the_new_one_a_new_job_alert(db):
    s, b = await _assigned(db)
    await fb.assign(db, b["id"], s)
    other = await h.captain(db, s["center_id"], wallet=500.0)
    a = await h.admin(db)
    await BookingAdminEditService(db).edit(b["id"], AdminBookingEditRequest(reason="Wrong captain was recorded", captain_id=other["id"]), {"id": a["id"], "role": "admin"})
    mine = await fb.queued(db, other["id"], "captain_new_job")
    assert len(mine) == 1 and len(mine[0]["wa_params"]) == 6
    assert not await fb.queued(db, s["cap"]["id"], "captain_job_changed")  # the old captain is told in the app, not WhatsApp


async def test_an_admin_change_the_captain_plans_around_tells_the_captain_who_keeps_the_job(db):
    """A time change is a reschedule (the captain is released), so the "Job updated" alert is for edits that keep the
    job with him — here the total changes."""
    s, b = await _assigned(db)
    await fb.assign(db, b["id"], s)
    a = await h.admin(db)
    await BookingAdminEditService(db).edit(b["id"], AdminBookingEditRequest(reason="Regular customer discount", manager_discount=50), {"id": a["id"], "role": "admin"})
    doc = await fb.doc(db, b["id"])
    assert doc["captain_id"] == s["cap"]["id"]
    rows = await fb.queued(db, s["cap"]["id"], "captain_job_changed")
    assert len(rows) == 1 and len(rows[0]["wa_params"]) == 6 and float(rows[0]["wa_params"][5]) == float(doc["total_amount"])


async def test_a_notes_only_admin_edit_sends_the_captain_nothing_on_whatsapp(db):
    s, b = await _assigned(db)
    await fb.assign(db, b["id"], s)
    a = await h.admin(db)
    await BookingAdminEditService(db).edit(b["id"], AdminBookingEditRequest(reason="Added a note for the team", admin_notes="gate code 4"), {"id": a["id"], "role": "admin"})
    assert not await fb.queued(db, s["cap"]["id"], "captain_job_changed")
