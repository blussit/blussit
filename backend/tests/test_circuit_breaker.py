"""Circuit breaker states, and that Google Routes / Meta fail fast once their breaker is open."""
import asyncio

import httpx

from app.core.circuit_breaker import CircuitBreaker


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def make(clock, **kw):
    return CircuitBreaker("t-" + str(id(clock)), failure_threshold=3, window_seconds=10, open_seconds=20, now=clock, **kw)


def test_opens_after_threshold_within_window_then_probes_and_closes():
    clock = Clock()
    b = make(clock)
    assert b.allow()
    for _ in range(3):
        b.record_failure()
    assert b.state == "open" and not b.allow()
    clock.t += 19
    assert not b.allow()  # still cooling down
    clock.t += 2
    assert b.allow() and b.state == "half_open"  # exactly one probe
    assert not b.allow()
    b.record_success()
    assert b.state == "closed" and b.allow()


def test_failed_probe_reopens():
    clock = Clock()
    b = make(clock)
    for _ in range(3):
        b.record_failure()
    clock.t += 25
    assert b.allow()
    b.record_failure()
    assert b.state == "open" and not b.allow()
    assert b.opened_count == 2


def test_failures_outside_the_window_do_not_add_up_and_success_resets():
    clock = Clock()
    b = make(clock)
    b.record_failure()
    b.record_failure()
    clock.t += 11  # the first two are now too old
    b.record_failure()
    assert b.state == "closed"
    b.record_failure()
    b.record_success()
    b.record_failure()
    b.record_failure()
    assert b.state == "closed"


def test_routes_fall_back_immediately_when_open(monkeypatch):
    from app.services import route_service

    calls = {"n": 0}

    class Boom:
        async def post(self, *a, **k):
            calls["n"] += 1
            raise httpx.ConnectTimeout("down")

    monkeypatch.setattr(route_service, "shared_client", lambda *a, **k: Boom())
    monkeypatch.setattr(route_service.settings, "GOOGLE_MAPS_SERVER_KEY", "k", raising=False)
    route_service.routes_breaker.record_success()  # known closed state
    loop = asyncio.new_event_loop()
    for _ in range(route_service.routes_breaker.failure_threshold):
        assert loop.run_until_complete(route_service._google_eta(22.7, 75.8, 22.8, 75.9, False)) is None
    assert route_service.routes_breaker.state == "open"
    before = calls["n"]
    # open: no network call at all, and the caller still gets its (None -> haversine) fallback
    assert loop.run_until_complete(route_service._google_eta(22.7, 75.8, 22.8, 75.9, False)) is None
    assert calls["n"] == before
    route_service.routes_breaker.record_success()
