"""The captain's cash follows the bill (12-20).

Reported: a job was completed and the captain took ₹1,809 in cash; a ₹9 discount was added afterwards, so the real bill
is ₹1,800 — but the manager's "Take Cash" (the cash the captain holds) stayed at ₹1,809 because the held figure
(`captain_cash_collected`) is a stored copy that nothing recomputed.

Now: a discount or price cut after the cash was taken comes off the cash the captain STILL HOLDS (never cash already
handed in), instead of going to the customer's wallet; before the cash is taken, the due simply drops and the captain's
"collect" refuses the stale amount. A repair script fixes bookings already in that state."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from bson import ObjectId

from app.schemas.booking_adjust_schema import AdminBookingEditRequest, BookingDiscountRequest
from app.scripts import reconcile_captain_due as repair
from app.services import booking_money as bm
from app.services.booking_adjust_service import BookingAdjustService
from app.services.booking_admin_edit_service import BookingAdminEditService
from app.services.booking_service import BookingService
from app.services.customer_wallet_service import CustomerWalletService
from app.services.payment_service import AmountDueChangedException, PaymentService
from app.services.payroll_cash import CashMixin
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h

pytestmark = pytest.mark.asyncio


async def _complete(db, s: dict, booking_id: str) -> None:
    await db.bookings.update_one({"_id": ObjectId(booking_id)}, {"$set": {
        "captain_id": s["cap"]["id"], "status": "service_started", "vehicle_verified": True,
        "service_started_at": datetime.now(timezone.utc) - timedelta(minutes=30),
    }})
    await BookingService(db).capture_after_photo_and_complete(booking_id, await fb.hb.snap(db, s["cap"]["id"], "after"), s["cap"]["id"])


async def _cash_job(db, s: dict) -> tuple[str, float]:
    """A completed job whose cash the captain has taken. Returns (booking id, the bill he collected)."""
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await _complete(db, s, b["id"])
    bill = bm.amount_due(await fb.doc(db, b["id"]))
    await PaymentService(db).captain_collect_cash(b["id"], s["cap"]["id"], bill)
    d = await fb.doc(db, b["id"])
    assert d["captain_cash_collected"] == pytest.approx(bill) and bm.amount_due(d) == 0
    return b["id"], bill


def _admin_actor(admin: dict) -> dict:
    return {"id": admin["id"], "role": "admin", "center": None}


async def _discount(db, admin, booking_id: str, amount: int, **kw):
    return await BookingAdjustService(db).set_discount(
        booking_id, BookingDiscountRequest(amount=amount, reason="Customer paid a little less", **kw), _admin_actor(admin),
    )


def _held(doc: dict) -> int:
    return CashMixin.booking_cash(doc)["held_paise"]


async def test_discount_after_the_cash_was_taken_lowers_the_cash_the_captain_holds(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _cash_job(db, s)
    wallet_after_cash = await fb.hb.wallet(db, s["cap"]["id"])
    assert _held(await fb.doc(db, bid)) == round(bill * 100)

    result = await _discount(db, admin, bid, 9)
    assert result["captain_cash_shift"] == 9 and result["wallet_credit"] == 0

    d = await fb.doc(db, bid)
    assert d["total_amount"] == pytest.approx(bill - 9)
    # "Take Cash" now shows the real amount, the cash bucket and the received amount agree with it
    assert d["captain_cash_collected"] == pytest.approx(bill - 9)
    assert _held(d) == round((bill - 9) * 100)
    assert d["paid_cash"] == pytest.approx(bill - 9) and bm.amount_paid_of(d) == pytest.approx(bill - 9)
    assert bm.amount_due(d) == 0 and d["payment_status"] == "paid"
    # the customer was not credited ₹9 for a payment they never made, and the captain's wallet owes ₹9 less
    assert await CustomerWalletService(db).balance(s["cu"]["id"]) == pytest.approx(0)
    assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(wallet_after_cash + 9)
    # recorded on the history row
    row = await db.booking_adjustments.find_one({"booking_id": bid, "kind": "discount"})
    assert row["after"]["manager_discount"] == 9


async def test_an_explicit_wallet_choice_is_refused(db):
    # Founder 2026-12-20: a discount never goes to the customer's wallet — "Add To Wallet" no longer exists.
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _cash_job(db, s)
    with pytest.raises(Exception) as exc:
        await _discount(db, admin, bid, 9, payback="wallet")
    assert getattr(exc.value, "status_code", None) == 400 and "Never Go To The Customer's Wallet" in str(exc.value)
    d = await fb.doc(db, bid)
    assert d["captain_cash_collected"] == pytest.approx(bill) and not d.get("manager_discount")
    assert await CustomerWalletService(db).balance(s["cu"]["id"]) == pytest.approx(0)


async def test_cash_the_manager_already_took_is_never_touched(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _cash_job(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"captain_cash_returned": bill}})  # resolved: handed in
    result = await _discount(db, admin, bid, 9)
    # The captain's own cash figure and what he handed in stay as they are; the customer simply gave ₹9 less at the door,
    # so the recorded money RECEIVED drops with the discount (received == the new total) — and no wallet money.
    assert result["captain_cash_shift"] == 0 and result["wallet_credit"] == 0 and result["refund_due"] == 0
    d = await fb.doc(db, bid)
    assert d["captain_cash_collected"] == pytest.approx(bill) and d["captain_cash_returned"] == pytest.approx(bill)
    assert d["paid_cash"] == pytest.approx(bill - 9) and bm.amount_paid_of(d) == pytest.approx(bill - 9) and bm.total_of(d) == pytest.approx(bill - 9)
    assert _held(d) == 0
    assert await CustomerWalletService(db).balance(s["cu"]["id"]) == pytest.approx(0)


async def test_part_handed_in_only_the_unreturned_part_follows(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _cash_job(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"captain_cash_returned": bill - 4}})  # ₹4 still in his hand
    result = await _discount(db, admin, bid, 9)
    assert result["captain_cash_shift"] == 4 and result["wallet_credit"] == 0 and result["refund_due"] == 0
    d = await fb.doc(db, bid)
    assert d["captain_cash_collected"] == pytest.approx(bill - 4) and d["captain_cash_returned"] == pytest.approx(bill - 4)
    assert d["paid_cash"] == pytest.approx(bill - 9) and bm.amount_paid_of(d) == pytest.approx(bill - 9)
    assert _held(d) == 0
    assert await CustomerWalletService(db).balance(s["cu"]["id"]) == pytest.approx(0)


async def test_the_preview_says_what_comes_off_the_captain(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _cash_job(db, s)
    preview = await _discount(db, admin, bid, 9, dry_run=True)
    assert preview["dry_run"] and preview["captain_cash_shift"] == 9 and preview["captain_cash_held"] == pytest.approx(bill)
    assert "comes off the cash the captain holds" in preview["message"]
    assert (await fb.doc(db, bid))["captain_cash_collected"] == pytest.approx(bill)  # nothing written


async def test_an_admin_edit_that_cuts_the_price_does_the_same(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _cash_job(db, s)
    out = await BookingAdminEditService(db).edit(
        bid, AdminBookingEditRequest(manager_discount=9, reason="Customer paid a little less"), {"id": admin["id"], "role": "admin"},
    )
    d = await fb.doc(db, bid)
    assert d["captain_cash_collected"] == pytest.approx(bill - 9) and d["paid_cash"] == pytest.approx(bill - 9)
    assert _held(d) == round((bill - 9) * 100)
    assert await CustomerWalletService(db).balance(s["cu"]["id"]) == pytest.approx(0)
    assert out["money"]["captain_cash_shift"] == 9


async def test_a_discount_before_the_cash_is_taken_refuses_the_stale_amount(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await _complete(db, s, b["id"])
    old_due = bm.amount_due(await fb.doc(db, b["id"]))

    await _discount(db, admin, b["id"], 9)  # the manager added ₹9 after the captain's screen loaded
    new_due = bm.amount_due(await fb.doc(db, b["id"]))
    assert new_due == pytest.approx(old_due - 9)

    with pytest.raises(AmountDueChangedException) as exc:
        await PaymentService(db).captain_collect_cash(b["id"], s["cap"]["id"], old_due)  # the stale number
    assert exc.value.status_code == 409
    out = await PaymentService(db).captain_collect_cash(b["id"], s["cap"]["id"], new_due)
    assert out["amount"] == pytest.approx(new_due)
    d = await fb.doc(db, b["id"])
    assert d["captain_cash_collected"] == pytest.approx(new_due) and _held(d) == round(new_due * 100)


# ---- the repair script ----------------------------------------------------------------------------------------------


async def _stale_job(db, s, admin) -> tuple[str, float]:
    """A job in the exact state the report describes: the bill dropped, the captain's recorded cash did not."""
    bid, bill = await _cash_job(db, s)
    await _discount(db, admin, bid, 9, payback="none")  # old behaviour: nothing moved the captain's figure
    d = await fb.doc(db, bid)
    assert d["captain_cash_collected"] == pytest.approx(bill) and d["total_amount"] == pytest.approx(bill - 9)
    return bid, bill


async def test_repair_finds_and_fixes_only_unresolved_stale_bookings(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    stale, bill = await _stale_job(db, s, admin)

    dry = await repair.reconcile(db, apply=False)
    ids = [r["booking_id"] for r in dry["fixable"]]
    assert stale in ids and dry["fixed"] == []
    assert (await fb.doc(db, stale))["captain_cash_collected"] == pytest.approx(bill)  # dry run writes nothing

    wallet_before = await fb.hb.wallet(db, s["cap"]["id"])
    done = await repair.reconcile(db, apply=True)
    assert stale in [r["booking_id"] for r in done["fixed"]]
    d = await fb.doc(db, stale)
    assert d["captain_cash_collected"] == pytest.approx(bill - 9) and d["paid_cash"] == pytest.approx(bill - 9)
    assert _held(d) == round((bill - 9) * 100)
    assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(wallet_before + 9)

    again = await repair.reconcile(db, apply=True)  # idempotent
    assert stale not in [r["booking_id"] for r in again["fixable"]] and again["fixed"] == []


async def test_repair_leaves_resolved_and_credited_bookings_alone(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    # 1. cash already handed in -> never touched
    resolved, bill = await _stale_job(db, s, admin)
    await db.bookings.update_one({"_id": ObjectId(resolved)}, {"$set": {"captain_cash_returned": bill}})
    # 2. the customer WAS credited the difference -> listed for a person, never changed
    s2 = await fb.rig(db)
    credited_id, credited_bill = await _cash_job(db, s2)
    await _discount(db, admin, credited_id, 9, payback="none")  # (an older discount that DID credit the wallet is simulated below)
    await db.customer_wallet_ledger.insert_one({
        "customer_id": s2["cu"]["id"], "booking_id": credited_id, "key": f"price:{credited_id}:1", "amount": 9.0,
        "kind": "price_reduced", "created_at": datetime.now(timezone.utc),
    })

    out = await repair.reconcile(db, apply=True)
    assert resolved not in [r["booking_id"] for r in out["fixable"] + out["fixed"]]
    assert credited_id in [r["booking_id"] for r in out["credited"]] and credited_id not in [r["booking_id"] for r in out["fixed"]]
    assert (await fb.doc(db, resolved))["captain_cash_collected"] == pytest.approx(bill)
    assert (await fb.doc(db, credited_id))["captain_cash_collected"] == pytest.approx(credited_bill)


async def test_repair_refuses_a_remote_database_without_the_flag(monkeypatch):
    monkeypatch.setattr(repair, "settings", SimpleNamespace(mongo_is_local=False, MONGO_URI="mongodb://remote.example/db", MONGO_DB_NAME="x"))
    with pytest.raises(SystemExit) as exc:
        await repair.main(apply=True, allow_remote=False, days=30, limit=None)
    assert "Refusing to --apply" in str(exc.value)
