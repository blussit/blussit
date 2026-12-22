"""
What a booking costs, what was paid and what is still due — pure helpers,
no I/O (spec docs/FEATURE_PLAN_WALLET_EDITS_PLANS_2026-10-07.md §1.5).

Booking money fields:
  total_amount      what the visit costs: services + travel + anything
                    carried from the wallet (wallet_due_carried) + on-site
                    add-ons + legacy cancellation_charge
  wallet_applied    customer-wallet credit spent on it at creation
  amount_paid       money received for it (online, QR, cash) — capped at
                    what it costs; anything beyond goes to the wallet
  amount_due        max(0, total − wallet_applied − amount_paid)
  payment_status    pending | partially_paid | paid | refund_due | refunded

Bookings written before the wallet existed carry none of the new fields:
`amount_paid` is then the whole total when the booking was paid (or its
money is owed back / returned) and 0 otherwise, `wallet_applied` is 0.
Every reader goes through these helpers, so an old booking never needs a
migration to read correctly (`backfill_booking_money` in money_service
materialises the fields anyway, once, so `$inc` has a base).

The captain wallet nets, per booking, to
    captain_earning (once the job is completed) − cash the captain holds
and `captain_wallet_posted` records how much of that is already posted —
see MoneyService.settle_captain_wallet.
"""
from __future__ import annotations

CASH = "cash"
ONLINE = "online"

PENDING = "pending"
PARTIALLY_PAID = "partially_paid"
PAID = "paid"
REFUND_DUE = "refund_due"
REFUNDED = "refunded"

# A stored status that is not derived from the amounts: the money went back
# (or is owed back) — the booking was cancelled or deleted.
_TERMINAL = frozenset({REFUND_DUE, REFUNDED})
# Legacy statuses that meant "the whole total was received".
_LEGACY_RECEIVED = frozenset({PAID, REFUND_DUE, REFUNDED})

EPSILON = 0.004


def r2(value) -> float:
    """Rupees to 2 decimals (money is stored as rupee floats)."""
    try:
        return round(float(value or 0) + 0.0, 2)
    except (TypeError, ValueError):
        return 0.0


def paise(value) -> int:
    return int(round(float(value or 0) * 100))


def total_of(booking: dict) -> float:
    return r2((booking or {}).get("total_amount"))


def wallet_applied_of(booking: dict) -> float:
    return r2((booking or {}).get("wallet_applied"))


def amount_paid_of(booking: dict) -> float:
    """Money received for this booking (applied to it). A booking from
    before partial payments (no `amount_paid`) received its whole total iff
    it was paid. A stored "paid" always means fully paid: the money paths
    here keep the status in step with the amounts, and a path that only
    flips the status (a manager closing a job out as paid) means the whole
    remainder was collected."""
    booking = booking or {}
    stored = r2(booking.get("amount_paid")) if booking.get("amount_paid") is not None else 0.0
    if booking.get("payment_status") in _LEGACY_RECEIVED:
        return max(stored, max(0.0, r2(total_of(booking) - wallet_applied_of(booking))))
    return stored


def status_for(total, wallet_applied, amount_paid) -> str:
    """pending (nothing paid, something due) · partially_paid (something
    paid, something still due) · paid (nothing due)."""
    due = r2(float(total or 0) - float(wallet_applied or 0) - float(amount_paid or 0))
    if due <= EPSILON:
        return PAID
    return PARTIALLY_PAID if float(amount_paid or 0) > EPSILON else PENDING


def amount_due(booking: dict) -> float:
    """What is still to be collected for this booking. Nothing on a booking
    whose money was already returned/owed back, or that was cancelled."""
    booking = booking or {}
    if booking.get("payment_status") in _TERMINAL or booking.get("status") == "cancelled" or booking.get("is_deleted"):
        return 0.0
    return max(0.0, r2(total_of(booking) - wallet_applied_of(booking) - amount_paid_of(booking)))


def money_view(booking: dict) -> dict:
    """{"total", "wallet_applied", "amount_paid", "amount_due",
    "payment_status"} — the one shape every screen and path reads."""
    booking = booking or {}
    total = total_of(booking)
    applied = wallet_applied_of(booking)
    paid = amount_paid_of(booking)
    stored = booking.get("payment_status")
    if stored in _TERMINAL:
        status = stored
        due = 0.0
    else:
        status = status_for(total, applied, paid)
        due = amount_due(booking)
    return {
        "total": total,
        "wallet_applied": applied,
        "amount_paid": paid,
        "amount_due": due,
        "payment_status": status,
        "wallet_due_carried": r2(booking.get("wallet_due_carried")),
    }


def owes(booking: dict) -> bool:
    return amount_due(booking) > EPSILON


def is_paid(booking: dict) -> bool:
    """Fully paid (nothing due) — refund states are not "paid"."""
    return money_view(booking)["payment_status"] == PAID


# -- what a cancellation returns -------------------------------------------


def refundable(booking: dict) -> float:
    """What cancelling this booking gives back to the wallet before any
    charge: everything received + the wallet credit it spent — minus a
    carried previous balance that was already settled (credited back to
    the wallet when it was paid: that money paid an old debt, not this
    booking). Nothing for a booking whose money already went back."""
    booking = booking or {}
    if booking.get("payment_status") in _TERMINAL or booking.get("cancel_money_settled"):
        return 0.0
    back = amount_paid_of(booking) + wallet_applied_of(booking)
    if booking.get("wallet_due_cleared"):
        back -= r2(booking.get("wallet_due_carried"))
    return max(0.0, r2(back))


def paid_by_customer(booking: dict) -> float:
    """What the customer paid for this booking — money received plus the
    wallet credit it spent, less a carried previous balance that was settled
    with it (that money paid an old debt). The ceiling for everything a
    manager may pay back for it (MONEY-2). A booking cancelled to the
    wallet: exactly what went back (`refunded_amount`, before any charge)."""
    booking = booking or {}
    if booking.get("refunded_to") == "wallet" and booking.get("refunded_amount") is not None:
        return max(0.0, r2(booking["refunded_amount"]))
    if booking.get("status") == "cancelled" and booking.get("amount_paid") is not None:
        # Its stored status says "refunded", which reads as "the whole total
        # was received" — the stored amount is what actually came in.
        paid = r2(booking["amount_paid"])
    else:
        paid = amount_paid_of(booking)
    paid += wallet_applied_of(booking)
    if booking.get("wallet_due_cleared"):
        paid -= r2(booking.get("wallet_due_carried"))
    return max(0.0, r2(paid))


# -- captain wallet --------------------------------------------------------


def captain_wallet_exempt(booking: dict) -> bool:
    """No captain is paid through the wallet for this booking: nobody did
    it as a captain, or a manager closed it out / logged it."""
    booking = booking or {}
    return not booking.get("captain_id") or booking.get("completed_by_role") == "manager"


def captain_cash_held(booking: dict) -> float:
    """Cash for this booking that its captain took from the customer."""
    booking = booking or {}
    if booking.get("captain_cash_collected") is not None:
        return r2(booking["captain_cash_collected"])
    # Legacy: cash settled at completion ("cash"), or collected afterwards
    # by the same captain through captain_collect_cash.
    if booking.get("wallet_settled_as") == "cash":
        return total_of(booking)
    if (
        booking.get("payment_method") == "cash"
        and booking.get("payment_status") in _LEGACY_RECEIVED
        and booking.get("cash_collected_by")
        and booking.get("cash_collected_by") == booking.get("captain_id")
    ):
        return total_of(booking)
    return 0.0


def captain_wallet_target(booking: dict, *, pays_earning: bool = True) -> float:
    """Where this booking should leave its captain's wallet: his earning
    once the job is done, minus the cash he holds for the platform.
    `pays_earning=False` (a salary / commission captain, §7.13 D2): the
    per-job earning credit is off — his pay comes from the payroll ledger —
    but the cash he holds is still owed to the business."""
    booking = booking or {}
    if captain_wallet_exempt(booking):
        return 0.0
    earned = r2(booking.get("captain_earning")) if booking.get("status") == "completed" and pays_earning else 0.0
    return r2(earned - captain_cash_held(booking))


def commission_base_paise(booking: dict) -> int:
    """The service value a captain's commission (and a franchise partner's
    share) is a cut of (§7.13 D4): what the customer was billed for the
    SERVICE after real discounts — a coupon / offer / manager discount comes
    off, but a plan's waiver does not (a plan wash still earns on its list
    value) — and never the tip, a carried previous balance, the customer's
    distance charge, a legacy cancellation charge or tax. Whole paise."""
    booking = booking or {}
    base = (
        r2(booking.get("total_amount")) - r2(booking.get("tip_amount")) - r2(booking.get("wallet_due_carried"))
        - r2(booking.get("travel_charge")) - r2(booking.get("cancellation_charge")) - r2(booking.get("tax_amount"))
    )
    if booking.get("subscription_id"):
        base += max(0.0, r2(booking.get("discount_amount")) - r2(booking.get("manager_discount")))
    return max(0, paise(base))


def plan_covered_base_paise(booking: dict) -> int:
    """The list value of the wash a plan / pass covered on this booking
    (§7.14): what `commission_base_paise` adds back for a plan booking. 0 for
    a normal paid booking. A plan wash's commission is decided by the manager,
    never computed from this."""
    booking = booking or {}
    if not booking.get("subscription_id"):
        return 0
    return max(0, paise(max(0.0, r2(booking.get("discount_amount")) - r2(booking.get("manager_discount")))))


def captain_wallet_posted(booking: dict) -> float:
    """What was already posted to the captain's wallet for this booking.
    Bookings settled by the old completion code (wallet_settled_as) carry
    no `captain_wallet_posted`: it is inferred from how they settled."""
    booking = booking or {}
    if booking.get("captain_wallet_posted") is not None:
        return r2(booking["captain_wallet_posted"])
    if not booking.get("wallet_settled") or not booking.get("wallet_settled_as") or captain_wallet_exempt(booking):
        return 0.0
    earning = r2(booking.get("captain_earning"))
    if booking.get("wallet_settled_as") == "cash":
        return r2(earning - total_of(booking))
    # "credit": the earning went in; a later doorstep cash collection by the
    # same captain debited the whole total.
    return r2(earning - captain_cash_held(booking))


# -- how the money was received ---------------------------------------------


def received_by_method(booking: dict) -> tuple[float, float]:
    """(cash, online) received for this booking — for collections. Legacy
    bookings: the whole total under their payment method when paid."""
    booking = booking or {}
    if booking.get("paid_cash") is not None or booking.get("paid_online") is not None:
        return r2(booking.get("paid_cash")), r2(booking.get("paid_online"))
    if booking.get("amount_paid") is None and booking.get("payment_status") in _LEGACY_RECEIVED:
        total = amount_paid_of(booking)
        if booking.get("payment_method") == CASH:
            return total, 0.0
        if booking.get("payment_method") in (ONLINE, "online_placeholder", "subscription"):
            return 0.0, total
    return 0.0, 0.0


def tip_bucket(booking: dict) -> tuple[str, float]:
    """(the received-money bucket the tip sits in — "paid_cash" | "paid_online", the tip in rupees). A tip is received
    money (tip_method cash by default) and is never a discountable part of the bill's service money."""
    booking = booking or {}
    amount = r2(booking.get("tip_amount"))
    return ("paid_online" if booking.get("tip_method") == ONLINE else "paid_cash"), max(0.0, amount)


def tip_current_bucket(booking: dict) -> str:
    """Where this booking's CURRENT tip is counted: "paid_cash" | "paid_online". A tip saved before `tip_method` existed
    sits in the job's payment-method bucket (the old rule) until `backfill_booking_money` moves it to cash."""
    booking = booking or {}
    method = booking.get("tip_method")
    if method is None:
        method = "cash" if booking.get("payment_method") == CASH else "online"
    return "paid_online" if method == ONLINE else "paid_cash"


def move_tip_buckets(booking: dict, old_tip: float, new_tip: float, new_method: str | None) -> tuple[float, float]:
    """(paid_cash, paid_online) after the tip changes from `old_tip` (in its current bucket) to `new_tip` handed over by
    `new_method` — the ONE place a tip moves between the two received-money buckets (was written twice: the tip intent
    and the admin edit). Whole-rupee cleaned (r2) but NOT clamped at zero: a caller that must refuse a negative bucket
    (admin edit) checks it; one that must never store a negative (the tip intent) clamps."""
    booking = booking or {}
    cash, online = received_by_method(booking)
    if booking.get("paid_cash") is None and booking.get("paid_online") is None:
        # Written before the per-method fields: everything it received sits under its payment method.
        received = amount_paid_of(booking)
        cash, online = (received, 0.0) if booking.get("payment_method") == CASH else (0.0, received)
    buckets = {"paid_cash": cash, "paid_online": online}
    current = tip_current_bucket(booking)
    buckets[current] = r2(buckets[current] - r2(old_tip))
    target = "paid_online" if new_method == ONLINE else "paid_cash"
    buckets[target] = r2(buckets[target] + r2(new_tip))
    return buckets["paid_cash"], buckets["paid_online"]


# -- bills that are re-stated in one step (logged job, restore from the recycle bin) -----------------------


def logged_job_money(total, payment_method, paid: bool = True) -> dict:
    """The money of a manager-LOGGED job: the manager took the whole (discounted) bill when the job was done, in ONE
    bucket (cash or online by the payment method) — nothing is due. The one place these four keys are written for a
    logged job (the create and the logged discount both used to spell them out)."""
    total = r2(total)
    if not paid:
        # "Not Paid Yet" (12-22): the manager logged a job the customer has not paid — the whole discounted bill is DUE.
        return {"amount_paid": 0.0, "amount_due": total, "paid_cash": 0.0, "paid_online": 0.0}
    cash = payment_method == CASH
    return {"amount_paid": total, "amount_due": 0.0, "paid_cash": total if cash else 0.0, "paid_online": 0.0 if cash else total}


def restored_after_delete_fields(car: dict) -> dict:
    """The bill of a booking restored from the recycle bin whose delete had handed its wallet money back
    (`delete_money_settled`): it is DUE again — the wallet credit it had spent stays in the wallet (applied again only
    by a new booking), and the previous balance it carried stays on the wallet's open debt, so neither is counted twice:
    its total drops by that carried balance. Only never-paid bookings had their wallet money returned on delete, so
    what it holds is `amount_paid` alone (its status then said "refunded" — that was the wallet credit)."""
    carried = r2(car.get("wallet_due_carried"))
    total = r2(max(0.0, float(car.get("total_amount") or 0) - carried))
    paid = r2(car.get("amount_paid"))
    return {
        "total_amount": total,
        "platform_earning": r2(float(car.get("platform_earning") or 0) - carried),
        "wallet_due_carried": 0.0,
        "wallet_applied": 0.0,
        "amount_due": max(0.0, r2(total - paid)),
        "payment_status": status_for(total, 0, paid),
        "cancel_money_settled": False,
        "delete_money_settled": False,
    }


def reclaimed_charge_fields(car: dict, carried: float, ids: list) -> dict:
    """The bill of a restored, still-open (unpaid) booking after it takes back the late-cancellation charges it carried:
    its total, platform earning, and — derived from them, so they cannot be left stale — what is due and the status."""
    before = r2(car.get("cancellation_charge"))
    delta = r2(carried - before)
    total = r2(max(0.0, float(car.get("total_amount") or 0) + delta))
    fields = {
        "cancellation_charge": carried,
        "cancellation_charge_ids": ids,
        "total_amount": total,
        "platform_earning": r2(float(car.get("platform_earning") or 0) + delta),
    }
    # What is due follows the new total (it used to keep the old figure); a plan wash with nothing left to pay is paid.
    after = {**car, **fields}
    if total <= 0 and car.get("payment_method") == "subscription":
        fields["payment_status"] = PAID
        after["payment_status"] = PAID
    paid = amount_paid_of(after)
    applied = wallet_applied_of(after)
    fields["amount_due"] = max(0.0, r2(total - applied - paid))
    if fields.get("payment_status") is None and after.get("payment_status") not in _TERMINAL:
        fields["payment_status"] = status_for(total, applied, paid)
    return fields


# -- discounts ---------------------------------------------------------------


def discount_parts(booking: dict) -> dict:
    """The discount on a booking split by who gave it: `manager` (manager / admin / captain on-site — the money a staff
    member gave away), `captain` (the on-the-spot part of it), `other` (coupon / offer / plan waiver) and `total`."""
    booking = booking or {}
    total = r2(booking.get("discount_amount"))
    manager = r2(booking.get("manager_discount"))
    captain = r2(booking.get("captain_discount"))
    return {"total": total, "manager": manager, "captain": captain, "other": max(0.0, r2(total - manager))}


# -- the one derivation ------------------------------------------------------


def derive(booking: dict) -> dict:
    """EVERY derived money figure of one booking, computed once, from the stored facts (docs/MONEY_SINGLE_SOURCE.md
    S1.1). Pure and read-only. Screens, the Money Check and the parity tests read this; the writer (`MoneyService`) is
    the only code that stores any of it. Rupees (`*_paise` keys are whole paise).

    {total, wallet_applied, amount_paid, paid_cash, paid_online, amount_due, payment_status,
     captain_cash_held, captain_wallet_target, captain_earning, platform_earning (billed − captain earning, once
     completed; None before), tip {amount, bucket}, discount {total, manager, captain, other},
     refund_due_amount, commission_base_paise, plan_covered_base_paise}
    Same numbers as the helpers it composes — no formula lives here."""
    booking = booking or {}
    view = money_view(booking)
    cash, online = received_by_method(booking)
    bucket, tip = tip_bucket(booking)
    captain_earning = r2(booking.get("captain_earning"))
    done = booking.get("status") == "completed"
    return {
        "total": view["total"],
        "wallet_applied": view["wallet_applied"],
        "amount_paid": view["amount_paid"],
        "paid_cash": cash,
        "paid_online": online,
        "amount_due": view["amount_due"],
        "payment_status": view["payment_status"],
        "captain_cash_held": captain_cash_held(booking),
        "captain_wallet_target": captain_wallet_target(booking),
        "captain_earning": captain_earning,
        "platform_earning": r2(view["total"] - captain_earning) if done else None,
        "tip": {"amount": tip, "bucket": bucket},
        "discount": discount_parts(booking),
        "refund_due_amount": r2(booking.get("refund_due_amount")),
        "commission_base_paise": commission_base_paise(booking),
        "plan_covered_base_paise": plan_covered_base_paise(booking),
    }


def derived_fields(booking: dict) -> dict:
    """The flat stored money keys a booking SHOULD carry, derived from itself — what a writer $sets and what the Money
    Check compares the stored keys to. Never includes keys that are history, not derivations (payments[], keys)."""
    d = derive(booking)
    return {
        "amount_paid": d["amount_paid"], "paid_cash": d["paid_cash"], "paid_online": d["paid_online"],
        "wallet_applied": d["wallet_applied"], "amount_due": d["amount_due"], "payment_status": d["payment_status"],
        "captain_cash_collected": d["captain_cash_held"],
    }
