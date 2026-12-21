"""Discounts Given — one report of every rupee staff took off, so admin can
see it per period, center and staff member, and the KPIs can show list price
vs discount vs net.

Two sources, never mixed up:
  * PLANS — a plan cart (`custom_plans`, builder or hand-built) is a sale the
    moment it is activated. Its `subtotal` is the list price, `discount_amount`
    what was taken off (the city's automatic tier % + the staff's extra % /
    ₹), `total_amount` what the customer was charged (the amount revenue and
    finance already count, net of both). A cart from before the tier/extra
    split has no tier figure: all of its discount was the staff's.
  * BOOKINGS — `manager_discount` on a booking (already inside the booking's
    total, so revenue is net of it).

Refunds of a discounted plan hand back what was PAID (net), so they are shown
beside the plan figures (`refunded`) rather than netted into the discount.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

# A cart that was sold (money taken / marked paid) has been activated.
_SOLD = {"activated_at": {"$type": "date"}, "is_deleted": {"$ne": True}}

_TIER = {"$ifNull": ["$tier_discount_amount", 0]}
# Old carts (no tier field): the whole discount was the staff's.
_EXTRA = {
    "$cond": [
        {"$eq": [{"$type": "$tier_discount_amount"}, "missing"]},
        {"$ifNull": ["$discount_amount", 0]},
        {"$ifNull": ["$extra_discount_total", 0]},
    ]
}
_EXTRA_PCT_AMT = {"$cond": [{"$eq": [{"$type": "$tier_discount_amount"}, "missing"]}, 0, {"$ifNull": ["$extra_discount_percent_amount", 0]}]}
_EXTRA_RS = {
    "$cond": [
        {"$eq": [{"$type": "$tier_discount_amount"}, "missing"]},
        {"$ifNull": ["$discount_amount", 0]},
        {"$ifNull": ["$extra_discount_amount", 0]},
    ]
}
# Who gave the extra: the stamped staff member, else (old carts) whoever made the cart.
_GIVER = {"$cond": [{"$gt": [_EXTRA, 0]}, {"$ifNull": ["$discount_by", "$created_by"]}, None]}


def _r(x: Any) -> float:
    return round(float(x or 0), 2)


def _plan_match(window: dict, service_center_id: str | None) -> dict:
    match: dict = {**_SOLD, "activated_at": {"$type": "date", **window}}
    if service_center_id:
        match["service_center_id"] = service_center_id
    return match


_PLAN_SUMS = {
    "count": {"$sum": 1},
    "list_price": {"$sum": {"$ifNull": ["$subtotal", 0]}},
    "tier": {"$sum": _TIER},
    "extra_percent": {"$sum": _EXTRA_PCT_AMT},
    "extra_amount": {"$sum": _EXTRA_RS},
    "extra_total": {"$sum": _EXTRA},
    "net": {"$sum": {"$ifNull": ["$total_amount", 0]}},
}


def _plan_block(row: dict | None) -> dict:
    row = row or {}
    tier, extra = _r(row.get("tier")), _r(row.get("extra_total"))
    return {
        "count": int(row.get("count") or 0),
        "list_price": _r(row.get("list_price")),
        "tier_discount": tier,
        "extra_percent_discount": _r(row.get("extra_percent")),
        "extra_amount_discount": _r(row.get("extra_amount")),
        "extra_discount": extra,
        "discount_total": round(tier + extra, 2),
        "net": _r(row.get("net")),
    }


async def plan_discount_totals(db: AsyncIOMotorDatabase, s: datetime, e: datetime, service_center_id: str | None = None) -> dict:
    """List price / discounts / net of the plans sold in [s, e) — the figures
    the KPI blocks show beside plan revenue."""
    rows = await db.custom_plans.aggregate([
        {"$match": _plan_match({"$gte": s, "$lt": e}, service_center_id)},
        {"$group": {"_id": None, **_PLAN_SUMS}},
    ]).to_list(length=1)
    return _plan_block(rows[0] if rows else None)


from app.services import report_buckets  # noqa: E402 — the one definition of the discount buckets

_CAPTAIN_PART = report_buckets.CAPTAIN_DISCOUNT


async def _booking_rows(db, window: dict, service_center_id: str | None, staff_id: str | None) -> list[dict]:
    """Booking discounts by the person who gave them. `manager_discount` is the booking's whole discount; the part the
    captain gave on the spot (`captain_discount`, stamped with his id and time) is counted under the captain, the rest
    under whoever set `manager_discount_by` — so one booking can carry two givers and nothing is counted twice."""
    base: dict = {"is_deleted": {"$ne": True}, "status": {"$ne": "cancelled"}}
    if service_center_id:
        base["service_center_id"] = service_center_id
    manager_match: dict = {
        **base, "manager_discount": {"$gt": 0}, "manager_discount_at": {"$type": "date", **window},
        "$expr": {"$gt": [report_buckets.MANAGER_ONLY_DISCOUNT, 0]},
    }
    if staff_id:
        manager_match["manager_discount_by"] = staff_id
    rows = await db.bookings.aggregate([
        {"$match": manager_match},
        {"$group": {
            "_id": {"staff": "$manager_discount_by", "center": "$service_center_id"},
            "count": {"$sum": 1}, "amount": {"$sum": report_buckets.MANAGER_ONLY_DISCOUNT},
        }},
        {"$limit": 2000},
    ]).to_list(length=2000)
    captain_match: dict = {**base, "captain_discount": {"$gt": 0}, "captain_discount_at": {"$type": "date", **window}}
    if staff_id:
        captain_match["captain_discount_by"] = staff_id
    rows += await db.bookings.aggregate([
        {"$match": captain_match},
        {"$group": {
            "_id": {"staff": "$captain_discount_by", "center": "$service_center_id"},
            "count": {"$sum": 1}, "amount": {"$sum": "$captain_discount"},
        }},
        {"$limit": 2000},
    ]).to_list(length=2000)
    return rows


async def report(
    db: AsyncIOMotorDatabase, window: dict, *, service_center_id: str | None = None, staff_id: str | None = None,
) -> dict:
    """The Discounts Given report for one UTC window ({"$gte":…, "$lt":…}).
    `service_center_id` / `staff_id` narrow it (a manager is always pinned to
    their own center by the caller)."""
    plan_match = _plan_match(window, service_center_id)
    if staff_id:
        # A staff filter keeps the plans where THEY gave the extra.
        plan_match["$expr"] = {"$eq": [_GIVER, staff_id]}
    plan_groups, booking_groups = None, None
    plan_groups = await db.custom_plans.aggregate([
        {"$match": plan_match},
        {"$group": {"_id": {"staff": _GIVER, "center": "$service_center_id"}, **_PLAN_SUMS}},
        {"$limit": 2000},
    ]).to_list(length=2000)
    booking_groups = await _booking_rows(db, window, service_center_id, staff_id)

    totals_plan = _plan_block({
        k: sum(float(g.get(k) or 0) for g in plan_groups)
        for k in ("count", "list_price", "tier", "extra_percent", "extra_amount", "extra_total", "net")
    })
    booking_total = {"count": sum(int(g["count"]) for g in booking_groups), "amount": _r(sum(float(g["amount"] or 0) for g in booking_groups))}
    # Money customers paid ABOVE a discounted bill (a discount never goes to their wallet): refunds staff settle by hand.
    refund_match: dict = {
        "is_deleted": {"$ne": True}, "refund_due_amount": {"$gt": 0}, "refund_due_at": {"$type": "date", **window},
    }
    if service_center_id:
        refund_match["service_center_id"] = service_center_id
    refund_rows = [] if staff_id else await db.bookings.aggregate([
        {"$match": refund_match},
        {"$group": {"_id": None, "count": {"$sum": 1}, "amount": {"$sum": "$refund_due_amount"}}},
    ]).to_list(length=1)
    refund_due = {"count": int(refund_rows[0]["count"]) if refund_rows else 0, "amount": _r(refund_rows[0]["amount"]) if refund_rows else 0.0}

    by_staff: dict[str | None, dict] = {}
    by_center: dict[str | None, dict] = {}

    def staff_row(sid):
        return by_staff.setdefault(sid, {
            "staff_id": sid, "staff_name": None, "role": None, "plans": 0, "plan_extra_discount": 0.0,
            "plan_tier_discount": 0.0, "bookings": 0, "booking_discount": 0.0, "total": 0.0,
        })

    def center_row(cid):
        return by_center.setdefault(cid, {
            "service_center_id": cid, "center_name": None, "plans": 0, "plan_tier_discount": 0.0,
            "plan_extra_discount": 0.0, "bookings": 0, "booking_discount": 0.0, "total": 0.0,
        })

    for g in plan_groups:
        sid, cid = g["_id"].get("staff"), g["_id"].get("center")
        tier, extra = _r(g.get("tier")), _r(g.get("extra_total"))
        count = int(g.get("count") or 0)
        # A person is credited only with what THEY gave (the extra); the city's
        # tier % is automatic and sits on its own line (staff_id None), which
        # also counts the sales nobody gave an extra on.
        person = staff_row(sid)
        person["plans"] += count
        person["plan_extra_discount"] = round(person["plan_extra_discount"] + extra, 2)
        if not staff_id and tier:
            auto = staff_row(None)
            auto["plan_tier_discount"] = round(auto["plan_tier_discount"] + tier, 2)
        center = center_row(cid)
        center["plans"] += count
        center["plan_tier_discount"] = round(center["plan_tier_discount"] + tier, 2)
        center["plan_extra_discount"] = round(center["plan_extra_discount"] + extra, 2)
    for g in booking_groups:
        sid, cid = g["_id"].get("staff"), g["_id"].get("center")
        amount = _r(g.get("amount"))
        for row in (staff_row(sid), center_row(cid)):
            row["bookings"] += int(g.get("count") or 0)
            row["booking_discount"] = round(row["booking_discount"] + amount, 2)

    # Names + roles in two batched lookups.
    staff_ids = [ObjectId(k) for k in by_staff if isinstance(k, str) and ObjectId.is_valid(k)]
    if staff_ids:
        users = {
            str(u["_id"]): u
            for u in await db.users.find({"_id": {"$in": staff_ids}}, {"full_name": 1, "role": 1}).to_list(length=len(staff_ids))
        }
        for sid, row in by_staff.items():
            u = users.get(sid or "")
            if u:
                row["staff_name"], row["role"] = u.get("full_name"), u.get("role")
    center_ids = [ObjectId(k) for k in by_center if isinstance(k, str) and ObjectId.is_valid(k)]
    if center_ids:
        centers = {
            str(c["_id"]): c
            for c in await db.service_centers.find({"_id": {"$in": center_ids}}, {"name": 1}).to_list(length=len(center_ids))
        }
        for cid, row in by_center.items():
            row["center_name"] = (centers.get(cid or "") or {}).get("name")
    for row in by_staff.values():
        row["staff_name"] = row["staff_name"] or ("City Discount (Automatic)" if row["staff_id"] is None else "Unknown")
        row["total"] = round(row["plan_extra_discount"] + row["booking_discount"] + row["plan_tier_discount"], 2)
    for row in by_center.values():
        row["total"] = round(row["plan_tier_discount"] + row["plan_extra_discount"] + row["booking_discount"], 2)

    given_by_staff = round(totals_plan["extra_discount"] + booking_total["amount"], 2)
    return {
        "plans": totals_plan,
        "bookings": booking_total,
        # Paid above a discounted bill and still to be paid back by hand (never wallet money).
        "refund_due": refund_due,
        # Everything taken off: automatic city tier + what staff gave.
        "total_given": round(totals_plan["discount_total"] + booking_total["amount"], 2),
        "given_by_staff": given_by_staff,
        "by_staff": sorted(by_staff.values(), key=lambda r: -r["total"]),
        "by_center": sorted(by_center.values(), key=lambda r: -r["total"]),
    }


async def report_for_days(
    db: AsyncIOMotorDatabase, date_from: str | None, date_to: str | None, *,
    service_center_id: str | None = None, staff_id: str | None = None,
) -> dict:
    """`report` for YYYY-MM-DD bounds (IST days, default the last 30) — the
    same window the collections report uses, so the two always agree."""
    from app.services.payment_service import PaymentService  # local: keeps the import graph unchanged

    window = PaymentService(db)._utc_window(date_from, date_to)
    out = await report(db, window, service_center_id=service_center_id, staff_id=staff_id)
    from app.services.subscription_service import custom_plan_refunds

    out["plans"]["refunded"] = (await custom_plan_refunds(db, window["$gte"], window["$lt"], service_center_id))["amount"]
    out["period"] = {"from": date_from, "to": date_to}
    return out
