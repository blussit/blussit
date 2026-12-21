"""One service center, many customer-facing cities (founder 2026-12-20).

A center ("Delhi/NCR") may cover several cities customers know by name (Delhi, Noida, Gurugram ...). Customers pick
and see those names; prices come from the center's own price sheet; the center's management name is never shown.
The booking remembers the city the customer is told (`display_city`): their pick when the center covers it, the
location's own city when the location belongs to another center. Distance charge is per center (test_center_travel_rates).

Test names ("Zz...") are unique so they never collide with other suites' centers. Local Mongo only.
"""
import itertools
from datetime import timedelta

import pytest
from bson import ObjectId

from app.core.exceptions import BadRequestException
from app.schemas.booking_schema import QuickBookingLine, QuickBookingRequest
from app.services import city_pricing as cp
from app.services.booking_service import BookingService
from app.utils.timezone import now_ist
from tests.factories import get_hatchback_type_id, make_customer, make_service_center

pytestmark = pytest.mark.asyncio
_seq = itertools.count(1)

NCR = "Zzncr Hub"  # the management city (the key of the price sheets)
COVERED = ["Zzdelhi", "Zznoida", "Zzgurugram"]
NCR_LAT, NCR_LNG = 27.3, 79.1  # far from every other test center
OTHER_LAT, OTHER_LNG = 28.9, 80.4
KM = 111.195


def _day(offset: int) -> str:
    return (now_ist() + timedelta(days=offset)).strftime("%Y-%m-%d")


def _client():
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _center(db, cleanup, city: str, covered: list[str] | None, lat: float, lng: float, **fields) -> str:
    cid = await make_service_center(db, pincode=f"9{next(_seq):05d}", latitude=lat, longitude=lng)
    cleanup.append(("slot_capacity", {"service_center_id": cid}))
    cleanup.append(("daily_capacity", {"service_center_id": cid}))
    cleanup.append(("service_centers", {"_id": ObjectId(cid)}))
    sets = {"location.city": city, "location.radius_km": 25.0, **fields}
    if covered is not None:
        sets["location.covered_cities"] = covered
    await db.service_centers.update_one({"_id": ObjectId(cid)}, {"$set": sets})
    return cid


async def _service(db, cleanup, price: float, sheets: dict | None = None, **flags) -> str:
    category = await db.categories.find_one({"slug": "car-care"})
    res = await db.services.insert_one({
        "category_id": str(category["_id"]), "name": f"Zz Wash {next(_seq)}", "slug": f"zz-multi-{next(_seq)}",
        "vehicle_types": [], "price": price, "discounted_price": None, "vehicle_type_prices": {}, "vehicle_type_discounted_prices": {},
        "duration_minutes": 30, "is_addon": False, "is_active": True, "is_deleted": False,
        **({"city_pricing": sheets} if sheets else {}), **flags,
    })
    cleanup.append(("services", {"_id": res.inserted_id}))
    return str(res.inserted_id)


@pytest.fixture
async def rig(db, cleanup):
    ncr = await _center(db, cleanup, NCR, COVERED, NCR_LAT, NCR_LNG)
    other = await _center(db, cleanup, "Zzsolo", None, OTHER_LAT, OTHER_LNG)
    sheet = {"zzncr hub": {"available": True, "price": 555.0, "discounted_price": None, "original_price": None,
                           "vehicle_type_prices": {}, "vehicle_type_discounted_prices": {}, "vehicle_type_original_prices": {}}}
    return {
        "db": db, "ncr": ncr, "other": other, "hatchback": await get_hatchback_type_id(db),
        "svc": await _service(db, cleanup, 300.0, sheet, charges_travel=True),
    }


async def _customer(db, cleanup, lat: float, lng: float, city: str = "Zzgurugram"):
    customer_id = await make_customer(db)
    address = await db.addresses.insert_one({
        "owner_id": customer_id, "label": "Home", "line1": f"Zz Street {next(_seq)}", "city": city, "state": "UP",
        "pincode": "201301", "latitude": lat, "longitude": lng, "is_default": True, "is_deleted": False,
    })
    for coll, flt in (
        ("bookings", {"customer_id": customer_id}), ("notifications", {"user_id": customer_id}), ("addresses", {"owner_id": customer_id}),
        ("users", {"_id": ObjectId(customer_id)}),
    ):
        cleanup.append((coll, flt))
    return await db.users.find_one({"_id": ObjectId(customer_id)}), str(address.inserted_id)


async def _book(rig, customer, address_id, center_id, city: str | None, offset: int = 2):
    day = _day(offset)
    slots = await BookingService(rig["db"]).available_slots(center_id, day)
    slot = next((s["key"] for s in slots if s["status"] == "available"), None)
    if slot is None:
        pytest.skip("no bookable slot")
    result = await BookingService(rig["db"]).create_quick_booking(
        QuickBookingRequest(
            customer_name=customer["full_name"], customer_phone=customer["phone"], address_id=address_id,
            lines=[QuickBookingLine(vehicle_type=rig["hatchback"], quantity=1, service_ids=[rig["svc"]])],
            scheduled_date=day, scheduled_slot=slot, payment_method="cash", **({"city": city} if city else {}),
        ),
        customer=customer, source="app", allow_pinless=True, notify_background=False,
    )
    return await rig["db"].bookings.find_one({"_id": ObjectId(result["bookings"][0]["id"])})


# ----------------------------------------------------------- pure helpers


def test_display_city_for_both_scenarios():
    center = {"location": {"city": NCR, "covered_cities": COVERED}}
    # (i) the pick is covered by the serving center: exactly the pick, even if the pin is in another covered city.
    assert cp.display_city_for(center, "zznoida", {"city": "Zzgurugram"}) == "Zznoida"
    assert cp.display_city_for(center, " ZZDELHI ", None) == "Zzdelhi"
    # (ii) the pick belongs to another center: the location's own city, matched against what this center covers.
    assert cp.display_city_for(center, "Indore", {"city": "zzgurugram"}) == "Zzgurugram"
    assert cp.display_city_for(center, None, {"city": "Zzdelhi"}) == "Zzdelhi"
    # Not matched: the geocoded text of the address, then the first covered city.
    assert cp.display_city_for(center, "Indore", {"city": "Faridabad"}) == "Faridabad"
    assert cp.display_city_for(center, "Indore", {"city": "—"}) == "Zzdelhi"
    assert cp.display_city_for(center, "Indore", None) == "Zzdelhi"
    # A single covered city is simply that city.
    one = {"location": {"city": NCR, "covered_cities": ["Zzone"]}}
    assert cp.display_city_for(one, "Indore", {"city": "Elsewhere"}) == "Zzone"
    # The management name is never shown once cities are covered — even if an old profile still holds it.
    assert cp.display_city_for(center, NCR, None) == "Zzdelhi"


def test_a_center_without_covered_cities_is_unchanged():
    legacy = {"location": {"city": "Indore"}}
    assert cp.display_cities(legacy) == ["Indore"] and cp.covered_cities(legacy) == []
    assert cp.display_city_for(legacy, "indore", None) == "Indore"
    assert cp.display_city_for(legacy, "Bhopal", {"city": "Somewhere"}) == "Indore"  # old behaviour: the center's city
    assert cp.clean_city_names([" Noida ", "noida", "", "Greater  Noida"]) == ["Noida", "Greater Noida"]


# ------------------------------------------------------------ resolution


async def test_resolve_city_display_management_typo_and_duplicates(rig, db, cleanup):
    got = await cp.resolve_city(db, "zznoida")
    assert got == {"display": "Zznoida", "pricing_city": NCR, "center_ids": [rig["ncr"]]}
    # The management name (an old profile / link) still resolves to the same center.
    assert (await cp.resolve_city(db, NCR))["center_ids"] == [rig["ncr"]]
    assert await cp.pricing_city(db, "Zzgurugram") == NCR and await cp.pricing_city(db, "Zzsolo") == "Zzsolo"
    assert await cp.pricing_city(db, "Nowhere Ville") == "" and await cp.resolve_city(db, "") is None
    # A typo is tolerated only on request (chat input).
    assert await cp.resolve_city(db, "Zznoda") is None
    assert (await cp.resolve_city(db, "Zznoda", fuzzy=True))["display"] == "Zznoida"
    # Two centers covering one city: both are candidates, the center whose own city IS that name wins the sheet.
    second = await _center(db, cleanup, "Zzsecond", ["Zznoida"], 29.5, 81.5)
    both = await cp.resolve_city(db, "Zznoida")
    assert set(both["center_ids"]) == {rig["ncr"], second} and both["pricing_city"] in (NCR, "Zzsecond")
    # A paused center takes no part.
    await db.service_centers.update_one({"_id": ObjectId(second)}, {"$set": {"is_active": False}})
    assert (await cp.resolve_city(db, "Zznoida"))["center_ids"] == [rig["ncr"]]


async def test_public_cities_hide_the_management_name_but_admin_list_keeps_it(rig, db):
    public = await cp.public_cities(db)
    assert set(COVERED) <= set(public) and "Zzsolo" in public
    assert NCR not in public
    assert NCR in await cp.served_cities(db) and "Zznoida" not in await cp.served_cities(db)
    async with _client() as c:
        pub = (await c.get("/api/v1/service-centers/cities/public")).json()["data"]
        old = (await c.get("/api/v1/service-centers/cities")).json()["data"]
    assert "Zznoida" in pub and NCR not in pub
    assert NCR in old and "Zznoida" not in old  # the admin screens' shape is unchanged


# ------------------------------------------------- prices follow the center


async def test_catalogue_by_display_city_returns_the_centers_prices(rig, db):
    async with _client() as c:
        for name in ("Zznoida", "zzgurugram", NCR):
            r = await c.get("/api/v1/services", params={"city": name, "page_size": 100})
            assert r.status_code == 200, r.text
            row = next(s for s in r.json()["data"] if s["id"] == rig["svc"])
            assert row["price"] == 555.0, name
        # A city with no sheet (and not covered by the NCR center) still sees the primary price.
        r = await c.get("/api/v1/services", params={"city": "Zzsolo", "page_size": 100})
        assert next(s for s in r.json()["data"] if s["id"] == rig["svc"])["price"] == 300.0
        one = (await c.get(f"/api/v1/services/{rig['svc']}", params={"city": "Zznoida"})).json()["data"]
        assert one["price"] == 555.0


async def test_quote_by_display_city_uses_the_centers_sheet_and_names_the_city(rig, db):
    quote = await BookingService(db).quote_visit(
        customer_id=None, phone=None, anonymous=True, city="Zznoida",
        lines=[QuickBookingLine(vehicle_type=rig["hatchback"], quantity=1, service_ids=[rig["svc"]])],
    )
    assert quote["subtotal"] == 555.0
    # With an address the center is known: the pick is kept; a pin in another center's area names ITS city.
    address = {"latitude": NCR_LAT + 1 / KM, "longitude": NCR_LNG, "pincode": "000000", "city": "Zzgurugram"}
    lines = [QuickBookingLine(vehicle_type=rig["hatchback"], quantity=1, service_ids=[rig["svc"]])]
    kept = await BookingService(db).quote_visit(customer_id=None, phone=None, anonymous=True, city="Zznoida", address=address, lines=lines)
    assert kept["display_city"] == "Zznoida" and kept["subtotal"] == 555.0
    fixed = await BookingService(db).quote_visit(customer_id=None, phone=None, anonymous=True, city="Zzsolo", address=address, lines=lines)
    assert fixed["display_city"] == "Zzgurugram" and fixed["subtotal"] == 555.0  # the NCR center's prices, the pin's city


async def test_plan_builder_tiers_follow_the_pricing_city(rig, db):
    from app.services import plan_builder_settings as pbs
    from app.services.plan_builder_service import PlanBuilderService

    before = await pbs.get_tiers_by_city(db)
    await pbs.save(db, tiers_by_city={NCR: [{"min_washes": 2, "percent": 7}]})
    try:
        svc = PlanBuilderService(db)
        assert (await svc.config("Zznoida"))["tiers"] == [{"min_washes": 2, "percent": 7}]
        assert (await svc.config(NCR))["tiers"] == [{"min_washes": 2, "percent": 7}]
        assert await svc._served_city("Zzgurugram") == NCR
        assert (await svc.config("Zzsolo"))["tiers"] != [{"min_washes": 2, "percent": 7}]
    finally:
        await pbs.save(db, tiers_by_city={NCR: before.get("zzncr hub")})


# ----------------------------------------------------------- the booking


async def test_booking_keeps_the_picked_city_when_the_center_covers_it(rig, db, cleanup):
    # Picked Zznoida, the pin is in the Zzgurugram part of the same center: still told "Zznoida".
    customer, address_id = await _customer(db, cleanup, NCR_LAT + 2 / KM, NCR_LNG, city="Zzgurugram")
    booking = await _book(rig, customer, address_id, rig["ncr"], "Zznoida")
    assert booking["service_center_id"] == rig["ncr"] and booking["service_city"] == NCR
    assert booking["display_city"] == "Zznoida" and booking["subtotal"] == 555.0


async def test_booking_names_the_locations_city_when_the_pick_belongs_to_another_center(rig, db, cleanup):
    customer, address_id = await _customer(db, cleanup, NCR_LAT + 2 / KM, NCR_LNG, city="Zzgurugram")
    booking = await _book(rig, customer, address_id, rig["ncr"], "Zzsolo")
    # Routed to the NCR center by the pin, named by where the location is — not "Zzsolo", never the center's name.
    assert booking["service_center_id"] == rig["ncr"] and booking["display_city"] == "Zzgurugram"
    assert NCR not in booking["display_city"]


async def test_booking_without_a_pick_uses_the_customers_saved_city_or_the_location(rig, db, cleanup):
    customer, address_id = await _customer(db, cleanup, NCR_LAT + 2 / KM, NCR_LNG, city="Zzdelhi")
    booking = await _book(rig, customer, address_id, rig["ncr"], None)
    assert booking["display_city"] == "Zzdelhi"
    await db.users.update_one({"_id": customer["_id"]}, {"$set": {"preferred_city": "Zznoida"}})
    customer = await db.users.find_one({"_id": customer["_id"]})
    booking = await _book(rig, customer, address_id, rig["ncr"], None, offset=3)
    assert booking["display_city"] == "Zznoida"


# ---------------------------------------------------- pincode is not a gate


async def test_a_pincode_nobody_lists_never_blocks_a_pin_or_a_one_center_city(rig, db):
    svc = BookingService(db)
    # The pin decides: inside the radius it is served although the pincode is on nobody's list.
    center, _km = await svc._resolve_service_center({"latitude": NCR_LAT + 3 / KM, "longitude": NCR_LNG, "pincode": "123456"})
    assert str(center["_id"]) == rig["ncr"]
    # No pin, unlisted pincode, a city exactly one center covers: that center (staff / non-zoned paths).
    center, km = await svc._resolve_service_center({"pincode": "123456"}, allow_pinless=True, city="Zznoida")
    assert str(center["_id"]) == rig["ncr"] and km == 0.0
    # ...but not for a city nobody covers, and never for a pin that is outside every zone and radius.
    with pytest.raises(BadRequestException):
        await svc._resolve_service_center({"pincode": "123456"}, allow_pinless=True, city="Nowhere Ville")
    with pytest.raises(BadRequestException):
        await svc._resolve_service_center({"latitude": -33.9, "longitude": 18.4, "pincode": "123456"}, allow_pinless=True, city="Zznoida")


async def test_a_pincode_fallback_is_refused_when_two_centers_cover_the_city(rig, db, cleanup):
    await _center(db, cleanup, "Zzsecond", ["Zznoida"], 29.5, 81.5)
    with pytest.raises(BadRequestException):
        await BookingService(db)._resolve_service_center({"pincode": "123456"}, allow_pinless=True, city="Zznoida")


async def test_coverage_check_says_which_city_to_show(rig):
    pin = {"latitude": NCR_LAT + 2 / KM, "longitude": NCR_LNG}
    async with _client() as c:
        same = (await c.post("/api/v1/service-zones/coverage-check", json={**pin, "city": "Zznoida", "address_city": "Zzgurugram"})).json()["data"]
        other = (await c.post("/api/v1/service-zones/coverage-check", json={**pin, "city": "Zzsolo", "address_city": "Zzgurugram"})).json()["data"]
        none = (await c.post("/api/v1/service-zones/coverage-check", json=pin)).json()["data"]
    assert same["covered"] and same["display_city"] == "Zznoida" and same["rerouted"] is False
    assert other["display_city"] == "Zzgurugram" and other["rerouted"] is True
    assert none["display_city"] in COVERED and none["rerouted"] is False
    assert same["center"]["city"] == NCR  # the pricing key the price requests use


# ------------------------------------------------------- admin: the fields


def _admin_headers(admin_id: str) -> dict:
    from app.core.security import create_access_token

    return {"Authorization": f"Bearer {create_access_token(admin_id, 'admin', {'service_center_id': None, 'tv': 0})}"}


async def test_admin_sets_covered_cities_and_an_old_screen_cannot_wipe_them(rig, db):
    admin = await db.users.find_one({"role": "admin"})
    h = _admin_headers(str(admin["_id"]))
    async with _client() as c:
        r = await c.put(f"/api/v1/service-centers/{rig['ncr']}", headers=h, json={
            "location": {"address": "Test Street", "city": NCR, "state": "UP", "pincode": "201301",
                         "covered_cities": ["Zzdelhi", "zzdelhi", " Zznoida ", "Zzfaridabad"]},
        })
        assert r.status_code == 200, r.text
        assert r.json()["data"]["location"]["covered_cities"] == ["Zzdelhi", "Zznoida", "Zzfaridabad"]
        # An older admin screen sends the location without covered_cities: they stay.
        r = await c.put(f"/api/v1/service-centers/{rig['ncr']}", headers=h, json={
            "location": {"address": "New Street", "city": NCR, "state": "UP", "pincode": "201301"},
        })
        assert r.status_code == 200, r.text
        assert r.json()["data"]["location"]["covered_cities"] == ["Zzdelhi", "Zznoida", "Zzfaridabad"]
        assert r.json()["data"]["location"]["address"] == "New Street"
        bad = await c.put(f"/api/v1/service-centers/{rig['ncr']}", headers=h, json={
            "location": {"address": "x street", "city": NCR, "state": "UP", "pincode": "201301", "covered_cities": ["Bad<City>"]},
        })
        assert bad.status_code == 422
        # Emptying the list puts customers back on the center's own city.
        r = await c.put(f"/api/v1/service-centers/{rig['ncr']}", headers=h, json={
            "location": {"address": "x street", "city": NCR, "state": "UP", "pincode": "201301", "covered_cities": []},
        })
        assert r.json()["data"]["location"]["covered_cities"] == []
    assert NCR in await cp.public_cities(db)


# ------------------------------------------------------ never the center name


async def test_a_refusal_says_your_city_not_the_centers_management_name(rig, db, cleanup):
    # A wash NCR does not sell: the customer is told about THEIR city, never "Zzncr Hub".
    hidden = await _service(db, cleanup, 200.0, {"zzncr hub": {"available": False}})
    lines = [QuickBookingLine(vehicle_type=rig["hatchback"], quantity=1, service_ids=[hidden])]
    address = {"latitude": NCR_LAT + 1 / KM, "longitude": NCR_LNG, "pincode": "000000", "city": "Zzdelhi"}
    with pytest.raises(BadRequestException) as err:
        await BookingService(db).quote_visit(customer_id=None, phone=None, anonymous=True, city="Zzdelhi", address=address, lines=lines)
    assert "isn't offered in your city" in err.value.message and NCR not in err.value.message
    # A center without covered cities keeps naming its own city, exactly as before.
    assert await cp.city_phrase(db, "Zzsolo") == "Zzsolo" and await cp.city_phrase(db, NCR) == "your city"


def test_a_booking_moved_to_another_center_is_renamed_for_the_customer():
    from app.services.booking_admin_edit_service import BookingAdminEditService

    ncr = {"location": {"city": NCR, "covered_cities": COVERED}}
    car = {"display_city": "Indore", "address_snapshot": {"city": "Zzgurugram"}}
    moved = BookingAdminEditService._moved_city(ncr, car)
    assert moved == {"service_city": NCR, "display_city": "Zzgurugram"}  # Indore isn't covered: the address's city
    assert BookingAdminEditService._moved_city(ncr, {**car, "display_city": "Zznoida"})["display_city"] == "Zznoida"
    assert BookingAdminEditService._moved_city(None, car) == {}
