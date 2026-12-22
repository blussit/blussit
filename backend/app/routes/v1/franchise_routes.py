"""
Franchise settlement (ARCHITECTURE.md §7.13 E) — ADMIN ONLY (managers,
captains and customers get 403). The statement per franchise center
(share accrued − cash the partner holds), and the settlements that post to
Finance. Every write is audited (module `franchise`).
"""
from fastapi import APIRouter, Depends, Query
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, get_db, require_admin
from app.core.permissions import allow_section
from app.core.responses import success
from app.services.center_selection import resolve_selection, scope_ids
from app.schemas.franchise_schema import SettlementCreate, SettlementVoid
from app.services.franchise_service import FranchiseService

# Kept registered (now with zero routes) in case anything else imports it —
# see finance_routes.router for the same reasoning.
router = APIRouter(prefix="/franchise", tags=["Franchise"], dependencies=[Depends(require_admin)])
franchise_section_router = APIRouter(prefix="/franchise", tags=["Franchise"])


@franchise_section_router.get("/centers")
async def franchise_centers(current_user: CurrentUser = Depends(allow_section("finance", "view")), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Every franchise center: partner, share %, accrued, settled, kits vs
    captains, fee status, net payable — plus the totals row. A supervisor limited to some centers gets only those rows
    (and a totals row recomputed over them)."""
    data = await FranchiseService(db).list_centers()
    scope = scope_ids(current_user)
    if scope is None:
        return success(data)
    rows = [r for r in data.get("items", []) if str(r.get("id")) in scope]
    return success({**data, "items": rows, "totals": _sum_rows(rows, data.get("totals"))})


def _sum_rows(rows: list[dict], template: dict | None) -> dict:
    """The totals row over only the rows a restricted supervisor may see (same numeric keys as the full totals)."""
    out: dict = {}
    for key, value in (template or {}).items():
        out[key] = round(sum(float(r.get(key) or 0) for r in rows), 2) if isinstance(value, (int, float)) and not isinstance(value, bool) else value
    return out


@franchise_section_router.get("/centers/{center_id}/statement")
async def franchise_statement(
    center_id: str,
    month: str | None = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    current_user: CurrentUser = Depends(allow_section("finance", "view")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """The month (when `month=YYYY-MM`) and all-time statement, settlements and ledger."""
    await resolve_selection(db, current_user, center_id, None)  # 404 for a center outside a supervisor's scope
    return success(await FranchiseService(db).statement(center_id, month))


@franchise_section_router.post("/centers/{center_id}/settlements")
async def post_settlement(
    center_id: str,
    payload: SettlementCreate,
    current_user: CurrentUser = Depends(allow_section("finance", "edit")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    await resolve_selection(db, current_user, center_id, None)
    row = await FranchiseService(db).post_settlement(center_id, payload, current_user.id, current_user.role)
    return success(row, "Settlement recorded" if not row.get("replayed") else "Settlement already recorded")


@franchise_section_router.post("/centers/{center_id}/settlements/{settlement_id}/void")
async def void_settlement(
    center_id: str,
    settlement_id: str,
    payload: SettlementVoid,
    current_user: CurrentUser = Depends(allow_section("finance", "edit")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    await resolve_selection(db, current_user, center_id, None)
    return success(await FranchiseService(db).void_settlement(center_id, settlement_id, payload.reason, current_user.id, current_user.role), "Settlement voided")
