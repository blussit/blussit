"""
Open the money history of every older booking — one `opening` line holding the numbers the booking already has.

    cd backend && .venv/bin/python -m app.scripts.backfill_money_events                 (dry run, default — counts only)
    cd backend && .venv/bin/python -m app.scripts.backfill_money_events --apply         (local database only)
    cd backend && .venv/bin/python -m app.scripts.backfill_money_events --apply --allow-remote   (after a backup + the dry run)

What it does (docs/MONEY_SINGLE_SOURCE.md §4 stage 3): for each booking that has no money-history line yet it writes ONE
`opening` line with the booking's CURRENT numbers (amount 0 — no history is invented, no number changes) so that, from then on,
the booking's money history adds up to its own numbers. Then `Admin → Finance → Money Health → Needs Review` lists the old
bookings whose money does not add up, with a suggested fix for each — an admin approves them one by one.

Safety (same shape as the other repair scripts here):
  * Dry run by default: reads only, prints what it would open.
  * --apply on a database that is not on this machine is refused unless you also pass --allow-remote. The admin screen
    (Money Health → Needs Review → Backfill) is the normal way to run it on the real database.
  * Idempotent and resumable: a booking that already has a history line is skipped; it remembers its place in the admin-owned
    setting `money_backfill_state` (a dry run saves nothing).
  * NOT a boot task and never imported by app startup: it only ever runs when someone runs it.
"""
from __future__ import annotations

import argparse
import asyncio

from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import settings
from app.services.money_backfill_service import MoneyBackfillService


async def main(apply: bool, allow_remote: bool, limit: int, center_id: str | None, restart: bool, max_slices: int | None, pause: float) -> None:
    if apply and not settings.mongo_is_local and not allow_remote:
        raise SystemExit("Refusing to --apply: the database is not on this machine. Take a backup, read the dry run, then add --allow-remote.")
    client = AsyncIOMotorClient(settings.MONGO_URI)
    try:
        db = client[settings.MONGO_DB_NAME]
        svc = MoneyBackfillService(db)
        state: dict | None = svc._fresh_state(center_id) if not apply else None  # noqa: SLF001 — a dry run walks its own cursor and saves nothing
        slices = 0
        total = {"scanned": 0, "opened": 0, "skipped": 0, "errors": 0}
        while True:
            res = await svc.run({"id": None, "role": "script", "name": "backfill_money_events"}, limit=limit, center_id=center_id, restart=restart and slices == 0, apply=apply, state=state)
            state = res["state"] if not apply else None
            slices += 1
            for k in total:
                total[k] += res["slice"][k]
            print(f"  slice {slices}: scanned {res['slice']['scanned']}, {'would open' if not apply else 'opened'} {res['slice']['opened']}, skipped {res['slice']['skipped']}, errors {res['slice']['errors']}")
            if res["done"] or (max_slices and slices >= max_slices):
                break
            await asyncio.sleep(pause)
        mode = "APPLIED" if apply else "DRY RUN (nothing written)"
        print(f"[{mode}] scanned {total['scanned']} · {'opened' if apply else 'would open'} {total['opened']} · already had history {total['skipped']} · errors {total['errors']}")
        for e in (res["state"].get("error_samples") or [])[:10]:
            print(f"    error {e.get('booking_number') or e.get('booking_id')}: {e.get('error')}")
    finally:
        client.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write the opening lines (default: dry run)")
    ap.add_argument("--allow-remote", action="store_true", help="allow --apply on a database that is not local")
    ap.add_argument("--limit", type=int, default=500, help="bookings per slice (default 500, max 500)")
    ap.add_argument("--center", default=None, help="only this service center id")
    ap.add_argument("--restart", action="store_true", help="start from the first booking instead of resuming")
    ap.add_argument("--max-slices", type=int, default=None, help="stop after N slices (resume later)")
    ap.add_argument("--pause", type=float, default=0.2, help="seconds to wait between slices (default 0.2)")
    a = ap.parse_args()
    asyncio.run(main(a.apply, a.allow_remote, a.limit, a.center, a.restart, a.max_slices, a.pause))
