"""A manager (own center) or an admin can record a tip on a job a CAPTAIN
completed (12-18). The tip is money received in the bucket of its own method,
added to the total and to platform_earning together, and is never the
captain's: his earning, wallet and cash-in-hand stay exactly as they were, and
nothing becomes due because of it."""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.core.exceptions import BadRequestException
from app.schemas.booking_adjust_schema import AdminBookingEditRequest
from app.services import booking_money as bm
from app.services.booking_admin_edit_service import BookingAdminEditService
from app.services.booking_service import BookingService
from app.services.payment_service import PaymentService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h

pytestmark = pytest.mark.asyncio


async def _complete(db, s: dict, booking_id: str) -> dict:
    """The captain finishes the job (after-photo) — the real completion path."""
    await db.bookings.update_one({"_id": ObjectId(booking_id)}, {"$set": {
        "captain_id": s["cap"]["id"], "status": "service_started", "vehicle_verified": True,
        "service_started_at": datetime.now(timezone.utc) - timedelta(minutes=30),
    }})
    return await BookingService(db).capture_after_photo_and_complete(
        booking_id, await fb.hb.snap(db, s["cap"]["id"], "after"), s["cap"]["id"],
    )


async def _tip(db, s: dict, booking_id: str, amount: float, method: str = "cash", *, role: str = "manager"):
    actor_id = s["mgr"]["id"] if role == "manager" else (await h.admin(db))["id"]
    return await BookingService(db).set_tip(
        booking_id, amount, actor_id, role, s["center_id"] if role == "manager" else None, tip_method=method,
    )


async def _online_job(db, s: dict) -> dict:
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.pay_online(db, b["id"])
    await _complete(db, s, b["id"])
    d = await fb.doc(db, b["id"])
    assert d["status"] == "completed" and d.get("completed_by_role") != "manager" and bm.amount_due(d) == 0
    return d


async def test_cash_tip_on_a_captain_job_is_revenue_and_not_the_captains(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await _complete(db, s, b["id"])
    before = await fb.doc(db, b["id"])
    wallet = await fb.hb.wallet(db, s["cap"]["id"])
    bill = before["total_amount"]
    assert bm.amount_due(before) == pytest.approx(bill)

    await _tip(db, s, b["id"], 40)
    d = await fb.doc(db, b["id"])
    assert d["tip_amount"] == 40 and d["tip_method"] == "cash" and d["tip_received"] is True
    assert d["total_amount"] == pytest.approx(bill + 40)
    assert d["platform_earning"] == pytest.approx(before["platform_earning"] + 40)
    assert d["captain_earning"] == pytest.approx(before["captain_earning"])
    # received in its own bucket; what the visit still owes is unchanged — the tip adds no due
    assert d["paid_cash"] == pytest.approx(40) and (d.get("paid_online") or 0) == 0
    assert bm.amount_due(d) == pytest.approx(bill)
    assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(wallet)

    # The captain then collects exactly what was owed: nothing of the tip is his cash to hand in.
    out = await PaymentService(db).captain_collect_cash(b["id"], s["cap"]["id"])
    assert out["amount"] == pytest.approx(bill)
    done = await fb.doc(db, b["id"])
    assert bm.amount_due(done) == 0 and done["payment_status"] == "paid"
    assert done["captain_cash_collected"] == pytest.approx(bill)
    assert done["paid_cash"] == pytest.approx(bill + 40)
    assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(wallet - bill)


async def test_online_job_tip_set_changed_and_removed(db):
    s = await fb.rig(db)
    before = await _online_job(db, s)
    bill, paid_online = before["total_amount"], before["paid_online"]
    wallet = await fb.hb.wallet(db, s["cap"]["id"])

    bid = str(before["_id"])
    await _tip(db, s, bid, 50)
    d = await fb.doc(db, bid)
    assert d["paid_cash"] == pytest.approx(50) and d["paid_online"] == pytest.approx(paid_online)
    assert d["total_amount"] == pytest.approx(bill + 50) and bm.amount_due(d) == 0 and d["payment_status"] == "paid"

    # handed over online instead
    await _tip(db, s, bid, 50, "online")
    d = await fb.doc(db, bid)
    assert d["tip_method"] == "online" and d["paid_online"] == pytest.approx(paid_online + 50) and d["paid_cash"] == pytest.approx(0)
    assert bm.amount_due(d) == 0

    # corrected
    await _tip(db, s, bid, 20, "online")
    d = await fb.doc(db, bid)
    assert d["total_amount"] == pytest.approx(bill + 20) and d["paid_online"] == pytest.approx(paid_online + 20)

    # removed: everything back to the job as the captain closed it
    await _tip(db, s, bid, 0)
    d = await fb.doc(db, bid)
    assert not d.get("tip_amount") and d["tip_received"] is False and d["tip_method"] is None
    assert d["total_amount"] == pytest.approx(bill) and d["paid_online"] == pytest.approx(paid_online) and d["paid_cash"] == pytest.approx(0)
    assert d["platform_earning"] == pytest.approx(before["platform_earning"])
    assert bm.amount_due(d) == 0
    assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(wallet)
    rows = (await BookingService(db).get_booking_with_history(bid, s["mgr"]["id"], "manager", s["center_id"]))["status_history"]
    assert len([r for r in rows if "tip" in (r.get("note") or "")]) == 4


async def test_an_admin_can_tip_too(db):
    s = await fb.rig(db)
    before = await _online_job(db, s)
    await _tip(db, s, str(before["_id"]), 25, role="admin")
    d = await fb.doc(db, str(before["_id"]))
    assert d["tip_amount"] == 25 and bm.amount_due(d) == 0


async def test_another_centers_manager_is_refused(db):
    s = await fb.rig(db)
    other = await fb.rig(db)
    before = await _online_job(db, s)
    with pytest.raises(Exception):
        await BookingService(db).set_tip(str(before["_id"]), 30, other["mgr"]["id"], "manager", other["center_id"])
    d = await fb.doc(db, str(before["_id"]))
    assert not d.get("tip_amount") and d["total_amount"] == before["total_amount"]


async def test_a_booking_that_is_not_completed_is_refused(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    with pytest.raises(BadRequestException, match="completed"):
        await _tip(db, s, b["id"], 30)
    d = await fb.doc(db, b["id"])
    assert not d.get("tip_amount")


async def test_admin_edit_keeps_a_recorded_tip_as_received_money(db):
    s = await fb.rig(db)
    before = await _online_job(db, s)
    bid = str(before["_id"])
    await _tip(db, s, bid, 50)
    admin = await h.admin(db)
    await BookingAdminEditService(db).edit(
        bid, AdminBookingEditRequest(reason="Customer tipped more", tip_amount=80, tip_method="cash"), {"id": admin["id"], "role": "admin"},
    )
    d = await fb.doc(db, bid)
    assert d["tip_amount"] == 80 and d["paid_cash"] == pytest.approx(80)
    assert bm.amount_due(d) == 0 and d["total_amount"] == pytest.approx(before["total_amount"] + 80)


# ---------------------------------------------------------------------------
# Sharing a tip with the captain (12-18): chosen when the tip is added —
# none, the whole tip, or an amount X.
# ---------------------------------------------------------------------------

async def _share_tip(db, s: dict, booking_id: str, amount: float, share: float | None, method: str = "cash", role: str = "manager"):
    actor_id = s["mgr"]["id"] if role == "manager" else (await h.admin(db))["id"]
    return await BookingService(db).set_tip(
        booking_id, amount, actor_id, role, s["center_id"] if role == "manager" else None, tip_method=method, tip_captain_share=share,
    )


async def test_partial_share_moves_money_to_the_captain_and_keeps_conservation(db):
    s = await fb.rig(db)
    before = await _online_job(db, s)
    bid = str(before["_id"])
    wallet = await fb.hb.wallet(db, s["cap"]["id"])

    await _share_tip(db, s, bid, 100, 30)
    d = await fb.doc(db, bid)
    assert d["tip_amount"] == 100 and d["tip_captain_share"] == 30 and d["tip_share_captain_id"] == s["cap"]["id"]
    assert d["captain_earning"] == pytest.approx(before["captain_earning"] + 30)
    assert d["platform_earning"] == pytest.approx(before["platform_earning"] + 70)
    # total = captain + platform still holds, and the whole tip is in the total
    assert d["captain_earning"] + d["platform_earning"] == pytest.approx(d["total_amount"])
    assert d["total_amount"] == pytest.approx(before["total_amount"] + 100) and bm.amount_due(d) == 0
    # his wallet got exactly the share, once, as its own "Tip" line
    assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(wallet + 30)
    line = await db.wallet_transactions.find_one({"captain_id": s["cap"]["id"], "description": f"Tip on booking {d['booking_number']}"})
    assert line and line["amount"] == pytest.approx(30)
    # commission base never includes the tip
    assert bm.commission_base_paise(d) == bm.commission_base_paise(before)


async def test_whole_tip_share_and_no_share(db):
    s = await fb.rig(db)
    before = await _online_job(db, s)
    bid = str(before["_id"])
    wallet = await fb.hb.wallet(db, s["cap"]["id"])

    await _share_tip(db, s, bid, 60, 0)  # not shared: as before
    d = await fb.doc(db, bid)
    assert not d.get("tip_captain_share") and d["captain_earning"] == pytest.approx(before["captain_earning"])
    assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(wallet)

    await _share_tip(db, s, bid, 60, 60)  # the whole tip
    d = await fb.doc(db, bid)
    assert d["tip_captain_share"] == 60 and d["captain_earning"] == pytest.approx(before["captain_earning"] + 60)
    assert d["platform_earning"] == pytest.approx(before["platform_earning"])
    assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(wallet + 60)


async def test_changing_and_removing_the_share_reverses_it(db):
    s = await fb.rig(db)
    before = await _online_job(db, s)
    bid = str(before["_id"])
    wallet = await fb.hb.wallet(db, s["cap"]["id"])

    await _share_tip(db, s, bid, 100, 40)
    await _share_tip(db, s, bid, 100, 25)  # edit the share down
    d = await fb.doc(db, bid)
    assert d["captain_earning"] == pytest.approx(before["captain_earning"] + 25)
    assert d["captain_earning"] + d["platform_earning"] == pytest.approx(d["total_amount"])
    assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(wallet + 25)

    await _share_tip(db, s, bid, 100, None)  # omitted = keep the share
    assert (await fb.doc(db, bid))["tip_captain_share"] == 25

    await _share_tip(db, s, bid, 0, None)  # removing the tip removes the share
    d = await fb.doc(db, bid)
    assert not d.get("tip_amount") and not d.get("tip_captain_share") and d.get("tip_share_captain_id") is None
    assert d["captain_earning"] == pytest.approx(before["captain_earning"])
    assert d["platform_earning"] == pytest.approx(before["platform_earning"])
    assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(wallet)
    rows = (await BookingService(db).get_booking_with_history(bid, s["mgr"]["id"], "manager", s["center_id"]))["status_history"]
    assert any("to the captain" in (r.get("note") or "") for r in rows)


async def test_share_larger_than_the_tip_is_refused(db):
    s = await fb.rig(db)
    before = await _online_job(db, s)
    bid = str(before["_id"])
    with pytest.raises(BadRequestException, match="more than the tip"):
        await _share_tip(db, s, bid, 50, 80)
    d = await fb.doc(db, bid)
    assert not d.get("tip_amount") and d["total_amount"] == pytest.approx(before["total_amount"])
    # lowering the tip under an existing share (share omitted) is refused too
    await _share_tip(db, s, bid, 100, 70)
    with pytest.raises(BadRequestException, match="more than the tip"):
        await _share_tip(db, s, bid, 50, None)
    assert (await fb.doc(db, bid))["tip_amount"] == 100


async def test_no_captain_no_share(db):
    s = await fb.rig(db)
    before = await _online_job(db, s)
    bid = str(before["_id"])
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"self_assigned": True}})  # the manager's own job
    with pytest.raises(BadRequestException, match="no captain"):
        await _share_tip(db, s, bid, 50, 10)
    await _share_tip(db, s, bid, 50, 0)  # a plain tip is still fine
    assert (await fb.doc(db, bid))["tip_amount"] == 50


async def test_the_captain_gets_an_in_app_notice(db):
    s = await fb.rig(db)
    before = await _online_job(db, s)
    bid = str(before["_id"])
    await _share_tip(db, s, bid, 100, 30)
    note = await db.notifications.find_one({"user_id": s["cap"]["id"], "title": "You Received A Tip"})
    assert note and "₹30" in note["message"] and before["booking_number"] in note["message"]
    # no WhatsApp for it
    assert not await db.whatsapp_outbox.find_one({"booking_id": bid, "event": "tip"})


async def test_payroll_captain_gets_a_ledger_row_and_edits_post_the_difference(db):
    from tests.test_payroll_commission import make_payroll_direct

    s = await fb.rig(db)
    await make_payroll_direct(db, s, 40)
    before = await _online_job(db, s)
    bid = str(before["_id"])
    assert before.get("captain_pay_mode") == "payroll"
    wallet = await fb.hb.wallet(db, s["cap"]["id"])

    await _share_tip(db, s, bid, 100, 30)
    rows = await db.payroll_ledger.find({"booking_id": bid, "adjustment_kind": "tip_share"}).to_list(length=10)
    assert len(rows) == 1 and rows[0]["kind"] == "bonus" and rows[0]["amount_paise"] == 3000 and rows[0]["note"].startswith("Tip")
    assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(wallet)  # a payroll captain is never paid through the wallet

    await _share_tip(db, s, bid, 100, 10)  # reduced: a deduction row of the difference
    rows = await db.payroll_ledger.find({"booking_id": bid, "adjustment_kind": "tip_share"}).sort("created_at", 1).to_list(length=10)
    assert [r["amount_paise"] for r in rows] == [3000, -2000] and rows[1]["kind"] == "deduction"
    assert sum(r["amount_paise"] for r in rows) == 1000
    d = await fb.doc(db, bid)
    assert d["captain_earning"] + d["platform_earning"] == pytest.approx(d["total_amount"])


async def test_a_share_already_on_a_paid_invoice_cannot_be_changed(db):
    from tests.test_payroll_commission import make_payroll_direct

    s = await fb.rig(db)
    await make_payroll_direct(db, s, 40)
    before = await _online_job(db, s)
    bid = str(before["_id"])
    await _share_tip(db, s, bid, 100, 30)
    row = await db.payroll_ledger.find_one({"booking_id": bid, "adjustment_kind": "tip_share"})
    await db.payroll_invoices.insert_one({
        "number": f"INV-TEST-{ObjectId()}", "key": f"k{ObjectId()}", "ledger_id": f"l{ObjectId()}", "captain_id": s["cap"]["id"],
        "kind": "salary", "status": "paid", "lines": [{"type": "bonus", "ledger_id": str(row["_id"]), "amount_paise": 3000}],
    })
    with pytest.raises(BadRequestException, match="paid invoice"):
        await _share_tip(db, s, bid, 100, 10)
    with pytest.raises(BadRequestException, match="paid invoice"):
        await _share_tip(db, s, bid, 0, None)
    d = await fb.doc(db, bid)
    assert d["tip_amount"] == 100 and d["tip_captain_share"] == 30
    assert await db.payroll_ledger.count_documents({"booking_id": bid, "adjustment_kind": "tip_share"}) == 1


async def test_admin_edit_of_services_keeps_the_captains_tip_share(db):
    s = await fb.rig(db)
    before = await _online_job(db, s)
    bid = str(before["_id"])
    await _share_tip(db, s, bid, 100, 30)
    d1 = await fb.doc(db, bid)
    admin = await h.admin(db)
    await BookingAdminEditService(db).edit(
        bid, AdminBookingEditRequest(reason="Customer tipped more", tip_amount=100, tip_method="cash"), {"id": admin["id"], "role": "admin"},
    )
    d2 = await fb.doc(db, bid)
    assert d2["tip_captain_share"] == 30 and d2["captain_earning"] == pytest.approx(d1["captain_earning"])
    assert d2["captain_earning"] + d2["platform_earning"] == pytest.approx(d2["total_amount"])


async def test_customers_never_see_the_share(db):
    s = await fb.rig(db)
    before = await _online_job(db, s)
    bid = str(before["_id"])
    await _share_tip(db, s, bid, 100, 30)
    from app.services.booking_service import _redact_financials

    seen = _redact_financials(dict(await fb.doc(db, bid)), "customer")
    for key in ("tip_captain_share", "tip_share_captain_id", "tip_shared_by", "tip_share_rev"):
        assert key not in seen
