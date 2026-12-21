"""2026-12-20: editing a center's opening hours / slot length (or the platform Slot Length) no longer dead-ends on
"N upcoming bookings would lose their slot". The admin previews the plan (every booking old -> new time, over-capacity
warnings, overrides / closures / scheduled capacity that follow), confirms it, and ONE call writes the center and moves
everything in one transaction. Mapping rule: the new slot that contains the old start, else the nearest start."""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.core.exceptions import BadRequestException
from app.services.booking_policy_service import BookingPolicyService
from app.services.booking_service import BookingService
from app.services.capacity_policy_service import CapacityPolicyService
from app.services.slot_change_service import SlotChangeService, map_slot, remap_distribution
from app.utils.slots import generate_slots
from tests import test_fix_core_helpers as h

pytestmark = pytest.mark.asyncio

NEW_LEN = {"slot_duration_minutes": 120}  # the default test center is 09:00-19:00 at 180 -> 09-12, 12-15, 15-18, 18-19


def _slots(start, end, minutes):
    return generate_slots(start, end, minutes)


# ------------------------------------------------------------------ the mapping rule


async def test_map_slot_contains_the_old_start_and_snaps_to_the_nearest_edge():
    new = _slots("09:00", "19:00", 120)  # 09-11, 11-13, 13-15, 15-17, 17-19
    assert map_slot("09:00-12:00", new) == "09:00-11:00"
    assert map_slot("12:00-15:00", new) == "11:00-13:00"
    assert map_slot("15:00-18:00", new) == "15:00-17:00"
    assert map_slot("18:00-19:00", new) == "17:00-19:00"
    # The center now opens later / closes earlier: snap to the first / last slot.
    later = _slots("11:00", "19:00", 180)  # 11-14, 14-17, 17-19
    assert map_slot("09:00-12:00", later) == "11:00-14:00"
    earlier = _slots("09:00", "15:00", 180)  # 09-12, 12-15
    assert map_slot("18:00-19:00", earlier) == "12:00-15:00"
    assert map_slot("15:00-18:00", earlier) == "12:00-15:00"
    # Hours extended: surviving keys keep themselves, a vanished one maps to the slot holding its start.
    extended = _slots("07:00", "19:00", 180)  # 07-10, 10-13, 13-16, 16-19
    assert map_slot("09:00-12:00", extended) == "07:00-10:00"
    assert map_slot("12:00-15:00", extended) == "10:00-13:00"


async def test_remap_distribution_adds_up_merged_slots_and_names_every_new_slot():
    new = _slots("09:00", "19:00", 360)  # 09-15, 15-19
    out = remap_distribution({"09:00-12:00": 4, "12:00-15:00": 3, "15:00-18:00": 2, "18:00-19:00": 1}, new)
    assert out == {"09:00-15:00": 7, "15:00-19:00": 3}
    assert remap_distribution({"09:00-15:00": 5}, new) == {"09:00-15:00": 5, "15:00-19:00": 0}


# ------------------------------------------------------------------ rig


async def _rig(db, **center_kw):
    cid, pin = await h.center(db, **center_kw)
    cu = await h.customer(db, pin)
    adm = await h.admin(db)
    when, keys = await h.slot_keys(db, cid, 2)
    return {"cid": cid, "pin": pin, "cu": cu, "adm": adm, "when": when, "keys": keys}


async def _book(c, db, r, slot, cu=None):
    res = await h.book(c, db, cu or r["cu"], r["when"], slot)
    assert res.status_code == 200, res.text
    return res.json()["data"]["id"] if "id" in res.json()["data"] else res.json()["data"]["bookings"][0]["id"]


async def _preview(c, r, body=None):
    res = await c.post(f"/api/v1/service-centers/{r['cid']}/slot-change/preview", json=body or NEW_LEN, headers=r["adm"]["h"])
    assert res.status_code == 200, res.text
    return res.json()["data"]


async def _save(c, r, **extra):
    return await c.put(f"/api/v1/service-centers/{r['cid']}", json={**NEW_LEN, **extra}, headers=r["adm"]["h"])


async def _drift(db, cid):
    return (await BookingService(db).reconcile_slot_counters(repair=False, center_id=cid))["drift"]


# ------------------------------------------------------------------ preview


async def test_preview_lists_each_booking_old_to_new_and_writes_nothing(db):
    r = await _rig(db)
    async with h.client() as c:
        b1 = await _book(c, db, r, r["keys"][0])
        b2 = await _book(c, db, r, r["keys"][1])
        plan = await _preview(c, r)
    assert plan["changes"] and plan["needs_confirmation"] and plan["token"]
    assert plan["visits_count"] == 2 and plan["bookings_count"] == 2
    by_id = {v["booking_ids"][0]: v for v in plan["visits"]}
    assert (by_id[b1]["old_slot"], by_id[b1]["new_slot"]) == ("09:00-12:00", "09:00-11:00")
    assert (by_id[b2]["old_slot"], by_id[b2]["new_slot"]) == ("12:00-15:00", "11:00-13:00")
    assert by_id[b1]["new_label"] == "9:00 AM – 11:00 AM" and by_id[b1]["date"] == r["when"]
    assert by_id[b1]["customer"] and by_id[b1]["vehicles"] and by_id[b1]["services"]
    assert plan["notify"] == {"customers": 2, "captains": 0}
    assert plan["slots"]["new"][0] == "09:00-11:00"
    center = await db.service_centers.find_one({"_id": ObjectId(r["cid"])})
    assert center["slot_duration_minutes"] == 180  # nothing was written
    assert (await db.bookings.find_one({"_id": ObjectId(b1)}))["scheduled_slot"] == "09:00-12:00"


async def test_preview_is_empty_when_the_slots_do_not_change_or_nothing_live_is_in_them(db):
    r = await _rig(db)
    async with h.client() as c:
        same = await _preview(c, r, {"slot_duration_minutes": 180})
        assert same["changes"] is False and same["needs_confirmation"] is False
        empty = await _preview(c, r)  # slots change but nothing is booked / overridden
        assert empty["changes"] is True and empty["needs_confirmation"] is False and empty["visits_count"] == 0


async def test_preview_leaves_out_cancelled_completed_and_past_days(db):
    r = await _rig(db)
    cu2 = await h.customer(db, r["pin"])
    cu3 = await h.customer(db, r["pin"])
    async with h.client() as c:
        live = await _book(c, db, r, r["keys"][0])
        cancelled = await _book(c, db, r, r["keys"][1], cu2)
        completed_today_slot = await _book(c, db, r, r["keys"][2], cu3)
        past = await _book(c, db, r, r["keys"][3], await h.customer(db, r["pin"]))
    await db.bookings.update_one({"_id": ObjectId(cancelled)}, {"$set": {"status": "cancelled"}})
    await db.bookings.update_one({"_id": ObjectId(completed_today_slot)}, {"$set": {"status": "completed"}})
    yesterday = h.day(-1)
    await db.bookings.update_one(
        {"_id": ObjectId(past)},
        {"$set": {"scheduled_date": datetime.strptime(yesterday, "%Y-%m-%d"), "seat_key.date": yesterday}},
    )
    async with h.client() as c:
        plan = await _preview(c, r)
    moving = [i for v in plan["visits"] for i in v["booking_ids"]]
    assert moving == [live]
    # The completed job's SEAT follows the new key quietly; nothing else is touched.
    assert plan["quiet_seats"] == 1


async def test_preview_groups_a_multi_car_visit_as_one(db):
    r = await _rig(db)
    async with h.client() as c:
        b1 = await _book(c, db, r, r["keys"][0])
    first = await db.bookings.find_one({"_id": ObjectId(b1)})
    clone = {k: v for k, v in first.items() if k != "_id"}
    clone.update({"booking_number": first["booking_number"] + "X", "visit_line_key": "suv#1", "holds_seat": False, "group_offset_minutes": 45,
                  "booking_group_id": "grp-1"})
    second = (await db.bookings.insert_one(clone)).inserted_id
    await db.bookings.update_one({"_id": first["_id"]}, {"$set": {"booking_group_id": "grp-1"}})
    async with h.client() as c:
        plan = await _preview(c, r)
        assert plan["visits_count"] == 1 and plan["bookings_count"] == 2
        assert set(plan["visits"][0]["booking_ids"]) == {b1, str(second)}
        res = await _save(c, r, move_bookings=True, plan_token=plan["token"])
        assert res.status_code == 200, res.text
    rows = await db.bookings.find({"booking_group_id": "grp-1"}).to_list(None)
    assert {x["scheduled_slot"] for x in rows} == {"09:00-11:00"}
    # One seat for the visit, on the new key, and the counters agree with the recount.
    assert await h.owners(db, r["cid"], r["when"], "09:00-11:00") == 1
    assert await _drift(db, r["cid"]) == []


# ------------------------------------------------------------------ apply


async def test_the_old_dead_end_is_now_an_actionable_confirmation_and_moves_nothing(db):
    r = await _rig(db)
    async with h.client() as c:
        b1 = await _book(c, db, r, r["keys"][0])
        res = await _save(c, r)
    assert res.status_code == 400
    msg = res.json()["message"]
    assert "1 upcoming booking" in msg and "confirm the move" in msg
    assert (await db.bookings.find_one({"_id": ObjectId(b1)}))["scheduled_slot"] == "09:00-12:00"
    assert (await db.service_centers.find_one({"_id": ObjectId(r["cid"])}))["slot_duration_minutes"] == 180


async def test_confirmed_save_writes_the_center_and_moves_bookings_seats_and_counters(db):
    r = await _rig(db)
    async with h.client() as c:
        b1 = await _book(c, db, r, r["keys"][0])
        b2 = await _book(c, db, r, r["keys"][1])
        plan = await _preview(c, r)
        res = await _save(c, r, move_bookings=True, plan_token=plan["token"])
        assert res.status_code == 200, res.text
    center = await db.service_centers.find_one({"_id": ObjectId(r["cid"])})
    assert center["slot_duration_minutes"] == 120
    assert "move_bookings" not in center and "plan_token" not in center and "notify_customers" not in center
    one = await db.bookings.find_one({"_id": ObjectId(b1)})
    assert one["scheduled_slot"] == "09:00-11:00" and one["seat_key"]["slot_key"] == "09:00-11:00"
    day = datetime.strptime(r["when"], "%Y-%m-%d")
    assert one["slot_start"].replace(tzinfo=timezone.utc) == (day + timedelta(hours=9) - timedelta(hours=5, minutes=30)).replace(tzinfo=timezone.utc)
    assert (one["slot_end"] - one["slot_start"]) == timedelta(hours=2)
    two = await db.bookings.find_one({"_id": ObjectId(b2)})
    assert two["scheduled_slot"] == "11:00-13:00" and two["seat_key"]["slot_key"] == "11:00-13:00"
    # Counters: the new keys hold the seats, the vanished keys are gone, and a recount finds no drift.
    assert (await h.seat(db, r["cid"], r["when"], "09:00-11:00")).get("booked_count") == 1
    assert (await h.seat(db, r["cid"], r["when"], "09:00-12:00")) == {}
    assert await _drift(db, r["cid"]) == []
    # The customer-facing slot list is the new one and shows the moved booking's slot as taken.
    slots = await BookingService(db).available_slots(r["cid"], r["when"])
    assert [s["key"] for s in slots][:2] == ["09:00-11:00", "11:00-13:00"]
    # History rows on the moved bookings.
    hist = await db.booking_status_history.find({"booking_id": b1, "note": {"$regex": "slot timings"}}).to_list(None)
    assert len(hist) == 1 and "9:00 AM – 12:00 PM" in hist[0]["note"] and "9:00 AM – 11:00 AM" in hist[0]["note"]
    assert hist[0]["changes"] == [{"field": "scheduled_slot", "from": "09:00-12:00", "to": "09:00-11:00"}]
    audit = await db.audit_logs.find_one({"action": "MOVE_BOOKINGS_FOR_SLOT_CHANGE", "target_id": r["cid"]})
    assert audit is not None


async def test_the_new_time_gets_new_reminders_and_a_fitting_exact_start_is_kept(db):
    r = await _rig(db)
    cu2 = await h.customer(db, r["pin"])
    async with h.client() as c:
        keeps = await _book(c, db, r, r["keys"][0])
        resets = await _book(c, db, r, r["keys"][1], cu2)
    keeper = await db.bookings.find_one({"_id": ObjectId(keeps)})
    inside = keeper["slot_start"] + timedelta(minutes=30)  # 09:30 — still inside 09-11
    await db.bookings.update_one({"_id": keeper["_id"]}, {"$set": {"estimated_start_at": inside, "reminder_sent": True, "status": "assigned", "captain_id": None}})
    other = await db.bookings.find_one({"_id": ObjectId(resets)})
    outside = other["slot_start"] + timedelta(minutes=170)  # 14:50 — not inside 11-13
    await db.bookings.update_one({"_id": other["_id"]}, {"$set": {"estimated_start_at": outside, "reminder_sent": True, "customer_reminder_sent_at": datetime.now(timezone.utc)}})
    async with h.client() as c:
        plan = await _preview(c, r)
        assert (await _save(c, r, move_bookings=True, plan_token=plan["token"])).status_code == 200
    k = await db.bookings.find_one({"_id": ObjectId(keeps)})
    o = await db.bookings.find_one({"_id": ObjectId(resets)})
    assert k["estimated_start_at"] == inside and k["reminder_sent"] is False
    assert o["estimated_start_at"] == o["slot_start"] and o["reminder_sent"] is False and o["customer_reminder_sent_at"] is None


async def test_re_applying_the_same_save_is_a_no_op_with_no_second_message(db):
    r = await _rig(db)
    async with h.client() as c:
        b1 = await _book(c, db, r, r["keys"][0])
        plan = await _preview(c, r)
        assert (await _save(c, r, move_bookings=True, plan_token=plan["token"])).status_code == 200
        again = await _save(c, r, move_bookings=True, plan_token=plan["token"])
        assert again.status_code == 200, again.text
    assert (await db.bookings.find_one({"_id": ObjectId(b1)}))["scheduled_slot"] == "09:00-11:00"
    notices = await db.notifications.count_documents({"user_id": r["cu"]["id"], "title": "Booking Time Changed"})
    assert notices == 1
    assert await _drift(db, r["cid"]) == []


async def test_a_stale_token_refuses_the_save(db):
    r = await _rig(db)
    cu2 = await h.customer(db, r["pin"])
    async with h.client() as c:
        await _book(c, db, r, r["keys"][0])
        plan = await _preview(c, r)
        await _book(c, db, r, r["keys"][1], cu2)  # a booking made while the admin was reviewing
        res = await _save(c, r, move_bookings=True, plan_token=plan["token"])
    assert res.status_code == 400 and "review the move again" in res.json()["message"]
    assert (await db.service_centers.find_one({"_id": ObjectId(r["cid"])}))["slot_duration_minutes"] == 180


async def test_a_race_during_the_move_rolls_everything_back(db):
    r = await _rig(db)
    cu2 = await h.customer(db, r["pin"])
    async with h.client() as c:
        b1 = await _book(c, db, r, r["keys"][0])
        b2 = await _book(c, db, r, r["keys"][1], cu2)
    center = await db.service_centers.find_one({"_id": ObjectId(r["cid"])})
    svc = SlotChangeService(db)
    plan = await svc.plan_center(center, NEW_LEN)
    # The SECOND booking changes (a captain gets assigned, say) after the plan was made.
    await db.bookings.update_one({"_id": ObjectId(b2)}, {"$set": {"updated_at": datetime.now(timezone.utc)}})

    async def write(session):
        await db.service_centers.update_one({"_id": center["_id"]}, {"$set": NEW_LEN}, session=session)

    with pytest.raises(BadRequestException) as exc:
        await svc.apply([plan], write=write, notify=False)
    assert "changed while the move was being made" in exc.value.message
    # Nothing half-done: the first booking did not move, the center kept its timings.
    assert (await db.bookings.find_one({"_id": ObjectId(b1)}))["scheduled_slot"] == "09:00-12:00"
    assert (await db.service_centers.find_one({"_id": center["_id"]}))["slot_duration_minutes"] == 180
    assert await _drift(db, r["cid"]) == []


async def test_two_cars_of_one_customer_landing_in_one_slot_is_called_out_not_half_done(db):
    r = await _rig(db)
    async with h.client() as c:
        await _book(c, db, r, r["keys"][0])
        await _book(c, db, r, r["keys"][1])  # same customer, same car type, same day
        plan = await _preview(c, {**r}, {"slot_duration_minutes": 360})  # 09-15 swallows both
        assert plan["conflicts"] and "same slot" in plan["conflicts"][0]
        res = await _save(c, r, slot_duration_minutes=360, move_bookings=True, plan_token=plan["token"])
    assert res.status_code == 400 and "same slot" in res.json()["message"]
    assert (await db.service_centers.find_one({"_id": ObjectId(r["cid"])}))["slot_duration_minutes"] == 180


# ------------------------------------------------------------------ over capacity, overrides, scheduled capacity


async def test_over_capacity_is_a_warning_not_a_blocker_and_the_bookings_stand(db):
    r = await _rig(db, default_slot_capacity=1)
    cu2 = await h.customer(db, r["pin"])
    async with h.client() as c:
        await _book(c, db, r, r["keys"][0])
        await _book(c, db, r, r["keys"][1], cu2)
        plan = await _preview(c, r, {"slot_duration_minutes": 360})  # both land in 09:00-15:00, capacity 1
        assert plan["over_capacity"] == [{"date": r["when"], "slot": "9:00 AM – 3:00 PM", "capacity": 1, "will_have": 2, "over_by": 1}]
        res = await _save(c, r, slot_duration_minutes=360, move_bookings=True, plan_token=plan["token"])
        assert res.status_code == 200, res.text
    assert await h.owners(db, r["cid"], r["when"], "09:00-15:00") == 2
    assert (await h.seat(db, r["cid"], r["when"], "09:00-15:00"))["booked_count"] == 2


async def test_overrides_and_closures_move_with_their_slot_and_merges_keep_the_stricter_state(db):
    r = await _rig(db)
    when, keys = r["when"], r["keys"]
    now = datetime.now(timezone.utc)

    async def row(slot, **kw):
        await db.slot_capacity.update_one(
            {"service_center_id": r["cid"], "date": when, "slot_key": slot},
            {"$set": {"capacity": 3, "booked_count": 0, "held_count": 0, "is_closed": False, "is_override": False, "is_deleted": False, "updated_at": now, **kw}},
            upsert=True,
        )

    await row("15:00-18:00", capacity=3, is_override=True)  # a capacity override -> 15:00-17:00
    await row("18:00-19:00", is_closed=True)  # a closure -> 17:00-19:00
    async with h.client() as c:
        plan = await _preview(c, r)
        assert plan["needs_confirmation"] and {o["new_slot"] for o in plan["overrides"]} == {"3:00 PM – 5:00 PM", "5:00 PM – 7:00 PM"}
        assert (await _save(c, r, move_bookings=True, plan_token=plan["token"])).status_code == 200
    override = await h.seat(db, r["cid"], when, "15:00-17:00")
    assert override["capacity"] == 3 and override["is_override"] is True and override["is_closed"] is False
    closed = await h.seat(db, r["cid"], when, "17:00-19:00")
    assert closed["is_closed"] is True
    assert await h.seat(db, r["cid"], when, "15:00-18:00") == {} and await h.seat(db, r["cid"], when, "18:00-19:00") == {}

    # Merge: 360-minute slots put 15-18 and 18-19 into 15:00-19:00 — closed wins, the capacity override is dropped.
    async with h.client() as c:
        await row("15:00-17:00", capacity=3, is_override=True)
        await row("17:00-19:00", is_closed=True)
        plan2 = await _preview(c, r, {"slot_duration_minutes": 360})
        assert (await _save(c, r, slot_duration_minutes=360, move_bookings=True, plan_token=plan2["token"])).status_code == 200
    merged = await h.seat(db, r["cid"], when, "15:00-19:00")
    assert merged["is_closed"] is True and not merged.get("is_override")


async def test_a_scheduled_capacity_change_follows_the_new_slots(db):
    r = await _rig(db)
    adm = r["adm"]
    future = h.day(5)
    await CapacityPolicyService(db).schedule_change(r["cid"], future, 20, {"09:00-12:00": 8, "12:00-15:00": 6, "15:00-18:00": 4, "18:00-19:00": 2}, adm["id"], "admin", None)
    async with h.client() as c:
        plan = await _preview(c, r)
        assert plan["needs_confirmation"] and plan["scheduled_changes"][0]["effective_date"] == future
        assert plan["scheduled_changes"][0]["after"] == {"09:00-11:00": 8, "11:00-13:00": 6, "13:00-15:00": 0, "15:00-17:00": 4, "17:00-19:00": 2}
        assert (await _save(c, r, move_bookings=True, plan_token=plan["token"])).status_code == 200
    doc = await db.capacity_policy_changes.find_one({"service_center_id": r["cid"], "effective_date": future})
    assert doc["slot_distribution"] == {"09:00-11:00": 8, "11:00-13:00": 6, "13:00-15:00": 0, "15:00-17:00": 4, "17:00-19:00": 2}
    assert sum(doc["slot_distribution"].values()) == 20


async def test_slot_holds_on_vanished_slots_are_released(db):
    r = await _rig(db)
    await db.slot_holds.insert_one({"service_center_id": r["cid"], "date": r["when"], "slot_key": "09:00-12:00", "holder_id": "h1",
                                    "expires_at": datetime.now(timezone.utc) + timedelta(minutes=4)})
    await db.slot_capacity.update_one(
        {"service_center_id": r["cid"], "date": r["when"], "slot_key": "09:00-12:00"},
        {"$set": {"capacity": 20, "booked_count": 0, "held_count": 1, "is_closed": False}}, upsert=True,
    )
    async with h.client() as c:
        plan = await _preview(c, r)
        assert plan["holds_released"] == 1
        assert (await _save(c, r, move_bookings=True, plan_token=plan["token"])).status_code == 200
    assert await db.slot_holds.count_documents({"service_center_id": r["cid"]}) == 0
    assert await _drift(db, r["cid"]) == []


# ------------------------------------------------------------------ notices


async def test_customer_captain_and_manager_are_told_once_and_the_switch_turns_the_first_two_off(db):
    r = await _rig(db)
    cap = await h.captain(db, r["cid"])
    mgr = await h.manager(db, r["cid"])
    async with h.client() as c:
        b1 = await _book(c, db, r, r["keys"][0])
    await db.bookings.update_one({"_id": ObjectId(b1)}, {"$set": {"status": "assigned", "captain_id": cap["id"]}})
    async with h.client() as c:
        plan = await _preview(c, r)
        assert plan["notify"] == {"customers": 1, "captains": 1}
        assert (await _save(c, r, move_bookings=True, plan_token=plan["token"])).status_code == 200
    cust = await db.notifications.find_one({"user_id": r["cu"]["id"], "title": "Booking Time Changed"})
    assert cust and "9:00 AM – 11:00 AM" in cust["message"]
    assert await db.notifications.count_documents({"user_id": cap["id"], "title": "Booking Time Changed"}) == 1
    assert await db.notifications.count_documents({"user_id": mgr["id"], "title": "Bookings Moved To New Timings"}) == 1
    # The WhatsApp halves: the existing reschedule message for the customer, the "job updated" template for the captain.
    queued = {q["wa_event"] async for q in db.whatsapp_queue.find({"wa_event": {"$in": ["reschedule_confirmation", "captain_job_changed"]}})}
    assert queued == {"reschedule_confirmation", "captain_job_changed"}
    params = (await db.whatsapp_queue.find_one({"wa_event": "reschedule_confirmation", "user_id": r["cu"]["id"]}))["wa_params"]
    assert "9:00 AM – 11:00 AM" in params

    # Switch off: a fresh center, same change, nobody but the manager hears about it.
    quiet = await _rig(db)
    qcap = await h.captain(db, quiet["cid"])
    async with h.client() as c:
        qb = await _book(c, db, quiet, quiet["keys"][0])
    await db.bookings.update_one({"_id": ObjectId(qb)}, {"$set": {"status": "assigned", "captain_id": qcap["id"]}})
    async with h.client() as c:
        plan = await _preview(c, quiet)
        assert (await _save(c, quiet, move_bookings=True, plan_token=plan["token"], notify_customers=False)).status_code == 200
    assert await db.notifications.count_documents({"user_id": {"$in": [quiet["cu"]["id"], qcap["id"]]}, "title": "Booking Time Changed"}) == 0
    assert (await db.bookings.find_one({"_id": ObjectId(qb)}))["scheduled_slot"] == "09:00-11:00"


async def test_a_job_underway_only_has_its_seat_refiled_and_nobody_is_told(db):
    r = await _rig(db)
    cu2 = await h.customer(db, r["pin"])
    async with h.client() as c:
        moving = await _book(c, db, r, r["keys"][0])
        underway = await _book(c, db, r, r["keys"][1], cu2)
    await db.bookings.update_one({"_id": ObjectId(underway)}, {"$set": {"status": "captain_on_the_way"}})
    async with h.client() as c:
        plan = await _preview(c, r)
        assert plan["visits_count"] == 1 and plan["quiet_seats"] == 1
        assert (await _save(c, r, move_bookings=True, plan_token=plan["token"])).status_code == 200
    u = await db.bookings.find_one({"_id": ObjectId(underway)})
    assert u["scheduled_slot"] == "12:00-15:00" and u["seat_key"]["slot_key"] == "11:00-13:00"  # its own record stays as it was
    assert await db.notifications.count_documents({"user_id": cu2["id"], "title": "Booking Time Changed"}) == 0
    assert await _drift(db, r["cid"]) == []
    assert (await db.bookings.find_one({"_id": ObjectId(moving)}))["scheduled_slot"] == "09:00-11:00"


# ------------------------------------------------------------------ platform slot length


async def test_the_platform_slot_length_moves_bookings_of_centers_that_use_it(db):
    r = await _rig(db)
    await db.service_centers.update_one({"_id": ObjectId(r["cid"])}, {"$unset": {"slot_duration_minutes": ""}})
    policy = BookingPolicyService(db)
    current = int((await policy.get_policy())["slot_duration_minutes"])
    async with h.client() as c:
        _when, keys = await h.slot_keys(db, r["cid"], 2)
        b1 = await _book(c, db, r, keys[0])
        new_len = current + 60
        pre = await c.post("/api/v1/booking-policy/slot-change/preview", json={"slot_duration_minutes": new_len}, headers=r["adm"]["h"])
        assert pre.status_code == 200, pre.text
        data = pre.json()["data"]
        mine = next(x for x in data["centers"] if x["center_id"] == r["cid"])
        assert data["needs_confirmation"] and mine["visits_count"] == 1 and data["token"]
        refused = await c.put("/api/v1/booking-policy", json={"slot_duration_minutes": new_len}, headers=r["adm"]["h"])
        assert refused.status_code == 400 and "upcoming booking" in refused.json()["message"]
        ok = await c.put("/api/v1/booking-policy", json={"slot_duration_minutes": new_len, "move_bookings": True, "plan_token": data["token"]}, headers=r["adm"]["h"])
        assert ok.status_code == 200, ok.text
        try:
            assert ok.json()["data"]["slot_duration_minutes"] == new_len and "move_bookings" not in ok.json()["data"]
            moved = await db.bookings.find_one({"_id": ObjectId(b1)})
            assert moved["scheduled_slot"] != keys[0] and moved["seat_key"]["slot_key"] == moved["scheduled_slot"]
            assert await _drift(db, r["cid"]) == []
        finally:
            back = (await c.post("/api/v1/booking-policy/slot-change/preview", json={"slot_duration_minutes": current}, headers=r["adm"]["h"])).json()["data"]
            restore = await c.put("/api/v1/booking-policy", json={"slot_duration_minutes": current, "move_bookings": back["needs_confirmation"], "plan_token": back["token"], "notify_customers": False}, headers=r["adm"]["h"])
            assert restore.status_code == 200, restore.text


# ------------------------------------------------------------------ access


async def test_only_staff_with_the_centers_section_can_preview(db):
    r = await _rig(db)
    mgr = await h.manager(db, r["cid"])
    async with h.client() as c:
        assert (await c.post(f"/api/v1/service-centers/{r['cid']}/slot-change/preview", json=NEW_LEN, headers=r["cu"]["h"])).status_code == 403
        assert (await c.post(f"/api/v1/service-centers/{r['cid']}/slot-change/preview", json=NEW_LEN, headers=mgr["h"])).status_code == 403
        assert (await c.post(f"/api/v1/service-centers/{r['cid']}/slot-change/preview", json=NEW_LEN)).status_code in (401, 403)
        assert (await c.post("/api/v1/booking-policy/slot-change/preview", json=NEW_LEN, headers=mgr["h"])).status_code == 403
