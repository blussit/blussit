"""
Money history BACKFILL (docs/MONEY_SINGLE_SOURCE.md §4 stage 3, §6.6) — admin-run, never a boot task.

The money event log (`money_events`) starts empty: a booking gets its first event ("opening") the next time its money changes.
This opens EVERY older booking at once, with ONE `opening` event holding the numbers the booking already has — so the history is
complete from today and `reduce(events) == the booking's own money` for each of them. **No history is invented** and no number is
changed: the opening has amount 0 and a snapshot of what `derive()` says now (the same inference rules a legacy booking is read
with everywhere else — missing `paid_cash` by `payment_method`, `wallet_settled_as`, the legacy tip bucket, …).

How it behaves
  * Preview first (`preview`): counts and a few sample rows, writes nothing.
  * `run` handles a bounded SLICE per call (≤ 500 bookings, each in its own transaction) and remembers its place by `_id` in the
    admin-owned settings doc `money_backfill_state` — so a stop and a later run simply continues; the admin screen (or the
    script) loops until `done`.
  * Idempotent: a booking that already has any ledger event is skipped; the opening's key `ev:{booking}:{seq}` is unique, so two
    runs (or a run racing a live money change) can never write two openings — the loser is counted as skipped.
  * Only reads money fields' documents (exclusion projection of the heavy ones), batches its look-ups (ONE `distinct` per slice).
  * The admin-run route and `python -m app.scripts.backfill_money_events` are the only callers. Boot / deploy never import it.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from app.core.cache_namespaces import bump_settings
from app.services import money_events
from app.services.booking_money import r2

logger = logging.getLogger(__name__)

STATE_KEY = "money_backfill_state"
MAX_SLICE = 500
DEFAULT_SLICE = 200
MAX_ERROR_SAMPLES = 20
MAX_TRIES = 3  # a booking that fails this many slices is listed for the admin and no longer retried
SAMPLE_ROWS = 10


def _projection() -> dict:
    # Same exclusion the Money Health cursor uses: heavy fields no money check reads (an exclusion, never an allow-list).
    from app.services.money_check_service import _HEALTH_EXCLUDE

    return dict(_HEALTH_EXCLUDE)


class MoneyBackfillService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db

    # ------------------------------------------------------------------ state

    async def state(self) -> dict:
        doc = await self.db.settings.find_one({"key": STATE_KEY, "is_deleted": {"$ne": True}})
        return dict((doc or {}).get("value") or {})

    async def _save_state(self, value: dict, admin_id: str | None) -> None:
        now = datetime.now(timezone.utc)
        await self.db.settings.update_one(
            {"key": STATE_KEY},
            {
                "$set": {"value": value, "description": "Where the admin-run money history backfill has got to", "updated_by": admin_id, "updated_at": now},
                "$setOnInsert": {"key": STATE_KEY, "is_deleted": False, "created_at": now},
            },
            upsert=True,
        )
        await bump_settings()

    @staticmethod
    def _fresh_state(center_id: str | None) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        return {"cursor": None, "center_id": center_id, "scanned": 0, "opened": 0, "skipped": 0, "errors": 0, "error_samples": [], "failing": {}, "given_up": [], "done": False, "started_at": now, "updated_at": now}

    # ------------------------------------------------------------------ preview (reads only)

    async def preview(self, *, center_id: str | None = None) -> dict:
        """What a run would do — counts + a few sample rows. Writes nothing."""
        flt: dict = {"is_deleted": {"$ne": True}}
        ev_flt: dict = {"ledger_event": True, "entity_type": {"$exists": False}}  # booking ledgers only (entity events are not bookings)
        if center_id:
            flt["service_center_id"] = center_id
            ev_flt["center_id"] = center_id
        total = await self.db.bookings.count_documents(flt)
        opened_rows = [r async for r in self.db.booking_adjustments.aggregate([{"$match": ev_flt}, {"$group": {"_id": "$booking_id"}}, {"$count": "n"}])]
        opened = int(opened_rows[0]["n"]) if opened_rows else 0
        # a deleted booking is never opened by a run, so a history line it already has must not count as one of the live bookings'
        gone_flt: dict = {"is_deleted": True}
        if center_id:
            gone_flt["service_center_id"] = center_id
        gone = [str(b["_id"]) async for b in self.db.bookings.find(gone_flt, {"_id": 1}).limit(50_000)]
        for i in range(0, len(gone), 2000):
            part = await self.db.booking_adjustments.distinct("booking_id", {"booking_id": {"$in": gone[i:i + 2000]}, "ledger_event": True})
            opened -= len(part)
        opened = max(0, opened)
        cursor = self.db.bookings.find(flt, _projection()).sort("_id", 1).limit(300)
        batch = [b async for b in cursor]
        have = set(await self.db.booking_adjustments.distinct("booking_id", {"booking_id": {"$in": [str(b["_id"]) for b in batch]}, "ledger_event": True}))
        samples = []
        for b in batch:
            if str(b["_id"]) in have or len(samples) >= SAMPLE_ROWS:
                continue
            comp = money_events.components(b)
            samples.append({
                "booking_id": str(b["_id"]), "booking_number": b.get("booking_number"), "status": b.get("status"),
                "total": r2(comp["gross"] / 100 - (comp["disc_other"] + comp["disc_manager"] + comp["disc_captain"]) / 100),
                "received": r2(comp["amount_paid"] / 100), "captain_held": r2(comp["captain_held"] / 100),
            })
        st = await self.state()
        return {
            "enabled": await money_events.enabled(self.db), "bookings": total, "already_opened": min(opened, total),
            "to_open": max(0, total - opened), "samples": samples, "state": st,
            "note": "Each older booking gets one opening line holding the numbers it already has. No number changes.",
        }

    async def status(self) -> dict:
        st = await self.state()
        return {"state": st, "enabled": await money_events.enabled(self.db)}

    # ------------------------------------------------------------------ one booking

    async def open_booking(self, booking_id: Any, *, actor: dict | None = None, corr: str | None = None) -> str:
        """Write ONE opening for a booking that has no ledger event yet, in its own transaction. Returns `opened | skipped`."""
        from app.services.customer_wallet_service import in_transaction

        oid = booking_id if isinstance(booking_id, ObjectId) else ObjectId(str(booking_id))
        bid = str(oid)
        corr = corr or uuid.uuid4().hex

        async def _do(s) -> str:
            fresh = await self.db.bookings.find_one({"_id": oid, "is_deleted": {"$ne": True}}, session=s)
            if not fresh:
                return "skipped"
            if await self.db.booking_adjustments.find_one({"booking_id": bid, "ledger_event": True}, {"_id": 1}, session=s):
                return "skipped"
            seq = await self.db.booking_adjustments.count_documents({"booking_id": bid}, session=s) + 1
            await self.db.booking_adjustments.insert_one(money_events.opening_doc(fresh, seq, corr=corr, intent="backfill", actor=actor, at="backfill"), session=s)
            return "opened"

        try:
            return await in_transaction(self.db, _do)
        except DuplicateKeyError:
            return "skipped"  # a live money change took this sequence number a moment ago: it opened the booking itself

    # ------------------------------------------------------------------ run one slice

    async def run(
        self, admin: dict | None, *, limit: int = DEFAULT_SLICE, center_id: str | None = None, restart: bool = False, apply: bool = True,
        state: dict | None = None,
    ) -> dict:
        """One bounded slice. `apply=False` counts what it would open and saves nothing (a dry-run loop carries the returned
        `state` into the next call). Returns the cumulative state + this slice."""
        limit = max(1, min(int(limit or DEFAULT_SLICE), MAX_SLICE))
        admin_id = (admin or {}).get("id")
        st = dict(state) if state is not None else await self.state()
        st.setdefault("error_samples", [])
        if restart or not st or st.get("center_id") != center_id or st.get("done"):
            st = self._fresh_state(center_id)
        flt: dict = {"is_deleted": {"$ne": True}}
        if center_id:
            flt["service_center_id"] = center_id
        if st.get("cursor"):
            flt["_id"] = {"$gt": ObjectId(st["cursor"])}
        batch = [b async for b in self.db.bookings.find(flt, _projection()).sort("_id", 1).limit(limit)]
        ids = [str(b["_id"]) for b in batch]
        have = set(await self.db.booking_adjustments.distinct("booking_id", {"booking_id": {"$in": ids}, "ledger_event": True})) if ids else set()
        corr = uuid.uuid4().hex
        sl = {"scanned": len(batch), "opened": 0, "skipped": 0, "errors": 0}
        st.setdefault("failing", {})
        st.setdefault("given_up", [])
        held_at: int | None = None  # index of the first booking that failed and must be retried: the cursor stays in front of it
        for i, b in enumerate(batch):
            bid = str(b["_id"])
            if bid in have:
                sl["skipped"] += 1
                continue
            if not apply:
                sl["opened"] += 1  # would open
                continue
            try:
                res = await self.open_booking(b["_id"], actor=admin, corr=corr)
                sl["opened" if res == "opened" else "skipped"] += 1
            except Exception as exc:  # noqa: BLE001 — one bad booking never stops the slice; the first few are shown to the admin
                logger.exception("Money backfill: could not open %s", bid)
                sl["errors"] += 1
                tries = int(st["failing"].get(bid, 0)) + 1
                st["failing"][bid] = tries
                if len(st["error_samples"]) < MAX_ERROR_SAMPLES:
                    st["error_samples"].append({"booking_id": bid, "booking_number": b.get("booking_number"), "error": str(exc)[:200]})
                if tries >= MAX_TRIES:
                    # three failures for the same booking: stop retrying it, list it for the admin, carry on past it
                    if not any(g["booking_id"] == bid for g in st["given_up"]):
                        st["given_up"].append({"booking_id": bid, "booking_number": b.get("booking_number"), "error": str(exc)[:200], "tries": tries})
                elif held_at is None:
                    held_at = i
        done = len(batch) < limit and held_at is None
        if batch:
            if held_at is None:
                st["cursor"] = str(batch[-1]["_id"])
            elif held_at > 0:
                st["cursor"] = str(batch[held_at - 1]["_id"])  # never past a booking that errored: it is read again next slice
            # held_at == 0: the cursor does not move at all
        for k in ("scanned", "opened", "skipped", "errors"):
            st[k] = int(st.get(k, 0)) + sl[k]
        st["done"] = done
        st["updated_at"] = datetime.now(timezone.utc).isoformat()
        if apply:
            await self._save_state(st, admin_id)
        return {"slice": sl, "state": st, "dry_run": not apply, "done": done}
