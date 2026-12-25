"""BaseRepository's write hook bumps the right cache namespace, through the real repository
classes, against a real database — and is a no-op for collections no cache reads from."""
import pytest

from app.core import cache
from app.repositories.catalog_repository import CategoryRepository, ServiceRepository
from app.repositories.user_repository import UserRepository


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
        ops = []
        r = self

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


@pytest.mark.asyncio
async def test_creating_a_service_bumps_catalogue(db, fake_redis):
    repo = ServiceRepository(db)
    await cache._generation("cat")
    before = fake_redis.store["gen:cat"]
    await repo.create({"name": "Test Wash", "category_id": "x", "base_price": 100})
    assert fake_redis.store["gen:cat"] != before


@pytest.mark.asyncio
async def test_soft_deleting_a_category_bumps_catalogue(db, fake_redis):
    repo = CategoryRepository(db)
    created = await repo.create({"name": "Temp Category"})
    await cache._generation("cat")
    before = fake_redis.store["gen:cat"]
    await repo.soft_delete(str(created["_id"]))
    assert fake_redis.store["gen:cat"] != before


@pytest.mark.asyncio
async def test_unrelated_collection_write_does_not_touch_any_namespace(db, fake_redis):
    repo = UserRepository(db)
    before = dict(fake_redis.store)
    doc = await repo.create({"full_name": "Cache Probe", "role": "customer", "phone": "9000000000"})
    await repo.update_by_id(str(doc["_id"]), {"full_name": "Cache Probe Updated"})
    assert fake_redis.store == before  # "users" is not in _COLLECTION_NAMESPACES — correctly inert


@pytest.mark.asyncio
async def test_write_inside_a_session_does_not_bump_the_caller_must(db, fake_redis):
    repo = ServiceRepository(db)
    await cache._generation("cat")
    before = fake_redis.store["gen:cat"]
    async with await db.client.start_session() as session:
        async with session.start_transaction():
            await repo.create({"name": "In Txn", "category_id": "x", "base_price": 50}, session=session)
            assert fake_redis.store["gen:cat"] == before  # not bumped yet — the transaction hasn't committed
    assert fake_redis.store["gen:cat"] == before  # BaseRepository never bumps for a session write; caller's job
