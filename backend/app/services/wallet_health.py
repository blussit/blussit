"""Read-only money health checks for the wallets and coupon counters
(audit CW3 / W1 / CP1). Nothing here writes; every function answers one
question — "does the stored balance / counter equal what its own history
adds up to?" — and returns only the rows where it does not, so the Money
Health screen (and the accountant) can see drift instead of discovering it.

Cost: each function is ONE aggregation over the history collection plus ONE
batched `$in` read of the balances — never a query per customer/captain.
Pass the ids to check (a page, a center's captains); `None` checks everything
and is capped by `limit` so a runaway call cannot scan forever.

Integer paise everywhere inside, so a float `$inc` residue (₹0.0000001) is not
reported as drift: a difference is a difference of at least one paisa.
"""
from __future__ import annotations

from typing import Iterable

from app.services.booking_money import paise

_CREDIT_TYPES = ["credit", "topup"]
_DEBIT_TYPES = ["debit", "withdrawal"]
DEFAULT_LIMIT = 5000


def _ids(values: Iterable | None) -> list[str] | None:
    if values is None:
        return None
    return sorted({str(v) for v in values if v})


async def customer_wallet_drift(db, customer_ids: Iterable | None = None, limit: int = DEFAULT_LIMIT) -> list[dict]:
    """Customers whose `customer_wallets.balance` ≠ Σ `customer_wallet_ledger.amount`
    (the ledger is signed: + credit, − debit). Includes a ledger with no
    wallet and a wallet with no ledger. Row: customer_id, balance, ledger_sum,
    difference (all rupees), entries."""
    ids = _ids(customer_ids)
    match = {"customer_id": {"$in": ids}} if ids is not None else {"customer_id": {"$type": "string"}}
    sums: dict[str, dict] = {}
    async for r in db.customer_wallet_ledger.aggregate([
        {"$match": match},
        {"$group": {"_id": "$customer_id", "total": {"$sum": "$amount"}, "entries": {"$sum": 1}}},
        {"$limit": limit},
    ]):
        sums[r["_id"]] = {"paise": paise(r["total"]), "entries": r["entries"]}
    wallet_filter = {"customer_id": {"$in": ids}} if ids is not None else {"customer_id": {"$in": list(sums)}}
    balances: dict[str, int] = {}
    if ids is not None or sums:
        async for w in db.customer_wallets.find(wallet_filter, {"customer_id": 1, "balance": 1}).limit(limit):
            balances[w["customer_id"]] = paise(w.get("balance"))
    out = []
    for cid in sorted(set(sums) | set(balances)):
        balance = balances.get(cid, 0)
        ledger = sums.get(cid, {}).get("paise", 0)
        if balance != ledger:
            out.append({
                "customer_id": cid, "balance": balance / 100, "ledger_sum": ledger / 100,
                "difference": (balance - ledger) / 100, "entries": sums.get(cid, {}).get("entries", 0),
            })
    return out


async def captain_wallet_drift(db, captain_ids: Iterable | None = None, limit: int = DEFAULT_LIMIT) -> list[dict]:
    """Captains whose `captain_wallets.balance` disagrees with their
    `wallet_transactions`. `wallet_transactions.amount` is stored as an
    absolute value with a `type` (CW4), so a manual adjustment's sign cannot be
    read from the row:
      · no adjustment rows → balance must equal Σ credits − Σ debits;
      · adjustment rows present → balance must equal the newest row's
        `balance_after`.
    Row: captain_id, balance, expected, difference, basis, adjustments."""
    ids = _ids(captain_ids)
    match = {"captain_id": {"$in": ids}} if ids is not None else {"captain_id": {"$type": "string"}}
    pipeline = [
        {"$match": match},
        {"$sort": {"created_at": 1, "_id": 1}},
        {"$group": {
            "_id": "$captain_id",
            "credits": {"$sum": {"$cond": [{"$in": ["$type", _CREDIT_TYPES]}, "$amount", 0]}},
            "debits": {"$sum": {"$cond": [{"$in": ["$type", _DEBIT_TYPES]}, "$amount", 0]}},
            "adjustments": {"$sum": {"$cond": [{"$eq": ["$type", "adjustment"]}, 1, 0]}},
            "last_balance_after": {"$last": "$balance_after"},
            "entries": {"$sum": 1},
        }},
        {"$limit": limit},
    ]
    rows: dict[str, dict] = {}
    async for r in db.wallet_transactions.aggregate(pipeline, allowDiskUse=True):
        rows[r["_id"]] = r
    wallet_filter = {"captain_id": {"$in": ids}} if ids is not None else {"captain_id": {"$in": list(rows)}}
    balances: dict[str, int] = {}
    if ids is not None or rows:
        async for w in db.captain_wallets.find(wallet_filter, {"captain_id": 1, "balance": 1}).limit(limit):
            balances[w["captain_id"]] = paise(w.get("balance"))
    out = []
    for cid in sorted(set(rows) | set(balances)):
        balance = balances.get(cid, 0)
        r = rows.get(cid)
        if r is None:
            expected, basis, adjustments = 0, "no_history", 0
        elif r["adjustments"]:
            expected, basis, adjustments = paise(r["last_balance_after"]), "last_balance_after", r["adjustments"]
        else:
            expected, basis, adjustments = paise(r["credits"]) - paise(r["debits"]), "ledger_sum", 0
        if balance != expected:
            out.append({
                "captain_id": cid, "balance": balance / 100, "expected": expected / 100,
                "difference": (balance - expected) / 100, "basis": basis, "adjustments": adjustments,
            })
    return out


async def coupon_counter_drift(db, limit: int = DEFAULT_LIMIT) -> list[dict]:
    """Coupons whose stored use counters disagree with their usage rows
    (`coupon_usages`, one per booking): `coupons.total_used` and bundle codes'
    `coupon_codes.used_count` against the row count, and each customer's
    `coupon_user_usage.used` against their own rows. Row: kind
    (`total` | `bundle_code` | `per_user`), coupon_id, user_id?, counter, rows."""
    by_coupon: dict[str, int] = {}
    by_user: dict[tuple[str, str], int] = {}
    async for r in db.coupon_usages.aggregate([
        {"$match": {"is_deleted": {"$ne": True}}},
        {"$group": {"_id": {"c": "$coupon_id", "u": "$user_id"}, "n": {"$sum": 1}}},
        {"$limit": limit * 4},
    ], allowDiskUse=True):
        c, u = r["_id"].get("c"), r["_id"].get("u")
        if not c:
            continue
        by_coupon[c] = by_coupon.get(c, 0) + r["n"]
        by_user[(c, u)] = r["n"]

    out: list[dict] = []
    seen: set[str] = set()
    async for c in db.coupons.find({"$or": [{"total_used": {"$gt": 0}}, {"_id": {"$in": _object_ids(by_coupon)}}]}, {"total_used": 1}).limit(limit):
        cid = str(c["_id"])
        seen.add(cid)
        counter, rows = int(c.get("total_used") or 0), by_coupon.get(cid, 0)
        if counter != rows:
            out.append({"kind": "total", "coupon_id": cid, "counter": counter, "rows": rows})
    async for c in db.coupon_codes.find({"$or": [{"used_count": {"$gt": 0}}, {"_id": {"$in": _object_ids(by_coupon)}}]}, {"used_count": 1}).limit(limit):
        cid = str(c["_id"])
        if cid in seen:
            continue
        counter, rows = int(c.get("used_count") or 0), by_coupon.get(cid, 0)
        if counter != rows:
            out.append({"kind": "bundle_code", "coupon_id": cid, "counter": counter, "rows": rows})
    async for c in db.coupon_user_usage.find({}, {"coupon_id": 1, "user_id": 1, "used": 1}).limit(limit):
        counter, rows = int(c.get("used") or 0), by_user.get((c.get("coupon_id"), c.get("user_id")), 0)
        if counter != rows:
            out.append({
                "kind": "per_user", "coupon_id": c.get("coupon_id"), "user_id": c.get("user_id"),
                "counter": counter, "rows": rows,
            })
    return out


def _object_ids(by_coupon: dict[str, int]) -> list:
    from bson import ObjectId

    return [ObjectId(c) for c in by_coupon if ObjectId.is_valid(c)]
