"""app.core.cache: generation-based invalidation, race safety, fail-open, single-flight."""
import asyncio

import pytest

from app.core import cache
from app.core.cache_namespaces import bump_for_collection


@pytest.fixture(autouse=True)
def _reset():
    cache._client = None
    cache._consecutive_failures = 0
    cache._tripped_until = 0.0
    cache._inflight.clear()
    cache.stats.update(hit=0, miss=0, bypass=0, error=0)
    yield


class FakeRedis:
    """In-memory stand-in with the same async surface cache.py uses."""
    def __init__(self):
        self.store: dict[str, str] = {}
        self.fail = False

    async def get(self, key):
        if self.fail:
            raise cache.RedisError("down")
        return self.store.get(key)

    async def set(self, key, value, nx=False, ex=None):
        if self.fail:
            raise cache.RedisError("down")
        if nx and key in self.store:
            return False
        self.store[key] = value
        return True

    def pipeline(self, transaction=False):
        return FakePipe(self)

    async def ping(self):
        if self.fail:
            raise cache.RedisError("down")
        return True

    async def aclose(self):
        pass


class FakePipe:
    def __init__(self, r):
        self.r = r
        self.ops = []

    def incr(self, key):
        self.ops.append(key)

    async def execute(self):
        if self.r.fail:
            raise cache.RedisError("down")
        for key in self.ops:
            self.r.store[key] = str(int(self.r.store.get(key, "0")) + 1)


def install(monkeypatch, fake):
    monkeypatch.setattr(cache, "_get_client", lambda: fake)
    monkeypatch.setattr(cache, "configured", lambda: True)


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_disabled_cache_always_recomputes(monkeypatch):
    monkeypatch.setattr(cache, "configured", lambda: False)
    calls = {"n": 0}

    async def compute():
        calls["n"] += 1
        return {"v": calls["n"]}

    assert run(cache.cached("ns", {"a": 1}, 10, compute)) == {"v": 1}
    assert run(cache.cached("ns", {"a": 1}, 10, compute)) == {"v": 2}
    assert calls["n"] == 2


def test_hit_after_first_miss_skips_compute(monkeypatch):
    fake = FakeRedis()
    install(monkeypatch, fake)
    calls = {"n": 0}

    async def compute():
        calls["n"] += 1
        return {"v": calls["n"]}

    first = run(cache.cached("ns", {"a": 1}, 10, compute))
    second = run(cache.cached("ns", {"a": 1}, 10, compute))
    assert first == second == {"v": 1}
    assert calls["n"] == 1
    assert cache.stats["miss"] == 1 and cache.stats["hit"] == 1


def test_different_params_are_different_keys(monkeypatch):
    fake = FakeRedis()
    install(monkeypatch, fake)
    calls = {"n": 0}

    async def compute():
        calls["n"] += 1
        return calls["n"]

    run(cache.cached("ns", {"a": 1}, 10, compute))
    run(cache.cached("ns", {"a": 2}, 10, compute))
    assert calls["n"] == 2


def test_bump_makes_the_old_entry_unreachable(monkeypatch):
    fake = FakeRedis()
    install(monkeypatch, fake)
    calls = {"n": 0}

    async def compute():
        calls["n"] += 1
        return calls["n"]

    run(cache.cached("ns", {}, 10, compute))
    run(cache.bump("ns"))
    run(cache.cached("ns", {}, 10, compute))
    assert calls["n"] == 2  # the second call recomputed instead of replaying the stale hit


def test_write_mid_query_never_serves_stale_under_the_new_generation(monkeypatch):
    """The race the whole design exists to close: a write commits (and bumps) WHILE a reader's
    Mongo query is still in flight. The reader's (now-stale) result must land under the OLD
    generation only — a later read must recompute, not see the stale value."""
    fake = FakeRedis()
    install(monkeypatch, fake)
    release = asyncio.Event()

    async def slow_compute():
        await release.wait()
        return "stale-value"

    async def main():
        reader = asyncio.ensure_future(cache.cached("ns", {}, 10, slow_compute))
        await asyncio.sleep(0)  # let the reader fetch the generation and start its query
        await cache.bump("ns")  # a write commits and bumps WHILE the reader is still "querying"
        release.set()
        result = await reader
        assert result == "stale-value"  # the reader still gets its own (stale) answer — correct for IT

        async def fresh_compute():
            return "fresh-value"

        assert await cache.cached("ns", {}, 10, fresh_compute) == "fresh-value"  # but nobody else sees "stale-value"

    run(main())


def test_single_flight_one_compute_for_concurrent_identical_misses(monkeypatch):
    fake = FakeRedis()
    install(monkeypatch, fake)
    calls = {"n": 0}

    async def compute():
        calls["n"] += 1
        await asyncio.sleep(0.05)
        return "v"

    async def main():
        results = await asyncio.gather(*[cache.cached("ns", {}, 10, compute) for _ in range(10)])
        assert results == ["v"] * 10
        assert calls["n"] == 1

    run(main())


def test_redis_down_on_read_falls_back_to_compute_without_raising(monkeypatch):
    fake = FakeRedis()
    fake.fail = True
    install(monkeypatch, fake)

    async def compute():
        return "live"

    assert run(cache.cached("ns", {}, 10, compute)) == "live"
    assert cache.stats["error"] >= 1


def test_breaker_trips_after_repeated_failures_and_bypasses(monkeypatch):
    fake = FakeRedis()
    fake.fail = True
    install(monkeypatch, fake)

    async def compute():
        return "live"

    for _ in range(cache._TRIP_AFTER):
        run(cache.cached("ns", {}, 10, compute))
    assert cache._tripped_until > 0
    before = cache.stats["error"]
    run(cache.cached("ns", {}, 10, compute))  # breaker open: short-circuits to bypass, no new Redis call/error
    assert cache.stats["bypass"] >= 1
    assert cache.stats["error"] == before


def test_bump_for_collection_is_a_no_op_for_an_unmapped_collection(monkeypatch):
    fake = FakeRedis()
    install(monkeypatch, fake)
    run(bump_for_collection("some_unrelated_collection"))
    assert fake.store == {}


def test_bump_for_collection_bumps_the_right_namespace(monkeypatch):
    fake = FakeRedis()
    install(monkeypatch, fake)
    run(cache._generation("cat"))  # seed gen:cat = N
    before = fake.store["gen:cat"]
    run(bump_for_collection("services"))
    assert fake.store["gen:cat"] != before


def test_service_center_write_bumps_both_centers_and_catalogue(monkeypatch):
    fake = FakeRedis()
    install(monkeypatch, fake)
    run(cache._generation("ctr")); run(cache._generation("cat"))
    g1, g2 = fake.store["gen:ctr"], fake.store["gen:cat"]
    run(bump_for_collection("service_centers"))
    assert fake.store["gen:ctr"] != g1 and fake.store["gen:cat"] != g2
