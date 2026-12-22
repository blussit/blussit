"""Tax (12-22): the company's tax settings (ADMIN only, audited) and the monthly tax report (finance section; a supervisor limited to
some centers sees only those; a manager has no access). The tax AMOUNTS are derived at report time (services/tax_report.py)."""
from fastapi import APIRouter, Depends, Query, Response
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, get_db, require_admin
from app.core.permissions import allow_section
from app.core.responses import success
from app.schemas.tax_schema import TaxSettingsUpdate
from app.services import tax_money, tax_report
from app.services.audit_service import AuditService
from app.services.center_selection import resolve_selection

router = APIRouter(prefix="/admin/finance", tags=["Tax"])
_MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"


@router.get("/tax-settings")
async def get_tax_settings(current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(tax_money.view(await tax_money.get_settings(db)))


@router.put("/tax-settings")
async def put_tax_settings(payload: TaxSettingsUpdate, current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db)):
    before = tax_money.view(await tax_money.get_settings(db))
    after = tax_money.view(await tax_money.save_settings(db, payload.model_dump(), current_user.id))
    await AuditService(db).log_action(current_user.id, current_user.role, "TAX_SETTINGS_SET", "settings", tax_money.SETTINGS_KEY, {"before": before, "after": after})
    return success(after, "Tax settings saved")


async def _selection(db, user, center_id, city):
    return await resolve_selection(db, user, center_id, city)


@router.get("/tax-report")
async def get_tax_report(
    month: str = Query(..., pattern=_MONTH), center_id: str | None = Query(None, pattern=r"^[0-9a-fA-F]{24}$"), city: str | None = Query(None, max_length=60),
    current_user: CurrentUser = Depends(allow_section("finance", "view")), db: AsyncIOMotorDatabase = Depends(get_db),
):
    centers = await _selection(db, current_user, center_id, city)
    return success(await tax_report.tax_report(db, month, center_ids=centers))


@router.get("/tax-report.csv")
async def get_tax_report_csv(
    month: str = Query(..., pattern=_MONTH), center_id: str | None = Query(None, pattern=r"^[0-9a-fA-F]{24}$"), city: str | None = Query(None, max_length=60),
    current_user: CurrentUser = Depends(allow_section("finance", "view")), db: AsyncIOMotorDatabase = Depends(get_db),
):
    centers = await _selection(db, current_user, center_id, city)
    body = tax_report.to_csv(await tax_report.tax_report(db, month, center_ids=centers))
    return Response(content=body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="blussit-tax-report-{month}.csv"', "Cache-Control": "no-store"})
