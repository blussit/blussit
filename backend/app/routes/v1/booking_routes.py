from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, Path, Query, Request
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, Field

from app.core.idempotency import run_idempotent
from app.core.responses import success
from app.models.enums import BookingStatus

from app.controllers.booking_controller import BookingController
from app.core.permissions import allow_section, allowed_center_ids, ensure_center_in_scope
from app.core.dependencies import (
    CurrentUser,
    PaginationParams,
    get_current_user,
    get_db,
    get_optional_user,
    require_admin,
    require_captain,
    require_customer,
    require_manager_or_admin,
    require_staff,
)
from app.services.auth_service import AuthService
from app.schemas.booking_adjust_schema import BookingDiscountRequest, CaptainDiscountRequest, RefundDueResolveRequest
from app.schemas.booking_schema import (
    AddServicesRequest,
    BookingEditRequest,
    BookingGroupCreateRequest,
    BookingAssignCaptainRequest,
    BookingCancelRequest,
    BookingCreateRequest,
    BookingPhoneOtpRequest,
    BookingQuoteRequest,
    ManagerQuickBookingRequest,
    BookingRescheduleRequest,
    BookingTipRequest,
    BookingUpdateDetailsRequest,
    CaptainCancelRequest,
    CompleteForCaptainRequest,
    StaffPaymentRequest,
    GeoApprovalRequest,
    GeoOverrideRequest,
    HeadingRequest,
    LocationWarningIgnoreRequest,
    ManagerBookingCreateRequest,
    ManagerLogBookingRequest,
    ManagerMarkDoneRequest,
    ManagerStepRequest,
    PhotoCaptureRequest,
    PriorityUpdateRequest,
    QuickBookingRequest,
    ReassignCaptainRequest,
    ReportRiskRequest,
    ResolveIssueRequest,
    VerifyVehicleRequest,
)

def _completed_payment_due(filters: dict) -> None:
    """Quick filter "Completed, Payment Due": status completed AND still owing (the same DUE expression KPI, Collections and
    the reconciliation use — one definition of 'due')."""
    from app.services import report_buckets

    filters["status"] = "completed"
    filters["$expr"] = {"$gt": [report_buckets.DUE, 0.005]}


router = APIRouter(prefix="/bookings", tags=["Bookings"])

# The customer-charges API (/charges) lives in its own module; main.py
# registers it from here, next to the bookings router.
from app.routes.v1.charge_routes import router as charge_router  # noqa: E402,F401


def _apply_period_filters(filters: dict, period: Optional[str], start: Optional[str], end: Optional[str], date_field: str) -> None:
    """Mutates `filters` in place — the SAME period the admin/manager KPI
    dashboards use (see KpiService.resolve_period), so a dashboard tile's
    drill-down list and the tile's own number always agree.
    `date_field="completed"` matches revenue/completed-washes tiles
    (closed_at, falling back to created_at — mirrors
    KpiService._completed_in); the default "created" matches
    bookings/cancelled tiles. Shared by list_all (admin) and
    list_for_center (manager, scoped)."""
    if not (period or (start and end)):
        return
    from app.services.kpi_service import resolve_period

    s, e, _ps, _pe = resolve_period(period, start, end)
    if date_field == "completed":
        filters["status"] = "completed"
        filters["$or"] = [
            {"closed_at": {"$gte": s, "$lt": e}},
            {"closed_at": {"$in": [None]}, "created_at": {"$gte": s, "$lt": e}},
        ]
    else:
        filters["created_at"] = {"$gte": s, "$lt": e}


@router.post("", dependencies=[Depends(require_customer)])
async def create_booking(request: Request, payload: BookingCreateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await run_idempotent(
        db, header_key=request.headers.get("idempotency-key"), scope=current_user.id, route="bookings.create",
        body=payload.model_dump(mode="json"), fn=lambda: BookingController(db).create(current_user, payload),
    )


@router.post("/verify-phone/request")
async def request_booking_phone_otp(payload: BookingPhoneOtpRequest, db: AsyncIOMotorDatabase = Depends(get_db)):
    from app.controllers.auth_controller import AuthController

    channel = await AuthService(db).request_phone_otp(payload.phone, channel=payload.channel)
    return success(AuthController._sent(channel), "Verification code sent")


@router.post("/quick")
async def quick_create_booking(
    request: Request,
    payload: QuickBookingRequest,
    current_user: CurrentUser | None = Depends(get_optional_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Public: name + phone + what/where/when. Anonymous callers must carry
    phone_otp or phone_access_token (same proofs as OTP login); signed-in
    customers are already verified. Rate-limited (core/rate_limit.py)."""
    # Anonymous callers are scoped by the phone in the body (it is part of the fingerprint too), so a
    # double-tap on "Confirm Booking" returns the first booking instead of a second customer/booking.
    return await run_idempotent(
        db, header_key=request.headers.get("idempotency-key"), scope=current_user.id if current_user else "anon", route="bookings.quick",
        body=payload.model_dump(mode="json"), fn=lambda: BookingController(db).quick_create(current_user, payload),
    )


@router.post("/quote")
async def quote_booking(
    payload: BookingQuoteRequest,
    current_user: CurrentUser | None = Depends(get_optional_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """What a booking would cost — computed by the same code that prices
    the booking (BookingService.quote_visit). Every booking screen and the
    WhatsApp bot show this rather than doing their own maths."""
    return await BookingController(db).quote(current_user, payload)


@router.post("/manager-quick", dependencies=[Depends(require_manager_or_admin)])
async def manager_quick_create_booking(
    payload: ManagerQuickBookingRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)
):
    return await BookingController(db).manager_quick_create(current_user, payload)


@router.post("/manager-log-completed", dependencies=[Depends(require_manager_or_admin)])
async def manager_log_completed_booking(
    payload: ManagerLogBookingRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)
):
    """A walk-in / phone-in job the manager did himself, saved as done — or,
    for an admin, logged on behalf of any service center."""
    return await BookingController(db).manager_log_completed(current_user, payload)


@router.post("/manager-create", dependencies=[Depends(require_manager_or_admin)])
async def manager_create_booking(
    request: Request, payload: ManagerBookingCreateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)
):
    """Manager/admin books on behalf of a customer (new or existing) —
    reuses the exact same pricing/fraud/scheduling logic as self-service
    booking, see BookingService.create_booking_for_customer."""
    return await run_idempotent(
        db, header_key=request.headers.get("idempotency-key"), scope=current_user.id, route="bookings.manager_create",
        body=payload.model_dump(mode="json"), fn=lambda: BookingController(db).manager_create(current_user, payload),
    )


@router.get("/my")
async def list_my_bookings(status: Optional[str] = None, pagination: PaginationParams = Depends(), current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await BookingController(db).list_my_bookings(current_user, status, pagination)


@router.get("/my-jobs", dependencies=[Depends(require_captain)])
async def list_my_jobs(
    status: Optional[str] = None,
    scope: Optional[Literal["active", "history", "all"]] = None,
    pagination: PaginationParams = Depends(),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """scope=active: jobs still to do, soonest first. scope=history:
    completed/cancelled, newest first. See BookingRepository.list_for_captain."""
    return await BookingController(db).list_my_jobs(current_user, status, pagination, scope)


@router.get("/center/{service_center_id}", dependencies=[Depends(require_manager_or_admin)])
async def list_for_center(
    service_center_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    # Typed at the door: an unknown status / sort / date used to be passed
    # straight into the query (silently empty lists) or a strptime (500).
    status: Optional[BookingStatus] = None,
    period: Optional[Literal["today", "yesterday", "7d", "30d", "this_month", "last_month", "this_year"]] = None,
    start: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_field: Literal["created", "completed"] = "created",
    # Unknown scopes answer 400 from center_queue_filters (existing contract).
    scope: Optional[str] = Query(None, max_length=30),
    date_from: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    q: Optional[str] = Query(None, max_length=100),
    sort: Optional[Literal["scheduled_asc", "scheduled_desc", "created_desc"]] = None,
    service_id: Optional[str] = Query(None, pattern=r"^[0-9a-fA-F]{24}$"),
    needs_money_review: bool = False,
    payment_due: bool = False,
    pagination: PaginationParams = Depends(),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """`period`/`start`/`end`/`date_field` — same meaning as GET /bookings
    (admin, see its own docstring) — lets a manager's own KPI drill-down
    reuse the exact same RevenueDrillModal component the admin dashboard
    uses, scoped to their center.

    The queue filters, all server-side so a busy center never loses a job
    past the first page: `scope` = needs_captain | open_issues | location_warnings | attention
    (both) | active (not yet finished) | late_starts; `date_from`/`date_to`
    (YYYY-MM-DD, scheduled day, inclusive); `q` = booking number, phone or
    customer name; `service_id` = only bookings with that wash; `sort` =
    scheduled_asc | scheduled_desc | created_desc (default)."""
    from app.core.exceptions import BadRequestException
    from app.services.booking_service import center_queue_filters

    filters: dict = {}
    if status:
        filters["status"] = status.value
    if service_id:
        filters["service_ids"] = service_id  # the queue's "Wash Type" filter
    if needs_money_review:  # the bookings the admin's money review marked (a cache; see money_review_service)
        filters["money_review.status"] = {"$in": ["fix", "decide"]}
    if payment_due:  # "Completed, Payment Due": done washes that still owe money (the DUE bucket every report uses)
        _completed_payment_due(filters)
    _apply_period_filters(filters, period, start, end, date_field)
    try:
        queue = await center_queue_filters(db, scope=scope, date_from=date_from, date_to=date_to, search=q)
    except ValueError as exc:
        raise BadRequestException(str(exc))
    return await BookingController(db).list_for_center(current_user, service_center_id, filters, pagination, queue=queue, sort=sort)


@router.get("/center/{service_center_id}/subscribers", dependencies=[Depends(require_manager_or_admin)])
async def list_subscribers_for_center(
    service_center_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)
):
    """Who at this store has an active plan and has actually used it — the
    manager-facing view behind 'who purchased which plan from my store'."""
    return await BookingController(db).list_subscribers_for_center(current_user, service_center_id)


@router.get("", dependencies=[Depends(allow_section("bookings", "view"))])
async def list_all(
    status: Optional[str] = None,
    service_center_id: Optional[str] = None,
    service_id: Optional[str] = Query(None, pattern=r"^[0-9a-fA-F]{24}$"),
    vehicle_type: Optional[str] = Query(None, pattern=r"^[0-9a-fA-F]{24}$"),
    source: Optional[str] = Query(None, pattern=r"^[a-z_]{2,20}$"),
    needs_money_review: bool = False,
    payment_due: bool = False,
    period: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    date_field: str = "created",
    pagination: PaginationParams = Depends(),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """`period`/`start`/`end` are the SAME period the admin KPI dashboard
    uses (see KpiService.resolve_period) — a dashboard tile's drill-down
    list is built from this exact filter, so the count on the tile and the
    number of rows in the list always agree. `date_field="completed"`
    matches revenue/completed-washes tiles (closed_at, falling back to
    created_at — mirrors KpiService._completed_in); the default "created"
    matches bookings/cancelled tiles."""
    filters: dict = {}
    if status:
        filters["status"] = status
    allowed = allowed_center_ids(current_user)
    if service_center_id:
        if allowed is not None and service_center_id not in allowed:
            filters["service_center_id"] = "__none__"  # outside scope — matches nothing, never leaks
        else:
            filters["service_center_id"] = service_center_id
    elif allowed is not None:
        filters["service_center_id"] = {"$in": allowed}
    # The KPI explorer's chart drill-downs (KpiService.explorer): the same
    # service / car-type / channel slice the clicked bar was built from.
    if service_id:
        filters["service_ids"] = service_id
    if vehicle_type:
        filters["vehicle_type"] = vehicle_type
    if source:
        filters["source"] = source
    if needs_money_review:  # Money Review (stage 3): the bookings the admin's review scan marked — a cache, scoped like every other filter here
        filters["money_review.status"] = {"$in": ["fix", "decide"]}
    if payment_due:
        _completed_payment_due(filters)
    _apply_period_filters(filters, period, start, end, date_field)
    return await BookingController(db).list_all(filters, pagination)


@router.post("/admin/reconcile-slot-counters", dependencies=[Depends(allow_section("bookings", "edit"))])
async def reconcile_slot_counters(
    repair: bool = False, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)
):
    """Admin: recount seat ownership against every slot/day counter for
    today and later (BookingService.reconcile_slot_counters). Reports drift
    only, unless `repair=true` is sent explicitly — then each drifted
    counter is rewritten from a transactional recount, logged and audited."""
    return await BookingController(db).reconcile_slot_counters(current_user, repair)


@router.get("/recycle-bin", dependencies=[Depends(allow_section("bookings", "view"))])
async def list_recycle_bin(pagination: PaginationParams = Depends(), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Soft-deleted bookings, most-recently-deleted first, each with
    days_remaining until the 30-day auto-purge sweep removes it for good."""
    return await BookingController(db).list_recycle_bin(pagination)


async def _booking_center_or_404(db: AsyncIOMotorDatabase, booking_id: str):
    from bson import ObjectId

    from app.core.exceptions import NotFoundException

    booking = await db.bookings.find_one({"_id": ObjectId(booking_id)}, {"service_center_id": 1}) if ObjectId.is_valid(booking_id) else None
    if not booking:
        raise NotFoundException("Booking not found")
    return booking.get("service_center_id")


@router.post("/{booking_id}/delete", dependencies=[Depends(allow_section("bookings", "edit"))])
async def soft_delete_booking(booking_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Moves this booking (and every other live car on its visit) to the
    recycle bin — reversible for 30 days. Never blocked by attached
    captain-wallet money / a paid online payment / a complaint; see
    BookingService.soft_delete_booking for why."""
    ensure_center_in_scope(current_user, await _booking_center_or_404(db, booking_id))
    return await BookingController(db).soft_delete(current_user, booking_id)


@router.post("/{booking_id}/restore", dependencies=[Depends(allow_section("bookings", "edit"))])
async def restore_booking(booking_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    ensure_center_in_scope(current_user, await _booking_center_or_404(db, booking_id))
    return await BookingController(db).restore(current_user, booking_id)


@router.delete("/{booking_id}/permanent", dependencies=[Depends(require_admin)])
async def permanently_delete_booking(
    booking_id: str, force: bool = False, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)
):
    """Irreversible. Only reachable on a booking already in the recycle
    bin. Refuses (400) unless force=true when captain-wallet money, a paid
    online payment, or a complaint is attached."""
    return await BookingController(db).permanently_delete(current_user, booking_id, force)


@router.get("/{booking_id}")
async def get_booking(booking_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await BookingController(db).get(current_user, booking_id)


@router.get("/{booking_id}/cancellation-charge-preview")
async def cancellation_charge_preview(
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    whole_visit: bool = False,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """What cancelling this booking now would add to the customer's next
    booking (the late-cancellation charge). `whole_visit=true` previews the
    visit cancel (POST /bookings/group/{id}/cancel). The customer sees
    their own booking; a manager their center's; an admin any."""
    return await BookingController(db).cancellation_charge_preview(current_user, booking_id, whole_visit)


@router.post("/{booking_id}/unlock-arrival-code", dependencies=[Depends(require_manager_or_admin)])
async def unlock_arrival_code(
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Too many wrong arrival codes locked this visit's check — the manager
    (own center) or admin resets it."""
    return await BookingController(db).unlock_arrival_code(current_user, booking_id)


@router.post("/{booking_id}/mark-arrived", dependencies=[Depends(require_manager_or_admin)])
async def mark_arrived(
    payload: ManagerStepRequest,
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Mark Arrived: the captain is at the door but stuck on the arrival
    check — the manager (own center) or admin confirms it for him (reason
    required). He continues with the photos from his app."""
    return await BookingController(db).manager_mark_arrived(current_user, booking_id, payload)


@router.post("/{booking_id}/complete-for-captain", dependencies=[Depends(require_manager_or_admin)])
async def complete_for_captain(
    payload: CompleteForCaptainRequest,
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Complete For Captain: a captain on the way / working who can't finish
    in his app. Completes it crediting HIM (same money path as his after
    photo); reason required; says how any amount due was collected."""
    return await BookingController(db).complete_for_captain(current_user, booking_id, payload)


@router.post("/{booking_id}/staff-payment", dependencies=[Depends(require_manager_or_admin)])
async def record_staff_payment(
    payload: StaffPaymentRequest,
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Record Payment: money received on a COMPLETED booking that still shows Payment Due (the captain forgot to record it). The
    manager (own center) or an admin; whole rupees, never more than is due; one transaction through the one payment writer."""
    return await BookingController(db).record_staff_payment(current_user, booking_id, payload)


@router.post("/{booking_id}/location-warning/ignore", dependencies=[Depends(require_manager_or_admin)])
async def ignore_location_warning(
    payload: LocationWarningIgnoreRequest = Body(default_factory=LocationWarningIgnoreRequest),
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Ignore: the manager (own center) or admin has seen the red location
    warning and turns it back to normal. Idempotent; audit-logged."""
    return await BookingController(db).ignore_location_warning(current_user, booking_id, payload)


@router.post("/{booking_id}/assign-captain", dependencies=[Depends(require_manager_or_admin)])
async def assign_captain(booking_id: str, payload: BookingAssignCaptainRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await BookingController(db).assign_captain(current_user, booking_id, payload)


@router.post("/{booking_id}/mark-done", dependencies=[Depends(require_manager_or_admin)])
async def mark_booking_done(booking_id: str, payload: ManagerMarkDoneRequest = Body(default_factory=ManagerMarkDoneRequest), current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """The manager did this booking himself — closes it without the captain workflow."""
    return await BookingController(db).manager_mark_done(current_user, booking_id, payload)


@router.post("/{booking_id}/reassign-captain", dependencies=[Depends(require_manager_or_admin)])
async def reassign_captain(booking_id: str, payload: ReassignCaptainRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await BookingController(db).reassign_captain(current_user, booking_id, payload)


@router.post("/{booking_id}/self-assign", dependencies=[Depends(require_manager_or_admin)])
async def self_assign_booking(booking_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """The manager delivering a booking personally — see BookingService.self_assign."""
    return await BookingController(db).self_assign(current_user, booking_id)


@router.post("/{booking_id}/captain-cancel", dependencies=[Depends(require_captain)])
async def captain_cancel(booking_id: str, payload: CaptainCancelRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await BookingController(db).captain_cancel(current_user, booking_id, payload)


@router.post("/{booking_id}/heading", dependencies=[Depends(require_captain)])
async def start_heading(booking_id: str, payload: HeadingRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await BookingController(db).start_heading(current_user, booking_id, payload)


@router.post("/{booking_id}/verify-vehicle", dependencies=[Depends(require_captain)])
async def verify_vehicle(booking_id: str, payload: VerifyVehicleRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await BookingController(db).verify_vehicle(current_user, booking_id, payload)


@router.post("/{booking_id}/geo-approval-request", dependencies=[Depends(require_captain)])
async def geo_approval_request(booking_id: str, payload: GeoApprovalRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Captain: 'Ask Manager To Approve' after the location check refused a step."""
    return await BookingController(db).geo_request_approval(current_user, booking_id, payload)


@router.post("/{booking_id}/geo-override", dependencies=[Depends(require_manager_or_admin)])
async def geo_override(booking_id: str, payload: GeoOverrideRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Manager (own center) / admin: approve or decline ONE step of ONE job."""
    return await BookingController(db).geo_override(current_user, booking_id, payload)


@router.get("/{booking_id}/geo-status")
async def geo_status(booking_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """The job's location verdict: per-step checks, suspect reasons, approvals."""
    return await BookingController(db).geo_status(current_user, booking_id)


@router.get("/{booking_id}/eligible-captains", dependencies=[Depends(require_manager_or_admin)])
async def eligible_captains(
    booking_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)
):
    """For the assign/reassign-captain picker — every captain at this
    booking's service center with whether they can actually take it and why
    not if they can't (schedule conflict, wallet balance), so the manager
    sees availability before assigning instead of only finding out via a
    failed submit."""
    return await BookingController(db).eligible_captains(current_user, db, booking_id)


@router.post("/{booking_id}/report-risk", dependencies=[Depends(require_captain)])
async def report_risk(booking_id: str, payload: ReportRiskRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Captain self-reports they may run late for this (still-assigned,
    not-yet-started) booking because their current job is running long."""
    return await BookingController(db).report_risk(current_user, booking_id, payload)


@router.post("/{booking_id}/resolve-issue", dependencies=[Depends(require_manager_or_admin)])
async def resolve_issue(booking_id: str, payload: ResolveIssueRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Clears a flagged issue (captain not reached, captain delay, etc.) without
    necessarily reassigning/rescheduling — e.g. the manager called the captain
    and confirmed things are fine."""
    return await BookingController(db).resolve_issue(current_user, booking_id, payload)


@router.patch("/{booking_id}/priority")
async def update_priority(
    booking_id: str, payload: PriorityUpdateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)
):
    """Manager/admin can set this on any booking in their own center; a
    captain only on their own assigned booking — enforced in the service
    layer (see BookingService.update_priority), not here, since a customer
    calling this correctly falls through to the same "not your center"
    rejection everyone else's center-scoping already goes through."""
    return await BookingController(db).update_priority(current_user, booking_id, payload)


@router.post("/{booking_id}/before-photo", dependencies=[Depends(require_captain)])
async def capture_before_photo(booking_id: str, payload: PhotoCaptureRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await BookingController(db).capture_before_photo(current_user, booking_id, payload)


@router.post("/{booking_id}/after-photo", dependencies=[Depends(require_captain)])
async def capture_after_photo(booking_id: str, payload: PhotoCaptureRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await BookingController(db).capture_after_photo(current_user, booking_id, payload)


@router.get("/group/{booking_group_id}")
async def get_booking_group(booking_group_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Every vehicle on one visit. A customer sees their own; staff see one
    their center serves."""
    return await BookingController(db).get_group(current_user, booking_group_id)


@router.post("/group/{booking_group_id}/switch-to-cash", dependencies=[Depends(require_customer)])
async def switch_group_to_cash(booking_group_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """One decision for the whole visit — the customer made one booking."""
    return await BookingController(db).switch_group_to_cash(current_user, booking_group_id)


@router.post("/group/{booking_group_id}/cancel")
async def cancel_booking_group(booking_group_id: str, payload: BookingCancelRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Cancelling a visit cancels every vehicle on it."""
    return await BookingController(db).cancel_group(current_user, booking_group_id, payload)


@router.post("/group/{booking_group_id}/assign-captain", dependencies=[Depends(require_manager_or_admin)])
async def assign_captain_to_group(booking_group_id: str, payload: BookingAssignCaptainRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """One captain takes every vehicle on a visit — they're worked back to
    back at one address, so splitting them would send two people to one gate."""
    return await BookingController(db).assign_group(current_user, booking_group_id, payload)


@router.post("/group", dependencies=[Depends(require_customer)])
async def create_booking_group(request: Request, payload: BookingGroupCreateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Several of the caller's own vehicles wash on ONE visit — one
    address, one slot, one captain, one payment. Takes a single slot seat
    however many cars are on it, because it's a single trip."""
    return await run_idempotent(
        db, header_key=request.headers.get("idempotency-key"), scope=current_user.id, route="bookings.group",
        body=payload.model_dump(mode="json"), fn=lambda: BookingController(db).create_group(current_user, payload),
    )


@router.post("/{booking_id}/switch-to-cash", dependencies=[Depends(require_customer)])
async def switch_to_cash(booking_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """"I couldn't finish paying online — let me pay the captain instead."
    Confirms the caller's own still-unpaid booking as a cash booking, so an
    abandoned or failed online payment doesn't cost them the slot."""
    return await BookingController(db).switch_to_cash(current_user, booking_id)


@router.post("/{booking_id}/cancel")
async def cancel_booking(booking_id: str, payload: BookingCancelRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await BookingController(db).cancel(current_user, booking_id, payload)


@router.post("/{booking_id}/reschedule", dependencies=[Depends(get_current_user)])
async def reschedule_booking(booking_id: str, payload: BookingRescheduleRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Customers reschedule their own bookings; managers/admins can also reschedule
    as a remediation path when a captain issue was flagged (see resolve_issue)."""
    return await BookingController(db).reschedule(current_user, booking_id, payload)


@router.patch("/group/{booking_group_id}", dependencies=[Depends(require_customer)])
async def edit_booking_group(
    payload: BookingEditRequest,
    booking_group_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The customer changes their visit (spec 1.3): date/slot, address
    (same service center only), notes, and per car (`cars`: booking_id +
    services / quantities / vehicle_type / vehicle_id). Refused within 1
    hour of the slot or once the captain is on the way. Re-priced; a paid
    visit priced down is credited to the wallet, priced up becomes due.
    `expected_total` → 409 PRICE_CHANGED when the new total is higher."""
    return await BookingController(db).edit(current_user, None, payload, group_id=booking_group_id)


@router.patch("/{booking_id}", dependencies=[Depends(require_customer)])
async def edit_booking(
    payload: BookingEditRequest,
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The customer changes one booking (spec 1.3) — same rules as the
    visit edit; date/slot/address/notes move the whole visit when the
    booking is a car of one, the car fields (top level) change this car."""
    return await BookingController(db).edit(current_user, booking_id, payload)


@router.get("/{booking_id}/addable-services")
async def addable_services(
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The services and add-ons this booking can still take: its city's, at its prices, after the add-on rules."""
    return await BookingController(db).addable_services(current_user, booking_id)


@router.post("/{booking_id}/add-services", dependencies=[Depends(require_staff)])
async def add_services_on_site(
    payload: AddServicesRequest,
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """On-site add-ons (spec 1.4): the assigned captain after verifying his
    arrival (until the visit is fully paid), or the center's manager / an
    admin while the booking isn't cancelled. The added amount becomes due;
    the captain's earning is unchanged."""
    return await BookingController(db).add_services(current_user, booking_id, payload)


@router.post("/{booking_id}/extras", dependencies=[Depends(require_customer)])
async def add_extras(
    payload: AddServicesRequest,
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The customer adds paid add-ons to their own booking — a plan wash
    included (its covered wash stays as it is; the extras are what is due,
    paid online). Same lock as an edit: before the captain heads out and more
    than an hour before the slot. Add-ons only."""
    return await BookingController(db).add_extras(current_user, booking_id, payload)


@router.patch("/{booking_id}/tip", dependencies=[Depends(require_manager_or_admin)])
async def set_booking_tip(
    booking_id: str, payload: BookingTipRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)
):
    """Add or correct the tip on a job the manager did (0 clears it).
    Founder: no cap, it counts in the job's total and the platform's
    revenue (never a captain's pay); who set it and when is on the booking
    (tip_updated_by / tip_updated_at) and in the audit log, before/after."""
    return await BookingController(db).set_tip(current_user, booking_id, payload)


@router.post("/{booking_id}/discount", dependencies=[Depends(require_manager_or_admin)])
async def give_booking_discount(
    payload: BookingDiscountRequest,
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Give, raise, lower or remove a discount on an existing booking
    (founder 2026-10-28). The manager of the booking's center (any state
    before completion) or an admin (any state, completed included). `amount`
    (whole rupees) or `percent` of the bill, a short `reason`, optional
    `scope` ("visit" spreads it over every car of the visit),
    `idempotency_key`, `expected_version` (409 when the booking moved on) and
    `dry_run` (the exact numbers, nothing saved). The total drops, so the
    amount due drops. A discount NEVER credits the customer's wallet (founder
    2026-12-20): money already paid beyond the new total comes off the cash
    the captain holds, else it is flagged `refund_due_amount` for an admin to
    settle by hand. `payback: "wallet"` is refused (400)."""
    return await BookingController(db).give_discount(current_user, booking_id, payload)


@router.post("/{booking_id}/refund-due/resolve", dependencies=[Depends(require_admin)])
async def resolve_booking_refund_due(
    payload: RefundDueResolveRequest,
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Admin: the refund due on this booking (customer paid online above a discounted bill) was settled by hand.
    Clears the flag with a history row + audit entry; no wallet movement."""
    return await BookingController(db).resolve_refund_due(current_user, booking_id, payload)


@router.post("/{booking_id}/captain-discount", dependencies=[Depends(require_captain)])
async def give_captain_discount(
    payload: CaptainDiscountRequest,
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The assigned captain's on-the-spot discount at the final payment step (whole rupees off what the customer still
    owes for the visit, at most `captain_onspot_discount_limit` per visit in total — Admin → Pricing; 0 = off). One
    `idempotency_key` per tap. Same money path as a manager's discount; the manager is told."""
    return await BookingController(db).captain_discount(current_user, booking_id, payload)


@router.get("/{booking_id}/adjustments", dependencies=[Depends(require_manager_or_admin)])
async def booking_adjustments(
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The booking's money-change history (discounts, admin edits) — newest
    first. Staff only; a manager sees his own center's bookings."""
    return await BookingController(db).adjustments(current_user, booking_id)


@router.get("/{booking_id}/money-check")
async def booking_money_check(
    booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Money Check for one booking (the drawer's section): every check D1–D11 / X1–X9 with what the booking says against what
    the other table says, what can be fixed, and the payroll Difference. Reads only. Admin any booking; a manager his own
    center's; a supervisor needs the Bookings or Finance section and his center scope (anything else: 404 / 403)."""
    from app.core.exceptions import ForbiddenException
    from app.services.money_check_service import MoneyCheckService

    perms = current_user.permissions or {}
    if current_user.role == "supervisor":
        if not (perms.get("finance", {}).get("view") or perms.get("bookings", {}).get("view")):
            raise ForbiddenException("You don't have view access to Bookings.")
    elif current_user.role not in ("admin", "manager"):
        raise ForbiddenException("Staff only.")
    actor = {"id": current_user.id, "role": current_user.role, "center": current_user.service_center_id, "center_scope": current_user.center_scope}
    return success(await MoneyCheckService(db).check(booking_id, actor))


@router.patch("/{booking_id}/details", dependencies=[Depends(require_manager_or_admin)])
async def update_booking_details(
    booking_id: str, payload: BookingUpdateDetailsRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)
):
    """Notes / alternate contact only — never price, capacity or
    assignment (see BookingUpdateDetailsRequest's own docstring). Locked
    once the booking is completed or cancelled."""
    return await BookingController(db).update_details(current_user, booking_id, payload)



class SlotHoldRequest(BaseModel):
    """Unauthenticated by design — guests hold a slot while filling the
    wizard. The server validates the center/date/slot against real
    generated slots (see BookingService.hold_slot) precisely because
    nothing about this payload can be trusted."""
    holder_key: str = Field(min_length=8, max_length=64)
    service_center_id: str
    date: str
    slot_key: str = Field(max_length=20)


@router.post("/hold")
async def hold_slot(payload: SlotHoldRequest, request: Request, db=Depends(get_db)):
    # The per-client hold cap keys on the SAME client key as the rate
    # limiter — an IPv6 client is its /64 (audit SLOT-02: one device could
    # pick a fresh address per hold and empty a slot).
    from app.core.rate_limit import _client_key
    from app.services.booking_service import BookingService

    return success(await BookingService(db).hold_slot(
        payload.holder_key, payload.service_center_id, payload.date, payload.slot_key, client_ip=_client_key(request),
    ))


@router.post("/hold/release")
async def release_hold(payload: SlotHoldRequest, db=Depends(get_db)):
    from app.services.booking_service import BookingService

    return success(await BookingService(db).release_hold(payload.holder_key, payload.service_center_id, payload.date, payload.slot_key))


@router.get("/{booking_id}/travel-status")
async def travel_status(booking_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Store->customer + captain->customer distance/ETA — powers the
    customer's "captain is ~N min away" and staff dispatch context."""
    from app.services.booking_service import BookingService

    return success(await BookingService(db).travel_status(booking_id, current_user.id, current_user.role, current_user.service_center_id))
