"""Request latency metrics (p50/p95/p99 per route) + one access-log line per request.

Pure ASGI, so streaming responses and WebSockets are untouched. Keyed by the
ROUTE TEMPLATE (`/api/v1/bookings/{booking_id}`), never the raw path, so
cardinality stays bounded. Histograms live in process memory (fixed buckets);
with several workers each process reports its own numbers.

Exposed by the app at `GET /api/metrics` (Prometheus text) and
`GET /api/metrics/summary` (JSON with estimated p50/p95/p99). Neither is
reachable from the internet: the Caddyfile answers 404 for /api/metrics* and
the compose network is private. `scripts/check-latency.sh` reads the summary.

The access log (`app.access`, JSON in production) carries method, route
template, status, duration_ms, user id + role (once authenticated) and the
request id; health/readiness/metrics probes are skipped and 2xx/3xx are
sampled so the log stays small, while every 4xx/5xx and every slow request
is always logged.
"""
import logging
import random
import re
import time
from contextvars import ContextVar
from typing import Any

access_logger = logging.getLogger("app.access")

# Upper bounds in milliseconds; the last bucket is +Inf.
BUCKETS_MS = (25, 50, 100, 250, 500, 1000, 2500, 5000, 10000)
SLOW_REQUEST_MS = 1000.0
SAMPLE_OK_RATE = 0.1  # fraction of fast 2xx/3xx requests that get an access-log line
_SKIP_LOG_PATHS = ("/api/health", "/api/ready", "/api/metrics")

# A mutable holder so code running in child tasks (BaseHTTPMiddleware runs the
# endpoint in its own task) can report who the caller is back to this outer
# middleware: they mutate the same dict instead of rebinding the variable.
_actor: ContextVar[dict | None] = ContextVar("request_actor", default=None)


def note_actor(user_id: str | None, role: str | None) -> None:
    holder = _actor.get()
    if holder is not None:
        holder["user_id"] = user_id
        holder["role"] = role


_ID_SEGMENT = re.compile(r"/([0-9a-fA-F]{24}|[0-9]{3,}|[0-9a-fA-F-]{32,36})(?=/|$)")


def _template(scope: dict) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None)
    if path:
        return path
    return _ID_SEGMENT.sub("/{id}", scope.get("path", "") or "")


class _Hist:
    __slots__ = ("counts", "total_ms", "n")

    def __init__(self) -> None:
        self.counts = [0] * (len(BUCKETS_MS) + 1)
        self.total_ms = 0.0
        self.n = 0

    def observe(self, ms: float) -> None:
        self.n += 1
        self.total_ms += ms
        for i, bound in enumerate(BUCKETS_MS):
            if ms <= bound:
                self.counts[i] += 1
                return
        self.counts[-1] += 1

    def quantile(self, q: float) -> float:
        """Estimated from the buckets (linear inside the bucket)."""
        if self.n == 0:
            return 0.0
        target = q * self.n
        seen = 0
        lower = 0.0
        for i, c in enumerate(self.counts):
            upper = BUCKETS_MS[i] if i < len(BUCKETS_MS) else BUCKETS_MS[-1] * 2
            if seen + c >= target and c:
                return lower + (upper - lower) * ((target - seen) / c)
            seen += c
            lower = float(upper)
        return float(BUCKETS_MS[-1])


_MAX_SERIES = 600  # hard cap on distinct (method, route, status class) series
_series: dict[tuple[str, str, str], _Hist] = {}
_started = time.time()


def observe(method: str, route: str, status: int, ms: float) -> None:
    key = (method, route, f"{status // 100}xx")
    hist = _series.get(key)
    if hist is None:
        if len(_series) >= _MAX_SERIES:
            key = (method, "(other)", key[2])
            hist = _series.get(key)
        if hist is None:
            hist = _series[key] = _Hist()
    hist.observe(ms)


def reset() -> None:
    _series.clear()


def summary(min_count: int = 1) -> dict[str, Any]:
    rows = []
    totals = _Hist()
    errors = 0
    for (method, route, klass), h in _series.items():
        totals.n += h.n
        totals.total_ms += h.total_ms
        for i, c in enumerate(h.counts):
            totals.counts[i] += c
        if klass == "5xx":
            errors += h.n
        if h.n >= min_count:
            rows.append({
                "method": method, "route": route, "status": klass, "count": h.n,
                "avg_ms": round(h.total_ms / h.n, 1),
                "p50_ms": round(h.quantile(0.5), 1), "p95_ms": round(h.quantile(0.95), 1), "p99_ms": round(h.quantile(0.99), 1),
            })
    rows.sort(key=lambda r: r["p95_ms"], reverse=True)
    from app.core.db_monitor import ops_snapshot  # local import: keeps this module dependency-free

    from app.core import cache as _cache
    from app.core.circuit_breaker import snapshots as breaker_snapshots

    return {
        "db": ops_snapshot(),
        "cache": dict(_cache.stats),
        "circuit_breakers": breaker_snapshots(),
        "uptime_seconds": int(time.time() - _started),
        "requests": totals.n,
        "server_errors": errors,
        "error_rate": round(errors / totals.n, 4) if totals.n else 0.0,
        "p50_ms": round(totals.quantile(0.5), 1),
        "p95_ms": round(totals.quantile(0.95), 1),
        "p99_ms": round(totals.quantile(0.99), 1),
        "routes": rows,
    }


def prometheus_text() -> str:
    lines = [
        "# HELP blussit_http_request_duration_ms Request duration in milliseconds.",
        "# TYPE blussit_http_request_duration_ms histogram",
    ]
    for (method, route, klass), h in sorted(_series.items()):
        labels = f'method="{method}",route="{route}",status="{klass}"'
        cumulative = 0
        for i, bound in enumerate(BUCKETS_MS):
            cumulative += h.counts[i]
            lines.append(f'blussit_http_request_duration_ms_bucket{{{labels},le="{bound}"}} {cumulative}')
        lines.append(f'blussit_http_request_duration_ms_bucket{{{labels},le="+Inf"}} {h.n}')
        lines.append(f"blussit_http_request_duration_ms_sum{{{labels}}} {h.total_ms:.1f}")
        lines.append(f"blussit_http_request_duration_ms_count{{{labels}}} {h.n}")
    return "\n".join(lines) + "\n"


class MetricsMiddleware:
    """Times every HTTP request; see the module docstring."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        holder: dict = {}
        token = _actor.set(holder)
        status = {"code": 500}
        started = time.perf_counter()

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            _actor.reset(token)
            ms = (time.perf_counter() - started) * 1000
            path = scope.get("path", "") or ""
            if not path.startswith(_SKIP_LOG_PATHS):
                route = _template(scope)
                code = status["code"]
                observe(scope.get("method", "GET"), route, code, ms)
                slow = ms >= SLOW_REQUEST_MS
                if code >= 400 or slow or random.random() < SAMPLE_OK_RATE:
                    level = logging.WARNING if (code >= 500 or slow) else logging.INFO
                    access_logger.log(
                        level,
                        "%s %s -> %s in %.0f ms%s",
                        scope.get("method", "GET"), route, code, ms, " (slow)" if slow else "",
                        extra={"http": {"method": scope.get("method"), "route": route, "status": code, "duration_ms": round(ms, 1),
                                        "user_id": holder.get("user_id"), "role": holder.get("role")}},
                    )
