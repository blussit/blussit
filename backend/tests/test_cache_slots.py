"""Slot availability caching (docs/CACHING_PLAN.md section 6): a hit skips the database
round trips, a capacity/booking write makes the cache quote the new state immediately, and
booking creation's own atomic re-check is the real safety net regardless of the cache."""
from datetime import timedelta

import pytest

from app.core import cache
from app.core.cache_namespaces import slot_namespace
from app.services.booking_service import BookingService
from app.services.capacity_policy_service import CapacityPolicyService
from app.utils.timezone import now_ist

from tests.factories import make_service_center

pytestmark = pytest.mark.asyncio


class _FakeRedis:
    def __init__(self):
        self.store: dict[str, str] = {}

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.store:
            return False
        self.store[key] = value
        return True

    def pipeline(self, transaction=False):
        ops, r = [], self

        class P:
            def incr(self, key):
                ops.append(key)

            async def execute(self):
                for k in ops:
                    r.store[k] = str(int(r.store.get(k, "0")) + 1)

        return P()


@pytest.fixture
def fake_redis(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr(cache, "_get_client", lambda: fake)
    monkeypatch.setattr(cache, "configured", lambda: True)
    return fake


def _day(offset=2):
    return (now_ist().date() + timedelta(days=offset)).isoformat()


async def test_second_read_is_a_cache_hit_and_skips_the_query(db, fake_redis):
    center_id = await make_service_center(db)
    svc = BookingService(db)
    day = _day()
    hits_before = cache.stats["hit"]
    first = await svc.available_slots(center_id, day)
    second = await svc.available_slots(center_id, day)
    assert first == second
    assert cache.stats["hit"] == hits_before + 1


async def test_different_dates_are_independent_cache_entries(db, fake_redis):
    center_id = await make_service_center(db)
    svc = BookingService(db)
    a = await svc.available_slots(center_id, _day(2))
    b = await svc.available_slots(center_id, _day(3))
    # Not asserting they differ in content (both freshly-seeded centers look alike) — asserting
    # each date got its OWN key, i.e. a write to one date's cache can't satisfy the other's read.
    assert fake_redis.store  # at least one entry landed
    keys_used = [k for k in fake_redis.store if k.startswith(f"c:{slot_namespace(center_id)}:")]
    assert len(keys_used) == 2


async def test_closing_a_slot_is_visible_on_the_very_next_read(db, fake_redis):
    center_id = await make_service_center(db)
    svc = BookingService(db)
    day = _day()
    first = await svc.available_slots(center_id, day)
    some_key = next(s["key"] for s in first if s["status"] != "full")
    await svc.set_slot_capacity(center_id, day, some_key, capacity=None, is_closed=True)
    second = await svc.available_slots(center_id, day)
    row = next(s for s in second if s["key"] == some_key)
    assert row["status"] == "full"  # no stale "available" lingers past the write


async def test_capacity_policy_resync_invalidates_the_whole_center(db, fake_redis):
    center_id = await make_service_center(db, default_slot_capacity=5)
    svc = BookingService(db)
    day = _day()
    await svc.available_slots(center_id, day)  # seed a cache entry
    gen_before = fake_redis.store[f"gen:{slot_namespace(center_id)}"]
    await CapacityPolicyService(db).schedule_change(
        center_id, day, max_bookings_per_day=1, slot_distribution={"09:00-12:00": 1},
        actor_id="tester", actor_role="admin", actor_center_id=None,
    )
    assert fake_redis.store[f"gen:{slot_namespace(center_id)}"] != gen_before


async def test_reader_mid_query_during_a_concurrent_write_never_leaves_a_stale_hit(db, fake_redis, monkeypatch):
    """The generation race, exercised through the real function: a slow query result computed
    BEFORE a concurrent capacity write must not be servable to a later reader once that write
    has landed — covered generically in tests/test_cache.py; this confirms available_slots
    itself reads the generation up front the way cache.cached requires."""
    import asyncio

    center_id = await make_service_center(db)
    svc = BookingService(db)
    day = _day()

    real_uncached = svc._available_slots_uncached
    gate = asyncio.Event()

    async def slow_uncached(cid, d):
        result = await real_uncached(cid, d)
        await gate.wait()
        return result

    monkeypatch.setattr(svc, "_available_slots_uncached", slow_uncached)
    reader = asyncio.ensure_future(svc.available_slots(center_id, day))
    await asyncio.sleep(0)
    key = next(s["key"] for s in await real_uncached(center_id, day) if s["status"] != "full")
    await svc.set_slot_capacity(center_id, day, key, capacity=None, is_closed=True)  # bumps mid-flight
    gate.set()
    await reader  # the in-flight reader still gets its own (now slightly stale) answer

    monkeypatch.setattr(svc, "_available_slots_uncached", real_uncached)
    fresh = await svc.available_slots(center_id, day)
    assert next(s for s in fresh if s["key"] == key)["status"] == "full"  # nobody else sees the stale read
