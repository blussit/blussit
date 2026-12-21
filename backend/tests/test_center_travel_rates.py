"""Distance charge per service center (founder 2026-12-20).

Each center may set its own free km and ₹ per km (`travel_free_km`, `travel_per_km_rate`); null = the platform default
(pricing_config customer_free_km / customer_per_km_rate). The serving center's numbers drive every place the charge is
computed: quote, create (single + visit), customer/admin edit, the coverage check. Rules that stay: road distance with a
straight-line fallback, half-up whole rupees, only WASH lines trigger it, once per visit, none on a logged job.
Local Mongo only."""
import itertools
from datetime import timedelta

import pytest
from bson import ObjectId

from app.schemas.booking_schema import BookingEditRequest, QuickAddress, QuickBookingLine, QuickBookingRequest
from app.services.booking_service import BookingService
from app.services.pricing_service import PricingService, center_travel_rates, compute_travel_quote
from app.utils.timezone import now_ist
from tests.factories import get_hatchback_type_id, make_customer, make_service_center

pytestmark = pytest.mark.asyncio
_seq = itertools.count(1)

LAT, LNG = 25.9, 81.3  # far from every other test center
KM = 111.195
DEFAULTS = {"customer_free_km": 5.0, "customer_per_km_rate": 2.0}


def _day(offset: int) -> str:
    return (now_ist() + timedelta(days=offset)).strftime("%Y-%m-%d")


def _client():
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _center(db, cleanup, **fields) -> str:
    cid = await make_service_center(db, pincode=f"8{next(_seq):05d}", latitude=LAT, longitude=LNG)
    await db.service_centers.update_one(
        {"_id": ObjectId(cid)}, {"$set": {"location.city": "Zztravel Town", "location.radius_km": 40.0, **fields}},
    )
    for coll, key in (("slot_capacity", "service_center_id"), ("daily_capacity", "service_center_id")):
        cleanup.append((coll, {key: cid}))
    cleanup.append(("service_centers", {"_id": ObjectId(cid)}))
    return cid


async def _service(db, cleanup, price: float, **flags) -> str:
    category = await db.categories.find_one({"slug": "car-care"})
    res = await db.services.insert_one({
        "category_id": str(category["_id"]), "name": f"Zz Trip {next(_seq)}", "slug": f"zz-trip-{next(_seq)}",
        "vehicle_types": [], "price": price, "discounted_price": None, "vehicle_type_prices": {}, "vehicle_type_discounted_prices": {},
        "duration_minutes": 30, "is_addon": False, "is_active": True, "is_deleted": False, **flags,
    })
    cleanup.append(("services", {"_id": res.inserted_id}))
    return str(res.inserted_id)


async def _rig(db, cleanup, **center_fields) -> dict:
    return {
        "db": db, "center": await _center(db, cleanup, **center_fields), "hatchback": await get_hatchback_type_id(db),
        "trip": await _service(db, cleanup, 300.0, charges_travel=True),
        "plain": await _service(db, cleanup, 200.0), "addon": await _service(db, cleanup, 60.0, is_addon=True, charges_travel=False),
    }


async def _customer(db, cleanup, km: float):
    customer_id = await make_customer(db)
    address = await db.addresses.insert_one({
        "owner_id": customer_id, "label": "Home", "line1": f"Zz Lane {next(_seq)}", "city": "Zztravel Town", "state": "UP",
        "pincode": "211001", "latitude": LAT + km / KM, "longitude": LNG, "is_default": True, "is_deleted": False,
    })
    for coll, flt in (
        ("bookings", {"customer_id": customer_id}), ("notifications", {"user_id": customer_id}), ("addresses", {"owner_id": customer_id}),
        ("users", {"_id": ObjectId(customer_id)}),
    ):
        cleanup.append((coll, flt))
    return await db.users.find_one({"_id": ObjectId(customer_id)}), str(address.inserted_id)


def _line(rig, key: str, quantity: int = 1) -> QuickBookingLine:
    return QuickBookingLine(vehicle_type=rig["hatchback"], quantity=quantity, service_ids=[rig[key]])


async def _quick(rig, customer, address_id, lines, offset=2) -> dict:
    day = _day(offset)
    slots = await BookingService(rig["db"]).available_slots(rig["center"], day)
    slot = next((s["key"] for s in slots if s["status"] == "available"), None)
    if slot is None:
        pytest.skip("no bookable slot")
    return await BookingService(rig["db"]).create_quick_booking(
        QuickBookingRequest(customer_name=customer["full_name"], customer_phone=customer["phone"], address_id=address_id,
                            lines=lines, scheduled_date=day, scheduled_slot=slot, payment_method="cash"),
        customer=customer, source="app", allow_pinless=True, notify_background=False,
    )


async def _row(rig, booking_id: str) -> dict:
    return await rig["db"].bookings.find_one({"_id": ObjectId(booking_id)})


# ------------------------------------------------------------- the maths


def test_center_numbers_win_each_on_its_own():
    assert center_travel_rates(DEFAULTS, None) == (5.0, 2.0)
    assert center_travel_rates(DEFAULTS, {}) == (5.0, 2.0)
    assert center_travel_rates(DEFAULTS, {"travel_free_km": 2, "travel_per_km_rate": 10}) == (2.0, 10.0)
    assert center_travel_rates(DEFAULTS, {"travel_per_km_rate": 7}) == (5.0, 7.0)  # only the rate set: default free km
    assert center_travel_rates(DEFAULTS, {"travel_free_km": 0, "travel_per_km_rate": 0}) == (0.0, 0.0)  # a real zero is not "unset"


async def test_quote_boundaries_and_rounding_at_a_centers_numbers(db, cleanup):
    center = {"travel_free_km": 5.0, "travel_per_km_rate": 3.0}
    svc = PricingService(db)
    assert (await svc.travel_quote(5.0, center))["charge"] == 0  # exactly the free km
    assert (await svc.travel_quote(5.01, center))["charge"] == 0  # ₹0.03
    assert (await svc.travel_quote(5.5, center))["charge"] == 2  # ₹1.50 rounds half-up
    assert (await svc.travel_quote(8.0, center))["charge"] == 9
    got = await svc.travel_quote(8.0, center)
    assert got["free_km"] == 5.0 and got["per_km_rate"] == 3.0 and got["distance_km"] == 8.0
    assert (await svc.travel_quote(7.0))["charge"] == compute_travel_quote(7.0, 5.0, 2.0)["charge"] == 4  # no center = default


# ------------------------------------------------------ booking + quote


async def test_a_centers_own_rate_drives_the_booking_and_the_quote(db, cleanup):
    rig = await _rig(db, cleanup, travel_free_km=2.0, travel_per_km_rate=10.0)
    customer, address_id = await _customer(db, cleanup, km=7.4)
    lines = [_line(rig, "trip")]
    quote = await BookingService(db).quote_visit(
        customer_id=str(customer["_id"]), phone=customer["phone"], lines=lines, address={"latitude": LAT + 7.4 / KM, "longitude": LNG, "pincode": "000000"},
    )
    result = await _quick(rig, customer, address_id, lines)
    booking = await _row(rig, result["bookings"][0]["id"])
    expected = compute_travel_quote(booking["travel_charge_km"], 2.0, 10.0)["charge"]
    assert expected >= 50 and booking["travel_charge"] == expected  # not the ₹5 the default would charge
    assert booking["travel_free_km"] == 2.0 and booking["travel_per_km_rate"] == 10.0
    assert booking["total_amount"] == 300.0 + expected
    # The quote the customer saw is the same number, to the rupee.
    assert quote["travel_charge"] == expected and quote["travel"]["per_km_rate"] == 10.0 and quote["travel"]["free_km"] == 2.0
    assert quote["total_amount"] == booking["total_amount"]


async def test_a_center_with_no_numbers_charges_the_platform_default(db, cleanup):
    rig = await _rig(db, cleanup)
    customer, address_id = await _customer(db, cleanup, km=7.4)
    booking = await _row(rig, (await _quick(rig, customer, address_id, [_line(rig, "trip")]))["bookings"][0]["id"])
    assert booking["travel_charge"] == compute_travel_quote(booking["travel_charge_km"], 5.0, 2.0)["charge"] == 5
    assert booking["travel_free_km"] == 5.0 and booking["travel_per_km_rate"] == 2.0


async def test_a_center_can_waive_the_distance_charge(db, cleanup):
    rig = await _rig(db, cleanup, travel_per_km_rate=0.0)
    customer, address_id = await _customer(db, cleanup, km=9.0)
    booking = await _row(rig, (await _quick(rig, customer, address_id, [_line(rig, "trip")]))["bookings"][0]["id"])
    assert booking["travel_charge"] == 0.0 and booking["total_amount"] == 300.0


async def test_one_charge_per_visit_and_only_wash_lines_trigger_it(db, cleanup):
    rig = await _rig(db, cleanup, travel_free_km=1.0, travel_per_km_rate=4.0)
    customer, address_id = await _customer(db, cleanup, km=6.0)
    # A visit of two washes pays the trip once, on the first paying car, at this center's rate.
    result = await _quick(rig, customer, address_id, [_line(rig, "trip", quantity=2)])
    charges = sorted(b["travel_charge"] for b in result["bookings"])
    km = (await _row(rig, result["bookings"][0]["id"]))["travel_charge_km"] or (await _row(rig, result["bookings"][1]["id"]))["travel_charge_km"]
    assert charges[0] == 0.0 and charges[1] == compute_travel_quote(km, 1.0, 4.0)["charge"] > 15
    # A wash with no charges_travel flag (and an add-on) never pays a distance charge, whatever the center's rate.
    other, other_address = await _customer(db, cleanup, km=6.0)
    plain = await _row(rig, (await _quick(rig, other, other_address, [_line(rig, "plain")], offset=3))["bookings"][0]["id"])
    assert plain["travel_charge"] == 0.0 and plain["travel_free_km"] is None
    addon_quote = await BookingService(db).quote_visit(
        customer_id=str(other["_id"]), phone=other["phone"], lines=[QuickBookingLine(vehicle_type=rig["hatchback"], quantity=1, service_ids=[rig["plain"], rig["addon"]])],
        address={"latitude": LAT + 6.0 / KM, "longitude": LNG, "pincode": "000000"},
    )
    assert addon_quote["travel_charge"] == 0.0


async def test_log_mode_quote_has_no_distance_charge_at_any_rate(db, cleanup):
    rig = await _rig(db, cleanup, travel_free_km=0.0, travel_per_km_rate=50.0)
    customer, _ = await _customer(db, cleanup, km=6.0)
    quote = await BookingService(db).quote_visit(
        customer_id=str(customer["_id"]), phone=customer["phone"], lines=[_line(rig, "trip")], log_mode=True, log_center_id=rig["center"],
        address={"latitude": LAT + 6.0 / KM, "longitude": LNG, "pincode": "000000"},
    )
    assert quote["travel_charge"] == 0.0


async def test_coverage_check_uses_the_serving_centers_rate(db, cleanup):
    rig = await _rig(db, cleanup, travel_free_km=1.0, travel_per_km_rate=6.0)
    async with _client() as c:
        data = (await c.post("/api/v1/service-zones/coverage-check", json={"latitude": LAT + 4.0 / KM, "longitude": LNG})).json()["data"]
    assert data["center"]["id"] == rig["center"]
    assert data["travel"]["free_km"] == 1.0 and data["travel"]["per_km_rate"] == 6.0
    assert data["travel"]["charge"] == compute_travel_quote(data["distance_km"], 1.0, 6.0)["charge"] > 15


# ---------------------------------------------------------------- edits


async def test_an_address_edit_reprices_with_the_serving_centers_current_numbers(db, cleanup):
    rig = await _rig(db, cleanup, travel_free_km=2.0, travel_per_km_rate=10.0)
    customer, address_id = await _customer(db, cleanup, km=3.0)
    made = (await _quick(rig, customer, address_id, [_line(rig, "trip")]))["bookings"][0]
    first = await _row(rig, made["id"])
    assert first["travel_charge"] == compute_travel_quote(first["travel_charge_km"], 2.0, 10.0)["charge"] > 0
    # The center changes its rate; an old booking is untouched until it is edited.
    await db.service_centers.update_one({"_id": ObjectId(rig["center"])}, {"$set": {"travel_per_km_rate": 4.0, "travel_free_km": 3.0}})
    assert (await _row(rig, made["id"]))["travel_charge"] == first["travel_charge"]
    await BookingService(db).edit_booking(
        made["id"],
        BookingEditRequest(address=QuickAddress(line1="Far Lane 9, Zztravel Town", city="Zztravel Town", state="UP", pincode="211001",
                                                latitude=LAT + 9.0 / KM, longitude=LNG)),
        str(customer["_id"]), "customer",
    )
    after = await _row(rig, made["id"])
    assert after["travel_free_km"] == 3.0 and after["travel_per_km_rate"] == 4.0
    assert after["travel_charge"] == compute_travel_quote(after["travel_charge_km"], 3.0, 4.0)["charge"] > 15


async def test_a_legacy_booking_without_stored_numbers_edits_cleanly(db, cleanup):
    rig = await _rig(db, cleanup, travel_free_km=2.0, travel_per_km_rate=10.0)
    customer, address_id = await _customer(db, cleanup, km=4.0)
    made = (await _quick(rig, customer, address_id, [_line(rig, "trip")]))["bookings"][0]
    await db.bookings.update_one({"_id": ObjectId(made["id"])}, {"$unset": {"travel_free_km": "", "travel_per_km_rate": "", "display_city": ""}})
    await BookingService(db).edit_booking(
        made["id"],
        BookingEditRequest(address=QuickAddress(line1="Other Lane 3, Zztravel Town", city="Zztravel Town", state="UP", pincode="211001",
                                                latitude=LAT + 8.0 / KM, longitude=LNG)),
        str(customer["_id"]), "customer",
    )
    after = await _row(rig, made["id"])
    assert after["travel_charge"] == compute_travel_quote(after["travel_charge_km"], 2.0, 10.0)["charge"]
    assert after["travel_per_km_rate"] == 10.0


# ------------------------------------------------------------ the admin


def _auth(user_id: str, role: str, center_id: str | None = None) -> dict:
    from app.core.security import create_access_token

    return {"Authorization": f"Bearer {create_access_token(user_id, role, {'service_center_id': center_id, 'tv': 0})}"}


async def test_only_staff_with_the_centers_section_can_set_the_numbers(db, cleanup):
    rig = await _rig(db, cleanup)
    admin = await db.users.find_one({"role": "admin"})
    customer, _ = await _customer(db, cleanup, km=1.0)
    manager = await db.users.find_one({"role": "manager"})
    body = {"travel_free_km": 3, "travel_per_km_rate": 8.5}
    async with _client() as c:
        for who in (_auth(str(customer["_id"]), "customer"), _auth(str(manager["_id"]), "manager", str(manager.get("service_center_id") or ""))):
            denied = await c.put(f"/api/v1/service-centers/{rig['center']}", json=body, headers=who)
            assert denied.status_code in (401, 403), denied.text
        h = _auth(str(admin["_id"]), "admin")
        ok = await c.put(f"/api/v1/service-centers/{rig['center']}", json=body, headers=h)
        assert ok.status_code == 200, ok.text
        assert ok.json()["data"]["travel_free_km"] == 3 and ok.json()["data"]["travel_per_km_rate"] == 8.5
        for bad in ({"travel_free_km": -1}, {"travel_per_km_rate": -0.5}, {"travel_per_km_rate": "x"}):
            assert (await c.put(f"/api/v1/service-centers/{rig['center']}", json=bad, headers=h)).status_code == 422
        # null puts a number back on the platform default; the other stays.
        back = await c.put(f"/api/v1/service-centers/{rig['center']}", json={"travel_per_km_rate": None}, headers=h)
        assert back.json()["data"]["travel_per_km_rate"] is None and back.json()["data"]["travel_free_km"] == 3
    assert await PricingService(db).center_travel_rates(await db.service_centers.find_one({"_id": ObjectId(rig["center"])})) == (3.0, 2.0)
