"""Data retention (12-22): what the sweep would remove, and the pause switch. Admin only. There is NO 'run now' route — the only
deleter is the sweep (after its warm-up, once an hour per rule), and money / tax records are not in its rule table at all."""
from fastapi import APIRouter, Depends
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, get_db, require_admin
from app.core.responses import success
from app.schemas.retention_schema import RetentionSettings
from app.services import retention_service
from app.services.audit_service import AuditService

router = APIRouter(prefix="/admin/retention", tags=["Retention"])


@router.get("/preview")
async def retention_preview(current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Counts only — how many rows each rule would remove right now, and the oldest one. Deletes nothing."""
    data = await retention_service.RetentionService(db).preview()
    data["never_deleted"] = "Money and tax records (bookings, payments, wallets, payroll, finance, plans, shop orders, receipts) are never deleted."
    return success(data)


@router.put("/settings")
async def retention_settings(payload: RetentionSettings, current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Pause or resume the clean-up. Audited."""
    result = await retention_service.set_enabled(db, payload.enabled, current_user.id)
    await AuditService(db).log_action(
        current_user.id, current_user.role, "RETENTION_ON" if payload.enabled else "RETENTION_OFF", "settings", retention_service.SETTING_KEY, result,
    )
    return success(result, "Clean-up is on" if payload.enabled else "Clean-up is paused")
