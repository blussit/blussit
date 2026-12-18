"""Build Your Plan (founder 2026-12-18): the customer picks a car type, washes
and how many of each; the discount follows admin tiers; every price is the
city price of the service center that does the washes. One pricing function
(CustomPlanService._price) serves the quote, the customer checkout and the
staff sale; a pass remembers its city and the per-wash price paid.

Razorpay is stubbed; local Mongo only."""
import itertools
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.core.exceptions import BadRequestException
from app.schemas.custom_plan_schema import CustomPlanCreateRequest, CustomPlanPreviewRequest
from app.schemas.payment_schema import CreateOrderRequest
from app.services import payment_service, plan_builder_settings
from app.services.custom_plan_service import CustomPlanService
from app.services.payment_service import PaymentService
from app.services.subscription_service import UserSubscriptionService

from tests.factories import get_any_active_plan, get_hatchback_type_id, make_customer, make_manager, make_service_center
from tests.society_factories import auth, client, make_admin

pytestmark = pytest.mark.asyncio
_seq = itertools.count(1)
API = "/api/v1"


class _StubOrders:
    def create(self, payload):
        return {"id": f"order_pb_{next(_seq):06d}", **payload}


class _StubLinks:
    def create(self, payload):
        n = next(_seq)
        return {"id": f"plink_pb_{n:06d}", "short_url": f"https://rzp.io/l/pb{n}", **payload}

    def cancel(self, link_id):
        return {"id": link_id, "status": "cancelled"}


class _StubClient:
    order = _StubOrders()
    payment_link = _StubLinks()


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setattr(payment_service.settings, "RAZORPAY_KEY_ID", "rzp_test_stub")
    monkeypatch.setattr(payment_service.settings, "RAZORPAY_KEY_SECRET", "stub_secret_key")
    monkeypatch.setattr(payment_service, "_razorpay_client", lambda: _StubClient())


@pytest.fixture(autouse=True)
async def _tidy(db):
    since = datetime.now(timezone.utc) - timedelta(seconds=1)
    first = ObjectId.from_datetime(since)
    yield
    for name in ("user_subscriptions", "payment_orders", "custom_plans", "bookings", "notifications", "audit_logs"):
        await db[name].delete_many({"_id": {"$gte": first}})
    # Never sweep users / services by id: the seeded reference rows are minutes old at the first test.
    await db.users.delete_many({"phone": {"$regex": r"^97\d{8}$"}, "full_name": "Walk In"})
    await db.vehicles.delete_many({"registration_number": {"$regex": "^MP09PB"}})
    await db.services.delete_many({"slug": {"$regex": "^pb-"}})
    await db.pass_claims.delete_many({"created_at": {"$gte": since}})
    await db.settings.update_one(
        {"key": plan_builder_settings.SETTING_KEY}, {"$set": {"value": {"fixed_plans_open": True}}}, upsert=True,
    )
    plan_builder_settings.reset_cache()


def _sheet(price: float, hatch: str) -> dict:
    return {
        "available": True, "price": price, "discounted_price": None, "original_price": None,
        "vehicle_type_prices": {hatch: price}, "vehicle_type_discounted_prices": {}, "vehicle_type_original_prices": {},
    }


async def _service(db, name: str, price: float, hatch: str, city_pricing: dict | None = None) -> str:
    base = await db.services.find_one({"slug": "star-wash"})
    doc = {k: v for k, v in base.items() if k != "_id"}
    n = next(_seq)
    doc.update({
        "name": f"{name} {n}", "slug": f"pb-{name.lower().replace(' ', '-')}-{n}", "price": price, "discounted_price": None,
        "original_price": None, "vehicle_type_prices": {hatch: price}, "vehicle_type_discounted_prices": {},
        "vehicle_type_original_prices": {}, "vehicle_types": [], "is_active": True, "is_addon": False, "primary_listed": True,
        "prepaid_only": False, "city_pricing": city_pricing or {},
    })
    return str((await db.services.insert_one(doc)).inserted_id)


@pytest.fixture
async def rig(db, cleanup):
    hatch = await get_hatchback_type_id(db)
    indore = await make_service_center(db, pincode="711001", latitude=22.9001, longitude=75.9001)
    mumbai = await make_service_center(db, pincode="722002", latitude=19.0001, longitude=72.8001)
    await db.service_centers.update_one({"_id": ObjectId(mumbai)}, {"$set": {"location.city": "Mumbai", "location.state": "MH"}})
    cleanup.append(("service_centers", {"_id": {"$in": [ObjectId(indore), ObjectId(mumbai)]}}))
    wash = await _service(db, "PB Wash", 400, hatch, {"mumbai": _sheet(700, hatch)})
    indore_only = await _service(db, "PB Indore Only", 300, hatch, {"mumbai": {"available": False}})
    manager_i = await make_manager(db, indore)
    manager_m = await make_manager(db, mumbai)
    admin = await make_admin(db, cleanup)
    customer = await make_customer(db)
    for uid in (manager_i, manager_m, customer):
        cleanup.append(("users", {"_id": ObjectId(uid)}))
    return {
        "hatch": hatch, "indore": indore, "mumbai": mumbai, "wash": wash, "indore_only": indore_only,
        "manager_i": manager_i, "manager_m": manager_m, "admin": admin, "customer": customer,
    }


def _body(rig, count: int = 4, *, service: str | None = None, **extra) -> dict:
    return {"vehicle_type_id": rig["hatch"], "items": [{"service_id": service or rig["wash"], "count": count}], **extra}


def _plate() -> str:
    return f"MP09PB{next(_seq):04d}"


async def _quote(rig, who: tuple[str, str, str | None], body: dict):
    async with client() as c:
        return await c.post(f"{API}/plans/build/quote", json=body, headers=auth(*who))


def _admin(rig):
    return (rig["admin"], "admin", None)


def _customer(rig):
    return (rig["customer"], "customer", None)


# ------------------------------------------------------------------ tiers


async def test_tier_boundaries_and_next_tier(db, rig):
    tiers = plan_builder_settings.DEFAULT_TIERS
    assert [plan_builder_settings.discount_for(tiers, n)[0] for n in (1, 3, 4, 7, 8, 11, 12, 30)] == [0, 0, 5, 5, 10, 10, 15, 15]
    assert plan_builder_settings.discount_for(tiers, 3)[1] == {"min_washes": 4, "percent": 5}
    assert plan_builder_settings.discount_for(tiers, 12)[1] is None
    for n, percent in ((3, 0), (4, 5), (8, 10), (12, 15)):
        res = await _quote(rig, _admin(rig), _body(rig, n, service_center_id=rig["indore"]))
        data = res.json()["data"]
        assert res.status_code == 200 and data["discount_percent"] == percent and data["total_washes"] == n
        assert data["subtotal"] == 400 * n and data["discount_amount"] == round(400 * n * percent / 100)
        assert data["total"] == data["subtotal"] - data["discount_amount"] and isinstance(data["total"], int)
        assert data["per_wash_effective"] == round(data["total"] / n)
    res = await _quote(rig, _admin(rig), _body(rig, 3, service_center_id=rig["indore"]))
    assert res.json()["data"]["next_tier"] == {"min_washes": 4, "percent": 5, "more_washes": 1}
    res = await _quote(rig, _admin(rig), _body(rig, 12, service_center_id=rig["indore"]))
    assert res.json()["data"]["next_tier"] is None


async def test_admin_settings_validated_saved_and_admin_only(db, rig):
    async with client() as c:
        public = await c.get(f"{API}/plans/build/config")
        assert public.status_code == 200 and public.json()["data"]["tiers"] == plan_builder_settings.DEFAULT_TIERS
        assert public.json()["data"]["max_per_service"] == 30
        for bad in ([{"min_washes": 8, "percent": 10}, {"min_washes": 4, "percent": 15}],  # washes not increasing
                    [{"min_washes": 4, "percent": 10}, {"min_washes": 8, "percent": 5}],   # smaller discount for more washes
                    [{"min_washes": 4, "percent": 95}],                                    # over 90 %
                    [{"min_washes": 0, "percent": 5}]):
            assert (await c.put(f"{API}/plans/build/settings", json={"plan_discount_tiers": bad}, headers=auth(*_admin(rig)))).status_code == 400
        assert (await c.put(f"{API}/plans/build/settings", json={"plan_discount_tiers": [{"min_washes": 2, "percent": 20}]}, headers=auth(*_customer(rig)))).status_code == 403
        ok = await c.put(f"{API}/plans/build/settings", json={"plan_discount_tiers": [{"min_washes": 2, "percent": 20}]}, headers=auth(*_admin(rig)))
        assert ok.status_code == 200 and ok.json()["data"]["plan_discount_tiers"] == [{"min_washes": 2, "percent": 20}]
        assert ok.json()["data"]["fixed_plans_open"] is True  # the other setting is untouched
        got = await c.get(f"{API}/plans/build/settings", headers=auth(*_admin(rig)))
        assert got.json()["data"]["plan_discount_tiers"] == [{"min_washes": 2, "percent": 20}]
    assert await db.settings_history.count_documents({"key": plan_builder_settings.SETTING_KEY}) >= 1
    res = await _quote(rig, _admin(rig), _body(rig, 2, service_center_id=rig["indore"]))
    assert res.json()["data"]["discount_percent"] == 20


# ------------------------------------------------------------ city / center


async def test_price_differs_per_center_city(db, rig):
    a = (await _quote(rig, _admin(rig), _body(rig, 1, service_center_id=rig["indore"]))).json()["data"]
    b = (await _quote(rig, _admin(rig), _body(rig, 1, service_center_id=rig["mumbai"]))).json()["data"]
    assert (a["city"], b["city"]) == ("Indore", "Mumbai")
    assert a["lines"][0]["unit_price"] == 400 and b["lines"][0]["unit_price"] == 700
    assert a["service_center_id"] == rig["indore"] and b["service_center_id"] == rig["mumbai"]


async def test_service_not_offered_in_city_is_refused_by_name(db, rig):
    ok = await _quote(rig, _admin(rig), _body(rig, 1, service=rig["indore_only"], service_center_id=rig["indore"]))
    assert ok.status_code == 200
    res = await _quote(rig, _admin(rig), _body(rig, 1, service=rig["indore_only"], service_center_id=rig["mumbai"]))
    assert res.status_code == 400
    name = (await db.services.find_one({"_id": ObjectId(rig["indore_only"])}))["name"]
    assert name in res.json()["message"] and "Mumbai" in res.json()["message"]


async def test_center_resolved_from_address_and_customer_cannot_pick(db, rig):
    mumbai_pin = {"latitude": 19.0001, "longitude": 72.8001, "pincode": "722002"}
    indore_pin = {"latitude": 22.9001, "longitude": 75.9001, "pincode": "711001"}
    m = await _quote(rig, _customer(rig), _body(rig, 1, address=mumbai_pin))
    assert m.status_code == 200 and m.json()["data"]["service_center_id"] == rig["mumbai"] and m.json()["data"]["lines"][0]["unit_price"] == 700
    i = await _quote(rig, _customer(rig), _body(rig, 1, address=indore_pin))
    assert i.json()["data"]["service_center_id"] == rig["indore"] and i.json()["data"]["lines"][0]["unit_price"] == 400
    # A center id sent by a customer is ignored — the address decides.
    sneaky = await _quote(rig, _customer(rig), _body(rig, 1, address=indore_pin, service_center_id=rig["mumbai"]))
    assert sneaky.json()["data"]["service_center_id"] == rig["indore"]
    # No address, no center: asked for it, never guessed.
    none = await _quote(rig, _customer(rig), _body(rig, 1))
    assert none.status_code == 400 and "address" in none.json()["message"].lower()
    # A saved address of the customer's own works; someone else's doesn't.
    saved = await db.addresses.insert_one({"owner_id": rig["customer"], "line1": "x", "city": "Mumbai", "pincode": "722002", "latitude": 19.0001, "longitude": 72.8001, "is_deleted": False})
    ok = await _quote(rig, _customer(rig), _body(rig, 1, address_id=str(saved.inserted_id)))
    assert ok.json()["data"]["service_center_id"] == rig["mumbai"]
    other = await make_customer(db)
    res = await _quote(rig, (other, "customer", None), _body(rig, 1, address_id=str(saved.inserted_id)))
    assert res.status_code == 404
    await db.addresses.delete_one({"_id": saved.inserted_id})
    await db.users.delete_one({"_id": ObjectId(other)})


async def test_manager_is_forced_to_own_center(db, rig):
    res = await _quote(rig, (rig["manager_i"], "manager", rig["indore"]), _body(rig, 1, service_center_id=rig["mumbai"]))
    data = res.json()["data"]
    assert data["service_center_id"] == rig["indore"] and data["lines"][0]["unit_price"] == 400
    res = await _quote(rig, (rig["manager_m"], "manager", rig["mumbai"]), _body(rig, 1))
    assert res.json()["data"]["lines"][0]["unit_price"] == 700


# --------------------------------------------------------- customer checkout


async def _build(rig, body: dict, who=None):
    async with client() as c:
        return await c.post(f"{API}/plans/build", json=body, headers=auth(*(who or _customer(rig))))


async def test_customer_checkout_activates_with_locked_city_price(db, rig, gateway):
    pin = {"latitude": 19.0001, "longitude": 72.8001, "pincode": "722002"}
    body = _body(rig, 4, address=pin)
    quote = (await _quote(rig, _customer(rig), body)).json()["data"]
    assert quote["total"] == 4 * 700 - 140 and quote["discount_percent"] == 5
    plate = _plate()
    res = await _build(rig, {**body, "registration_number": plate, "expected_total": quote["total"]})
    assert res.status_code == 200, res.text
    out = res.json()["data"]
    assert out["amount"] == quote["total"] * 100 and out["currency"] == "INR" and out["order_id"].startswith("order_pb_")
    assert out["key_id"] and out["quote"]["total"] == quote["total"]
    cart = await db.custom_plans.find_one({"_id": ObjectId(out["custom_plan_id"])})
    assert cart["status"] == "draft" and cart["service_city"] == "Mumbai" and cart["discount_percent"] == 5
    assert cart["service_center_id"] == rig["mumbai"] and cart["source"] == "plan_builder" and cart["total_amount"] == quote["total"]
    order = await db.payment_orders.find_one({"razorpay_order_id": out["order_id"]})
    assert order["purpose"] == "custom_plan" and order["custom_plan_id"] == out["custom_plan_id"] and order["amount_paise"] == quote["total"] * 100

    # The customer pays: the same settlement every checkout uses.
    settled = await PaymentService(db)._apply_order_paid(order, "pay_pb_1", via="verify")
    assert settled["status"] == "paid" and settled["settled"] and settled["custom_plan_id"] == out["custom_plan_id"]
    sub = await db.user_subscriptions.find_one({"custom_plan_id": out["custom_plan_id"]})
    assert sub["service_city"] == "Mumbai" and sub["discount_percent"] == 5 and sub["amount_paid"] == quote["total"]
    assert sub["unit_prices"] == {rig["wash"]: 700.0} and sub["total_by_service"] == {rig["wash"]: 4}
    assert sub["service_center_id"] == rig["mumbai"]
    # The city price moves later; what was paid and the locked unit price don't.
    await db.services.update_one({"_id": ObjectId(rig["wash"])}, {"$set": {"city_pricing.mumbai.price": 900.0, "city_pricing.mumbai.vehicle_type_prices": {rig["hatch"]: 900.0}}})
    again = await db.user_subscriptions.find_one({"_id": sub["_id"]})
    assert again["unit_prices"] == {rig["wash"]: 700.0} and again["amount_paid"] == quote["total"]


async def test_expected_total_mismatch_is_refused_and_nothing_saved(db, rig, gateway):
    body = _body(rig, 4, address={"latitude": 22.9001, "longitude": 75.9001, "pincode": "711001"})
    quote = (await _quote(rig, _customer(rig), body)).json()["data"]
    before = await db.custom_plans.count_documents({"customer_id": rig["customer"]})
    res = await _build(rig, {**body, "registration_number": _plate(), "expected_total": quote["total"] - 1})
    assert res.status_code == 409 and res.json()["error_code"] == "PRICE_CHANGED"
    assert await db.custom_plans.count_documents({"customer_id": rig["customer"]}) == before
    assert await db.vehicles.count_documents({"owner_id": rig["customer"]}) == 0  # the plate wasn't saved either


async def test_a_new_try_closes_the_abandoned_one(db, rig, gateway):
    body = {**_body(rig, 4, address={"latitude": 22.9001, "longitude": 75.9001, "pincode": "711001"}), "registration_number": _plate()}
    total = (await _quote(rig, _customer(rig), body)).json()["data"]["total"]
    first = (await _build(rig, {**body, "expected_total": total})).json()["data"]["custom_plan_id"]
    second = (await _build(rig, {**body, "expected_total": total})).json()["data"]["custom_plan_id"]
    assert first != second
    assert (await db.custom_plans.find_one({"_id": ObjectId(first)}))["status"] == "cancelled"
    assert (await db.custom_plans.find_one({"_id": ObjectId(second)}))["status"] == "draft"


# ------------------------------------------------------------------ staff sale


def _staff_body(rig, **extra) -> dict:
    return {**_body(rig, 4), "registration_number": _plate(), "customer_phone": f"97{next(_seq):08d}", "customer_name": "Walk In", **extra}


async def _staff_post(body: dict, who):
    async with client() as c:
        return await c.post(f"{API}/plans/build/staff", json=body, headers=auth(*who))


async def test_staff_cash_sale_manager_forced_to_own_center(db, rig, gateway):
    body = _staff_body(rig, payment="cash", service_center_id=rig["mumbai"])  # a manager's center id is ignored
    quote = (await _quote(rig, (rig["manager_i"], "manager", rig["indore"]), body)).json()["data"]
    assert quote["service_center_id"] == rig["indore"] and quote["total"] == 4 * 400 - 80
    res = await _staff_post({**body, "expected_total": quote["total"]}, (rig["manager_i"], "manager", rig["indore"]))
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    plan = data["custom_plan"]
    assert data["payment"] == "cash" and plan["status"] == "active" and plan["service_center_id"] == rig["indore"]
    assert plan["service_city"] == "Indore" and plan["discount_percent"] == 5 and plan["total_amount"] == quote["total"]
    sub = await db.user_subscriptions.find_one({"custom_plan_id": plan["id"]})
    assert sub["service_city"] == "Indore" and sub["unit_prices"] == {rig["wash"]: 400.0} and sub["remaining_by_service"] == {rig["wash"]: 4}
    # A manager of another center can't see the customer's plan through the Custom Plans routes.
    async with client() as c:
        res = await c.get(f"{API}/subscriptions/custom-plans/{plan['id']}", headers=auth(rig["manager_m"], "manager", rig["mumbai"]))
        assert res.status_code in (403, 404)


async def test_staff_price_changed_and_admin_needs_a_center(db, rig, gateway):
    body = _staff_body(rig, payment="cash")
    res = await _staff_post({**body, "expected_total": 1}, (rig["manager_i"], "manager", rig["indore"]))
    assert res.status_code == 409 and res.json()["error_code"] == "PRICE_CHANGED"
    res = await _staff_post({**body, "expected_total": 1}, (rig["admin"], "admin", None))
    assert res.status_code == 400  # no center, no address: asked, not guessed


async def test_staff_link_sale_and_online_only_service_refuses_cash(db, rig, gateway):
    body = _staff_body(rig, payment="link", service_center_id=rig["mumbai"])
    quote = (await _quote(rig, _admin(rig), body)).json()["data"]
    res = await _staff_post({**body, "expected_total": quote["total"]}, _admin(rig))
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["payment"] == "link" and data["short_url"].startswith("https://rzp.io/l/pb") and data["amount"] == quote["total"]
    assert data["custom_plan"]["status"] == "awaiting_payment" and data["custom_plan"]["service_city"] == "Mumbai"
    # A service sold online-only in a city can't be sold for cash there.
    await db.services.update_one({"_id": ObjectId(rig["wash"])}, {"$set": {"city_pricing.mumbai.prepaid_only": True}})
    body2 = _staff_body(rig, payment="cash", service_center_id=rig["mumbai"])
    q2 = (await _quote(rig, _admin(rig), body2)).json()["data"]
    assert q2["lines"][0]["online_only"] is True
    res = await _staff_post({**body2, "expected_total": q2["total"]}, _admin(rig))
    assert res.status_code == 400 and "online" in res.json()["message"].lower()


# ------------------------------------------------------------------ redemption


async def test_redemption_only_in_the_plans_city_legacy_works_anywhere(db, rig, gateway):
    body = _staff_body(rig, payment="cash", service_center_id=rig["mumbai"])
    quote = (await _quote(rig, _admin(rig), body)).json()["data"]
    res = await _staff_post({**body, "expected_total": quote["total"]}, _admin(rig))
    plan = res.json()["data"]["custom_plan"]
    sub = await db.user_subscriptions.find_one({"custom_plan_id": plan["id"]})
    service = await db.services.find_one({"_id": ObjectId(rig["wash"])})
    subs = UserSubscriptionService(db)

    async def consume(city):
        return await subs.plan_consumption(
            str(sub["_id"]), sub["vehicle_id"], [service], sub["customer_id"], vehicle_type=rig["hatch"], service_city=city,
        )

    ok = await consume("Mumbai")
    assert ok["by_service"] == {rig["wash"]: 1}
    assert (await consume("  mumbai "))["by_service"] == {rig["wash"]: 1}  # same city, spelt differently
    with pytest.raises(BadRequestException) as err:
        await consume("Indore")
    assert "Mumbai" in err.value.message
    assert (await consume(None))["by_service"] == {rig["wash"]: 1}  # city not known yet: no check
    # A plan with no stored city is a legacy plan — works anywhere.
    await db.user_subscriptions.update_one({"_id": sub["_id"]}, {"$unset": {"service_city": ""}})
    assert (await consume("Indore"))["by_service"] == {rig["wash"]: 1}


# ------------------------------------------------- staff custom plans, per city


async def test_custom_plan_is_priced_from_its_centers_city(db, rig, gateway):
    cars = [{"vehicle_type": rig["hatch"], "items": [{"service_id": rig["wash"], "count": 2}]}]
    service = CustomPlanService(db)
    mgr_i = await service.preview(CustomPlanPreviewRequest(cars=cars), actor_role="manager", actor_center_id=rig["indore"])
    mgr_m = await service.preview(CustomPlanPreviewRequest(cars=cars), actor_role="manager", actor_center_id=rig["mumbai"])
    assert (mgr_i["subtotal"], mgr_m["subtotal"]) == (800, 1400) and mgr_m["service_city"] == "Mumbai"
    adm = await service.preview(CustomPlanPreviewRequest(cars=cars, service_center_id=rig["mumbai"]), actor_role="admin", actor_center_id=None)
    assert adm["subtotal"] == 1400
    # Create (admin names the center) saves the city; revise re-prices at the CART's center.
    created = await service.create(
        CustomPlanCreateRequest(customer_id=rig["customer"], cars=[{**cars[0], "registration_number": _plate()}], service_center_id=rig["mumbai"]),
        actor_id=rig["admin"], actor_role="admin", actor_center_id=None,
    )
    assert created["subtotal"] == 1400 and created["service_city"] == "Mumbai"
    # A service the city doesn't offer can't go on that city's plan.
    with pytest.raises(BadRequestException) as err:
        await service.preview(
            CustomPlanPreviewRequest(cars=[{"vehicle_type": rig["hatch"], "items": [{"service_id": rig["indore_only"], "count": 1}]}]),
            actor_role="manager", actor_center_id=rig["mumbai"],
        )
    assert "Mumbai" in err.value.message


# ---------------------------------------------------------- old fixed plans


async def test_fixed_plans_are_closed_until_the_admin_reopens_them(db, rig, gateway):
    plan_id = await get_any_active_plan(db)
    await plan_builder_settings.save(db, fixed_open=False, actor_id=rig["admin"])
    async with client() as c:
        public = await c.get(f"{API}/subscription-plans")
        assert public.status_code == 200 and public.json()["data"] == []
        staff = await c.get(f"{API}/subscription-plans", headers=auth(*_admin(rig)))
        assert len(staff.json()["data"]) >= 1  # the admin's screens keep working
    with pytest.raises(BadRequestException) as err:
        await PaymentService(db).create_order(rig["customer"], CreateOrderRequest(purpose="subscription", plan_id=plan_id))
    assert "Fixed plans" in err.value.message
    async with client() as c:
        res = await c.post(f"{API}/subscriptions/manager-offers/preview", json={"plan_id": plan_id, "vehicle_type": rig["hatch"], "service_id": rig["wash"]}, headers=auth(rig["manager_i"], "manager", rig["indore"]))
        assert res.status_code == 400 and "Fixed plans" in res.json()["message"]
    await plan_builder_settings.save(db, fixed_open=True, actor_id=rig["admin"])
    async with client() as c:
        assert len((await c.get(f"{API}/subscription-plans")).json()["data"]) >= 1
    # The plan builder itself is never gated by that switch.
    await plan_builder_settings.save(db, fixed_open=False, actor_id=rig["admin"])
    assert (await _quote(rig, _admin(rig), _body(rig, 1, service_center_id=rig["indore"]))).status_code == 200
