from app.core.cache_namespaces import bump_catalogue
from app.repositories.base_repository import BaseRepository, build_search_filter


class CategoryRepository(BaseRepository):
    collection_name = "categories"


class ComboOfferRepository(BaseRepository):
    collection_name = "combo_offers"

    async def list_active(self) -> list[dict]:
        return await self.find_all_no_paginate({"is_active": True}, sort_by="display_order", sort_order=1)


class ServiceRepository(BaseRepository):
    collection_name = "services"

    async def list_by_category(self, category_id: str) -> list[dict]:
        return await self.find_all_no_paginate({"category_id": category_id, "is_active": True})

    async def search_services(self, search: str | None, category_id: str | None, vehicle_type: str | None, page: int, page_size: int, active_only: bool = True):
        filters: dict = {}
        if active_only:
            filters["is_active"] = True
        if category_id:
            filters["category_id"] = category_id
        if vehicle_type:
            filters["vehicle_types"] = vehicle_type
        if search:
            filters.update(build_search_filter(search, ["name", "description"]))
        # Admin order first; equal ranks keep the order they were created in (never "whatever Mongo returns").
        query = {**filters, "is_deleted": {"$ne": True}}
        total = await self.collection.count_documents(query)
        cursor = self.collection.find(query).sort([("display_order", 1), ("created_at", 1), ("_id", 1)]).skip(max(page - 1, 0) * page_size).limit(page_size)
        return await cursor.to_list(length=page_size), total

    async def set_order(self, ids: list[str]) -> None:
        """display_order = position (1, 2, 3…) for exactly these services."""
        from datetime import datetime, timezone

        from bson import ObjectId
        from pymongo import UpdateOne

        now = datetime.now(timezone.utc)
        await self.collection.bulk_write(
            [UpdateOne({"_id": ObjectId(sid)}, {"$set": {"display_order": i, "updated_at": now}}) for i, sid in enumerate(ids, start=1)]
        )
        await bump_catalogue()


class ServiceIncludeItemRepository(BaseRepository):
    collection_name = "service_include_items"
