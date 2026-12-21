"""Founder rule 2026-12-21: "we don't generally give wallet refunds in the user's account — by default don't add any amount to the
user's wallet while giving a discount or performing ANY action; ask the admin if they want to add it to the wallet."

Every path that used to credit the customer's wallet by itself (an overpayment, a booking edited down, a cancelled paid booking, a
second payment, a payment for a booking that is gone, a refunded plan car) now records a REFUND DUE instead and an admin picks:
Add To Customer Wallet / Refund Manually / No Refund Needed. `CustomerWalletService.post` is the one choke point.
"""
import re
from pathlib import Path

import pytest
from bson import ObjectId

from app.core.exceptions import AppException, ForbiddenException, NotFoundException
from app.models.enums import CustomerWalletEntryKind as Kind
from app.schemas.booking_adjust_schema import AdminBookingEditRequest
from app.services import booking_money as bm
from app.services.booking_adjust_service import BookingAdjustService
from app.services.booking_admin_edit_service import BookingAdminEditService
from app.services.booking_service import BookingService
from app.services.customer_wallet_service import CustomerWalletService, WalletCreditNotAllowed
from app.services.payment_service import PaymentService
from tests import test_feat_booking_helpers as fb
from tests.test_money_agreement import _admin, _fresh, _other_service, audit

pytestmark = pytest.mark.asyncio

APP = Path(__file__).resolve().parents[1] / "app"


async def _positive_rows(db, customer_id: str, *, kinds: set[str] | None = None) -> list[dict]:
    q: dict = {"customer_id": customer_id, "amount": {"$gt": 0}}
    if kinds is not None:
        q["kind"] = {"$in": sorted(kinds)}
    return await db.customer_wallet_ledger.find(q).to_list(None)


async def _admin_adds(db, ctx, amount: float) -> None:
    """The admin's own audited adjustment — the one deliberate way a wallet gets money."""
    await CustomerWalletService(db).adjust(ctx.s["cu"]["id"], amount, "Goodwill", {"id": ctx.s["admin"]["id"], "role": "admin"})


# -- the choke point -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", [Kind.OVERPAYMENT, Kind.PRICE_REDUCED, Kind.CANCELLATION, Kind.REFUND, Kind.CHARGE_MIGRATED, Kind.PAYOUT])
async def test_the_wallet_refuses_every_automatic_credit(db, kind):
    ctx = await _fresh(db)
    with pytest.raises(WalletCreditNotAllowed):
        await CustomerWalletService(db).post(ctx.s["cu"]["id"], 50.0, kind, key=f"t:{kind.value}:{ObjectId()}", actor_id="system", actor_role="system", note="auto")
    assert await _positive_rows(db, ctx.s["cu"]["id"]) == []


async def test_a_non_admin_cannot_credit_even_with_the_admin_kinds(db):
    ctx = await _fresh(db)
    wallet = CustomerWalletService(db)
    for kind in (Kind.ADMIN_CREDIT, Kind.ADJUSTMENT):
        with pytest.raises(WalletCreditNotAllowed):
            await wallet.post(ctx.s["cu"]["id"], 50.0, kind, key=f"t:{ObjectId()}", actor_id=ctx.s["mgr"]["id"], actor_role="manager", note="manager")
    with pytest.raises(NotFoundException):
        await wallet.admin_credit(ctx.s["cu"]["id"], 50.0, reason="manager tries", actor={"id": ctx.s["mgr"]["id"], "role": "manager"}, key=f"t:{ObjectId()}")
    with pytest.raises(WalletCreditNotAllowed):  # an admin without a reason is not a decision
        await wallet.post(ctx.s["cu"]["id"], 50.0, Kind.ADMIN_CREDIT, key=f"t:{ObjectId()}", actor_id=ctx.s["admin"]["id"], actor_role="admin", note="")
    assert await _positive_rows(db, ctx.s["cu"]["id"]) == []


async def test_what_the_wallet_itself_gave_or_took_can_be_restored_and_an_admin_can_decide(db):
    ctx = await _fresh(db)
    cid, wallet = ctx.s["cu"]["id"], CustomerWalletService(db)
    await wallet.post(cid, 40.0, Kind.BOOKING_PAYMENT, key=f"t:restore:{ObjectId()}", note="wallet balance returned")      # spent balance back
    await wallet.post(cid, 30.0, Kind.PREVIOUS_BALANCE_PAID, key=f"t:debt:{ObjectId()}", note="debt cleared by a payment")  # a debt cleared
    await wallet.post(cid, 20.0, Kind.CHARGE_REDUCED, key=f"t:charge:{ObjectId()}", note="charge waived")                  # our own charge undone
    entry = await wallet.admin_credit(cid, 25.0, reason="Customer was refunded to wallet by choice", actor={"id": ctx.s["admin"]["id"], "role": "admin"}, key=f"t:admin:{ObjectId()}")
    assert entry["created"] and entry["kind"] == "admin_credit" and entry["actor_role"] == "admin"
    assert await wallet.balance(cid) == pytest.approx(115.0)


async def test_an_admin_credit_is_keyed_so_a_replay_credits_once(db):
    ctx = await _fresh(db)
    wallet, key = CustomerWalletService(db), f"t:replay:{ObjectId()}"
    admin = {"id": ctx.s["admin"]["id"], "role": "admin"}
    first = await wallet.admin_credit(ctx.s["cu"]["id"], 60.0, reason="your decision", actor=admin, key=key)
    again = await wallet.admin_credit(ctx.s["cu"]["id"], 60.0, reason="your decision", actor=admin, key=key)
    assert first["created"] is True and again["created"] is False
    assert await wallet.balance(ctx.s["cu"]["id"]) == pytest.approx(60.0)


# -- every former credit path now yields a refund due, never a wallet row ---------------------------------------------------


async def test_an_overpayment_is_a_refund_due_on_the_booking_not_wallet_money(db):
    ctx = await _fresh(db)
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    ctx.ids.append(b["id"])
    due = bm.amount_due(await ctx.doc(b["id"]))
    await fb.pay_online(db, b["id"], due + 50)
    d = await ctx.doc(b["id"])
    assert d["payment_status"] == "paid" and float(d["refund_due_amount"]) == pytest.approx(50.0)
    assert d.get("refund_due_reason")
    assert await _positive_rows(db, ctx.s["cu"]["id"]) == [] and await CustomerWalletService(db).balance(ctx.s["cu"]["id"]) == 0.0
    assert await audit(ctx) == []


async def test_a_booking_edited_down_after_it_was_paid_online_is_a_refund_due(db):
    ctx = await _fresh(db)
    other = await _other_service(ctx)
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    ctx.ids.append(b["id"])
    d = await ctx.doc(b["id"])
    admin = {"id": ctx.s["admin"]["id"], "role": "admin"}
    await BookingAdminEditService(db).edit(b["id"], AdminBookingEditRequest(service_ids=[*d["service_ids"], other], reason="One more service"), admin)
    d = await ctx.doc(b["id"])
    await fb.pay_online(db, b["id"], bm.amount_due(d))
    paid_total = bm.total_of(await ctx.doc(b["id"]))
    await BookingAdminEditService(db).edit(b["id"], AdminBookingEditRequest(service_ids=[d["service_ids"][0]], reason="Customer dropped a service"), admin)
    d = await ctx.doc(b["id"])
    assert bm.total_of(d) < paid_total
    assert float(d["refund_due_amount"]) == pytest.approx(round(paid_total - bm.total_of(d), 2))
    assert await _positive_rows(db, ctx.s["cu"]["id"]) == [] and await CustomerWalletService(db).balance(ctx.s["cu"]["id"]) == 0.0
    assert await audit(ctx) == []


async def test_cancelling_a_paid_booking_makes_the_paid_money_a_refund_due_not_a_wallet_credit(db):
    ctx = await _fresh(db)
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    ctx.ids.append(b["id"])
    due = bm.amount_due(await ctx.doc(b["id"]))
    await fb.pay_online(db, b["id"], due)
    result = await BookingService(db).cancel_booking(b["id"], fb.cancel(), ctx.s["cu"]["id"], "customer", None)
    d = await ctx.doc(b["id"])
    assert d["status"] == "cancelled" and d["payment_status"] == "refund_due" and float(d["refund_due_amount"]) == pytest.approx(due)
    assert await _positive_rows(db, ctx.s["cu"]["id"]) == []
    assert "refund will be reviewed" in (result.get("wallet") or {}).get("wallet_line", "")
    assert "added to your" not in (result.get("wallet") or {}).get("wallet_line", "").lower()


async def test_a_late_cancel_charge_is_kept_from_the_paid_money_first(db):
    ctx = await _fresh(db)
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    ctx.ids.append(b["id"])
    due = bm.amount_due(await ctx.doc(b["id"]))
    await fb.pay_online(db, b["id"], due)
    await fb.slot_in(db, [b["id"]], 30)  # inside the late-cancel window
    await BookingService(db).cancel_booking(b["id"], fb.cancel(), ctx.s["cu"]["id"], "customer", None)
    d = await ctx.doc(b["id"])
    charge = await db.customer_charges.find_one({"customer_id": ctx.s["cu"]["id"], "source_booking_id": b["id"]})
    fee = float((charge or {}).get("amount") or 0)
    assert float(d["refund_due_amount"]) == pytest.approx(round(due - min(fee, due), 2))
    # the fee came out of the paid money: nothing was debited from, or credited to, the wallet for it
    assert await _positive_rows(db, ctx.s["cu"]["id"]) == []
    assert await CustomerWalletService(db).balance(ctx.s["cu"]["id"]) == pytest.approx(-max(0.0, fee - due))


async def test_only_the_customers_own_wallet_balance_goes_back_to_the_wallet_on_a_cancel(db):
    ctx = await _fresh(db)
    await _admin_adds(db, ctx, 100.0)  # the admin's deliberate credit — the only money in this wallet
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    ctx.ids.append(b["id"])
    d = await ctx.doc(b["id"])
    spent = bm.wallet_applied_of(d)
    assert spent > 0
    await fb.pay_online(db, b["id"], bm.amount_due(d))
    await BookingService(db).cancel_booking(b["id"], fb.cancel(), ctx.s["cu"]["id"], "customer", None)
    d = await ctx.doc(b["id"])
    rows = await _positive_rows(db, ctx.s["cu"]["id"], kinds={"booking_payment"})
    assert round(sum(r["amount"] for r in rows), 2) == pytest.approx(spent)  # its own balance back…
    assert float(d["refund_due_amount"]) == pytest.approx(round(bm.amount_paid_of(d), 2))  # …what it paid is a refund due
    assert [r for r in await _positive_rows(db, ctx.s["cu"]["id"]) if r["kind"] not in ("booking_payment", "adjustment")] == []


async def test_a_second_payment_waits_in_the_admin_queue_it_is_not_credited_to_the_wallet(db):
    ctx = await _fresh(db)
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    ctx.ids.append(b["id"])
    order = {"purpose": "booking", "customer_id": ctx.s["cu"]["id"], "booking_id": b["id"], "razorpay_order_id": f"order_{ObjectId()}", "amount_paise": 25000}
    pay_id = f"pay_{ObjectId()}"
    outcome = await PaymentService(db)._record_duplicate_payment(order, pay_id, "test")
    row = await db.payment_orders.find_one({"razorpay_payment_id": pay_id})
    assert outcome == "parked" and row["status"] == "paid_attention" and row["refund_status"] == "due" and row.get("resolved_at") is None
    assert not row.get("credited_to_wallet")
    assert await _positive_rows(db, ctx.s["cu"]["id"]) == [] and await db.customer_wallet_ledger.find_one({"key": f"dup:{pay_id}"}) is None


async def test_a_payment_for_a_booking_that_is_gone_waits_in_the_queue(db):
    ctx = await _fresh(db)
    order = {"_id": f"gone_{ObjectId()}", "purpose": "booking", "status": "paid", "customer_id": ctx.s["cu"]["id"], "booking_id": str(ObjectId()),
             "amount_paise": 18000, "razorpay_order_id": f"order_{ObjectId()}", "created_at": None}
    await db.payment_orders.insert_one(order)
    try:
        done = await PaymentService(db)._settle_booking_money(order, f"pay_{ObjectId()}", via="test")
        assert done is False
        assert await _positive_rows(db, ctx.s["cu"]["id"]) == []
        row = await db.payment_orders.find_one({"_id": order["_id"]})
        assert row["status"] == "paid_attention"
    finally:
        await db.payment_orders.delete_one({"_id": order["_id"]})


# -- the admin decides ----------------------------------------------------------------------------------------------------


async def _booking_with_refund_due(db, ctx, extra=50.0) -> str:
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    ctx.ids.append(b["id"])
    await fb.pay_online(db, b["id"], bm.amount_due(await ctx.doc(b["id"])) + extra)
    assert float((await ctx.doc(b["id"]))["refund_due_amount"]) == pytest.approx(extra)
    return b["id"]


async def test_add_to_customer_wallet_posts_exactly_once_and_clears_the_refund_due(db):
    ctx = await _fresh(db)
    bid = await _booking_with_refund_due(db, ctx, 50.0)
    svc = BookingAdjustService(db)
    result = await svc.resolve_refund_due(bid, "Customer asked for wallet credit", await _admin(ctx), "wallet")
    assert result["changed"] and result["action"] == "wallet" and result["wallet"]["balance"] == pytest.approx(50.0)
    rows = await _positive_rows(db, ctx.s["cu"]["id"])
    assert len(rows) == 1 and rows[0]["kind"] == "admin_credit" and rows[0]["amount"] == 50.0 and rows[0]["actor_role"] == "admin" and rows[0]["booking_id"] == bid
    d = await ctx.doc(bid)
    assert float(d["refund_due_amount"]) == 0.0 and d["refund_due_action"] == "wallet" and float(d["refund_due_held_resolved"]) == pytest.approx(50.0)
    again = await svc.resolve_refund_due(bid, "Customer asked for wallet credit", await _admin(ctx), "wallet")  # a replay / a second click
    assert again["changed"] is False
    assert len(await _positive_rows(db, ctx.s["cu"]["id"])) == 1
    assert await audit(ctx) == []


@pytest.mark.parametrize("action", ["manual", "none"])
async def test_refund_manually_and_no_refund_needed_credit_nothing(db, action):
    ctx = await _fresh(db)
    bid = await _booking_with_refund_due(db, ctx, 35.0)
    result = await BookingAdjustService(db).resolve_refund_due(bid, "Paid back by UPI" if action == "manual" else "Customer waived it", await _admin(ctx), action)
    assert result["changed"] and result["action"] == action and result["wallet"] is None
    assert await _positive_rows(db, ctx.s["cu"]["id"]) == []
    d = await ctx.doc(bid)
    assert float(d["refund_due_amount"]) == 0.0 and d["refund_due_action"] == action
    assert await audit(ctx) == []


async def test_only_an_admin_can_decide_a_refund_due(db):
    ctx = await _fresh(db)
    bid = await _booking_with_refund_due(db, ctx, 20.0)
    svc = BookingAdjustService(db)
    for actor in ({"id": ctx.s["mgr"]["id"], "role": "manager", "center": ctx.s["center_id"]}, {"id": ctx.s["cu"]["id"], "role": "customer", "center": None}):
        with pytest.raises(ForbiddenException):
            await svc.resolve_refund_due(bid, "trying", actor, "wallet")
    with pytest.raises(AppException):
        await svc.resolve_refund_due(bid, "bad action", await _admin(ctx), "bogus")
    assert await _positive_rows(db, ctx.s["cu"]["id"]) == [] and float((await ctx.doc(bid))["refund_due_amount"]) == pytest.approx(20.0)


async def test_a_queued_payment_can_be_added_to_the_wallet_once_by_the_admin(db):
    ctx = await _fresh(db)
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    ctx.ids.append(b["id"])
    pay_id = f"pay_{ObjectId()}"
    order = {"purpose": "booking", "customer_id": ctx.s["cu"]["id"], "booking_id": b["id"], "razorpay_order_id": f"order_{ObjectId()}", "amount_paise": 30000}
    await PaymentService(db)._record_duplicate_payment(order, pay_id, "test")
    row = await db.payment_orders.find_one({"razorpay_payment_id": pay_id})
    svc = PaymentService(db)
    done = await svc.resolve_attention(str(row["_id"]), ctx.s["admin"]["id"], "Customer chose wallet", outcome="wallet", refund_amount=200.0)
    assert done["resolved"] and done["outcome"] == "wallet" and done["wallet"]["balance"] == pytest.approx(200.0)
    rows = await _positive_rows(db, ctx.s["cu"]["id"])
    assert len(rows) == 1 and rows[0]["kind"] == "admin_credit" and rows[0]["amount"] == 200.0
    with pytest.raises(NotFoundException):  # a second click: already resolved
        await svc.resolve_attention(str(row["_id"]), ctx.s["admin"]["id"], "Customer chose wallet", outcome="wallet")
    assert len(await _positive_rows(db, ctx.s["cu"]["id"])) == 1
    assert (await db.payment_orders.find_one({"_id": row["_id"]}))["resolution"] == "wallet"


async def test_resolving_a_cancelled_prepaid_booking_in_either_place_settles_it_once(db):
    """The booking's refund due and its payment-queue row are the same debt: deciding one closes the other."""
    ctx = await _fresh(db)
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    ctx.ids.append(b["id"])
    await fb.pay_online(db, b["id"], bm.amount_due(await ctx.doc(b["id"])))
    await BookingService(db).cancel_booking(b["id"], fb.cancel(), ctx.s["cu"]["id"], "customer", None)
    assert float((await ctx.doc(b["id"]))["refund_due_amount"]) > 0
    await BookingAdjustService(db).resolve_refund_due(b["id"], "Refunded in Razorpay by hand", await _admin(ctx), "manual")
    open_rows = await db.payment_orders.count_documents({"kind": "refund_due", "booking_id": b["id"], "resolved_at": None})
    assert open_rows == 0
    assert await _positive_rows(db, ctx.s["cu"]["id"]) == []


# -- nothing else may credit a wallet ---------------------------------------------------------------------------------------

_WALLET_POSTERS = {
    "app/services/money_service.py", "app/services/customer_charge_service.py", "app/services/customer_wallet_service.py",
    "app/services/wallet_health.py",
    "app/services/payment_service.py",  # only the DEBIT that takes a Razorpay refund back off a wallet (`_debit_wallet_for_refund`)
}
_ADMIN_CREDITORS = {"app/services/customer_wallet_service.py", "app/services/booking_adjust_service.py", "app/services/payment_service.py"}


def _py_files():
    for p in APP.rglob("*.py"):
        yield p.relative_to(APP.parent).as_posix(), p.read_text(encoding="utf-8")


async def test_only_the_known_modules_post_to_a_customer_wallet_and_only_two_can_credit_it_by_decision():
    posters, creditors = set(), set()
    for rel, text in _py_files():
        if re.search(r"(wallet|wallets|CustomerWalletService\([^)]*\))\.post\(", text):
            posters.add(rel)
        if re.search(r"\.admin_credit\(", text):
            creditors.add(rel)
    assert posters <= _WALLET_POSTERS, f"unexpected wallet posters: {sorted(posters - _WALLET_POSTERS)}"
    assert creditors <= _ADMIN_CREDITORS, f"unexpected admin_credit callers: {sorted(creditors - _ADMIN_CREDITORS)}"
    assert {"app/services/booking_adjust_service.py", "app/services/payment_service.py"} <= creditors


async def test_no_automatic_path_names_a_retired_credit_kind_when_posting():
    """`overpayment`, `price_reduced`, `cancellation` (as a credit) and `refund` may stay in the enum (old ledger rows read
    them) but no module may post them — a credit goes through `restoring` kinds or an admin decision only."""
    bad = []
    for rel, text in _py_files():
        if rel in ("app/models/enums.py", "app/services/customer_wallet_service.py", "app/services/money_invariants.py", "app/services/money_check_service.py"):
            continue
        for m in re.finditer(r"\.post\((?:[^()]|\([^()]*\))*?\b(Kind\.(?:OVERPAYMENT|PRICE_REDUCED|REFUND)|CustomerWalletEntryKind\.REFUND|\"(?:overpayment|price_reduced|refund)\")", text, re.S):
            bad.append((rel, m.group(1)))
    assert bad == [], bad


# -- Money Health counts the open refunds due ----------------------------------------------------------------------------------


async def test_money_health_lists_open_refunds_due_and_drops_them_once_decided(db):
    from app.services.money_check_service import MoneyCheckService

    ctx = await _fresh(db)
    bid = await _booking_with_refund_due(db, ctx, 45.0)
    MoneyCheckService._health_cache.clear()
    data = await MoneyCheckService(db).health(days=30)
    mine = [i for i in data["refund_due"]["items"] if i["booking_id"] == bid]
    assert mine and mine[0]["amount"] == 45.0 and data["refund_due"]["count"] >= 1 and data["refund_due"]["amount"] >= 45.0
    await BookingAdjustService(db).resolve_refund_due(bid, "Refunded by UPI", await _admin(ctx), "manual")
    MoneyCheckService._health_cache.clear()
    data = await MoneyCheckService(db).health(days=30)
    assert not [i for i in data["refund_due"]["items"] if i["booking_id"] == bid]
