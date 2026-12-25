from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core import cache
from app.core.cache_namespaces import NS_CATALOGUE
from app.core.config import settings
from app.core.dependencies import CurrentUser, PaginationParams
from app.core.responses import paginated, success
from app.schemas.catalog_schema import (
    CategoryCreateRequest,
    CategoryUpdateRequest,
    CityPrice,
    ComboOfferCreateRequest,
    ComboOfferUpdateRequest,
    IncludeItemCreateRequest,
    IncludeItemUpdateRequest,
    ServiceCreateRequest,
    ServiceReorderRequest,
    ServiceUpdateRequest,
)
from app.core.exceptions import NotFoundException
from app.services.city_pricing import city_key, localized, offered_in, price_city_of, primary_listed
from app.services.audit_service import AuditService, field_changes
from app.services.catalog_service import CategoryService, ComboOfferService, ServiceCatalogService, public_for_city, public_service
from app.services.service_include_service import ServiceIncludeItemService


class CategoryController:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.service = CategoryService(db)
        self.audit = AuditService(db)

    async def list(self, active_only: bool):
        # Only the common "active catalogue" shape is cached; an admin asking to see
        # switched-off rows (active_only=False) always reads live.
        if not active_only:
            return success(await self.service.list_all(active_only))
        return success(await cache.cached(NS_CATALOGUE, ("category", True), settings.CACHE_TTL_CATALOGUE_SECONDS, lambda: self.service.list_all(True)))

    async def create(self, current_user: CurrentUser, payload: CategoryCreateRequest):
        result = await self.service.create(payload)
        await self.audit.log_action(current_user.id, current_user.role, "CREATE_CATEGORY", "categories", result["id"])
        return success(result, "Category created successfully")

    async def update(self, current_user: CurrentUser, category_id: str, payload: CategoryUpdateRequest):
        before = await self.service.repo.find_by_id(category_id)
        result = await self.service.update(category_id, payload)
        # Before/after for every field that really changed (ADM-08).
        changes = field_changes(before, result, [*payload.model_dump(exclude_unset=True), "slug"])
        await self.audit.log_action(current_user.id, current_user.role, "UPDATE_CATEGORY", "categories", category_id, {"changes": changes})
        return success(result, "Category updated successfully")

    async def delete(self, current_user: CurrentUser, category_id: str):
        before = await self.service.repo.find_by_id(category_id)
        await self.service.delete(category_id)
        await self.audit.log_action(current_user.id, current_user.role, "DELETE_CATEGORY", "categories", category_id, {"name": (before or {}).get("name")})
        return success(None, "Category deleted successfully")


class ServiceController:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.service = ServiceCatalogService(db)
        self.audit = AuditService(db)

    async def list(self, pagination: PaginationParams, category_id: str | None, vehicle_type: str | None, active_only: bool = True, public: bool = False, city: str | None = None):
        # Cache ONLY the non-editor (public) view — an editor's active_only=False / captain_fee view
        # must always be live (docs/CACHING_PLAN.md section 8).
        if not public:
            items, total = await self.service.list_services(pagination.page, pagination.page_size, pagination.search, category_id, vehicle_type, active_only)
            return paginated(items, pagination.page, pagination.page_size, total)

        async def compute():
            items, total = await self.service.list_services(pagination.page, pagination.page_size, pagination.search, category_id, vehicle_type, active_only)
            return {"items": public_for_city(items, await price_city_of(self.db, city)), "total": total}

        params = (active_only, category_id, vehicle_type, pagination.page, pagination.page_size, pagination.search, city)
        result = await cache.cached(NS_CATALOGUE, params, settings.CACHE_TTL_CATALOGUE_SECONDS, compute)
        return paginated(result["items"], pagination.page, pagination.page_size, result["total"])

    async def get(self, service_id: str, public: bool = False, city: str | None = None):
        service = await self.service.get(service_id)
        if public:
            city = await price_city_of(self.db, city)
        if public and not primary_listed(service) and not offered_in(service, city):
            raise NotFoundException("Service not found")
        return success(public_service(localized(service, city)) if public else service)

    async def create(self, current_user: CurrentUser, payload: ServiceCreateRequest):
        result = await self.service.create(payload)
        await self.audit.log_action(current_user.id, current_user.role, "CREATE_SERVICE", "services", result["id"])
        return success(result, "Service created successfully")

    async def reorder(self, current_user: CurrentUser, payload: ServiceReorderRequest):
        ids = await self.service.reorder(payload.ids)
        await self.audit.log_action(current_user.id, current_user.role, "REORDER_SERVICES", "services", ids[0], {"order": ids})
        return success({"ids": ids}, "Order saved")

    async def update(self, current_user: CurrentUser, service_id: str, payload: ServiceUpdateRequest):
        before = await self.service.repo.find_by_id(service_id)
        result = await self.service.update(service_id, payload)
        # Before/after for every field that really changed (ADM-08).
        changes = field_changes(before, result, [*payload.model_dump(exclude_unset=True), "slug"])
        await self.audit.log_action(current_user.id, current_user.role, "UPDATE_SERVICE", "services", service_id, {"changes": changes})
        return success(result, "Service updated successfully")

    async def set_city(self, current_user: CurrentUser, service_id: str, city: str, sheet: CityPrice):
        before = ((await self.service.repo.find_by_id(service_id)) or {}).get("city_pricing", {}).get(city_key(city))
        result = await self.service.set_city(service_id, city, sheet)
        after = ((await self.service.repo.find_by_id(service_id)) or {}).get("city_pricing", {}).get(city_key(city))
        # Before / after of THIS city's sheet, so "who changed Indore's Star Wash, from what to what" is answerable from the log.
        await self.audit.log_action(
            current_user.id, current_user.role, "UPDATE_SERVICE_CITY_PRICE", "services", service_id,
            {"city": city, **sheet.model_dump(), "before": before, "after": after},
        )
        return success(result, "City price saved")

    async def delete(self, current_user: CurrentUser, service_id: str):
        before = await self.service.repo.find_by_id(service_id)
        await self.service.delete(service_id)
        await self.audit.log_action(current_user.id, current_user.role, "DELETE_SERVICE", "services", service_id, {"name": (before or {}).get("name")})
        return success(None, "Service deleted successfully")


class ComboOfferController:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.service = ComboOfferService(db)
        self.audit = AuditService(db)

    async def list(self, active_only: bool, public: bool = False, city: str | None = None):
        if not public:
            return success(await self.service.list_all(active_only))

        async def compute():
            items = await self.service.list_all(active_only)
            return public_for_city(items, await price_city_of(self.db, city))

        return success(await cache.cached(NS_CATALOGUE, ("combo", active_only, city), settings.CACHE_TTL_CATALOGUE_SECONDS, compute))

    async def get(self, combo_id: str, public: bool = False, city: str | None = None):
        combo = await self.service.get(combo_id)
        if public:
            city = await price_city_of(self.db, city)
        if public and not primary_listed(combo) and not offered_in(combo, city):
            raise NotFoundException("Combo offer not found")
        return success(public_service(localized(combo, city)) if public else combo)

    async def create(self, current_user: CurrentUser, payload: ComboOfferCreateRequest):
        result = await self.service.create(payload)
        await self.audit.log_action(current_user.id, current_user.role, "CREATE_COMBO_OFFER", "combo_offers", result["id"])
        return success(result, "Combo offer created successfully")

    async def update(self, current_user: CurrentUser, combo_id: str, payload: ComboOfferUpdateRequest):
        before = await self.service.repo.find_by_id(combo_id)
        result = await self.service.update(combo_id, payload)
        # Before/after for every field that really changed (ADM-08).
        changes = field_changes(before, result, [*payload.model_dump(exclude_unset=True), "slug"])
        await self.audit.log_action(current_user.id, current_user.role, "UPDATE_COMBO_OFFER", "combo_offers", combo_id, {"changes": changes})
        return success(result, "Combo offer updated successfully")

    async def set_city(self, current_user: CurrentUser, combo_id: str, city: str, sheet: CityPrice):
        before = ((await self.service.repo.find_by_id(combo_id)) or {}).get("city_pricing", {}).get(city_key(city))
        result = await self.service.set_city(combo_id, city, sheet)
        after = ((await self.service.repo.find_by_id(combo_id)) or {}).get("city_pricing", {}).get(city_key(city))
        await self.audit.log_action(
            current_user.id, current_user.role, "UPDATE_COMBO_CITY_PRICE", "combo_offers", combo_id,
            {"city": city, **sheet.model_dump(), "before": before, "after": after},
        )
        return success(result, "City price saved")

    async def delete(self, current_user: CurrentUser, combo_id: str):
        before = await self.service.repo.find_by_id(combo_id)
        await self.service.delete(combo_id)
        await self.audit.log_action(current_user.id, current_user.role, "DELETE_COMBO_OFFER", "combo_offers", combo_id, {"name": (before or {}).get("name")})
        return success(None, "Combo offer deleted successfully")


class IncludeItemController:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.service = ServiceIncludeItemService(db)
        self.audit = AuditService(db)

    async def list(self, active_only: bool):
        if not active_only:
            return success(await self.service.list_all(active_only))
        return success(await cache.cached(NS_CATALOGUE, ("include", True), settings.CACHE_TTL_CATALOGUE_SECONDS, lambda: self.service.list_all(True)))

    async def create(self, current_user: CurrentUser, payload: IncludeItemCreateRequest):
        result = await self.service.create(payload)
        await self.audit.log_action(current_user.id, current_user.role, "CREATE_INCLUDE_ITEM", "service_include_items", result["id"], {"name": result["name"]})
        return success(result, "Item added")

    async def update(self, current_user: CurrentUser, item_id: str, payload: IncludeItemUpdateRequest):
        before = await self.service.repo.find_by_id(item_id)
        result = await self.service.update(item_id, payload)
        changes = field_changes(before, result, [*payload.model_dump(exclude_unset=True), "slug"])
        await self.audit.log_action(current_user.id, current_user.role, "UPDATE_INCLUDE_ITEM", "service_include_items", item_id, {"changes": changes})
        return success(result, "Item updated")

    async def delete(self, current_user: CurrentUser, item_id: str):
        before = await self.service.repo.find_by_id(item_id)
        await self.service.delete(item_id)
        await self.audit.log_action(current_user.id, current_user.role, "DELETE_INCLUDE_ITEM", "service_include_items", item_id, {"name": (before or {}).get("name")})
        return success(None, "Item deleted")
