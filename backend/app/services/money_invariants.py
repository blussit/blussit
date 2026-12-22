"""
Money invariants — the things that must ALWAYS be true about one booking's money, as pure checks (no DB, no I/O).

docs/MONEY_SINGLE_SOURCE.md §2.1 (I1–I12) and §5.4 (D1–D11 over the booking row, X1–X9 over its rows in other tables).
Nothing here fixes anything and nothing here is imported at boot: it only SAYS what is wrong, so the admin "Money Check" chip,
the "Money Health" report, the cross-screen agreement test and (later) the backfill parity report all use one definition.

Every check returns findings shaped

    {"code": "D4", "severity": "info" | "fix" | "decide", "expected": ..., "found": ..., "message": "...",
     "fixable_to_received": bool,     # can be repaired by copying the booking's OWN received amount onto the other field
     "needs_decision": bool}          # money moved / pay changes / customer money: an admin has to choose

Reference rule (founder 12-20): the booking's own received amount — `bm.amount_paid_of(booking)` — is the truth; any other
field that disagrees is corrected TO it. When the reference itself is not consistent with the bill (D3), there is nothing safe
to copy, so it is "decide". All formulas are `booking_money`'s — nothing is re-implemented here.

  check_booking(booking)                    D1–D11, zero queries (a list page can run it on every row)
  check_booking_full(booking, related)      D + X1–X9 (+ D6) with the rows `related` carries (batched `$in` lookups, ≤ 9 per page)
  payroll_done(booking, related)            has this booking's commission already been paid / invoiced? (never touch it)
  check_customer_wallet / check_coupon_counter / check_plan_sale    I10 / I11 / I12 (not per booking)
"""
from __future__ import annotations

from app.services import booking_money as bm
from app.services.booking_money import EPSILON, r2

TOL = 0.01  # one paisa of float noise; money is stored as rupee floats rounded to 2 decimals

INFO, FIX, DECIDE = "info", "fix", "decide"

_COMMISSION_KINDS = frozenset({"commission", "commission_adjust"})


# ---------------------------------------------------------------------------------------------------------------------
# helpers


def _f(code, severity, expected, found, message, *, fixable=False, decide=False) -> dict:
    return {
        "code": code, "severity": severity, "expected": expected, "found": found, "message": message,
        "fixable_to_received": bool(fixable), "needs_decision": bool(decide or severity == DECIDE),
    }


def _inr(value) -> str:
    value = r2(value)
    return f"₹{value:,.0f}" if abs(value - round(value)) < EPSILON else f"₹{value:,.2f}"


def _id(booking: dict) -> str:
    return str((booking or {}).get("_id") or (booking or {}).get("id") or "")


def _dead(b: dict) -> bool:
    """Cancelled / deleted: the money readers all read zero due and nothing is collected any more."""
    return bool(b.get("is_deleted")) or b.get("status") == "cancelled"


def _terminal(b: dict) -> bool:
    return b.get("payment_status") in (bm.REFUND_DUE, bm.REFUNDED)


def _has_split(b: dict) -> bool:
    return b.get("paid_cash") is not None or b.get("paid_online") is not None


def _split(b: dict) -> tuple[float, float]:
    return r2(b.get("paid_cash")), r2(b.get("paid_online"))


# ---------------------------------------------------------------------------------------------------------------------
# D1–D11: the booking row alone — zero queries


_WALLET_CREDIT_KINDS = frozenset({"price_reduced", "overpayment", "adjustment"})  # "adjustment": an admin booking edit that lowers the price


def wallet_credit_for(booking: dict, rows: list[dict] | None, balance: float | None = None) -> float:
    """Money received for this booking that went to the customer's wallet as a credit for a price cut or an overpayment
    (never a discount: those are refund-due). The by-method money Finance counts still includes it — the cash really
    arrived — so it is the one legitimate gap between `paid_cash + paid_online` and `amount_paid` (I1 'wallet-credit
    exception').

    A credit an admin already took back (a later wallet adjustment that is not linked to the booking) is no longer in the
    wallet: what still sits there is `min(the credits linked to the booking, the customer's current wallet balance)`.
    `balance=None` = unknown (the plain sum, as before)."""
    bid = _id(booking)
    linked = r2(sum(float(r.get("amount") or 0) for r in rows or [] if r.get("booking_id") == bid and r.get("kind") in _WALLET_CREDIT_KINDS and float(r.get("amount") or 0) > 0))
    return remaining_wallet_credit(linked, balance)


def remaining_wallet_credit(linked: float, balance: float | None) -> float:
    """What of a booking's wallet credit is still in the customer's wallet (see `wallet_credit_for`)."""
    if balance is None:
        return r2(linked)
    return r2(min(linked, max(0.0, float(balance))))


def gateway_paid_for(b: dict, orders: list[dict] | None) -> float | None:
    """Rupees of PAID gateway orders that name this booking (alone or inside a group order). None = the orders were not loaded."""
    if orders is None:
        return None
    bid = _id(b)
    total = 0
    for o in orders:
        if o.get("status") != "paid":
            continue
        ids = set(o.get("booking_ids") or ()) | ({o["booking_id"]} if o.get("booking_id") else set())
        if bid in ids:
            total += int(o.get("amount_paise") or 0)
    return total / 100


def check_d1(b: dict, wallet_credit: float | None = None, gateway_paid: float | None = None) -> list[dict]:
    """I1 — `paid_cash + paid_online == amount_paid` plus the wallet credits given for it (the by-method money Finance counts
    equals what the booking received).

    From the row alone a surplus cannot be told apart from a price cut whose money went to the wallet, so it is only
    "info" (needs the booking's wallet rows — `check_booking_full` passes them). With the rows, what the wallet explains is
    subtracted and any remainder is a real break."""
    if _dead(b) or _terminal(b) or not _has_split(b):
        return []
    cash, online = _split(b)
    received = bm.amount_paid_of(b)
    # Money that really came in and is owed back (an overpayment, a price cut after payment) stays inside by-method money while
    # it is a refund due (`refund_due_held`); once an admin decided it moves to `refund_due_held_resolved` — either way it names
    # the gap between by-method money and what the booking received. (A discount's share is cut from by-method money at once.)
    explained = r2(b.get("refund_due_held")) + r2(b.get("refund_due_held_resolved"))
    diff = r2(cash + online - received - (wallet_credit or 0.0) - explained)
    if abs(diff) <= TOL:
        if wallet_credit and wallet_credit > TOL and cash + online - received - explained > TOL:
            # The wallet is the ONLY thing explaining the gap, and money no longer reaches the wallet by itself (founder rule 12-21):
            # a credit still sitting there is something to decide — take it back from the wallet, or leave it as it is.
            f = _f("D1", DECIDE, received, r2(cash + online),
                   f"The Customer Still Has {_inr(wallet_credit)} In Their Wallet For This Booking — Take It Back From Their Wallet Or Leave It")
            f["wallet_left"] = r2(wallet_credit)
            return [f]
        return []
    if diff > 0:
        if wallet_credit is None:
            return [_f("D1", INFO, received, r2(cash + online), f"Money Received By Method ({_inr(cash + online)}) Is {_inr(diff)} Above What The Booking Received ({_inr(received)}) — Check For A Wallet Credit")]
        # Recorded by method above what the booking received (a discount landed after the money was recorded — the ₹76 case).
        # The cash split can be lowered to the received amount; online money is never cut (that is a refund to decide).
        held = bm.captain_cash_held(b)
        handed_in = r2(b.get("captain_cash_returned"))
        if (
            cash + TOL >= diff and not bm.captain_wallet_exempt(b) and b.get("captain_id") and b.get("status") == "completed"
            and abs(r2(held - received) - diff) <= TOL and handed_in > r2(held - diff) + TOL
        ):
            # The customer paid `received`; the captain recorded `diff` more and (part of) it was already HANDED IN before a
            # discount landed. Nobody ever received that discount — so the cash, the captain's hand-in and its receipt all come
            # down to what was really paid (his wallet balance does not change). An explicit, admin-approved correction.
            f = _f("D1", FIX, r2(received + wallet_credit), r2(cash + online),
                   f"Cash Handed In ({_inr(held)}) Is More Than The Customer Paid ({_inr(received)})",
                   fixable=True, decide=True)
            f["fix_label"] = f"Correct Cash To {_inr(received)}"
            f["handed_in"] = diff
            return [f]
        if cash + TOL >= diff:
            return [_f("D1", FIX, r2(received + wallet_credit), r2(cash + online), f"Money Received By Method ({_inr(cash + online)}) Is {_inr(diff)} Above What The Booking Received ({_inr(received)})", fixable=True)]
        if gateway_paid is not None and gateway_paid <= TOL and cash + online + TOL >= diff:
            # The online figure was only typed by staff: no paid gateway order names this booking, so there is no online money to
            # refund. The admin may lower it to the received amount — their call, so it is a decision with a Fix AND Leave As It Is.
            f = _f("D1", FIX, r2(received + wallet_credit), r2(cash + online),
                   f"Online Money Recorded ({_inr(online)}) Is {_inr(diff)} Above What The Booking Received ({_inr(received)}) — No Gateway Payment Exists For It",
                   fixable=True, decide=True)
            f["fix_label"] = "Lower Online Amount"
            f["online"] = True
            return [f]
        return [_f("D1", DECIDE, r2(received + wallet_credit), r2(cash + online), f"Online Money Recorded ({_inr(online)}) Is Above The Received Amount ({_inr(received)}) — A Refund To Decide")]
    return [_f("D1", DECIDE, r2(received + (wallet_credit or 0.0)), r2(cash + online), f"Booking Shows {_inr(received)} Received But Only {_inr(cash + online)} Is Recorded By Method")]


def check_d2(b: dict) -> list[dict]:
    """I2 — stored `amount_due` / `payment_status` follow the amounts (`bm.amount_due`, `bm.status_for`)."""
    if _dead(b):
        return []
    out = []
    if b.get("amount_due") is not None:
        want = bm.amount_due(b)
        have = r2(b.get("amount_due"))
        if abs(want - have) > TOL:
            out.append(_f("D2", FIX, want, have, f"Amount Due Is Stored As {_inr(have)} But The Amounts Say {_inr(want)}", fixable=True))
    stored = b.get("payment_status")
    if stored in (bm.PENDING, bm.PARTIALLY_PAID, bm.PAID):
        want_status = bm.money_view(b)["payment_status"]
        if want_status != stored:
            out.append(_f("D2", FIX, want_status, stored, f"Payment Status Is '{stored}' But The Amounts Say '{want_status}'", fixable=True))
    return out


def check_d3(b: dict) -> list[dict]:
    """The reference itself must be consistent with the bill: received + wallet ≤ total unless a refund due explains it."""
    if _dead(b) or _terminal(b):
        return []
    paid, wallet, total = bm.amount_paid_of(b), bm.wallet_applied_of(b), bm.total_of(b)
    allowed = r2(total + r2(b.get("refund_due_amount")))
    if paid + wallet > allowed + TOL:
        return [_f("D3", DECIDE, allowed, r2(paid + wallet), f"Received ({_inr(paid)}) Plus Wallet ({_inr(wallet)}) Is Above The Bill ({_inr(total)}) — Overpayment Or Refund Due")]
    return []


def check_d4(b: dict) -> list[dict]:
    """I3 — the cash the captain holds follows what was received (₹1,809 vs ₹1,800)."""
    if _dead(b) or bm.captain_wallet_exempt(b):
        return []
    out = []
    held = bm.captain_cash_held(b)
    returned = r2(b.get("captain_cash_returned"))
    received = bm.amount_paid_of(b)
    if returned > held + TOL:
        out.append(_f("D4", DECIDE, held, returned, f"Cash Handed In ({_inr(returned)}) Is More Than The Captain Took ({_inr(held)})"))
    over = r2(held - received)
    if b.get("status") == "completed" and over > TOL:
        # What a repair may take off is only the part he still holds (cash already handed in is never touched).
        unreturned = r2(held - min(held, returned))
        fixable = over <= unreturned + TOL
        if not fixable and unreturned <= received + TOL:
            # What he still holds fits inside what was received: the surplus is cash he ALREADY HANDED IN before a later
            # discount lowered the bill (cash handed in is never rewritten). Nothing is wrong — it is named, not "fixed".
            out.append(_f("D4", INFO, received, held, f"Discount Given After Cash Was Handed In ({_inr(over)} More Cash Than The Booking Received)"))
        else:
            out.append(_f("D4", FIX if fixable else DECIDE, received, held, f"Captain Is Recorded Holding {_inr(held)} But The Booking Received {_inr(received)}", fixable=fixable))
    elif b.get("captain_cash_collected") is not None and b.get("paid_cash") is not None and held > r2(b.get("paid_cash")) + TOL:
        gap = r2(held - r2(b.get("paid_cash")))
        if returned + TOL >= gap:
            # The cash above what was received is cash he ALREADY HANDED IN before a later discount / price cut lowered the cash
            # received (cash handed in is never rewritten): named, not a break.
            out.append(_f("D4", INFO, r2(b.get("paid_cash")), held, f"Discount Given After Cash Was Handed In ({_inr(gap)} More Cash Than The Booking Received)"))
        else:
            out.append(_f("D4", DECIDE, r2(b.get("paid_cash")), held, f"Captain Is Recorded Holding {_inr(held)} But Only {_inr(b.get('paid_cash'))} Cash Was Received"))
    return out


def check_d5(b: dict) -> list[dict]:
    """I4 — `captain_earning + platform_earning == total_amount` (captain jobs); a manager-done job has no captain earning."""
    if _dead(b) or b.get("status") != "completed" or b.get("platform_earning") is None:
        return []
    total, cap, plat = bm.total_of(b), r2(b.get("captain_earning")), r2(b.get("platform_earning"))
    if bm.captain_wallet_exempt(b):
        if cap > TOL:
            return [_f("D5", DECIDE, 0.0, cap, f"A Job Without A Captain Pay Has A Captain Earning Of {_inr(cap)}")]
        if abs(plat - total) > TOL:
            return [_f("D5", DECIDE, total, plat, f"Platform Earning ({_inr(plat)}) Differs From The Bill ({_inr(total)})")]
        return []
    if abs(cap + plat - total) > TOL:
        return [_f("D5", DECIDE, total, r2(cap + plat), f"Captain ({_inr(cap)}) Plus Platform ({_inr(plat)}) Is Not The Bill ({_inr(total)})")]
    return []


def check_d7(b: dict) -> list[dict]:
    """I8 — `captain_discount ≤ manager_discount ≤ discount_amount`."""
    cap, mgr, shown = r2(b.get("captain_discount")), r2(b.get("manager_discount")), r2(b.get("discount_amount"))
    out = []
    if mgr > shown + TOL:
        out.append(_f("D7", DECIDE, shown, mgr, f"Manager Discount ({_inr(mgr)}) Is More Than The Discount Shown ({_inr(shown)})"))
    if cap > mgr + TOL:
        out.append(_f("D7", DECIDE, mgr, cap, f"Captain Discount ({_inr(cap)}) Is More Than The Manager Discount ({_inr(mgr)})"))
    return out


def check_d8(b: dict) -> list[dict]:
    """I9 — a refund due is a real, bounded amount: 0 ≤ refund_due_amount ≤ what the customer paid; the 'refund_due' status on a
    live booking needs an amount."""
    out = []
    rd = r2(b.get("refund_due_amount"))
    if rd < -TOL:
        out.append(_f("D8", DECIDE, 0.0, rd, f"Refund Due Is Negative ({_inr(rd)})"))
    paid = bm.paid_by_customer(b)
    if rd > paid + TOL:
        out.append(_f("D8", DECIDE, paid, rd, f"Refund Due ({_inr(rd)}) Is More Than The Customer Paid ({_inr(paid)})"))
    if b.get("payment_status") == bm.REFUND_DUE and not _dead(b) and rd <= TOL:
        out.append(_f("D8", DECIDE, "an amount", rd, "Status Says Refund Due But No Refund Amount Is Recorded"))
    return out


def check_d9(b: dict) -> list[dict]:
    """I7 — the tip is counted once, in the bucket of its method; the captain's share cannot exceed it."""
    tip = r2(b.get("tip_amount"))
    out = []
    if tip <= TOL:
        if r2(b.get("tip_captain_share")) > TOL:
            out.append(_f("D9", FIX, 0.0, r2(b.get("tip_captain_share")), "A Captain Tip Share Is Recorded But There Is No Tip", fixable=True))
        return out
    share = r2(b.get("tip_captain_share"))
    if share > tip + TOL:
        out.append(_f("D9", DECIDE, tip, share, f"Captain Tip Share ({_inr(share)}) Is More Than The Tip ({_inr(tip)})"))
    if tip > bm.total_of(b) + TOL and not _dead(b):
        out.append(_f("D9", DECIDE, bm.total_of(b), tip, f"Tip ({_inr(tip)}) Is More Than The Whole Bill ({_inr(bm.total_of(b))})"))
    if _has_split(b) and not _dead(b) and not _terminal(b):
        cash, online = _split(b)
        bucket_name = "paid_online" if b.get("tip_method") == "online" else "paid_cash"
        bucket = online if bucket_name == "paid_online" else cash
        if bucket + TOL < tip:
            out.append(_f("D9", FIX, tip, bucket, f"The {_inr(tip)} Tip Is Not In The {'Online' if bucket_name == 'paid_online' else 'Cash'} Money ({_inr(bucket)})", fixable=True))
    return out


def check_d10(b: dict) -> list[dict]:
    """I6 — payroll is in step: the commission target equals what was posted (a paid booking's difference shows here)."""
    if b.get("commission_paid_target_paise") is None or not b.get("commission_captain_id"):
        return []
    target, posted = int(b.get("commission_paid_target_paise") or 0), int(b.get("commission_posted_paise") or 0)
    if target == posted:
        return []
    return [_f("D10", DECIDE, target / 100, posted / 100, f"Commission Posted ({_inr(posted / 100)}) Differs From What The Booking Now Earns ({_inr(target / 100)})", decide=True)]


def check_d11(b: dict, *, pays_earning: bool = True) -> list[dict]:
    """I5 (field half) — the captain-wallet amount posted equals the target (earning once done − cash he holds)."""
    if b.get("captain_wallet_posted") is None or _dead(b):
        return []
    want, have = bm.captain_wallet_target(b, pays_earning=pays_earning), r2(b.get("captain_wallet_posted"))
    if abs(want - have) <= TOL:
        return []
    return [_f("D11", FIX, want, have, f"Captain Wallet Posted {_inr(have)} For This Booking, It Should Be {_inr(want)}", fixable=True)]


# A captain normally collects right after finishing the wash, so a completed booking is only "payment due" worth a flag after this.
COMPLETED_UNPAID_GRACE_MINUTES = 30


def _minutes_since(value, now=None) -> float | None:
    """Minutes since a stored datetime (Mongo hands back naive UTC; the app writes aware IST) — None when unknown."""
    if not value:
        return None
    from datetime import datetime, timezone

    if getattr(value, "tzinfo", None) is None:
        value = value.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - value).total_seconds() / 60


def check_d12(b: dict) -> list[dict]:
    """A booking that is COMPLETED but still owes money, a while after it was completed: nobody recorded the payment. It is never
    fixed automatically — the person who knows (the captain, the manager) must say whether the money was taken."""
    if _dead(b) or b.get("status") != "completed" or _terminal(b):
        return []
    due = bm.amount_due(b)
    if due <= TOL:
        return []
    age = _minutes_since(b.get("completed_at") or b.get("closed_at"))
    if age is not None and age < COMPLETED_UNPAID_GRACE_MINUTES:
        return []  # (no timestamp at all on an old row = long ago: flag it)
    return [_f("D12", DECIDE, 0.0, r2(due), f"Completed But {_inr(due)} Is Still Due — No Payment Recorded", decide=True)]


def check_booking(b: dict, *, pays_earning: bool = True) -> list[dict]:
    """D1–D12 over the booking row. Zero queries — safe on every row of a list page. D6 needs the catalogue (see
    `check_booking_full`)."""
    b = b or {}
    out: list[dict] = []
    for fn in (check_d1, check_d2, check_d3, check_d4, check_d5, check_d7, check_d8, check_d9, check_d10, check_d12):
        out.extend(fn(b))
    out.extend(check_d11(b, pays_earning=pays_earning))
    return out


# ---------------------------------------------------------------------------------------------------------------------
# payroll done?


def payroll_done(booking: dict, related: dict | None = None) -> list[str]:
    """Reasons this booking's commission is already paid / invoiced ([] = still open). `related` may carry
    `payroll_settlements` (rows for the booking: `{captain_id, amount_paise}`) and `payroll_invoices` (paid / issued invoices
    that have a line for it). A paid booking is never rewritten: the admin adds a new dated entry."""
    related = related or {}
    reasons = [f"settled_on_booking:{cid}" for cid, paise in ((booking or {}).get("commission_settled_by") or {}).items() if int(paise or 0) > 0]
    net: dict[str, int] = {}
    for row in related.get("payroll_settlements") or []:
        net[row.get("captain_id")] = net.get(row.get("captain_id"), 0) + int(row.get("amount_paise") or 0)
    reasons += [f"settlement:{cid}" for cid, paise in net.items() if paise > 0]
    for inv in related.get("payroll_invoices") or []:
        if inv.get("status") in ("paid", "issued"):
            reasons.append(f"invoice:{inv.get('number')}")
    return reasons


# ---------------------------------------------------------------------------------------------------------------------
# X1–X9: the booking against its rows in other tables (rows are preloaded by the caller with batched `$in` lookups)


def check_x1(b: dict, related: dict) -> list[dict]:
    """I5 — Σ captain `wallet_transactions` for the booking == `captain_wallet_posted`. (Cash hand-overs post under the same
    booking id with a `cashrx:` key: a receipt, not this booking's settlement — excluded.)"""
    rows = related.get("wallet_transactions")
    if rows is None or _dead(b) or bm.captain_wallet_exempt(b):
        return []
    bid = _id(b)
    total = 0.0
    for r in rows:
        if r.get("booking_id") not in (None, bid) or str(r.get("key") or "").startswith("cashrx:"):
            continue
        amount = abs(float(r.get("amount") or 0))
        total += amount if r.get("type") == "credit" else -amount if r.get("type") == "debit" else 0.0
    posted = bm.captain_wallet_posted(b)
    if abs(r2(total) - posted) <= TOL:
        return []
    return [_f("X1", FIX, posted, r2(total), f"Captain Wallet Rows Add Up To {_inr(total)} But The Booking Says {_inr(posted)} Was Posted", fixable=True)]


def check_x2(b: dict, related: dict) -> list[dict]:
    """I6 — Σ commission rows in `payroll_ledger` for the booking == `commission_posted_paise`; says whether payroll is done."""
    rows = related.get("payroll_ledger")
    if rows is None or not b.get("commission_captain_id"):
        return []
    posted = int(b.get("commission_posted_paise") or 0)
    total = sum(int(r.get("amount_paise") or 0) for r in rows if r.get("kind") in _COMMISSION_KINDS and r.get("captain_id") in (None, b.get("commission_captain_id")))
    if total == posted:
        return []
    done = payroll_done(b, related)
    msg = f"Payroll Rows Add Up To {_inr(total / 100)} But The Booking Says {_inr(posted / 100)} Was Posted"
    if done:
        msg = "Needs Your Decision: Payroll Already Paid — Add A Correction Entry? " + msg
    return [_f("X2", DECIDE, posted / 100, total / 100, msg, decide=True)]


def check_x3(b: dict, related: dict) -> list[dict]:
    """The customer wallet explains `wallet_applied`, and no wallet credit came from a discount path. Wallet credit spent at
    creation (`booking_payment` rows) can later be given back by a price cut (`price_reduced`), so the spent total may exceed
    what is still applied by at most the credits returned."""
    rows = related.get("customer_wallet_ledger")
    if rows is None or _dead(b):
        return []
    bid = _id(b)
    mine = [r for r in rows if r.get("booking_id") == bid]
    spent = -sum(float(r.get("amount") or 0) for r in mine if r.get("kind") == "booking_payment")
    credits = sum(float(r.get("amount") or 0) for r in mine if r.get("kind") in _WALLET_CREDIT_KINDS and float(r.get("amount") or 0) > 0)
    applied = bm.wallet_applied_of(b)
    out = []
    gap = r2(spent - applied)
    # Wallet money spent on the booking that a discount later took off the bill is a refund due (settled by hand), not a ledger row.
    slack = r2(credits + r2(b.get("refund_due_amount")))
    if gap > slack + TOL and gap > TOL:
        out.append(_f("X3", INFO, applied, r2(spent), f"Wallet Rows Show {_inr(spent)} Spent On This Booking But Only {_inr(applied)} Is Applied — Given Back By Hand"))
    elif gap < -TOL:
        out.append(_f("X3", DECIDE, applied, r2(spent), f"Wallet Rows Show Only {_inr(spent)} Spent On This Booking But It Says {_inr(applied)} Is Applied"))
    if credits > bm.paid_by_customer(b) + TOL:
        out.append(_f("X3", DECIDE, bm.paid_by_customer(b), r2(credits), f"Wallet Was Credited {_inr(credits)} For Price Cuts, More Than The Customer Paid ({_inr(bm.paid_by_customer(b))})"))
    return out


def check_x4(b: dict, related: dict) -> list[dict]:
    """Σ active cash receipts' allocations for the booking == `captain_cash_returned`."""
    receipts = related.get("cash_receipts")
    if receipts is None or bm.captain_wallet_exempt(b):
        return []
    bid, total = _id(b), 0
    for rc in receipts:
        if rc.get("status") not in (None, "active") or rc.get("void"):
            continue
        total += sum(int(a.get("amount_paise") or 0) for a in rc.get("allocations") or [] if a.get("booking_id") == bid)
    have = bm.r2(b.get("captain_cash_returned"))
    if abs(total / 100 - have) <= TOL:
        return []
    return [_f("X4", DECIDE, have, total / 100, f"Cash Receipts Add Up To {_inr(total / 100)} But The Booking Says {_inr(have)} Was Handed In")]


def check_x5(b: dict, related: dict) -> list[dict]:
    """Σ paid single-booking `payment_orders` ≤ `paid_online` (gateway money is recorded on the booking)."""
    orders = related.get("payment_orders")
    if orders is None:
        return []
    bid = _id(b)
    total = 0
    for o in orders:
        if o.get("status") != "paid":
            continue
        ids = list(o.get("booking_ids") or ([o["booking_id"]] if o.get("booking_id") else []))
        if ids == [bid]:
            total += int(o.get("amount_paise") or 0)
    online = r2(b.get("paid_online"))
    if total / 100 > online + TOL and not _dead(b):
        # Proven by the gateway: the booking is paid, the paid order equals what it says it received, and no cash/online split
        # was ever recorded on it (older bookings paid through a link before the split existed). Finance counts by-method money,
        # so this ₹ is missing from "Money Received" — recording it as received online is safe and needs no decision.
        no_split = r2(b.get("paid_cash")) + online <= TOL
        if no_split and abs(total / 100 - bm.amount_paid_of(b)) <= TOL and bm.amount_paid_of(b) > TOL:
            return [_f("X5", FIX, total / 100, online,
                       f"Gateway Order Paid {_inr(total / 100)} And The Booking Is Paid, But The Online Amount Was Never Recorded", fixable=True)]
        return [_f("X5", DECIDE, total / 100, online, f"Gateway Orders Paid {_inr(total / 100)} But The Booking Records {_inr(online)} Online")]
    return []


def check_x6(b: dict, related: dict) -> list[dict]:
    """Σ `customer_paybacks` for the booking == `paid_back_total`."""
    rows = related.get("customer_paybacks")
    if rows is None:
        return []
    bid = _id(b)
    total = r2(sum(float(r.get("amount") or 0) for r in rows if r.get("booking_id") in (None, bid)))
    have = r2(b.get("paid_back_total"))
    if abs(total - have) <= TOL:
        return []
    return [_f("X6", DECIDE, have, total, f"Payback Rows Add Up To {_inr(total)} But The Booking Says {_inr(have)}")]


def check_x7(b: dict, related: dict) -> list[dict]:
    """The last history row's `after` snapshot equals the booking now (someone changed it outside the service)."""
    row = related.get("last_adjustment")
    after = (row or {}).get("after")
    if not after:
        return []
    view = bm.money_view(b)
    # Only what the history writer itself owns. Payment fields (amount_paid, wallet, due, status) move with every normal payment
    # that lands AFTER the last edit — comparing them flagged almost every completed booking.
    now = {
        "total": view["total"], "manager_discount": r2(b.get("manager_discount")), "platform_earning": r2(b.get("platform_earning")),
        "tip_amount": r2(b.get("tip_amount")),
    }
    diffs = [k for k, v in after.items() if k in now and (abs(float(now[k]) - float(v)) > TOL if isinstance(v, (int, float)) else now[k] != v)]
    if not diffs:
        return []
    return [_f("X7", INFO, {k: after[k] for k in diffs}, {k: now[k] for k in diffs}, f"Changed Since Its Last History Row ({', '.join(diffs)})")]


def check_x8(b: dict, related: dict) -> list[dict]:
    """A plan booking points at a real plan whose counters make sense."""
    if not b.get("subscription_id") or _dead(b) or "subscription" not in related:
        return []
    sub = related.get("subscription")
    if not sub:
        return [_f("X8", DECIDE, "a plan", None, "This Booking Uses A Plan That Cannot Be Found")]
    total, left = int(sub.get("total_service_count") or 0), int(sub.get("remaining_service_count") or 0)
    if left < 0 or (total and left > total):
        return [_f("X8", DECIDE, f"0 to {total}", left, f"Plan Has {left} Washes Left Of {total}")]
    return []


def check_x9(b: dict, related: dict) -> list[dict]:
    """Σ `franchise_ledger` rows for the booking == `franchise_posted_paise` (franchise centers only)."""
    rows = related.get("franchise_ledger")
    if rows is None or b.get("franchise_posted_paise") is None:
        return []
    total = sum(int(r.get("amount_paise") or 0) for r in rows if r.get("booking_id") in (None, _id(b)))
    posted = int(b.get("franchise_posted_paise") or 0)
    if total == posted:
        return []
    return [_f("X9", DECIDE, posted / 100, total / 100, f"Franchise Rows Add Up To {_inr(total / 100)} But The Booking Says {_inr(posted / 100)}")]


def check_d6(b: dict, related: dict) -> list[dict]:
    """The itemised bill adds up without an 'adjustment' row (the caller passes `bill_adjustment`, the figure `_bill_view`
    computes from the live catalogue)."""
    adj = related.get("bill_adjustment")
    if adj is None or abs(float(adj)) < 0.5:
        return []
    return [_f("D6", INFO, 0.0, r2(adj), f"The Bill Has An Unexplained {_inr(adj)} Row — A Catalogue Price Moved Or The Total Was Edited By Hand")]


def check_booking_full(b: dict, related: dict | None = None, *, pays_earning: bool = True) -> list[dict]:
    """D1–D11 plus whatever X-checks the preloaded `related` rows allow."""
    related = related or {}
    out = check_booking(b, pays_earning=pays_earning)
    if "customer_wallet_ledger" in related:
        out = [f for f in out if f["code"] != "D1"] + check_d1(
            b, wallet_credit_for(b, related["customer_wallet_ledger"], related.get("customer_wallet_balance")),
            gateway_paid_for(b, related.get("payment_orders")),
        )
    out.extend(check_d6(b, related))
    for fn in (check_x1, check_x2, check_x3, check_x4, check_x5, check_x6, check_x7, check_x8, check_x9):
        out.extend(fn(b, related))
    return out


def codes(findings: list[dict]) -> list[str]:
    return sorted({f["code"] for f in findings})


# ---------------------------------------------------------------------------------------------------------------------
# I10–I12: not per booking


def check_customer_wallet(wallet: dict | None, ledger_rows: list[dict]) -> list[dict]:
    """I10 — a customer's wallet balance == Σ of its ledger rows (signed)."""
    have = r2((wallet or {}).get("balance"))
    total = r2(sum(float(r.get("amount") or 0) for r in ledger_rows or []))
    if abs(have - total) <= TOL:
        return []
    return [_f("I10", DECIDE, total, have, f"Customer Wallet Shows {_inr(have)} But Its Rows Add Up To {_inr(total)}")]


def check_coupon_counter(coupon: dict | None, usage_rows: int) -> list[dict]:
    """I11 — a coupon's `used` counter == the number of usage rows."""
    used = int((coupon or {}).get("used_count", (coupon or {}).get("used", 0)) or 0)
    if used == int(usage_rows):
        return []
    return [_f("I11", DECIDE, int(usage_rows), used, f"Coupon Counter Says {used} Uses But {usage_rows} Were Recorded")]


def check_plan_sale(sale: dict | None, orders: list[dict]) -> list[dict]:
    """I12 — a plan sale's amount paid == Σ its paid `payment_orders`."""
    paid = r2((sale or {}).get("amount_paid"))
    total = r2(sum(int(o.get("amount_paise") or 0) for o in orders or [] if o.get("status") == "paid") / 100)
    if abs(paid - total) <= TOL:
        return []
    return [_f("I12", DECIDE, total, paid, f"Plan Sale Shows {_inr(paid)} Paid But Gateway Orders Add Up To {_inr(total)}")]
