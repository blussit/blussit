"""Waiving / reducing a cancellation charge that rides on a part-paid next booking (docs/MONEY_SINGLE_SOURCE.md D1, S1.6).

The carrier's new price goes through `MoneyService.on_price_change` — the ONE surplus rule — so received / due / wallet credit
follow the same code as every other price cut:
  * money received above the new bill is a REFUND DUE on the booking (`refund_due_amount`, an admin decides) — never wallet credit
    (founder 2026-12-21); the amount is exactly what the old private copy used to credit;
  * the booking's `amount_paid` is lowered, by-method money (paid_cash / paid_online) stays the real money that came in, and the
    difference is named by `refund_due_held` (by design — W6);
  * everything is one transaction: a failure after the booking write leaves nothing behind.
"""
import pytest
from bson import ObjectId

from app.core.exceptions import AppException
from app.services import booking_money as bm
from app.services.booking_service import BookingService
from app.services.customer_charge_service import CustomerChargeService
from app.services.customer_wallet_service import CustomerWalletService
from tests import test_feat_booking_helpers as fb
from tests.test_money_agreement import _fresh, audit

pytestmark = pytest.mark.asyncio


async def _carrier(db, *, cash: float, online: float):
    """A customer with a late-cancel fee on account that rides on a second booking which already received `cash` + `online`
    (more than it will cost once the fee is gone), the debt not yet cleared — a payment racing the waiver."""
    ctx = await _fresh(db)
    a = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    await fb.slot_in(db, [a["id"]], 30)
    await BookingService(db).cancel_booking(a["id"], fb.cancel(), ctx.s["cu"]["id"], "customer", None)
    charge = await db.customer_charges.find_one({"customer_id": ctx.s["cu"]["id"], "amount": {"$gt": 0}})
    assert charge, "a late unpaid cancel must leave a fee on account"
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][1])
    ctx.ids.append(b["id"])
    d = await ctx.doc(b["id"])
    assert float(d.get("wallet_due_carried") or 0) > 0
    paid = round(cash + online, 2)
    await db.bookings.update_one({"_id": ObjectId(b["id"])}, {"$set": {
        "amount_paid": paid, "paid_cash": cash, "paid_online": online, "payment_status": "partially_paid",
        "amount_due": max(0.0, round(bm.total_of(d) - paid, 2)), "wallet_due_cleared": False,
    }})
    return ctx, charge, b["id"]


async def _credit(db, booking_id) -> float:
    """The refund due on the booking — and (always) NOTHING on the customer's wallet."""
    rows = await db.customer_wallet_ledger.find({"booking_id": booking_id, "amount": {"$gt": 0}}).to_list(None)
    assert rows == [], "a waiver must never credit the wallet"
    d = await db.bookings.find_one({"_id": ObjectId(booking_id)})
    return round(float(d.get("refund_due_amount") or 0), 2)


@pytest.mark.parametrize("cash,online", [(0.0, 400.0), (400.0, 0.0), (150.0, 250.0)], ids=["online", "cash", "mixed"])
async def test_waiver_on_a_part_paid_carrier_makes_the_surplus_a_refund_due_and_names_it(db, cash, online):
    ctx, charge, bid = await _carrier(db, cash=cash, online=online)
    before = await ctx.doc(bid)
    new_total = round(bm.total_of(before) - float(before["wallet_due_carried"]), 2)
    expected_credit = round(cash + online - new_total, 2)  # what the old private copy credited: paid − new price
    await CustomerChargeService(db).adjust(str(charge["_id"]), 0, "waived", actor_id=ctx.s["admin"]["id"], actor_role="admin", actor_center_id=None)
    d = await ctx.doc(bid)
    assert d["wallet_due_carried"] == 0 and round(bm.total_of(d), 2) == new_total
    assert bm.amount_paid_of(d) == pytest.approx(new_total) and float(d["amount_due"]) == 0.0 and d["payment_status"] == "paid"
    assert await _credit(db, bid) == pytest.approx(expected_credit) and expected_credit > 0
    # by-method money is the money that really came in; the wallet row is what names the part that left this booking
    assert round(float(d["paid_cash"]) + float(d["paid_online"]), 2) == pytest.approx(cash + online)
    assert round(float(d["paid_cash"]) + float(d["paid_online"]) - bm.amount_paid_of(d), 2) == pytest.approx(expected_credit)
    assert int(d["money_rev"]) == int(before.get("money_rev") or 0) + 1, "written through the guarded money path"
    assert d.get("wallet_due_cleared") is not True or float(d["wallet_due_carried"]) == 0
    assert await audit(ctx) == []


async def test_a_partial_reduction_lowers_carried_and_keeps_the_rest_due(db):
    ctx, charge, bid = await _carrier(db, cash=0.0, online=100.0)
    before = await ctx.doc(bid)
    carried = float(before["wallet_due_carried"])
    target = round(carried / 2, 0)
    await CustomerChargeService(db).adjust(str(charge["_id"]), target, "reduced", actor_id=ctx.s["admin"]["id"], actor_role="admin", actor_center_id=None)
    d = await ctx.doc(bid)
    cut = round(carried - float(d["wallet_due_carried"]), 2)
    assert cut > 0
    assert round(bm.total_of(before) - bm.total_of(d), 2) == pytest.approx(cut)
    assert bm.amount_paid_of(d) == pytest.approx(min(100.0, bm.total_of(d)))
    assert await audit(ctx) == []


async def test_waiver_is_one_transaction_a_failure_after_the_booking_write_leaves_nothing(db, monkeypatch):
    ctx, charge, bid = await _carrier(db, cash=0.0, online=400.0)
    before = await ctx.doc(bid)
    orig = CustomerWalletService.post

    async def _boom(self, customer_id, amount, kind, **kw):
        if kind == "charge_reduced":
            raise RuntimeError("crash between the booking write and the charge-reduced credit")
        return await orig(self, customer_id, amount, kind, **kw)

    monkeypatch.setattr(CustomerWalletService, "post", _boom)
    with pytest.raises(RuntimeError):
        await CustomerChargeService(db).adjust(str(charge["_id"]), 0, "waived", actor_id=ctx.s["admin"]["id"], actor_role="admin", actor_center_id=None)
    monkeypatch.undo()
    after = await ctx.doc(bid)
    for key in ("total_amount", "amount_paid", "amount_due", "paid_online", "paid_cash", "wallet_due_carried", "money_rev", "payment_status"):
        assert after.get(key) == before.get(key), key
    assert await _credit(db, bid) == 0.0
    again = await db.customer_charges.find_one({"_id": charge["_id"]})
    assert again["amount"] == charge["amount"] and again["status"] == charge["status"]
    # and the retry after the "crash" still works and credits once
    await CustomerChargeService(db).adjust(str(charge["_id"]), 0, "waived", actor_id=ctx.s["admin"]["id"], actor_role="admin", actor_center_id=None)
    assert await _credit(db, bid) > 0


async def test_a_second_waiver_is_refused_and_credits_nothing_twice(db):
    ctx, charge, bid = await _carrier(db, cash=0.0, online=400.0)
    svc = CustomerChargeService(db)
    await svc.adjust(str(charge["_id"]), 0, "waived", actor_id=ctx.s["admin"]["id"], actor_role="admin", actor_center_id=None)
    credit = await _credit(db, bid)
    with pytest.raises(AppException):
        await svc.adjust(str(charge["_id"]), 0, "waived", actor_id=ctx.s["admin"]["id"], actor_role="admin", actor_center_id=None)
    assert await _credit(db, bid) == credit
