"""A discount is never received by anyone (founder 12-21): everything — Finance, the captain's recorded cash, his hand-in and its receipt,
his wallet, earning / platform share and the commission base — follows the price AFTER the discount, whenever the discount lands.

Driven through the REAL services (Give Discount = BookingAdjustService.set_discount, hand-over = PayrollService.receive_cash)."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from bson import ObjectId

from app.services import booking_money as bm
from app.services import money_check_service as mcs
from app.services.payroll_service import PayrollService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.test_captain_due_refresh import _cash_job, _complete, _discount

pytestmark = pytest.mark.asyncio

D = 9  # the discount (₹)


async def _wallet(db, captain_id: str) -> float:
    row = await db.captain_wallets.find_one({"captain_id": captain_id})
    return float((row or {}).get("balance") or 0)


def _row_checks(d: dict) -> list[str]:
    """The money checks that name 'two numbers disagree on one booking' (never the payroll decision lines)."""
    return sorted({f["code"] for f in mcs.inv.check_booking(d) if f["code"] in ("D1", "D2", "D3", "D4", "D5", "D9", "D11")})


def _assert_priced_after_discount(d: dict, total: float) -> None:
    assert d["total_amount"] == pytest.approx(total)
    assert bm.amount_paid_of(d) == pytest.approx(total)
    cash, online = bm.received_by_method(d)
    assert cash + online == pytest.approx(total), "Finance counts what the booking page shows as Paid"
    assert r2(d.get("captain_earning")) + r2(d.get("platform_earning")) == pytest.approx(total), "earning + platform share are of the discounted price"


def r2(v) -> float:
    return round(float(v or 0), 2)


async def _admin(db):
    return await h.admin(db)


async def _no_customer_wallet_credit(db, d: dict) -> None:
    assert await db.customer_wallet_ledger.count_documents({"customer_id": str(d["customer_id"]), "amount": {"$gt": 0}}) == 0


async def test_discount_before_the_job_is_completed(db):
    s = await fb.rig(db)
    admin = await _admin(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    full = bm.amount_due(await fb.doc(db, b["id"]))
    await _discount(db, admin, b["id"], D)
    await _complete(db, s, b["id"])
    due = bm.amount_due(await fb.doc(db, b["id"]))
    assert due == pytest.approx(full - D)
    from app.services.payment_service import PaymentService

    await PaymentService(db).captain_collect_cash(b["id"], s["cap"]["id"], due)
    d = await fb.doc(db, b["id"])
    _assert_priced_after_discount(d, full - D)
    assert d["captain_cash_collected"] == pytest.approx(full - D) and not _row_checks(d)
    assert bm.commission_base_paise(d) <= round((full - D) * 100)
    await _no_customer_wallet_credit(db, d)


async def test_discount_after_completion_before_the_cash_is_collected(db):
    s = await fb.rig(db)
    admin = await _admin(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await _complete(db, s, b["id"])
    full = bm.amount_due(await fb.doc(db, b["id"]))
    await _discount(db, admin, b["id"], D)
    d = await fb.doc(db, b["id"])
    assert bm.amount_due(d) == pytest.approx(full - D) and d["total_amount"] == pytest.approx(full - D)
    from app.services.payment_service import PaymentService

    await PaymentService(db).captain_collect_cash(b["id"], s["cap"]["id"], full - D)
    d = await fb.doc(db, b["id"])
    _assert_priced_after_discount(d, full - D)
    assert d["captain_cash_collected"] == pytest.approx(full - D) and not _row_checks(d)
    await _no_customer_wallet_credit(db, d)


async def test_discount_after_the_cash_was_collected_before_the_hand_in(db):
    s = await fb.rig(db)
    admin = await _admin(db)
    bid, bill = await _cash_job(db, s)
    before = await fb.doc(db, bid)
    await _discount(db, admin, bid, D)
    d = await fb.doc(db, bid)
    _assert_priced_after_discount(d, bill - D)
    assert d["captain_cash_collected"] == pytest.approx(bill - D) and d["paid_cash"] == pytest.approx(bill - D)
    assert PayrollService.booking_cash(d)["held_paise"] == round((bill - D) * 100)  # the manager's Take Cash
    assert bm.commission_base_paise(before) - bm.commission_base_paise(d) == D * 100  # the commission base follows the discounted price
    assert not _row_checks(d)
    await _no_customer_wallet_credit(db, d)


async def test_discount_after_the_hand_in_lowers_the_hand_in_and_its_receipt_and_nobody_is_credited(db):
    """The BK0230 shape, through the live path: cash collected, handed in (receipt), then a discount."""
    from app.services.money_service import MoneyService

    s = await fb.rig(db)
    admin = await _admin(db)
    bid, bill = await _cash_job(db, s)
    actor = SimpleNamespace(id=admin["id"], role="admin", service_center_id=None)
    await PayrollService(db).receive_cash(s["cap"]["id"], round(bill * 100), bid, "handed over", f"dfp-{bid}", actor)
    before = await fb.doc(db, bid)
    assert before["captain_cash_returned"] == pytest.approx(bill)
    wallet0 = await _wallet(db, s["cap"]["id"])
    await _discount(db, admin, bid, D)
    d = await fb.doc(db, bid)
    _assert_priced_after_discount(d, bill - D)
    assert d["paid_cash"] == d["captain_cash_collected"] == d["captain_cash_returned"] == pytest.approx(bill - D)
    rc = await db.captain_cash_receipts.find_one({"allocations.booking_id": bid})
    assert rc["amount_paise"] == round((bill - D) * 100) and rc["allocations"][0]["amount_paise"] == round((bill - D) * 100) and rc["status"] == "active"
    assert rc["corrections"][0]["reduce_paise"] == D * 100
    # the captain's wallet moves only by what his EARNING on the discounted price changed — never by the discount itself
    mode, _stamp = await MoneyService(db)._pay_mode(d)
    earning_change = (r2(d.get("captain_earning")) - r2(before.get("captain_earning"))) if mode != "payroll" else 0.0
    assert round(await _wallet(db, s["cap"]["id"]) - wallet0, 2) == pytest.approx(earning_change, abs=0.011)
    assert bm.commission_base_paise(before) - bm.commission_base_paise(d) == D * 100
    assert not _row_checks(d) and not [f for f in mcs.inv.check_booking(d) if f["code"] == "D4"]  # the old 'discount after hand-in' line is gone
    await _no_customer_wallet_credit(db, d)
    # Finance named line: nothing is left to explain
    from app.services.revenue_ledger import RevenueLedger
    from app.utils.timezone import now_ist

    today = now_ist().date().isoformat()
    rec = await RevenueLedger(db).reconcile(min(today, s["when"]), max(today, s["when"]), s["center_id"])
    named = next(x for x in rec["memo_lines"] if x["key"] == "discount_after_hand_in")
    assert named["amount"] == 0 and rec["unexplained"] == 0


async def test_staff_typed_online_money_comes_down_with_the_discount_and_owes_nothing(db):
    s = await fb.rig(db)
    admin = await _admin(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.pay_online(db, b["id"], gateway=False)  # no gateway order: typed/recorded by staff
    paid = await fb.doc(db, b["id"])
    full = bm.total_of(paid)
    await _discount(db, admin, b["id"], D)
    d = await fb.doc(db, b["id"])
    assert d["paid_online"] == pytest.approx(full - D) and bm.amount_paid_of(d) == pytest.approx(full - D)
    assert not d.get("refund_due_amount") and d.get("payment_status") == "paid"
    assert not _row_checks(d)
    await _no_customer_wallet_credit(db, d)


async def test_gateway_paid_online_money_stays_a_refund_due_for_the_admin_to_decide(db):
    s = await fb.rig(db)
    admin = await _admin(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.pay_online(db, b["id"])  # the real thing: a PAID gateway order names this booking
    await _discount(db, admin, b["id"], D)
    d = await fb.doc(db, b["id"])
    assert r2(d.get("refund_due_amount")) == pytest.approx(D)  # real gateway money: an admin decides (never the wallet)
    await _no_customer_wallet_credit(db, d)


async def test_discount_after_payroll_was_paid_never_touches_payroll_but_the_cash_side_follows(db):
    s = await fb.rig(db)
    admin = await _admin(db)
    bid, bill = await _cash_job(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"commission_settled_by": {s["cap"]["id"]: 100000}, "commission_settled_paise": 100000}})
    rows0 = await db.payroll_ledger.count_documents({"booking_id": bid})
    await _discount(db, admin, bid, D)
    d = await fb.doc(db, bid)
    assert await db.payroll_ledger.count_documents({"booking_id": bid}) == rows0  # paid payroll is never rewritten
    assert d["paid_cash"] == d["captain_cash_collected"] == pytest.approx(bill - D)
    _assert_priced_after_discount(d, bill - D)
    await _no_customer_wallet_credit(db, d)


async def test_no_captain_side_number_reads_a_pre_discount_price():
    """F3 audit pinned: the captain-side money modules never read a list / original price. (The one documented exception is
    `commission_base_paise` adding back a PLAN wash's waiver — a plan wash earns on its list value by design — and it only reads
    discount_amount, never a price table.)"""
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[1] / "app" / "services"
    forbidden = re.compile(r"original_price|total_before_discount|price_before_discount|list_price\b")
    for name in ("booking_money.py", "money_service.py", "payroll_commission.py", "payroll_cash.py", "payroll_difference.py", "franchise_service.py"):
        text = (root / name).read_text(encoding="utf-8")
        assert not forbidden.search(text), f"{name} reads a pre-discount price"
