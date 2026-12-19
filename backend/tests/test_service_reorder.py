"""Admin orders the washes (and, separately, the add-ons); every list follows it."""
from datetime import datetime

import pytest
from bson import ObjectId

from tests.factories import make_manager, make_service_center
from tests.test_supervisor_rbac import _auth, _client, _supervisor

pytestmark = pytest.mark.asyncio


async def _svc(db, cleanup, name: str, *, addon: bool = False, created: int = 0) -> str:
    category = await db.categories.find_one({"slug": "car-care"})
    res = await db.services.insert_one({
        "category_id": str(category["_id"]), "name": name, "slug": f"zt-order-{ObjectId()}", "vehicle_types": [],
        "price": 100.0, "discounted_price": None, "vehicle_type_prices": {}, "vehicle_type_discounted_prices": {},
        "duration_minutes": 30, "is_addon": addon, "is_active": True, "is_deleted": False, "display_order": 0,
        "created_at": datetime(2030, 1, 1 + created),
    })
    cleanup.append(("services", {"_id": res.inserted_id}))
    return str(res.inserted_id)


async def _admin_headers(db) -> dict:
    admin = await db.users.find_one({"role": "admin"})
    return _auth(str(admin["_id"]), "admin", None, admin.get("token_version", 0))


async def _names(c, prefix: str) -> list[str]:
    rows = (await c.get("/api/v1/services", params={"page_size": 100})).json()["data"]
    return [r["name"] for r in rows if r["name"].startswith(prefix)]


async def test_default_order_is_stable_by_creation(db, cleanup):
    for n in (3, 1, 2):
        await _svc(db, cleanup, f"ZtOrd Wash {n}", created=n)
    async with _client() as c:
        assert await _names(c, "ZtOrd Wash") == ["ZtOrd Wash 1", "ZtOrd Wash 2", "ZtOrd Wash 3"]


async def test_reorder_washes_and_the_public_list_follows(db, cleanup):
    a, b, c3 = [await _svc(db, cleanup, f"ZtOrd Wash {n}", created=n) for n in (1, 2, 3)]
    headers = await _admin_headers(db)
    async with _client() as c:
        res = await c.put("/api/v1/services/reorder", json={"ids": [c3, a, b]}, headers=headers)
        assert res.status_code == 200, res.text
        assert await _names(c, "ZtOrd Wash") == ["ZtOrd Wash 3", "ZtOrd Wash 1", "ZtOrd Wash 2"]
        got = {r["name"]: r["display_order"] for r in (await c.get("/api/v1/services", params={"page_size": 100})).json()["data"] if r["name"].startswith("ZtOrd Wash")}
        assert got == {"ZtOrd Wash 3": 1, "ZtOrd Wash 1": 2, "ZtOrd Wash 2": 3}
    cleanup.append(("audit_logs", {"action": "REORDER_SERVICES", "details.order": [c3, a, b]}))
    assert await db.audit_logs.find_one({"action": "REORDER_SERVICES", "details.order": [c3, a, b]}) is not None


async def test_addons_are_ordered_apart_from_washes(db, cleanup):
    w1 = await _svc(db, cleanup, "ZtOrd Wash A", created=1)
    await _svc(db, cleanup, "ZtOrd Wash B", created=2)
    x1 = await _svc(db, cleanup, "ZtOrd Addon A", addon=True, created=1)
    x2 = await _svc(db, cleanup, "ZtOrd Addon B", addon=True, created=2)
    headers = await _admin_headers(db)
    async with _client() as c:
        assert (await c.put("/api/v1/services/reorder", json={"ids": [x2, x1]}, headers=headers)).status_code == 200
        assert await _names(c, "ZtOrd Wash") == ["ZtOrd Wash A", "ZtOrd Wash B"]  # washes untouched
        assert await _names(c, "ZtOrd Addon") == ["ZtOrd Addon B", "ZtOrd Addon A"]
        assert (await c.put("/api/v1/services/reorder", json={"ids": [w1, x1]}, headers=headers)).status_code == 400


async def test_reorder_refuses_bad_ids_and_orders_inactive_city_only_ones(db, cleanup):
    a = await _svc(db, cleanup, "ZtOrd Wash 1", created=1)
    b = await _svc(db, cleanup, "ZtOrd Wash 2", created=2)
    await db.services.update_one({"_id": ObjectId(a)}, {"$set": {"is_active": False, "primary_listed": False}})
    headers = await _admin_headers(db)
    async with _client() as c:
        assert (await c.put("/api/v1/services/reorder", json={"ids": [a, a]}, headers=headers)).status_code == 400
        assert (await c.put("/api/v1/services/reorder", json={"ids": [a, str(ObjectId())]}, headers=headers)).status_code == 404
        assert (await c.put("/api/v1/services/reorder", json={"ids": ["nope"]}, headers=headers)).status_code == 404
        assert (await c.put("/api/v1/services/reorder", json={"ids": [b, a]}, headers=headers)).status_code == 200
    rows = {str(r["_id"]): r["display_order"] for r in await db.services.find({"_id": {"$in": [ObjectId(a), ObjectId(b)]}}).to_list(5)}
    assert rows == {b: 1, a: 2}


async def test_who_may_reorder(db, cleanup):
    a = await _svc(db, cleanup, "ZtOrd Wash 1", created=1)
    b = await _svc(db, cleanup, "ZtOrd Wash 2", created=2)
    body = {"ids": [b, a]}
    _, view_only = await _supervisor(db, cleanup, {"services": {"view": True}})
    _, editor = await _supervisor(db, cleanup, {"services": {"view": True, "edit": True}})
    center_id = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center_id)}))
    manager_id = await make_manager(db, center_id)
    cleanup.append(("users", {"_id": ObjectId(manager_id)}))
    async with _client() as c:
        assert (await c.put("/api/v1/services/reorder", json=body)).status_code == 401
        assert (await c.put("/api/v1/services/reorder", json=body, headers=_auth(manager_id, "manager", center_id, 0))).status_code == 403
        assert (await c.put("/api/v1/services/reorder", json=body, headers=view_only)).status_code == 403
        assert (await c.put("/api/v1/services/reorder", json=body, headers=editor)).status_code == 200
