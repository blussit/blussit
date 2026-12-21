"""
Bring the cash a captain "holds" back in line with what the booking really took.

    cd backend && .venv/bin/python -m app.scripts.reconcile_captain_due                (dry run, default)
    cd backend && .venv/bin/python -m app.scripts.reconcile_captain_due --apply        (local database only)

The case this repairs (2026-12-20): a job was completed and the captain took the cash (₹1,809); afterwards a ₹9
discount was added, so the bill is ₹1,800 — but the cash the captain is recorded as holding (`captain_cash_collected`,
the figure behind the manager's "Take Cash") stayed at ₹1,809. New discounts and edits now move that figure
themselves (MoneyService.on_price_change, `captain_cash_follows`); this finds the bookings it happened to before.

Only touches a booking that is:
  * completed, done by a captain (not a manager's own job);
  * still UNRESOLVED — the captain holds cash for it that the business has not taken yet. Cash already handed in is
    never touched (nothing to fix, by design);
  * holding MORE than the booking received (`captain_cash_collected` > `amount_paid`).
and that no wallet credit was made for. A booking where the customer WAS credited the difference is only listed
(`credited`): the books are consistent as they stand (the customer really paid the higher amount and got it back as
wallet money), so it needs a person's decision, not a script.

Safety (same shape as the other repair scripts here):
  * Dry run by default: reads only, prints what it would change.
  * --apply on a database that is not on this machine is refused unless you also pass --allow-remote.
  * Idempotent (a fixed booking no longer matches) and guarded on the exact values it read.
  * NOT a boot task and never imported by app startup: it only ever runs when someone runs it.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from app.core.config import settings
from app.services import booking_money as bm
from app.services.booking_money import EPSILON
from app.services.captain_cash_reconcile_service import correct_booking, stale_over, wallet_credit_for

# The rules and the write live in app/services/captain_cash_reconcile_service.py — the same code the admin's
# "Check Cash Mismatches" screen uses. This script only walks the bookings and prints.


async def reconcile(db: AsyncIOMotorDatabase, *, apply: bool = False, days: int = 90, limit: int | None = None) -> dict:
    """Find (and with `apply` fix) the stale bookings. Returns {"fixable": [...], "credited": [...], "fixed": [...]}."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    flt = {
        "status": "completed", "is_deleted": {"$ne": True}, "captain_id": {"$nin": [None, ""]},
        "completed_by_role": {"$ne": "manager"}, "completed_at": {"$gte": since},
    }
    out: dict = {"fixable": [], "credited": [], "fixed": [], "skipped": []}
    cursor = db.bookings.find(flt).sort([("completed_at", 1), ("_id", 1)])
    if limit:
        cursor = cursor.limit(limit)
    async for b in cursor:
        over = stale_over(b)
        if over <= EPSILON:
            continue
        bid = str(b["_id"])
        row = {
            "booking_id": bid, "booking_number": b.get("booking_number"), "captain_id": b.get("captain_id"),
            "held_before": bm.captain_cash_held(b), "held_after": bm.r2(bm.captain_cash_held(b) - over),
            "amount_paid": bm.amount_paid_of(b), "over": over, "total": bm.total_of(b),
        }
        credited = await wallet_credit_for(db, bid)
        if credited > EPSILON:
            out["credited"].append({**row, "wallet_credit": credited})
            continue
        out["fixable"].append(row)
        if not apply:
            continue
        done = await correct_booking(db, b, over, via="reconcile_captain_due")
        if not done["ok"]:
            out["skipped"].append({**row, "why": "the booking changed while the script ran"})
            continue
        out["fixed"].append(row)
    return out


async def main(apply: bool, allow_remote: bool, days: int, limit: int | None) -> None:
    if apply and not settings.mongo_is_local and not allow_remote:
        raise SystemExit("Refusing to --apply: the database is not on this machine. Take a backup, read the dry run, then add --allow-remote.")
    client = AsyncIOMotorClient(settings.MONGO_URI)
    try:
        db = client[settings.MONGO_DB_NAME]
        result = await reconcile(db, apply=apply, days=days, limit=limit)
    finally:
        client.close()
    mode = "APPLIED" if apply else "DRY RUN (nothing written)"
    print(f"[{mode}] bookings where the captain holds more cash than the booking took:")
    for key, label in (("fixable", "can be corrected"), ("credited", "customer was credited — decide by hand"), ("skipped", "skipped")):
        rows = result[key]
        print(f"  {label}: {len(rows)}")
        for r in rows[:50]:
            print(f"    {r['booking_number']}  holds ₹{r['held_before']:g} → ₹{r['held_after']:g}  (bill ₹{r['total']:g}, received ₹{r['amount_paid']:g})")
    if apply:
        print(f"  corrected: {len(result['fixed'])}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write the corrections (default: dry run)")
    ap.add_argument("--allow-remote", action="store_true", help="allow --apply on a database that is not local")
    ap.add_argument("--days", type=int, default=90, help="look at jobs completed in the last N days (default 90)")
    ap.add_argument("--limit", type=int, default=None, help="stop after N bookings")
    a = ap.parse_args()
    asyncio.run(main(a.apply, a.allow_remote, a.days, a.limit))
