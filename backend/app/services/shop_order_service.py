"""Shop orders: server-side pricing, stock held while payment is pending, Razorpay or COD, cancel + refund, status flow, sales.

Prices always come from the database (a cart from the browser only says WHAT and HOW MANY). Stock is taken atomically when the
order is created and put back if it is cancelled, expires unpaid, or is returned. A combo line is expanded into its component
products for stock. Online orders wait for payment (held for HOLD_MINUTES); COD orders are confirmed straight away.
"""
import hashlib
import hmac
import logging
import re
import secrets
from datetime import timedelta
from typing import Any, Optional

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument

from app.core.config import settings
from app.core.exceptions import BadRequestException, ConflictException, ForbiddenException, NotFoundException
from app.models.enums import NotificationType
from app.schemas.shop_schema import CartLine, OrderCancel, OrderCreate, OrderHelpCreate, OrderHelpReply, OrderStatusChange, QuoteRequest, ShipmentInfo, VerifyShopPayment
from app.services.payment_service import _covers, _expected_signature, _razorpay_client, _rzp
from app.services.shop_bundle_service import ShopBundleService
from app.services.shop_coupon_service import ShopCouponService
from app.services.delhivery_service import check_pincode
from app.services.shop_courier_service import ShopCourierService
from app.services.shop_catalog_service import ShopCatalogService, best_offer, now, offer_covers, offer_discount, offer_is_live
from app.services.shop_geo import check_destination, effective_states
from app.services.shop_invoice_service import bill_ready
from app.utils.serializers import serialize_doc, serialize_list

logger = logging.getLogger(__name__)

HOLD_MINUTES = 30
COUNTED = ("confirmed", "packed", "shipped", "delivered")  # orders that count as sales
NEXT_STATUS = {"confirmed": {"packed", "shipped"}, "packed": {"shipped"}, "shipped": {"delivered", "returned"}, "delivered": {"returned"}}
STATUS_LABEL = {"pending_payment": "Waiting For Payment", "confirmed": "Confirmed", "packed": "Packed", "shipped": "Shipped", "delivered": "Delivered", "cancelled": "Cancelled", "returned": "Returned"}


HELP_TOPIC = {"where_is_my_order": "Where Is My Order", "damaged_or_wrong": "Damaged Or Wrong Item", "return_or_replace": "Return Or Replace", "payment_or_refund": "Payment Or Refund", "other": "Something Else"}
MAX_OPEN_HELP = 3


def _shipment(p: ShipmentInfo, at=None) -> dict:
    """What the customer sees on the tracking card. A Delhivery number gets its public tracking page automatically."""
    url = p.tracking_url
    if not url and p.tracking_no and "delhivery" in p.courier.lower():
        url = f"https://www.delhivery.com/track/package/{p.tracking_no}"
    out = {"courier": p.courier, "tracking_no": p.tracking_no, "tracking_url": url, "expected_delivery": p.expected_delivery.isoformat() if p.expected_delivery else None}
    if at:
        out["shipped_at"] = at
    return out


def _zoned(value: Any) -> Any:
    """Mongo hands back some stored times as UTC without a zone suffix; say so, so every browser reads the same moment."""
    if isinstance(value, str) and "T" in value and not re.search(r"(Z|[+-]\d{2}:\d{2})$", value):
        return value + "Z"
    return value


def _oid(value: str, what: str = "Order") -> ObjectId:
    if not isinstance(value, str) or not ObjectId.is_valid(value):
        raise NotFoundException(f"{what} not found")
    return ObjectId(value)


from app.services.customer_wallet_service import in_transaction  # noqa: E402

REFUND_STALE_MINUTES = 5  # a refund still 'refunding' after this long was cut short: a retry may re-check and finish it


class ShopOrderService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.catalog = ShopCatalogService(db)
        self.bundles = ShopBundleService(db)
        self.coupons = ShopCouponService(db)

    # ───────────── pricing ─────────────
    async def price_cart(self, items: list[CartLine], payment_method: str = "online", state: Optional[str] = None, pincode: Optional[str] = None, coupon_code: Optional[str] = None, user_id: Optional[str] = None, with_coupons: bool = False) -> dict:
        merged: dict[tuple[str, str], int] = {}
        for it in items:
            merged[(it.kind, it.id)] = merged.get((it.kind, it.id), 0) + it.qty
        if any(q > 10 for q in merged.values()):
            raise BadRequestException("You can order at most 10 of one item at a time")
        cfg = await self.catalog.get_settings()
        offers = await self.catalog._live_offers()
        lines: list[dict] = []
        issues: list[dict] = []
        stock: dict[str, int] = {}
        names: dict[str, str] = {}
        cod_blocked_by: list[str] = []  # names of items that don't take COD; any one blocks COD for the whole order
        for (kind, ident), qty in merged.items():
            if not ObjectId.is_valid(ident):
                raise BadRequestException("An item in your cart is no longer available")
            if kind == "product":
                p = await self.db.shop_products.find_one({"_id": ObjectId(ident), "is_deleted": {"$ne": True}, "is_active": True})
                if not p:
                    raise BadRequestException("An item in your cart is no longer available")
                _, unit = best_offer(p, offers)
                lines.append({"kind": "product", "id": ident, "name": p["name"], "size_label": p.get("size_label", ""), "image": (p.get("images") or [None])[0], "qty": qty, "unit_price": unit, "mrp": round(float(p["mrp"])) if p.get("mrp") else None, "list_price": max(round(float(p.get("mrp") or 0)), round(float(p["price"])), unit), "line_total": unit * qty, "category_id": p.get("category_id"), "slug": p.get("slug"), "hsn": p.get("hsn_code"), "gst_rate": float(p.get("gst_rate") or 0)})
                names[ident] = p["name"]
                if p.get("track_stock", True):
                    stock[ident] = stock.get(ident, 0) + qty
                if not p.get("cod_allowed", True):
                    cod_blocked_by.append(p["name"])
            else:
                c = await self.db.shop_combos.find_one({"_id": ObjectId(ident), "is_deleted": {"$ne": True}, "is_active": True})
                if not c:
                    raise BadRequestException("A combo in your cart is no longer available")
                view = (await self.bundles._combo_views([c]))[0]
                if not view["items"] or len(view["items"]) < len(c["items"]):
                    raise BadRequestException(f"{c['title']} is not available right now")
                lines.append({"kind": "combo", "id": ident, "name": c["title"], "size_label": f"{len(c['items'])} products", "image": c.get("image") or (view["items"][0].get("image")), "qty": qty, "unit_price": view["price"], "mrp": view["regular_total"], "list_price": max(round(float(view["regular_total"])), view["price"]), "line_total": view["price"] * qty, "category_id": None, "components": [{"product_id": i["product_id"], "name": i["name"], "qty": i["qty"], "price": i["price"]} for i in view["items"]]})
                combo_cod_blocked = False
                for comp in c["items"]:
                    prod = await self.db.shop_products.find_one({"_id": ObjectId(comp["product_id"])})
                    names[comp["product_id"]] = prod["name"] if prod else "an item"
                    if prod and not prod.get("cod_allowed", True):
                        combo_cod_blocked = True
                    for cc in lines[-1]["components"]:
                        if cc["product_id"] == comp["product_id"]:
                            cc["gst_rate"] = float(prod.get("gst_rate") or 0) if prod else 0.0
                            cc["hsn"] = (prod or {}).get("hsn_code")
                    if prod and prod.get("track_stock", True):
                        stock[comp["product_id"]] = stock.get(comp["product_id"], 0) + comp["qty"] * qty
                if combo_cod_blocked:
                    cod_blocked_by.append(c["title"])
        for pid, need in stock.items():
            row = await self.db.shop_products.find_one({"_id": ObjectId(pid)}, {"stock_qty": 1})
            have = int((row or {}).get("stock_qty") or 0)
            if have < need:
                issues.append({"id": pid, "message": f"{names.get(pid, 'An item')}: only {have} left" if have > 0 else f"{names.get(pid, 'An item')} is out of stock"})

        subtotal = sum(l["line_total"] for l in lines)
        discount, discount_label = 0, None
        for o in offers:
            need = float(o.get("min_cart_value") or 0)
            if need <= 0 or not offer_is_live(o) or subtotal < need:
                continue
            base = sum(l["line_total"] for l in lines if l["kind"] == "product" and offer_covers(o, {"_id": ObjectId(l["id"]), "category_id": l["category_id"]}))
            d = round(offer_discount(o, base)) if base else 0
            if d > discount:
                discount, discount_label = d, o.get("badge_text") or o.get("title")
        after = subtotal - discount
        free_at = float(cfg.get("free_shipping_above") or 0)
        shipping = 0 if (free_at > 0 and after >= free_at) else round(float(cfg.get("shipping_fee") or 0))
        cod_fee = 0
        if payment_method == "cod":
            if not cfg.get("cod_enabled"):
                raise BadRequestException("Cash on delivery is not available")
            cod_fee = round(float(cfg.get("cod_fee") or 0))
        allowed = effective_states(cfg.get("delivery_states"))
        delivery_error = check_destination(state, pincode, allowed) if state and pincode else None
        # The courier's answer for this pincode. None = unknown (no address yet, no token, or Delhivery unreachable): don't block.
        courier = await check_pincode(pincode) if state and pincode and not delivery_error else None
        if courier:
            if not courier["serviceable"]:
                delivery_error = f"Our courier doesn't deliver to {pincode} yet"
            elif payment_method == "cod" and not courier["cod"]:
                delivery_error = f"Cash on delivery isn't available at {pincode}. Please pay online"
            elif payment_method == "online" and not courier["prepaid"]:
                delivery_error = f"Online-paid delivery isn't available at {pincode}. Please choose cash on delivery"
        cod_available = bool(cfg.get("cod_enabled")) and not cod_blocked_by and (courier is None or courier["cod"])
        cod_unavailable_reason = None
        if cfg.get("cod_enabled") and not cod_available:
            if cod_blocked_by:
                cod_unavailable_reason = f"Cash on delivery isn't available for {', '.join(cod_blocked_by)}."
            elif courier and not courier["cod"]:
                cod_unavailable_reason = f"Cash on delivery isn't available at {pincode}."
        # Coupon: stacks AFTER product offers and the cart-level offer; shipping above was decided before it (see shop_coupon_service).
        coupon, coupon_error, coupon_doc = None, None, None
        if (coupon_code or "").strip():
            try:
                res = await self.coupons.evaluate(coupon_code, lines, subtotal, discount, user_id)
                coupon, coupon_doc = res["coupon"], res["doc"]
            except BadRequestException as exc:
                coupon_error = exc.message
        coupon_discount = coupon["discount"] if coupon else 0
        offered = await self.coupons.for_cart(lines, subtotal, discount, user_id) if with_coupons else []
        for l in lines:
            l.pop("category_id", None)
        return {"lines": lines, "stock_lines": stock, "mrp_total": sum(l["list_price"] * l["qty"] for l in lines), "coupons": offered, "subtotal": subtotal, "discount": discount, "discount_label": discount_label, "shipping_fee": shipping, "cod_fee": cod_fee,
                "coupon": coupon, "coupon_discount": coupon_discount, "coupon_error": coupon_error, "_coupon_doc": coupon_doc,
                "total": after - coupon_discount + shipping + cod_fee, "free_shipping_above": free_at, "payment_method": payment_method, "cod_available": cod_available, "cod_unavailable_reason": cod_unavailable_reason, "allowed_states": allowed, "delivery_error": delivery_error, "issues": issues, "can_order": not issues and not delivery_error}

    async def pincode_info(self, pincode: str) -> dict:
        """For the address form: city, state and whether the shop can deliver there (our state rule first, then the courier's)."""
        cfg = await self.catalog.get_settings()
        courier = await check_pincode(pincode)
        state = courier["state"] if courier else None
        allowed = effective_states(cfg.get("delivery_states"))
        out = {"pincode": pincode, "checked": courier is not None, "deliverable": True, "cod": bool(cfg.get("cod_enabled")), "city": courier["city"] if courier else "", "state": state, "message": ""}
        if courier and not courier["serviceable"]:
            return {**out, "deliverable": False, "cod": False, "message": f"Our courier doesn't deliver to {pincode} yet"}
        reason = check_destination(state, pincode, allowed) if state else None
        if reason:
            return {**out, "deliverable": False, "cod": False, "message": reason}
        return {**out, "cod": out["cod"] and (courier is None or courier["cod"])}

    async def quote(self, p: QuoteRequest, user_id: Optional[str] = None) -> dict:
        q = await self.price_cart(p.items, p.payment_method, p.state, p.pincode, p.coupon_code, user_id, p.with_coupons)
        q.pop("stock_lines", None)
        q.pop("_coupon_doc", None)
        return q

    # ───────────── stock ─────────────
    async def _move(self, pid: str, delta: int, reason: str, note: str, qty_after: int, ref: str, session=None) -> None:
        await self.db.shop_stock_moves.insert_one({"product_id": pid, "delta": delta, "reason": reason, "note": note, "by": None, "qty_after": qty_after, "ref": ref, "created_at": now()}, session=session)

    async def _take_stock(self, lines: dict[str, int], order_no: str, session=None) -> None:
        """Take the stock for an order. Inside a caller's transaction (`session`) a failure rolls
        everything back, so nothing is compensated by hand; on its own it gives back what it took."""
        taken: list[tuple[str, int]] = []
        try:
            for pid, qty in lines.items():
                row = await self.db.shop_products.find_one_and_update({"_id": ObjectId(pid), "is_deleted": {"$ne": True}, "is_active": True, "stock_qty": {"$gte": qty}}, {"$inc": {"stock_qty": -qty}, "$set": {"updated_at": now()}}, return_document=ReturnDocument.AFTER, session=session)
                if not row:
                    cur = await self.db.shop_products.find_one({"_id": ObjectId(pid)}, {"name": 1, "stock_qty": 1}, session=session)
                    raise ConflictException(f"{(cur or {}).get('name', 'An item')} just sold out or has fewer units left - please update your cart")
                taken.append((pid, qty))
                await self._move(pid, -qty, "sale", f"Order {order_no}", int(row["stock_qty"]), order_no, session=session)
        except Exception:
            if session is None:
                await self._give_back(dict(taken), order_no, "Order could not be placed")
            raise

    async def _release_coupon(self, order: dict) -> None:
        """Give the coupon use back, once. The flag flip and the counter give-back are ONE transaction
        (SH3): a crash between them can no longer lose the use, and a double cancel can't release twice."""
        if not order.get("coupon_id"):
            return

        async def _release(session) -> None:
            flipped = await self.db.shop_orders.update_one({"_id": order["_id"], "coupon_redeemed": True}, {"$set": {"coupon_redeemed": False}}, session=session)
            if flipped.modified_count:
                await self.coupons.release(order["coupon_id"], order["customer_id"], session=session)

        await in_transaction(self.db, _release)

    async def _give_back(self, lines: dict[str, int], order_no: str, why: str) -> None:
        for pid, qty in lines.items():
            row = await self.db.shop_products.find_one_and_update({"_id": ObjectId(pid)}, {"$inc": {"stock_qty": qty}, "$set": {"updated_at": now()}}, return_document=ReturnDocument.AFTER)
            if row:
                await self._move(pid, qty, "order_cancel", f"{why} ({order_no})", int(row["stock_qty"]), order_no)

    # ───────────── create ─────────────
    async def _tax_snapshot(self) -> dict:
        """{mode: 'tax'|'plain', gstin, as_of} — whether this order is a tax invoice, decided when it is placed (company GSTIN from the
        Tax Settings, else the one saved in Shop Settings). The tax AMOUNTS are derived at report time from the order's lines."""
        from app.services import tax_money

        settings = await tax_money.get_settings(self.db)
        cfg = await self.db.shop_settings.find_one({"_id": "singleton"}, {"gstin": 1}) or {}
        gstin = settings.get("gstin") or cfg.get("gstin") or None
        return {"mode": "tax" if gstin else "plain", "gstin": gstin, "as_of": tax_money._ist_day(now())}  # noqa: SLF001

    async def _next_number(self) -> str:
        row = await self.db.shop_counters.find_one_and_update({"_id": "order"}, {"$inc": {"seq": 1}}, upsert=True, return_document=ReturnDocument.AFTER)
        return f"ORD-{int(row['seq']):06d}"

    def _view(self, doc: dict, admin: bool = False) -> dict:
        out = serialize_doc(doc)
        out["status_label"] = STATUS_LABEL.get(doc["status"], doc["status"])
        inv = doc.get("invoice")
        out["invoice"] = {"number": inv["number"], "issued_at": inv["issued_at"]} if inv else None
        out["has_invoice"] = bill_ready(doc)
        for k in ("razorpay_signature",):
            out.pop(k, None)
        out["payment"] = {k: v for k, v in (out.get("payment") or {}).items() if admin or k in ("method", "status", "paid_at", "refund_status")}
        for h in out.get("help", []):
            h["topic_label"] = HELP_TOPIC.get(h.get("topic"), "Something Else")
        if not admin:
            for k in ("stock_lines", "stock_held", "customer_id", "events", "coupon_id", "coupon_redeemed", "admin_notes", "needs_attention", "courier_booking", "needs_rto", "courier_cancel", "stock_pending_return", "stock_returned_at", "cancelled_from", "cancellation_fee_by"):
                out.pop(k, None)
            out["timeline"] = [{"status": e["status"], "label": STATUS_LABEL.get(e["status"], e["status"]), "at": e["at"]} for e in out.get("timeline", [])]
            out["help"] = [{k: h.get(k) for k in ("id", "topic", "topic_label", "message", "status", "at", "reply", "replied_at")} for h in out.get("help", [])]
        else:
            out["help_open"] = sum(1 for h in out.get("help", []) if h.get("status") == "open")
        booking = out.get("courier_booking")
        if booking:
            for k in ("booked_at", "checked_at", "claimed_at", "next_at"):
                booking[k] = _zoned(booking.get(k))
        out["shipment"] = out.get("shipment") or None
        if out["shipment"] and out["shipment"].get("shipped_at"):
            out["shipment"]["shipped_at"] = _zoned(out["shipment"]["shipped_at"])
        for h in out.get("help", []):
            for k in ("at", "replied_at"):
                h[k] = _zoned(h.get(k))
        return out

    async def create(self, user: dict, p: OrderCreate) -> dict:
        if user.get("role") != "customer":
            raise ForbiddenException("Please sign in with a customer account to order")
        a = p.address
        uid = str(user["_id"])
        q = await self.price_cart(p.items, p.payment_method, a.state, a.pincode, p.coupon_code, uid)
        if q["delivery_error"]:
            raise BadRequestException(q["delivery_error"])
        if p.payment_method == "cod" and not q["cod_available"]:
            raise BadRequestException(q["cod_unavailable_reason"] or "Cash on delivery is not available")
        if q["coupon_error"]:
            raise BadRequestException(q["coupon_error"])  # never place the order without the discount the customer was shown
        if q["issues"]:
            raise ConflictException(q["issues"][0]["message"])
        order_no = await self._next_number()
        coupon_doc = q.pop("_coupon_doc", None)
        online = p.payment_method == "online"
        ts = now()
        doc: dict[str, Any] = {
            "order_no": order_no, "customer_id": str(user["_id"]), "customer_name": user.get("full_name"), "items": q["lines"], "stock_lines": q["stock_lines"], "stock_held": True,
            "mrp_total": q["mrp_total"], "subtotal": q["subtotal"], "discount": q["discount"], "discount_label": q["discount_label"],
            "coupon_code": q["coupon"]["code"] if q["coupon"] else None, "coupon_title": q["coupon"]["title"] if q["coupon"] else None, "coupon_discount": q["coupon_discount"], "coupon_id": q["coupon"]["id"] if q["coupon"] else None, "coupon_redeemed": bool(q["coupon"]),
            "shipping_fee": q["shipping_fee"], "cod_fee": q["cod_fee"], "total": q["total"],
            "address": {**a.model_dump(), "name": a.name.strip()}, "status": "pending_payment" if online else "confirmed",
            "payment": {"method": p.payment_method, "status": "pending" if online else "cod_pending"},
            "held_until": ts + timedelta(minutes=HOLD_MINUTES) if online else None,
            "timeline": [{"status": "pending_payment" if online else "confirmed", "at": ts, "by": "customer", "note": ""}],
            "is_deleted": False, "created_at": ts, "updated_at": ts,
            # Tax: the mode the order was placed under (a GSTIN on file => tax invoice), frozen like the invoice's own tax mode.
            "tax_snapshot": await self._tax_snapshot(),
        }
        async def _place(session):
            # Stock, coupon use and the order itself are ONE transaction (SH3): a failure at any step —
            # or a crash between them — leaves no stock taken and no coupon spent for an order that doesn't exist.
            await self._take_stock(q["stock_lines"], order_no, session=session)
            if coupon_doc:
                await self.coupons.redeem(coupon_doc, uid, session=session)
            return await self.db.shop_orders.insert_one(dict(doc), session=session)

        res = await in_transaction(self.db, _place)
        oid = res.inserted_id
        checkout = None
        if online:
            try:
                rz = await _rzp(_razorpay_client().order.create, {"amount": q["total"] * 100, "currency": "INR", "receipt": order_no, "notes": {"purpose": "shop", "order_no": order_no}})
            except Exception as exc:  # noqa: BLE001 - never leave stock held for an order that can't be paid
                await self._give_back(q["stock_lines"], order_no, "Payment could not be started")
                await self._release_coupon({**doc, "_id": oid})
                await self.db.shop_orders.update_one({"_id": oid}, {"$set": {"status": "cancelled", "stock_held": False, "updated_at": now()}, "$push": {"timeline": {"status": "cancelled", "at": now(), "by": "system", "note": "Payment could not be started"}}})
                if isinstance(exc, BadRequestException):
                    raise
                raise BadRequestException(f"Couldn't start the payment - please try again. ({type(exc).__name__})") from exc
            await self.db.shop_orders.update_one({"_id": oid}, {"$set": {"payment.razorpay_order_id": rz["id"]}})
            checkout = {"order_id": rz["id"], "amount": q["total"] * 100, "currency": "INR", "key_id": settings.RAZORPAY_KEY_ID, "mode": settings.razorpay_mode, "description": f"Blussit order {order_no}"}
        fresh = await self.db.shop_orders.find_one({"_id": oid})
        if not online:
            await ShopCourierService(self.db).order_confirmed(fresh)
            await self._tell_customer(fresh, "confirmed")
        return {"order": self._view(fresh), "checkout": checkout}

    # ───────────── payment ─────────────
    async def verify_payment(self, user: dict, order_id: str, p: VerifyShopPayment) -> dict:
        order = await self.db.shop_orders.find_one({"_id": _oid(order_id), "customer_id": str(user["_id"])})
        if not order or (order.get("payment") or {}).get("razorpay_order_id") != p.razorpay_order_id:
            raise NotFoundException("Order not found")
        if not hmac.compare_digest(_expected_signature(p.razorpay_order_id, p.razorpay_payment_id), p.razorpay_signature):
            raise BadRequestException("Payment verification failed - the signature doesn't match. No money was applied.")
        client = _razorpay_client()
        try:
            pay = await _rzp(client.payment.fetch, p.razorpay_payment_id)
        except Exception as exc:  # noqa: BLE001
            raise ConflictException("We are still confirming your payment. Please check My Orders in a minute.") from exc
        if pay.get("order_id") != p.razorpay_order_id:
            raise BadRequestException("That payment does not belong to this order")
        # The amount and currency are checked BEFORE any capture: an authorised
        # payment for the wrong amount must never be turned into real money.
        if pay.get("status") in ("authorized", "captured") and not self._payment_matches(order, pay):
            await self._flag(order, f"Payment of {pay.get('amount')} {pay.get('currency')} paise but the order is {int(order['total']) * 100} paise INR - not captured, check and refund")
            raise ConflictException("We could not match your payment to the order amount. Our team will contact you.")
        if pay.get("status") == "authorized":
            try:
                pay = await _rzp(client.payment.capture, p.razorpay_payment_id, int(pay["amount"]), {"currency": "INR"})
            except Exception as exc:  # noqa: BLE001
                raise ConflictException("We are still confirming your payment. Please check My Orders in a minute.") from exc
        if pay.get("status") == "failed":
            raise BadRequestException("This payment didn't go through at the bank - no money was taken. Please try again.")
        if pay.get("status") != "captured":
            raise ConflictException("We are still confirming your payment. Please check My Orders in a minute.")
        if not self._payment_matches(order, pay):
            await self._flag(order, f"Captured {pay.get('amount')} paise but the order is {int(order['total']) * 100} paise - check and refund")
            raise ConflictException("We could not match your payment to the order amount. Our team will contact you.")
        fresh = await self._apply_paid(order, pay["id"], "verify")
        return self._view(fresh)

    async def settle_from_webhook(self, order: dict, payment: dict) -> str:
        if payment.get("status") != "captured":
            return "ignored"
        if not self._payment_matches(order, payment):
            await self._flag(order, f"Webhook captured {payment.get('amount')} paise but the order is {int(order['total']) * 100} paise - check and refund")
            return "amount_mismatch"
        return (await self._apply_paid(order, payment["id"], "webhook"))["status"]

    @staticmethod
    def _payment_matches(order: dict, pay: dict) -> bool:
        """The payment is for exactly this order: its total in INR (the same
        fee-bearer-aware check bookings use)."""
        return _covers(pay, int(order["total"]) * 100) and str(pay.get("currency") or "INR").upper() == "INR"

    async def _flag(self, order: dict, note: str) -> None:
        logger.error("Shop order %s: %s", order.get("order_no"), note)
        await self.db.shop_orders.update_one({"_id": order["_id"]}, {"$set": {"needs_attention": note, "updated_at": now()}})

    async def _apply_paid(self, order: dict, payment_id: str, via: str) -> dict:
        ts = now()
        claimed = await self.db.shop_orders.find_one_and_update(
            {"_id": order["_id"], "status": "pending_payment", "payment.status": "pending"},
            {"$set": {"status": "confirmed", "payment.status": "paid", "payment.razorpay_payment_id": payment_id, "payment.paid_at": ts, "payment.via": via, "held_until": None, "updated_at": ts}, "$push": {"timeline": {"status": "confirmed", "at": ts, "by": "payment", "note": ""}}},
            return_document=ReturnDocument.AFTER,
        )
        if claimed:
            await ShopCourierService(self.db).order_confirmed(claimed)
            await self._tell_customer(claimed, "confirmed")
            return claimed
        cur = await self.db.shop_orders.find_one({"_id": order["_id"]})
        if (cur.get("payment") or {}).get("status") == "paid":
            return cur  # already settled (verify and webhook race)
        if cur["status"] == "cancelled" and cur.get("payment", {}).get("status") == "pending":
            # Paid after the hold lapsed. Take the stock again if it is still there, otherwise refund.
            async def _revive(session):
                # Stock, coupon use and the revival are ONE transaction (SH4).
                await self._take_stock(cur.get("stock_lines") or {}, cur["order_no"], session=session)
                if cur.get("coupon_id") and not cur.get("coupon_redeemed"):
                    # The customer already paid with the code: honour it even if the limit was reached meanwhile.
                    coupon = await self.db.shop_coupons.find_one({"_id": ObjectId(cur["coupon_id"])}, session=session)
                    if coupon:
                        await self.coupons.redeem(coupon, cur["customer_id"], force=True, session=session)
                return await self.db.shop_orders.find_one_and_update(
                    {"_id": cur["_id"], "status": "cancelled"},
                    {"$set": {"coupon_redeemed": bool(cur.get("coupon_id")), "status": "confirmed", "stock_held": True, "payment.status": "paid", "payment.razorpay_payment_id": payment_id, "payment.paid_at": ts, "payment.via": via, "updated_at": ts}, "$push": {"timeline": {"status": "confirmed", "at": ts, "by": "payment", "note": "Paid after the hold expired"}}},
                    return_document=ReturnDocument.AFTER,
                    session=session,
                )

            try:
                revived = await in_transaction(self.db, _revive)
            except ConflictException:
                await self.db.shop_orders.update_one({"_id": cur["_id"]}, {"$set": {"payment.razorpay_payment_id": payment_id, "payment.status": "paid", "payment.paid_at": ts, "updated_at": ts}})
                cur = await self.db.shop_orders.find_one({"_id": cur["_id"]})
                await self._refund(cur, "Order had expired and the items sold out")
                return await self.db.shop_orders.find_one({"_id": cur["_id"]})
            if revived:
                await ShopCourierService(self.db).order_confirmed(revived)
            return revived or cur
        return cur

    async def _refund(self, order: dict, why: str, amount: Optional[int] = None) -> None:
        """Refund a paid online order. `amount` (whole rupees) is what goes back; None = the whole total.
        0 or less means the cancellation fee covers everything: nothing is sent to Razorpay."""
        pay = order.get("payment") or {}
        pid = pay.get("razorpay_payment_id")
        if pay.get("method") != "online" or pay.get("status") != "paid" or not pid:
            return
        rupees = int(order["total"]) if amount is None else min(int(amount), int(order["total"]))
        if rupees <= 0:
            return
        # Intent first (SH2): the claim below is what lets exactly ONE caller send the money back. The old
        # order (gateway call first, local status after) could refund twice when the local write failed
        # and the cancel/refund was retried. A crash between the gateway call and the final write leaves
        # "refunding"; a retry then asks Razorpay what it already refunded before sending anything.
        claimed = await self.db.shop_orders.find_one_and_update(
            {"_id": order["_id"], "payment.status": "paid", "$or": [
                {"payment.refund_status": {"$nin": ["refunding", "refunded"]}},
                {"payment.refund_status": "refunding", "payment.refund_started_at": {"$lt": now() - timedelta(minutes=REFUND_STALE_MINUTES)}},
            ]},
            {"$set": {"payment.refund_status": "refunding", "payment.refund_started_at": now(), "payment.refund_amount": rupees}},
            return_document=ReturnDocument.BEFORE,
        )
        if not claimed:
            return  # someone else is refunding it, or it is already refunded
        previously = (claimed.get("payment") or {}).get("refund_status")
        total = int(order["total"])
        try:
            r = None
            if previously in ("refunding", "refund_due"):
                try:
                    seen = await _rzp(_razorpay_client().payment.fetch, pid)
                except Exception:  # noqa: BLE001 - can't tell: do not guess, a person decides
                    raise RuntimeError("could not confirm what Razorpay already refunded") from None
                if int(seen.get("amount_refunded") or 0) >= rupees * 100:
                    r = {"id": (claimed.get("payment") or {}).get("refund_id")}
            if r is None:
                r = await _rzp(_razorpay_client().payment.refund, pid, {"amount": rupees * 100, "notes": {"order_no": order["order_no"], "reason": why[:100]}})
            upd = {"payment.status": "refunded", "payment.refund_id": r.get("id"), "payment.refund_status": "refunded", "payment.refunded_at": now(), "payment.refund_amount": rupees, "payment.refund_partial": rupees < total}
        except Exception as exc:  # noqa: BLE001 - never lose the fact that money is owed back
            logger.exception("Refund failed for shop order %s", order["order_no"])
            upd = {"payment.refund_status": "refund_due", "needs_attention": f"Refund failed ({type(exc).__name__}) - refund ₹{rupees} manually"}
        await self.db.shop_orders.update_one({"_id": order["_id"]}, {"$set": {**upd, "updated_at": now()}})

    # ───────────── cancel / status ─────────────
    async def cancel(self, order_id: str, reason: str, *, actor: str, customer_id: Optional[str] = None, is_admin: bool = False, actor_id: Optional[str] = None, fee: Optional[int] = None) -> dict:
        """Who may cancel what (founder, 2026-12-18): a customer only while the order is not packed and not in transit;
        staff with shop access also while packed; only an ADMIN once it is shipped (goods are on the road: the team
        handles it with the courier). Delivered/cancelled/returned never. Staff cancels after packing need a reason."""
        order = await self.db.shop_orders.find_one({"_id": _oid(order_id)})
        if not order or (customer_id and order["customer_id"] != customer_id):
            raise NotFoundException("Order not found")
        order = await ShopCourierService(self.db).check_before_cancel(order)
        status = order["status"]
        if actor == "customer":
            allowed = ("pending_payment", "confirmed")
        elif is_admin:
            allowed = ("pending_payment", "confirmed", "packed", "shipped")
        else:
            allowed = ("pending_payment", "confirmed", "packed")
        if status not in allowed:
            if status == "cancelled":
                raise ConflictException("This order is already cancelled")
            if actor == "customer" and status in ("packed", "shipped"):
                raise ConflictException(f"Order Is {STATUS_LABEL[status]} — Contact Us To Cancel")
            if actor != "customer" and status == "shipped":
                raise ForbiddenException("Only an admin can cancel a shipped order")
            raise ConflictException("This order can no longer be cancelled")
        if actor != "customer" and status in ("packed", "shipped") and len(reason.strip()) < 3:
            raise BadRequestException("Say why this packed or shipped order is being cancelled")
        pay0 = order.get("payment") or {}
        prepaid = pay0.get("method") == "online" and pay0.get("status") == "paid"
        if actor != "customer" and fee:
            # The admin alone decides how much of a PREPAID order Blussit keeps; COD/unpaid orders have no money to keep.
            if not is_admin:
                raise ForbiddenException("Only an admin can keep a cancellation fee")
            if not prepaid:
                raise BadRequestException("A cancellation fee only applies to a paid online order")
            if int(fee) > int(order["total"]):
                raise BadRequestException(f"The fee can't be more than what the customer paid (₹{int(order['total'])})")
        in_transit = status == "shipped"
        ts = now()
        claimed = await self.db.shop_orders.find_one_and_update(
            {"_id": order["_id"], "status": status},
            {"$set": {"status": "cancelled", "cancel_reason": reason.strip(), "cancelled_by": actor, "cancelled_from": status, "stock_held": False, "updated_at": ts, **({"stock_pending_return": True} if in_transit else {})}, "$push": {"timeline": {"status": "cancelled", "at": ts, "by": actor, "note": reason.strip()}}},
            return_document=ReturnDocument.BEFORE,
        )
        if not claimed:
            raise ConflictException("This order just changed - please refresh")
        # A parcel already on the road is not back on the shelf: its stock returns by hand (return_stock) once it arrives.
        if claimed.get("stock_held") and not in_transit:
            await self._give_back(claimed.get("stock_lines") or {}, claimed["order_no"], "Order cancelled")
        await self._release_coupon(claimed)
        fresh = await self.db.shop_orders.find_one({"_id": order["_id"]})
        refund_amount: Optional[int] = None
        pay = fresh.get("payment") or {}
        if pay.get("method") == "online" and pay.get("status") == "paid" and (actor == "customer" or is_admin):
            # A customer who cancels a PREPAID order keeps nothing of the fee: it stays with us (the shop setting).
            # An admin decides per cancellation how much Blussit keeps (0 = full refund). Everyone else, and system
            # cancels (out of stock, payment problems), refund in full.
            total = int(fresh["total"])
            if actor == "customer":
                fee_kept = min(int((await self.catalog.get_settings()).get("cancel_fee") or 0), total)
            else:
                fee_kept = min(int(fee or 0), total)
            refund_amount = total - fee_kept
            note = f"₹{fee_kept} cancellation fee kept; ₹{refund_amount} refunded" if fee_kept else "No cancellation fee"
            decided = {"cancellation_fee": fee_kept, "refund_amount": refund_amount} if (fee_kept or actor != "customer") else {}
            if decided:
                if actor != "customer":
                    decided["cancellation_fee_by"] = actor_id
                await self.db.shop_orders.update_one(
                    {"_id": fresh["_id"]},
                    {"$set": decided, "$push": {"timeline": {"status": "cancelled", "at": now(), "by": actor_id or "system", "note": note}}},
                )
                fresh = await self.db.shop_orders.find_one({"_id": order["_id"]})
        await self._refund(fresh, reason or "Order cancelled", refund_amount)
        await ShopCourierService(self.db).cancel_booking(fresh)
        final = await self.db.shop_orders.find_one({"_id": order["_id"]})
        if in_transit:
            # The courier only withdraws a parcel before pickup. If it is still out there it has to come back.
            booking_state = (final.get("courier_booking") or {}).get("state")
            withdrawn = booking_state == "cancelled"
            note = "Parcel withdrawn from the courier" if withdrawn else "Parcel is in transit - Return To Origin needed"
            await self.db.shop_orders.update_one(
                {"_id": final["_id"]},
                {"$set": {"courier_cancel": "cancelled" if withdrawn else ("failed" if booking_state else "none"), "needs_rto": not withdrawn, "updated_at": now()}, "$push": {"timeline": {"status": "cancelled", "at": now(), "by": "system", "note": note}}},
            )
            final = await self.db.shop_orders.find_one({"_id": order["_id"]})
        await self._tell_customer(final, "cancelled")
        return final

    async def return_stock(self, order_id: str, actor_id: str) -> dict:
        """Once a cancelled, shipped parcel is back, put its items on the shelf again - exactly once."""
        order = await self.db.shop_orders.find_one({"_id": _oid(order_id)})
        if not order:
            raise NotFoundException("Order not found")
        ts = now()
        claimed = await self.db.shop_orders.find_one_and_update(
            {"_id": order["_id"], "status": "cancelled", "stock_pending_return": True},
            {"$set": {"stock_pending_return": False, "needs_rto": False, "stock_returned_at": ts, "updated_at": ts}, "$push": {"timeline": {"status": "cancelled", "at": ts, "by": actor_id, "note": "Parcel back - stock returned"}}},
            return_document=ReturnDocument.AFTER,
        )
        if not claimed:
            raise ConflictException("There is no stock waiting to be returned for this order")
        await self._give_back(claimed.get("stock_lines") or {}, claimed["order_no"], "Parcel returned after cancellation")
        return self._view(await self.db.shop_orders.find_one({"_id": order["_id"]}), admin=True)

    async def set_status(self, order_id: str, p: OrderStatusChange, actor_id: str) -> dict:
        order = await self.db.shop_orders.find_one({"_id": _oid(order_id)})
        if not order:
            raise NotFoundException("Order not found")
        if p.status not in NEXT_STATUS.get(order["status"], set()):
            raise ConflictException(f"An order that is {STATUS_LABEL.get(order['status'], order['status'])} cannot be marked {STATUS_LABEL[p.status]}")
        ts = now()
        upd: dict[str, Any] = {"status": p.status, "updated_at": ts}
        if p.status == "shipped":
            upd["shipment"] = _shipment(p, ts)
        if p.status == "delivered" and order["payment"]["method"] == "cod":
            upd["payment.status"] = "cod_collected"
        if p.status == "returned":
            upd["return_note"] = p.note.strip()
            if (order["payment"].get("status") == "paid"):
                upd["payment.refund_status"] = "refund_due"
        claimed = await self.db.shop_orders.find_one_and_update({"_id": order["_id"], "status": order["status"]}, {"$set": upd, "$push": {"timeline": {"status": p.status, "at": ts, "by": actor_id, "note": p.note.strip()}}}, return_document=ReturnDocument.AFTER)
        if not claimed:
            raise ConflictException("This order just changed - please refresh")
        await self._tell_customer(claimed, p.status)
        if p.status == "returned" and p.restock:
            await self.db.shop_orders.update_one({"_id": order["_id"]}, {"$set": {"stock_held": False}})
            for pid, qty in (claimed.get("stock_lines") or {}).items():
                row = await self.db.shop_products.find_one_and_update({"_id": ObjectId(pid)}, {"$inc": {"stock_qty": qty}}, return_document=ReturnDocument.AFTER)
                if row:
                    await self._move(pid, qty, "return", f"Returned order {claimed['order_no']}", int(row["stock_qty"]), claimed["order_no"])
        return self._view(await self.db.shop_orders.find_one({"_id": order["_id"]}), admin=True)

    # ───────────── tracking + help ─────────────
    async def _tell_customer(self, order: dict, status: str) -> None:
        """A bell + WhatsApp template (its own, separate from the wash-booking
        ones — see EVENT_TEMPLATES's shop_order_* keys) for the four moments a
        customer actually cares about. Never "packed" — nothing to tell them
        yet — and never allowed to fail the status change itself."""
        ship = order.get("shipment") or {}
        via = f" with {ship['courier']}" if status == "shipped" and ship.get("courier") else ""
        refund = ""
        if status == "cancelled":
            pay = order.get("payment") or {}
            fee = int(order.get("cancellation_fee") or 0)
            back = int(order["refund_amount"]) if fee else int(order["total"])
            if fee and back <= 0:
                refund = f" The ₹{fee} cancellation fee covers the whole amount, so nothing is refunded."
            elif pay.get("status") == "refunded":
                refund = f" ₹{back} has been refunded to your payment method." + (f" (₹{fee} cancellation fee kept.)" if fee else "")
            elif pay.get("refund_status") == "refund_due":
                refund = f" Your refund of ₹{back} is being processed." + (f" (₹{fee} cancellation fee kept.)" if fee else "")
        text = {
            "confirmed": ("Order confirmed", "{no} is confirmed. We'll notify you once it ships."),
            "shipped": ("Your order is on the way", "{no} has been shipped{via}. Open the order to track it."),
            "delivered": ("Your order was delivered", "{no} has been delivered. Thank you for shopping with Blussit! You can download the bill and rate the products now."),
            "cancelled": ("Order cancelled", "{no} has been cancelled.{refund}"),
        }.get(status)
        if not text or not order.get("customer_id"):
            return
        wa_event, wa_params = {
            "confirmed": ("shop_order_confirmed", [order["order_no"], str(int(order["total"]))]),
            "shipped": ("shop_order_shipped", [order["order_no"], ship.get("courier") or "our courier partner"]),
            "delivered": ("shop_order_delivered", [order["order_no"]]),
            "cancelled": ("shop_order_cancelled", [order["order_no"], refund.strip() or "Nothing was charged."]),
        }[status]
        await self._bell(order["customer_id"], text[0], text[1].format(no=order["order_no"], via=via, refund=refund), str(order["_id"]), wa_event, wa_params)

    async def _bell(self, user_id: str, title: str, message: str, reference_id: str, wa_event: str | None = None, wa_params: list[str] | None = None) -> None:
        try:
            from app.services.notification_service import NotificationService

            await NotificationService(self.db).notify(
                user_id, title, message, NotificationType.SYSTEM, reference_id,
                wa_event=wa_event, wa_params=wa_params, send_whatsapp=wa_event is not None,
            )
        except Exception:  # noqa: BLE001
            logger.exception("Could not send the shop notification %r", title)

    async def update_shipment(self, order_id: str, p: ShipmentInfo) -> dict:
        """Courier name, tracking number and link, expected date - editable while the parcel is on its way."""
        order = await self.db.shop_orders.find_one({"_id": _oid(order_id)})
        if not order:
            raise NotFoundException("Order not found")
        if order["status"] not in ("confirmed", "packed", "shipped"):
            raise ConflictException("Delivery details can only be changed before the order is delivered")
        cur = order.get("shipment") or {}
        await self.db.shop_orders.update_one({"_id": order["_id"]}, {"$set": {"shipment": _shipment(p, cur.get("shipped_at")), "updated_at": now()}})
        return await self.admin_get(order_id)

    async def ask_for_help(self, user_id: str, order_id: str, p: OrderHelpCreate) -> dict:
        order = await self.db.shop_orders.find_one({"_id": _oid(order_id), "customer_id": user_id})
        if not order:
            raise NotFoundException("Order not found")
        if order["status"] == "pending_payment":
            raise ConflictException("Help opens once your payment is confirmed")
        open_ones = [h for h in order.get("help", []) if h.get("status") == "open"]
        if len(open_ones) >= MAX_OPEN_HELP:
            raise ConflictException("We are still working on your earlier requests for this order. We will reply soon.")
        if any(h.get("topic") == p.topic for h in open_ones):
            raise ConflictException("You already have an open request about this. We will reply soon.")
        entry = {"id": secrets.token_hex(6), "topic": p.topic, "message": p.message, "status": "open", "at": now(), "reply": None, "replied_at": None}
        await self.db.shop_orders.update_one({"_id": order["_id"]}, {"$push": {"help": entry}, "$set": {"updated_at": now()}})
        for admin in await self.db.users.find({"role": "admin", "status": {"$nin": ["suspended", "inactive"]}, "is_deleted": {"$ne": True}}, {"_id": 1}).to_list(20):
            await self._bell(str(admin["_id"]), "Shop order needs help", f"{order['address']['name']} asked about {order['order_no']}: {HELP_TOPIC[p.topic]}.", str(order["_id"]))
        return await self.my_order(user_id, order_id)

    async def answer_help(self, order_id: str, help_id: str, p: OrderHelpReply) -> dict:
        order = await self.db.shop_orders.find_one({"_id": _oid(order_id)})
        if not order:
            raise NotFoundException("Order not found")
        msg = p.message.strip()
        if not msg and not p.resolve:
            raise BadRequestException("Write a reply, or mark it resolved")
        ts = now()
        upd = {"help.$.status": "resolved" if p.resolve else "open", "updated_at": ts}
        if msg:
            upd.update({"help.$.reply": msg, "help.$.replied_at": ts})
        res = await self.db.shop_orders.update_one({"_id": order["_id"], "help.id": help_id}, {"$set": upd})
        if not res.matched_count:
            raise NotFoundException("That request was not found")
        if msg and order.get("customer_id"):
            await self._bell(order["customer_id"], "Reply from Blussit", f"About {order['order_no']}: {msg[:140]}", str(order["_id"]))
        return await self.admin_get(order_id)

    async def refund_order(self, order_id: str) -> dict:
        order = await self.db.shop_orders.find_one({"_id": _oid(order_id)})
        if not order:
            raise NotFoundException("Order not found")
        if order["status"] not in ("returned", "cancelled") or (order.get("payment") or {}).get("status") != "paid":
            raise ConflictException("Only a paid order that is cancelled or returned can be refunded")
        await self._refund(order, "Refund by admin")
        return self._view(await self.db.shop_orders.find_one({"_id": order["_id"]}), admin=True)

    async def expire_unpaid(self) -> int:
        """Sweep: an online order unpaid after the hold is cancelled and its stock returned - unless Razorpay says it was paid."""
        due = await self.db.shop_orders.find({"status": "pending_payment", "held_until": {"$lt": now()}}).to_list(50)
        done = 0
        for o in due:
            rz = (o.get("payment") or {}).get("razorpay_order_id")
            try:
                if rz:
                    pays = (await _rzp(_razorpay_client().order.payments, rz)).get("items") or []
                    cap = next((x for x in pays if x.get("status") == "captured"), None)
                    if cap:
                        await self.settle_from_webhook(o, cap)
                        continue
            except Exception:  # noqa: BLE001 - can't ask the gateway: leave it for the next pass rather than cancel a possibly-paid order
                logger.warning("Shop order %s: could not check the gateway, will retry", o.get("order_no"))
                continue
            try:
                await self.cancel(str(o["_id"]), "Payment not completed in time", actor="system")
                done += 1
            except ConflictException:
                pass
        return done

    # ───────────── reads ─────────────
    async def my_orders(self, user_id: str) -> list[dict]:
        rows = await self.db.shop_orders.find({"customer_id": user_id}).sort("created_at", -1).to_list(100)
        return [self._view(r) for r in rows]

    async def last_address(self, user_id: str) -> Optional[dict]:
        row = await self.db.shop_orders.find_one({"customer_id": user_id}, {"address": 1}, sort=[("created_at", -1)])
        return (row or {}).get("address")

    async def my_order(self, user_id: str, order_id: str) -> dict:
        row = await self.db.shop_orders.find_one({"_id": _oid(order_id), "customer_id": user_id})
        if not row:
            raise NotFoundException("Order not found")
        return self._view(row)

    async def admin_list(self, status: str = "", q: str = "", page: int = 1, page_size: int = 20) -> tuple[list[dict], int]:
        import re
        f: dict = {"is_deleted": {"$ne": True}}
        if status == "needs_attention":
            f["needs_attention"] = {"$exists": True}
        elif status == "help":
            f["help.status"] = "open"
        elif status:
            f["status"] = status
        if q.strip():
            rx = re.escape(q.strip())
            f["$or"] = [{"order_no": {"$regex": rx, "$options": "i"}}, {"address.name": {"$regex": rx, "$options": "i"}}, {"address.phone": {"$regex": rx}}]
        total = await self.db.shop_orders.count_documents(f)
        rows = await self.db.shop_orders.find(f).sort("created_at", -1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
        return [self._view(r, admin=True) for r in rows], total

    async def add_note(self, order_id: str, text: str, actor_id: str) -> dict:
        res = await self.db.shop_orders.update_one({"_id": _oid(order_id)}, {"$push": {"admin_notes": {"text": text.strip(), "by": actor_id, "at": now()}}, "$set": {"updated_at": now()}})
        if not res.matched_count:
            raise NotFoundException("Order not found")
        return await self.admin_get(order_id)

    async def export_rows(self, status: str = "", q: str = "") -> list[dict]:
        rows, _ = await self.admin_list(status, q, 1, 5000)
        out = []
        for o in rows:
            a, pay = o["address"], o.get("payment") or {}
            out.append({"Order": o["order_no"], "Date": o["created_at"][:10] if isinstance(o["created_at"], str) else o["created_at"].strftime("%Y-%m-%d"), "Status": o["status_label"], "Customer": a["name"], "Phone": a["phone"], "Alternate Phone": a.get("alt_phone", ""),
                        "Address": ", ".join(x for x in (a.get("line1"), a.get("line2"), a.get("landmark")) if x), "City": a["city"], "State": a["state"], "Pincode": a["pincode"], "Items": "; ".join(f"{i['qty']} x {i['name']}" for i in o["items"]), "Subtotal": o["subtotal"], "Discount": o.get("discount") or 0,
                        "Coupon": o.get("coupon_code") or "", "Coupon Discount": o.get("coupon_discount") or 0, "Shipping": o.get("shipping_fee") or 0, "COD Fee": o.get("cod_fee") or 0, "Total": o["total"],
                        "Payment": "COD" if pay.get("method") == "cod" else "Online", "Payment Status": pay.get("status", "")})
        return out

    async def admin_get(self, order_id: str) -> dict:
        row = await self.db.shop_orders.find_one({"_id": _oid(order_id)})
        if not row:
            raise NotFoundException("Order not found")
        return self._view(row, admin=True)

    async def sales(self, days: int = 30) -> dict:
        days = max(1, min(days, 365))
        since = now() - timedelta(days=days)
        match = {"status": {"$in": list(COUNTED)}, "created_at": {"$gte": since}, "is_deleted": {"$ne": True}}
        by_day = await self.db.shop_orders.aggregate([{"$match": match}, {"$group": {"_id": {"$dateToString": {"format": "%Y-%m-%d", "date": "$created_at", "timezone": "Asia/Kolkata"}}, "revenue": {"$sum": "$total"}, "orders": {"$sum": 1}}}, {"$sort": {"_id": 1}}]).to_list(400)
        tot = await self.db.shop_orders.aggregate([{"$match": match}, {"$group": {"_id": None, "revenue": {"$sum": "$total"}, "orders": {"$sum": 1}}}]).to_list(1)
        units: dict[str, int] = {}
        for o in await self.db.shop_orders.find(match, {"stock_lines": 1}).to_list(5000):
            for pid, qty in (o.get("stock_lines") or {}).items():
                units[pid] = units.get(pid, 0) + qty
        names = {str(p["_id"]): p["name"] for p in await self.db.shop_products.find({"_id": {"$in": [ObjectId(i) for i in units]}}, {"name": 1}).to_list(200)} if units else {}
        top = sorted(units.items(), key=lambda kv: kv[1], reverse=True)[:5]
        counts = {r["_id"]: r["n"] for r in await self.db.shop_orders.aggregate([{"$match": {"is_deleted": {"$ne": True}}}, {"$group": {"_id": "$status", "n": {"$sum": 1}}}]).to_list(20)}
        revenue, orders = (tot[0]["revenue"], tot[0]["orders"]) if tot else (0, 0)
        return {"days": days, "revenue": revenue, "orders": orders, "avg_order": round(revenue / orders) if orders else 0, "by_day": [{"day": r["_id"], "revenue": r["revenue"], "orders": r["orders"]} for r in by_day],
                "top_products": [{"product_id": pid, "name": names.get(pid, "Removed product"), "units": n} for pid, n in top], "status_counts": counts, "to_pack": counts.get("confirmed", 0), "needs_attention": await self.db.shop_orders.count_documents({"needs_attention": {"$exists": True}}), "help_open": await self.db.shop_orders.count_documents({"help.status": "open"})}
