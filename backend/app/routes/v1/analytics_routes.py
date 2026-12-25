import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, Path, Query
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, Field

from app.core.authz import ensure_own_center, manager_center_or_raise
from app.core.dependencies import CurrentUser, get_current_user, get_db, require_manager_or_admin
from app.core.exceptions import ForbiddenException
from app.core.permissions import allow_section
from app.core.responses import success
from app.services import report_cache
from app.services.analytics_service import AnalyticsService
from app.services.center_selection import is_restricted, resolve_selection, scope_ids


def _company_wide_only(user: CurrentUser) -> None:
    """A report with no center dimension (site visitors…) covers every center: a supervisor limited to some centers may not read it."""
    if is_restricted(user):
        raise ForbiddenException("This report covers every service center. Ask an admin.")

router = APIRouter(prefix="/analytics", tags=["Analytics"])


class SiteVisitRequest(BaseModel):
    device_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")


@router.post("/visit")
async def record_site_visit(payload: SiteVisitRequest, db: AsyncIOMotorDatabase = Depends(get_db)):
    """Public beacon: counts this device once per IST day (rate-limited)."""
    from app.services.site_visit_service import SiteVisitService

    return success({"counted": await SiteVisitService(db).record(payload.device_id)})


@router.get("/visitors")
async def site_visitors(
    period: str | None = None, start: str | None = None, end: str | None = None,
    current_user: CurrentUser = Depends(allow_section("reports", "view")), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Website visitors for the same periods as /kpis/* — unique
    device-days in range, today's devices, previous period, daily series."""
    from app.services.kpi_service import resolve_period
    from app.services.site_visit_service import SiteVisitService

    _company_wide_only(current_user)
    s, e, ps, pe = resolve_period(period, start, end)
    return success(await SiteVisitService(db).stats(s, e, ps, pe))


@router.get("/manager-summary/{service_center_id}", dependencies=[Depends(require_manager_or_admin)])
async def manager_summary(
    service_center_id: str,
    period: Literal["today", "yesterday", "7d", "30d", "this_month", "last_month", "this_year"] | None = None,
    start: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Section 20 — a manager's own-center daily KPI view. With a period (or start+end) the Service Quality numbers (rating,
    on-time, travel / service minutes) are for THAT period; without one they stay all-time, as before."""
    ensure_own_center(current_user.role, current_user.service_center_id, service_center_id)
    if period or (start and end):
        from app.services.kpi_service import resolve_period

        s, e, _ps, _pe = resolve_period(period, start, end)
        base, quality = await asyncio.gather(
            report_cache.cached(("analytics", "manager-summary", service_center_id), _REPORT_TTL, lambda: AnalyticsService(db).manager_summary(service_center_id)),
            report_cache.cached(("analytics", "manager-quality", service_center_id, s, e), _REPORT_TTL, lambda: KpiService(db).center_quality(s, e, service_center_id)),
        )
        return success({**base, **quality, "quality_period": {"start": s.isoformat(), "end": e.isoformat()}})
    # Its quality strip aggregates the center's whole completed history —
    # a minute of staleness (the dashboard polls every minute anyway) keeps
    # that off the primary on every mount and live refresh.
    return success(await report_cache.cached(
        ("analytics", "manager-summary", service_center_id), _REPORT_TTL,
        lambda: AnalyticsService(db).manager_summary(service_center_id),
    ))


@router.get("/manager-dashboard/{service_center_id}", dependencies=[Depends(require_manager_or_admin)])
async def manager_dashboard(
    service_center_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    period: Literal["today", "yesterday", "7d", "30d", "this_month", "last_month", "this_year"] | None = None,
    start: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The manager's single home screen: period sales (same numbers as
    manager-overview), washes per service and per car type, plans sold,
    today's slot load, captain availability and the open alarms — ONE
    center, enforced here (a manager can only ever pass their own)."""
    from app.services.kpi_service import resolve_period
    from app.services.manager_dashboard_service import ManagerDashboardService

    ensure_own_center(current_user.role, current_user.service_center_id, service_center_id)
    s, e, ps, pe = resolve_period(period, start, end)
    # ~20-30 aggregates per load: shared single-flight cache like the sibling manager-summary route
    # (the center is authorised above, so the entry can never leak to another center).
    return success(await report_cache.cached(
        ("analytics", "manager-dashboard", service_center_id, str(s), str(e), str(ps), str(pe)), _REPORT_TTL,
        lambda: ManagerDashboardService(db).dashboard(service_center_id, s, e, ps, pe),
    ))


_DAY = r"^\d{4}-\d{2}-\d{2}$"


@router.get("/discounts")
async def discounts_given(
    date_from: str | None = Query(None, alias="from", pattern=_DAY),
    date_to: str | None = Query(None, alias="to", pattern=_DAY),
    service_center_id: str | None = Query(None, pattern=r"^[0-9a-fA-F]{24}$"),
    staff_id: str | None = Query(None, pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(allow_section("reports", "view")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Discounts Given — plan discounts (the city's automatic tier + staff's
    extra) and booking discounts, per period / center / staff member. List
    price vs discount vs net; revenue elsewhere already counts the net."""
    from app.services.discount_report_service import report_for_days

    # A restricted supervisor reads their own centers only: one center must be named (the report takes one at a time).
    chosen = await resolve_selection(db, current_user, service_center_id, None, allow_multi=False)
    return success(await report_for_days(db, date_from, date_to, service_center_id=chosen[0] if chosen else service_center_id, staff_id=staff_id))


@router.get("/center-discounts/{service_center_id}", dependencies=[Depends(require_manager_or_admin)])
async def center_discounts_given(
    service_center_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    date_from: str | None = Query(None, alias="from", pattern=_DAY),
    date_to: str | None = Query(None, alias="to", pattern=_DAY),
    staff_id: str | None = Query(None, pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The manager's own center's Discounts Given (a manager can only ever
    pass their own center; an admin may open any)."""
    from app.services.discount_report_service import report_for_days

    ensure_own_center(current_user.role, current_user.service_center_id, service_center_id)
    return success(await report_for_days(db, date_from, date_to, service_center_id=service_center_id, staff_id=staff_id))


# Admin report endpoints below are served from a short per-instance cache
# (report_cache): a minute of staleness on an all-time/period aggregate is
# fine; recomputing it for every open tab on every instance is not.
_REPORT_TTL = 60


@router.get("/service-centers")
async def service_center_summaries(current_user: CurrentUser = Depends(allow_section("reports", "view")), db: AsyncIOMotorDatabase = Depends(get_db)):
    """The admin bookings drill-down's entry point (Section 10) — one row
    per center, not every booking loaded up front. A restricted supervisor gets only their own centers' rows."""
    rows = await report_cache.cached(("analytics", "centers"), 30, AnalyticsService(db).service_center_summaries)
    scope = scope_ids(current_user)
    return success(rows if scope is None else [r for r in rows if r.get("service_center_id") in scope])


@router.get("/vehicle-types", dependencies=[Depends(require_manager_or_admin)])
async def vehicle_type_breakdown(
    service_center_id: str | None = None, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)
):
    """Section 16 — per vehicle type KPI breakdown, the drill-down a click
    on a vehicle type (in its catalog page or a KPI card) opens. Admin sees
    platform-wide by default, optionally filtered to one center; a manager
    is always scoped to their own center regardless of what's passed."""
    center_id = manager_center_or_raise(current_user.role, current_user.service_center_id) or (
        service_center_id if current_user.role == "admin" else None)
    return success(await report_cache.cached(
        ("analytics", "vehicle_types", center_id), _REPORT_TTL, lambda: AnalyticsService(db).vehicle_type_breakdown(center_id)))


@router.get("/services", dependencies=[Depends(require_manager_or_admin)])
async def service_breakdown(
    service_center_id: str | None = None, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)
):
    """Section 17 — per service KPI breakdown, same scoping rule as above."""
    center_id = manager_center_or_raise(current_user.role, current_user.service_center_id) or (
        service_center_id if current_user.role == "admin" else None)
    return success(await report_cache.cached(
        ("analytics", "services", center_id), _REPORT_TTL, lambda: AnalyticsService(db).service_breakdown(center_id)))


# --------------------------------------------------------------------------
# Management KPI engine (admin dashboard analytics tabs). One generic route
# per section keeps the surface small; every section takes the same period
# arguments and computes its own previous-period comparison.
# --------------------------------------------------------------------------
from app.services.kpi_service import KpiService, resolve_period  # noqa: E402

# (`financial` and `marketing` were removed 12-22: their "net profit" came from two typed-in assumptions, not from the books.
#  Profit is computed from real captain pay and center costs — see the center profit ledger.)
_KPI_SECTIONS = ("overview", "business", "customers", "captains", "operations", "areas")


_OBJECT_ID = r"^[0-9a-fA-F]{24}$"


@router.get("/kpis-explorer")
async def kpi_explorer(
    period: Literal["today", "yesterday", "7d", "30d", "this_month", "last_month", "this_year"] | None = None,
    start: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    service_center_id: str | None = Query(None, pattern=_OBJECT_ID),
    service_id: str | None = Query(None, pattern=_OBJECT_ID),
    vehicle_type: str | None = Query(None, pattern=_OBJECT_ID),
    source: str | None = Query(None, pattern=r"^[a-z_]{2,20}$"),
    granularity: Literal["auto", "day", "week", "month"] = "auto",
    current_user: CurrentUser = Depends(allow_section("reports", "view")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The admin dashboard's interactive charts — one filtered slice,
    bucketed over time and broken down by service / car type / center /
    channel / plan. See KpiService.explorer for the definitions (the same
    ones every KPI section uses)."""
    s, e, ps, pe = resolve_period(period, start, end)
    chosen = await resolve_selection(db, current_user, service_center_id, None, allow_multi=False)
    service_center_id = chosen[0] if chosen else service_center_id
    key = ("kpi", "explorer", s, e, service_center_id, service_id, vehicle_type, source, granularity)
    return success(await report_cache.cached(key, _REPORT_TTL, lambda: KpiService(db).explorer(
        s, e, ps, pe, service_center_id=service_center_id, service_id=service_id,
        vehicle_type=vehicle_type, source=source, granularity=None if granularity == "auto" else granularity,
    )))


@router.get("/kpis/{section}")
async def kpi_section(
    section: str,
    period: str | None = None,
    start: str | None = None,
    end: str | None = None,
    center_id: str | None = Query(None, pattern=_OBJECT_ID),
    city: str | None = Query(None, max_length=60),
    current_user: CurrentUser = Depends(allow_section("reports", "view")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """One KPI section for the company, one center (`center_id`) or one city (`city`: all its centers). A supervisor limited
    to some centers always gets only those — never the company."""
    from app.core.exceptions import BadRequestException

    if section not in _KPI_SECTIONS:
        raise BadRequestException(f"Unknown KPI section '{section}'")
    s, e, ps, pe = resolve_period(period, start, end)
    center_ids = await resolve_selection(db, current_user, center_id, city)
    key = ("kpi", section, s, e, None if center_ids is None else tuple(sorted(center_ids)))
    return success(await report_cache.cached(
        key, _REPORT_TTL, lambda: getattr(KpiService(db), section)(s, e, ps, pe, center_ids=center_ids)))


def _profit_days(period: str | None, start: str | None, end: str | None) -> tuple[str, str]:
    """The inclusive IST days of a KPI period — the same `resolve_period` every KPI uses (default: this month)."""
    from datetime import timedelta

    s, e, _ps, _pe = resolve_period(period or ("this_month" if not (start and end) else None), start, end)
    return s.date().isoformat(), (e - timedelta(days=1)).date().isoformat()


@router.get("/center-profit")
async def center_profit_report(
    period: str | None = None,
    start: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    center_id: str | None = Query(None, pattern=_OBJECT_ID),
    city: str | None = Query(None, max_length=60),
    current_user: CurrentUser = Depends(allow_section("reports", "view")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Profit per service center (accrual, by completed day) with the bridge Earned + Plan Wash Revenue − Captain Pay − Franchise
    Share − Center Costs − Refunds = Profit. Admin, or a supervisor limited to their own centers; a manager never sees profit
    (the route is closed to the manager role). Definitions: `app.services.center_profit`."""
    from app.services.center_profit import center_profit

    lo, hi = _profit_days(period, start, end)
    center_ids = await resolve_selection(db, current_user, center_id, city)
    return success(await center_profit(db, lo, hi, center_ids))


@router.get("/center-profit/lines/{line}")
async def center_profit_line(
    line: Literal["earned", "plan_wash_revenue", "captain_pay", "franchise_share", "center_costs", "refunds", "refunds_cash"],
    period: str | None = None,
    start: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    center_id: str | None = Query(None, pattern=_OBJECT_ID),
    city: str | None = Query(None, max_length=60),
    current_user: CurrentUser = Depends(allow_section("reports", "view")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The records behind one line of the profit bridge (up to 200, biggest first), for the dashboard drill."""
    from app.services.center_profit import drill

    lo, hi = _profit_days(period, start, end)
    center_ids = await resolve_selection(db, current_user, center_id, city)
    return success({"line": line, "period": {"from": lo, "to": hi}, "rows": await drill(db, line, lo, hi, center_ids)})


@router.get("/business-settings", dependencies=[Depends(allow_section("reports", "view"))])
async def get_business_settings(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await KpiService(db).get_settings())


@router.put("/business-settings", dependencies=[Depends(allow_section("reports", "edit"))])
async def update_business_settings(
    payload: dict,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    from app.services.audit_service import AuditService

    _company_wide_only(current_user)  # targets and cost inputs apply to every center
    updated = await KpiService(db).update_settings(payload)
    report_cache.invalidate("kpi")  # cost/target inputs feed the financial & overview sections
    await AuditService(db).log_action(
        current_user.id, current_user.role, "UPDATE_BUSINESS_SETTINGS", "analytics", "singleton",
        {"fields": sorted(payload.keys())},
    )
    return success(updated, message="Business settings updated")
