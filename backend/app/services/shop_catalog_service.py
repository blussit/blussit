"""The shop's catalogue: products, categories, offers, stock, reviews and settings.

Deliberately separate from the bookings catalogue (services / categories): its own collections
(`shop_*`), its own routes (`/shop`, `/admin/shop`). Orders, payment and shipping build on top of this
(see shop_order_service). Money is whole rupees, like the rest of the platform.
"""
import re
import secrets
from datetime import datetime, timezone
from typing import Any, Optional

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument

from app.core.exceptions import BadRequestException, ConflictException, NotFoundException
from app.schemas.shop_schema import (
    AdminReviewCreate, OfferCreate, OfferUpdate, ProductCreate, ProductUpdate, ReviewCreate, ReviewModerate,
    ShopCategoryCreate, ShopCategoryUpdate, ShopSettingsUpdate, StockAdjust,
)
from app.services.shop_geo import STATES, effective_states
from app.utils.serializers import serialize_doc, serialize_list
from app.utils.text import slugify

DEFAULT_SETTINGS: dict[str, Any] = {
    "legal_name": "Blussit",
    # Printed on bills and as the return address on shipping labels; the same place Delhivery picks up from.
    "address": "88, Star building, Shivampuri colony, Bhawarkuwa, Indore, Madhya Pradesh, IN, 452001",
    "phone": "9302964803",
    "email": "",
    "gstin": None,  # no GSTIN yet: bills are plain invoices; setting this switches them to tax invoices
    "invoice_prefix": "BLS",
    "shipping_fee": 49,
    "free_shipping_above": 499,
    "cod_enabled": False,
    "cod_fee": 0,
    "returns_note": "",
    "return_days": None,  # nothing is promised on the product page until the admin sets these
    "replace_days": None,
    "cancel_fee": 100,  # whole rupees kept when a CUSTOMER cancels a prepaid order (before it is packed)
    "default_low_stock_threshold": 5,
    "delivery_states": [],  # only used once a GSTIN is saved; empty = all of India
    "courier_auto_book": False,  # real, chargeable bookings: the admin switches it on
    "pickup_location_name": "Priyanshu",  # exactly as registered in Delhivery; auto booking stays off until switched on
    "default_box_length_cm": 15,
    "default_box_width_cm": 10,
    "default_box_height_cm": 10,
}
LOW_STOCK_HINT = 5  # "Only N left" shows on the storefront at or below this many

# Fields another pack size of the same product can share (`shares_content_from`): wherever the
# variant's own copy is empty, the source's is used instead. Price, stock, size, weight and
# visibility are never part of this — those are exactly what's supposed to differ between sizes.
SHARED_CONTENT_FIELDS = ("description", "highlights", "specs", "how_to_use", "media", "images")


def _num(x: Any) -> Any:
    return int(x) if isinstance(x, float) and x.is_integer() else x


def now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _oid(value: str, what: str = "Item") -> ObjectId:
    if not isinstance(value, str) or not ObjectId.is_valid(value):
        raise NotFoundException(f"{what} not found")
    return ObjectId(value)


# ───────────────────────── offers ─────────────────────────
def offer_is_live(o: dict, at: Optional[datetime] = None) -> bool:
    at = at or now()
    if not o.get("is_active", True) or o.get("is_deleted"):
        return False
    start, end = _aware(o.get("starts_at")), _aware(o.get("ends_at"))
    return not ((start and at < start) or (end and at > end))


def offer_covers(o: dict, product: dict) -> bool:
    scope = o.get("scope", "all")
    if scope == "all":
        return True
    ids = {str(i) for i in o.get("target_ids") or []}
    return str(product["_id"]) in ids if scope == "product" else str(product.get("category_id")) in ids


def offer_discount(o: dict, price: float) -> float:
    d = price * float(o["value"]) / 100 if o.get("kind") == "percent" else float(o["value"])
    return max(0.0, min(d, price * 0.9))  # an offer can never take more than 90% off


def best_offer(product: dict, offers: list[dict]) -> tuple[Optional[dict], int]:
    """The live offer that gives the lowest price for this product (cart-minimum offers apply at checkout, not here)."""
    price = float(product["price"])
    best, best_price = None, round(price)
    for o in offers:
        if float(o.get("min_cart_value") or 0) > 0 or not offer_is_live(o) or not offer_covers(o, product):
            continue
        final = round(price - offer_discount(o, price))
        if final < best_price:
            best, best_price = o, final
    return best, best_price


# ───────────────────────── views ─────────────────────────
def product_media(p: dict) -> list[dict]:
    """The product's pictures and videos in the order the admin set. Older products only have `images`."""
    media = p.get("media")
    if media:
        return [{"type": m["type"], "url": m["url"]} for m in media]
    return [{"type": "image", "url": u} for u in p.get("images") or []]


def _sync_media(data: dict, current: Optional[dict] = None) -> None:
    """Keep `media` (ordered, with videos) and `images` (pictures only, used by cards and the cart) in step."""
    if data.get("media") is not None:
        data["media"] = [dict(m) for m in data["media"]]
        data["images"] = [m["url"] for m in data["media"] if m["type"] == "image"]
    elif data.get("images") is not None:
        extra = [m for m in product_media(current or {}) if m["type"] != "image"]
        data["media"] = [{"type": "image", "url": u} for u in data["images"]] + extra
    if "option_group" in data:
        data["option_group"] = (data["option_group"] or "").strip() or None


def public_product(p: dict, offers: list[dict], category: Optional[dict] = None, source: Optional[dict] = None) -> dict:
    """`source` is the product this one shares content from (`shares_content_from`), when any —
    its own empty fields are filled in from there so a customer always sees complete content,
    never a blank description just because this size didn't repeat it."""
    if source:
        p = {**p, **{f: source[f] for f in SHARED_CONTENT_FIELDS if not p.get(f) and source.get(f)}}
    doc = serialize_doc(p)
    offer, final = best_offer(p, offers)
    qty = int(p.get("stock_qty") or 0)
    tracked = bool(p.get("track_stock", True))
    doc["price"] = round(float(p["price"]))
    doc["mrp"] = round(float(p["mrp"])) if p.get("mrp") else None
    doc["offer_price"] = final if offer else None
    doc["offer_label"] = (offer.get("badge_text") or offer.get("title")) if offer else None
    doc["in_stock"] = (qty > 0) if tracked else True
    doc["low_stock"] = qty if tracked and 0 < qty <= LOW_STOCK_HINT else None
    doc["category"] = {"id": str(category["_id"]), "name": category["name"], "slug": category["slug"]} if category else None
    doc["media"] = product_media(p)
    doc["images"] = [m["url"] for m in doc["media"] if m["type"] == "image"]
    doc["how_to_use"] = (p.get("how_to_use") or "").strip()
    doc["specs"] = p.get("specs") or []
    for private in ("stock_qty", "low_stock_threshold", "track_stock", "hsn_code", "gst_rate", "sku", "is_deleted", "length_cm", "width_cm", "height_cm", "option_group", "shares_content_from"):
        doc.pop(private, None)
    return doc


class ShopCatalogService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db

    # ── categories
    async def list_categories(self, active_only: bool = True) -> list[dict]:
        q: dict = {"is_deleted": {"$ne": True}}
        if active_only:
            q["is_active"] = True
        return serialize_list(await self.db.shop_categories.find(q).sort([("display_order", 1), ("name", 1)]).to_list(200))

    async def create_category(self, p: ShopCategoryCreate) -> dict:
        slug = slugify(p.name)
        if not slug:
            raise BadRequestException("Give the category a name")
        if await self.db.shop_categories.find_one({"slug": slug, "is_deleted": {"$ne": True}}):
            raise ConflictException("A category with this name already exists")
        doc = {**p.model_dump(), "name": p.name.strip(), "slug": slug, "is_active": True, "is_deleted": False, "created_at": now(), "updated_at": now()}
        res = await self.db.shop_categories.insert_one(doc)
        return serialize_doc(await self.db.shop_categories.find_one({"_id": res.inserted_id}))

    async def update_category(self, cid: str, p: ShopCategoryUpdate) -> dict:
        data = {k: v for k, v in p.model_dump(exclude_unset=True).items() if v is not None or k == "image"}
        if "name" in data:
            data["name"] = data["name"].strip()
            data["slug"] = slugify(data["name"])
            clash = await self.db.shop_categories.find_one({"slug": data["slug"], "is_deleted": {"$ne": True}})
            if clash and str(clash["_id"]) != cid:
                raise ConflictException("A category with this name already exists")
        data["updated_at"] = now()
        row = await self.db.shop_categories.find_one_and_update({"_id": _oid(cid, "Category"), "is_deleted": {"$ne": True}}, {"$set": data}, return_document=ReturnDocument.AFTER)
        if not row:
            raise NotFoundException("Category not found")
        return serialize_doc(row)

    async def delete_category(self, cid: str) -> None:
        used = await self.db.shop_products.count_documents({"category_id": cid, "is_deleted": {"$ne": True}})
        if used:
            raise ConflictException(f"{used} product(s) use this category - move them first")
        res = await self.db.shop_categories.update_one({"_id": _oid(cid, "Category"), "is_deleted": {"$ne": True}}, {"$set": {"is_deleted": True, "updated_at": now()}})
        if not res.matched_count:
            raise NotFoundException("Category not found")

    # ── offers
    async def _live_offers(self) -> list[dict]:
        rows = await self.db.shop_offers.find({"is_deleted": {"$ne": True}, "is_active": True}).to_list(200)
        return [o for o in rows if offer_is_live(o)]

    async def list_offers(self) -> list[dict]:
        rows = await self.db.shop_offers.find({"is_deleted": {"$ne": True}}).sort("created_at", -1).to_list(200)
        out = serialize_list(rows)
        for raw, doc in zip(rows, out):
            doc["is_live"] = offer_is_live(raw)
        return out

    async def _check_offer(self, scope: str, target_ids: list[str], kind: str, value: float) -> None:
        if kind == "percent" and value > 90:
            raise BadRequestException("A percentage offer can be at most 90%")
        if scope != "all":
            if not target_ids:
                raise BadRequestException("Pick the products or categories this offer applies to")
            coll = self.db.shop_products if scope == "product" else self.db.shop_categories
            if any(not ObjectId.is_valid(i) for i in target_ids) or await coll.count_documents({"_id": {"$in": [ObjectId(i) for i in target_ids]}, "is_deleted": {"$ne": True}}) != len(set(target_ids)):
                raise BadRequestException("One of the chosen items no longer exists")

    async def create_offer(self, p: OfferCreate) -> dict:
        await self._check_offer(p.scope, p.target_ids, p.kind, p.value)
        if p.starts_at and p.ends_at and p.ends_at <= p.starts_at:
            raise BadRequestException("The end date must be after the start date")
        doc = {**p.model_dump(), "is_deleted": False, "created_at": now(), "updated_at": now()}
        res = await self.db.shop_offers.insert_one(doc)
        return serialize_doc(await self.db.shop_offers.find_one({"_id": res.inserted_id}))

    async def update_offer(self, oid: str, p: OfferUpdate) -> dict:
        cur = await self.db.shop_offers.find_one({"_id": _oid(oid, "Offer"), "is_deleted": {"$ne": True}})
        if not cur:
            raise NotFoundException("Offer not found")
        data = {k: v for k, v in p.model_dump(exclude_unset=True).items()}
        merged = {**cur, **data}
        await self._check_offer(merged["scope"], merged.get("target_ids") or [], merged["kind"], float(merged["value"]))
        if _aware(merged.get("starts_at")) and _aware(merged.get("ends_at")) and _aware(merged["ends_at"]) <= _aware(merged["starts_at"]):
            raise BadRequestException("The end date must be after the start date")
        data["updated_at"] = now()
        row = await self.db.shop_offers.find_one_and_update({"_id": cur["_id"]}, {"$set": data}, return_document=ReturnDocument.AFTER)
        return serialize_doc(row)

    async def delete_offer(self, oid: str) -> None:
        res = await self.db.shop_offers.update_one({"_id": _oid(oid, "Offer"), "is_deleted": {"$ne": True}}, {"$set": {"is_deleted": True, "updated_at": now()}})
        if not res.matched_count:
            raise NotFoundException("Offer not found")

    # ── products (admin)
    async def _check_refs(self, category_id: Optional[str], related_ids: Optional[list[str]], self_id: Optional[str] = None) -> None:
        if category_id and not await self.db.shop_categories.find_one({"_id": _oid(category_id, "Category"), "is_deleted": {"$ne": True}}):
            raise BadRequestException("That category no longer exists")
        if related_ids:
            ids = [i for i in related_ids if i != self_id]
            if any(not ObjectId.is_valid(i) for i in ids) or await self.db.shop_products.count_documents({"_id": {"$in": [ObjectId(i) for i in ids]}, "is_deleted": {"$ne": True}}) != len(set(ids)):
                raise BadRequestException("One of the suggested products no longer exists")

    async def _check_content_source(self, source_id: Optional[str], self_id: Optional[str] = None) -> None:
        """`shares_content_from` must point directly at a size that is itself a root — not another
        size that's sharing too — so every lookup is one hop, with no chains or cycles to resolve."""
        if not source_id:
            return
        if source_id == self_id:
            raise BadRequestException("A product can't share content from itself")
        if not ObjectId.is_valid(source_id) or not (src := await self.db.shop_products.find_one({"_id": ObjectId(source_id), "is_deleted": {"$ne": True}})):
            raise BadRequestException("That product no longer exists")
        if src.get("shares_content_from"):
            raise BadRequestException(f"\"{src['name']}\" already shares its own content from another size — point to that one instead")

    async def _unique_slug(self, name: str, exclude_id: Optional[str] = None) -> str:
        base = slugify(name) or "product"
        slug, n = base, 1
        while True:
            clash = await self.db.shop_products.find_one({"slug": slug, "is_deleted": {"$ne": True}}, {"_id": 1})
            if not clash or str(clash["_id"]) == exclude_id:
                return slug
            n += 1
            slug = f"{base}-{n}"

    async def create_product(self, p: ProductCreate, actor_id: str) -> dict:
        if p.mrp is not None and p.mrp < p.price:
            raise BadRequestException("The struck-through price (MRP) cannot be lower than the selling price")
        await self._check_refs(p.category_id, p.related_ids)
        await self._check_content_source(p.shares_content_from)
        doc = p.model_dump()
        _sync_media(doc)
        doc["name"] = p.name.strip()
        doc["slug"] = await self._unique_slug(p.name)
        sku = (p.sku or "").strip().upper() or f"BLS-{secrets.token_hex(3).upper()}"
        if await self.db.shop_products.find_one({"sku": sku, "is_deleted": {"$ne": True}}, {"_id": 1}):
            raise ConflictException("Another product already uses this SKU")
        doc.update({"sku": sku, "rating_avg": 0, "rating_count": 0, "is_deleted": False, "created_at": now(), "updated_at": now()})
        res = await self.db.shop_products.insert_one(doc)
        if p.stock_qty:
            await self._move(res.inserted_id, p.stock_qty, "restock", "Opening stock", actor_id, p.stock_qty)
        return serialize_doc(await self.db.shop_products.find_one({"_id": res.inserted_id}))

    async def update_product(self, pid: str, p: ProductUpdate) -> dict:
        cur = await self.db.shop_products.find_one({"_id": _oid(pid, "Product"), "is_deleted": {"$ne": True}})
        if not cur:
            raise NotFoundException("Product not found")
        data = p.model_dump(exclude_unset=True)
        if "name" in data and data["name"] is not None:
            data["name"] = data["name"].strip()
            data["slug"] = await self._unique_slug(data["name"], pid) if slugify(data["name"]) != cur.get("slug") else cur["slug"]
        if "sku" in data:
            sku = (data["sku"] or "").strip().upper()
            if not sku:
                data.pop("sku")
            else:
                data["sku"] = sku
                clash = await self.db.shop_products.find_one({"sku": sku, "is_deleted": {"$ne": True}}, {"_id": 1})
                if clash and str(clash["_id"]) != pid:
                    raise ConflictException("Another product already uses this SKU")
        price = float(data.get("price") or cur["price"])
        mrp = data["mrp"] if "mrp" in data else cur.get("mrp")
        if mrp and mrp < price:
            raise BadRequestException("The struck-through price (MRP) cannot be lower than the selling price")
        if "mrp" in data and not data["mrp"]:
            data["mrp"] = None
        await self._check_refs(data.get("category_id"), data.get("related_ids"), pid)
        if "shares_content_from" in data:
            await self._check_content_source(data["shares_content_from"], pid)
        _sync_media(data, cur)
        data = {k: v for k, v in data.items() if v is not None or k in {"mrp", "length_cm", "width_cm", "height_cm", "hsn_code", "category_id", "option_group", "return_days", "replace_days", "shares_content_from"}}
        data["updated_at"] = now()
        row = await self.db.shop_products.find_one_and_update({"_id": cur["_id"]}, {"$set": data}, return_document=ReturnDocument.AFTER)
        return serialize_doc(row)

    async def duplicate_product(self, pid: str, actor_id: str) -> dict:
        """A copy to start from: hidden, no stock, new SKU and slug, same photos and details."""
        src = await self.db.shop_products.find_one({"_id": _oid(pid, "Product"), "is_deleted": {"$ne": True}})
        if not src:
            raise NotFoundException("Product not found")
        keep = {k: v for k, v in src.items() if k not in {"_id", "slug", "sku", "stock_qty", "rating_avg", "rating_count", "created_at", "updated_at", "is_active", "is_featured", "name", "shares_content_from"}}
        name = f"{src['name']} (Copy)"[:120]
        doc = {**keep, "name": name, "slug": await self._unique_slug(name), "sku": f"BLS-{secrets.token_hex(3).upper()}", "stock_qty": 0, "is_active": False, "is_featured": False,
               "rating_avg": 0, "rating_count": 0, "is_deleted": False, "created_at": now(), "updated_at": now()}
        res = await self.db.shop_products.insert_one(doc)
        return serialize_doc(await self.db.shop_products.find_one({"_id": res.inserted_id}))

    async def bulk_products(self, ids: list[str], action: str) -> int:
        """Show, hide or delete several products at once. Returns how many changed."""
        id_strs = list(dict.fromkeys(ids))
        oids = [_oid(i, "Product") for i in id_strs]
        if action == "delete":
            # A size still shared-from by a product OUTSIDE this batch would be left pointing at
            # nothing — leave that one alone (it survives); one sharing from one another in the
            # same batch both leave together, which is fine, nothing is left dangling.
            refs = await self.db.shop_products.find({"shares_content_from": {"$in": id_strs}, "is_deleted": {"$ne": True}}, {"shares_content_from": 1}).to_list(1000)
            still_needed = {r["shares_content_from"] for r in refs if str(r["_id"]) not in id_strs}
            oids = [o for o in oids if str(o) not in still_needed]
        flt = {"_id": {"$in": oids}, "is_deleted": {"$ne": True}}
        patch = {"is_active": True} if action == "show" else {"is_active": False} if action == "hide" else {"is_deleted": True, "is_active": False}
        res = await self.db.shop_products.update_many(flt, {"$set": {**patch, "updated_at": now()}})
        return res.modified_count

    async def export_products(self) -> list[dict]:
        cats = {str(c["_id"]): c["name"] for c in await self.db.shop_categories.find({"is_deleted": {"$ne": True}}).to_list(500)}
        rows = await self.db.shop_products.find({"is_deleted": {"$ne": True}}).sort([("display_order", 1), ("created_at", -1)]).to_list(5000)
        return [{"SKU": r.get("sku"), "Name": r["name"], "Category": cats.get(str(r.get("category_id")), ""), "Pack Size": r.get("size_label", ""), "Price": _num(r["price"]), "MRP": _num(r.get("mrp")) if r.get("mrp") else "", "Stock": r.get("stock_qty", 0) if r.get("track_stock", True) else "Not tracked",
                 "Low Stock Alert": r.get("low_stock_threshold", 0), "Visible": "Yes" if r.get("is_active") else "No", "GST %": r.get("gst_rate", 0), "HSN": r.get("hsn_code") or "", "Weight (g)": r.get("weight_grams", ""), "Rating": r.get("rating_avg", 0), "Reviews": r.get("rating_count", 0)} for r in rows]

    async def delete_product(self, pid: str) -> None:
        if await self.db.shop_products.find_one({"shares_content_from": pid, "is_deleted": {"$ne": True}}, {"_id": 1}):
            raise ConflictException("Other sizes still share their content from this product — point them elsewhere first")
        res = await self.db.shop_products.update_one({"_id": _oid(pid, "Product"), "is_deleted": {"$ne": True}}, {"$set": {"is_deleted": True, "is_active": False, "updated_at": now()}})
        if not res.matched_count:
            raise NotFoundException("Product not found")

    async def admin_list_products(self, q: str = "", category_id: str = "", status: str = "", page: int = 1, page_size: int = 20) -> tuple[list[dict], int]:
        f: dict = {"is_deleted": {"$ne": True}}
        if q.strip():
            rx = re.escape(q.strip())
            f["$or"] = [{"name": {"$regex": rx, "$options": "i"}}, {"sku": {"$regex": rx, "$options": "i"}}]
        if category_id:
            f["category_id"] = category_id
        if status == "active":
            f["is_active"] = True
        elif status == "hidden":
            f["is_active"] = False
        elif status == "out":
            f.update({"track_stock": {"$ne": False}, "stock_qty": {"$lte": 0}})
        elif status == "low":
            f["$expr"] = {"$and": [{"$ne": ["$track_stock", False]}, {"$gt": ["$stock_qty", 0]}, {"$lte": ["$stock_qty", "$low_stock_threshold"]}]}
        total = await self.db.shop_products.count_documents(f)
        rows = await self.db.shop_products.find(f).sort([("display_order", 1), ("created_at", -1)]).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
        sources = await self._content_sources(rows)
        siblings = await self._siblings_by_group(rows)
        out = serialize_list(rows)
        for doc, row in zip(out, rows):
            self._attach_content_preview(doc, row, sources)
            group = (row.get("option_group") or "").strip().lower()
            doc["siblings"] = [s for s in siblings.get(group, []) if s["id"] != str(row["_id"])] if group else []
        return out, total

    def _attach_content_preview(self, doc: dict, row: dict, sources: dict[str, dict]) -> None:
        """What this product would show if it shared content (the admin editor's greyed preview)
        and a ready-to-use thumbnail — resolved for display, without touching the row's own
        (possibly empty) fields, which the editor must still see as they really are."""
        src = sources.get(row.get("shares_content_from")) if row.get("shares_content_from") else None
        doc["shared_content"] = {f: src.get(f) for f in SHARED_CONTENT_FIELDS} if src else None
        doc["shares_content_from_name"] = src.get("name") if src else None
        own_images = row.get("images") or []
        doc["thumbnail"] = own_images[0] if own_images else ((src.get("images") or [None])[0] if src else None)

    async def _siblings_by_group(self, rows: list[dict]) -> dict[str, list[dict]]:
        """Other products sharing a pack-size group with any of these rows — for the admin list's
        "Also comes in" links, so sizes of the same product don't scatter through the list unlinked."""
        groups = {(r.get("option_group") or "").strip().lower() for r in rows if (r.get("option_group") or "").strip()}
        if not groups:
            return {}
        all_grouped = await self.db.shop_products.find({"option_group": {"$ne": None}, "is_deleted": {"$ne": True}}, {"name": 1, "size_label": 1, "option_group": 1}).to_list(2000)
        by_group: dict[str, list[dict]] = {}
        for p in all_grouped:
            g = (p.get("option_group") or "").strip().lower()
            if g in groups:
                by_group.setdefault(g, []).append({"id": str(p["_id"]), "name": p["name"], "size_label": p.get("size_label", "")})
        return by_group

    async def admin_get_product(self, pid: str) -> dict:
        row = await self.db.shop_products.find_one({"_id": _oid(pid, "Product"), "is_deleted": {"$ne": True}})
        if not row:
            raise NotFoundException("Product not found")
        doc = serialize_doc(row)
        sources = await self._content_sources([row])
        self._attach_content_preview(doc, row, sources)
        return doc

    # ── stock
    async def _move(self, product_id: ObjectId, delta: int, reason: str, note: str, actor_id: Optional[str], qty_after: int, ref: Optional[str] = None) -> None:
        await self.db.shop_stock_moves.insert_one({"product_id": str(product_id), "delta": delta, "reason": reason, "note": note, "by": actor_id, "qty_after": qty_after, "ref": ref, "created_at": now()})

    async def adjust_stock(self, pid: str, p: StockAdjust, actor_id: str) -> dict:
        oid = _oid(pid, "Product")
        flt: dict = {"_id": oid, "is_deleted": {"$ne": True}}
        if p.delta < 0:
            flt["stock_qty"] = {"$gte": -p.delta}  # atomic: never goes below zero, even with two admins at once
        row = await self.db.shop_products.find_one_and_update(flt, {"$inc": {"stock_qty": p.delta}, "$set": {"updated_at": now()}}, return_document=ReturnDocument.AFTER)
        if not row:
            if await self.db.shop_products.find_one({"_id": oid, "is_deleted": {"$ne": True}}, {"_id": 1}):
                raise ConflictException("Not enough stock to remove that many")
            raise NotFoundException("Product not found")
        await self._move(oid, p.delta, p.reason, p.note.strip(), actor_id, int(row["stock_qty"]))
        return serialize_doc(row)

    async def stock_moves(self, pid: str, limit: int = 100) -> list[dict]:
        _oid(pid, "Product")
        return serialize_list(await self.db.shop_stock_moves.find({"product_id": pid}).sort("created_at", -1).to_list(limit))

    async def summary(self) -> dict:
        base = {"is_deleted": {"$ne": True}}
        tracked = {**base, "track_stock": {"$ne": False}}
        pending = await self.db.shop_reviews.count_documents({"status": "pending", "is_deleted": {"$ne": True}})
        low = await self.db.shop_products.count_documents({**tracked, "stock_qty": {"$gt": 0}, "$expr": {"$lte": ["$stock_qty", "$low_stock_threshold"]}})
        value = await self.db.shop_products.aggregate([{"$match": tracked}, {"$group": {"_id": None, "v": {"$sum": {"$multiply": ["$stock_qty", "$price"]}}}}]).to_list(1)
        return {
            "products": await self.db.shop_products.count_documents(base),
            "active": await self.db.shop_products.count_documents({**base, "is_active": True}),
            "out_of_stock": await self.db.shop_products.count_documents({**tracked, "stock_qty": {"$lte": 0}}),
            "low_stock": low,
            "pending_reviews": pending,
            "stock_value": round(value[0]["v"]) if value else 0,
        }

    # ── storefront (public)
    async def storefront_list(self, q: str = "", category: str = "", sort: str = "popular", min_price: float = 0, max_price: float = 0, in_stock: bool = False, featured: bool = False, page: int = 1, page_size: int = 24) -> tuple[list[dict], int]:
        f: dict = {"is_deleted": {"$ne": True}, "is_active": True}
        if category:
            cat = await self.db.shop_categories.find_one({"slug": category, "is_deleted": {"$ne": True}, "is_active": True})
            f["category_id"] = str(cat["_id"]) if cat else "__none__"
        if q.strip():
            rx = re.escape(q.strip())
            f["$or"] = [{"name": {"$regex": rx, "$options": "i"}}, {"short_description": {"$regex": rx, "$options": "i"}}, {"tags": {"$regex": rx, "$options": "i"}}]
        if min_price or max_price:
            f["price"] = {**({"$gte": min_price} if min_price else {}), **({"$lte": max_price} if max_price else {})}
        if in_stock:
            f["$and"] = [{"$or": [{"track_stock": False}, {"stock_qty": {"$gt": 0}}]}]
        if featured:
            f["is_featured"] = True
        order = {"price-asc": [("price", 1)], "price-desc": [("price", -1)], "newest": [("created_at", -1)], "rating": [("rating_avg", -1), ("rating_count", -1)]}.get(sort, [("is_featured", -1), ("display_order", 1), ("created_at", -1)])
        total = await self.db.shop_products.count_documents(f)
        rows = await self.db.shop_products.find(f).sort(order).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
        offers = await self._live_offers()
        cats = {str(c["_id"]): c for c in await self.db.shop_categories.find({"is_deleted": {"$ne": True}}).to_list(200)}
        sources = await self._content_sources(rows)
        return [public_product(r, offers, cats.get(str(r.get("category_id"))), sources.get(r.get("shares_content_from"))) for r in rows], total

    async def _content_sources(self, rows: list[dict]) -> dict[str, dict]:
        """Batch-fetch the products named in these rows' `shares_content_from`, keyed by id string."""
        ids = {r["shares_content_from"] for r in rows if r.get("shares_content_from") and ObjectId.is_valid(r["shares_content_from"])}
        if not ids:
            return {}
        srcs = await self.db.shop_products.find({"_id": {"$in": [ObjectId(i) for i in ids]}}).to_list(len(ids))
        return {str(s["_id"]): s for s in srcs}

    async def storefront_get(self, slug: str) -> dict:
        row = await self.db.shop_products.find_one({"slug": slug, "is_deleted": {"$ne": True}, "is_active": True})
        if not row:
            raise NotFoundException("Product not found")
        offers = await self._live_offers()
        cat = await self.db.shop_categories.find_one({"_id": ObjectId(row["category_id"])}) if row.get("category_id") and ObjectId.is_valid(row["category_id"]) else None
        sources = await self._content_sources([row])
        doc = public_product(row, offers, cat, sources.get(row.get("shares_content_from")))
        # Suggestions: the ones the admin picked, then more from the same category.
        picked = [ObjectId(i) for i in row.get("related_ids") or [] if ObjectId.is_valid(i)]
        rel = await self.db.shop_products.find({"_id": {"$in": picked}, "is_deleted": {"$ne": True}, "is_active": True}).to_list(8) if picked else []
        if len(rel) < 4 and row.get("category_id"):
            have = {r["_id"] for r in rel} | {row["_id"]}
            more = await self.db.shop_products.find({"category_id": row["category_id"], "_id": {"$nin": list(have)}, "is_deleted": {"$ne": True}, "is_active": True}).limit(4 - len(rel)).to_list(4)
            rel += more
        rel_sources = await self._content_sources(rel)
        doc["related"] = [public_product(r, offers, cat, rel_sources.get(r.get("shares_content_from"))) for r in rel]
        doc["options"] = await self._options(row, offers)
        cfg = await self.get_settings()
        for k in ("return_days", "replace_days"):  # the product's own window, else the shop's
            doc[k] = row[k] if row.get(k) is not None else cfg.get(k)
        return doc

    async def _options(self, row: dict, offers: list[dict]) -> list[dict]:
        """Other pack sizes of the same product (same option group), for the size chips on the product page. Empty when there is only one."""
        group = (row.get("option_group") or "").strip()
        if not group:
            return []
        rows = await self.db.shop_products.find({"option_group": {"$regex": f"^{re.escape(group)}$", "$options": "i"}, "is_deleted": {"$ne": True}, "is_active": True}).sort([("price", 1)]).to_list(12)
        if len(rows) < 2:
            return []
        out = []
        for r in rows:
            offer, final = best_offer(r, offers)
            qty = int(r.get("stock_qty") or 0)
            out.append({"id": str(r["_id"]), "slug": r["slug"], "label": r.get("size_label") or r["name"], "price": final if offer else round(float(r["price"])), "mrp": round(float(r["mrp"])) if r.get("mrp") else None,
                        "in_stock": (qty > 0) if r.get("track_stock", True) else True, "current": r["_id"] == row["_id"]})
        return out

    # ── reviews
    async def _refresh_rating(self, product_id: str) -> None:
        agg = await self.db.shop_reviews.aggregate([{"$match": {"product_id": product_id, "status": "approved", "is_deleted": {"$ne": True}}}, {"$group": {"_id": None, "avg": {"$avg": "$rating"}, "n": {"$sum": 1}}}]).to_list(1)
        avg, n = (round(agg[0]["avg"], 1), agg[0]["n"]) if agg else (0, 0)
        await self.db.shop_products.update_one({"_id": ObjectId(product_id)}, {"$set": {"rating_avg": avg, "rating_count": n}})

    async def list_reviews(self, product_id: str) -> list[dict]:
        rows = await self.db.shop_reviews.find({"product_id": product_id, "status": "approved", "is_deleted": {"$ne": True}}).sort("created_at", -1).to_list(100)
        return [{"id": str(r["_id"]), "name": r["reviewer_name"], "rating": r["rating"], "title": r.get("title", ""), "body": r.get("body", ""), "verified": bool(r.get("verified_purchase")), "reply": r.get("admin_reply"), "created_at": r["created_at"]} for r in rows]

    async def _received(self, user_id: str, pid: str) -> bool:
        """True when a delivered order of this customer holds the product (as a line, or inside a combo)."""
        row = await self.db.shop_orders.find_one(
            {"customer_id": user_id, "status": "delivered", "$or": [
                {"items": {"$elemMatch": {"kind": "product", "id": pid}}},
                {"items.components.product_id": pid},
            ]},
            {"_id": 1},
        )
        return bool(row)

    async def review_status(self, slug: str, user_id: str) -> dict:
        """What the product page shows a signed-in customer: the review form, or why not."""
        prod = await self.db.shop_products.find_one({"slug": slug, "is_deleted": {"$ne": True}, "is_active": True}, {"_id": 1})
        if not prod:
            raise NotFoundException("Product not found")
        pid = str(prod["_id"])
        if await self.db.shop_reviews.find_one({"product_id": pid, "user_id": user_id, "is_deleted": {"$ne": True}}, {"_id": 1}):
            return {"can_review": False, "reason": "already_reviewed"}
        if not await self._received(user_id, pid):
            return {"can_review": False, "reason": "not_delivered"}
        return {"can_review": True, "reason": None}

    async def customer_review(self, slug: str, user: dict, p: ReviewCreate) -> dict:
        prod = await self.db.shop_products.find_one({"slug": slug, "is_deleted": {"$ne": True}, "is_active": True})
        if not prod:
            raise NotFoundException("Product not found")
        pid = str(prod["_id"])
        if not await self._received(str(user["_id"]), pid):
            raise BadRequestException("Only customers who received this product can review it")
        if await self.db.shop_reviews.find_one({"product_id": pid, "user_id": str(user["_id"]), "is_deleted": {"$ne": True}}, {"_id": 1}):
            raise ConflictException("You have already reviewed this product")
        doc = {"product_id": pid, "user_id": str(user["_id"]), "reviewer_name": (user.get("full_name") or "Customer").split()[0], **p.model_dump(), "status": "pending", "verified_purchase": True, "source": "customer", "is_deleted": False, "created_at": now(), "updated_at": now()}
        res = await self.db.shop_reviews.insert_one(doc)
        return serialize_doc(await self.db.shop_reviews.find_one({"_id": res.inserted_id}))

    async def admin_add_review(self, pid: str, p: AdminReviewCreate) -> dict:
        _oid(pid, "Product")
        if not await self.db.shop_products.find_one({"_id": ObjectId(pid), "is_deleted": {"$ne": True}}, {"_id": 1}):
            raise NotFoundException("Product not found")
        doc = {"product_id": pid, "user_id": None, "reviewer_name": p.reviewer_name.strip(), "rating": p.rating, "title": p.title, "body": p.body, "status": "approved", "verified_purchase": False, "source": "admin", "is_deleted": False, "created_at": now(), "updated_at": now()}
        res = await self.db.shop_reviews.insert_one(doc)
        await self._refresh_rating(pid)
        return serialize_doc(await self.db.shop_reviews.find_one({"_id": res.inserted_id}))

    async def admin_list_reviews(self, status: str = "", product_id: str = "", page: int = 1, page_size: int = 20) -> tuple[list[dict], int]:
        f: dict = {"is_deleted": {"$ne": True}}
        if status:
            f["status"] = status
        if product_id:
            f["product_id"] = product_id
        total = await self.db.shop_reviews.count_documents(f)
        rows = await self.db.shop_reviews.find(f).sort("created_at", -1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
        names = {str(p["_id"]): p["name"] for p in await self.db.shop_products.find({"_id": {"$in": [ObjectId(r["product_id"]) for r in rows]}}, {"name": 1}).to_list(page_size)} if rows else {}
        out = serialize_list(rows)
        for d in out:
            d["product_name"] = names.get(d["product_id"], "")
        return out, total

    async def moderate_review(self, rid: str, p: ReviewModerate) -> dict:
        data = {k: v for k, v in p.model_dump(exclude_unset=True).items() if v is not None}
        if not data:
            raise BadRequestException("Nothing to change")
        data["updated_at"] = now()
        row = await self.db.shop_reviews.find_one_and_update({"_id": _oid(rid, "Review"), "is_deleted": {"$ne": True}}, {"$set": data}, return_document=ReturnDocument.AFTER)
        if not row:
            raise NotFoundException("Review not found")
        await self._refresh_rating(row["product_id"])
        return serialize_doc(row)

    async def delete_review(self, rid: str) -> None:
        row = await self.db.shop_reviews.find_one_and_update({"_id": _oid(rid, "Review"), "is_deleted": {"$ne": True}}, {"$set": {"is_deleted": True, "updated_at": now()}})
        if not row:
            raise NotFoundException("Review not found")
        await self._refresh_rating(row["product_id"])

    # ── settings
    async def get_settings(self) -> dict:
        row = await self.db.shop_settings.find_one({"_id": "main"}) or {}
        return {**DEFAULT_SETTINGS, **{k: v for k, v in row.items() if k != "_id"}}

    async def update_settings(self, p: ShopSettingsUpdate) -> dict:
        data = {k: v for k, v in p.model_dump(exclude_unset=True).items()}
        if data.get("gstin"):
            data["gstin"] = data["gstin"].strip().upper()
            if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d]", data["gstin"]):
                raise BadRequestException("That does not look like a valid GSTIN")
        elif "gstin" in data:
            data["gstin"] = None
        if "invoice_prefix" in data and data["invoice_prefix"]:
            data["invoice_prefix"] = re.sub(r"[^A-Z0-9]", "", data["invoice_prefix"].upper()) or "BLS"
        if data.get("delivery_states") is not None:
            data["delivery_states"] = [x for x in dict.fromkeys(data["delivery_states"]) if x in STATES]
        data = {k: v for k, v in data.items() if v is not None or k in ("gstin", "return_days", "replace_days")}
        if "pickup_location_name" in data:
            data["pickup_location_name"] = data["pickup_location_name"].strip()
        merged = {**await self.get_settings(), **data}
        if merged.get("courier_auto_book") and not merged.get("pickup_location_name"):
            raise BadRequestException("Add your Delhivery pickup location name before switching on automatic booking")
        data["updated_at"] = now()
        await self.db.shop_settings.update_one({"_id": "main"}, {"$set": data}, upsert=True)
        return await self.get_settings()

    async def public_settings(self) -> dict:
        s = await self.get_settings()
        out = {k: s[k] for k in ("shipping_fee", "free_shipping_above", "cod_enabled", "cod_fee", "returns_note", "return_days", "replace_days", "cancel_fee")}
        out["delivery_states"] = effective_states(s.get("delivery_states"))
        return out


async def backfill_cod_allowed(db) -> int:
    """Boot task (2026-12-15): every product predating the per-product COD toggle defaults to
    allowed — customers could already pay COD for it (subject to the shop-wide setting), so nothing
    changes for anyone until the admin turns it off for a specific product. Idempotent."""
    res = await db.shop_products.update_many({"cod_allowed": {"$exists": False}}, {"$set": {"cod_allowed": True}})
    return res.modified_count
