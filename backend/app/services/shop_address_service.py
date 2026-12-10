"""A customer's saved shop delivery addresses (collection `shop_addresses`).

Deliberately separate from `addresses`, which holds where a captain comes to wash a car: a parcel needs courier fields,
may go to another person or city, and editing one must never move the other. Orders keep their own copy of the address,
so changing or deleting a saved one never alters a past order.
"""
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.exceptions import BadRequestException, NotFoundException
from app.schemas.shop_schema import DeliveryAddress, SavedAddressWrite
from app.services.shop_catalog_service import now
from app.utils.serializers import serialize_doc

MAX_ADDRESSES = 10


class ShopAddressService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db

    @staticmethod
    def _view(doc: dict) -> dict:
        out = serialize_doc(doc)
        for k in ("user_id", "created_at", "updated_at"):
            out.pop(k, None)
        return out

    async def _rows(self, user_id: str) -> list[dict]:
        return await self.db.shop_addresses.find({"user_id": user_id}).sort([("is_default", -1), ("updated_at", -1)]).to_list(MAX_ADDRESSES * 2)

    async def _own(self, user_id: str, address_id: str) -> dict:
        row = await self.db.shop_addresses.find_one({"_id": ObjectId(address_id), "user_id": user_id}) if ObjectId.is_valid(address_id) else None
        if not row:
            raise NotFoundException("Address not found")
        return row

    async def _only_default(self, user_id: str, keep: ObjectId) -> None:
        await self.db.shop_addresses.update_many({"user_id": user_id, "_id": {"$ne": keep}}, {"$set": {"is_default": False}})
        await self.db.shop_addresses.update_one({"_id": keep}, {"$set": {"is_default": True}})

    async def for_user(self, user_id: str) -> list[dict]:
        return [self._view(r) for r in await self._rows(user_id)]

    async def create(self, user_id: str, p: SavedAddressWrite) -> dict:
        rows = await self._rows(user_id)
        fields = p.model_dump(include=set(DeliveryAddress.model_fields))
        twin = next((r for r in rows if all(r.get(k) == v for k, v in fields.items())), None)  # a double tap must not save it twice
        if twin:
            if p.is_default:
                await self._only_default(user_id, twin["_id"])
            return self._view(await self._own(user_id, str(twin["_id"])))
        if len(rows) >= MAX_ADDRESSES:
            raise BadRequestException(f"You can save up to {MAX_ADDRESSES} delivery addresses. Delete one to add another.")
        ts = now()
        res = await self.db.shop_addresses.insert_one({"user_id": user_id, **fields, "is_default": False, "created_at": ts, "updated_at": ts})
        if p.is_default or not rows:
            await self._only_default(user_id, res.inserted_id)
        return self._view(await self._own(user_id, str(res.inserted_id)))

    async def update(self, user_id: str, address_id: str, p: SavedAddressWrite) -> dict:
        row = await self._own(user_id, address_id)
        await self.db.shop_addresses.update_one({"_id": row["_id"]}, {"$set": {**p.model_dump(include=set(DeliveryAddress.model_fields)), "updated_at": now()}})
        if p.is_default:
            await self._only_default(user_id, row["_id"])
        return self._view(await self._own(user_id, address_id))

    async def make_default(self, user_id: str, address_id: str) -> list[dict]:
        row = await self._own(user_id, address_id)
        await self._only_default(user_id, row["_id"])
        return await self.for_user(user_id)

    async def delete(self, user_id: str, address_id: str) -> list[dict]:
        row = await self._own(user_id, address_id)
        await self.db.shop_addresses.delete_one({"_id": row["_id"]})
        rest = await self._rows(user_id)
        if row.get("is_default") and rest:
            await self._only_default(user_id, rest[0]["_id"])
        return await self.for_user(user_id)
