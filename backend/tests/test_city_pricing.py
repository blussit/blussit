"""City prices: primary prices everywhere unless a city has its own sheet; bookings priced by the center's city."""
import pytest
from bson import ObjectId

from app.services.city_pricing import city_key, clean_city_pricing, for_city, localized, offered_in

SERVICE = {"_id": "s1", "name": "Jet Wash", "price": 299, "discounted_price": 149, "original_price": 399,
           "vehicle_type_prices": {"suv": 399}, "vehicle_type_discounted_prices": {"suv": 199}, "vehicle_type_original_prices": {},
           "city_pricing": {"bhopal": {"available": True, "price": 249, "vehicle_type_prices": {"suv": 349}}, "ujjain": {"available": False}}}


def test_a_city_sheet_replaces_every_price_and_others_keep_primary():
    got = localized(SERVICE, "  Bhopal ")
    assert got["price"] == 249 and got["vehicle_type_prices"] == {"suv": 349}
    # the primary first-wash offer must not leak into a city with its own prices
    assert got["discounted_price"] is None and got["vehicle_type_discounted_prices"] == {}
    for city in ("Indore", "", None):
        assert localized(SERVICE, city) is SERVICE
    assert SERVICE["price"] == 299  # the original is never changed


def test_a_city_can_leave_a_service_out():
    assert not offered_in(SERVICE, "Ujjain") and offered_in(SERVICE, "Bhopal") and offered_in(SERVICE, "")
    assert [s["_id"] for s in for_city([SERVICE], "Ujjain")] == []


def test_only_real_differences_are_stored():
    stored = clean_city_pricing({"St. Thomas ": {"price": 100}, "Indore": {"available": True}, "Ujjain": {"available": False}})
    assert set(stored) == {"st thomas", "ujjain"} and stored["ujjain"] == {"available": False}
    assert city_key(" INDORE  ") == "indore"


# ───────── bookings are priced by the city of the center doing the job ─────────
from app.controllers.booking_controller import BookingController  # noqa: E402
from app.core.dependencies import CurrentUser  # noqa: E402
from app.core.exceptions import BadRequestException, ForbiddenException  # noqa: E402
from app.schemas.booking_schema import ManagerQuickBookingRequest, QuickAddress  # noqa: E402
from app.services.booking_service import BookingService  # noqa: E402
from tests.factories import make_service_center  # noqa: E402
from tests.test_booking_centralization import _book, _customer, _day, _line, _quote, _service, _slot, gateway, rig  # noqa: E402,F401

CITY = "Ztcity"


async def _city(rig, center_id: str | None = None, name: str = CITY):
    await rig["db"].service_centers.update_one({"_id": ObjectId(center_id or rig["center_id"])}, {"$set": {"location.city": name}})


async def _price(rig, key: str, sheets: dict):
    await rig["db"].services.update_one({"_id": ObjectId(rig[key])}, {"$set": {"city_pricing": sheets}})


async def test_quote_and_booking_use_the_centers_city_price(rig, cleanup):
    await _city(rig)
    await _price(rig, "plain", {"ztcity": {"available": True, "price": 260.0}})
    customer, address_id = await _customer(rig, cleanup)
    quote = await _quote(rig, customer, [_line(rig, "plain")], address_id)
    assert quote["total_amount"] == 260.0
    booked = await _book(rig, customer, address_id, [_line(rig, "plain")])
    assert booked["total_amount"] == 260.0
    saved = await rig["db"].bookings.find_one({"_id": ObjectId(booked["bookings"][0]["id"])})
    assert saved["service_city"] == CITY

    # Before an address is known the chosen city prices it; no city = primary.
    anon = {"phone": "9800000001"}
    assert (await _quote(rig, None, [_line(rig, "plain")], city=CITY, **dict(anon)))["total_amount"] == 260.0
    assert (await _quote(rig, None, [_line(rig, "plain")], **dict(anon)))["total_amount"] == 200.0

    # A later price change never touches the saved booking.
    await _price(rig, "plain", {"ztcity": {"available": True, "price": 999.0}})
    assert (await rig["db"].bookings.find_one({"_id": saved["_id"]}))["total_amount"] == 260.0


async def test_a_city_that_does_not_offer_the_service_refuses_it(rig, cleanup):
    await _city(rig)
    await _price(rig, "plain", {"ztcity": {"available": False}})
    customer, address_id = await _customer(rig, cleanup)
    with pytest.raises(BadRequestException) as err:
        await _quote(rig, customer, [_line(rig, "plain")], address_id)
    assert "isn't offered in" in err.value.message
    with pytest.raises(BadRequestException):
        await _book(rig, customer, address_id, [_line(rig, "plain")])


async def test_admin_books_into_a_chosen_center_at_its_price_and_a_manager_cannot(rig, cleanup, db):
    other = await make_service_center(db, pincode="452278")
    cleanup.append(("service_centers", {"_id": ObjectId(other)}))
    cleanup.append(("bookings", {"service_center_id": other}))
    cleanup.append(("slot_capacity", {"service_center_id": other}))
    cleanup.append(("daily_capacity", {"service_center_id": other}))
    await _city(rig)
    await _city(rig, other, "Ztother")
    await _price(rig, "plain", {"ztcity": {"available": True, "price": 260.0}, "ztother": {"available": True, "price": 340.0}})
    customer, address_id = await _customer(rig, cleanup)
    date = _day(2)
    payload = lambda slot: ManagerQuickBookingRequest(
        customer_name=customer["full_name"], customer_phone=customer["phone"], address_id=address_id, lines=[_line(rig, "plain")],
        scheduled_date=date, scheduled_slot=slot, payment_method="cash", service_center_id=other,
    )
    manager = CurrentUser(id=rig["manager_id"], role="manager", service_center_id=rig["center_id"])
    with pytest.raises(ForbiddenException):
        await BookingController(db).manager_quick_create(manager, payload(await _slot(rig, date)))

    slots = await BookingService(db).available_slots(other, date)
    slot = next(s["key"] for s in slots if s["status"] == "available")
    admin = await db.users.find_one({"role": "admin"})
    await BookingController(db).manager_quick_create(CurrentUser(id=str(admin["_id"]), role="admin", service_center_id=None), payload(slot))
    saved = await db.bookings.find_one({"service_center_id": other})
    assert saved and saved["service_city"] == "Ztother" and saved["total_amount"] == 340.0

    quote = await BookingService(db).quote_visit(
        customer_id=str(customer["_id"]), phone=customer["phone"], lines=[_line(rig, "plain")],
        address=await db.addresses.find_one({"_id": ObjectId(address_id)}), center_id=other,
    )
    assert "normally served by" in quote["center_warning"]


# ───────── the public routes themselves (a route named like its helper once called itself) ─────────
def _http():
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_city_routes_answer(rig, cleanup, db):
    from app.core.security import create_access_token

    await _city(rig)
    await _price(rig, "plain", {"ztcity": {"available": True, "price": 260.0}})
    admin = await db.users.find_one({"role": "admin"})
    auth = {"Authorization": "Bearer " + create_access_token(str(admin["_id"]), "admin", {"service_center_id": None, "tv": admin.get("token_version", 0)})}
    async with _http() as http:
        cities = await http.get("/api/v1/service-centers/cities")
        assert cities.status_code == 200 and CITY in cities.json()["data"]
        local = (await http.get(f"/api/v1/services/{rig['plain']}", params={"city": CITY})).json()["data"]
        assert local["price"] == 260.0 and "city_pricing" not in local
        primary = (await http.get(f"/api/v1/services/{rig['plain']}")).json()["data"]
        assert primary["price"] != 260.0
        pictures = await http.get("/api/v1/services/images", headers=auth)
        assert pictures.status_code == 200 and isinstance(pictures.json()["data"], list)
        assert (await http.get("/api/v1/services/images")).status_code in (401, 403)


async def test_the_queue_can_be_narrowed_to_one_wash_type(rig, cleanup, db):
    from app.core.security import create_access_token

    customer, address_id = await _customer(rig, cleanup)
    booked = await _book(rig, customer, address_id, [_line(rig, "plain")])
    admin = await db.users.find_one({"role": "admin"})
    auth = {"Authorization": "Bearer " + create_access_token(str(admin["_id"]), "admin", {"service_center_id": None, "tv": admin.get("token_version", 0)})}
    async with _http() as http:
        async def ids(service_id):
            res = await http.get(f"/api/v1/bookings/center/{rig['center_id']}", params={"service_id": service_id, "page_size": 100}, headers=auth)
            assert res.status_code == 200, res.text
            return [str(b.get("id") or b.get("_id")) for b in res.json()["data"]]

        mine = str(booked["bookings"][0].get("id") or booked["bookings"][0].get("_id"))
        assert mine in await ids(rig["plain"])
        assert mine not in await ids(str(ObjectId()))
