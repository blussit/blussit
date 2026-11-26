from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query, Request
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, Field

from app.core.authz import ensure_own_center
from app.core.dependencies import CurrentUser, PaginationParams, get_current_user, get_db, require_captain, require_manager_or_admin
from app.core.exceptions import BadRequestException, ForbiddenException, NotFoundException
from app.core.responses import paginated, success
from app.repositories.captain_location_repository import CaptainLocationRepository
from app.repositories.user_repository import UserRepository
from app.schemas.booking_schema import CaptainLocationPingRequest
from app.schemas.staff_kyc_schema import KycReviewRequest, KycSubmitRequest
from app.services.booking_service import BookingService
from app.services.staff_directory_service import StaffDirectoryService
from app.services.staff_kyc_service import StaffKycService
from app.utils.timezone import from_stored

router = APIRouter(prefix="/staff", tags=["Staff Directory"])


@router.get("/my-kyc", dependencies=[Depends(require_captain)])
async def my_kyc(current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await StaffKycService(db).get_my(current_user.id))


@router.put("/my-kyc", dependencies=[Depends(require_captain)])
async def submit_my_kyc(payload: KycSubmitRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await StaffKycService(db).submit(current_user.id, payload), "Documents submitted for verification")


@router.get("/captains/{captain_id}/kyc", dependencies=[Depends(require_manager_or_admin)])
async def captain_kyc(captain_id: str, request: Request, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """The review view. Aadhaar/PAN numbers are masked to the last 4 for a
    manager (DATA-1) — the uploaded card images, which the manager checks,
    stay viewable; an admin sees the full numbers."""
    from app.core.rate_limit import _client_ip

    return success(await StaffKycService(db).get_for_review(
        captain_id, current_user.role, current_user.service_center_id, current_user.id, _client_ip(request),
    ))


class KycReverifyRequest(BaseModel):
    note: str = Field(min_length=3, max_length=500)


@router.post("/captains/{captain_id}/kyc/request-reverification", dependencies=[Depends(require_manager_or_admin)])
async def request_kyc_reverification(
    captain_id: str,
    payload: KycReverifyRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The only way verified documents are reopened. The verified version
    is kept in history; the captain is asked to resubmit."""
    result = await StaffKycService(db).request_reverification(
        captain_id, payload.note, current_user.id, current_user.role, current_user.service_center_id,
    )
    return success(result, "Re-verification requested")


@router.post("/captains/{captain_id}/kyc/review", dependencies=[Depends(require_manager_or_admin)])
async def review_captain_kyc(
    captain_id: str,
    payload: KycReviewRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await StaffKycService(db).review(captain_id, payload, current_user.id, current_user.role, current_user.service_center_id)
    return success(result, "Review saved")


@router.get("/captains/{captain_id}/locations", dependencies=[Depends(require_manager_or_admin)])
async def captain_location_trail(
    captain_id: str,
    # Parsed by FastAPI — a malformed value is a 422, not a 500 from
    # datetime.fromisoformat.
    since: datetime | None = None,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """GPS breadcrumb trail (last 30 days max — rows TTL out) for the
    manager's map/audit view. `since` is an ISO datetime."""
    captain = await UserRepository(db).find_by_id(captain_id)
    if not captain or captain.get("role") != "captain":
        raise NotFoundException("Captain not found")
    ensure_own_center(current_user.role, current_user.service_center_id, captain.get("service_center_id"))
    rows = await CaptainLocationRepository(db).list_for_captain(captain_id, since)
    return success([
        {
            "latitude": r["latitude"],
            "longitude": r["longitude"],
            "source": r.get("source", "ping"),
            "booking_id": r.get("booking_id"),
            "at": from_stored(r["at"]).isoformat(),
        }
        for r in rows
    ])


@router.post("/captains/location", dependencies=[Depends(require_captain)])
async def ping_captain_location(
    payload: CaptainLocationPingRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Periodic location update sent by a captain's device while they have
    an active job — extends the three discrete GPS captures (heading,
    before/after photos) into continuous tracking FOR THE DURATION OF A
    JOB ONLY, never while off duty (see BookingService.has_active_job) —
    this is a deliberate boundary, not a limitation to work around."""
    booking_service = BookingService(db)
    if not await booking_service.has_active_job(current_user.id):
        raise BadRequestException("Location updates are only accepted while you have an active job.")
    result = await booking_service.record_captain_ping(current_user.id, payload)
    return success(result, "Location updated")


@router.get("/captains/center/{service_center_id}", dependencies=[Depends(require_manager_or_admin)])
async def list_captains_for_center(
    service_center_id: str,
    pagination: PaginationParams = Depends(),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    ensure_own_center(current_user.role, current_user.service_center_id, service_center_id)
    items, total = await StaffDirectoryService(db).list_captains_for_center(service_center_id, pagination.page, pagination.page_size)
    return paginated(items, pagination.page, pagination.page_size, total)


@router.get("/captains/{captain_id}/attendance", dependencies=[Depends(require_manager_or_admin)])
async def captain_attendance(
    captain_id: str,
    pagination: PaginationParams = Depends(),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """A manager's own captain's check-in/check-out history — surfaced in
    the captain detail view alongside performance/bookings/reviews."""
    items, total = await StaffDirectoryService(db).captain_attendance(
        captain_id, current_user.role, current_user.service_center_id, pagination.page, pagination.page_size
    )
    return paginated(items, pagination.page, pagination.page_size, total)


@router.get("/captains/{captain_id}/performance", dependencies=[Depends(require_manager_or_admin)])
async def captain_performance(
    captain_id: str,
    date_from: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    service_center_id: str | None = None,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    # Scope against the CAPTAIN's own center, not the optional filter — the
    # old check only ran when the caller volunteered a center id, so any
    # manager could read any captain's earnings/KPIs by simply omitting it.
    captain = await UserRepository(db).find_by_id(captain_id)
    if not captain or captain.get("role") != "captain":
        raise NotFoundException("Captain not found")
    ensure_own_center(current_user.role, current_user.service_center_id, captain.get("service_center_id"))
    if service_center_id:
        ensure_own_center(current_user.role, current_user.service_center_id, service_center_id)
    return success(await StaffDirectoryService(db).captain_performance(captain_id, date_from, date_to, service_center_id))


@router.get("/my-performance", dependencies=[Depends(require_captain)])
async def my_performance(current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await StaffDirectoryService(db).captain_performance(current_user.id))


@router.get("/captains/center/{service_center_id}/performance", dependencies=[Depends(require_manager_or_admin)])
async def captains_performance_for_center(
    service_center_id: str,
    date_from: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """List-form KPI view — every captain at a center with their performance
    figures side by side, for a manager comparing their team (Section 11's
    filterable KPI matrix)."""
    ensure_own_center(current_user.role, current_user.service_center_id, service_center_id)
    service = StaffDirectoryService(db)
    captains, _ = await service.list_captains_for_center(service_center_id, 1, 200)
    results = []
    for captain in captains:
        perf = await service.captain_performance(captain["id"], date_from, date_to, service_center_id)
        results.append({"captain_id": captain["id"], "full_name": captain.get("full_name", ""), **perf})
    return success(results)


class CaptainUnblockRequest(BaseModel):
    """Which blocks to clear (the ids GET /captains/{id}/blocks listed); none = everything."""
    block_ids: Optional[list[str]] = Field(default=None, max_length=100)
    reason: Optional[str] = Field(default=None, max_length=200)


@router.get("/captains/{captain_id}/blocks", dependencies=[Depends(require_manager_or_admin)])
async def captain_blocks(captain_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Everything holding this captain back (suspended, login locked, arrival
    check locked, flagged jobs) — the manager's own center, any for an admin."""
    from app.services.captain_unblock_service import CaptainUnblockService

    return success(await CaptainUnblockService(db).blocks(captain_id, current_user))


@router.post("/captains/{captain_id}/unblock", dependencies=[Depends(require_manager_or_admin)])
async def unblock_captain(
    captain_id: str, payload: CaptainUnblockRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """One-click Unblock (§7.10): clears the chosen blocks, or all of them.
    Audited; the captain's app is pinged. Idempotent — nothing blocked is a
    calm 200."""
    from app.services.captain_unblock_service import CaptainUnblockService

    result = await CaptainUnblockService(db).unblock(captain_id, payload.block_ids, payload.reason, current_user)
    return success(result, result["message"])


class CaptainStatusRequest(BaseModel):
    status: Literal["active", "suspended"]


@router.post("/captains/{captain_id}/status", dependencies=[Depends(require_manager_or_admin)])
async def set_captain_status(
    captain_id: str,
    payload: CaptainStatusRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Suspend / reactivate one of the manager's OWN captains. The captain
    page's buttons used to call the admin-only /users endpoints, so a
    manager always got 403. Suspending ends every session (token_version
    bump) — the captain must log in again once reactivated. Refused while
    the captain holds live jobs — assigned, on the way or started — or a
    society's captain slot (CAP-05: "assigned" used to slip through and
    leave the job on a captain who could no longer sign in); the shared
    UserService guard names them so the manager reassigns first."""
    from app.services.audit_service import AuditService, field_changes
    from app.services.user_service import UserService

    def _public(doc: dict) -> dict:
        return {
            "id": str(doc["_id"]), "full_name": doc.get("full_name"), "role": doc.get("role"),
            "status": doc.get("status"), "service_center_id": doc.get("service_center_id"),
        }

    users = UserRepository(db)
    captain = await users.find_by_id(captain_id)
    if not captain or captain.get("role") != "captain":
        raise NotFoundException("Captain not found")
    ensure_own_center(current_user.role, current_user.service_center_id, captain.get("service_center_id"))
    if captain.get("status") == payload.status:
        return success(_public(captain), f"{captain.get('full_name') or 'This captain'} is already {payload.status} — nothing changed.")
    if payload.status == "active" and current_user.role != "admin" and captain.get("suspended_by_role") == "admin":
        # An admin's suspension (fraud, moonlighting…) is the admin's to lift.
        raise ForbiddenException("An admin suspended this captain — only an admin can reactivate them.")
    updated = await UserService(db).set_captain_status(captain, payload.status, current_user.role)
    if not updated:
        raise NotFoundException("Captain not found")
    await AuditService(db).log_action(
        current_user.id, current_user.role, "SET_CAPTAIN_STATUS", "users", captain_id,
        {"status": payload.status, "changes": field_changes(captain, updated, ["status"])},
    )
    who = captain.get("full_name") or "The captain"
    message = (
        f"{who} suspended — signed out everywhere and can't log in until reactivated."
        if payload.status == "suspended" else f"{who} reactivated — they can log in again."
    )
    return success(_public(updated), message)
