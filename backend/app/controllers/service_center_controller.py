from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, PaginationParams
from app.core.responses import paginated, success
from app.schemas.service_center_schema import ServiceCenterCreateRequest, ServiceCenterUpdateRequest
from app.services.audit_service import AuditService
from app.services.service_center_service import ServiceCenterService


class ServiceCenterController:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.service = ServiceCenterService(db)
        self.audit = AuditService(db)

    async def list(self, pagination: PaginationParams, active_only: bool, include_archived: bool = False, center_ids: list[str] | None = None):
        items, total = await self.service.list_centers(
            pagination.page, pagination.page_size, pagination.search, active_only, include_archived, center_ids=center_ids,
        )
        return paginated(items, pagination.page, pagination.page_size, total)

    async def get(self, center_id: str, redact: bool = False):
        return success(await self.service.get(center_id, redact=redact))

    async def find_for_pincode(self, pincode: str):
        return success(await self.service.find_for_pincode(pincode))

    async def create(self, current_user: CurrentUser, payload: ServiceCenterCreateRequest):
        result = await self.service.create(payload, actor=current_user)
        await self.audit.log_action(current_user.id, current_user.role, "CREATE_SERVICE_CENTER", "service_centers", result["id"])
        return success(result, "Service center created successfully")

    async def update(self, current_user: CurrentUser, center_id: str, payload: ServiceCenterUpdateRequest):
        result = await self.service.update(center_id, payload, actor=current_user)
        await self.audit.log_action(current_user.id, current_user.role, "UPDATE_SERVICE_CENTER", "service_centers", center_id)
        return success(result, "Service center updated successfully")

    async def delete(self, current_user: CurrentUser, center_id: str):
        await self.service.delete(center_id, actor=current_user)
        await self.audit.log_action(current_user.id, current_user.role, "ARCHIVE_SERVICE_CENTER", "service_centers", center_id)
        return success(None, "Service center archived — all its records are kept")

    async def restore(self, current_user: CurrentUser, center_id: str):
        result = await self.service.restore(center_id, actor=current_user)
        await self.audit.log_action(current_user.id, current_user.role, "RESTORE_SERVICE_CENTER", "service_centers", center_id)
        return success(result, "Service center restored — it is paused until you switch it on")
