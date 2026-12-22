"""
READ-ONLY report: how many rows each data-retention rule would remove right now (docs/MONEY_SINGLE_SOURCE.md §8.4).

    cd backend && .venv/bin/python -m app.scripts.retention_report
    cd backend && .venv/bin/python -m app.scripts.retention_report --allow-remote

It only COUNTS. There is no --apply: the one deleter is the reminder sweep (app/services/retention_service.py), after a warm-up,
once an hour per rule, only for the short-lived collections in its rule table — money and tax records are not in it at all.
A database that is not on this machine is refused unless you pass --allow-remote (still read-only).
"""
from __future__ import annotations

import argparse
import asyncio

from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import settings
from app.services.retention_service import RetentionService


async def main(allow_remote: bool) -> None:
    if not settings.mongo_is_local and not allow_remote:
        raise SystemExit("Refusing: the database is not on this machine. This report only reads — add --allow-remote to run it anyway.")
    client = AsyncIOMotorClient(settings.MONGO_URI)
    try:
        data = await RetentionService(client[settings.MONGO_DB_NAME]).preview()
    finally:
        client.close()
    print(f"Clean-up switch: {'ON' if data['enabled'] else 'PAUSED'}")
    print(f"{'Rule':32} {'Days':>5} {'Would remove':>14}  Oldest")
    for r in data["rules"]:
        n = f"{r['would_remove']:,}{'+' if r['capped'] else ''}"
        print(f"{r['label']:32} {r['days']:>5} {n:>14}  {r['oldest'] or '-'}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--allow-remote", action="store_true", help="run on a database that is not local (still read-only)")
    args = ap.parse_args()
    asyncio.run(main(args.allow_remote))
