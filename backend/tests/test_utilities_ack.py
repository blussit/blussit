"""The website's required 'I will provide Electricity & Water' tick is stored on each booking it created (None otherwise)."""
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from app.schemas.booking_schema import QuickAddress, QuickBookingLine, QuickBookingRequest
from app.services.auth_service import AuthService
from app.services.booking_service import BookingService
from tests.conftest import cleanup, db  # noqa: F401 — fixtures
from tests.factories import get_hatchback_type_id, get_star_wash_service_id, make_service_center

pytestmark = pytest.mark.asyncio


async def _book(db, cleanup, phone, pincode, **extra):
    center_id = await make_service_center(db, pincode=pincode)
    cleanup.append(("service_centers", {"_id": ObjectId(center_id)}))
    cleanup.append(("users", {"phone": phone}))
    cleanup.append(("addresses", {"line1": f"{pincode} Ack Lane, Indore"}))
    cleanup.append(("bookings", {"customer_phone": phone}))
    customer = await AuthService(db).ensure_customer_by_phone(phone, "Ack Owner")
    hatchback = await get_hatchback_type_id(db)
    star = await get_star_wash_service_id(db)
    result = await BookingService(db).create_quick_booking(
        QuickBookingRequest(
            customer_name="Ack Owner", customer_phone=phone,
            address=QuickAddress(line1=f"{pincode} Ack Lane, Indore", pincode=pincode),
            lines=[QuickBookingLine(vehicle_type=hatchback, quantity=2, service_ids=[star])],
            scheduled_date=(datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d"), scheduled_slot="09:00-12:00", **extra,
        ),
        customer=customer, source="web", allow_pinless=True,
    )
    return [await db.bookings.find_one({"_id": ObjectId(b["id"])}) for b in result["bookings"]]


async def test_a_ticked_box_is_stored_on_every_car(db, cleanup):
    rows = await _book(db, cleanup, "9777700971", "452071", utilities_ack=True)
    assert len(rows) == 2 and all(r.get("utilities_ack") is True for r in rows)


async def test_no_tick_stores_nothing(db, cleanup):
    rows = await _book(db, cleanup, "9777700972", "452072")
    assert rows and all(r.get("utilities_ack") is None for r in rows)
