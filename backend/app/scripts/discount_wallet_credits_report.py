"""
READ-ONLY report: customer-wallet credits that came from a discount (before 2026-12-20).

    cd backend && .venv/bin/python -m app.scripts.discount_wallet_credits_report
    cd backend && .venv/bin/python -m app.scripts.discount_wallet_credits_report --days 365 --allow-remote

Founder rule (2026-12-20): a discount NEVER credits the customer's wallet — it only records that the customer paid
less at the location. Older code could return the surplus of a discount made after payment to the wallet
(manager / admin Give Discount "Add To Wallet" / the old auto default, an admin edit that added a discount). From now
on no discount path can do that (MoneyService.settle_after_discount).

This lists the past credits so the founder can decide on reversals BY HAND (a wallet adjustment in Admin → customer
wallet). It never writes anything, never reverses anything, and is not a boot task.

What it lists — from the immutable `booking_adjustments` rows, one per discount / admin edit that moved money:
  * kind "discount": every row with a wallet credit (manager / admin Give Discount) — certainly a discount credit;
  * kind "admin_edit": rows with a wallet credit whose changes include a discount or coupon change. These are marked
    `mixed` when the same edit also changed services / prices (part of the credit may be a removed-service refund,
    which is legitimate) — read the booking history before reversing.

Safety:
  * Reads only (there is no --apply).
  * A database that is not on this machine is refused unless you pass --allow-remote.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from app.core.config import settings

_DISCOUNT_FIELDS = {"manager_discount", "discount", "coupon_discount", "discount_amount"}
_DISCOUNT_LABELS = {"Discount", "Coupon Discount"}
_PRICE_LABELS = {"Services", "Car Type", "Total", "Travel Charge", "Add-Ons", "Price"}


def _credit(row: dict) -> float:
    after_wallet = row.get("wallet_credit")
    try:
        return round(float(after_wallet or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _touches_discount(row: dict) -> bool:
    for c in row.get("changes") or []:
        if str(c.get("field") or "") in _DISCOUNT_FIELDS or str(c.get("label") or "") in _DISCOUNT_LABELS:
            return True
    return any(f in _DISCOUNT_FIELDS for f in (row.get("fields") or []))


def _mixed(row: dict) -> bool:
    for c in row.get("changes") or []:
        label = str(c.get("label") or "")
        field = str(c.get("field") or "")
        if label in _PRICE_LABELS or field in {"service_ids", "services", "vehicle_type", "travel_charge", "subtotal"}:
            return True
    return False


async def report(db: AsyncIOMotorDatabase, *, days: int = 365, limit: int | None = None) -> list[dict]:
    """The discount-caused wallet credits since `days` ago, newest first. Pure read."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    out: list[dict] = []
    cursor = db.booking_adjustments.find(
        {"kind": {"$in": ["discount", "admin_edit"]}, "wallet_credit": {"$gt": 0}, "created_at": {"$gte": since}, "ledger_event": {"$ne": True}},
    ).sort([("created_at", -1), ("_id", -1)])
    if limit:
        cursor = cursor.limit(limit)
    async for row in cursor:
        if row.get("kind") == "admin_edit" and not _touches_discount(row):
            continue  # a removed-service refund — not a discount credit
        out.append({
            "booking_id": row.get("booking_id"), "booking_number": row.get("booking_number"),
            "customer_id": row.get("customer_id"), "amount": _credit(row), "at": row.get("created_at"),
            "kind": row.get("kind"), "actor_name": row.get("actor_name"), "actor_role": row.get("actor_role"),
            "reason": row.get("reason"), "mixed": row.get("kind") == "admin_edit" and _mixed(row),
        })
    ids = [ObjectId(r["customer_id"]) for r in out if r.get("customer_id") and ObjectId.is_valid(str(r["customer_id"]))]
    if ids:
        users = {
            str(u["_id"]): u for u in await db.users.find({"_id": {"$in": list(set(ids))}}, {"full_name": 1, "phone": 1}).to_list(length=None)
        }
        for r in out:
            u = users.get(str(r.get("customer_id")))
            r["customer_name"] = (u or {}).get("full_name")
            r["customer_phone"] = (u or {}).get("phone")
    return out


async def main(allow_remote: bool, days: int, limit: int | None) -> None:
    if not settings.mongo_is_local and not allow_remote:
        raise SystemExit("Refusing: the database is not on this machine. This report only reads — add --allow-remote to run it anyway.")
    client = AsyncIOMotorClient(settings.MONGO_URI)
    try:
        rows = await report(client[settings.MONGO_DB_NAME], days=days, limit=limit)
    finally:
        client.close()
    total = round(sum(r["amount"] for r in rows), 2)
    print(f"[READ ONLY] discount-caused wallet credits in the last {days} days: {len(rows)} (₹{total:g} in all)")
    for r in rows[:200]:
        when = r["at"].strftime("%d %b %Y") if r.get("at") else "—"
        who = f"{r.get('actor_name') or '?'} ({r.get('actor_role') or '?'})"
        flag = "  [mixed — check for a removed service]" if r.get("mixed") else ""
        print(f"  {when}  {r.get('booking_number')}  ₹{r['amount']:g}  {r.get('customer_name') or r.get('customer_id')} {r.get('customer_phone') or ''}  by {who}{flag}")
    print("Nothing was changed. Reverse any of these by hand (Admin → customer wallet) if you decide to.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--allow-remote", action="store_true", help="run on a database that is not local (still read-only)")
    ap.add_argument("--days", type=int, default=365, help="look back N days (default 365)")
    ap.add_argument("--limit", type=int, default=None, help="stop after N rows")
    a = ap.parse_args()
    asyncio.run(main(a.allow_remote, a.days, a.limit))
