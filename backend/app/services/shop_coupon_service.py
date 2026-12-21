"""Shop coupons (promo codes).

HOW A COUPON COMBINES WITH THE OTHER DISCOUNTS (it STACKS, in this order):
  1. product offers (already in each line's unit price),
  2. the cart-level offer ("spend X, get Y off"),
  3. the coupon, worked out on the eligible lines' amount AFTER their share of the cart-level offer.
The coupon never takes more than the eligible amount, never more than `max_discount` (percent codes), and always leaves the items at
least Rs 1. Shipping and the free-shipping rule are decided BEFORE the coupon, so using a code never makes shipping appear.
The browser only sends the code; the discount is always computed here from the database.

A coupon is "redeemed" atomically when the order is created (total and per-customer limits are claimed in one update) and released
when the order is cancelled or expires unpaid, so a used code is not wasted. Per-customer use is also counted from shop_orders for
the friendly error at quote time.
"""
import re
from datetime import datetime
from typing import Any, Optional
from zoneinfo import ZoneInfo

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.exceptions import BadRequestException, ConflictException, NotFoundException
from app.schemas.shop_schema import CouponCreate, CouponUpdate
from app.services.shop_catalog_service import now, offer_is_live, _aware, offer_covers
from app.utils.serializers import serialize_doc

IST = ZoneInfo("Asia/Kolkata")
MAX_PERCENT = 90


def norm_code(code: Optional[str]) -> str:
    return (code or "").strip().upper()


def _oid(value: str) -> ObjectId:
    if not isinstance(value, str) or not ObjectId.is_valid(value):
        raise NotFoundException("Coupon not found")
    return ObjectId(value)


def _day(dt: datetime) -> str:
    return _aware(dt).astimezone(IST).strftime("%d %b %Y").lstrip("0")


def coupon_state(c: dict, at: Optional[datetime] = None) -> str:
    """off | scheduled | expired | used_up | live"""
    at = at or now()
    if not c.get("is_active", True):
        return "off"
    start, end = _aware(c.get("starts_at")), _aware(c.get("ends_at"))
    if start and at < start:
        return "scheduled"
    if end and at > end:
        return "expired"
    if c.get("total_limit") and int(c.get("used_count") or 0) >= int(c["total_limit"]):
        return "used_up"
    return "live"


def rule_text(c: dict, names: Optional[list[str]] = None) -> str:
    """The rule in plain words for customers, e.g. '10% off up to Rs 150 on orders above Rs 999. Valid till 31 Dec 2026.'"""
    val = float(c["value"])
    val_s = f"{val:g}"
    if c.get("kind") == "percent":
        what = f"{val_s}% off" + (f" up to ₹{float(c['max_discount']):g}" if c.get("max_discount") else "")
    else:
        what = f"Flat ₹{val_s} off"
    where = ""
    if c.get("scope") == "category":
        where = " on " + (", ".join(names[:3]) if names else "selected categories")
    elif c.get("scope") == "product":
        where = " on " + (", ".join(names[:3]) + (" and more" if len(names) > 3 else "") if names else "selected products")
    minimum = f" when you spend ₹{float(c['min_cart_value']):g} or more" if float(c.get("min_cart_value") or 0) > 0 else ""
    text = f"{what}{where}{minimum}."
    if c.get("ends_at"):
        text += f" Valid till {_day(c['ends_at'])}."
    if c.get("per_user_limit"):
        text += " One use per customer." if int(c["per_user_limit"]) == 1 else f" Up to {int(c['per_user_limit'])} uses per customer."
    return text


class ShopCouponService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db

    # ───────────── admin ─────────────
    async def _check(self, merged: dict) -> None:
        if merged["kind"] == "percent" and float(merged["value"]) > MAX_PERCENT:
            raise BadRequestException(f"A percentage coupon can be at most {MAX_PERCENT}%")
        if merged["kind"] == "flat" and merged.get("max_discount"):
            raise BadRequestException("A maximum discount only applies to percentage coupons")
        if merged["scope"] != "all":
            ids = merged.get("target_ids") or []
            if not ids:
                raise BadRequestException("Pick the products or categories this coupon applies to")
            coll = self.db.shop_products if merged["scope"] == "product" else self.db.shop_categories
            if any(not ObjectId.is_valid(i) for i in ids) or await coll.count_documents({"_id": {"$in": [ObjectId(i) for i in ids]}, "is_deleted": {"$ne": True}}) != len(set(ids)):
                raise BadRequestException("One of the chosen items no longer exists")
        else:
            merged["target_ids"] = []
        s, e = _aware(merged.get("starts_at")), _aware(merged.get("ends_at"))
        if s and e and e <= s:
            raise BadRequestException("The end date must be after the start date")

    async def _view(self, c: dict) -> dict:
        out = serialize_doc(c)
        out["state"] = coupon_state(c)
        out["used_count"] = int(c.get("used_count") or 0)
        out.pop("uses", None)
        out["rule_text"] = rule_text(c, await self._target_names(c))
        return out

    async def _target_names(self, c: dict) -> list[str]:
        ids = [ObjectId(i) for i in c.get("target_ids") or [] if ObjectId.is_valid(i)]
        if c.get("scope") == "all" or not ids:
            return []
        if c["scope"] == "product":
            rows = await self.db.shop_products.find({"_id": {"$in": ids}}, {"name": 1}).to_list(60)
            return [r["name"] for r in rows]
        rows = await self.db.shop_categories.find({"_id": {"$in": ids}}, {"name": 1}).to_list(60)
        return [r["name"] for r in rows]

    async def admin_list(self) -> list[dict]:
        rows = await self.db.shop_coupons.find({"is_deleted": {"$ne": True}}).sort("created_at", -1).to_list(300)
        return [await self._view(r) for r in rows]

    async def create(self, p: CouponCreate) -> dict:
        data = p.model_dump()
        data["code"] = norm_code(data["code"])
        await self._check(data)
        if await self.db.shop_coupons.find_one({"code": data["code"], "is_deleted": {"$ne": True}}):
            raise ConflictException("That coupon code already exists")
        doc = {**data, "used_count": 0, "uses": {}, "is_deleted": False, "created_at": now(), "updated_at": now()}
        try:
            res = await self.db.shop_coupons.insert_one(doc)
        except DuplicateKeyError as exc:
            raise ConflictException("That coupon code already exists") from exc
        return await self._view(await self.db.shop_coupons.find_one({"_id": res.inserted_id}))

    async def update(self, cid: str, p: CouponUpdate) -> dict:
        cur = await self.db.shop_coupons.find_one({"_id": _oid(cid), "is_deleted": {"$ne": True}})
        if not cur:
            raise NotFoundException("Coupon not found")
        data = p.model_dump(exclude_unset=True)
        if "code" in data:
            data["code"] = norm_code(data["code"])
            if data["code"] != cur["code"] and (cur.get("used_count") or 0) > 0:
                raise BadRequestException("A coupon that was already used can't change its code - switch it off and add a new one")
            if await self.db.shop_coupons.find_one({"code": data["code"], "_id": {"$ne": cur["_id"]}, "is_deleted": {"$ne": True}}):
                raise ConflictException("That coupon code already exists")
        for k in ("total_limit", "per_user_limit", "max_discount"):
            if k in data and not data[k]:
                data[k] = None
        merged = {**cur, **data}
        await self._check(merged)
        data["target_ids"] = merged.get("target_ids") or []
        data["updated_at"] = now()
        try:
            row = await self.db.shop_coupons.find_one_and_update({"_id": cur["_id"]}, {"$set": data}, return_document=ReturnDocument.AFTER)
        except DuplicateKeyError as exc:
            raise ConflictException("That coupon code already exists") from exc
        return await self._view(row)

    async def delete(self, cid: str) -> None:
        # Soft delete; the code is renamed so it can be created again, and past orders keep their own copy of code and amount.
        cur = await self.db.shop_coupons.find_one({"_id": _oid(cid), "is_deleted": {"$ne": True}})
        if not cur:
            raise NotFoundException("Coupon not found")
        await self.db.shop_coupons.update_one({"_id": cur["_id"]}, {"$set": {"is_deleted": True, "is_active": False, "code": f"{cur['code']}~deleted~{cid}", "updated_at": now()}})

    # ───────────── public ─────────────
    async def public_list(self) -> list[dict]:
        rows = await self.db.shop_coupons.find({"is_deleted": {"$ne": True}, "is_active": True, "is_public": True}).sort("created_at", -1).to_list(100)
        out = []
        for c in rows:
            if coupon_state(c) != "live":
                continue
            out.append({"id": str(c["_id"]), "code": c["code"], "title": c["title"], "kind": c["kind"], "value": c["value"], "max_discount": c.get("max_discount"), "min_cart_value": c.get("min_cart_value") or 0,
                        "ends_at": c.get("ends_at"), "rule_text": rule_text(c, await self._target_names(c))})
        return serialize_doc({"items": out})["items"]

    async def for_cart(self, lines: list[dict], subtotal: int, cart_discount: int, user_id: Optional[str]) -> list[dict]:
        """Public coupons against this cart: what each saves, or why it can't be used. Usable ones first, best saving
        first; ones this customer has already used are marked `used` and come last."""
        out = []
        for c in (await self.public_list())[:30]:
            row = {"code": c["code"], "title": c["title"], "rule_text": c["rule_text"], "discount": 0, "reason": None, "used": False}
            try:
                found = await self.evaluate(c["code"], [dict(l) for l in lines], subtotal, cart_discount, user_id)  # a copy: evaluate marks the lines
                row["discount"] = found["coupon"]["discount"]
            except BadRequestException as exc:
                row["reason"], row["used"] = exc.message, exc.message == "You have already used this coupon"
            out.append(row)
        return sorted(out, key=lambda x: (x["used"], x["reason"] is not None, -x["discount"]))

    async def for_product(self, product_id: str) -> list[dict]:
        """The offers a customer can use on this product: automatic ones first, then public coupon codes."""
        product = await self.db.shop_products.find_one({"_id": ObjectId(product_id)}, {"category_id": 1})
        if not product:
            return []
        out = []
        words = {o["id"]: o for o in await self.public_offers()}
        for o in await self.db.shop_offers.find({"is_deleted": {"$ne": True}, "is_active": True}).sort("created_at", -1).to_list(100):
            shown = words.get(str(o["_id"]))
            if shown and offer_covers(o, product):
                out.append({"kind": "offer", "code": None, "title": o["title"], "text": shown["rule_text"]})
        rules = {c["code"]: c["rule_text"] for c in await self.public_list()}
        for c in await self.db.shop_coupons.find({"is_deleted": {"$ne": True}, "is_active": True, "is_public": True}).sort("created_at", -1).to_list(100):
            if c["code"] in rules and offer_covers(c, product):
                out.append({"kind": "coupon", "code": c["code"], "title": c["title"], "text": rules[c["code"]]})
        return out[:8]

    async def public_offers(self) -> list[dict]:
        """Automatic discounts (no code needed) in plain words, for the Offers sheet."""
        rows = await self.db.shop_offers.find({"is_deleted": {"$ne": True}, "is_active": True}).sort("created_at", -1).to_list(100)
        out = []
        for o in rows:
            if not offer_is_live(o):
                continue
            val = f"{float(o['value']):g}"
            what = f"{val}% off" if o.get("kind") == "percent" else f"Flat ₹{val} off"
            where = ""
            if o.get("scope") != "all":
                ids = [ObjectId(i) for i in o.get("target_ids") or [] if ObjectId.is_valid(i)]
                coll = self.db.shop_products if o["scope"] == "product" else self.db.shop_categories
                names = [r["name"] for r in await coll.find({"_id": {"$in": ids}}, {"name": 1}).to_list(60)]
                where = " on " + (", ".join(names[:3]) + (" and more" if len(names) > 3 else "") if names else "selected items")
            minimum = f" when you spend ₹{float(o['min_cart_value']):g} or more" if float(o.get("min_cart_value") or 0) > 0 else ""
            text = f"{what}{where}{minimum}. Applied automatically."
            if o.get("ends_at"):
                text += f" Valid till {_day(o['ends_at'])}."
            out.append({"id": str(o["_id"]), "title": o["title"], "badge_text": o.get("badge_text") or "", "rule_text": text, "ends_at": o.get("ends_at")})
        return serialize_doc({"items": out})["items"]

    # ───────────── pricing ─────────────
    async def find_live(self, code: str) -> dict:
        row = await self.db.shop_coupons.find_one({"code": norm_code(code), "is_deleted": {"$ne": True}})
        if not row:
            raise BadRequestException("That coupon code is not valid")
        return row

    async def used_by(self, coupon_code: str, user_id: str) -> int:
        """How many of this customer's orders hold the code (cancelled orders gave it back)."""
        return await self.db.shop_orders.count_documents({"coupon_code": coupon_code, "customer_id": user_id, "status": {"$ne": "cancelled"}, "coupon_redeemed": True})

    async def evaluate(self, code: str, lines: list[dict], subtotal: int, cart_discount: int, user_id: Optional[str]) -> dict:
        """Validate the code for this cart and work out the discount. Raises BadRequestException with a plain message.
        `lines` are priced cart lines (kind/id/line_total/category_id). Returns coupon info and fills `coupon_share` on each line."""
        c = await self.find_live(code)
        state = coupon_state(c)
        if state == "off":
            raise BadRequestException("That coupon code is not valid")
        if state == "scheduled":
            raise BadRequestException(f"This coupon starts on {_day(c['starts_at'])}")
        if state == "expired":
            raise BadRequestException("This coupon has expired")
        if state == "used_up":
            raise BadRequestException("This coupon has been fully claimed")
        if user_id and c.get("per_user_limit") and await self.used_by(c["code"], user_id) >= int(c["per_user_limit"]):
            raise BadRequestException("You have already used this coupon")
        after = subtotal - cart_discount
        need = float(c.get("min_cart_value") or 0)
        if need > 0 and after < need:
            raise BadRequestException(f"Add ₹{round(need - after)} more to use {c['code']} (minimum ₹{need:g})")
        ids = {str(i) for i in c.get("target_ids") or []}
        scope = c.get("scope", "all")
        elig = [l for l in lines if scope == "all" or (l["kind"] == "product" and ((scope == "product" and l["id"] in ids) or (scope == "category" and str(l.get("category_id")) in ids)))]
        elig_total = sum(l["line_total"] for l in elig)
        if not elig_total:
            raise BadRequestException("This coupon doesn't apply to the items in your cart")
        eligible = elig_total - (cart_discount * elig_total / subtotal if subtotal else 0)
        if c["kind"] == "percent":
            d = eligible * float(c["value"]) / 100
            if c.get("max_discount"):
                d = min(d, float(c["max_discount"]))
        else:
            d = float(c["value"])
        d = int(max(0, min(round(d), int(eligible), after - 1)))
        if d <= 0:
            raise BadRequestException("This coupon doesn't apply to the items in your cart")
        left = d
        for i, l in enumerate(elig):
            share = left if i == len(elig) - 1 else min(left, round(d * l["line_total"] / elig_total))
            l["coupon_share"] = share
            left -= share
        return {"coupon": {"id": str(c["_id"]), "code": c["code"], "title": c["title"], "discount": d}, "doc": c}

    # ───────────── redeem / release ─────────────
    async def redeem(self, c: dict, user_id: str, *, force: bool = False, session=None) -> None:
        """Claim one use atomically (total and per-customer limits in the same update). force=True is for an order that was already paid."""
        flt: dict[str, Any] = {"_id": c["_id"]}
        if not force:
            flt["is_deleted"] = {"$ne": True}
            flt["is_active"] = True
            flt["$and"] = [{"$or": [{"total_limit": None}, {"$expr": {"$lt": ["$used_count", "$total_limit"]}}]}]
            if c.get("per_user_limit"):
                flt[f"uses.{user_id}"] = {"$not": {"$gte": int(c["per_user_limit"])}}
        res = await self.db.shop_coupons.update_one(flt, {"$inc": {"used_count": 1, f"uses.{user_id}": 1}}, session=session)
        if not res.matched_count:
            cur = await self.db.shop_coupons.find_one({"_id": c["_id"]}, session=session) or {}
            if cur.get("per_user_limit") and int((cur.get("uses") or {}).get(user_id, 0)) >= int(cur["per_user_limit"]):
                raise ConflictException("You have already used this coupon")
            raise ConflictException("This coupon has just been fully claimed or switched off - please remove it and try again")

    async def release(self, coupon_id: str, user_id: str, session=None) -> None:
        if not ObjectId.is_valid(coupon_id):
            return
        await self.db.shop_coupons.update_one({"_id": ObjectId(coupon_id), "used_count": {"$gt": 0}}, {"$inc": {"used_count": -1, f"uses.{user_id}": -1}}, session=session)
