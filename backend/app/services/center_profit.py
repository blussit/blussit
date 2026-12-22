"""
CENTER PROFIT (docs/MONEY_SINGLE_SOURCE.md §8, KPI audit §3, 12-22): what each service center made, on ONE stated basis, from the
same builders every other screen uses. Read-only; adds no formula of its own beyond the subtraction at the bottom.

BASIS  `accrual_completed_day` — a wash belongs to the IST day it was COMPLETED (Analytics' "Earned"), captain pay belongs to the
day its ledger row is for (`event_day`, else the posting day), manual costs to their entry day. Received / Dues sit beside it
(cash basis) but are NOT part of profit.

DEFINITIONS (rupees; every figure is summed in integer paise, so Σ rows == totals exactly)
  washes             bookings completed in the period.
  earned             `TOTAL` of those bookings — after every discount, tips included, exactly Analytics' bookings "Earned"
                     (`report_buckets.window_match` + `completed_in` + the TOTAL bucket). Plan SALE cash is not here (Plan Sales
                     stays cash-at-sale in Finance); a plan wash is recognised below.
  plan_wash_revenue  Σ `plan_wash_value_paise` of the plan-covered bookings completed in the period (the pass price split per
                     wash, stamped once by `PlanMoney.consume`) — the revenue a plan wash earns when it is DELIVERED.
  captain_pay        captain pay ACCRUED for those days: payroll ledger rows of the earn kinds (commission, adjustments, salary
                     accrual, allowance, bonus incl. plan-wash / society-wash / tip share, deduction) by `event_day`, plus what
                     wallet ("legacy") captains were credited: `captain_earning` of legacy-captain bookings completed in the
                     period (`finance_picture.LEGACY_CAPTAIN`) and society-wash wallet credits (`cp:soc:`, by the wash's
                     `event_day`). A payroll captain's computed-but-unpaid `captain_earning` is NOT counted. Plan-wash and
                     society-wash pay are inside this figure (named separately by `finance_picture.plan_wash_cost`).
                     ATTRIBUTION: a payroll row that belongs to a booking goes to THE BOOKING'S center (exactly like `earned` and a
                     wallet captain's pay — a captain working another center's job puts revenue and cost in the same center);
                     a row with no booking (a salary accrual, an allowance) goes to the center stamped on the row; a row with no
                     center at all is returned in `unallocated.captain_pay`, never dropped. Σ rows + unallocated equals the company
                     accrued figure `finance_picture.captain_pay()['accrued']` reports for the same days (plus the wallet pieces).
  franchise_share    the partner share booked on bookings completed in the period (`franchise_posted_paise` — the running Σ of
                     the booking's `franchise_ledger` share rows), at the franchise center when set, else the booking's center.
  center_costs       MANUAL Finance DEBIT entries tagged to the center (entry day). Excluded on purpose, and listed here so
                     nobody re-adds them: every system-made (locked, `source` set) entry — payroll payouts / advances /
                     deposits (cash settlement of captain pay that is already in captain_pay), franchise settlements
                     (settlement of the franchise share), captain-wallet withdrawals, and 'Customer Refund' (counted in
                     refunds). Manual CREDITS are not netted here (other income stays in Finance).
                     Entries tagged `head_office` (or with no center) are NEVER split: they are returned in
                     `unallocated.center_costs`.
  refunds            money given back to customers on money that was INSIDE `earned` — attributed to the completed day of the
                     booking, like everything else here: for each booking completed in the period the larger of the REFUNDED
                     bucket (payment refunded) and (manager paybacks `paid_back_total` − money held above the bill that has not
                     been returned yet). Money held ABOVE the bill (an overpayment waiting as a refund due, settled by hand or
                     paid back) was never earned, and a cancelled prepaid booking earned nothing — neither lowers profit.
                     The cash view (paybacks + manual refunds by the day paid, every kind) is `refunds_cash`: information only,
                     outside profit.
  profit             earned + plan_wash_revenue − captain_pay − franchise_share − center_costs − refunds (`refunds_cash` is not in it)
  margin_pct         profit ÷ (earned + plan_wash_revenue) × 100 (None when that is 0)
  received           the bookings' money received for the period, the Collections definition (PAID − paybacks − refunded, by
                     scheduled day) — plan sales not included. dues  completed-booking DUE bucket, all time.

SCOPE  `center_ids` None = every center; a list = exactly those (the caller resolves it with `center_selection`). Unallocated
costs are returned only when the caller covers every center. One aggregation per source over all centers (group by center), never
a per-center loop; cached 3 s like the Finance roll-up.
"""
from __future__ import annotations

import asyncio
import time
from datetime import timedelta

from bson import ObjectId

from app.repositories.payroll_repository import EARN_KINDS
from app.services import finance_picture as fp
from app.services import report_buckets
from app.services.booking_money import r2

LINES = ("earned", "plan_wash_revenue", "captain_pay", "franchise_share", "center_costs", "refunds")
LINE_LABELS = {
    "earned": "Earned", "plan_wash_revenue": "Plan Wash Revenue", "captain_pay": "Captain Pay",
    "franchise_share": "Franchise Share", "center_costs": "Center Costs", "refunds": "Refunds",
}
_MONEY = ("earned", "plan_wash_revenue", "captain_pay", "franchise_share", "center_costs", "refunds", "profit", "received", "dues", "refunds_cash")
DRILL_LINES = (*LINES, "refunds_cash")
_CACHE_TTL = 3.0
_cache: dict[tuple, tuple[float, dict]] = {}
_locks: dict[tuple, asyncio.Lock] = {}
HEAD_OFFICE = "head_office"


def clear_cache() -> None:
    _cache.clear()


def _p(value) -> int:
    """rupees (float) → integer paise, half-up once."""
    return int(round(float(value or 0) * 100))


def _scope(center_ids: list[str] | None) -> dict:
    return {} if center_ids is None else {"service_center_id": {"$in": [str(c) for c in center_ids]}}


def _keep(center_ids: list[str] | None, center: str | None) -> bool:
    return center_ids is None or (center is not None and center in center_ids)


def _paise_sum(rows, key="v") -> dict:
    return {r["_id"]: int(r[key] or 0) for r in rows}


# ------------------------------------------------------------------------------------------------------------------- sources


# Money returned to the customer on money that was INSIDE `earned` (see the module docstring). Evaluated per booking:
#   surplus_left = money recorded above the bill that has not been settled by hand yet  (PAID − TOTAL − refund_due_held_resolved, ≥ 0)
#   on_earned    = paybacks above that surplus (a payback of the overpayment is not a refund of earned money)
#   the REFUNDED bucket (payment refunded) is the other route; take the larger so a booking is never counted twice.
_SURPLUS_LEFT = {"$max": [0, {"$subtract": [{"$subtract": [report_buckets.PAID, report_buckets.TOTAL]}, {"$ifNull": ["$refund_due_held_resolved", 0]}]}]}
REFUND_ON_EARNED = {"$max": [
    report_buckets.REFUNDED,
    {"$max": [0, {"$subtract": [{"$ifNull": ["$paid_back_total", 0]}, _SURPLUS_LEFT]}]},
]}


async def _bookings_completed(db, s, e, center_ids) -> dict[str, dict]:
    """washes / earned / plan wash value / legacy wallet pay / refunded money of the bookings completed in [s, e), per center."""
    completed = report_buckets.completed_in(s, e)
    legacy_wash = {"$and": [completed, fp.LEGACY_CAPTAIN]}
    rows = await db.bookings.aggregate([
        {"$match": report_buckets.window_match(s, e, _scope(center_ids) or None)},
        {"$group": {
            "_id": "$service_center_id",
            "washes": report_buckets.count_if(completed),
            "earned": report_buckets.sum_if(completed, report_buckets.TOTAL),
            "plan_value": report_buckets.sum_if(completed, {"$ifNull": ["$plan_wash_value_paise", 0]}),
            "wallet_pay": report_buckets.sum_if(legacy_wash, {"$ifNull": ["$captain_earning", 0]}),
            "refunded": report_buckets.sum_if(completed, REFUND_ON_EARNED),
        }},
    ], allowDiskUse=True).to_list(length=None)
    return {
        r["_id"]: {
            "washes": int(r["washes"] or 0), "earned": _p(r["earned"]), "plan_wash_revenue": int(r["plan_value"] or 0),
            "wallet_pay": _p(r["wallet_pay"]), "refunded": _p(r["refunded"]),
        }
        for r in rows if r["_id"] is not None
    }


async def _franchise(db, s, e, center_ids) -> dict[str, int]:
    """Partner share booked on the bookings completed in the period, per franchise center (paise)."""
    completed = report_buckets.completed_in(s, e)
    center = {"$ifNull": ["$franchise_center_id", "$service_center_id"]}
    rows = await db.bookings.aggregate([
        {"$match": report_buckets.window_match(s, e, {"franchise_posted_paise": {"$gt": 0}})},
        {"$group": {"_id": center, "v": report_buckets.sum_if(completed, {"$ifNull": ["$franchise_posted_paise", 0]})}},
    ], allowDiskUse=True).to_list(length=None)
    return {c: v for c, v in _paise_sum(rows).items() if c is not None and v and _keep(center_ids, c)}


async def _payroll_accrued(db, lo, hi, center_ids) -> tuple[dict[str, int], int]:
    """Payroll earn rows for the period's days → ({center: paise}, unallocated paise) — `finance_picture.payroll_accrued_by_center`
    (the booking's center for a booking row; the row's own center otherwise; no center = unallocated, never dropped)."""
    by_center = await fp.payroll_accrued_by_center(db, lo, hi)
    per: dict[str, int] = {}
    for c, v in by_center.items():
        if c and _keep(center_ids, c):
            per[c] = per.get(c, 0) + v
    return per, int(by_center.get(None) or 0)


async def _society_wallet_pay(db, lo, hi, center_ids) -> tuple[dict[str, int], int]:
    """Society-wash credits paid through a wallet captain's wallet (`cp:soc:` keys), by the wash's `event_day` (the same day basis
    as the payroll rows; rows written before that field existed fall back to the IST day they were posted), per the captain's
    center → ({center: paise}, unallocated paise)."""
    day = {"$ifNull": ["$event_day", {"$dateToString": {"format": "%Y-%m-%d", "date": "$created_at", "timezone": "Asia/Kolkata"}}]}
    rows = await db.wallet_transactions.aggregate([
        {"$match": {"key": {"$regex": "^cp:soc:"}, "$expr": {"$and": [{"$gte": [day, lo]}, {"$lte": [day, hi]}]}}},
        {"$group": {"_id": "$captain_id", "v": {"$sum": {"$cond": [{"$eq": ["$type", "credit"]}, "$amount", {"$multiply": [-1, "$amount"]}]}}}},
    ]).to_list(length=None)
    if not rows:
        return {}, 0
    ids = [r["_id"] for r in rows if r["_id"] and ObjectId.is_valid(r["_id"])]
    centers = {str(u["_id"]): u.get("service_center_id") for u in await db.users.find({"_id": {"$in": [ObjectId(i) for i in ids]}}, {"service_center_id": 1}).to_list(length=None)}
    out: dict[str, int] = {}
    unallocated = 0
    for r in rows:
        c = centers.get(r["_id"])
        if c:
            if _keep(center_ids, c):
                out[c] = out.get(c, 0) + _p(r["v"])
        else:
            unallocated += _p(r["v"])
    return out, unallocated


async def _manual_costs(db, lo, hi, center_ids) -> tuple[dict[str, int], int]:
    """(per-center manual debit entries, unallocated paise). Only MANUAL entries (no `source`): system entries are settlements."""
    match: dict = {"is_deleted": False, "type": "debit", "source": None, "entry_date": {"$gte": lo, "$lte": hi}}
    rows = await db.finance_entries.aggregate([
        {"$match": match}, {"$group": {"_id": "$service_center_id", "v": {"$sum": "$amount_paise"}}},
    ]).to_list(length=None)
    known = {str(c["_id"]) for c in await db.service_centers.find({}, {"_id": 1}).to_list(length=None)}
    per: dict[str, int] = {}
    unallocated = 0
    for r in rows:
        c, v = r["_id"], int(r["v"] or 0)
        if c in known:
            if _keep(center_ids, c):
                per[c] = per.get(c, 0) + v
        else:  # head_office, no center, or an unknown id: never split
            unallocated += v
    return per, unallocated


async def _received(db, lo, hi, center_ids) -> dict[str, dict]:
    """Bookings money received per center — the Collections definition (PAID over non-cancelled bookings scheduled in the window)."""
    from app.services.payment_service import PaymentService

    w = PaymentService._collections_window(lo, hi)
    match = {"is_deleted": {"$ne": True}, "status": {"$ne": "cancelled"}, "scheduled_date": w, **_scope(center_ids)}
    rows = await db.bookings.aggregate([
        {"$match": match},
        {"$group": {"_id": "$service_center_id", "gross": {"$sum": report_buckets.PAID}, "refunded": {"$sum": report_buckets.REFUNDED}}},
    ], allowDiskUse=True).to_list(length=None)
    return {r["_id"]: {"gross": _p(r["gross"]), "refunded": _p(r["refunded"])} for r in rows if r["_id"] is not None}


async def _dues(db, center_ids) -> dict[str, int]:
    match = {"is_deleted": {"$ne": True}, "status": "completed", **_scope(center_ids)}
    rows = await db.bookings.aggregate([
        {"$match": match}, {"$group": {"_id": "$service_center_id", "v": {"$sum": report_buckets.DUE}}},
    ], allowDiskUse=True).to_list(length=None)
    return {r["_id"]: _p(r["v"]) for r in rows if r["_id"] is not None}


# ------------------------------------------------------------------------------------------------------------------- the report


async def center_profit(db, lo: str, hi: str, center_ids: list[str] | None = None) -> dict:
    """The per-center profit for the inclusive IST days `lo`..`hi`. See the module docstring for every definition."""
    key = (lo, hi, None if center_ids is None else tuple(sorted(center_ids)))
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < _CACHE_TTL:
        return hit[1]
    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < _CACHE_TTL:
            return hit[1]
        value = await _compute(db, lo, hi, center_ids)
        if len(_cache) > 64:
            _cache.clear()
        _cache[key] = (time.monotonic(), value)
        return value


async def _compute(db, lo: str, hi: str, center_ids: list[str] | None) -> dict:
    from app.services.payment_service import PaymentService

    s, e = fp._bounds(lo, hi)
    bookings, franchise, (payroll, payroll_unalloc), (society, society_unalloc), (costs, unallocated), received, dues, paid_back = await asyncio.gather(
        _bookings_completed(db, s, e, center_ids), _franchise(db, s, e, center_ids), _payroll_accrued(db, lo, hi, center_ids),
        _society_wallet_pay(db, lo, hi, center_ids), _manual_costs(db, lo, hi, center_ids), _received(db, lo, hi, center_ids),
        _dues(db, center_ids), PaymentService(db)._paid_back(lo, hi),
    )
    # The rows: every center in the selection (admin: every live center) plus any center that has numbers.
    if center_ids is None:
        ids = {str(c["_id"]) for c in await db.service_centers.find({"is_deleted": {"$ne": True}}, {"_id": 1}).to_list(length=None)}
        for src in (bookings, franchise, payroll, society, costs, received, dues):
            ids.update(src)
    else:
        ids = set(center_ids)
    meta = {
        str(c["_id"]): c for c in await db.service_centers.find(
            {"_id": {"$in": [ObjectId(i) for i in ids if ObjectId.is_valid(i)]}}, {"name": 1, "location": 1},
        ).to_list(length=None)
    }
    rows = []
    for cid in ids:
        b = bookings.get(cid) or {}
        back = _p((paid_back.get(cid) or {}).get("amount"))
        r = {
            "washes": int(b.get("washes") or 0),
            "earned": int(b.get("earned") or 0),
            "plan_wash_revenue": int(b.get("plan_wash_revenue") or 0),
            "captain_pay": int(payroll.get(cid) or 0) + int(b.get("wallet_pay") or 0) + int(society.get(cid) or 0),
            "franchise_share": int(franchise.get(cid) or 0),
            "center_costs": int(costs.get(cid) or 0),
            "refunds": int(b.get("refunded") or 0),
            "refunds_cash": back,
            "dues": int(dues.get(cid) or 0),
        }
        rc = received.get(cid) or {"gross": 0, "refunded": 0}
        r["received"] = rc["gross"] - back - rc["refunded"]
        r["profit"] = r["earned"] + r["plan_wash_revenue"] - r["captain_pay"] - r["franchise_share"] - r["center_costs"] - r["refunds"]
        m = meta.get(cid) or {}
        rows.append({"center_id": cid, "center_name": m.get("name") or "Not Assigned", "city": (m.get("location") or {}).get("city"), **r})
    rows.sort(key=lambda r: (-r["profit"], r["center_name"] or ""))
    totals = {k: sum(r[k] for r in rows) for k in ("washes", *_MONEY)}

    def out(r: dict) -> dict:
        base = {k: (r[k] if k in ("center_id", "center_name", "city", "washes") else r2(r[k] / 100)) for k in r}
        denom = r["earned"] + r["plan_wash_revenue"]
        base["margin_pct"] = round(r["profit"] / denom * 100, 1) if denom > 0 else None
        return base

    totals_out = out(totals)
    unalloc = None
    if center_ids is None:
        pay_unalloc = payroll_unalloc + society_unalloc
        unalloc = {
            "center_costs": r2(unallocated / 100), "captain_pay": r2(pay_unalloc / 100),
            "profit_after_unallocated": r2((totals["profit"] - unallocated - pay_unalloc) / 100),
        }
    return {
        "period": {"from": lo, "to": hi}, "basis": "accrual_completed_day",
        "rows": [out(r) for r in rows], "totals": totals_out,
        "unallocated": unalloc,
        "bridge": {k: totals_out[k] for k in (*LINES, "profit")},
    }


# ------------------------------------------------------------------------------------------------------------------- the drill


async def drill(db, line: str, lo: str, hi: str, center_ids: list[str] | None = None, limit: int = 200) -> list[dict]:
    """The records behind one bridge line (up to `limit`, biggest first): bookings, payroll rows, finance entries or paybacks —
    exactly the conditions `center_profit` summed. Each row {kind, id, number, date, center_id, amount, note}."""
    from app.services.payment_service import PaymentService

    if line not in DRILL_LINES:
        return []
    limit = max(1, min(int(limit or 200), 200))
    s, e = fp._bounds(lo, hi)
    completed = report_buckets.completed_in(s, e)
    scope = _scope(center_ids)
    out: list[dict] = []

    async def _bookings(value, extra: dict | None = None, note=None, kind="booking", scoped=True):
        rows = await db.bookings.aggregate([
            {"$match": report_buckets.window_match(s, e, {**(scope if scoped else {}), **(extra or {})})},
            {"$addFields": {"_v": value, "_in": completed}},
            {"$match": {"_in": True, "_v": {"$ne": 0}}},
            {"$sort": {"_v": -1}}, {"$limit": limit},
            {"$project": {"booking_number": 1, "service_center_id": 1, "franchise_center_id": 1, "closed_at": 1, "created_at": 1, "_v": 1}},
        ]).to_list(length=limit)
        for r in rows:
            at = r.get("closed_at") or r.get("created_at")
            out.append({"kind": kind, "id": str(r["_id"]), "number": r.get("booking_number"), "date": at.date().isoformat() if at else None,
                        "center_id": r.get("franchise_center_id") if kind == "franchise" and r.get("franchise_center_id") else r.get("service_center_id"),
                        "amount": r2(float(r["_v"]) / (100 if kind in ("plan_wash", "franchise") else 1)), "note": note or ""})

    if line == "earned":
        await _bookings(report_buckets.TOTAL, note="Billed after discounts, tips included")
    elif line == "plan_wash_revenue":
        await _bookings({"$ifNull": ["$plan_wash_value_paise", 0]}, note="Plan wash value recognised", kind="plan_wash")
    elif line == "franchise_share":
        # The partner share sits on the FRANCHISE center, so the scope is applied in the query (before the limit) on that field.
        extra: dict = {"franchise_posted_paise": {"$gt": 0}}
        if center_ids is not None:
            extra["$expr"] = {"$in": [{"$ifNull": ["$franchise_center_id", "$service_center_id"]}, [str(c) for c in center_ids]]}
        await _bookings({"$ifNull": ["$franchise_posted_paise", 0]}, extra, note="Partner share", kind="franchise", scoped=False)
    elif line == "captain_pay":
        day = {"$ifNull": ["$event_day", "$entry_date"]}
        match: dict = {"is_deleted": {"$ne": True}, "kind": {"$in": list(EARN_KINDS)}, "$expr": {"$and": [{"$gte": [day, lo]}, {"$lte": [day, hi]}]}, **scope}
        match.pop("service_center_id", None)
        pipeline: list = [
            {"$match": match},
            {"$addFields": {"_bid": {"$convert": {"input": "$booking_id", "to": "objectId", "onError": None, "onNull": None}}}},
            {"$lookup": {"from": "bookings", "localField": "_bid", "foreignField": "_id", "pipeline": [{"$project": {"service_center_id": 1}}], "as": "_b"}},
            {"$addFields": {"_center": {"$ifNull": [{"$arrayElemAt": ["$_b.service_center_id", 0]}, "$service_center_id"]}}},
        ]
        if center_ids is not None:  # scope BEFORE the limit
            pipeline.append({"$match": {"_center": {"$in": [str(c) for c in center_ids]}}})
        pipeline += [{"$sort": {"amount_paise": -1}}, {"$limit": limit}]
        for r in await db.payroll_ledger.aggregate(pipeline).to_list(length=limit):
            out.append({"kind": "payroll", "id": str(r["_id"]), "number": r.get("booking_number"), "date": r.get("event_day") or r.get("entry_date"),
                        "center_id": r.get("_center"), "amount": r2(int(r.get("amount_paise") or 0) / 100),
                        "note": f"{r.get('kind')}{(' · ' + str(r.get('adjustment_kind'))) if r.get('adjustment_kind') else ''}"})
        await _bookings({"$cond": [fp.LEGACY_CAPTAIN, {"$ifNull": ["$captain_earning", 0]}, 0]}, note="Wallet captain earning", kind="wallet_pay")
        out.sort(key=lambda r: -abs(r["amount"]))
        del out[limit:]
    elif line == "center_costs":
        match = {"is_deleted": False, "type": "debit", "source": None, "entry_date": {"$gte": lo, "$lte": hi}}
        if center_ids is not None:
            match["service_center_id"] = {"$in": list(center_ids)}
        for r in await db.finance_entries.find(match).sort("amount_paise", -1).limit(limit).to_list(length=limit):
            out.append({"kind": "finance_entry", "id": str(r["_id"]), "number": r.get("category"), "date": r.get("entry_date"),
                        "center_id": r.get("service_center_id"), "amount": r2(int(r.get("amount_paise") or 0) / 100), "note": r.get("title") or ""})
    elif line == "refunds":
        await _bookings(REFUND_ON_EARNED, note="Refunded money that was inside earned")
    elif line == "refunds_cash":
        w = PaymentService(db)._utc_window(lo, hi)
        pm: dict = {"created_at": w}
        if center_ids is not None:
            pm["service_center_id"] = {"$in": list(center_ids)}
        for r in await db.customer_paybacks.find(pm).sort("amount", -1).limit(limit).to_list(length=limit):
            out.append({"kind": "payback", "id": str(r["_id"]), "number": r.get("booking_number"), "date": r["created_at"].date().isoformat() if r.get("created_at") else None,
                        "center_id": r.get("service_center_id"), "amount": r2(r.get("amount")), "note": "Paid back to the customer"})
        mm: dict = {"is_deleted": False, "source": "customer_refund", "entry_date": {"$gte": lo, "$lte": hi}}
        if center_ids is not None:
            mm["service_center_id"] = {"$in": list(center_ids)}
        for r in await db.finance_entries.find(mm).sort("amount_paise", -1).limit(limit).to_list(length=limit):
            out.append({"kind": "manual_refund", "id": str(r["_id"]), "number": r.get("reference"), "date": r.get("entry_date"),
                        "center_id": r.get("service_center_id"), "amount": r2(int(r.get("amount_paise") or 0) / 100), "note": "Refund settled by hand"})
        out.sort(key=lambda r: -r["amount"])
        del out[limit:]
    return out
