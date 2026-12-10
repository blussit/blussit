"""Shop parcels with Delhivery: alert the admin about a new order, book it, follow it, cancel it, label it, call the pickup.

State lives on the order in `courier_booking`:
  queued -> booking -> booked            (or failed: something must be fixed, then "Book" again)
  booked -> cancelled                    (or cancel_queued / cancel_failed when Delhivery didn't accept the cancel yet)
The background worker books what is queued and refreshes what is booked; the admin can do either by hand. Delhivery's
scans move the order on to Shipped and Delivered. A parcel coming back is only flagged: restocking and refunding stay
the admin's decision.
"""
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Optional

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument

from app.core.config import settings
from app.core.exceptions import AppException, BadRequestException, ConflictException, NotFoundException
from app.models.enums import NotificationType
from app.schemas.shop_schema import CourierParcel, PickupRequest, courier_text
from app.services import delhivery_service as delhivery
from app.services.delhivery_service import CourierError
from app.services.shop_catalog_service import ShopCatalogService, now
from app.services.shop_label_service import build_label
from app.utils.timezone import from_stored

logger = logging.getLogger(__name__)

BOOKABLE = ("confirmed", "packed")
ON_THE_WAY = ("confirmed", "packed", "shipped")
MAX_ATTEMPTS = 5
BACKOFF_MINUTES = (1, 5, 15, 60)
TRACK_EVERY = timedelta(minutes=30)
STUCK_AFTER = timedelta(minutes=5)
BATCH = 50  # waybills per tracking call
EWAY_BILL_FROM = 50_000  # rupees: Delhivery needs an e-way bill number from here up, which the shop does not collect
IST = timezone(timedelta(hours=5, minutes=30))


def _tracking_url(waybill: str) -> str:
    return f"https://www.delhivery.com/track/package/{waybill}"


def live_server() -> bool:
    return settings.APP_ENV == "production"


def first_reference(order: dict) -> str:
    """The order number Delhivery is given. Anywhere but the live server it is marked TEST and made unique: a test
    booking on the same Delhivery account must never be mistaken for a real order with the same number."""
    return order["order_no"] if live_server() else f"TEST-{order['order_no']}-{str(order['_id'])[-4:]}"


def _ist(value: Optional[str]) -> Optional[str]:
    """Delhivery's times are Indian time with no zone written on them."""
    if not value or value.endswith("Z") or "+" in value[10:]:
        return value
    return f"{value}+05:30"


class ShopCourierService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.catalog = ShopCatalogService(db)

    async def _order(self, order_id: str) -> dict:
        row = await self.db.shop_orders.find_one({"_id": ObjectId(order_id)}) if ObjectId.is_valid(order_id) else None
        if not row:
            raise NotFoundException("Order not found")
        return row

    async def _set(self, order: dict, **fields) -> None:
        await self.db.shop_orders.update_one({"_id": order["_id"]}, {"$set": {**{f"courier_booking.{k}": v for k, v in fields.items()}, "updated_at": now()}})

    async def _flag(self, order: dict, note: str) -> None:
        await self.db.shop_orders.update_one({"_id": order["_id"]}, {"$set": {"needs_attention": note, "updated_at": now()}})

    async def _unflag(self, order: dict) -> None:
        await self.db.shop_orders.update_one({"_id": order["_id"], "needs_attention": {"$regex": "^(Courier|Delhivery)"}}, {"$unset": {"needs_attention": ""}})

    # ───────────── a new order ─────────────
    async def order_confirmed(self, order: dict) -> None:
        """Called once an order is paid for (or placed as COD). Never allowed to fail the order."""
        try:
            await self._alert_admins(order)
        except Exception:  # noqa: BLE001
            logger.exception("Could not alert the admin about shop order %s", order.get("order_no"))
        try:
            if (await self.catalog.get_settings()).get("courier_auto_book") and settings.DELHIVERY_API_TOKEN:
                await self.db.shop_orders.update_one(
                    {"_id": order["_id"], "courier_booking": None},
                    {"$set": {"courier_booking": {"state": "queued", "ref": first_reference(order), "attempts": 0, "next_at": now()}}},
                )
        except Exception:  # noqa: BLE001
            logger.exception("Could not queue shop order %s for the courier", order.get("order_no"))

    async def _alert_admins(self, order: dict) -> None:
        from app.services.notification_service import NotificationService

        a = order["address"]
        items = ", ".join(f"{i['qty']} x {i['name']} {i.get('size_label') or ''}".strip() for i in order["items"])
        how = "Cash on delivery" if order["payment"]["method"] == "cod" else "Paid online"
        message = f"{order['order_no']}: Rs {order['total']} ({how}). {items}. For {a['name']}, {a['city']} {a['pincode']}, {a['phone']}."
        notifications = NotificationService(self.db)
        admins = await self.db.users.find({"role": "admin", "status": {"$nin": ["suspended", "inactive"]}, "is_deleted": {"$ne": True}}, {"_id": 1}).to_list(20)
        for admin in admins:
            await notifications.notify(str(admin["_id"]), "New shop order", message[:900], NotificationType.SYSTEM, str(order["_id"]), background=True)

    # ───────────── what goes in the box ─────────────
    async def parcel(self, order: dict, cfg: Optional[dict] = None) -> dict:
        """Weight is the products' packed weights added up. When every product has a box size the parcel is their widest
        footprint, stacked; otherwise it is the shop's usual box."""
        cfg = cfg or await self.catalog.get_settings()
        lines = order.get("stock_lines") or {}
        rows = await self.db.shop_products.find({"_id": {"$in": [ObjectId(i) for i in lines]}}, {"weight_grams": 1, "length_cm": 1, "width_cm": 1, "height_cm": 1, "hsn_code": 1}).to_list(len(lines) or 1)
        found = {str(r["_id"]): r for r in rows}
        units = [(found.get(pid, {}), qty) for pid, qty in lines.items()]
        out = {"weight_grams": sum(int(p.get("weight_grams") or 500) * qty for p, qty in units) or 500}
        if units and all(p.get("length_cm") and p.get("width_cm") and p.get("height_cm") for p, _ in units):
            out.update(length_cm=max(p["length_cm"] for p, _ in units), width_cm=max(p["width_cm"] for p, _ in units), height_cm=round(sum(p["height_cm"] * qty for p, qty in units), 1))
        else:
            out.update(length_cm=cfg["default_box_length_cm"], width_cm=cfg["default_box_width_cm"], height_cm=cfg["default_box_height_cm"])
        out["hsn_code"] = ",".join(dict.fromkeys(p["hsn_code"] for p, _ in units if p.get("hsn_code")))
        return out

    @staticmethod
    def _payload(order: dict, parcel: dict, cfg: dict, ref: str) -> dict:
        a = order["address"]
        cod = order["payment"]["method"] == "cod"
        shipment = {
            "name": courier_text(a["name"]), "add": courier_text(", ".join(x for x in (a.get("line1"), a.get("line2"), a.get("landmark")) if x)),
            "pin": a["pincode"], "city": a["city"], "state": a["state"], "country": "India", "phone": a["phone"], "address_type": a.get("address_type") or "home",
            "order": ref, "order_date": from_stored(order["created_at"]).strftime("%Y-%m-%d %H:%M:%S"),
            "payment_mode": "COD" if cod else "Prepaid", "cod_amount": order["total"] if cod else 0, "total_amount": order["total"],
            "products_desc": courier_text(", ".join(f"{i['name']} {i.get('size_label') or ''} x{i['qty']}" for i in order["items"]))[:200],
            "quantity": str(sum(i["qty"] for i in order["items"])), "weight": str(parcel["weight_grams"]),
            "shipment_length": math.ceil(parcel["length_cm"]), "shipment_width": math.ceil(parcel["width_cm"]), "shipment_height": math.ceil(parcel["height_cm"]),  # whole cm "shipping_mode": "Surface",
            "seller_name": courier_text(cfg.get("legal_name") or "Blussit"), "seller_add": courier_text(cfg.get("address") or ""),
            "seller_gst_tin": cfg.get("gstin") or "", "hsn_code": parcel.get("hsn_code") or "", "seller_inv": ((order.get("invoice") or {}).get("number")) or order["order_no"],
        }
        # Nothing blank (only the details the shop has), and every text in the form the courier accepts.
        cleaned = {k: courier_text(v) if isinstance(v, str) else v for k, v in shipment.items()}
        return {k: v for k, v in cleaned.items() if v != ""}

    # ───────────── book ─────────────
    async def book(self, order_id: str, override: Optional[CourierParcel] = None) -> None:
        order = await self._order(order_id)
        cfg = await self.catalog.get_settings()
        booking = order.get("courier_booking") or {}
        if order["status"] not in BOOKABLE or (order["payment"]["method"] == "online" and order["payment"].get("status") != "paid"):
            raise ConflictException("Only a confirmed or packed order can be booked")
        if not cfg.get("pickup_location_name"):
            raise BadRequestException("Add your Delhivery pickup location name in Shop Settings first")
        if not settings.DELHIVERY_API_TOKEN:
            raise BadRequestException("Delhivery isn't connected: the API token is missing on the server")
        if booking.get("state") == "booked":
            raise ConflictException("This order is already booked with Delhivery")
        if not booking and (order.get("shipment") or {}).get("tracking_no"):
            raise ConflictException("This order already has a tracking number. Clear it first if you want Delhivery to book it")
        if order["total"] >= EWAY_BILL_FROM:
            raise BadRequestException("Parcels worth ₹50,000 or more need an e-way bill. Book this one in Delhivery One.")
        ref = booking.get("ref") or first_reference(order)
        claimed = await self.db.shop_orders.find_one_and_update(
            {"_id": order["_id"], "status": order["status"], "courier_booking.state": {"$nin": ["booking", "booked", "cancel_queued", "cancel_failed"]}},
            {"$set": {"courier_booking.state": "booking", "courier_booking.ref": ref, "courier_booking.claimed_at": now()}} if order.get("courier_booking")
            else {"$set": {"courier_booking": {"state": "booking", "ref": ref, "attempts": 0, "claimed_at": now()}}},
            return_document=ReturnDocument.AFTER,
        )
        if not claimed:
            raise ConflictException("This order is being booked already")

        parcel = {**await self.parcel(order, cfg), **(booking.get("override") or {}), **(override.model_dump(exclude_none=True) if override else {})}
        if override:
            await self._set(order, override=override.model_dump(exclude_none=True))
        attempts = int(booking.get("attempts") or 0)
        try:
            waybill = await self._existing(ref) if attempts else None  # an earlier try may have reached Delhivery
            if not waybill:
                try:
                    waybill = await delhivery.create_shipment(self._payload(order, parcel, cfg, ref), cfg["pickup_location_name"])
                except CourierError as exc:
                    waybill = await self._existing(ref) if "duplicate" in exc.message.lower() else None
                    if not waybill:
                        raise
        except CourierError as exc:
            attempts += 1
            again = exc.retry and attempts < MAX_ATTEMPTS
            await self._set(order, state="queued" if again else "failed", attempts=attempts, error=exc.message,
                            next_at=now() + timedelta(minutes=BACKOFF_MINUTES[min(attempts, len(BACKOFF_MINUTES)) - 1]))
            if not again:
                await self._flag(order, f"Courier booking failed: {exc.message}")
            return

        await self._set(order, state="booked", waybill=waybill, error="", attempts=0, booked_at=now(), checked_at=None, status="Manifested", status_type="UD",
                        parcel={k: parcel[k] for k in ("weight_grams", "length_cm", "width_cm", "height_cm")})
        await self.db.shop_orders.update_one({"_id": order["_id"]}, {"$set": {"shipment": {"courier": "Delhivery", "tracking_no": waybill, "tracking_url": _tracking_url(waybill), "expected_delivery": None}}})
        await self._unflag(order)
        fresh = await self._order(order_id)
        if fresh["status"] == "cancelled":  # cancelled while we were booking it
            await self.cancel_booking(fresh)

    async def _existing(self, ref: str) -> Optional[str]:
        return next((str(s["AWB"]) for s in await delhivery.track(ref=ref) if s.get("AWB")), None)

    # ───────────── cancel ─────────────
    async def cancel_booking(self, order: dict) -> None:
        """Withdraws the parcel. Safe to call for any order; failures are retried or flagged, never raised."""
        booking = order.get("courier_booking") or {}
        state = booking.get("state")
        if state in ("queued", "failed"):
            await self._set(order, state="cancelled", attempts=0)
            return await self._unflag(order)
        if state not in ("booked", "cancel_queued", "cancel_failed"):
            return
        try:
            await delhivery.cancel_shipment(booking["waybill"])
        except CourierError as exc:
            tries = int(booking.get("cancel_attempts") or 0) + 1
            again = exc.retry and tries < MAX_ATTEMPTS
            await self._set(order, state="cancel_queued" if again else "cancel_failed", cancel_attempts=tries, error=exc.message, next_at=now() + timedelta(minutes=BACKOFF_MINUTES[min(tries, len(BACKOFF_MINUTES)) - 1]))
            if not again:
                await self._flag(order, f"Delhivery did not cancel parcel {booking['waybill']}: {exc.message}")
            return
        # A cancelled reference can't be used again, so a re-booking gets the next one.
        count = int(booking.get("cancellations") or 0) + 1
        await self._set(order, state="cancelled", cancellations=count, ref=f"{first_reference(order)}-{count + 1}", cancelled_waybill=booking["waybill"], waybill=None, error="", attempts=0, cancel_attempts=0)
        await self.db.shop_orders.update_one({"_id": order["_id"], "shipment.tracking_no": booking["waybill"], "status": {"$ne": "shipped"}}, {"$unset": {"shipment": ""}})
        await self._unflag(order)

    async def cancel_by_admin(self, order_id: str) -> None:
        order = await self._order(order_id)
        if order["status"] not in BOOKABLE:
            raise ConflictException("The parcel can only be withdrawn before it is shipped")
        if (order.get("courier_booking") or {}).get("state") not in ("queued", "failed", "booked", "cancel_queued", "cancel_failed"):
            raise ConflictException("There is no courier booking to cancel")
        await self.cancel_booking(order)
        after = (await self._order(order_id))["courier_booking"]
        if after["state"] in ("cancel_queued", "cancel_failed"):
            raise BadRequestException(after.get("error") or "Delhivery didn't cancel it yet")

    # ───────────── follow ─────────────
    async def sync(self, orders: list[dict]) -> int:
        """Asks Delhivery where these booked parcels are. Returns how many changed. Raises CourierError."""
        by_waybill = {o["courier_booking"]["waybill"]: o for o in orders if (o.get("courier_booking") or {}).get("waybill")}
        waybills, changed = list(by_waybill), 0
        for i in range(0, len(waybills), BATCH):
            chunk = waybills[i:i + BATCH]
            records = await delhivery.track(waybills=chunk)
            for rec in records:
                order = by_waybill.get(str(rec.get("AWB")))
                if order:
                    changed += await self._apply(order, rec)
            await self.db.shop_orders.update_many({"courier_booking.waybill": {"$in": chunk}}, {"$set": {"courier_booking.checked_at": now()}})
        return changed

    async def _apply(self, order: dict, rec: dict) -> int:
        st = rec.get("Status") or {}
        status, kind = str(st.get("Status") or ""), str(st.get("StatusType") or "")
        before = order.get("courier_booking") or {}
        scans = [{"at": _ist(d.get("ScanDateTime")), "what": d.get("Scan") or d.get("Instructions") or "", "where": d.get("ScannedLocation") or ""}
                 for d in (s.get("ScanDetail") or {} for s in rec.get("Scans") or [])][-20:]
        await self._set(order, status=status, status_type=kind, location=st.get("StatusLocation") or "", status_at=_ist(st.get("StatusDateTime")), instructions=st.get("Instructions") or "", scans=scans)
        expected = str(rec.get("ExpectedDeliveryDate") or rec.get("PromisedDeliveryDate") or "")[:10]
        if expected:
            await self.db.shop_orders.update_one({"_id": order["_id"], "shipment.courier": "Delhivery"}, {"$set": {"shipment.expected_delivery": expected}})

        returning = kind in ("RT", "RTO") or status in ("RTO", "DTO", "Returned")
        moved = 0
        if returning:
            moved += await self._advance(order, "shipped", tell=False)
            await self._flag(order, "Delhivery is returning this parcel to you. Once it arrives, mark the order Returned.")
        elif kind == "DL" and status == "Delivered":
            moved += await self._advance(order, "shipped", tell=False)
            moved += await self._advance(order, "delivered")
        elif kind == "UD" and status in ("In Transit", "Pending", "Dispatched"):
            moved += await self._advance(order, "shipped")
        return 1 if moved or status != before.get("status") else 0

    async def _advance(self, order: dict, to: str, tell: bool = True) -> int:
        ts = now()
        came_from = BOOKABLE if to == "shipped" else ("shipped",)
        upd = {"status": to, "updated_at": ts}
        if to == "shipped":
            upd["shipment.shipped_at"] = ts
        if to == "delivered" and order["payment"]["method"] == "cod":
            upd["payment.status"] = "cod_collected"
        claimed = await self.db.shop_orders.find_one_and_update(
            {"_id": order["_id"], "status": {"$in": list(came_from)}},
            {"$set": upd, "$push": {"timeline": {"status": to, "at": ts, "by": "delhivery", "note": ""}}},
            return_document=ReturnDocument.AFTER,
        )
        if claimed and tell:
            from app.services.shop_order_service import ShopOrderService

            await ShopOrderService(self.db)._tell_customer(claimed, to)
        return 1 if claimed else 0

    async def check_before_cancel(self, order: dict) -> dict:
        """The latest from the courier before an order is cancelled: a parcel picked up since the last check must not be
        cancelled and refunded as if it were still here. If Delhivery can't be asked, what we know stands."""
        if (order.get("courier_booking") or {}).get("state") != "booked" or order["status"] not in BOOKABLE:
            return order
        try:
            await self.sync([order])
        except CourierError as exc:
            logger.warning("Could not check %s before cancelling: %s", order["order_no"], exc.message)
        return await self._order(str(order["_id"]))

    async def refresh(self, order_id: str) -> None:
        order = await self._order(order_id)
        if (order.get("courier_booking") or {}).get("state") != "booked":
            raise ConflictException("This order is not booked with Delhivery")
        try:
            await self.sync([order])
        except CourierError as exc:
            raise BadRequestException(exc.message) from exc

    async def refresh_all(self) -> dict:
        orders = await self.db.shop_orders.find({"courier_booking.state": "booked", "status": {"$in": list(ON_THE_WAY)}}).to_list(500)
        try:
            changed = await self.sync(orders)
        except CourierError as exc:
            raise BadRequestException(exc.message) from exc
        return {"checked": len(orders), "changed": changed}

    # ───────────── label + pickup ─────────────
    async def _booked(self, order_id: str) -> dict:
        order = await self._order(order_id)
        if (order.get("courier_booking") or {}).get("state") != "booked":
            raise ConflictException("Book the order with Delhivery first")
        return order

    async def label_pdf(self, order_id: str, size: str = "4x6") -> tuple[bytes, str]:
        """Our standard shipping label for a booked parcel."""
        order = await self._booked(order_id)
        waybill = order["courier_booking"]["waybill"]
        pdf = build_label(order, await self.catalog.get_settings(), await delhivery.sort_code(waybill), size)
        return pdf, f"label-{order['order_no']}-{waybill}.pdf"

    async def label(self, order_id: str) -> dict:
        """Delhivery's own label, for comparison."""
        booking = (await self._booked(order_id))["courier_booking"]
        try:
            return {"url": await delhivery.label_url(booking["waybill"])}
        except CourierError as exc:
            raise BadRequestException(exc.message) from exc

    async def pickup(self, p: PickupRequest) -> dict:
        cfg = await self.catalog.get_settings()
        if not cfg.get("pickup_location_name"):
            raise BadRequestException("Add your Delhivery pickup location name in Shop Settings first")
        if p.pickup_date < datetime.now(IST).date():
            raise BadRequestException("Choose today or a later date")
        try:
            pickup_id = await delhivery.request_pickup(cfg["pickup_location_name"], p.pickup_date.isoformat(), f"{p.pickup_time}:00", p.package_count)
        except CourierError as exc:
            raise BadRequestException(exc.message) from exc
        last = {"id": pickup_id, "date": p.pickup_date.isoformat(), "time": p.pickup_time, "count": p.package_count}
        await self.db.shop_settings.update_one({"_id": "main"}, {"$set": {"last_pickup": last}}, upsert=True)
        return last

    async def summary(self) -> dict:
        cfg = await self.catalog.get_settings()
        return {
            "connected": bool(settings.DELHIVERY_API_TOKEN),
            "pickup_location_name": cfg.get("pickup_location_name") or "",
            "auto_book": bool(cfg.get("courier_auto_book")),
            "awaiting_pickup": await self.db.shop_orders.count_documents({"courier_booking.state": "booked", "status": {"$in": list(BOOKABLE)}}),
            "last_pickup": cfg.get("last_pickup"),
        }

    # ───────────── background worker ─────────────
    async def sweep(self) -> None:
        if not settings.DELHIVERY_API_TOKEN:
            return
        ts = now()
        # A worker that died mid-booking: try again, looking the reference up first.
        await self.db.shop_orders.update_many({"courier_booking.state": "booking", "courier_booking.claimed_at": {"$lt": ts - STUCK_AFTER}},
                                              {"$set": {"courier_booking.state": "queued", "courier_booking.next_at": ts}, "$inc": {"courier_booking.attempts": 1}})
        for order in await self.db.shop_orders.find({"courier_booking.state": "queued", "courier_booking.next_at": {"$lte": ts}}).limit(10).to_list(10):
            if order["status"] not in BOOKABLE:
                await self._set(order, state="cancelled")
                continue
            try:
                await self.book(str(order["_id"]))
            except AppException as exc:
                await self._set(order, state="failed", error=exc.message)
                await self._flag(order, f"Courier booking failed: {exc.message}")
        for order in await self.db.shop_orders.find({"courier_booking.state": "cancel_queued", "courier_booking.next_at": {"$lte": ts}}).limit(10).to_list(10):
            await self.cancel_booking(order)
        due = await self.db.shop_orders.find({
            "courier_booking.state": "booked", "status": {"$in": list(ON_THE_WAY)},
            "$or": [{"courier_booking.checked_at": None}, {"courier_booking.checked_at": {"$lt": ts - TRACK_EVERY}}],
        }).sort("courier_booking.checked_at", 1).limit(100).to_list(100)
        if due:
            try:
                await self.sync(due)
            except CourierError as exc:
                logger.warning("Delhivery tracking failed: %s", exc.message)
