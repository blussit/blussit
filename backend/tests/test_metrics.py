"""Latency metrics, access-log middleware and the MongoDB command monitor (no database needed)."""
import asyncio
import logging

import httpx
from fastapi import FastAPI

from app.core import db_monitor, metrics


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_quantiles_follow_the_buckets():
    metrics.reset()
    for _ in range(90):
        metrics.observe("GET", "/api/v1/x", 200, 40)    # 25-50 ms bucket
    for _ in range(10):
        metrics.observe("GET", "/api/v1/x", 200, 800)   # 500-1000 ms bucket
    s = metrics.summary()
    row = s["routes"][0]
    assert row["count"] == 100
    assert 25 <= row["p50_ms"] <= 50
    assert 500 <= row["p99_ms"] <= 1000
    assert row["p95_ms"] > row["p50_ms"]
    assert s["error_rate"] == 0.0


def test_error_rate_counts_only_5xx():
    metrics.reset()
    metrics.observe("GET", "/a", 200, 10)
    metrics.observe("GET", "/a", 404, 10)
    metrics.observe("GET", "/a", 500, 10)
    metrics.observe("GET", "/a", 503, 10)
    s = metrics.summary()
    assert s["requests"] == 4 and s["server_errors"] == 2 and s["error_rate"] == 0.5


def test_series_cardinality_is_capped():
    metrics.reset()
    for i in range(metrics._MAX_SERIES + 50):
        metrics.observe("GET", f"/route/{i}", 200, 5)
    assert len(metrics._series) <= metrics._MAX_SERIES + 3  # + one "(other)" series per status class used
    assert any(route == "(other)" for (_m, route, _k) in metrics._series)


def test_prometheus_text_is_cumulative():
    metrics.reset()
    metrics.observe("GET", "/p", 200, 30)
    metrics.observe("GET", "/p", 200, 3000)
    text = metrics.prometheus_text()
    assert 'le="+Inf"} 2' in text
    assert 'blussit_http_request_duration_ms_count{method="GET",route="/p",status="2xx"} 2' in text


def test_middleware_records_template_not_raw_path_and_logs_errors(caplog):
    metrics.reset()
    app = FastAPI()

    @app.get("/things/{thing_id}")
    async def thing(thing_id: str):
        metrics.note_actor("u1", "admin")
        return {"id": thing_id}

    @app.get("/boom")
    async def boom():
        raise RuntimeError("x")

    app.add_middleware(metrics.MetricsMiddleware)

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://t") as c:
            await c.get("/things/abc")
            await c.get("/things/def")
            await c.get("/boom")
            await c.get("/missing")

    with caplog.at_level(logging.INFO, logger="app.access"):
        run(go())
    routes = {(m, r, k) for (m, r, k) in metrics._series}
    assert ("GET", "/things/{thing_id}", "2xx") in routes
    assert ("GET", "/boom", "5xx") in routes
    # every 4xx/5xx line is always logged, with the status and (when known) the caller
    errors = [r for r in caplog.records if getattr(r, "http", None) and r.http["status"] >= 400]
    assert {r.http["status"] for r in errors} == {500, 404}


def test_health_probes_are_not_measured():
    metrics.reset()
    app = FastAPI()

    @app.get("/api/health")
    async def health():
        return {"ok": True}

    app.add_middleware(metrics.MetricsMiddleware)

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            await c.get("/api/health")

    run(go())
    assert metrics.summary()["requests"] == 0


class _Ev:
    def __init__(self, name, micros=1000, rid=1, command=None):
        self.command_name = name
        self.duration_micros = micros
        self.request_id = rid
        self.command = command or {name: "bookings"}


def test_db_monitor_counts_ops_and_flags_slow(caplog):
    db_monitor.reset()
    mon = db_monitor.CommandMonitor()
    for rid, (name, micros) in enumerate([("find", 2000), ("hello", 1000), ("update", 450_000), ("getMore", 900_000)], start=1):
        ev = _Ev(name, micros, rid)
        mon.started(ev)
        mon.succeeded(ev)
    snap = db_monitor.ops_snapshot()
    assert snap["ops_total"] == 3  # the hello heartbeat is not an operation
    assert snap["by_command"] == {"find": 1, "update": 1, "getMore": 1}
    # (the slow log itself is exercised below)


def test_db_monitor_logs_slow_command_with_collection(caplog):
    db_monitor.reset()
    mon = db_monitor.CommandMonitor()
    ev = _Ev("aggregate", 500_000, 7, {"aggregate": "payment_orders"})
    with caplog.at_level(logging.WARNING, logger="app.db"):
        mon.started(ev)
        mon.succeeded(ev)
    assert any("aggregate on payment_orders took 500 ms" in r.getMessage() for r in caplog.records)
    # a slow long-poll (change stream getMore) is expected and never logged
    caplog.clear()
    ev = _Ev("getMore", 5_000_000, 8)
    with caplog.at_level(logging.WARNING, logger="app.db"):
        mon.started(ev)
        mon.succeeded(ev)
    assert not caplog.records
