"""2026-12-20: EVERY way a booking becomes real sends the SAME confirmation — event `booking_confirmed`
(blussit_booking_confirmed_v8) with seven parameters [service, reference, date, time, car, SERVICE CODE, total] — and
the captain's arrival / on-the-way messages carry the code again (in the template AND in the plain-text fallback)."""
import re
from datetime import datetime, timezone

import pytest
from bson import ObjectId

from app.models.enums import NotificationType
from app.schemas.booking_schema import VerifyVehicleRequest
from app.services.booking_service import BookingService
from app.services.notification_service import MUST_CARRY, NotificationService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests import test_fix_coreb_helpers as hb
from tests.factories import get_hatchback_type_id, get_star_wash_service_id

pytestmark = pytest.mark.asyncio
GPS = {"latitude": 22.7, "longitude": 75.8}


@pytest.fixture
def sent(monkeypatch):
    calls: list[dict] = []
    real = NotificationService.notify

    async def spy(self, user_id, title, message, *args, **kwargs):
        calls.append({"user_id": user_id, "title": title, "message": message, **kwargs})
        return await real(self, user_id, title, message, *args, **kwargs)

    monkeypatch.setattr(NotificationService, "notify", spy)
    return calls


async def _assert_confirmation(db, sent, customer_id: str, booking_ids: list[str], *, one: bool = True):
    mine = [x for x in sent if x["user_id"] == customer_id and x.get("wa_event") == "booking_confirmed"]
    assert len(mine) == 1, [x["title"] for x in sent]
    params = mine[0]["wa_params"]
    assert len(params) == 7, params
    code = (await fb.doc(db, booking_ids[0]))["service_code"]
    assert re.fullmatch(r"\d{4}", code) and params[5] == code
    total = 0.0
    for i in booking_ids:
        total += float((await fb.doc(db, i))["total_amount"])
    assert float(params[6]) == total
    assert all(str(p).strip() for p in params[:5])  # service, reference, date, time, car — none empty
    assert f"service code is {code}" in mine[0]["message"]  # the plain-text twin carries it too


async def test_logged_in_website_single_booking(db, sent):
    s = await fb.rig(db)
    async with h.client() as c:
        r = await h.book(c, db, s["cu"], s["when"], s["keys"][0])
    assert r.status_code == 200, r.text
    await _assert_confirmation(db, sent, s["cu"]["id"], [r.json()["data"]["id"]])


async def test_website_multi_car_visit_is_confirmed_once(db, sent):
    s = await fb.rig(db)
    async with h.client() as c:
        _gid, ids = await h.group(c, db, s["cu"], s["when"], s["keys"][0], cars=2)
    await _assert_confirmation(db, sent, s["cu"]["id"], ids)


async def test_website_quick_booking(db, sent):
    s = await fb.rig(db)
    hatch, star = await get_hatchback_type_id(db), await get_star_wash_service_id(db)
    cu = await db.users.find_one({"_id": ObjectId(s["cu"]["id"])})
    body = {"customer_name": cu["full_name"], "customer_phone": cu["phone"], "address_id": s["cu"]["address_id"],
            "lines": [{"vehicle_type": hatch, "quantity": 1, "service_ids": [star]}],
            "scheduled_date": s["when"], "scheduled_slot": s["keys"][0], "payment_method": "cash"}
    async with h.client() as c:
        r = await c.post("/api/v1/bookings/quick", json=body, headers=s["cu"]["h"])
    assert r.status_code == 200, r.text
    await _assert_confirmation(db, sent, s["cu"]["id"], [b["id"] for b in r.json()["data"]["bookings"]])


async def test_manager_booking_for_a_customer(db, sent):
    s = await fb.rig(db)
    hatch, star = await get_hatchback_type_id(db), await get_star_wash_service_id(db)
    phone = (await db.users.find_one({"_id": ObjectId(s["cu"]["id"])}))["phone"]
    body = {"customer_name": "Staff Booked", "customer_phone": phone, "address_id": s["cu"]["address_id"],
            "lines": [{"vehicle_type": hatch, "quantity": 1, "service_ids": [star]}],
            "scheduled_date": s["when"], "scheduled_slot": s["keys"][0], "payment_method": "cash"}
    async with h.client() as c:
        r = await c.post("/api/v1/bookings/manager-quick", json=body, headers=s["mgr"]["h"])
    assert r.status_code == 200, r.text
    await _assert_confirmation(db, sent, s["cu"]["id"], [b["id"] for b in r.json()["data"]["bookings"]])


async def test_an_online_booking_is_confirmed_when_it_is_paid_not_before(db, sent, monkeypatch):
    h.install_rzp_stub(monkeypatch)
    s = await fb.rig(db)
    async with h.client() as c:
        r = await h.book(c, db, s["cu"], s["when"], s["keys"][0], payment_method="online")
    assert r.status_code == 200, r.text
    bid = r.json()["data"]["id"]
    assert not [x for x in sent if x.get("wa_event") == "booking_confirmed"]
    assert await BookingService(db).confirm_awaiting_payment_booking(bid, "Payment received") is not None
    await _assert_confirmation(db, sent, s["cu"]["id"], [bid])


# ---------------------------------------------------------------- arrival / on the way


async def test_arrival_message_carries_the_code_in_both_the_template_params_and_the_plain_text(db, sent):
    s = await hb.staffed_center(db)
    b = await hb.new_booking(db, s["cu"], s["when"], s["keys"][0])
    await hb.on_the_way(db, b["id"], s["cap"]["id"])
    code = (await hb.booking(db, b["id"]))["service_code"]
    await BookingService(db).verify_vehicle(b["id"], VerifyVehicleRequest(service_code=code, **GPS), s["cap"]["id"])
    arrived = [x for x in sent if x.get("wa_event") == "captain_arrived"]
    assert len(arrived) == 1 and arrived[0]["wa_params"][5] == code and len(arrived[0]["wa_params"]) == 6
    assert code in arrived[0]["message"]  # the generic (plain-text) fallback reads the code too
    assert arrived[0].get("background") is True  # instant: the captain's app never waits on Meta


async def test_manager_confirming_the_arrival_also_sends_the_code(db, sent):
    s = await hb.staffed_center(db)
    b = await hb.new_booking(db, s["cu"], s["when"], s["keys"][0])
    await hb.on_the_way(db, b["id"], s["cap"]["id"])
    code = (await hb.booking(db, b["id"]))["service_code"]
    await BookingService(db).manager_mark_arrived(b["id"], "Captain is at the gate, code lost", s["mgr"]["id"], "manager", s["center_id"])
    arrived = [x for x in sent if x.get("wa_event") == "captain_arrived"]
    assert len(arrived) == 1 and arrived[0]["user_id"] == s["cu"]["id"] and arrived[0]["wa_params"][5] == code


async def test_on_the_way_message_carries_the_code_too(db, sent):
    s = await hb.staffed_center(db)
    b = await hb.new_booking(db, s["cu"], s["when"], s["keys"][0])
    await db.bookings.update_one({"_id": ObjectId(b["id"])}, {"$set": {
        "captain_id": s["cap"]["id"], "status": "assigned", "assigned_at": datetime.now(timezone.utc), "estimated_start_at": datetime.now(timezone.utc)}})
    from app.schemas.booking_schema import HeadingRequest

    await BookingService(db).start_heading(b["id"], HeadingRequest(**GPS), s["cap"]["id"])
    out = [x for x in sent if x.get("wa_event") == "captain_on_the_way"]
    code = (await hb.booking(db, b["id"]))["service_code"]
    assert len(out) == 1 and out[0]["wa_params"][5] == code and code in out[0]["message"]


async def test_a_template_without_the_code_slot_is_only_the_last_resort_for_arrival_and_on_the_way():
    # booking_confirmed's rule, extended: the code must reach the customer even when only an older, shorter template is approved.
    assert MUST_CARRY["captain_arrived"] == 5 and MUST_CARRY["captain_on_the_way"] == 5 and MUST_CARRY["booking_confirmed"] == 5
