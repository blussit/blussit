"""City-only services, copying a city, Cash On Service per service and city, and which wash an add-on may be sold with."""
import pytest
from bson import ObjectId

from app.core.exceptions import BadRequestException
from app.schemas.catalog_schema import CityPrice, ServiceCreateRequest, ServiceUpdateRequest
from app.services.addon_rules import addon_allowed, ensure_addons_allowed
from app.services.booking_service import BookingService
from app.services.catalog_service import ServiceCatalogService, public_for_city
from app.services.city_pricing import clean_city_pricing, copy_city, localized, offered_in
from tests.test_booking_centralization import _book, _customer, _line, _quote, _service, gateway, rig  # noqa: F401

pytestmark = pytest.mark.asyncio

CITY, OTHER = "Ztcity", "Ztother"


async def _city(rig, name: str = CITY):
    await rig["db"].service_centers.update_one({"_id": ObjectId(rig["center_id"])}, {"$set": {"location.city": name}})


async def _second_city(db, cleanup):
    from tests.factories import make_service_center

    other = await make_service_center(db, pincode="452391")
    await db.service_centers.update_one({"_id": ObjectId(other)}, {"$set": {"location.city": OTHER}})
    cleanup.append(("service_centers", {"_id": ObjectId(other)}))
    return other


async def _addon(rig, cleanup, name: str, price: float = 50.0, **extra) -> str:
    sid = await _service(rig["db"], cleanup, name, price, vehicle_types=[], is_addon=True)
    if extra:
        await rig["db"].services.update_one({"_id": ObjectId(sid)}, {"$set": extra})
    return sid


# ───────── sold only in some cities ─────────
def test_a_city_only_item_is_in_that_city_and_nowhere_else():
    item = {"_id": "s", "price": 100, "primary_listed": False, "city_pricing": {"bhopal": {"available": True}}}
    assert offered_in(item, "Bhopal") and not offered_in(item, "Indore") and not offered_in(item, "") and not offered_in(item, None)
    assert public_for_city([item], None) == [] and public_for_city([item], "Indore") == []
    assert [s["price"] for s in public_for_city([item], "bhopal")] == [100]
    # the entry that puts it on sale survives cleaning; for a primary item the same entry changes nothing
    assert clean_city_pricing({"Bhopal": {"available": True}}, False) == {"bhopal": {"available": True}}
    assert clean_city_pricing({"Bhopal": {"available": True}}) == {}
    # switched off keeps the city's own prices for when it is switched on again
    assert clean_city_pricing({"Bhopal": {"available": False, "price": 90}})["bhopal"]["price"] == 90


async def test_creating_from_a_city_view_and_the_per_city_switch(rig, cleanup, db):
    await _city(rig)
    await _second_city(db, cleanup)
    catalogue = ServiceCatalogService(db)
    category = await db.categories.find_one({})
    with pytest.raises(BadRequestException):  # sold nowhere
        await catalogue.create(ServiceCreateRequest(category_id=str(category["_id"]), name="Zt Nowhere Wash", price=99, primary_listed=False))
    made = await catalogue.create(ServiceCreateRequest(
        category_id=str(category["_id"]), name="Zt City Only Wash", price=99, primary_listed=False, city_pricing={CITY: CityPrice()},
    ))
    cleanup.append(("services", {"_id": ObjectId(made["id"])}))
    stored = await db.services.find_one({"_id": ObjectId(made["id"])})
    assert offered_in(stored, CITY) and not offered_in(stored, OTHER) and not offered_in(stored, "")

    # Another admin's city is written on its own and leaves the first one alone.
    await catalogue.set_city(made["id"], OTHER, CityPrice(price=129))
    stored = await db.services.find_one({"_id": ObjectId(made["id"])})
    assert offered_in(stored, CITY) and stored["city_pricing"]["ztother"]["price"] == 129
    # Switching a city off keeps its price.
    await catalogue.set_city(made["id"], OTHER, CityPrice(available=False, price=129))
    stored = await db.services.find_one({"_id": ObjectId(made["id"])})
    assert not offered_in(stored, OTHER) and stored["city_pricing"]["ztother"]["price"] == 129

    # A primary service: offered + no prices = back to "Same As Primary" (nothing stored).
    await catalogue.set_city(rig["plain"], CITY, CityPrice(price=260))
    await catalogue.set_city(rig["plain"], CITY, CityPrice())
    assert "ztcity" not in (await db.services.find_one({"_id": ObjectId(rig["plain"])}))["city_pricing"]
    with pytest.raises(BadRequestException):
        await catalogue.set_city(rig["plain"], "Nowhere City", CityPrice(price=10))


async def test_a_city_only_service_is_booked_only_there(rig, cleanup, db):
    await _city(rig)
    await db.services.update_one({"_id": ObjectId(rig["plain"])}, {"$set": {"primary_listed": False, "city_pricing": {"ztcity": {"available": True}}}})
    customer, address_id = await _customer(rig, cleanup)
    assert (await _quote(rig, customer, [_line(rig, "plain")], address_id))["total_amount"] == 200.0
    with pytest.raises(BadRequestException):  # no address and no city: the primary list
        await _quote(rig, None, [_line(rig, "plain")], phone="9800000002")
    await _city(rig, "Ztelsewhere")
    with pytest.raises(BadRequestException) as err:
        await _book(rig, customer, address_id, [_line(rig, "plain")])
    assert "isn't offered in" in err.value.message


async def test_the_public_list_over_http_hides_city_only_services(rig, cleanup, db):
    from httpx import ASGITransport, AsyncClient

    from app.core.security import create_access_token
    from app.main import app

    await _city(rig)
    await db.services.update_one({"_id": ObjectId(rig["plain"])}, {"$set": {"primary_listed": False, "city_pricing": {"ztcity": {"available": True}}}})
    admin = await db.users.find_one({"role": "admin"})
    auth = {"Authorization": "Bearer " + create_access_token(str(admin["_id"]), "admin", {"service_center_id": None, "tv": admin.get("token_version", 0)})}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        async def ids(params, headers=None):
            res = await http.get("/api/v1/services", params={"page_size": 100, **params}, headers=headers or {})
            return {s["id"] for s in res.json()["data"]}

        assert rig["plain"] not in await ids({})
        assert rig["plain"] in await ids({"city": CITY})
        assert rig["plain"] in await ids({"active_only": "false"}, auth)
        assert (await http.get(f"/api/v1/services/{rig['plain']}")).status_code == 404
        saved = await http.put(f"/api/v1/services/{rig['plain']}/cities/{CITY}", json={"available": True, "price": 222}, headers=auth)
        assert saved.status_code == 200 and saved.json()["data"]["city_pricing"]["ztcity"]["price"] == 222
        assert (await http.put(f"/api/v1/services/{rig['plain']}/cities/{CITY}", json={"available": True})).status_code in (401, 403)
        copied = await http.post(f"/api/v1/service-centers/cities/{CITY}/copy", json={"source": ""}, headers=auth)
        assert copied.status_code == 200 and copied.json()["data"]["city"] == CITY
        assert (await http.post(f"/api/v1/service-centers/cities/{CITY}/copy", json={"source": ""})).status_code in (401, 403)
    await db.services.update_many({}, {"$unset": {"city_pricing.ztcity": ""}})


# ───────── copy from another city / primary ─────────
async def test_a_copy_writes_the_citys_own_values(rig, cleanup, db):
    await _city(rig)
    await _second_city(db, cleanup)
    own = await _service(db, cleanup, "Zt Other Only", 80, vehicle_types=[])
    await db.services.update_one({"_id": ObjectId(own)}, {"$set": {"primary_listed": False, "city_pricing": {"ztother": {"available": True}}}})
    plain, travel = ObjectId(rig["plain"]), ObjectId(rig["travel"])
    await db.services.update_one({"_id": plain}, {"$set": {"city_pricing": {"ztcity": {"available": True, "price": 260.0, "prepaid_only": True}}}})
    await db.services.update_one({"_id": travel}, {"$set": {"city_pricing": {"ztcity": {"available": False}, "ztother": {"available": True, "price": 1.0}}}})

    result = await copy_city(db, CITY, OTHER)
    assert result["changed"] >= 2
    got = (await db.services.find_one({"_id": plain}))["city_pricing"]["ztother"]
    assert got["price"] == 260.0 and got["prepaid_only"] is True and got["available"] is True
    assert (await db.services.find_one({"_id": travel}))["city_pricing"]["ztother"]["available"] is False
    # copying never removes what the target added for itself
    assert offered_in(await db.services.find_one({"_id": ObjectId(own)}), OTHER)

    # From primary: explicit values, so a later primary change doesn't move the city.
    await copy_city(db, "", OTHER)
    await db.services.update_one({"_id": plain}, {"$set": {"price": 999.0, "prepaid_only": True}})
    seen = localized(await db.services.find_one({"_id": plain}), OTHER)
    assert seen["price"] == 200.0 and seen["prepaid_only"] is False
    assert offered_in(await db.services.find_one({"_id": ObjectId(own)}), OTHER)
    with pytest.raises(BadRequestException):
        await copy_city(db, OTHER, OTHER)
    await db.services.update_many({}, {"$unset": {"city_pricing.ztother": "", "city_pricing.ztcity": ""}})


# ───────── cash on service, per service and per city ─────────
async def test_one_no_cash_line_makes_the_whole_visit_online(rig, cleanup, db, gateway):
    await _city(rig)
    customer, address_id = await _customer(rig, cleanup)
    # An add-on with no cash in this city asks nothing of the visit: only a WASH decides (2026-12-18).
    wax = await _addon(rig, cleanup, "Zt No Cash Wax", 40, city_pricing={"ztcity": {"available": True, "prepaid_only": True}})
    with_wax = _line(rig, "plain").model_copy(update={"service_ids": [rig["plain"], wax]})
    assert not (await _quote(rig, customer, [with_wax], address_id))["online_only"]

    # A wash with no cash in this city makes the whole visit online — add-on or not.
    await db.services.update_one({"_id": ObjectId(rig["plain"])}, {"$set": {"city_pricing": {"ztcity": {"available": True, "prepaid_only": True}}}})
    line = with_wax
    quote = await _quote(rig, customer, [line], address_id)
    assert quote["online_only"] and quote["prepaid_service"] == (await db.services.find_one({"_id": ObjectId(rig["plain"])}))["name"]
    with pytest.raises(BadRequestException) as err:
        await _book(rig, customer, address_id, [line])
    assert "prepaid" in err.value.message
    # the same wash in a city that allows cash takes cash
    await _city(rig, "Ztelsewhere")
    assert not (await _quote(rig, customer, [line], address_id))["online_only"]
    await _city(rig)

    booked = await _book(rig, customer, address_id, [line], method="online")
    saved = await db.bookings.find_one({"_id": ObjectId(booked["bookings"][0]["id"])})
    assert saved["status"] == "awaiting_payment" and saved["prepaid_only"]
    with pytest.raises(BadRequestException):
        await BookingService(db).switch_to_cash(str(saved["_id"]), str(customer["_id"]))


async def test_the_bot_books_a_no_cash_service_awaiting_payment(rig, cleanup, db, gateway):
    await _city(rig)
    await db.services.update_one({"_id": ObjectId(rig["plain"])}, {"$set": {"city_pricing": {"ztcity": {"available": True, "prepaid_only": True}}}})
    customer, address_id = await _customer(rig, cleanup)
    booked = await _book(rig, customer, address_id, [_line(rig, "plain")], source="whatsapp")
    assert booked["awaiting_payment"] and booked["prepaid_only"] and booked["payment_link"]


async def test_adding_a_no_cash_addon_later_never_blocks_cash(rig, cleanup, db):
    await _city(rig)
    customer, address_id = await _customer(rig, cleanup)
    booked = await _book(rig, customer, address_id, [_line(rig, "plain")])
    booking_id = booked["bookings"][0]["id"]
    saved = await db.bookings.find_one({"_id": ObjectId(booking_id)})
    assert saved["payment_method"] == "cash" and not saved["prepaid_only"]
    # An add-on never takes cash away — only a wash can be prepaid (2026-12-18).
    wax = await _addon(rig, cleanup, "Zt No Cash Wax 2", 40, prepaid_only=True)
    service = BookingService(db)
    admin = await db.users.find_one({"role": "admin"})
    await service.add_services_on_site(booking_id, [wax], {}, str(admin["_id"]), "admin", payment="cash")
    saved = await db.bookings.find_one({"_id": ObjectId(booking_id)})
    assert not saved.get("prepaid_only") and not saved.get("cash_blocked") and saved["total_amount"] == 240.0


async def test_a_booking_made_with_cash_stays_cash_when_the_setting_changes(rig, cleanup, db):
    await _city(rig)
    customer, address_id = await _customer(rig, cleanup)
    booked = await _book(rig, customer, address_id, [_line(rig, "plain")])
    await db.services.update_one({"_id": ObjectId(rig["plain"])}, {"$set": {"prepaid_only": True}})
    saved = await db.bookings.find_one({"_id": ObjectId(booked["bookings"][0]["id"])})
    assert saved["payment_method"] == "cash" and not saved["prepaid_only"] and saved["status"] != "awaiting_payment"


# ───────── which wash an add-on goes with ─────────
def test_rules_by_wash_and_car_type():
    addon = {"_id": "a", "name": "Wax", "is_addon": True, "addon_rules": [{"service_id": "foam", "vehicle_types": ["suv"]}]}
    assert addon_allowed(addon, ["foam"], "suv") and not addon_allowed(addon, ["foam"], "sedan")
    assert not addon_allowed(addon, ["interior"], "suv")
    assert addon_allowed({"addon_rules": []}, ["anything"], "sedan")
    wash = {"_id": "interior", "name": "Interior", "is_addon": False}
    with pytest.raises(BadRequestException):
        ensure_addons_allowed([wash, addon], "suv")
    ensure_addons_allowed([wash, addon], "suv", exempt=["a"])


async def test_quote_booking_and_on_site_add_follow_the_rule(rig, cleanup, db):
    await _city(rig)
    addon = await _addon(rig, cleanup, "Zt Wax", addon_rules=[{"service_id": rig["travel"], "vehicle_types": []}])
    customer, address_id = await _customer(rig, cleanup)

    def with_addon():
        line = _line(rig, "plain")
        return line.model_copy(update={"service_ids": [rig["plain"], addon]})

    for attempt in (lambda: _quote(rig, customer, [with_addon()], address_id), lambda: _book(rig, customer, address_id, [with_addon()])):
        with pytest.raises(BadRequestException) as err:
            await attempt()
        assert "isn't offered with" in err.value.message

    booked = await _book(rig, customer, address_id, [_line(rig, "plain")])
    booking_id = booked["bookings"][0]["id"]
    service = BookingService(db)
    admin = await db.users.find_one({"role": "admin"})
    menu = await service.addable_services(booking_id, str(admin["_id"]), "admin")
    assert addon not in [s["id"] for s in menu]
    with pytest.raises(BadRequestException):
        await service.add_services_on_site(booking_id, [addon], {}, str(admin["_id"]), "admin")

    # Allowed with this wash: on the menu at its car-type price, and added.
    await db.services.update_one({"_id": ObjectId(addon)}, {"$set": {
        "addon_rules": [{"service_id": rig["plain"], "vehicle_types": [rig["hatchback"]]}], "vehicle_type_prices": {rig["hatchback"]: 75.0},
    }})
    menu = await service.addable_services(booking_id, str(admin["_id"]), "admin")
    assert addon in [s["id"] for s in menu]
    added = await service.add_services_on_site(booking_id, [addon], {}, str(admin["_id"]), "admin")
    assert added["added_total"] == 75.0


async def test_a_new_rule_never_breaks_or_reprices_a_saved_booking(rig, cleanup, db):
    await _city(rig)
    addon = await _addon(rig, cleanup, "Zt Polish", 60)
    customer, address_id = await _customer(rig, cleanup)
    line = _line(rig, "plain").model_copy(update={"service_ids": [rig["plain"], addon]})
    booked = await _book(rig, customer, address_id, [line])
    booking_id = booked["bookings"][0]["id"]
    total = booked["total_amount"]
    # The rule arrives afterwards, and the city stops selling the wash.
    await db.services.update_one({"_id": ObjectId(addon)}, {"$set": {"addon_rules": [{"service_id": rig["travel"], "vehicle_types": []}]}})
    await db.services.update_one({"_id": ObjectId(rig["plain"])}, {"$set": {"city_pricing": {"ztcity": {"available": False}}}})
    saved = await db.bookings.find_one({"_id": ObjectId(booking_id)})
    assert saved["total_amount"] == total and addon in saved["service_ids"]

    service = BookingService(db)
    car = await service._edit_car_plan(saved, None, str(customer["_id"]))
    priced = await service._price_services(
        customer_id=str(customer["_id"]), services=car["services"], quantities=car["quantities"], combo=None,
        vehicle_type=car["vehicle_type"], vehicle_id=None, first_time_eligible=False, subscription_id=None, coupon_code=None,
        city=CITY, kept_services=car["kept_services"], kept_addons=car["kept_addons"],
    )
    assert priced["subtotal"] == total
    await db.services.update_one({"_id": ObjectId(rig["plain"])}, {"$unset": {"city_pricing": ""}})


async def test_admin_saves_rules_for_add_ons_only(rig, cleanup, db):
    category = await db.categories.find_one({})
    catalogue = ServiceCatalogService(db)
    made = await catalogue.create(ServiceCreateRequest(
        category_id=str(category["_id"]), name="Zt Ruled Addon", price=40, is_addon=True,
        addon_rules=[{"service_id": rig["plain"], "vehicle_types": [rig["hatchback"]]}],
    ))
    cleanup.append(("services", {"_id": ObjectId(made["id"])}))
    assert made["addon_rules"] == [{"service_id": rig["plain"], "vehicle_types": [rig["hatchback"]]}]
    with pytest.raises(BadRequestException):  # an add-on can't hang off an add-on
        await catalogue.update(made["id"], ServiceUpdateRequest(addon_rules=[{"service_id": made["id"]}]))
    with pytest.raises(BadRequestException) as err:  # the only wash it goes with can't just vanish
        await catalogue.delete(rig["plain"])
    assert "offered only with it" in err.value.message
    cleared = await catalogue.update(made["id"], ServiceUpdateRequest(is_addon=False))
    assert cleared["addon_rules"] == []


async def test_a_price_sheet_is_always_filed_under_the_centers_own_city_even_when_a_covered_name_is_sent(rig, cleanup, db):
    """Admin picked "Covered Town" (a name the center only COVERS): the prices land on the center's own sheet, and no
    stray list is started under the covered name (which customers' prices would never read)."""
    await _city(rig)
    await db.service_centers.update_one(
        {"_id": ObjectId(rig["center_id"])}, {"$set": {"location.covered_cities": ["Zt Covered Town"]}},
    )
    sid = await _service(db, cleanup, "Zt Covered Sheet Wash", 100)
    catalogue = ServiceCatalogService(db)
    await catalogue.set_city(sid, "Zt Covered Town", CityPrice(price=555))
    row = await db.services.find_one({"_id": ObjectId(sid)})
    assert set(row["city_pricing"]) == {"ztcity"}
    assert row["city_pricing"]["ztcity"]["price"] == 555
