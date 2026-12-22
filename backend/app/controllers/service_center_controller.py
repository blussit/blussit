from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, PaginationParams
from app.core.responses import paginated, success
from app.schemas.service_center_schema import CenterManagerInput, ServiceCenterCreateRequest, ServiceCenterUpdateRequest
from app.services.audit_service import AuditService
from app.services.center_manager_service import CenterManagerService
from app.services.service_center_service import ServiceCenterService


class ServiceCenterController:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.service = ServiceCenterService(db)
        self.audit = AuditService(db)
        self.managers = CenterManagerService(db)

    async def list(self, pagination: PaginationParams, active_only: bool, include_archived: bool = False, center_ids: list[str] | None = None, city: str | None = None):
        items, total = await self.service.list_centers(
            pagination.page, pagination.page_size, pagination.search, active_only, include_archived, center_ids=center_ids, city=city,
        )
        return paginated(items, pagination.page, pagination.page_size, total)

    async def get(self, center_id: str, redact: bool = False):
        return success(await self.service.get(center_id, redact=redact))

    async def find_for_pincode(self, pincode: str):
        return success(await self.service.find_for_pincode(pincode))

    async def create(self, current_user: CurrentUser, payload: ServiceCenterCreateRequest):
        result = await self.service.create(payload, actor=current_user)
        await self.audit.log_action(current_user.id, current_user.role, "CREATE_SERVICE_CENTER", "service_centers", result["id"])
        if payload.manager is None:
            return success(result, "Service center created successfully")
        # The center is saved either way; the manager's outcome rides along so a
        # refusal (duplicate phone, business number…) is read, never lost.
        setup = await self.managers.setup_for_new_center(result["id"], payload.manager, current_user)
        result["manager_setup"] = setup
        if setup.get("ok"):
            return success(result, "Service center and its manager created")
        return success(result, "Service center created — but the manager account wasn't: " + str(setup.get("error")))

    async def add_manager(self, current_user: CurrentUser, center_id: str, payload: CenterManagerInput):
        result = await self.managers.add_manager(center_id, payload, current_user)
        return success(result, "Manager created")

    async def reset_manager_password(self, current_user: CurrentUser, center_id: str):
        result = await self.managers.reset_password(center_id, current_user)
        return success(result, "Temporary password set — share it privately; they'll choose their own at the next login")

    # The center fields that move money or reach customers: their before / after goes into the audit entry.
    _AUDITED = ("name", "travel_free_km", "travel_per_km_rate", "slot_duration_minutes", "is_active", "contact_phone")

    async def update(self, current_user: CurrentUser, center_id: str, payload: ServiceCenterUpdateRequest):
        before = await self.service.get(center_id)
        result = await self.service.update(center_id, payload, actor=current_user)
        sent = payload.model_dump(exclude_unset=True)
        changes = {k: {"before": (before or {}).get(k), "after": (result or {}).get(k)} for k in self._AUDITED
                   if k in sent and (before or {}).get(k) != (result or {}).get(k)}
        await self.audit.log_action(current_user.id, current_user.role, "UPDATE_SERVICE_CENTER", "service_centers", center_id, {"changes": changes} if changes else None)
        return success(result, "Service center updated successfully")

    async def delete(self, current_user: CurrentUser, center_id: str):
        await self.service.delete(center_id, actor=current_user)
        await self.audit.log_action(current_user.id, current_user.role, "ARCHIVE_SERVICE_CENTER", "service_centers", center_id)
        return success(None, "Service center archived — all its records are kept")

    async def restore(self, current_user: CurrentUser, center_id: str):
        result = await self.service.restore(center_id, actor=current_user)
        await self.audit.log_action(current_user.id, current_user.role, "RESTORE_SERVICE_CENTER", "service_centers", center_id)
        return success(result, "Service center restored — it is paused until you switch it on")
