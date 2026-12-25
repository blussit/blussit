"""Independent, encrypted, verified database backup to the PRIVATE R2 bucket.

Atlas keeps its own snapshots, but those live inside the same Atlas account/project: a lost login, a
deleted project or a bad cluster operation takes them with the data. This job exports the database
into a second place (Cloudflare R2, private bucket) so there is always a copy outside Atlas.

  python -m app.scripts.backup_mongo                  # export now (the nightly cron job)
  python -m app.scripts.backup_mongo --restore-check  # download the latest, decrypt, compare counts (read-only)
  python -m app.scripts.backup_mongo --restore NAME --into-db SCRATCH_DB
                                                      # load a backup into a DIFFERENT database (never the live one)

How: every collection -> canonical extended-JSON lines (exact BSON types round-trip) -> one gzip -> Fernet
encryption with BACKUP_ENCRYPTION_KEY -> R2 `backups/mongo/YYYY/MM/<name>.jsonl.gz.enc`. The object is read
back and its sha256 compared before the run counts as good. Retention: 30 daily + 12 monthly (the 1st);
older ones are deleted. A run record lands in the `backup_runs` collection (visible to admins/diagnostics).
Ephemeral collections (websocket relay, idempotency claims, distance cache, locks) are skipped.

SECRET: BACKUP_ENCRYPTION_KEY (a Fernet key). Without it the job refuses to run — an unencrypted dump would
contain customer PII. Keep a copy of the key somewhere that is NOT this server.
"""
import argparse
import asyncio
import gzip
import hashlib
import io
import json
import logging
import sys
from datetime import datetime, timedelta, timezone

from bson import json_util
from cryptography.fernet import Fernet, InvalidToken
from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import settings
from app.core import storage

logger = logging.getLogger("backup")

SKIP_COLLECTIONS = frozenset({"ws_events", "idempotency_keys", "road_distance_cache", "locks"})
KEEP_DAILY = 30
KEEP_MONTHLY = 12
JSON_OPTS = json_util.CANONICAL_JSON_OPTIONS


def _fernet() -> Fernet:
    key = (settings.BACKUP_ENCRYPTION_KEY or "").strip()
    if not key:
        raise SystemExit("BACKUP_ENCRYPTION_KEY is not set — refusing to write an unencrypted backup.")
    try:
        return Fernet(key.encode())
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"BACKUP_ENCRYPTION_KEY is not a valid Fernet key: {exc}") from exc


async def export_database(db) -> tuple[bytes, dict[str, int]]:
    """(gzip bytes of one JSON object per line, per-collection document counts)."""
    counts: dict[str, int] = {}
    raw = io.BytesIO()
    with gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=6) as gz:
        for name in sorted(await db.list_collection_names()):
            if name in SKIP_COLLECTIONS or name.startswith("system."):
                continue
            n = 0
            async for doc in db[name].find({}):
                line = json_util.dumps({"c": name, "d": doc}, json_options=JSON_OPTS)
                gz.write(line.encode() + b"\n")
                n += 1
            counts[name] = n
    return raw.getvalue(), counts


def _object_name(now: datetime) -> str:
    return f"{now:%Y-%m-%d_%H%M%S}.jsonl.gz.enc"


async def run_backup() -> dict:
    fernet = _fernet()
    client = AsyncIOMotorClient(settings.MONGO_URI)
    db = client[settings.MONGO_DB_NAME]
    now = datetime.now(timezone.utc)
    run = {"started_at": now, "status": "running", "db": settings.MONGO_DB_NAME}
    run_id = (await db.backup_runs.insert_one(run)).inserted_id
    try:
        data, counts = await export_database(db)
        encrypted = fernet.encrypt(data)
        digest = hashlib.sha256(encrypted).hexdigest()
        key = await storage._r2_upload(
            encrypted, "enc", "application/octet-stream",
            prefix=f"backups/mongo/{now:%Y}/{now:%m}", bucket=settings.R2_PRIVATE_BUCKET_NAME, private=True,
        )
        # Prove it is really there and intact before calling this run good.
        back = await storage._r2_get(settings.R2_PRIVATE_BUCKET_NAME, key)
        if back is None or hashlib.sha256(back).hexdigest() != digest:
            raise RuntimeError("Uploaded backup could not be read back intact")
        await db.backup_runs.update_one({"_id": run_id}, {"$set": {
            "status": "ok", "finished_at": datetime.now(timezone.utc), "key": key, "bytes": len(encrypted),
            "sha256": digest, "collections": len(counts), "documents": sum(counts.values()), "counts": counts,
        }})
        removed = await _apply_retention(db)
        result = {"status": "ok", "key": key, "bytes": len(encrypted), "documents": sum(counts.values()), "collections": len(counts), "pruned": removed}
        logger.warning("Backup OK: %s", result)
        return result
    except BaseException as exc:
        await db.backup_runs.update_one({"_id": run_id}, {"$set": {"status": "failed", "finished_at": datetime.now(timezone.utc), "error": str(exc)[:500]}})
        logger.error("Backup FAILED: %s", exc)
        raise
    finally:
        client.close()


async def _apply_retention(db) -> int:
    ok = await db.backup_runs.find({"status": "ok", "pruned": {"$ne": True}}).sort("started_at", -1).to_list(length=None)
    keep: set = set()
    daily = ok[:KEEP_DAILY]
    keep.update(r["_id"] for r in daily)
    months: dict[str, dict] = {}
    for r in sorted(ok, key=lambda r: r["started_at"]):  # the FIRST run of each month is its monthly copy
        months.setdefault(f"{r['started_at']:%Y-%m}", r)
    for r in list(months.values())[-KEEP_MONTHLY:]:
        keep.add(r["_id"])
    removed = 0
    for r in ok:
        if r["_id"] in keep or not r.get("key"):
            continue
        try:
            await storage._r2_delete(r["key"], settings.R2_PRIVATE_BUCKET_NAME)
            await db.backup_runs.update_one({"_id": r["_id"]}, {"$set": {"pruned": True, "pruned_at": datetime.now(timezone.utc)}})
            removed += 1
        except Exception as exc:  # noqa: BLE001 — retention is best effort; the next run retries
            logger.warning("Could not prune %s: %s", r.get("key"), exc)
    return removed


async def _latest_ok(db, name: str | None = None) -> dict:
    query: dict = {"status": "ok", "pruned": {"$ne": True}}
    if name:
        query["key"] = {"$regex": name}
    run = await db.backup_runs.find_one(query, sort=[("started_at", -1)])
    if not run:
        raise SystemExit("No matching verified backup found in backup_runs.")
    return run


async def _load(run: dict) -> list[tuple[str, dict]]:
    fernet = _fernet()
    blob = await storage._r2_get(settings.R2_PRIVATE_BUCKET_NAME, run["key"])
    if blob is None:
        raise SystemExit(f"Backup object {run['key']} is missing from R2!")
    if hashlib.sha256(blob).hexdigest() != run.get("sha256"):
        raise SystemExit("Backup object does not match its recorded sha256 — it is corrupted.")
    try:
        data = gzip.decompress(fernet.decrypt(blob))
    except InvalidToken:
        raise SystemExit("Cannot decrypt: BACKUP_ENCRYPTION_KEY does not match the key this backup was made with.") from None
    rows = []
    for line in data.splitlines():
        if line:
            row = json_util.loads(line, json_options=JSON_OPTS)
            rows.append((row["c"], row["d"]))
    return rows


async def restore_check() -> dict:
    """Read-only: decrypt the latest backup and compare per-collection counts with the live database."""
    client = AsyncIOMotorClient(settings.MONGO_URI)
    db = client[settings.MONGO_DB_NAME]
    try:
        run = await _latest_ok(db)
        rows = await _load(run)
        per: dict[str, int] = {}
        for c, _ in rows:
            per[c] = per.get(c, 0) + 1
        report = {"backup": run["key"], "taken_at": run["started_at"].isoformat(), "age_hours": round((datetime.now(timezone.utc) - run["started_at"].replace(tzinfo=timezone.utc)).total_seconds() / 3600, 1), "collections": {}}
        for name in ("bookings", "users", "payment_orders", "subscriptions", "services"):
            live = await db[name].estimated_document_count()
            report["collections"][name] = {"backup": per.get(name, 0), "live_now": live}
        report["total_documents_in_backup"] = len(rows)
        report["ok"] = report["age_hours"] < 36 and len(rows) == run.get("documents")
        return report
    finally:
        client.close()


async def restore_into(name: str, into_db: str) -> dict:
    if into_db == settings.MONGO_DB_NAME:
        raise SystemExit("Refusing to restore over the LIVE database. Restore into a scratch database name instead.")
    client = AsyncIOMotorClient(settings.MONGO_URI)
    src = client[settings.MONGO_DB_NAME]
    try:
        run = await _latest_ok(src, name)
        rows = await _load(run)
        target = client[into_db]
        by_coll: dict[str, list] = {}
        for c, d in rows:
            by_coll.setdefault(c, []).append(d)
        for c, docs in by_coll.items():
            for i in range(0, len(docs), 1000):
                await target[c].insert_many(docs[i:i + 1000], ordered=False)
        return {"restored_into": into_db, "backup": run["key"], "collections": len(by_coll), "documents": len(rows)}
    finally:
        client.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--restore-check", action="store_true")
    parser.add_argument("--restore", metavar="NAME", help="part of the backup object name, e.g. 2026-12-26")
    parser.add_argument("--into-db", metavar="DB")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    if args.restore:
        if not args.into_db:
            parser.error("--restore needs --into-db <scratch database name>")
        out = asyncio.run(restore_into(args.restore, args.into_db))
    elif args.restore_check:
        out = asyncio.run(restore_check())
    else:
        out = asyncio.run(run_backup())
    print(json.dumps(out, default=str, indent=2))
    return 0 if out.get("status", "ok") == "ok" and out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
