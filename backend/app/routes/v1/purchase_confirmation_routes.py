from bson import ObjectId
from fastapi import APIRouter, Depends
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import get_db
from app.core.exceptions import NotFoundException
from app.core.responses import success
from app.services.purchase_confirmation_service import PurchaseConfirmationService

# Deliberately NO auth dependency anywhere in this router — a guest who
# just completed a purchase (once guest checkout exists) has no session
# yet, and even a logged-in customer's Thank You page load shouldn't need
# a fresh token refresh race. Security comes from the token itself being
# unguessable + short-lived (see PurchaseConfirmationService), not from
# authentication.
router = APIRouter(prefix="/purchase-confirmations", tags=["Purchase Confirmations"])


@router.get("/{token}")
async def get_confirmation(token: str, db: AsyncIOMotorDatabase = Depends(get_db)):
    result = await PurchaseConfirmationService(db).redeem(token)
    if not result:
        raise NotFoundException("This confirmation link is invalid or has expired.")
    await _overlay_live_booking_state(db, result)
    return success(result)


async def _overlay_live_booking_state(db: AsyncIOMotorDatabase, result: dict) -> None:
    """The ticket's payload is a snapshot from the moment of booking, when an
    online booking is still "awaiting payment". Once it is paid (or switched to
    cash) the page must say so — also after a refresh."""
    if result.get("type") != "booking" or not ObjectId.is_valid(result.get("reference_id") or ""):
        return
    booking = await db.bookings.find_one({"_id": ObjectId(result["reference_id"])}, {"status": 1, "payment_method": 1, "payment_status": 1})
    if not booking:
        return
    payload = result.setdefault("payload", {})
    awaiting = booking.get("status") == "awaiting_payment"
    payload["awaiting_payment"] = awaiting
    if booking.get("payment_method"):
        payload["payment_method"] = booking["payment_method"]
    if not awaiting:
        payload["payment_link"] = None
