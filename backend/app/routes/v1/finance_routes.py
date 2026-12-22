"""
Finance ledger — ADMIN ONLY (managers, captains and customers get 403).
Expenses, product sales and other credit/debit entries; separate from
bookings. See FinanceService. Every write is audited (FINANCE_ENTRY_CREATE /
UPDATE / VOID, FINANCE_EXPORT).
"""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, get_db, require_admin
from app.core.exceptions import ForbiddenException
from app.core.permissions import allow_section
from app.services.center_selection import is_restricted, resolve_selection
from app.core.responses import paginated, success
from app.schemas.finance_schema import FinanceEntryCreate, FinanceEntryUpdate, FinanceVoidRequest
from app.services.finance_service import FinanceService

# Kept registered (now with zero routes) in case anything else imports it;
# every route below moved to finance_section_router, which allows a
# "finance" supervisor in too — a router-level blanket dependency can't be
# bypassed per-route (same reasoning as shop_routes.shop_section_router /
# whatsapp_crm_routes.whatsapp_section_router).
router = APIRouter(prefix="/admin/finance", tags=["Finance"], dependencies=[Depends(require_admin)])
finance_section_router = APIRouter(prefix="/admin/finance", tags=["Finance"])

_DAY = r"^\d{4}-\d{2}-\d{2}$"


def _company_wide_only(user: CurrentUser) -> None:
    """Finance figures that have no center dimension (the company summary, manual entries) are not for a supervisor limited to
    some centers — they would read, or change, every center's money. (Center views below stay open to them, scoped.)"""
    if is_restricted(user):
        raise ForbiddenException("This covers every service center. Open a center view, or ask an admin.")


def _filters(
    type: Literal["credit", "debit"] | None = Query(None),
    category: str | None = Query(None, max_length=50),
    date_from: str | None = Query(None, alias="from", pattern=_DAY),
    date_to: str | None = Query(None, alias="to", pattern=_DAY),
    q: str | None = Query(None, max_length=100),
    done_by: str | None = Query(None, max_length=100),
    include_voided: bool = Query(False),
    service_center_id: str | None = Query(None, max_length=40),
    source: str | None = Query(None, max_length=30),
) -> dict:
    return {
        "type": type, "category": category, "date_from": date_from, "date_to": date_to, "q": q, "done_by": done_by,
        "include_voided": include_voided, "service_center_id": service_center_id, "source": source,
    }


async def _ensure_entry_in_scope(db, user: CurrentUser, entry_id: str) -> None:
    """A restricted supervisor changes only entries filed under one of their centers (404 for any other — never confirmed)."""
    if not is_restricted(user):
        return
    from bson import ObjectId

    from app.core.exceptions import NotFoundException

    doc = await db.finance_entries.find_one({"_id": ObjectId(entry_id)}, {"service_center_id": 1}) if ObjectId.is_valid(entry_id) else None
    if not doc or not doc.get("service_center_id") or doc["service_center_id"] == "head_office":
        raise NotFoundException("Not found")
    await resolve_selection(db, user, doc["service_center_id"], None)


async def _scoped_filters(filters: dict, user: CurrentUser, db) -> dict:
    """A restricted supervisor sees manual entries of ONE of their centers (named in the filter); nothing company-wide."""
    if is_restricted(user):
        chosen = await resolve_selection(db, user, filters.get("service_center_id"), None, allow_multi=False)
        filters = {**filters, "service_center_id": chosen[0]}
    return filters


@finance_section_router.get("/entries")
async def list_entries(
    filters: dict = Depends(_filters),
    page: int = Query(1, ge=1, le=10_000),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(allow_section("finance", "view")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    filters = await _scoped_filters(filters, current_user, db)
    items, total = await FinanceService(db).list(page, page_size, **filters)
    return paginated(items, page, page_size, total)


@finance_section_router.get("/discounts")
async def discounts_given(
    date_from: str | None = Query(None, alias="from", pattern=_DAY),
    date_to: str | None = Query(None, alias="to", pattern=_DAY),
    service_center_id: str | None = Query(None, pattern=r"^[0-9a-fA-F]{24}$"),
    staff_id: str | None = Query(None, pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(allow_section("finance", "view")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Discounts Given for the Finance page: plans (city tier + staff extra)
    and booking discounts by period, center and staff. Revenue/finance
    already count what was actually charged — this shows what was waived."""
    from app.services.discount_report_service import report_for_days

    chosen = await resolve_selection(db, current_user, service_center_id, None, allow_multi=False)
    return success(await report_for_days(db, date_from, date_to, service_center_id=chosen[0] if chosen else service_center_id, staff_id=staff_id))


@finance_section_router.get("/entries.csv")
async def export_entries(filters: dict = Depends(_filters), current_user: CurrentUser = Depends(allow_section("finance", "view")), db: AsyncIOMotorDatabase = Depends(get_db)):
    filters = await _scoped_filters(filters, current_user, db)
    body = await FinanceService(db).export_csv(current_user.id, current_user.role, **filters)
    return Response(
        content=body, media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="blussit-finance.csv"', "Cache-Control": "no-store"},
    )


@finance_section_router.post("/entries")
async def create_entry(payload: FinanceEntryCreate, current_user: CurrentUser = Depends(allow_section("finance", "edit")), db: AsyncIOMotorDatabase = Depends(get_db)):
    if is_restricted(current_user):  # only into one of THEIR centers — never "Head Office" or another center
        if payload.service_center_id == "head_office":
            raise ForbiddenException("Head Office entries are for an admin.")
        await resolve_selection(db, current_user, payload.service_center_id, None)
    return success(await FinanceService(db).create(payload, current_user.id, current_user.role), "Entry added")


@finance_section_router.patch("/entries/{entry_id}")
async def update_entry(entry_id: str, payload: FinanceEntryUpdate, current_user: CurrentUser = Depends(allow_section("finance", "edit")), db: AsyncIOMotorDatabase = Depends(get_db)):
    await _ensure_entry_in_scope(db, current_user, entry_id)
    if is_restricted(current_user) and getattr(payload, "service_center_id", None):
        await resolve_selection(db, current_user, payload.service_center_id, None)  # cannot move an entry out of their centers
    return success(await FinanceService(db).update(entry_id, payload, current_user.id, current_user.role), "Entry updated")


@finance_section_router.post("/entries/{entry_id}/void")
async def void_entry(entry_id: str, payload: FinanceVoidRequest, current_user: CurrentUser = Depends(allow_section("finance", "edit")), db: AsyncIOMotorDatabase = Depends(get_db)):
    await _ensure_entry_in_scope(db, current_user, entry_id)
    return success(await FinanceService(db).void(entry_id, payload.reason, current_user.id, current_user.role), "Entry voided")


@finance_section_router.get("/summary")
async def summary(
    date_from: str | None = Query(None, alias="from", pattern=_DAY),
    date_to: str | None = Query(None, alias="to", pattern=_DAY),
    current_user: CurrentUser = Depends(allow_section("finance", "view")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    _company_wide_only(current_user)  # the company totals are not center-attributable yet
    return success(await FinanceService(db).summary(date_from, date_to))


@finance_section_router.get("/picture")
async def picture(
    date_from: str | None = Query(None, alias="from", pattern=_DAY),
    date_to: str | None = Query(None, alias="to", pattern=_DAY),
    service_center_id: str | None = Query(None, max_length=40),
    current_user: CurrentUser = Depends(allow_section("finance", "view")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The ONE reader's picture (earned, received, dues, payable, captain pay, plan wash cost, unused plan washes) for the
    company or ONE center — what the dashboards read. A supervisor limited to some centers must name one of theirs."""
    from app.services import finance_picture

    lo, hi = FinanceService.period_days(date_from, date_to)
    chosen = await resolve_selection(db, current_user, service_center_id, None, allow_multi=False)
    return success(await finance_picture.summary(db, lo, hi, chosen[0] if chosen else service_center_id))


@finance_section_router.get("/reconciliation")
async def reconciliation(
    date_from: str | None = Query(None, alias="from", pattern=_DAY),
    date_to: str | None = Query(None, alias="to", pattern=_DAY),
    service_center_id: str | None = Query(None, max_length=40),
    current_user: CurrentUser = Depends(allow_section("finance", "view")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Why Analytics' Earned and Finance's Money Received differ, line by line, to the paisa (RevenueLedger). The
    default period is the Summary's (this month to today)."""
    from app.services.revenue_ledger import RevenueLedger

    lo, hi = FinanceService.period_days(date_from, date_to)
    chosen = await resolve_selection(db, current_user, service_center_id, None, allow_multi=False)
    return success(await RevenueLedger(db).reconcile(lo, hi, chosen[0] if chosen else service_center_id))


@finance_section_router.get("/reconciliation/lines/{line}")
async def reconciliation_line(
    line: str,
    date_from: str | None = Query(None, alias="from", pattern=_DAY),
    date_to: str | None = Query(None, alias="to", pattern=_DAY),
    service_center_id: str | None = Query(None, max_length=40),
    current_user: CurrentUser = Depends(allow_section("finance", "view")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The bookings behind one reconciliation line (up to 200, biggest difference first)."""
    from app.services.revenue_ledger import LINE_KEYS, RevenueLedger

    if line not in LINE_KEYS:
        return success([])
    lo, hi = FinanceService.period_days(date_from, date_to)
    chosen = await resolve_selection(db, current_user, service_center_id, None, allow_multi=False)
    return success(await RevenueLedger(db).drill(line, lo, hi, chosen[0] if chosen else service_center_id))


@finance_section_router.get("/categories", dependencies=[Depends(allow_section("finance", "view"))])
async def categories(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await FinanceService(db).categories())
