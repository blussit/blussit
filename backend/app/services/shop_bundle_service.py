"""Product groups ("collections") and combos (bundles at one price) for the shop.

A collection only groups products for display. A combo is sold as one line at its own price; when orders land,
a combo line is expanded into its component products for stock and shipping, so stock stays the single source of truth.
"""
from typing import Optional

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument

from app.core.exceptions import BadRequestException, ConflictException, NotFoundException
from app.schemas.shop_schema import CollectionCreate, CollectionUpdate, ComboCreate, ComboItem, ComboUpdate, HomeBannerCreate, HomeBannerUpdate
from app.services.shop_catalog_service import ShopCatalogService, now, _oid, public_product
from app.utils.serializers import serialize_doc, serialize_list
from app.utils.text import slugify


class ShopBundleService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.catalog = ShopCatalogService(db)

    # ── shared
    async def _unique_slug(self, coll: str, title: str, exclude_id: Optional[str] = None) -> str:
        base = slugify(title) or "item"
        slug, n = base, 1
        while True:
            clash = await self.db[coll].find_one({"slug": slug, "is_deleted": {"$ne": True}}, {"_id": 1})
            if not clash or str(clash["_id"]) == exclude_id:
                return slug
            n += 1
            slug = f"{base}-{n}"

    async def _products(self, ids: list[str]) -> dict[str, dict]:
        if any(not ObjectId.is_valid(i) for i in ids):
            raise BadRequestException("One of the chosen products no longer exists")
        rows = await self.db.shop_products.find({"_id": {"$in": [ObjectId(i) for i in set(ids)]}, "is_deleted": {"$ne": True}}).to_list(100)
        found = {str(r["_id"]): r for r in rows}
        if len(found) != len(set(ids)):
            raise BadRequestException("One of the chosen products no longer exists")
        return found

    # ───────── collections ─────────
    async def admin_list_collections(self) -> list[dict]:
        rows = await self.db.shop_collections.find({"is_deleted": {"$ne": True}}).sort([("display_order", 1), ("created_at", -1)]).to_list(200)
        return serialize_list(rows)

    async def create_collection(self, p: CollectionCreate) -> dict:
        ids = list(dict.fromkeys(p.product_ids))
        if ids:
            await self._products(ids)
        doc = {**p.model_dump(), "product_ids": ids, "title": p.title.strip(), "slug": await self._unique_slug("shop_collections", p.title), "is_deleted": False, "created_at": now(), "updated_at": now()}
        res = await self.db.shop_collections.insert_one(doc)
        return serialize_doc(await self.db.shop_collections.find_one({"_id": res.inserted_id}))

    async def update_collection(self, cid: str, p: CollectionUpdate) -> dict:
        cur = await self.db.shop_collections.find_one({"_id": _oid(cid, "Group"), "is_deleted": {"$ne": True}})
        if not cur:
            raise NotFoundException("Group not found")
        data = p.model_dump(exclude_unset=True)
        if "title" in data and data["title"] is not None:
            data["title"] = data["title"].strip()
            data["slug"] = await self._unique_slug("shop_collections", data["title"], cid)
        if data.get("product_ids") is not None:
            data["product_ids"] = list(dict.fromkeys(data["product_ids"]))
            if data["product_ids"]:
                await self._products(data["product_ids"])
        data = {k: v for k, v in data.items() if v is not None or k == "image"}
        data["updated_at"] = now()
        return serialize_doc(await self.db.shop_collections.find_one_and_update({"_id": cur["_id"]}, {"$set": data}, return_document=ReturnDocument.AFTER))

    async def delete_collection(self, cid: str) -> None:
        res = await self.db.shop_collections.update_one({"_id": _oid(cid, "Group"), "is_deleted": {"$ne": True}}, {"$set": {"is_deleted": True, "updated_at": now()}})
        if not res.matched_count:
            raise NotFoundException("Group not found")

    async def _collection_view(self, c: dict, with_products: bool = True, *, preloaded: dict | None = None, offers=None) -> dict:
        doc = {"id": str(c["_id"]), "title": c["title"], "slug": c["slug"], "description": c.get("description", ""), "image": c.get("image"), "show_on_home": bool(c.get("show_on_home"))}
        if with_products:
            order = {str(i): n for n, i in enumerate(c.get("product_ids") or [])}
            if preloaded is not None:
                # Storefront list: every product (and the live offers) was fetched ONCE for all groups.
                rows = [preloaded[i] for i in order if i in preloaded][:60]
            else:
                ids = [ObjectId(i) for i in c.get("product_ids") or [] if ObjectId.is_valid(i)]
                rows = await self.db.shop_products.find({"_id": {"$in": ids}, "is_deleted": {"$ne": True}, "is_active": True}).to_list(60) if ids else []
            rows.sort(key=lambda r: order.get(str(r["_id"]), 0))
            if offers is None:
                offers = await self.catalog._live_offers()
            doc["products"] = [public_product(r, offers) for r in rows]
        return doc

    async def storefront_collections(self, home_only: bool = False) -> list[dict]:
        f: dict = {"is_deleted": {"$ne": True}, "is_active": True}
        if home_only:
            f["show_on_home"] = True
        rows = await self.db.shop_collections.find(f).sort([("display_order", 1), ("created_at", -1)]).to_list(50)
        # One products query + one offers query for ALL groups (was two queries per group, up to ~100).
        all_ids = list({ObjectId(i) for r in rows for i in r.get("product_ids") or [] if ObjectId.is_valid(i)})
        found = await self.db.shop_products.find({"_id": {"$in": all_ids}, "is_deleted": {"$ne": True}, "is_active": True}).to_list(length=len(all_ids)) if all_ids else []
        preloaded = {str(p["_id"]): p for p in found}
        offers = await self.catalog._live_offers() if rows else None
        out = [await self._collection_view(r, preloaded=preloaded, offers=offers) for r in rows]
        return [c for c in out if c["products"]]  # an empty group is not shown

    async def storefront_collection(self, slug: str) -> dict:
        row = await self.db.shop_collections.find_one({"slug": slug, "is_deleted": {"$ne": True}, "is_active": True})
        if not row:
            raise NotFoundException("Group not found")
        return await self._collection_view(row)

    # ───────── combos ─────────
    async def _check_combo(self, items: list[ComboItem], price: float) -> tuple[list[dict], float]:
        ids = [i.product_id for i in items]
        if len(set(ids)) != len(ids):
            raise BadRequestException("Each product can be in a combo only once - raise its quantity instead")
        found = await self._products(ids)
        regular = sum(float(found[i.product_id]["price"]) * i.qty for i in items)
        if price > regular:
            raise ConflictException(f"The combo price cannot be above the items' regular total (₹{round(regular)})")
        return [i.model_dump() for i in items], regular

    async def create_combo(self, p: ComboCreate) -> dict:
        items, _ = await self._check_combo(p.items, p.price)
        doc = {**p.model_dump(), "items": items, "title": p.title.strip(), "slug": await self._unique_slug("shop_combos", p.title), "is_deleted": False, "created_at": now(), "updated_at": now()}
        res = await self.db.shop_combos.insert_one(doc)
        return (await self._combo_views([await self.db.shop_combos.find_one({"_id": res.inserted_id})], admin=True))[0]

    async def update_combo(self, cid: str, p: ComboUpdate) -> dict:
        cur = await self.db.shop_combos.find_one({"_id": _oid(cid, "Combo"), "is_deleted": {"$ne": True}})
        if not cur:
            raise NotFoundException("Combo not found")
        data = p.model_dump(exclude_unset=True)
        items = [ComboItem(**i) for i in (data["items"] if data.get("items") is not None else cur["items"])]
        price = float(data["price"]) if data.get("price") is not None else float(cur["price"])
        data_items, _ = await self._check_combo(items, price)
        if "title" in data and data["title"] is not None:
            data["title"] = data["title"].strip()
            data["slug"] = await self._unique_slug("shop_combos", data["title"], cid)
        data = {k: v for k, v in data.items() if v is not None or k == "image"}
        data["items"], data["updated_at"] = data_items, now()
        row = await self.db.shop_combos.find_one_and_update({"_id": cur["_id"]}, {"$set": data}, return_document=ReturnDocument.AFTER)
        return (await self._combo_views([row], admin=True))[0]

    async def delete_combo(self, cid: str) -> None:
        res = await self.db.shop_combos.update_one({"_id": _oid(cid, "Combo"), "is_deleted": {"$ne": True}}, {"$set": {"is_deleted": True, "updated_at": now()}})
        if not res.matched_count:
            raise NotFoundException("Combo not found")

    async def _combo_views(self, combos: list[dict], admin: bool = False) -> list[dict]:
        ids = list({i["product_id"] for c in combos for i in c["items"] if ObjectId.is_valid(i["product_id"])})
        prods = {str(p["_id"]): p for p in await self.db.shop_products.find({"_id": {"$in": [ObjectId(i) for i in ids]}}).to_list(200)}
        out = []
        for c in combos:
            lines, regular, can_make, live = [], 0.0, None, True
            for it in c["items"]:
                p = prods.get(it["product_id"])
                if not p or p.get("is_deleted") or not p.get("is_active"):
                    live = False  # a combo with a removed or hidden product cannot be sold
                    continue
                regular += float(p["price"]) * it["qty"]
                if p.get("track_stock", True):
                    can = int((p.get("stock_qty") or 0) // it["qty"])
                    can_make = can if can_make is None else min(can_make, can)
                lines.append({"product_id": it["product_id"], "qty": it["qty"], "name": p["name"], "size_label": p.get("size_label", ""), "image": (p.get("images") or [None])[0], "price": round(float(p["price"]))})
            price = round(float(c["price"]))
            doc = {"id": str(c["_id"]), "title": c["title"], "slug": c["slug"], "description": c.get("description", ""), "image": c.get("image"), "items": lines, "price": price, "regular_total": round(regular), "savings": max(0, round(regular) - price), "in_stock": live and (can_make is None or can_make > 0)}
            if admin:
                doc.update({"is_active": c.get("is_active", True), "display_order": c.get("display_order", 0), "can_make": can_make, "complete": live, "raw_items": c["items"]})
            out.append(doc)
        return out

    async def admin_list_combos(self) -> list[dict]:
        rows = await self.db.shop_combos.find({"is_deleted": {"$ne": True}}).sort([("display_order", 1), ("created_at", -1)]).to_list(200)
        return await self._combo_views(rows, admin=True)

    async def storefront_combos(self) -> list[dict]:
        rows = await self.db.shop_combos.find({"is_deleted": {"$ne": True}, "is_active": True}).sort([("display_order", 1), ("created_at", -1)]).to_list(50)
        return [c for c in await self._combo_views(rows) if len(c["items"]) >= 2]

    async def storefront_combo(self, slug: str) -> dict:
        row = await self.db.shop_combos.find_one({"slug": slug, "is_deleted": {"$ne": True}, "is_active": True})
        if not row:
            raise NotFoundException("Combo not found")
        return (await self._combo_views([row]))[0]

    # ───────── home banners ─────────
    async def _category_or_raise(self, category_id: str) -> dict:
        cat = await self.db.shop_categories.find_one({"_id": _oid(category_id, "Category"), "is_deleted": {"$ne": True}})
        if not cat:
            raise NotFoundException("Category not found")
        return cat

    def _banner_view(self, b: dict, categories: dict[str, dict]) -> dict:
        cat = categories.get(str(b.get("category_id"))) if b.get("category_id") else None
        doc = {
            "id": str(b["_id"]), "image": b.get("image"), "heading": b.get("heading", ""), "subheading": b.get("subheading", ""),
            "button_label": b.get("button_label", "") if cat else "",
            "category_slug": cat["slug"] if cat else None, "category_name": cat["name"] if cat else None,
        }
        return doc

    async def _banner_categories(self, rows: list[dict]) -> dict[str, dict]:
        ids = [b["category_id"] for b in rows if b.get("category_id") and ObjectId.is_valid(b["category_id"])]
        if not ids:
            return {}
        cats = await self.db.shop_categories.find({"_id": {"$in": [ObjectId(i) for i in ids]}, "is_deleted": {"$ne": True}}).to_list(200)
        return {str(c["_id"]): c for c in cats}

    async def admin_list_banners(self) -> list[dict]:
        rows = await self.db.shop_home_banners.find({"is_deleted": {"$ne": True}}).sort([("display_order", 1), ("created_at", -1)]).to_list(100)
        cats = await self._banner_categories(rows)
        out = []
        for b in rows:
            view = self._banner_view(b, cats)
            view.update({"is_active": b.get("is_active", True), "display_order": b.get("display_order", 0), "category_id": b.get("category_id")})
            out.append(view)
        return out

    async def create_banner(self, p: HomeBannerCreate) -> dict:
        if p.category_id:
            await self._category_or_raise(p.category_id)
        doc = {**p.model_dump(), "is_deleted": False, "created_at": now(), "updated_at": now()}
        res = await self.db.shop_home_banners.insert_one(doc)
        return (await self.admin_list_banners_by_id(str(res.inserted_id)))

    async def admin_list_banners_by_id(self, bid: str) -> dict:
        row = await self.db.shop_home_banners.find_one({"_id": _oid(bid, "Banner")})
        cats = await self._banner_categories([row]) if row else {}
        view = self._banner_view(row, cats)
        view.update({"is_active": row.get("is_active", True), "display_order": row.get("display_order", 0), "category_id": row.get("category_id")})
        return view

    async def update_banner(self, bid: str, p: HomeBannerUpdate) -> dict:
        cur = await self.db.shop_home_banners.find_one({"_id": _oid(bid, "Banner"), "is_deleted": {"$ne": True}})
        if not cur:
            raise NotFoundException("Banner not found")
        data = p.model_dump(exclude_unset=True, exclude={"clear_category"})
        if p.clear_category:
            data["category_id"] = None
        if "category_id" in data and data["category_id"]:
            await self._category_or_raise(data["category_id"])
        # Validate the state the write would leave it in, not just what this call sent —
        # a PATCH may only touch the label or only the category.
        final_label = (data.get("button_label", cur.get("button_label", "")) or "").strip()
        final_category = data["category_id"] if "category_id" in data else cur.get("category_id")
        if bool(final_label) != bool(final_category):
            raise BadRequestException("A button needs both its label and the category it opens — set both, or neither.")
        data = {k: v for k, v in data.items() if v is not None or k in ("image", "category_id")}
        data["updated_at"] = now()
        await self.db.shop_home_banners.update_one({"_id": cur["_id"]}, {"$set": data})
        return await self.admin_list_banners_by_id(bid)

    async def delete_banner(self, bid: str) -> None:
        res = await self.db.shop_home_banners.update_one({"_id": _oid(bid, "Banner"), "is_deleted": {"$ne": True}}, {"$set": {"is_deleted": True, "updated_at": now()}})
        if not res.matched_count:
            raise NotFoundException("Banner not found")

    async def storefront_banners(self) -> list[dict]:
        rows = await self.db.shop_home_banners.find({"is_deleted": {"$ne": True}, "is_active": True}).sort([("display_order", 1), ("created_at", -1)]).to_list(50)
        cats = await self._banner_categories(rows)
        return [self._banner_view(b, cats) for b in rows]
