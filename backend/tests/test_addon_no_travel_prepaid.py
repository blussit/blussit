"""
Distance charge and Prepaid depend ONLY on a visit's washes — never on add-ons
(founder 2026-12-18). An add-on carrying `prepaid_only` / `charges_travel`
(old data, or a city sheet) imposes nothing; a prepaid or distance-charged WASH
still does, once per visit, whether or not add-ons ride along.
"""
import pytest
from bson import ObjectId

from app.core.exceptions import BadRequestException
from app.schemas.booking_schema import QuickBookingLine
from app.services.booking_service import BookingService
from tests.test_offer_travel_prepaid import _customer, _line, _quick, _service, gateway, rig  # noqa: F401  (fixtures)

pytestmark = pytest.mark.asyncio


async def _addon(rig, cleanup, name: str, price: float = 50.0, **flags) -> str:
    sid = await _service(rig["db"], cleanup, name, price, **flags)
    await rig["db"].services.update_one({"_id": ObjectId(sid)}, {"$set": {"is_addon": True}})
    return sid


def _with_addon(rig, wash: str, addon: str) -> QuickBookingLine:
    return QuickBookingLine(vehicle_type=rig["hatchback"], quantity=1, service_ids=[rig[wash], addon])


# ------------------------------------------------------------------ unit rule


async def test_car_terms_read_washes_only():
    wash = {"name": "Wash", "prepaid_only": True, "charges_travel": True}
    addon = {"name": "Addon", "is_addon": True, "prepaid_only": True, "charges_travel": True}
    only_addon = BookingService._car_terms([addon], False)
    assert only_addon == {"charges_travel": False, "prepaid_service": None}
    both = BookingService._car_terms([wash, addon], False)
    assert both == {"charges_travel": True, "prepaid_service": "Wash"}  # the add-on is never named
    # A plan-covered car asks for nothing — not even for a prepaid add-on on top.
    assert BookingService._car_terms([wash, addon], True) == {"charges_travel": False, "prepaid_service": None}


# -------------------------------------------------------------------- travel


async def test_distance_charge_applies_once_with_or_without_addons(rig, cleanup):
    addon = await _addon(rig, cleanup, "Test Plain Addon")
    customer, address_id = await _customer(rig, cleanup)
    bare = (await _quick(rig, customer, address_id, [_line(rig, "travel")]))["bookings"][0]
    with_addon = (await _quick(rig, customer, address_id, [_with_addon(rig, "travel", addon)], day=3))["bookings"][0]
    assert bare["travel_charge"] == 5.0
    assert with_addon["travel_charge"] == 5.0  # not waived, not doubled
    assert with_addon["total_amount"] == bare["total_amount"] + 50.0


async def test_addon_with_charges_travel_never_adds_distance(rig, cleanup):
    addon = await _addon(rig, cleanup, "Test Travelling Addon", charges_travel=True)
    customer, address_id = await _customer(rig, cleanup)
    booking = (await _quick(rig, customer, address_id, [_with_addon(rig, "plain", addon)]))["bookings"][0]
    assert booking["travel_charge"] == 0.0 and booking["travel_charge_km"] is None
    assert booking["total_amount"] == 250.0


# ------------------------------------------------------------------- prepaid


async def test_prepaid_addon_does_not_force_online(rig, cleanup, gateway):
    addon = await _addon(rig, cleanup, "Test Prepaid Addon", prepaid_only=True)
    customer, address_id = await _customer(rig, cleanup)
    result = await _quick(rig, customer, address_id, [_with_addon(rig, "plain", addon)], method="cash")
    booking = result["bookings"][0]
    assert booking["prepaid_only"] is False and not result.get("awaiting_payment")
    assert booking["status"] == "pending"


async def test_a_prepaid_wash_still_makes_the_visit_online_with_addons(rig, cleanup, gateway):
    addon = await _addon(rig, cleanup, "Test Plain Addon 2")
    customer, address_id = await _customer(rig, cleanup)
    with pytest.raises(BadRequestException, match="prepaid"):
        await _quick(rig, customer, address_id, [_with_addon(rig, "offer", addon)], method="cash")
    result = await _quick(rig, customer, address_id, [_with_addon(rig, "offer", addon)], method="online")
    assert result["bookings"][0]["prepaid_only"] is True and result["awaiting_payment"]


# ------------------------------------------------------------ on-site add-on


async def test_on_site_prepaid_addon_does_not_block_cash(rig, cleanup):
    addon = await _addon(rig, cleanup, "Test Onsite Prepaid Addon", prepaid_only=True)
    customer, address_id = await _customer(rig, cleanup)
    booking = (await _quick(rig, customer, address_id, [_line(rig, "plain")]))["bookings"][0]
    out = await BookingService(rig["db"]).add_services_on_site(
        booking["id"], [addon], {}, rig["manager_id"], "manager", rig["center_id"], payment="cash",
    )
    fresh = await rig["db"].bookings.find_one({"_id": ObjectId(booking["id"])})
    assert out["added_total"] == 50.0
    assert not fresh.get("prepaid_only") and not fresh.get("cash_blocked")
    assert fresh["travel_charge"] == 0.0


# ------------------------------------------------------------------ catalogue


async def test_catalogue_drops_prepaid_and_distance_from_addons(db, cleanup):
    from app.schemas.catalog_schema import ServiceCreateRequest, ServiceUpdateRequest
    from app.services.catalog_service import ServiceCatalogService

    category = await db.categories.find_one({"slug": "car-care"})
    svc = ServiceCatalogService(db)
    created = await svc.create(ServiceCreateRequest(
        category_id=str(category["_id"]), name="Test Catalogue Addon", description="x", price=40, duration_minutes=10,
        is_addon=True, prepaid_only=True, charges_travel=True,
    ))
    cleanup.append(("services", {"_id": ObjectId(created["id"])}))
    assert created["prepaid_only"] is False and created["charges_travel"] is False

    again = await svc.update(created["id"], ServiceUpdateRequest(prepaid_only=True, charges_travel=True))
    assert again["prepaid_only"] is False and again["charges_travel"] is False

    # A wash keeps both.
    wash = await svc.create(ServiceCreateRequest(
        category_id=str(category["_id"]), name="Test Catalogue Wash", description="x", price=100, duration_minutes=30,
        prepaid_only=True, charges_travel=True,
    ))
    cleanup.append(("services", {"_id": ObjectId(wash["id"])}))
    assert wash["prepaid_only"] is True and wash["charges_travel"] is True
