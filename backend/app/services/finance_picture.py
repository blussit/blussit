"""
THE reader of company-level figures (docs/MONEY_SINGLE_SOURCE.md §8, 12-22): Earned, Money Received, Dues, Payable, Plan Wash
Cost, Shop and the one-call `summary`. Finance, the Earned → Received reconciliation, Analytics and the dashboards read these —
no screen has its own formula. Every number is built from the shared builders (`report_buckets`, `plan_money`,
`KpiService._window_totals`, `PaymentService.admin_collections`); this module adds NO money formula, it only decides which
builder answers which question and names the lines.

Read-only. Never imported by a boot task. Rupees in, rupees out (paise only where a caller needs it). Period = inclusive IST
days `lo`..`hi` ("YYYY-MM-DD"), the same days on every screen.

FIGURES
  earned(lo, hi, center)      what the washes COMPLETED in the period billed, after every discount, tips included
                              (bookings, by completion day) + what plan sales KEPT (paid minus gateway refunds, by the day PAID).
  received(lo, hi, center)    money actually taken for bookings scheduled in the period (cash + online) minus paybacks and refunds
                              to customers + the same plan sales net of money given back to a wallet.
  dues(center)                completed bookings with money still to collect (the DUE bucket) — receivable.
  payable(center)             what Blussit owes and has not yet paid: captain pay accrued but unpaid (payroll ledger), balances
                              owed to captain wallets, franchise partners, refunds due to customers; the customer-wallet
                              liability is shown as information.
  plan_unused_washes(center)  information: prepaid washes still to deliver, valued per wash (PlanMoney).
  plan_wash_cost(lo, hi, c)   the captain cost of plan-covered + society washes (CaptainPay), by named lines.
  captain_pay(lo, hi, c)      captain pay accrued / paid in the period and payable now (one definition).
  shop(lo, hi)                shop sales as their own line: ex shipping and COD fee, net of partial refunds, no tax split.
  summary(lo, hi, center)     all of the above in one dict (the Finance summary's `picture`).

INTERFACES FOR LATER WAVES: `plan_wash_cost` is the slot CaptainPay.accrue fills (it will read entity events of type
`captain_pay`, kind `accrue`, tagged `plan_wash`); `payable()` already names `captain_pay_accrued` from `payroll_ledger`, so a
plan-wash accrual that lands in the ledger appears there the day it is accrued; `shop()` / the tax report add their tax block
beside the same lines. Add a figure here, never in a screen.
"""
from __future__ import annotations

import asyncio
import time

from app.repositories.payroll_repository import EARN_KINDS, PAID_KINDS
from app.services import report_buckets
from app.services.booking_money import r2

# Short on purpose: only collapses simultaneous polls (several admin tabs) into one roll-up; the balance is otherwise live.
_CACHE_TTL = 3.0
_ALL_FROM, _ALL_TO = "2000-01-01", "2100-01-01"
_cache: dict[tuple[str, str], tuple[float, dict]] = {}
_pcache: dict[tuple[str, str], tuple[float, dict]] = {}
_locks: dict[tuple[str, str], asyncio.Lock] = {}


def clear_cache() -> None:
    _cache.clear()
    _pcache.clear()


def _bounds(lo: str, hi: str):
    """Inclusive IST days → aware-IST [s, e), exactly as KpiService.resolve_period builds a custom range."""
    from app.services.kpi_service import resolve_period

    s, e, _ps, _pe = resolve_period(None, lo, hi)
    return s, e


# A booking whose captain is paid through his WALLET (`captain_earning` credited at completion), as opposed to a payroll captain
# (commission / salary: what the commission sync posted is the cost, his `captain_earning` is computed but never paid). ONE
# definition — `plan_wash_cost` and the center profit both read it.
LEGACY_CAPTAIN = {"$or": [
    {"$eq": ["$captain_pay_mode", "legacy"]},
    {"$and": [{"$eq": [{"$ifNull": ["$captain_pay_mode", None]}, None]}, {"$eq": [{"$ifNull": ["$commission_captain_id", None]}, None]},
              {"$ne": ["$completed_by_role", "manager"]}]},
]}


def _scope(center_id: str | None) -> dict | None:
    return {"service_center_id": center_id} if center_id else None


# ---------------------------------------------------------------------------------------------------------------- bookings


async def booking_earned(db, lo: str, hi: str, center_id: str | None = None) -> float:
    """Billed value of bookings completed in the period — `KpiService._window_totals`, the very function Analytics uses."""
    from app.services.kpi_service import KpiService

    s, e = _bounds(lo, hi)
    totals = await KpiService(db)._window_totals(s, e, _scope(center_id))
    return r2(totals["revenue"])


async def bookings_received(db, lo: str, hi: str) -> dict:
    """Company-wide money received for bookings scheduled in [lo, hi] — the Collections page's `net_collected` (cash + online −
    paybacks − refunds), plan / society / custom-plan money kept, and the money Razorpay received that no total applied yet.
    Cached 3 s in-process (the roll-up runs several aggregations; the all-time one is the heaviest)."""
    key = (lo, hi)
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < _CACHE_TTL:
        return hit[1]
    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < _CACHE_TTL:
            return hit[1]
        from app.services.payment_service import PaymentService  # local: keeps the import graph unchanged

        roll = await PaymentService(db).admin_collections(lo, hi)
        plans = sum(
            (roll.get(k) or {}).get("online_amount", 0) + (roll.get(k) or {}).get("cash_amount", 0)
            for k in ("subscriptions", "society", "custom_plans")
        )
        # PL2: custom-plan cars refunded to a customer's WALLET are plan money given back (a wallet liability now).
        plans -= (roll.get("custom_plans") or {}).get("wallet_refunded", 0)
        t = roll["totals"]
        paise = lambda k: int(round(float(t.get(k) or 0) * 100))  # noqa: E731
        att = roll.get("attention_total") or {}
        value = {
            "net_paise": paise("net_collected"),
            "plan_paise": int(round(float(plans) * 100)),
            "unapplied_paise": int(round(float(att.get("amount") or 0) * 100)),
            "unapplied_count": int(att.get("count") or 0),
        }
        if len(_cache) > 64:
            _cache.clear()
        _cache[key] = (time.monotonic(), value)
        return value


async def booking_received_center(db, lo: str, hi: str, center_id: str) -> dict:
    """One center's booking money received for the period, by the SAME definition as the company-wide roll-up: PAID bucket over
    non-cancelled bookings scheduled in the Collections window, minus paybacks and refunds to customers."""
    from app.services.payment_service import PaymentService

    w = PaymentService._collections_window(lo, hi)
    match = {"is_deleted": {"$ne": True}, "service_center_id": center_id, "status": {"$ne": "cancelled"}, "scheduled_date": w}
    rows = await db.bookings.aggregate([
        {"$match": match},
        {"$group": {"_id": None, "received": {"$sum": report_buckets.PAID}, "refunded": {"$sum": report_buckets.REFUNDED}}},
    ], allowDiskUse=True).to_list(length=1)
    g = rows[0] if rows else {}
    back = await PaymentService(db)._paid_back(lo, hi)
    paid_back = r2((back.get(center_id) or {}).get("amount", 0.0))
    gross, refunded = r2(g.get("received") or 0), r2(g.get("refunded") or 0)
    return {"gross": gross, "paid_back": paid_back, "refunded": refunded, "net": r2(gross - paid_back - refunded)}


async def plan_sides(db, lo: str, hi: str, center_id: str | None = None) -> tuple[float, float]:
    """(plan money on the Analytics side, plan money on the Finance side) for the period.

    Analytics: `KpiService._plan_revenue` + `_society_revenue` (what plan sales KEPT — paid minus gateway refunds). Finance: the
    cached roll-up's plan money (the same, minus custom-plan cars given back to a customer's wallet). They differ only by that
    wallet money, which the reconciliation names (`plan_wallet_refunds`). A center-scoped view uses the center-scoped reader."""
    from app.services.kpi_service import KpiService

    s, e = _bounds(lo, hi)
    kpi = KpiService(db)
    if center_id:
        kept = r2((await report_buckets.plan_money(db, s, e, center_id))["kept_paise"] / 100)
        total = r2(kept + await kpi._society_revenue(s, e, center_id))
        # PL2 for ONE center, by the same reader as the company roll-up: custom-plan cars this center sold that were given back to
        # a customer's wallet are plan money returned, so Σ over centers == the company figure (no `plan_wallet_refunds` gap).
        from app.services.payment_service import PaymentService

        pay = PaymentService(db)
        line = await pay._custom_plan_line(pay._utc_window(lo, hi), center_id)
        return total, r2(total - float(line.get("wallet_refunded") or 0))
    earned = r2(await kpi._plan_revenue(s, e) + await kpi._society_revenue(s, e))
    fin = await bookings_received(db, lo, hi)
    return earned, r2(fin["plan_paise"] / 100)


async def earned(db, lo: str, hi: str, center_id: str | None = None) -> dict:
    """EARNED: bookings completed in the period (after discounts, tips included) + plan sales kept in the period."""
    bookings = await booking_earned(db, lo, hi, center_id)
    plan_earned, _plan_received = await plan_sides(db, lo, hi, center_id)
    return {"bookings": bookings, "plan": plan_earned, "total": r2(bookings + plan_earned)}


async def received(db, lo: str, hi: str, center_id: str | None = None) -> dict:
    """MONEY RECEIVED: bookings (cash + online, net of paybacks and refunds) + plan sales net of wallet refunds."""
    _plan_earned, plan_received = await plan_sides(db, lo, hi, center_id)
    if center_id:
        c = await booking_received_center(db, lo, hi, center_id)
        bookings = c["net"]
        out = {"bookings_gross": c["gross"], "paid_back": c["paid_back"], "refunded": c["refunded"]}
    else:
        bookings = r2((await bookings_received(db, lo, hi))["net_paise"] / 100)
        out = {}
    return {**out, "bookings": bookings, "plan": plan_received, "total": r2(bookings + plan_received)}


# ---------------------------------------------------------------------------------------------------------------- dues / payable


async def dues(db, center_id: str | None = None) -> dict:
    """RECEIVABLE: money still to collect on completed bookings (all time) — the DUE bucket, the same one Collections' 'uncollected'
    and the reconciliation's 'Completed, Not Collected' sum."""
    match = {"is_deleted": {"$ne": True}, "status": "completed", **(_scope(center_id) or {})}
    rows = await db.bookings.aggregate([
        {"$match": match},
        {"$group": {
            "_id": None, "amount": {"$sum": report_buckets.DUE},
            "count": {"$sum": {"$cond": [{"$gt": [report_buckets.DUE, 0.004]}, 1, 0]}},
        }},
    ], allowDiskUse=True).to_list(length=1)
    g = rows[0] if rows else {}
    return {"amount": r2(g.get("amount") or 0), "count": int(g.get("count") or 0)}


async def _captain_pay_accrued(db, center_id: str | None) -> dict:
    """Captain pay accrued and not yet paid: Σ over captains of the payroll ledger's dues (earn kinds + paid kinds, the same sum
    `PayrollRepository.dues` uses), keeping only captains Blussit owes (positive). Negative dues (recoveries) are information."""
    match: dict = {"kind": {"$in": [*EARN_KINDS, *PAID_KINDS]}}
    if center_id:
        match["service_center_id"] = center_id
    rows = await db.payroll_ledger.aggregate([
        {"$match": match}, {"$group": {"_id": "$captain_id", "paise": {"$sum": "$amount_paise"}}}, {"$limit": 5000},
    ], allowDiskUse=True).to_list(length=5000)
    from app.services.payroll_owed import marked_not_owed

    # Bookings marked "Already Paid" are not owed (founder rule 2026-12-26) — the same number the payroll screens subtract.
    off = await marked_not_owed(db, {r["_id"]: int(r["paise"] or 0) for r in rows if r["_id"]})
    paise = [int(r["paise"] or 0) - off.get(r["_id"], 0) for r in rows]
    owed = sum(p for p in paise if p > 0)
    recoverable = -sum(p for p in paise if p < 0)
    return {"owed_paise": owed, "recoverable_paise": recoverable, "captains": sum(1 for p in paise if p > 0)}


async def payable(db, center_id: str | None = None) -> dict:
    """PAYABLE: what Blussit owes and has not paid, as named lines (rupees), plus information lines that are NOT in the total."""
    from app.services.franchise_service import FranchiseService

    pay = await _captain_pay_accrued(db, center_id)
    cap_match: dict = {"role": "captain", "is_deleted": {"$ne": True}}
    if center_id:
        cap_match["service_center_id"] = center_id
    captain_ids = [str(u["_id"]) for u in await db.users.find(cap_match, {"_id": 1}).limit(5000).to_list(length=5000)] if center_id else None
    wmatch: dict = {"captain_id": {"$in": captain_ids}} if captain_ids is not None else {}
    wallets = await db.captain_wallets.aggregate([
        {"$match": wmatch},
        {"$group": {"_id": None, "owed": {"$sum": {"$max": [0, {"$ifNull": ["$balance", 0]}]}}, "held": {"$sum": {"$max": [0, {"$multiply": [-1, {"$ifNull": ["$balance", 0]}]}]}}}},
    ]).to_list(length=1)
    w = wallets[0] if wallets else {}
    refunds = await db.bookings.aggregate([
        {"$match": {"is_deleted": {"$ne": True}, "refund_due_amount": {"$gt": 0}, **(_scope(center_id) or {})}},
        {"$group": {"_id": None, "amount": {"$sum": "$refund_due_amount"}, "count": {"$sum": 1}}},
    ]).to_list(length=1)
    rf = refunds[0] if refunds else {}
    franchise = await FranchiseService(db).owed_totals() if not center_id else {"franchise_payable_paise": 0, "franchise_receivable_paise": 0}
    lines = [
        {"key": "captain_pay_accrued", "label": "Captain Pay Earned, Not Yet Paid", "amount": r2(pay["owed_paise"] / 100), "count": pay["captains"]},
        {"key": "captain_wallet_owed", "label": "Owed To Captain Wallets", "amount": r2(w.get("owed") or 0), "count": None},
        {"key": "franchise_payable", "label": "Owed To Franchise Partners", "amount": r2(franchise["franchise_payable_paise"] / 100), "count": None},
        {"key": "refunds_due", "label": "Refunds Due To Customers", "amount": r2(rf.get("amount") or 0), "count": int(rf.get("count") or 0)},
    ]
    information = [{"key": "captain_cash_held", "label": "Cash Held By Captains", "amount": r2(w.get("held") or 0)},
                   {"key": "captain_recoveries", "label": "Recoveries Owed By Captains", "amount": r2(pay["recoverable_paise"] / 100)},
                   {"key": "franchise_receivable", "label": "Owed By Franchise Partners", "amount": r2(franchise["franchise_receivable_paise"] / 100)}]
    if not center_id:
        # Customer-wallet liability: credit customers hold — a promise to serve, shown for information, never in the total.
        cw = await db.customer_wallets.aggregate([
            {"$group": {"_id": None, "credit": {"$sum": {"$max": [0, {"$ifNull": ["$balance", 0]}]}}, "debt": {"$sum": {"$max": [0, {"$multiply": [-1, {"$ifNull": ["$balance", 0]}]}]}}}},
        ]).to_list(length=1)
        c = cw[0] if cw else {}
        information.append({"key": "customer_wallet_liability", "label": "Credit Held In Customer Wallets", "amount": r2(c.get("credit") or 0)})
        information.append({"key": "customer_wallet_debt", "label": "Owed By Customers (Wallet Debt)", "amount": r2(c.get("debt") or 0)})
    return {"lines": lines, "total": r2(sum(x["amount"] for x in lines)), "information": information}


# ---------------------------------------------------------------------------------------------------------------- plan wash cost / shop


async def plan_wash_cost(db, lo: str, hi: str, center_id: str | None = None) -> dict:
    """The captain cost of plan-covered and society washes (a plan wash bills ₹0, so its captain pay is a cost with no revenue beside
    it). Read from the SAME places the pay was posted (`CaptainPay`): a plan-covered booking completed in the period costs what its
    captain was paid — `commission_posted_paise` for a payroll captain, `captain_earning` for a legacy wallet captain — and a
    society wash costs its payroll `bonus` rows (`adjustment_kind: society_wash`) plus its keyed wallet credits. Never a typed
    assumption."""
    s, e = _bounds(lo, hi)
    # A wallet ("legacy") captain is paid `captain_earning` through his wallet; a payroll captain (commission / salary) is paid what
    # the commission sync posted — his `captain_earning` is computed but never paid, so it must not be counted as a cost.
    legacy = LEGACY_CAPTAIN
    cost = {"$cond": [legacy, {"$ifNull": ["$captain_earning", 0]}, {"$divide": [{"$ifNull": ["$commission_posted_paise", 0]}, 100]}]}
    match = {"is_deleted": {"$ne": True}, "subscription_id": {"$nin": [None, ""]}, "$expr": report_buckets.completed_in(s, e), **(_scope(center_id) or {})}
    plan_rows = await db.bookings.aggregate([
        {"$match": match}, {"$group": {"_id": None, "amount": {"$sum": cost}, "count": {"$sum": 1}}},
    ], allowDiskUse=True).to_list(length=1)
    plan = plan_rows[0] if plan_rows else {}

    day = {"$ifNull": ["$event_day", "$entry_date"]}
    soc_match: dict = {"adjustment_kind": "society_wash", "is_deleted": {"$ne": True}, "$expr": {"$and": [{"$gte": [day, lo]}, {"$lte": [day, hi]}]}}
    if center_id:
        soc_match["service_center_id"] = center_id
    soc_rows = await db.payroll_ledger.aggregate([
        {"$match": soc_match}, {"$group": {"_id": None, "paise": {"$sum": "$amount_paise"}, "count": {"$sum": {"$cond": [{"$gt": ["$amount_paise", 0]}, 1, 0]}}}},
    ]).to_list(length=1)
    soc = soc_rows[0] if soc_rows else {}
    soc_paise = int(soc.get("paise") or 0)
    # By the wash's own `event_day` (the payroll rows' basis); older rows fall back to the IST day they were posted.
    wday = {"$ifNull": ["$event_day", {"$dateToString": {"format": "%Y-%m-%d", "date": "$created_at", "timezone": "Asia/Kolkata"}}]}
    wallet_match: dict = {"key": {"$regex": "^cp:soc:"}, "$expr": {"$and": [{"$gte": [wday, lo]}, {"$lte": [wday, hi]}]}}
    if center_id:
        ids = [str(u["_id"]) for u in await db.users.find({"role": "captain", "service_center_id": center_id}, {"_id": 1}).limit(5000).to_list(length=5000)]
        wallet_match["captain_id"] = {"$in": ids}
    wal_rows = await db.wallet_transactions.aggregate([
        {"$match": wallet_match},
        {"$group": {"_id": None, "amount": {"$sum": {"$cond": [{"$eq": ["$type", "credit"]}, "$amount", {"$multiply": [-1, "$amount"]}]}},
                    "count": {"$sum": {"$cond": [{"$eq": ["$type", "credit"]}, 1, 0]}}}},
    ]).to_list(length=1)
    wal = wal_rows[0] if wal_rows else {}
    society_amount = r2(soc_paise / 100 + float(wal.get("amount") or 0))
    society_count = int(soc.get("count") or 0) + int(wal.get("count") or 0)
    lines = [
        {"key": "plan_wash", "label": "Plan Wash Captain Pay", "amount": r2(plan.get("amount") or 0), "count": int(plan.get("count") or 0)},
        {"key": "society_wash", "label": "Society Wash Captain Pay", "amount": society_amount, "count": society_count},
    ]
    return {"amount": r2(sum(x["amount"] for x in lines)), "count": sum(x["count"] for x in lines), "lines": lines, "pending": False}


async def plan_unused_washes(db, center_id: str | None = None) -> dict:
    """INFORMATION (never in a total): the prepaid washes customers still hold on live plans, valued at what each wash was sold
    for (`plan_money.unused_value_paise` — the pass's price split across its washes). This is the work Blussit still owes for
    money it has already taken ("Unused Plan Washes"); Finance's Plan Sales stays cash-at-sale. Per selling center
    (`sale_center_id`, else the staff center of a granted pass, else "Not Assigned"). Society passes are excluded: their money
    is recognised through society payments."""
    from datetime import datetime, timezone

    from app.services.plan_money import unused_value_paise

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    query: dict = {
        "status": "active", "is_deleted": {"$ne": True}, "society_id": {"$in": [None, ""]}, "remaining_service_count": {"$gt": 0},
        "$or": [{"end_date": None}, {"end_date": {"$gte": now}}],
    }
    if center_id:
        query = {"$and": [query, {"$or": [{"sale_center_id": center_id}, {"sale_center_id": None, "service_center_id": center_id}]}]}
    fields = {"cycle_price_paise": 1, "amount_paid": 1, "purchased_price": 1, "service_center_id": 1, "sale_center_id": 1,
              "total_service_count": 1, "remaining_service_count": 1, "total_by_category": 1, "remaining_by_category": 1,
              "total_by_service": 1, "remaining_by_service": 1, "unit_prices": 1}
    rows: dict[str, dict] = {}
    total_paise = washes = passes = 0
    subs = await db.user_subscriptions.find(query, fields).limit(20000).to_list(length=20000)
    # Razorpay refunds shrink the pool the unused washes are worth: one batched read of the sale orders of these passes.
    ids = [str(x["_id"]) for x in subs]
    refunded: dict[str, int] = {}
    if ids:
        async for o in db.payment_orders.find({"subscription_id": {"$in": ids}, "status": "paid"}, {"subscription_id": 1, "refunded_amount_paise": 1, "amount_paise": 1}):
            refunded[o["subscription_id"]] = min(int(o.get("refunded_amount_paise") or 0), int(o.get("amount_paise") or 0))
    for sub in subs:
        value = unused_value_paise(sub, refunded.get(str(sub["_id"]), 0))
        left = int(sub.get("remaining_service_count") or 0)
        key = sub.get("sale_center_id") or sub.get("service_center_id") or "not_assigned"
        row = rows.setdefault(key, {"center_id": None if key == "not_assigned" else key, "value": 0.0, "washes": 0, "passes": 0})
        row["value"] = r2(row["value"] + value / 100)
        row["washes"] += left
        row["passes"] += 1
        total_paise, washes, passes = total_paise + value, washes + left, passes + 1
    return {"value": r2(total_paise / 100), "washes": washes, "passes": passes, "by_center": sorted(rows.values(), key=lambda r: -r["value"]),
            "info": True, "note": "Prepaid washes still to deliver. Information only — Plan Sales stays what was paid."}


async def payroll_accrued_by_center(db, lo: str, hi: str) -> dict[str | None, int]:
    """Captain pay ACCRUED (payroll earn kinds) for the IST days lo..hi, per center, in paise — ONE definition for Finance's
    `captain_pay` and `center_profit`. A row that belongs to a booking is attributed to THE BOOKING's center (so revenue and cost
    land in the same center even when a captain works another center's job); a row without a booking uses the center stamped on
    the row; a row with no center at all is under the `None` key (unallocated) — never dropped."""
    day = {"$ifNull": ["$event_day", "$entry_date"]}
    match: dict = {"is_deleted": {"$ne": True}, "kind": {"$in": list(EARN_KINDS)}, "$expr": {"$and": [{"$gte": [day, lo]}, {"$lte": [day, hi]}]}}
    rows = await db.payroll_ledger.aggregate([
        {"$match": match},
        {"$addFields": {"_bid": {"$convert": {"input": "$booking_id", "to": "objectId", "onError": None, "onNull": None}}}},
        {"$lookup": {"from": "bookings", "localField": "_bid", "foreignField": "_id", "pipeline": [{"$project": {"service_center_id": 1}}], "as": "_b"}},
        {"$addFields": {"_center": {"$ifNull": [{"$arrayElemAt": ["$_b.service_center_id", 0]}, "$service_center_id"]}}},
        {"$group": {"_id": "$_center", "v": {"$sum": "$amount_paise"}}},
    ], allowDiskUse=True).to_list(length=None)
    out: dict[str | None, int] = {}
    for r in rows:
        key = r["_id"] or None
        out[key] = out.get(key, 0) + int(r["v"] or 0)
    return out


async def captain_pay(db, lo: str, hi: str, center_id: str | None = None) -> dict:
    """Captain pay in one consistent picture: ACCRUED in the period (earn kinds on the payroll ledger by the day they belong to),
    PAID in the period (payouts and advances), and what is still PAYABLE now — the same `_captain_pay_accrued` `payable` uses, so
    accrued − paid ties to what is owed (all-time) and no screen has another definition."""
    day = {"$ifNull": ["$event_day", "$entry_date"]}
    match: dict = {"is_deleted": {"$ne": True}, "$expr": {"$and": [{"$gte": [day, lo]}, {"$lte": [day, hi]}]}}
    if center_id:
        match["service_center_id"] = center_id
    rows = await db.payroll_ledger.aggregate([
        {"$match": match},
        {"$group": {"_id": None, "paid": {"$sum": {"$cond": [{"$in": ["$kind", list(PAID_KINDS)]}, {"$multiply": [-1, "$amount_paise"]}, 0]}}}},
    ], allowDiskUse=True).to_list(length=1)
    g = rows[0] if rows else {}
    by_center = await payroll_accrued_by_center(db, lo, hi)
    accrued = sum(by_center.values()) if not center_id else int(by_center.get(center_id) or 0)
    owed = await _captain_pay_accrued(db, center_id)
    return {
        "accrued": r2(accrued / 100), "paid": r2(int(g.get("paid") or 0) / 100),
        "payable_now": r2(owed["owed_paise"] / 100), "recoverable": r2(owed["recoverable_paise"] / 100),
    }


async def shop(db, lo: str, hi: str) -> dict:
    """Shop sales as their own line (never inside bookings or plan totals): the goods value of orders that count as sales
    (`confirmed … delivered`), WITHOUT shipping and the COD fee, minus partial refunds. Dated by the day the order was paid
    (`payment.paid_at`), else created (a COD order has no paid time). No tax split — the tax block is a later wave."""
    from app.services.shop_order_service import COUNTED

    s, e = _bounds(lo, hi)
    basis = {"$ifNull": ["$payment.paid_at", "$created_at"]}
    goods = {"$subtract": [
        {"$ifNull": ["$total", 0]},
        {"$add": [
            {"$ifNull": ["$shipping_fee", 0]}, {"$ifNull": ["$cod_fee", 0]},
            {"$cond": [{"$eq": ["$payment.refund_partial", True]}, {"$ifNull": ["$payment.refund_amount", 0]}, 0]},
        ]},
    ]}
    rows = await db.shop_orders.aggregate([
        {"$match": {"status": {"$in": list(COUNTED)}, "is_deleted": {"$ne": True}, "$expr": report_buckets.between(basis, s, e)}},
        {"$group": {
            "_id": None, "revenue": {"$sum": goods}, "orders": {"$sum": 1}, "gross": {"$sum": {"$ifNull": ["$total", 0]}},
            "shipping": {"$sum": {"$add": [{"$ifNull": ["$shipping_fee", 0]}, {"$ifNull": ["$cod_fee", 0]}]}},
            "refunded": {"$sum": {"$cond": [{"$eq": ["$payment.refund_partial", True]}, {"$ifNull": ["$payment.refund_amount", 0]}, 0]}},
        }},
    ], allowDiskUse=True).to_list(length=1)
    g = rows[0] if rows else {}
    return {
        "revenue": r2(g.get("revenue") or 0), "orders": int(g.get("orders") or 0), "billed": r2(g.get("gross") or 0),
        "shipping_and_cod": r2(g.get("shipping") or 0), "refunded": r2(g.get("refunded") or 0),
        "note": "Goods only: shipping and the COD fee are not revenue; partial refunds are taken off.",
    }


# ---------------------------------------------------------------------------------------------------------------- the picture


async def summary(db, lo: str, hi: str, center_id: str | None = None) -> dict:
    """Every company-level figure for the period in one dict. Finance's summary carries it as `picture`; the dashboards and the
    center profit (next wave) add to it here, never beside it. Cached 3 s per (period, center) like the roll-up it reads."""
    key = (f"{lo}|{center_id or ''}", hi)
    hit = _pcache.get(key)
    if hit and time.monotonic() - hit[0] < _CACHE_TTL:
        return hit[1]
    value = await _summary(db, lo, hi, center_id)
    if len(_pcache) > 64:
        _pcache.clear()
    _pcache[key] = (time.monotonic(), value)
    return value


async def _summary(db, lo: str, hi: str, center_id: str | None) -> dict:
    e_, r_, d_, p_, pw_, sh_, cp_, pu_ = await asyncio.gather(
        earned(db, lo, hi, center_id), received(db, lo, hi, center_id), dues(db, center_id), payable(db, center_id),
        plan_wash_cost(db, lo, hi, center_id), shop(db, lo, hi) if not center_id else _no_shop(), captain_pay(db, lo, hi, center_id),
        plan_unused_washes(db, center_id),
    )
    return {
        "period": {"from": lo, "to": hi}, "center_id": center_id,
        "earned": e_, "received": r_, "dues": d_, "payable": p_, "plan_wash_cost": pw_, "shop": sh_, "captain_pay": cp_,
        "plan_unused_washes": pu_,
        "gap": r2(e_["total"] - r_["total"]),
    }


async def _no_shop() -> dict:
    return {"revenue": 0.0, "orders": 0, "billed": 0.0, "shipping_and_cod": 0.0, "refunded": 0.0, "scope": "company", "note": "Shop sales are company-wide."}
