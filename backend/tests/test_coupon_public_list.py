"""The public offers list — GET /coupons/available shows only coupons the
admin ticked "Show On Offers Page", in plain words, never secrets."""
import random
from datetime import timedelta

import pytest
from httpx import ASGITransport, AsyncClient

from app.utils.timezone import now_ist

pytestmark = pytest.mark.asyncio
API = "/api/v1/coupons"


def _auth(user_id: str, role: str, tv: int = 0) -> dict:
    from app.core.security import create_access_token

    return {"Authorization": f"Bearer {create_access_token(user_id, role, {'service_center_id': None, 'tv': tv})}"}


def _client():
    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test", timeout=60)


async def _coupon(db, cleanup, **over) -> dict:
    now = now_ist()
    code = f"PL{random.randint(10**6, 10**7 - 1)}"
    doc = {
        "code": code, "coupon_type": "flat", "value": 50.0, "min_order_value": 0, "usage_limit_per_user": 1,
        "total_usage_limit": None, "total_used": 0, "valid_from": now - timedelta(days=1),
        "valid_until": now + timedelta(days=10), "offer_kind": "standard", "is_active": True, "is_deleted": False,
        "applies_to": ["services"], "stackable_with_offers": True, "combine_with_plan": False, "is_public": True,
    }
    doc.update(over)
    res = await db.coupons.insert_one(doc)
    cleanup.append(("coupons", {"_id": res.inserted_id}))
    return {**doc, "_id": res.inserted_id}


async def _list(headers=None) -> dict[str, dict]:
    async with _client() as c:
        res = await c.get(f"{API}/available", headers=headers or {})
    assert res.status_code == 200, res.text
    return {x["code"]: x for x in res.json()["data"]}


async def test_only_listed_live_coupons_show_without_login(db, cleanup):
    shown = await _coupon(db, cleanup, description="Welcome", min_order_value=299, coupon_type="percentage", value=10, max_discount_amount=100)
    hidden = await _coupon(db, cleanup, is_public=False)
    unflagged = await _coupon(db, cleanup)
    await db.coupons.update_one({"_id": unflagged["_id"]}, {"$unset": {"is_public": ""}})
    off = await _coupon(db, cleanup, is_active=False)
    expired = await _coupon(db, cleanup, valid_until=now_ist() - timedelta(days=1))
    later = await _coupon(db, cleanup, valid_from=now_ist() + timedelta(days=2))
    full = await _coupon(db, cleanup, total_usage_limit=3, total_used=3)
    plans_only = await _coupon(db, cleanup, applies_to=["plans"])
    private = await _coupon(db, cleanup, allowed_customer_phones=["9876543210"])
    deleted = await _coupon(db, cleanup, is_deleted=True)

    got = await _list()
    assert shown["code"] in got
    for c in (hidden, unflagged, off, expired, later, full, plans_only, private, deleted):
        assert c["code"] not in got
    row = got[shown["code"]]
    assert row["benefit"] == "10% Off Up To ₹100"
    assert "Minimum Order ₹299" in row["terms"]
    assert row["unavailable_reason"] is None
    # nothing internal leaks
    assert not {"total_used", "total_usage_limit", "usage_limit_per_user", "allowed_customer_phones"} & set(row)


async def test_rules_are_said_in_plain_words(db, cleanup):
    svc = await db.services.find_one({"is_deleted": {"$ne": True}})
    vt = await db.vehicle_types.find_one({})
    c = await _coupon(
        db, cleanup, applicable_service_ids=[str(svc["_id"])], applicable_vehicle_types=[str(vt["_id"])],
        new_customers_only=True, allowed_weekdays=[0, 5], time_window_start="09:00", time_window_end="13:30", stackable_with_offers=False,
    )
    terms = (await _list())[c["code"]]["terms"]
    assert f"On: {svc['name']}" in terms
    assert f"For: {vt['name']}" in terms
    assert "New Customers Only" in terms
    assert "Valid On Mon, Sat" in terms
    assert "Slots Starting 9:00 AM – 1:30 PM" in terms
    assert "Not Valid With The First Wash Offer" in terms


async def test_signed_in_customer_sees_what_they_already_used(db, cleanup):
    res = await db.users.insert_one({"role": "customer", "name": "ZZ Offer Tester", "phone": f"9{random.randint(10**8, 10**9 - 1)}", "is_active": True, "token_version": 0})
    cleanup.append(("users", {"_id": res.inserted_id}))
    user = {"_id": res.inserted_id, "token_version": 0}
    c = await _coupon(db, cleanup)
    other = await _coupon(db, cleanup, new_customers_only=True)
    res = await db.coupon_usages.insert_one({"coupon_id": str(c["_id"]), "user_id": str(user["_id"]), "booking_id": "zz"})
    cleanup.append(("coupon_usages", {"_id": res.inserted_id}))
    got = await _list(_auth(str(user["_id"]), "customer", user.get("token_version", 0)))
    assert got[c["code"]]["unavailable_reason"] == "You Have Already Used This Coupon"
    assert other["code"] in got


async def test_is_public_roundtrips_through_the_admin_api(db, cleanup):
    admin = await db.users.find_one({"role": "admin"})
    headers = _auth(str(admin["_id"]), "admin", admin.get("token_version", 0))
    now = now_ist()
    code = f"PUB{random.randint(10**5, 10**6 - 1)}"
    body = {
        "code": code, "coupon_type": "flat", "value": 40, "valid_from": (now - timedelta(days=1)).isoformat(),
        "valid_until": (now + timedelta(days=5)).isoformat(), "is_public": True,
    }
    async with _client() as c:
        res = await c.post(API, json=body, headers=headers)
        assert res.status_code == 200, res.text
        cid = res.json()["data"]["id"]
        cleanup.append(("coupons", {"code": code}))
        assert res.json()["data"]["is_public"] is True
        assert code in await _list()
        res = await c.put(f"{API}/{cid}", json={"is_public": False}, headers=headers)
        assert res.status_code == 200 and res.json()["data"]["is_public"] is False
    assert code not in await _list()


async def test_expired_and_not_yet_live_coupons_say_which(db, cleanup):
    from app.core.exceptions import BadRequestException
    from app.services.coupon_service import CouponService

    old = await _coupon(db, cleanup, valid_until=now_ist() - timedelta(days=1), valid_from=now_ist() - timedelta(days=5))
    soon = await _coupon(db, cleanup, valid_from=now_ist() + timedelta(days=3))
    svc = CouponService(db)
    with pytest.raises(BadRequestException, match="This Coupon Has Expired"):
        await svc._valid_coupon(old["code"], 500, None, use="services")
    with pytest.raises(BadRequestException, match="This Coupon Starts On"):
        await svc._valid_coupon(soon["code"], 500, None, use="services")
