"""Admin → Services, city view: the Offered switch must work for a freshly added center's city after copying."""
from datetime import datetime
from urllib.parse import quote

import pytest
from bson import ObjectId

from tests.factories import make_service_center
from tests.test_service_reorder import _admin_headers
from tests.test_supervisor_rbac import _client

pytestmark = pytest.mark.asyncio

CITIES = ["Zt Indore ", "zt navi mumbai", "Zt St. Louis", "Zt Delhi/NCR", "Zt Bhopal & Sehore", "Zt 100% City"]


async def _svc(db, cleanup, name: str, *, addon: bool) -> str:
    category = await db.categories.find_one({"slug": "car-care"})
    res = await db.services.insert_one({
        "category_id": str(category["_id"]), "name": name, "slug": f"zt-toggle-{ObjectId()}", "vehicle_types": [],
        "price": 100.0, "discounted_price": None, "vehicle_type_prices": {}, "vehicle_type_discounted_prices": {},
        "duration_minutes": 30, "is_addon": addon, "is_active": True, "is_deleted": False, "display_order": 0,
        "created_at": datetime(2030, 1, 1),
    })
    cleanup.append(("services", {"_id": res.inserted_id}))
    return str(res.inserted_id)


async def _center_in(db, cleanup, city: str, pincode: str) -> str:
    center = await make_service_center(db, pincode=pincode)
    await db.service_centers.update_one({"_id": ObjectId(center)}, {"$set": {"location.city": city}})
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    return center


async def _offered(c, city: str, sid: str) -> bool:
    rows = (await c.get("/api/v1/services", params={"page_size": 100, "city": city})).json()["data"]
    return sid in {r["id"] for r in rows}


@pytest.mark.parametrize("city", CITIES)
@pytest.mark.parametrize("addon", [False, True])
async def test_switching_a_copied_city_off_and_on(db, cleanup, city, addon):
    sid = await _svc(db, cleanup, f"ZtToggle {'Add-On' if addon else 'Wash'}", addon=addon)
    await _center_in(db, cleanup, city, "452" + str(abs(hash(city)) % 900 + 100))
    headers = await _admin_headers(db)
    path = quote(city, safe="")
    async with _client() as c:
        copied = await c.post(f"/api/v1/service-centers/cities/{path}/copy", json={"source": ""}, headers=headers)
        assert copied.status_code == 200, copied.text
        assert await _offered(c, city, sid)

        off = await c.put(f"/api/v1/services/{sid}/cities/{path}", json={"available": False}, headers=headers)
        assert off.status_code == 200, off.text
        assert not await _offered(c, city, sid)
        assert await _offered(c, "Indore", sid)  # another city keeps it

        on = await c.put(f"/api/v1/services/{sid}/cities/{path}", json={"available": True}, headers=headers)
        assert on.status_code == 200, on.text
        assert await _offered(c, city, sid)
