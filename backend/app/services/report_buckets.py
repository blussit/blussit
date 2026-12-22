"""
The ONE definition of the report buckets every money screen sums — earned / received / due / discount / tip / wallet /
refunded — and of "what a plan sale really kept" (`plan_money`). KPI, the manager dashboard, Collections, the Discounts
report, Finance and the Earned → Received reconciliation import these instead of writing the expressions again.

Pure expression builders + three small read-only helpers. No service imports (so KpiService, PaymentService and
RevenueLedger can all import it without a cycle). Never imported by a boot task, never writes.

BOOKING BUCKETS (Mongo `$expr` fragments, rupees, over a `bookings` document)
  TOTAL / EARNED   `total_amount`  — the bill after every discount, tips included (summed over completed bookings)
  RECEIVED (PAID)  `paid_cash + paid_online` — money actually taken (legacy bookings: the total under its method when paid)
  DUE              what is still to collect (same arithmetic as `booking_money.amount_due`)
  WALLET           customer-wallet credit the booking spent
  TIP              `tip_amount`
  MANAGER_DISCOUNT / CAPTAIN_DISCOUNT / MANAGER_ONLY_DISCOUNT   the booking's discount and its two givers
  REFUNDED         money returned to the customer on a `refunded` booking (≤ what was received there)

PLAN BUCKETS (over a `payment_orders` document, integer paise)
  PLAN_GROSS / PLAN_REFUNDED / PLAN_KEPT  — a plan sale keeps `amount − refunded_amount_paise` (a Razorpay refund is not
  revenue). `plan_money` and `society_money` are the readers every plan figure goes through. A plan sale is dated by
  `paid_at` (else `created_at`): PLAN_SALE_TIME / `plan_sale_window` — never by when the link was minted.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

# payment_orders purposes that are plan money (KPIs, plan-sales lists): a custom cart is ONE order for all its cars.
PLAN_ORDER_PURPOSES = ["subscription", "custom_plan"]

# ---------------------------------------------------------------- generic aggregation helpers


def between(expr, s, e) -> dict:
    return {"$and": [{"$gte": [expr, s]}, {"$lt": [expr, e]}]}


def created_in(s, e) -> dict:
    return between("$created_at", s, e)


def completed_in(s, e) -> dict:
    """Revenue is recognized on the COMPLETION date (AUDIT.md M3); a completed booking without closed_at falls back to
    created_at."""
    return {"$and": [{"$eq": ["$status", "completed"]}, between({"$ifNull": ["$closed_at", "$created_at"]}, s, e)]}


def count_if(cond) -> dict:
    return {"$sum": {"$cond": [cond, 1, 0]}}


def sum_if(cond, value) -> dict:
    return {"$sum": {"$cond": [cond, value, 0]}}


def window_match(s, e, extra: dict | None = None) -> dict:
    """Bookings CREATED in the window, plus bookings COMPLETED in the window (so revenue lands on the completion date even
    when the booking was created earlier).

    The shared predicates are repeated inside each branch on purpose: a ROOTED $or is planned branch by branch (SUBPLAN),
    each on its best index (created_at_-1 / status_1_closed_at_-1, or their service_center_id twins). With the predicates
    outside, the planner enumerated a capped set of whole-query plans and, measured at 100k bookings, scanned every
    completed booking of a center for the second branch."""
    common: dict = {"is_deleted": {"$ne": True}, **(extra or {})}
    return {
        "$or": [
            {"created_at": {"$gte": s, "$lt": e}, **common},
            {"status": "completed", "closed_at": {"$gte": s, "$lt": e}, **common},
        ]
    }


# ---------------------------------------------------------------- booking buckets

# Money RECEIVED per booking (spec 1.5): `paid_cash` / `paid_online` (written by MoneyService.apply_payment, overpayments
# included — that money was taken by that method; the wallet line shows what is held for customers). Bookings from before
# partial payments fall back to "the whole total under its method, when paid". `total_amount` stays the billed value.
RECEIVED_STATUS = {"$in": ["$payment_status", ["paid", "refund_due", "refunded"]]}
LEGACY_CASH = {"$cond": [{"$and": [{"$eq": ["$payment_status", "paid"]}, {"$eq": ["$payment_method", "cash"]}]}, "$total_amount", 0]}
LEGACY_ONLINE = {"$cond": [{"$and": [{"$eq": ["$payment_status", "paid"]}, {"$in": ["$payment_method", ["online", "online_placeholder"]]}]}, "$total_amount", 0]}
CASH = {"$ifNull": ["$paid_cash", LEGACY_CASH]}
ONLINE = {"$ifNull": ["$paid_online", LEGACY_ONLINE]}
PAID = {"$add": [CASH, ONLINE]}
TOTAL = {"$ifNull": ["$total_amount", 0]}
EARNED = TOTAL
WALLET = {"$ifNull": ["$wallet_applied", 0]}
TIP = {"$ifNull": ["$tip_amount", 0]}
MANAGER_DISCOUNT = {"$ifNull": ["$manager_discount", 0]}
CAPTAIN_DISCOUNT = {"$ifNull": ["$captain_discount", 0]}
# The part of `manager_discount` somebody OTHER than the captain gave on the spot (the Discounts Given report credits
# the captain's part to the captain, the rest to `manager_discount_by`).
MANAGER_ONLY_DISCOUNT = {"$subtract": [MANAGER_DISCOUNT, CAPTAIN_DISCOUNT]}
# amount_due as booking_money.amount_due computes it.
DUE = {"$max": [0, {"$subtract": [
    {"$subtract": [TOTAL, WALLET]},
    {"$cond": [
        RECEIVED_STATUS,
        {"$max": [{"$ifNull": ["$amount_paid", 0]}, {"$subtract": [TOTAL, WALLET]}]},
        {"$ifNull": ["$amount_paid", 0]},
    ]},
]}]}
# RZ3: a booking whose payment was refunded to the customer (`payment_status == "refunded"`) took money in but gave it
# back. `refunded_amount` is the booking's bill (not the refund), so it is capped at what was actually received there.
REFUNDED = {"$cond": [
    {"$eq": ["$payment_status", "refunded"]},
    {"$min": [PAID, {"$ifNull": ["$refunded_amount", PAID]}]},
    0,
]}

_COMPLETED = {"$eq": ["$status", "completed"]}

BUCKETS: dict[str, Any] = {
    "earned": EARNED, "received": PAID, "cash": CASH, "online": ONLINE, "due": DUE, "wallet": WALLET, "tip": TIP,
    "manager_discount": MANAGER_DISCOUNT, "captain_discount": CAPTAIN_DISCOUNT, "refunded": REFUNDED,
}


def sum_bucket(name: str, cond=None) -> dict:
    """`$sum` of one named bucket, optionally only where `cond` holds."""
    value = BUCKETS[name]
    return {"$sum": value} if cond is None else sum_if(cond, value)


def collection_group() -> dict:
    """The `$group` body of the Collections report (per center / per captain): cash, online, wallet, uncollected, billed,
    tips, discounts, refunded — one definition for Finance's 'Money Received', the Collections page, Take Cash and the
    manager's captain ledger."""
    return {
        "cash_amount": {"$sum": CASH},
        "cash_count": {"$sum": {"$cond": [{"$gt": [CASH, 0]}, 1, 0]}},
        "online_amount": {"$sum": ONLINE},
        "online_count": {"$sum": {"$cond": [{"$gt": [ONLINE, 0]}, 1, 0]}},
        # Part of online_amount that did NOT go through Razorpay: UPI the manager recorded on a job he did himself — so the
        # admin can reconcile online_amount against Razorpay's settlements.
        "manual_online_amount": {"$sum": {"$cond": [{"$eq": ["$completed_by_role", "manager"]}, ONLINE, 0]}},
        # Wallet credit the customer spent on these bookings (not cash, not Razorpay — money received earlier and held).
        "wallet_amount": {"$sum": WALLET},
        # Completed with money still due — the surveillance number: a captain sitting on these has taken cash without
        # tapping, or simply forgot to settle. Part-paid jobs count what is still owed.
        "uncollected_amount": {"$sum": {"$cond": [_COMPLETED, DUE, 0]}},
        "uncollected_count": {"$sum": {"$cond": [{"$and": [_COMPLETED, {"$gt": [DUE, 0.004]}]}, 1, 0]}},
        # Billed value of the delivered jobs (what they cost, paid or not).
        "billed_amount": {"$sum": {"$cond": [_COMPLETED, EARNED, 0]}},
        # Washes actually delivered — separate from the money fields since a plan-covered wash is usually ₹0 (paid up front
        # when the plan itself was bought), so a captain who only did plan washes still shows up.
        "washes_count": {"$sum": {"$cond": [_COMPLETED, 1, 0]}},
        # $ifNull: a legacy row with NO subscription_id field compares as "missing", which $ne null counted as a plan wash.
        "plan_washes_count": {"$sum": {"$cond": [{"$and": [_COMPLETED, {"$ne": [{"$ifNull": ["$subscription_id", None]}, None]}]}, 1, 0]}},
        # Manager discounts and tips count into the total (already inside the amounts above) and are visible on their own.
        "manager_discount_amount": sum_bucket("manager_discount", _COMPLETED),
        "tip_amount": sum_bucket("tip", _COMPLETED),
        # A tip has its own method (tip_method), independent of how the job was paid — and it already sits in that bucket
        # of cash_amount / online_amount. A tip saved before the field existed is cash.
        "tips_cash": {"$sum": {"$cond": [
            {"$and": [_COMPLETED, {"$ne": [{"$ifNull": ["$tip_method", "cash"]}, "online"]}]}, TIP, 0,
        ]}},
        "tips_online": {"$sum": {"$cond": [
            {"$and": [_COMPLETED, {"$eq": ["$tip_method", "online"]}]}, TIP, 0,
        ]}},
        # RZ3: money handed back on refunded bookings — subtracted from "Money Received" (net_collected), named on screen.
        "refunded_amount": sum_bucket("refunded"),
    }


def in_finance_window(fs: datetime, fe: datetime) -> dict:
    """`$expr` predicate: a booking counts in Finance's 'Money Received' window — not cancelled, scheduled in [fs, fe). One
    definition for the Collections roll-up, the Earned → Received reconciliation and the per-center received figure."""
    return {"$and": [
        {"$ne": ["$status", "cancelled"]},
        {"$gte": ["$scheduled_date", fs]}, {"$lt": ["$scheduled_date", fe]},
    ]}


# ---------------------------------------------------------------- plan buckets (payment_orders, paise)

PLAN_GROSS = {"$ifNull": ["$amount_paise", 0]}
PLAN_REFUNDED = {"$min": [{"$ifNull": ["$refunded_amount_paise", 0]}, PLAN_GROSS]}
PLAN_KEPT = {"$subtract": [PLAN_GROSS, PLAN_REFUNDED]}
_FULLY_REFUNDED = {"$eq": ["$refund_status", "refunded"]}


def center_orders(match: dict, service_center_id: str) -> list[dict]:
    """payment_orders in `match` that belong to one center. A manager-issued link or auto-pay order stamps
    service_center_id directly; a cash sale, an autopay renewal row and a self-serve autopay checkout never do — for those
    the center lives on the subscription the order settled into, joined here server-side."""
    own_center = {"$and": ["$service_center_id", {"$ne": ["$service_center_id", ""]}]}
    return [
        {"$match": match},
        {"$addFields": {"_sub_oid": {"$cond": [
            own_center, None,
            {"$convert": {"input": "$subscription_id", "to": "objectId", "onError": None, "onNull": None}},
        ]}}},
        {"$lookup": {
            "from": "user_subscriptions", "localField": "_sub_oid", "foreignField": "_id",
            "pipeline": [{"$project": {"service_center_id": 1}}], "as": "_sub",
        }},
        {"$match": {"$expr": {"$eq": [
            {"$cond": [own_center, "$service_center_id", {"$first": "$_sub.service_center_id"}]},
            service_center_id,
        ]}}},
    ]


# WHEN a plan sale happened: the day it was PAID (`paid_at`, stamped when the gateway confirms), not the day the link / order was minted
# (`created_at`). A link minted on 30 Nov and paid on 1 Dec belongs to December — and to December's GST month. A cash sale or an
# older row carries no `paid_at`: its `created_at` IS the sale time, so it falls back to that.
PLAN_SALE_TIME = {"$ifNull": ["$paid_at", "$created_at"]}


def plan_sale_window(s: datetime, e: datetime) -> dict:
    """A `payment_orders` match fragment for "sold in [s, e)" on the paid_at-else-created_at basis. A rooted `$or`: each branch
    uses its own index (purpose/status/paid_at, purpose/status/created_at)."""
    return {"$or": [
        {"paid_at": {"$gte": s, "$lt": e}},
        {"paid_at": None, "created_at": {"$gte": s, "$lt": e}},
    ]}


def plan_order_match(s: datetime, e: datetime, purposes=None, extra: dict | None = None) -> dict:
    extra = dict(extra or {})
    clauses = [plan_sale_window(s, e), *extra.pop("$and", [])]
    return {"purpose": {"$in": list(purposes or PLAN_ORDER_PURPOSES)}, "status": "paid", "$and": clauses, **extra}


async def plan_money(
    db, s: datetime, e: datetime, service_center_id: str | None = None, *, purposes=None, group_by: str | None = None,
    extra: dict | None = None, direct_center_id: str | None = None,
) -> dict:
    """The ONE reader of plan SALE money (monthly plans + custom carts) in [s, e) by sale time, integer paise:

        gross      what customers paid                         refunded   given back at Razorpay since
        kept       gross − refunded  ← the revenue figure      count      plans sold (every paid order)
        count_kept plans not fully refunded                    cash_kept / cash_count   manager cash sales
        wallet_refunded_paise   custom-plan cars refunded to the customer WALLET in the window (dated by the refund)
        net_paise  kept − wallet_refunded                      (PL2: the same money is now a wallet liability)

    `service_center_id` scopes to one center (resolved per order, as the manager KPI always did); `direct_center_id`
    scopes to the orders that carry the selling center themselves (the Collections page's custom-plan line); `extra` narrows the
    orders (plan / service / car type, the KPI explorer's filters). With `group_by` ("plan_id") the result also carries
    `rows` [{key, count, gross, refunded, kept}]."""
    match = plan_order_match(s, e, purposes, {**(extra or {}), **({"service_center_id": direct_center_id} if direct_center_id else {})})
    pipeline = center_orders(match, service_center_id) if service_center_id else [{"$match": match}]
    totals = {
        "_id": None, "gross": {"$sum": PLAN_GROSS}, "refunded": {"$sum": PLAN_REFUNDED}, "kept": {"$sum": PLAN_KEPT},
        "count": {"$sum": 1}, "count_kept": {"$sum": {"$cond": [_FULLY_REFUNDED, 0, 1]}},
        "cash_kept": {"$sum": {"$cond": [{"$eq": ["$kind", "cash"]}, PLAN_KEPT, 0]}},
        "cash_count": {"$sum": {"$cond": [{"$eq": ["$kind", "cash"]}, 1, 0]}},
    }
    rows = await db.payment_orders.aggregate([*pipeline, {"$group": totals}]).to_list(length=1)
    t = rows[0] if rows else {}
    out = {
        "gross_paise": int(t.get("gross") or 0), "refunded_paise": int(t.get("refunded") or 0), "kept_paise": int(t.get("kept") or 0),
        "count": int(t.get("count") or 0), "count_kept": int(t.get("count_kept") or 0),
        "cash_kept_paise": int(t.get("cash_kept") or 0), "cash_count": int(t.get("cash_count") or 0),
    }
    wallet = 0
    if not extra or not ({"service_id", "vehicle_type"} & set(extra)):
        # A custom cart's order carries no service / car type, so those filters exclude it — and its refunds.
        from app.services.subscription_service import custom_plan_refunds

        wallet = int(round(float((await custom_plan_refunds(db, s, e, service_center_id or direct_center_id))["amount"]) * 100))
    out["wallet_refunded_paise"] = wallet
    out["net_paise"] = out["kept_paise"] - wallet
    if group_by:
        grouped = await db.payment_orders.aggregate([
            *pipeline,
            {"$group": {"_id": f"${group_by}", "count": {"$sum": 1}, "gross": {"$sum": PLAN_GROSS}, "refunded": {"$sum": PLAN_REFUNDED}, "kept": {"$sum": PLAN_KEPT}}},
            {"$sort": {"count": -1}}, {"$limit": 100},
        ]).to_list(length=100)
        out["rows"] = [
            {"key": g["_id"], "count": int(g["count"]), "gross_paise": int(g["gross"] or 0),
             "refunded_paise": int(g["refunded"] or 0), "kept_paise": int(g["kept"] or 0)}
            for g in grouped
        ]
    return out


async def society_money(db, s: datetime, e: datetime, service_center_id: str | None = None) -> dict:
    """Society plan money in [s, e) from the `society_payments` ledger (one row per activation / renewal actually applied),
    NET of what Razorpay later gave back (PL7): an online row looks up its `payment_orders` row by `razorpay_order_id`
    and keeps `amount − refunded_amount_paise / 100`. Cash rows are never refunded at the gateway. Rupees."""
    match: dict = {"created_at": {"$gte": s, "$lt": e}}
    if service_center_id:
        match["service_center_id"] = service_center_id
    amount = {"$ifNull": ["$amount", 0]}
    refunded = {"$min": [amount, {"$divide": [{"$ifNull": [{"$first": "$_order.refunded_amount_paise"}, 0]}, 100]}]}
    kept = {"$subtract": [amount, refunded]}
    rows = await db.society_payments.aggregate([
        {"$match": match},
        # `let` + $expr (never localField): a cash row has no gateway order, and a null localField would match every
        # order that has none either.
        {"$lookup": {
            "from": "payment_orders", "let": {"oid": "$razorpay_order_id"},
            "pipeline": [
                {"$match": {"$expr": {"$and": [{"$ne": ["$$oid", None]}, {"$eq": ["$razorpay_order_id", "$$oid"]}]}}},
                {"$project": {"refunded_amount_paise": 1}}, {"$limit": 1},
            ],
            "as": "_order",
        }},
        {"$group": {
            "_id": None, "gross": {"$sum": amount}, "refunded": {"$sum": refunded}, "kept": {"$sum": kept}, "count": {"$sum": 1},
            "cash_amount": {"$sum": {"$cond": [{"$eq": ["$method", "cash"]}, kept, 0]}},
            "cash_count": {"$sum": {"$cond": [{"$eq": ["$method", "cash"]}, 1, 0]}},
        }},
    ]).to_list(length=1)
    row = rows[0] if rows else {}
    total = round(float(row.get("kept") or 0), 2)
    cash = round(float(row.get("cash_amount") or 0), 2)
    return {
        "amount": total, "gross": round(float(row.get("gross") or 0), 2), "refunded": round(float(row.get("refunded") or 0), 2),
        "online_amount": round(total - cash, 2), "cash_amount": cash,
        "online_count": int(row.get("count") or 0) - int(row.get("cash_count") or 0), "cash_count": int(row.get("cash_count") or 0),
    }


async def gateway_unapplied(db, side_ledger_kinds: list[str]) -> dict:
    """FN2 — money Razorpay RECEIVED that no total applied yet: every open `paid_attention` order that is not a refund /
    dispute side-ledger row and was not already handed back. Uncapped (the attention list shows 50, this counts all)."""
    rows = await db.payment_orders.aggregate([
        {"$match": {
            "status": "paid_attention", "resolved_at": None, "kind": {"$nin": side_ledger_kinds},
            "refund_status": {"$ne": "refunded"},
        }},
        {"$group": {"_id": None, "paise": {"$sum": PLAN_GROSS}, "n": {"$sum": 1}}},
    ]).to_list(length=1)
    r = rows[0] if rows else {}
    return {"amount": round((r.get("paise") or 0) / 100, 2), "count": int(r.get("n") or 0)}


async def manual_refunds(db, day_from: str, day_to: str, service_center_id: str | None = None) -> dict[str | None, dict]:
    """Booking money an admin paid back BY HAND (UPI / bank / cash) when settling a refund due — the Finance record written by
    `RefundMoney.record` (`finance_entries`, source `customer_refund`, one per settlement, amount = the part still inside the
    booking's received money). Per center, rupees: `{center_id: {"amount", "count"}}`, by the day it was settled
    (`entry_date`, inclusive IST days). It is read as PAID-BACK money — exactly like a manager payback — so Money Received drops
    by it on every screen, and Finance does not count the entry again as a debit (see FinanceService.summary)."""
    match: dict = {"source": "customer_refund", "is_deleted": False, "entry_date": {"$gte": day_from, "$lte": day_to}}
    if service_center_id is not None:
        match["service_center_id"] = service_center_id
    rows = await db.finance_entries.aggregate([
        {"$match": match}, {"$group": {"_id": "$service_center_id", "paise": {"$sum": "$amount_paise"}, "n": {"$sum": 1}}},
    ]).to_list(length=1000)
    return {r["_id"]: {"amount": round(int(r["paise"] or 0) / 100, 2), "count": int(r["n"] or 0)} for r in rows}
