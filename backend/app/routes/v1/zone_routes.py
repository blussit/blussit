"""
Service-zone management (admin draws polygons) + the public pin-based
coverage check the booking wizard uses. Zone edits are audited.
"""
import httpx
from bson import ObjectId
from fastapi import APIRouter, Depends
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, Field

from app.utils import map_link
from app.core.exceptions import BadRequestException, NotFoundException
from app.core.dependencies import CurrentUser, get_current_user, get_db
from app.core.permissions import allow_section, allowed_center_ids, ensure_center_in_scope
from app.core.responses import success
from app.services.audit_service import AuditService
from app.services.zone_service import ZoneService

router = APIRouter(prefix="/service-zones", tags=["Service zones"])


class ZoneCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    service_center_id: str
    # [[lng, lat], ...] — GeoJSON order, straight from the map drawing.
    ring: list[list[float]] = Field(min_length=3, max_length=200)


class ZoneUpdateRequest(BaseModel):
    name: str | None = None
    ring: list[list[float]] | None = Field(default=None, max_length=200)
    is_active: bool | None = None


class CoverageCheckRequest(BaseModel):
    latitude: float | None = None
    longitude: float | None = None
    pincode: str | None = Field(default=None, max_length=10)
    # The city the visitor picked ("Noida"): decides the city named back, and routes a pinless pincode nobody lists
    # when exactly one center covers it.
    city: str | None = Field(default=None, max_length=60)
    # The pin's own city from the reverse-geocode — names the right city when the pin is outside the picked one.
    address_city: str | None = Field(default=None, max_length=100)


async def _zone_center_or_404(db: AsyncIOMotorDatabase, zone_id: str) -> str | None:
    zone = await db.service_zones.find_one({"_id": ObjectId(zone_id)}, {"service_center_id": 1}) if ObjectId.is_valid(zone_id) else None
    if not zone:
        raise NotFoundException("Zone not found")
    return zone.get("service_center_id")


@router.get("", dependencies=[Depends(allow_section("service_zones", "view"))])
async def list_zones(
    service_center_id: str | None = None, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db),
):
    allowed = allowed_center_ids(current_user)
    if service_center_id and allowed is not None and service_center_id not in allowed:
        return success([])
    zones = await ZoneService(db).list_zones(service_center_id)
    if allowed is not None:
        zones = [z for z in zones if z.get("service_center_id") in allowed]
    return success(zones)


@router.post("", dependencies=[Depends(allow_section("service_zones", "edit"))])
async def create_zone(payload: ZoneCreateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    ensure_center_in_scope(current_user, payload.service_center_id)
    zone = await ZoneService(db).create_zone(payload.name, payload.service_center_id, payload.ring)
    await AuditService(db).log_action(current_user.id, current_user.role, "CREATE_SERVICE_ZONE", "zones", zone["id"], {"name": zone["name"]})
    return success(zone, message="Zone created")


@router.put("/{zone_id}", dependencies=[Depends(allow_section("service_zones", "edit"))])
async def update_zone(zone_id: str, payload: ZoneUpdateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    ensure_center_in_scope(current_user, await _zone_center_or_404(db, zone_id))
    zone = await ZoneService(db).update_zone(zone_id, name=payload.name, ring=payload.ring, is_active=payload.is_active)
    await AuditService(db).log_action(current_user.id, current_user.role, "UPDATE_SERVICE_ZONE", "zones", zone_id, {"fields": [k for k, v in payload.model_dump().items() if v is not None]})
    return success(zone, message="Zone updated")


@router.delete("/{zone_id}", dependencies=[Depends(allow_section("service_zones", "edit"))])
async def delete_zone(zone_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    ensure_center_in_scope(current_user, await _zone_center_or_404(db, zone_id))
    await ZoneService(db).delete_zone(zone_id)
    await AuditService(db).log_action(current_user.id, current_user.role, "DELETE_SERVICE_ZONE", "zones", zone_id, {})
    return success({}, message="Zone removed")


class MapLinkRequest(BaseModel):
    url: str = Field(min_length=10, max_length=500)


@router.post("/map-link")
async def read_map_link(payload: MapLinkRequest):
    """Coordinates behind a Google Maps short link a customer shared (public: the booking page uses it; rate limited)."""
    try:
        point = await map_link.resolve(payload.url.strip())
    except httpx.HTTPError:
        point = None
    if not point:
        raise BadRequestException("Couldn't read a location from that link. Paste the coordinates instead.")
    return success({"lat": point[0], "lng": point[1]})


@router.post("/coverage-check")
async def coverage_check(payload: CoverageCheckRequest, db: AsyncIOMotorDatabase = Depends(get_db)):
    """Public: is this location served? The pin decides when zones exist;
    pincode is the fallback for pinless requests / a zone-less rollout.
    Returns the dispatch center so the wizard can load its slots."""
    from app.services.booking_service import BookingService
    from app.core.exceptions import BadRequestException

    from app.services.city_pricing import city_key, display_city_for

    fake_address = {"latitude": payload.latitude, "longitude": payload.longitude, "pincode": payload.pincode or "", "city": payload.address_city}
    try:
        center, distance_km = await BookingService(db)._resolve_service_center(fake_address, city=payload.city)
    except BadRequestException as exc:
        pin_required = "[PIN_REQUIRED]" in (exc.message or "")
        return success({"covered": False, "center": None, "pin_required": pin_required})
    from app.services.pricing_service import PricingService

    loc = center.get("location") or {}
    # What a visit here pays IF it includes a charges_travel service — by
    # ROAD, the same (cached) distance create_booking charges, so the
    # wizard never guesses. At THIS center's own rate (free km, ₹ per km).
    charge_km, _source = await BookingService(db).charge_distance_km(center, fake_address, distance_km)
    shown = display_city_for(center, payload.city, fake_address)
    return success({
        "covered": True,
        # `city` is the center's pricing city (what ?city= price requests use) — an internal key; customer screens
        # show `display_city`, and `rerouted` says the location belongs to a different city than the one picked.
        "center": {"id": str(center["_id"]), "name": center.get("name"), "city": loc.get("city"), "state": loc.get("state")},
        "display_city": shown,
        "rerouted": bool(payload.city) and city_key(shown) != city_key(payload.city),
        "distance_km": charge_km,
        "travel": await PricingService(db).travel_quote(charge_km, center),
    })
