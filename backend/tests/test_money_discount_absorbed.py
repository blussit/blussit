"""C1 / C4 (12-21): a discount never eats the cash tip, and a discount absorbed into a due later never reaches the wallet."""
import pytest

from app.schemas.booking_adjust_schema import AdminBookingEditRequest, BookingDiscountRequest
from app.services import booking_money as bm
from app.services.booking_adjust_service import BookingAdjustService
from app.services.booking_admin_edit_service import BookingAdminEditService
from app.services.booking_service import BookingService
from tests import test_feat_booking_helpers as fb
from tests.test_captain_due_refresh import _complete
from tests.test_money_agreement import _admin, _fresh, _leave_no_adjustment_rows_behind, _no_staff_throttle, _other_service  # noqa: F401

pytestmark = pytest.mark.asyncio


async def _absorbed_setup(db):
    ctx = await _fresh(db)
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    bid = b["id"]
    ctx.ids.append(bid)
    await fb.pay_online(db, bid, 349.0)
    await BookingAdjustService(db).set_discount(bid, BookingDiscountRequest(amount=19, reason="Customer paid a little less"), await _admin(ctx))
    d = await ctx.doc(bid)
    admin = {"id": ctx.s["admin"]["id"], "role": "admin"}
    other = await _other_service(ctx)
    await BookingAdminEditService(db).edit(bid, AdminBookingEditRequest(service_ids=[*d["service_ids"], other], reason="Customer asked for one more"), admin)
    await BookingAdjustService(db).set_discount(bid, BookingDiscountRequest(amount=26, reason="Customer paid a little less"), await _admin(ctx))
    return ctx, bid, admin


async def test_a_discount_raised_while_something_is_due_is_remembered_and_never_becomes_wallet_money(db):
    ctx, bid, admin = await _absorbed_setup(db)
    d = await ctx.doc(bid)
    assert d["discount_absorbed"] == pytest.approx(7.0)
    await BookingAdminEditService(db).edit(bid, AdminBookingEditRequest(service_ids=[d["service_ids"][0]], reason="Customer dropped a service"), admin)
    d = await ctx.doc(bid)
    assert await db.customer_wallet_ledger.count_documents({"booking_id": bid, "amount": {"$gt": 0}}) == 0
    assert d["refund_due_amount"] == pytest.approx(26.0), "the whole discount is owed back by hand (19 + the 7 absorbed)"
    assert d.get("discount_absorbed", 0) == 0 and d["paid_online"] == pytest.approx(d["amount_paid"]) == pytest.approx(bm.total_of(d))


async def test_paying_the_due_in_full_clears_the_remembered_discount_and_a_removed_service_is_a_refund_due_in_full(db):
    ctx, bid, admin = await _absorbed_setup(db)
    d = await ctx.doc(bid)
    await fb.pay_online(db, bid, bm.amount_due(d))
    d = await ctx.doc(bid)
    assert d.get("discount_absorbed", 0) == 0
    before_total = bm.total_of(d)
    prior_due = float(d.get("refund_due_amount") or 0)  # the discount's own refund due, still open
    await BookingAdminEditService(db).edit(bid, AdminBookingEditRequest(service_ids=[d["service_ids"][0]], reason="Customer dropped a service"), admin)
    d = await ctx.doc(bid)
    credit = sum(r["amount"] for r in await db.customer_wallet_ledger.find({"booking_id": bid, "amount": {"$gt": 0}}).to_list(None))
    assert credit == 0, "never the wallet (2026-12-21)"
    assert d["refund_due_amount"] == pytest.approx(prior_due + before_total - bm.total_of(d)), "the customer paid for the removed service: a refund due in full"


async def test_the_customer_never_sees_the_remembered_discount(db):
    ctx, bid, _admin_ = await _absorbed_setup(db)
    from app.services.booking_service import _redact_financials

    stored = await ctx.doc(bid)
    assert "discount_absorbed" in stored
    for role in ("customer", "captain"):
        assert "discount_absorbed" not in _redact_financials(dict(stored), role)
    assert "discount_absorbed" in _redact_financials(dict(stored), "manager")


async def test_a_discount_after_payment_never_eats_the_cash_tip_and_without_a_tip_nothing_changes(db):
    ctx = await _fresh(db)
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    bid = b["id"]
    ctx.ids.append(bid)
    await fb.pay_online(db, bid, 349.0)
    await _complete(db, ctx.s, bid)
    await BookingService(db).set_tip(bid, 20, ctx.s["mgr"]["id"], "manager", ctx.s["center_id"], tip_method="cash")
    await BookingAdjustService(db).set_discount(bid, BookingDiscountRequest(amount=35, reason="Customer paid a little less"), await _admin(ctx))
    d = await ctx.doc(bid)
    assert d["paid_cash"] == pytest.approx(20.0) and d["paid_online"] == pytest.approx(314.0)   # the tip stays; the online money gives back
    assert d["refund_due_amount"] == pytest.approx(35.0)
    # the same discount with NO tip: identical to the old rule (cut from the cash first, then online)
    ctx2 = await _fresh(db)
    b2 = await fb.book(db, ctx2.s["cu"], ctx2.s["when"], ctx2.s["keys"][0])
    ctx2.ids.append(b2["id"])
    await fb.pay_online(db, b2["id"], 349.0)
    await _complete(db, ctx2.s, b2["id"])
    await BookingAdjustService(db).set_discount(b2["id"], BookingDiscountRequest(amount=35, reason="Customer paid a little less"), await _admin(ctx2))
    d2 = await ctx2.doc(b2["id"])
    assert d2["paid_cash"] == 0 and d2["paid_online"] == pytest.approx(314.0) and d2["refund_due_amount"] == pytest.approx(35.0)
