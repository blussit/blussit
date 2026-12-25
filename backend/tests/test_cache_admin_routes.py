"""Admin cache visibility/clear endpoints (app/routes/v1/cache_admin_routes.py)."""
import pytest
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.asyncio


def _auth(user_id: str, role: str) -> dict:
    from app.core.security import create_access_token

    return {"Authorization": f"Bearer {create_access_token(user_id, role, {'service_center_id': None, 'tv': 0})}"}


def _client():
    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test", timeout=60)


async def test_stats_requires_admin(db):
    a = await db.users.find_one({"role": "admin"})
    c_role = await db.users.find_one({"role": "customer"})
    async with _client() as c:
        r = await c.get("/api/v1/admin/cache/stats", headers=_auth(str(a["_id"]), "admin"))
        assert r.status_code == 200 and "redis_reachable" in r.json()["data"]
        if c_role:
            r2 = await c.get("/api/v1/admin/cache/stats", headers=_auth(str(c_role["_id"]), "customer"))
            assert r2.status_code == 403

    async with _client() as c:
        r3 = await c.get("/api/v1/admin/cache/stats")
        assert r3.status_code == 401


async def test_clear_bumps_every_static_namespace(db, monkeypatch):
    from app.core import cache

    bumped = []

    async def fake_bump(*namespaces):
        bumped.extend(namespaces)

    monkeypatch.setattr(cache, "bump", fake_bump)
    a = await db.users.find_one({"role": "admin"})
    async with _client() as c:
        r = await c.post("/api/v1/admin/cache/clear", headers=_auth(str(a["_id"]), "admin"))
        assert r.status_code == 200
        assert r.json()["data"]["namespaces_bumped"] == 4
    from app.core.cache_namespaces import ALL_NAMESPACES

    assert set(bumped) == set(ALL_NAMESPACES)
