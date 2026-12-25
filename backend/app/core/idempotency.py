"""Idempotent POSTs: a retry, a double-click or a flaky-network resend of the SAME
request returns the first result instead of creating a second booking/order.

Two modes, both stored in Mongo (`idempotency_keys`, TTL 24 h) so they hold across
processes and servers:

  * EXPLICIT — the client sends an `Idempotency-Key` header. The result is replayed for
    24 h. Re-using a key with a DIFFERENT body is a 422 (a client bug, never silently
    answered with another request's result).
  * IMPLICIT — no header. The same user sending the byte-identical body to the same route
    within settings.IDEMPOTENCY_IMPLICIT_SECONDS (default 8 s) is a double submit, so it replays the first result.
    This protects every existing client without a frontend change.

A request still running answers 409 IDEMPOTENCY_IN_PROGRESS (retry shortly). A FAILED first
attempt is forgotten immediately, so retrying after an error runs normally.
"""
import hashlib
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pymongo.errors import DuplicateKeyError

from app.core.config import settings
from app.core.exceptions import AppException, ConflictException, ValidationException

logger = logging.getLogger(__name__)

EXPLICIT_WINDOW_SECONDS = 24 * 3600
LEASE_SECONDS = 90  # how long an in-progress claim blocks a duplicate before it is treated as dead
_KEY_OK = re.compile(r"^[A-Za-z0-9._:\-]{8,128}$")


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def request_fingerprint(body: Any) -> str:
    return _digest(json.dumps(jsonable_encoder(body), sort_keys=True, separators=(",", ":"), default=str))


async def run_idempotent(
    db,
    *,
    header_key: str | None,
    scope: str,
    route: str,
    body: Any,
    fn: Callable[[], Awaitable[Any]],
    status_code: int = 200,
):
    """Run `fn()` at most once per (scope, route, key|body). `scope` is the caller's user id
    (or a stable anonymous label); `body` is whatever uniquely describes the request."""
    fingerprint = request_fingerprint(body)
    if header_key is not None:
        if not _KEY_OK.match(header_key):
            raise ValidationException("Idempotency-Key must be 8-128 characters: letters, digits, . _ : -")
        doc_id = _digest("k", scope, route, header_key)
        window = EXPLICIT_WINDOW_SECONDS
    else:
        window = settings.IDEMPOTENCY_IMPLICIT_SECONDS
        if window <= 0:
            return await fn()
        doc_id = _digest("i", scope, route, fingerprint)

    now = datetime.now(timezone.utc)
    claim = {
        "_id": doc_id, "route": route, "fingerprint": fingerprint, "state": "in_progress",
        "created_at": now, "expires_at": now + timedelta(seconds=window), "lease_until": now + timedelta(seconds=LEASE_SECONDS),
    }
    coll = db.idempotency_keys
    for _attempt in range(2):
        try:
            await coll.insert_one(claim)
            break
        except DuplicateKeyError:
            existing = await coll.find_one({"_id": doc_id})
            if existing is None:
                continue  # it vanished between the insert and the read — claim again
            if existing.get("expires_at") and existing["expires_at"].replace(tzinfo=timezone.utc) <= now:
                await coll.delete_one({"_id": doc_id, "expires_at": existing["expires_at"]})
                continue
            if existing.get("fingerprint") != fingerprint:
                raise ValidationException("This Idempotency-Key was already used for a different request.")
            if existing.get("state") == "done":
                return JSONResponse(
                    content=existing["response"], status_code=existing.get("status_code", 200), headers={"Idempotent-Replay": "true"},
                )
            lease = existing.get("lease_until")
            if lease and lease.replace(tzinfo=timezone.utc) > now:
                raise ConflictException("This request is already being processed — please wait a moment.", {"retry_after_seconds": 2})
            # A dead claim (the first attempt's process died): take it over.
            taken = await coll.find_one_and_update(
                {"_id": doc_id, "state": "in_progress", "lease_until": existing.get("lease_until")},
                {"$set": {"lease_until": now + timedelta(seconds=LEASE_SECONDS)}},
            )
            if taken is None:
                raise ConflictException("This request is already being processed — please wait a moment.", {"retry_after_seconds": 2})
            break
    else:
        return await fn()  # could not claim twice in a row: never block the customer on bookkeeping

    try:
        result = await fn()
    except BaseException:
        # Forget a failed attempt so the retry runs for real (the booking was NOT created).
        try:
            await coll.delete_one({"_id": doc_id})
        except Exception:  # noqa: BLE001
            logger.warning("Could not release idempotency claim %s", doc_id)
        raise
    try:
        stored = jsonable_encoder(result)
        await coll.update_one({"_id": doc_id}, {"$set": {"state": "done", "response": stored, "status_code": status_code}})
    except Exception:  # noqa: BLE001 — never fail a request that already succeeded over bookkeeping
        logger.exception("Could not store idempotent response %s", doc_id)
    return result
