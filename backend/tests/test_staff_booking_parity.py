"""Manager / admin parity on a booking (founder 2026-12-14: "if I'm reducing
money from the manager portal giving a discount, the same should appear in
admin and vice-versa"). One discount rule for Give Discount, the admin's edit
and the customer's own edit; both roles read the same money and history."""
from datetime import datetime

import pytest
from bson import ObjectId

from app.schemas.booking_adjust_schema import AdminBookingEditRequest, BookingDiscountRequest
from app.schemas.booking_schema import BookingEditRequest
from app.services import booking_money as bm
from app.services.booking_adjust_service import BookingAdjustService
from app.services.booking_admin_edit_service import BookingAdminEditService
from app.services.booking_service import BookingService
from app.utils.timezone import IST
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h

pytestmark = pytest.mark.asyncio


async def admin_actor(db):
    a = await h.admin(db)
    return {"id": a["id"], "role": "admin"}


async def discount(db, s, booking_id, amount, actor=None):
    who = actor or {"id": s["mgr"]["id"], "role": "manager"}
    return await BookingAdjustService(db).set_discount(
        booking_id, BookingDiscountRequest(amount=amount, reason="Kept the customer happy"),
        {**who, "center": s["center_id"]},
    )


async def admin_edit(db, booking_id, **fields):
    return await BookingAdminEditService(db).edit(
        booking_id, AdminBookingEditRequest(reason="Corrected after a call", **fields), await admin_actor(db),
    )


async def with_extra(db, s):
    """A booking whose bill is more than its service price (an add-on on site)."""
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    extra = await fb.addon(db, "Polish")
    await BookingService(db).add_services_on_site(
        b["id"], [str(extra["_id"])], {}, s["mgr"]["id"], "manager", s["center_id"], payment="unpaid",
    )
    return b, await fb.doc(db, b["id"])


async def test_both_roles_read_the_same_discount_bill_and_history(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    admin = await admin_actor(db)
    await discount(db, s, b["id"], 30)
    await discount(db, s, b["id"], 45, actor=admin)
    svc = BookingService(db)
    as_manager = await svc.get_booking_with_history(b["id"], s["mgr"]["id"], "manager", s["center_id"])
    as_admin = await svc.get_booking_with_history(b["id"], admin["id"], "admin", None)
    for key in ("manager_discount", "total_amount", "amount_due", "bill", "manager_discount_by_name", "status_history"):
        assert as_manager[key] == as_admin[key], key
    assert as_manager["manager_discount"] == 45 and as_manager["bill"]["manager_discount"] == 45
    lines = [r["note"] for r in as_manager["status_history"] if "discount" in (r.get("note") or "")]
    assert len(lines) == 2 and any("₹45" in n for n in lines)


async def test_admin_edit_allows_the_same_discount_as_give_discount(db):
    """The whole bill (add-ons included) may be discounted from either place,
    and removing it brings the bill back exactly."""
    s = await fb.rig(db)
    b, doc = await with_extra(db, s)
    total = bm.total_of(doc)
    assert total > float(doc["subtotal"])

    await admin_edit(db, b["id"], manager_discount=int(total))
    assert (await fb.doc(db, b["id"]))["total_amount"] == 0
    await admin_edit(db, b["id"], manager_discount=0)
    back = await fb.doc(db, b["id"])
    assert back["total_amount"] == total and back["manager_discount"] == 0 and back["discount_amount"] == doc.get("discount_amount", 0)

    # The same when the big discount was given with Give Discount.
    await discount(db, s, b["id"], int(total))
    await admin_edit(db, b["id"], manager_discount=0)
    assert (await fb.doc(db, b["id"]))["total_amount"] == total

    with pytest.raises(Exception) as exc:
        await admin_edit(db, b["id"], manager_discount=int(total) + 1)
    assert "more than the bill" in str(exc.value)


async def test_customer_changing_the_car_keeps_a_discount_that_covers_add_ons(db):
    s = await fb.rig(db)
    b, doc = await with_extra(db, s)
    await discount(db, s, b["id"], int(bm.total_of(doc)))
    new_when, new_keys = await h.slot_keys(db, s["center_id"], offset=3)
    await BookingService(db).edit_booking(
        b["id"], BookingEditRequest(vehicle_type=await fb.get_suv_type_id(db), scheduled_date=new_when, scheduled_slot=new_keys[0]),
        s["cu"]["id"], "customer",
    )
    after = await fb.doc(db, b["id"])
    # The discount still covers the add-on; only what the bigger car costs on top is due.
    assert after["manager_discount"] == doc["total_amount"]
    assert after["total_amount"] == pytest.approx(float(after["subtotal"]) + float(after["added_services_total"]) - after["manager_discount"])


async def test_tip_change_is_on_the_history_for_both_roles(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    svc = BookingService(db)
    await db.bookings.update_one(
        {"_id": ObjectId(b["id"])}, {"$set": {"status": "completed", "completed_by_role": "manager", "captain_id": None}},
    )
    total = bm.total_of(await fb.doc(db, b["id"]))
    await svc.set_tip(b["id"], 50, s["mgr"]["id"], "manager", s["center_id"], tip_method="cash")
    await svc.set_tip(b["id"], 50, s["mgr"]["id"], "manager", s["center_id"], tip_method="cash")  # nothing new
    rows = (await svc.get_booking_with_history(b["id"], s["mgr"]["id"], "manager", s["center_id"]))["status_history"]
    tips = [r for r in rows if "tip" in (r.get("note") or "")]
    assert len(tips) == 1 and "₹50" in tips[0]["note"]
    assert {"field": "total", "from": total, "to": total + 50} in [
        {k: c[k] for k in ("field", "from", "to")} for c in tips[0]["changes"]
    ]


async def test_mark_done_records_who_did_it(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    today = datetime.now(IST).strftime("%Y-%m-%d")
    await db.bookings.update_one(
        {"_id": ObjectId(b["id"])}, {"$set": {"scheduled_date": datetime.strptime(today, "%Y-%m-%d"), "seat_key.date": today}},
    )
    await fb.slot_in(db, [b["id"]], -30)
    admin = await admin_actor(db)
    # Mark As Done now ASKS how it was paid (12-22): no answer = completed as not paid + flagged. This test pins who-did-it
    # and the paid path, so it answers explicitly.
    await BookingService(db).manager_mark_done(b["id"], admin["id"], "admin", None, False, payment_outcome="paid_cash")
    row = await db.booking_status_history.find_one({"booking_id": b["id"], "status": "completed"})
    assert row["note"] == "Marked done by the admin"
    assert (await fb.doc(db, b["id"]))["amount_due"] == 0
