"""A customer's wishlist: product ids per user, shown as the storefront's public product cards (active products only)."""
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.exceptions import NotFoundException
from app.services.shop_catalog_service import ShopCatalogService, now, public_product

MAX_ITEMS = 200


class ShopWishlistService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.catalog = ShopCatalogService(db)

    async def ids(self, user_id: str) -> list[str]:
        row = await self.db.shop_wishlists.find_one({"user_id": user_id})
        return list((row or {}).get("product_ids") or [])

    async def add(self, user_id: str, product_id: str) -> list[str]:
        if not ObjectId.is_valid(product_id) or not await self.db.shop_products.find_one({"_id": ObjectId(product_id), "is_deleted": {"$ne": True}, "is_active": True}, {"_id": 1}):
            raise NotFoundException("Product not found")
        cur = await self.ids(user_id)
        if product_id in cur or len(cur) >= MAX_ITEMS:
            return cur
        await self.db.shop_wishlists.update_one({"user_id": user_id}, {"$addToSet": {"product_ids": product_id}, "$set": {"updated_at": now()}, "$setOnInsert": {"created_at": now()}}, upsert=True)
        return await self.ids(user_id)

    async def remove(self, user_id: str, product_id: str) -> list[str]:
        await self.db.shop_wishlists.update_one({"user_id": user_id}, {"$pull": {"product_ids": product_id}, "$set": {"updated_at": now()}})
        return await self.ids(user_id)

    async def products(self, user_id: str) -> list[dict]:
        ids = await self.ids(user_id)
        oids = [ObjectId(i) for i in ids if ObjectId.is_valid(i)]
        rows = await self.db.shop_products.find({"_id": {"$in": oids}, "is_deleted": {"$ne": True}, "is_active": True}).to_list(MAX_ITEMS) if oids else []
        order = {i: n for n, i in enumerate(reversed(ids))}  # newest first
        rows.sort(key=lambda r: order.get(str(r["_id"]), 0))
        offers = await self.catalog._live_offers()
        cats = {str(c["_id"]): c for c in await self.db.shop_categories.find({"is_deleted": {"$ne": True}}).to_list(200)}
        return [public_product(r, offers, cats.get(str(r.get("category_id")))) for r in rows]
