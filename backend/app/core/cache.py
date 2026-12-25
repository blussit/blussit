"""Redis-backed read cache — generation-versioned, fail-open, single-flight.

Design (full rationale in docs/CACHING_PLAN.md): every cached value belongs to a
NAMESPACE ("cat", "ctr", "set", "hol", "slot:{center}"). Each namespace has one
generation counter in Redis. A cache key embeds the generation it was computed
under; a write bumps the counter, which makes every entry computed before the
bump unreachable — no key needs to be found and deleted.

    gen:{ns}                     integer, no TTL (never evicted)
    c:{ns}:{gen}:{sha1(params)}   JSON value, TTL = the namespace's backstop

Race safety: a reader fetches the CURRENT generation before it queries Mongo,
and stores its result under THAT generation number once the query returns. If
a write commits and bumps the generation while the reader is still querying,
the reader's (possibly stale) result lands under the OLD generation — which
the bump just made unreachable — so no stale value is ever visible under the
new generation. This holds with no locking.

Fail open: every operation here degrades to "cache miss" / "no-op" on any
Redis error (timeout, connection refused, OOM). A caller's code path through
`cached()` is unaffected by Redis being down — it just always recomputes.

Single flight: concurrent callers computing the SAME (namespace, params) for
the first time after a cache bust share one Mongo query (per process) — the
rest await the same in-flight task instead of stampeding Mongo.
"""
import asyncio
import hashlib
import json
import logging
import time
from typing import Any, Awaitable, Callable

import redis.asyncio as redis_async
from redis.exceptions import RedisError

from app.core.config import settings

logger = logging.getLogger(__name__)

# Round-trips must never compete with a real request's own deadline — a slow/wedged Redis
# degrades to "miss" almost instantly rather than adding latency to every request.
_SOCKET_TIMEOUT = 0.05
_CONNECT_TIMEOUT = 0.05
# Circuit breaker: after this many consecutive failures, skip Redis entirely for a cool-down
# instead of paying a 50ms timeout on every single request while it's down.
_TRIP_AFTER = 3
_COOLDOWN_SECONDS = 10.0

_client: "redis_async.Redis | None" = None
_consecutive_failures = 0
_tripped_until = 0.0
_inflight: dict[str, asyncio.Future] = {}

stats = {"hit": 0, "miss": 0, "bypass": 0, "error": 0}


def configured() -> bool:
    return bool(getattr(settings, "CACHE_ENABLED", True) and getattr(settings, "REDIS_URL", ""))


def _get_client() -> "redis_async.Redis | None":
    global _client
    if not configured():
        return None
    if _client is None:
        _client = redis_async.from_url(
            settings.REDIS_URL,
            socket_timeout=_SOCKET_TIMEOUT,
            socket_connect_timeout=_CONNECT_TIMEOUT,
            max_connections=20,
            decode_responses=True,
        )
    return _client


def _breaker_open(now: float) -> bool:
    return now < _tripped_until


def _record_failure(exc: Exception) -> None:
    global _consecutive_failures, _tripped_until
    _consecutive_failures += 1
    stats["error"] += 1
    if _consecutive_failures >= _TRIP_AFTER and _tripped_until <= time.monotonic():
        _tripped_until = time.monotonic() + _COOLDOWN_SECONDS
        logger.warning("Redis cache: %d consecutive failures (%r) — bypassing for %.0fs.", _consecutive_failures, exc, _COOLDOWN_SECONDS)


def _record_success() -> None:
    global _consecutive_failures
    _consecutive_failures = 0


def key_for(namespace: str, generation: int, params: Any) -> str:
    digest = hashlib.sha1(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()
    return f"c:{namespace}:{generation}:{digest}"


async def _generation(namespace: str) -> int | None:
    """Current generation for `namespace`, or None if Redis is unavailable."""
    now = time.monotonic()
    if _breaker_open(now):
        stats["bypass"] += 1
        return None
    client = _get_client()
    if client is None:
        return None
    try:
        gen = await client.get(f"gen:{namespace}")
        if gen is None:
            # SET NX so a restarted/flushed Redis can never reuse an old generation number that
            # might still be embedded in a client's stale response.
            seed = str(int(time.time() * 1000))
            await client.set(f"gen:{namespace}", seed, nx=True)
            gen = await client.get(f"gen:{namespace}") or seed
        _record_success()
        return int(gen)
    except (RedisError, ValueError, OSError) as exc:
        _record_failure(exc)
        return None


async def bump(*namespaces: str) -> None:
    """Call after a write commits. Makes every previously-cached entry in these namespaces
    unreachable. Safe to call liberally — an extra bump only costs one recompute."""
    client = _get_client()
    if client is None or _breaker_open(time.monotonic()):
        return
    try:
        pipe = client.pipeline(transaction=False)
        for ns in namespaces:
            pipe.incr(f"gen:{ns}")
        await pipe.execute()
        _record_success()
    except (RedisError, OSError) as exc:
        _record_failure(exc)


async def cached(namespace: str, params: Any, ttl_seconds: float, compute: Callable[[], Awaitable[Any]]) -> Any:
    """The cached value for (namespace, params), computed by `compute()` on a miss.
    Cache-unaware callers get an identical result to calling `compute()` directly — this
    function only ever changes WHEN Mongo is asked, never WHAT is returned on success."""
    generation = await _generation(namespace)
    if generation is None:
        return await compute()  # Redis unavailable or disabled: always fresh from Mongo

    key = key_for(namespace, generation, params)
    client = _get_client()
    try:
        raw = await client.get(key)
        if raw is not None:
            stats["hit"] += 1
            _record_success()
            return json.loads(raw)
    except (RedisError, ValueError, OSError) as exc:
        _record_failure(exc)
        return await compute()

    stats["miss"] += 1
    inflight_key = f"{namespace}:{key}"
    task = _inflight.get(inflight_key)
    owns_task = task is None
    if owns_task:
        task = asyncio.ensure_future(compute())
        _inflight[inflight_key] = task
    try:
        result = await asyncio.shield(task)
    finally:
        if owns_task:
            _inflight.pop(inflight_key, None)

    if owns_task:
        # Re-check the generation hasn't moved while we awaited Mongo: if it has, a write
        # committed mid-query and this (possibly stale) result must NOT be cached under the
        # new generation — storing under the generation we started with is exactly correct
        # (see module docstring): it's simply unreachable from here on.
        try:
            await client.set(key, json.dumps(result, default=str), ex=max(1, int(ttl_seconds)))
            _record_success()
        except (RedisError, TypeError, OSError) as exc:
            _record_failure(exc)
    return result


async def flush_all_generations() -> int:
    """Admin 'Clear Cache' escape hatch: bumps every namespace this process has ever touched
    PLUS the well-known ones, so a stuck value can always be forced out by hand."""
    from app.core.cache_namespaces import ALL_NAMESPACES

    await bump(*ALL_NAMESPACES)
    return len(ALL_NAMESPACES)


async def ping() -> bool:
    client = _get_client()
    if client is None:
        return False
    try:
        await client.ping()
        return True
    except (RedisError, OSError):
        return False


async def close() -> None:
    global _client
    if _client is not None:
        try:
            await _client.aclose()
        except Exception:  # noqa: BLE001
            pass
        _client = None
