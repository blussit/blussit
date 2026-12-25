"""Every raw Mongo write (bypassing BaseRepository's own cache hook) on a cached collection must
still bump the right generation — these are the explicit `bump_catalogue()` / `bump_centers()` /
`bump_settings()` call sites added at each raw write/transaction-commit point. Real database (the
`db` fixture), fake Redis (same pattern as tests/test_cache.py and tests/test_cache_repository_hook.py)."""
import pytest

from app.core import cache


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
async def test_set_city_sheet_bumps_catalogue(db, fake_redis):
    """ServiceCatalogService.set_city -> catalog_service._set_city_sheet: a raw
    repo.collection.update_one, outside BaseRepository entirely."""
    from app.repositories.catalog_repository import ServiceRepository
    from app.schemas.catalog_schema import CityPrice
    from app.services.catalog_service import ServiceCatalogService

    created = await ServiceRepository(db).create({"name": "Cache City Sheet Test", "category_id": "x", "price": 100, "is_addon": False, "primary_listed": True})
    await cache._generation("cat")
    before = fake_redis.store["gen:cat"]
    await ServiceCatalogService(db).set_city(str(created["_id"]), "Indore", CityPrice(price=150))
    assert fake_redis.store["gen:cat"] != before


@pytest.mark.asyncio
async def test_set_order_bumps_catalogue(db, fake_redis):
    """ServiceRepository.set_order: a raw bulk_write, outside BaseRepository."""
    from app.repositories.catalog_repository import ServiceRepository

    repo = ServiceRepository(db)
    a = await repo.create({"name": "Cache Order A", "category_id": "x", "price": 10, "is_addon": False})
    b = await repo.create({"name": "Cache Order B", "category_id": "x", "price": 10, "is_addon": False})
    await cache._generation("cat")
    before = fake_redis.store["gen:cat"]
    await repo.set_order([str(b["_id"]), str(a["_id"])])
    assert fake_redis.store["gen:cat"] != before


@pytest.mark.asyncio
async def test_copy_city_bumps_catalogue(db, fake_redis):
    """city_pricing.copy_city: a raw update_one per item, outside BaseRepository."""
    from app.services.city_pricing import copy_city

    await cache._generation("cat")
    before = fake_redis.store["gen:cat"]
    result = await copy_city(db, "", "Indore")
    assert result["changed"] > 0
    assert fake_redis.store["gen:cat"] != before


@pytest.mark.asyncio
async def test_create_zone_bumps_centers(db, fake_redis):
    """ZoneService.create_zone: a raw insert_one on service_zones (no repository class exists for
    zones at all)."""
    from app.services.zone_service import ZoneService

    center = await db.service_centers.find_one({"is_deleted": {"$ne": True}})
    assert center is not None
    ring = [[75.00, 22.00], [75.02, 22.00], [75.02, 22.02], [75.00, 22.02]]
    await cache._generation("ctr")
    before = fake_redis.store["gen:ctr"]
    await ZoneService(db).create_zone("Cache Test Zone", str(center["_id"]), ring)
    assert fake_redis.store["gen:ctr"] != before


@pytest.mark.asyncio
async def test_service_center_create_bumps_centers_after_transaction(db, fake_redis):
    """ServiceCenterService.create: repo.create runs INSIDE a transaction (session set), so
    BaseRepository's own hook skips the bump there — the explicit bump_centers() after
    in_transaction() returns is what actually has to fire."""
    from app.schemas.service_center_schema import ServiceCenterCreateRequest, ServiceCenterLocationSchema
    from app.services.service_center_service import ServiceCenterService

    await cache._generation("ctr")
    before = fake_redis.store["gen:ctr"]
    payload = ServiceCenterCreateRequest(
        name="Cache Test Center",
        location=ServiceCenterLocationSchema(address="123 Cache Test Road", city="Indore", state="MP", pincode="452001"),
    )
    await ServiceCenterService(db).create(payload)
    assert fake_redis.store["gen:ctr"] != before


@pytest.mark.asyncio
async def test_vehicle_type_delete_bumps_catalogue(db, fake_redis):
    """VehicleTypeService.delete: soft_delete's own BaseRepository hook bumps once, then a SECOND
    raw update_one (the slug rewrite) must bump again on its own — the generation must have moved
    from where it was before delete() ran at all."""
    from app.repositories.vehicle_type_repository import VehicleTypeRepository
    from app.services.vehicle_type_service import VehicleTypeService

    created = await VehicleTypeRepository(db).create({"name": "Cache Delete VT", "slug": "cache-delete-vt", "is_active": True})
    await cache._generation("cat")
    before = fake_redis.store["gen:cat"]
    await VehicleTypeService(db).delete(str(created["_id"]))
    assert fake_redis.store["gen:cat"] != before
