"""Admin visibility/escape-hatch for the Redis read cache (app/core/cache.py).

Not a correctness control — the cache already invalidates itself on every write that matters
(docs/CACHING_PLAN.md). This exists for support/incident use: see whether the cache is up and
how much it's being hit, and force every cached value out if something ever looks stuck.
"""
import time

from fastapi import APIRouter, Depends

from app.core import cache
from app.core.dependencies import require_admin
from app.core.responses import success

router = APIRouter(prefix="/admin/cache", tags=["Admin"])


@router.get("/stats", dependencies=[Depends(require_admin)])
async def cache_stats():
    redis_up = await cache.ping()
    return success({
        "redis_reachable": redis_up,
        "configured": cache.configured(),
        "breaker_tripped": cache._tripped_until > time.monotonic(),
        **cache.stats,
    })


@router.post("/clear", dependencies=[Depends(require_admin)])
async def clear_cache():
    """Bumps every known namespace — every previously-cached response becomes unreachable;
    nothing is deleted, the next read of each simply recomputes."""
    cleared = await cache.flush_all_generations()
    return success({"namespaces_bumped": cleared}, "Cache cleared")
