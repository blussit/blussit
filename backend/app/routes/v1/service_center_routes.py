from fastapi import APIRouter, Depends, Query
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, Field

from app.controllers.service_center_controller import ServiceCenterController
from app.core.authz import ensure_own_center
from app.core.dependencies import CurrentUser, PaginationParams, get_current_user, get_db, require_admin, require_manager_or_admin
from app.core.permissions import allow_section, allowed_center_ids, ensure_center_in_scope
from app.core.responses import success
from app.schemas.service_center_schema import CenterManagerInput, ServiceCenterCreateRequest, ServiceCenterUpdateRequest
from app.schemas.catalog_schema import CityCopyRequest
from app.services import city_pricing
from app.services.audit_service import AuditService
from app.services.booking_service import BookingService
from app.services.capacity_policy_service import CapacityPolicyService
from app.services.city_rename_service import unused_lists
from app.services.service_center_service import ServiceCenterService

router = APIRouter(prefix="/service-centers", tags=["Service Centers"])


class SlotCapacityUpdateRequest(BaseModel):
    date: str
    slot_key: str
    capacity: int | None = None
    is_closed: bool | None = None


class CapacityPolicyScheduleRequest(BaseModel):
    effective_date: str
    max_bookings_per_day: int
    # None or {} -> auto-distribute evenly across the center's slots.
    slot_distribution: dict[str, int] | None = None
    note: str | None = None


@router.get("", dependencies=[Depends(allow_section("service_centers", "view"))])
async def list_centers(
    active_only: bool = False,
    include_archived: bool = False,
    city: str | None = Query(default=None, max_length=80),
    pagination: PaginationParams = Depends(),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """`active_only` = pickers for NEW work (paused and archived centers are out);
    `include_archived` = history views (archived centers too, each row carries
    `status`: active | paused | archived)."""
    allowed = allowed_center_ids(current_user)
    return await ServiceCenterController(db).list(pagination, active_only, include_archived, center_ids=allowed, city=city)


@router.get("/lookup")
async def lookup_by_pincode(pincode: str = Query(..., max_length=10), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Public — "do you serve this pincode?". Answers with the public face
    of a center only (see ServiceCenterService.find_for_pincode)."""
    return await ServiceCenterController(db).find_for_pincode(pincode)


@router.get("/cities")
async def served_cities(db: AsyncIOMotorDatabase = Depends(get_db)):
    """The MANAGEMENT cities of the working service centers (each center's own city — the key of its price sheets and
    city discount tiers). The admin screens use this; customer pickers use /cities/public."""
    return success(await city_pricing.served_cities(db))


@router.get("/cities/public")
async def public_cities(db: AsyncIOMotorDatabase = Depends(get_db)):
    """Public — the cities a customer can pick: what each working center covers (its covered cities, else its own
    city). A center's management name is never listed once it covers named cities."""
    return success(await city_pricing.public_cities(db))


@router.get("/cities/center")
async def center_of_city(city: str = Query("", max_length=80), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Public — which working center serves the city a visitor picked, so the booking page can show THAT center's
    time slots before any address exists. One center -> its id; two or more cover the name -> `ambiguous` and no id
    (the address decides); unknown -> no id. Only the customer-facing spelling is returned — never the center's
    management name or city."""
    found = await city_pricing.resolve_city(db, city)
    ids = (found or {}).get("center_ids") or []
    return success({
        "center_id": ids[0] if len(ids) == 1 else None,
        "display": (found or {}).get("display") or "",
        "ambiguous": len(ids) > 1,
    })


@router.get("/cities/unused-lists", dependencies=[Depends(require_admin)])
async def unused_price_lists(db: AsyncIOMotorDatabase = Depends(get_db)):
    """Admin — city price lists no service center files under any more (a renamed or removed city), each with how many
    services it still sells. The "Copy Prices From" control offers them as sources so a list can be adopted by a
    center's current city without renaming anything back."""
    return success(await unused_lists(db))


@router.post("/cities/{city:path}/copy", dependencies=[Depends(require_admin)])
async def copy_city_catalogue(city: str, payload: CityCopyRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """This city's own copy of what another city (or the primary list) sells, at its prices and cash settings."""
    result = await city_pricing.copy_city(db, payload.source, city)
    await AuditService(db).log_action(current_user.id, current_user.role, "COPY_CITY_CATALOGUE", "services", result["city"], {"source": result["source"] or "primary", "changed": result["changed"]})
    return success(result, "Copied")


@router.get("/{center_id}/slots")
async def available_slots(center_id: str, date: str, db: AsyncIOMotorDatabase = Depends(get_db)):
    """Public — the booking form needs this to render the slot picker.
    Deliberately never returns raw capacity, only the exact wording the
    customer UI shows (see BookingService.available_slots)."""
    return success(await BookingService(db).available_slots(center_id, date))


@router.get("/{center_id}/slot-capacity", dependencies=[Depends(require_manager_or_admin)])
async def admin_slot_capacity(
    center_id: str,
    date: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Staff-facing — unlike the public /slots endpoint, this one shows
    raw capacity/booked/remaining numbers. A manager only sees their own
    center; admin can see any."""
    if current_user.role == "manager":
        ensure_own_center(current_user.role, current_user.service_center_id, center_id)
    return success(await BookingService(db).admin_slot_capacity(center_id, date))


@router.put("/{center_id}/slot-capacity", dependencies=[Depends(require_manager_or_admin)])
async def set_slot_capacity(
    center_id: str,
    payload: SlotCapacityUpdateRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    if current_user.role == "manager":
        ensure_own_center(current_user.role, current_user.service_center_id, center_id)
    result = await BookingService(db).set_slot_capacity(center_id, payload.date, payload.slot_key, payload.capacity, payload.is_closed)
    await AuditService(db).log_action(
        current_user.id, current_user.role, "UPDATE_SLOT_CAPACITY", "bookings", center_id,
        {"date": payload.date, "slot_key": payload.slot_key, "capacity": payload.capacity, "is_closed": payload.is_closed},
    )
    return success(result, "Slot capacity updated")


@router.get("/{center_id}/capacity-policy", dependencies=[Depends(require_manager_or_admin)])
async def capacity_policy_overview(
    center_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The Capacity page's header — today's active policy (daily max +
    per-slot distribution) and the next scheduled future change, if any.
    Section 1/4 of the ops spec: capacity's single source of truth."""
    if current_user.role == "manager":
        ensure_own_center(current_user.role, current_user.service_center_id, center_id)
    return success(await CapacityPolicyService(db).overview(center_id))


@router.get("/{center_id}/capacity-policy/history", dependencies=[Depends(require_manager_or_admin)])
async def capacity_policy_history(
    center_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    if current_user.role == "manager":
        ensure_own_center(current_user.role, current_user.service_center_id, center_id)
    return success(await CapacityPolicyService(db).list_history(center_id))


@router.post("/{center_id}/capacity-policy", dependencies=[Depends(require_manager_or_admin)])
async def schedule_capacity_policy(
    center_id: str,
    payload: CapacityPolicyScheduleRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Schedule (or, for a still-future/today's date, edit in place) a
    capacity change — 'Apply immediately' is just effective_date = today;
    'Apply from a future date' is any later date. See
    CapacityPolicyService.schedule_change for the full validation rules
    (slot totals must equal the daily max, no negative capacity, no past
    effective dates)."""
    result = await CapacityPolicyService(db).schedule_change(
        center_id, payload.effective_date, payload.max_bookings_per_day, payload.slot_distribution,
        current_user.id, current_user.role, current_user.service_center_id, payload.note,
    )
    await AuditService(db).log_action(
        current_user.id, current_user.role, "SCHEDULE_CAPACITY_POLICY", "service_centers", center_id,
        {"effective_date": payload.effective_date, "max_bookings_per_day": payload.max_bookings_per_day},
    )
    return success(result, "Capacity change saved")


@router.delete("/{center_id}/capacity-policy/{change_id}", dependencies=[Depends(require_manager_or_admin)])
async def cancel_capacity_policy(
    center_id: str,
    change_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    await CapacityPolicyService(db).cancel_scheduled_change(center_id, change_id, current_user.id, current_user.role, current_user.service_center_id)
    await AuditService(db).log_action(current_user.id, current_user.role, "CANCEL_CAPACITY_POLICY", "service_centers", center_id, {"change_id": change_id})
    return success(None, "Scheduled capacity change cancelled")


@router.get("/{center_id}", dependencies=[Depends(require_manager_or_admin)])
async def get_center(center_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Manager/admin — a manager needs this for their own center (e.g. its
    working hours, to bound the reschedule time picker). Their OWN center
    only: the doc carries the manager and contact details of whichever
    center is asked for. A manager sees the center's operation (type, share,
    who pays captains, default pay, kits) without the partner's phone/email,
    the franchise fee or the history — those are admin only."""
    ensure_own_center(current_user.role, current_user.service_center_id, center_id)
    return await ServiceCenterController(db).get(center_id, redact=current_user.role != "admin")


@router.post("", dependencies=[Depends(allow_section("service_centers", "edit"))])
async def create_center(
    payload: ServiceCenterCreateRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    # A center-scoped supervisor may manage only the centers they were
    # already given — a brand-new center is by definition outside that
    # fixed list, so creation stays with admin / an unrestricted ("All
    # Centers") supervisor only. (None never matches a real center id, so
    # this is a no-op for anyone not center-restricted.)
    ensure_center_in_scope(current_user, None)
    return await ServiceCenterController(db).create(current_user, payload)


# Creating staff accounts stays admin-only (never delegated to a supervisor —
# a manager account is a login with a center's data behind it).
@router.post("/{center_id}/manager", dependencies=[Depends(require_admin)])
async def add_center_manager(
    center_id: str,
    payload: CenterManagerInput,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    return await ServiceCenterController(db).add_manager(current_user, center_id, payload)


@router.post("/{center_id}/manager/reset-password", dependencies=[Depends(require_admin)])
async def reset_center_manager_password(
    center_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    return await ServiceCenterController(db).reset_manager_password(current_user, center_id)


class CityRenamePreviewRequest(BaseModel):
    city: str = Field(min_length=1, max_length=80)


@router.post("/{center_id}/city-rename/preview", dependencies=[Depends(require_admin)])
async def preview_city_rename(
    center_id: str,
    payload: CityRenamePreviewRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """No writes — what renaming this center's city to `city` carries over: the price lists of its services and combos,
    its city discount tiers, the plans bought for the old name and its bookings. `changes: false` = nothing moves (the
    same city, or only the spelling changed). `mode`: move | copy (another center still files under the old name) |
    join (another center already uses the new name — this center starts using that list)."""
    return success(await ServiceCenterService(db).preview_city_rename(center_id, payload.city))


@router.post("/{center_id}/slot-change/preview", dependencies=[Depends(allow_section("service_centers", "edit"))])
async def preview_slot_change(
    center_id: str,
    payload: ServiceCenterUpdateRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """No writes — what saving these opening hours / slot length would move: every upcoming booking (old -> new
    time), over-capacity warnings, overrides / closures and scheduled capacity changes that follow, and a `token`
    to send back with `move_bookings: true`. `needs_confirmation: false` = nothing live is affected, save as usual."""
    ensure_center_in_scope(current_user, center_id)
    return success(await ServiceCenterService(db).preview_slot_change(center_id, payload))


@router.put("/{center_id}", dependencies=[Depends(allow_section("service_centers", "edit"))])
async def update_center(
    center_id: str,
    payload: ServiceCenterUpdateRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    ensure_center_in_scope(current_user, center_id)
    return await ServiceCenterController(db).update(current_user, center_id, payload)


@router.post("/{center_id}/restore", dependencies=[Depends(allow_section("service_centers", "edit"))])
async def restore_center(
    center_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    ensure_center_in_scope(current_user, center_id)
    return await ServiceCenterController(db).restore(current_user, center_id)


@router.delete("/{center_id}", dependencies=[Depends(allow_section("service_centers", "edit"))])
async def delete_center(
    center_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    ensure_center_in_scope(current_user, center_id)
    return await ServiceCenterController(db).delete(current_user, center_id)
