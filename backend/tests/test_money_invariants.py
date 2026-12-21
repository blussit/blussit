"""The pure money invariants (app/services/money_invariants.py): every check fires on exactly the shape it is meant for, stays
quiet on a consistent booking, and the founder's two incidents (₹1,809 vs ₹1,800; the ₹76 after-payment discounts) are caught
and classified as fixable-to-received. No database — plain dicts."""
from bson import ObjectId

from app.services import booking_money as bm
from app.services import money_invariants as mi

BID = str(ObjectId())


def _clean(**kw) -> dict:
    """A consistent, completed, cash-paid captain job at ₹1,800."""
    doc = {
        "_id": ObjectId(BID), "status": "completed", "captain_id": "cap1", "total_amount": 1800.0, "wallet_applied": 0.0, "amount_paid": 1800.0,
        "paid_cash": 1800.0, "paid_online": 0.0, "amount_due": 0.0, "payment_status": "paid", "payment_method": "cash",
        "captain_cash_collected": 1800.0, "captain_cash_returned": 0.0, "captain_earning": 1200.0, "platform_earning": 600.0,
        "captain_wallet_posted": 1200.0 - 1800.0,
    }
    doc.update(kw)
    return doc


def _codes(b, **kw):
    return mi.codes(mi.check_booking(b, **kw))


def test_a_consistent_booking_has_no_findings():
    assert mi.check_booking(_clean()) == []
    assert mi.check_booking({}) == []


def test_findings_have_the_agreed_shape():
    f = mi.check_booking(_clean(captain_cash_collected=1809.0, paid_cash=1809.0))[0]
    assert set(f) == {"code", "severity", "expected", "found", "message", "fixable_to_received", "needs_decision"}
    assert f["severity"] in (mi.INFO, mi.FIX, mi.DECIDE)


# -- the founder's incidents -------------------------------------------------------------------------------------------

def test_the_1809_vs_1800_take_cash_case_is_a_fixable_d4():
    b = _clean(captain_cash_collected=1809.0, paid_cash=1800.0)
    f = [x for x in mi.check_booking(b) if x["code"] == "D4"]
    assert len(f) == 1 and f[0]["severity"] == mi.FIX and f[0]["fixable_to_received"] and f[0]["expected"] == 1800.0 and f[0]["found"] == 1809.0


def test_cash_already_handed_in_before_a_discount_is_named_not_flagged():
    """12-21: cash handed in is never rewritten, so a later discount leaves 'more cash than received' — a NAMED info line
    ('Discount Given After Cash Was Handed In'), not a fix and not a decision (nothing is wrong)."""
    b = _clean(captain_cash_collected=1809.0, captain_cash_returned=1809.0, paid_cash=1800.0)
    f = [x for x in mi.check_booking(b) if x["code"] == "D4"]
    assert f and f[0]["severity"] == mi.INFO and not f[0]["fixable_to_received"] and not f[0]["needs_decision"]
    assert "Discount Given After Cash Was Handed In" in f[0]["message"]


def test_cash_still_held_beyond_what_was_received_stays_a_decision():
    b = _clean(captain_cash_collected=1809.0, captain_cash_returned=1000.0, paid_cash=500.0, amount_paid=500.0, total_amount=500.0, payment_status="partially_paid")
    f = [x for x in mi.check_booking(b) if x["code"] == "D4"]
    assert f and f[0]["severity"] == mi.DECIDE and not f[0]["fixable_to_received"] and f[0]["needs_decision"]


def test_received_by_method_above_the_booking_is_a_fixable_d1():
    """The ₹76: a ₹9 discount recorded after the cash was — amount_paid is 1,800, the by-method money still says 1,809."""
    b = _clean(paid_cash=1809.0, captain_cash_collected=1800.0)
    # from the row alone it might be a price cut whose money went to the wallet: only "check"
    f = [x for x in mi.check_booking(b) if x["code"] == "D1"]
    assert len(f) == 1 and f[0]["severity"] == mi.INFO and not f[0]["needs_decision"]
    # with the booking's wallet rows and no credit for it, it is a real, fixable break
    f = [x for x in mi.check_booking_full(b, {"customer_wallet_ledger": []}) if x["code"] == "D1"]
    assert len(f) == 1 and f[0]["severity"] == mi.FIX and f[0]["fixable_to_received"]
    assert f[0]["expected"] == 1800.0 and f[0]["found"] == 1809.0


def test_online_money_above_the_booking_is_never_cut_it_is_a_decision():
    b = _clean(paid_cash=0.0, paid_online=1809.0, payment_method="online", captain_cash_collected=0.0, captain_wallet_posted=1200.0)
    f = [x for x in mi.check_booking_full(b, {"customer_wallet_ledger": []}) if x["code"] == "D1"]
    assert f and f[0]["severity"] == mi.DECIDE and not f[0]["fixable_to_received"]


# -- D1–D11 individually -----------------------------------------------------------------------------------------------

def test_d1_a_wallet_credit_for_a_price_cut_explains_the_surplus():
    """A service removed from an online-paid booking: amount_paid drops, the wallet is credited, the gateway money (what
    Finance counts) stays — the one legitimate gap."""
    b = _clean(total_amount=323.0, amount_paid=323.0, paid_cash=0.0, paid_online=349.0, payment_method="online", captain_cash_collected=0.0,
               captain_wallet_posted=1200.0, platform_earning=-877.0, captain_earning=1200.0)
    credit = [{"booking_id": BID, "kind": "price_reduced", "amount": 26.0}]
    # 12-21 (no automatic wallet credit): a credit that is STILL in the wallet explains the gap but is itself a decision for the admin
    still = [f for f in mi.check_booking_full(b, {"customer_wallet_ledger": credit}) if f["code"] == "D1"]
    assert len(still) == 1 and still[0]["severity"] == mi.DECIDE and still[0]["wallet_left"] == 26.0 and not still[0]["fixable_to_received"]
    short = [{"booking_id": BID, "kind": "price_reduced", "amount": 20.0}]
    assert [f for f in mi.check_booking_full(b, {"customer_wallet_ledger": short}) if f["code"] == "D1"]
    other = [{"booking_id": "else", "kind": "price_reduced", "amount": 26.0}, {"booking_id": BID, "kind": "payout", "amount": 26.0}]
    assert [f for f in mi.check_booking_full(b, {"customer_wallet_ledger": other}) if f["code"] == "D1"]


def test_d1_under_recorded_by_method_is_a_decision():
    assert [f["severity"] for f in mi.check_d1(_clean(paid_cash=1700.0, captain_cash_collected=1700.0))] == [mi.DECIDE]


def test_d1_ignores_cancelled_deleted_and_legacy_bookings():
    assert mi.check_d1(_clean(status="cancelled", paid_cash=5.0)) == []
    assert mi.check_d1(_clean(is_deleted=True, paid_cash=5.0)) == []
    legacy = {"_id": ObjectId(), "status": "completed", "total_amount": 500.0, "payment_status": "paid", "payment_method": "cash"}
    assert mi.check_booking(legacy) == []


def test_d2_stale_amount_due_and_status():
    f = mi.check_d2(_clean(amount_due=9.0))
    assert [x["code"] for x in f] == ["D2"] and f[0]["found"] == 9.0 and f[0]["expected"] == 0.0 and f[0]["fixable_to_received"]
    f = mi.check_d2(_clean(payment_status="pending"))
    assert f and f[0]["expected"] == "paid"
    assert mi.check_d2(_clean(status="cancelled", amount_due=50.0)) == []  # readers all show 0 for a cancelled booking


def test_d3_received_above_the_bill_is_a_decision_unless_a_refund_explains_it():
    over = _clean(total_amount=1800.0, amount_paid=1900.0, paid_cash=1900.0, captain_cash_collected=1900.0, platform_earning=600.0)
    assert any(f["code"] == "D3" and f["needs_decision"] for f in mi.check_booking(over))
    explained = dict(over, refund_due_amount=100.0)
    assert mi.check_d3(explained) == []
    assert mi.check_d3(dict(over, payment_status="refund_due")) == []


def test_d4_returned_more_than_collected():
    f = mi.check_d4(_clean(captain_cash_returned=1900.0))
    assert f and f[0]["severity"] == mi.DECIDE


def test_d4_skips_manager_done_jobs():
    assert mi.check_d4(_clean(completed_by_role="manager", captain_cash_collected=9999.0)) == []


def test_d5_earning_split_must_add_up():
    assert [f["code"] for f in mi.check_d5(_clean(platform_earning=599.0))] == ["D5"]
    assert mi.check_d5(_clean(completed_by_role="manager", captain_earning=0.0, platform_earning=1800.0)) == []
    assert mi.check_d5(_clean(completed_by_role="manager", captain_earning=100.0, platform_earning=1700.0))
    assert mi.check_d5(_clean(status="assigned", platform_earning=1.0)) == []


def test_d7_discount_parts():
    assert mi.check_d7(_clean(discount_amount=10.0, manager_discount=20.0))
    assert mi.check_d7(_clean(discount_amount=20.0, manager_discount=10.0, captain_discount=15.0))
    assert mi.check_d7(_clean(discount_amount=20.0, manager_discount=20.0, captain_discount=9.0)) == []


def test_d8_refund_due_is_bounded():
    assert mi.check_d8(_clean(refund_due_amount=9.0)) == []
    assert mi.check_d8(_clean(refund_due_amount=5000.0))
    assert mi.check_d8(_clean(refund_due_amount=-1.0))
    assert mi.check_d8(_clean(payment_status="refund_due"))  # status without an amount, booking still live
    assert mi.check_d8(_clean(payment_status="refund_due", status="cancelled")) == []


def test_d9_tip_bucket_and_share():
    ok = _clean(total_amount=1860.0, amount_paid=1860.0, paid_cash=1860.0, tip_amount=60.0, tip_method="cash", tip_captain_share=20.0,
                captain_cash_collected=1860.0, captain_earning=1220.0, platform_earning=640.0, captain_wallet_posted=1220.0 - 1860.0)
    assert mi.check_d9(ok) == []
    assert mi.check_d9(dict(ok, tip_captain_share=70.0))
    assert mi.check_d9(dict(ok, tip_method="online", paid_online=0.0))  # the tip is not in the online bucket
    assert mi.check_d9(_clean(tip_amount=0.0, tip_captain_share=5.0))


def test_d10_payroll_difference_is_a_decision():
    b = _clean(commission_captain_id="cap1", commission_paid_target_paise=100000, commission_posted_paise=100900)
    f = mi.check_d10(b)
    assert f and f[0]["needs_decision"] and f[0]["found"] == 1009.0 and f[0]["expected"] == 1000.0
    assert mi.check_d10(dict(b, commission_posted_paise=100000)) == []
    assert mi.check_d10(_clean()) == []


def test_d11_captain_wallet_posting_follows_the_target():
    assert mi.check_d11(_clean()) == []
    f = mi.check_d11(_clean(captain_wallet_posted=-1000.0))
    assert f and f[0]["fixable_to_received"] and f[0]["expected"] == -600.0
    assert mi.check_d11(_clean(captain_wallet_posted=1200.0), pays_earning=False)  # salary captain: only the cash owed counts
    assert mi.check_d11(_clean(captain_wallet_posted=None)) == []


# -- payroll done? -----------------------------------------------------------------------------------------------------

def test_payroll_done_reads_the_three_proofs():
    assert mi.payroll_done(_clean()) == []
    assert mi.payroll_done(_clean(commission_settled_by={"cap1": 5000})) == ["settled_on_booking:cap1"]
    assert mi.payroll_done(_clean(commission_settled_by={"cap1": 0})) == []
    rel = {"payroll_settlements": [{"captain_id": "cap1", "amount_paise": 500}, {"captain_id": "cap1", "amount_paise": -500}]}
    assert mi.payroll_done(_clean(), rel) == []  # settled then unsettled
    rel = {"payroll_settlements": [{"captain_id": "cap1", "amount_paise": 500}]}
    assert mi.payroll_done(_clean(), rel) == ["settlement:cap1"]
    rel = {"payroll_invoices": [{"status": "paid", "number": "INV-1"}, {"status": "void", "number": "INV-2"}]}
    assert mi.payroll_done(_clean(), rel) == ["invoice:INV-1"]


# -- X1–X9 -------------------------------------------------------------------------------------------------------------

def test_x1_captain_wallet_rows():
    b = _clean()
    rows = [{"booking_id": BID, "type": "credit", "amount": 1200.0}, {"booking_id": BID, "type": "debit", "amount": 1800.0}]
    assert mi.check_x1(b, {"wallet_transactions": rows}) == []
    # a hand-over posted under the same booking id is a receipt, not this booking's settlement
    rows.append({"booking_id": BID, "type": "credit", "amount": 600.0, "key": "cashrx:rx:cap1:abc"})
    assert mi.check_x1(b, {"wallet_transactions": rows}) == []
    f = mi.check_x1(b, {"wallet_transactions": rows[:1]})
    assert f and f[0]["code"] == "X1" and f[0]["fixable_to_received"]
    assert mi.check_x1(b, {}) == []


def test_x2_payroll_rows_and_the_paid_decision():
    b = _clean(commission_captain_id="cap1", commission_posted_paise=100000, commission_settled_by={"cap1": 100000})
    rows = [{"kind": "commission", "amount_paise": 100000, "captain_id": "cap1"}]
    assert mi.check_x2(b, {"payroll_ledger": rows}) == []
    f = mi.check_x2(b, {"payroll_ledger": rows + [{"kind": "commission_adjust", "amount_paise": -900, "captain_id": "cap1"}]})
    assert f and "Payroll Already Paid" in f[0]["message"] and f[0]["needs_decision"]


def test_x3_wallet_explains_wallet_applied_and_price_credits_are_bounded():
    b = _clean(wallet_applied=100.0, total_amount=1800.0, amount_paid=1700.0, paid_cash=1700.0, captain_cash_collected=1700.0)
    ok = [{"booking_id": BID, "kind": "booking_payment", "amount": -100.0}]
    assert mi.check_x3(b, {"customer_wallet_ledger": ok}) == []
    # a price cut gave 25 of the spent credit back: 125 spent, 100 still applied
    b25 = dict(b, wallet_applied=100.0)
    back = [{"booking_id": BID, "kind": "booking_payment", "amount": -125.0}, {"booking_id": BID, "kind": "price_reduced", "amount": 25.0}]
    assert mi.check_x3(b25, {"customer_wallet_ledger": back}) == []
    assert mi.check_x3(b, {"customer_wallet_ledger": []})
    bad = ok + [{"booking_id": BID, "kind": "price_reduced", "amount": 9000.0}]
    assert mi.check_x3(b, {"customer_wallet_ledger": bad})


def test_x4_cash_receipts_match_cash_returned():
    b = _clean(captain_cash_returned=1000.0)
    ok = [{"status": "active", "allocations": [{"booking_id": BID, "amount_paise": 100000}]}]
    assert mi.check_x4(b, {"cash_receipts": ok}) == []
    voided = ok + [{"status": "active", "void": {"by": "x"}, "allocations": [{"booking_id": BID, "amount_paise": 50000}]}]
    assert mi.check_x4(b, {"cash_receipts": voided}) == []
    assert mi.check_x4(b, {"cash_receipts": []})


def test_x5_x6_x7_x8_x9():
    b = _clean(paid_cash=0.0, paid_online=1800.0, payment_method="online", captain_cash_collected=0.0, captain_wallet_posted=1200.0)
    assert mi.check_x5(b, {"payment_orders": [{"status": "paid", "booking_ids": [BID], "amount_paise": 180000}]}) == []
    assert mi.check_x5(b, {"payment_orders": [{"status": "paid", "booking_ids": [BID], "amount_paise": 190000}]})
    assert mi.check_x5(b, {"payment_orders": [{"status": "paid", "booking_ids": [BID, "other"], "amount_paise": 999999}]}) == []  # a group order: unattributable
    b2 = _clean(paid_back_total=50.0)
    assert mi.check_x6(b2, {"customer_paybacks": [{"amount": 50.0}]}) == []
    assert mi.check_x6(b2, {"customer_paybacks": [{"amount": 30.0}]})
    snap = {"after": {"total": 1800.0, "amount_paid": 1800.0, "platform_earning": 600.0}}
    assert mi.check_x7(_clean(), {"last_adjustment": snap}) == []
    f = mi.check_x7(_clean(total_amount=1791.0, amount_paid=1791.0), {"last_adjustment": snap})
    assert f and f[0]["severity"] == mi.INFO
    plan = _clean(subscription_id="s1")
    assert mi.check_x8(plan, {"subscription": {"total_service_count": 4, "remaining_service_count": 2}}) == []
    assert mi.check_x8(plan, {"subscription": {"total_service_count": 4, "remaining_service_count": 9}})
    assert mi.check_x8(plan, {"subscription": None})
    f1 = _clean(franchise_posted_paise=5000)
    assert mi.check_x9(f1, {"franchise_ledger": [{"amount_paise": 5000}]}) == []
    assert mi.check_x9(f1, {"franchise_ledger": []})


def test_d6_bill_adjustment_row_is_info_only():
    assert mi.check_d6(_clean(), {"bill_adjustment": 0.0}) == []
    f = mi.check_d6(_clean(), {"bill_adjustment": 40.0})
    assert f and f[0]["severity"] == mi.INFO and not f[0]["needs_decision"]


def test_check_booking_full_combines_d_and_x():
    b = _clean(captain_cash_collected=1809.0, paid_cash=1800.0)
    got = mi.codes(mi.check_booking_full(b, {"bill_adjustment": 12.0, "customer_paybacks": [{"amount": 5.0}]}))
    assert {"D4", "D6", "X6"} <= set(got)


# -- not per booking ---------------------------------------------------------------------------------------------------

def test_wallet_coupon_and_plan_sale_checks():
    assert mi.check_customer_wallet({"balance": 50.0}, [{"amount": 100.0}, {"amount": -50.0}]) == []
    assert mi.check_customer_wallet({"balance": 60.0}, [{"amount": 100.0}, {"amount": -50.0}])
    assert mi.check_coupon_counter({"used_count": 3}, 3) == [] and mi.check_coupon_counter({"used_count": 3}, 2)
    assert mi.check_plan_sale({"amount_paid": 999.0}, [{"status": "paid", "amount_paise": 99900}, {"status": "created", "amount_paise": 5}]) == []
    assert mi.check_plan_sale({"amount_paid": 999.0}, [])


def test_every_check_is_pure_it_never_mutates_the_booking():
    b = _clean(captain_cash_collected=1809.0, tip_amount=10.0, refund_due_amount=3.0)
    before = dict(b)
    mi.check_booking_full(b, {"wallet_transactions": [], "payroll_ledger": [], "cash_receipts": []})
    assert b == before


# -- 12-21: the wallet credit still in the wallet, and the online amount nobody paid (production BK0230 / BK0231 / BK0221) ------------

def _d1(b, **related):
    return [f for f in mi.check_booking_full(b, related) if f["code"] == "D1"]


def test_a_credit_the_admin_already_took_back_is_no_longer_in_the_wallet():
    """+₹9 linked to the booking, later an UNLINKED −₹9 wallet adjustment: the balance is 0, so nothing is 'already credited'."""
    b = _clean(total_amount=1800.0, amount_paid=1800.0, paid_cash=1809.0, captain_cash_collected=1800.0, captain_cash_returned=0.0, discount_amount=9.0, manager_discount=9.0)
    rows = [{"booking_id": BID, "kind": "price_reduced", "amount": 9.0}]
    assert mi.wallet_credit_for(b, rows) == 9.0                      # balance unknown: the plain sum
    assert mi.wallet_credit_for(b, rows, 0.0) == 0.0                 # the admin took it back
    assert mi.wallet_credit_for(b, rows, 9.0) == 9.0                 # still there
    assert mi.wallet_credit_for(b, rows, 4.0) == 4.0                 # part of it is left
    assert mi.wallet_credit_for(b, rows, -80.0) == 0.0               # a debt is not a credit
    gone = _d1(b, customer_wallet_ledger=rows, customer_wallet_balance=0.0)
    assert len(gone) == 1 and gone[0]["severity"] == mi.FIX and gone[0]["fixable_to_received"] and "wallet" not in gone[0]["message"].lower()
    there = _d1(b, customer_wallet_ledger=rows, customer_wallet_balance=9.0)
    assert len(there) == 1 and there[0]["severity"] == mi.DECIDE and "Still Has ₹9 In Their Wallet" in there[0]["message"]


def test_an_online_amount_with_no_gateway_payment_can_be_lowered_but_only_as_a_decision():
    """BK0231: paid_online ₹1,017 typed by staff, bill ₹950, no paid gateway order — Fix (Lower Online Amount) AND Leave As It Is."""
    b = _clean(total_amount=950.0, amount_paid=950.0, paid_cash=0.0, paid_online=1017.0, payment_method="online", captain_cash_collected=0.0, captain_wallet_posted=0.0)
    f = _d1(b, customer_wallet_ledger=[], payment_orders=[], customer_wallet_balance=0.0)
    assert len(f) == 1 and f[0]["fixable_to_received"] and f[0]["needs_decision"] and f[0]["fix_label"] == "Lower Online Amount" and f[0]["online"]
    # a paid gateway order names the booking → real online money: a refund to decide, never a lowering
    paid = [{"status": "paid", "booking_id": BID, "amount_paise": 101700}]
    g = _d1(b, customer_wallet_ledger=[], payment_orders=paid, customer_wallet_balance=0.0)
    assert len(g) == 1 and not g[0]["fixable_to_received"] and g[0]["severity"] == mi.DECIDE
    # orders not loaded at all (a list row): no claim either way
    h = _d1(b, customer_wallet_ledger=[], customer_wallet_balance=0.0)
    assert not h[0]["fixable_to_received"]
    # a GROUP order that includes the booking also counts as gateway money
    grp = [{"status": "paid", "booking_ids": [BID, "other"], "amount_paise": 500000}]
    assert not _d1(b, customer_wallet_ledger=[], payment_orders=grp, customer_wallet_balance=0.0)[0]["fixable_to_received"]
