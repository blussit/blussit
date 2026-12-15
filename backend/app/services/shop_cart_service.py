"""Cart recovery: what a signed-in customer has sitting in their cart, server-side, so the admin
can see it and nudge them on WhatsApp if they never check out. The cart itself is still owned by
the browser (localStorage prices it live); this is a read-only mirror the client pushes up on every
change, purely for this admin view — nothing here is ever charged or trusted for a real order.
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.exceptions import BadRequestException, ConflictException, NotFoundException
from app.schemas.shop_schema import CartLine
from app.services.notification_service import NotificationService
from app.services.whatsapp_intent import SITE_URL
from app.utils.timezone import from_stored

REMINDER_COOLDOWN_HOURS = 6

_FAILURE_TEXT = {
    "no_template": "No open WhatsApp chat with them and no approved template is available right now",
    "opted_out": "They've opted out of WhatsApp messages",
    "no_recipient": "They have no WhatsApp number on file",
    "no_phone": "They have no phone number on file",
    "business_number": "That number can't be messaged",
    "auth": "WhatsApp isn't configured correctly",
    "rejected": "WhatsApp rejected the message",
    "transport": "Couldn't reach WhatsApp — try again shortly",
    "undelivered": "WhatsApp accepted it but couldn't deliver it",
    "window_closed": "No approved template and the 24-hour chat window is closed",
}


def now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class ShopCartService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.notifications = NotificationService(db)

    async def sync(self, customer_id: str, items: list[CartLine]) -> None:
        """Called on every cart change while signed in. An empty cart just removes the row —
        a customer who bought (or emptied their cart) drops off the recovery list on its own."""
        if not items:
            await self.db.shop_carts.delete_one({"_id": customer_id})
            return
        await self.db.shop_carts.update_one(
            {"_id": customer_id},
            {"$set": {"items": [i.model_dump() for i in items[:30]], "updated_at": now()}},
            upsert=True,
        )

    async def _resolve_lines(self, items: list[dict]) -> list[dict]:
        """What to show for each line — name, picture, a link, current price. Anything no longer
        there (deleted, hidden) is left out rather than shown broken."""
        out = []
        for it in items:
            if not ObjectId.is_valid(it.get("id", "")):
                continue
            if it.get("kind") == "combo":
                c = await self.db.shop_combos.find_one({"_id": ObjectId(it["id"]), "is_deleted": {"$ne": True}, "is_active": True})
                if not c:
                    continue
                out.append({"kind": "combo", "id": it["id"], "name": c["title"], "url": f"{SITE_URL}/products", "image": c.get("image"), "price": round(float(c["price"])), "qty": it["qty"]})
            else:
                p = await self.db.shop_products.find_one({"_id": ObjectId(it["id"]), "is_deleted": {"$ne": True}, "is_active": True})
                if not p:
                    continue
                out.append({"kind": "product", "id": it["id"], "name": p["name"], "url": f"{SITE_URL}/products/{p['slug']}", "image": (p.get("images") or [None])[0], "price": round(float(p["price"])), "qty": it["qty"]})
        return out

    async def admin_list(self, page: int = 1, page_size: int = 20) -> tuple[list[dict], int]:
        total = await self.db.shop_carts.count_documents({})
        rows = await self.db.shop_carts.find({}).sort([("updated_at", -1)]).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
        cust_ids = [ObjectId(r["_id"]) for r in rows if ObjectId.is_valid(r["_id"])]
        customers = {str(c["_id"]): c for c in await self.db.users.find({"_id": {"$in": cust_ids}}).to_list(len(cust_ids) or 1)}
        out = []
        for r in rows:
            cust = customers.get(r["_id"])
            if not cust:
                continue  # the account itself is gone; nothing to show or reach
            lines = await self._resolve_lines(r.get("items") or [])
            if not lines:
                continue  # everything in it is gone too
            out.append({
                "id": r["_id"], "customer_id": r["_id"], "customer_name": cust.get("full_name"), "phone": cust.get("phone"),
                "items": lines, "item_count": sum(l["qty"] for l in lines), "cart_value": sum(l["price"] * l["qty"] for l in lines),
                # Written as an aware UTC instant (now()); Mongo hands it back naive on read, which
                # from_stored() must convert (to IST, not left as UTC) before it's serialised, or the
                # frontend reads the naive digits as its own local time — the 5.5-hour bug.
                "updated_at": from_stored(r["updated_at"]), "last_reminded_at": from_stored(r["last_reminded_at"]) if r.get("last_reminded_at") else None,
                "marketing_opt_out": bool(cust.get("marketing_opt_out")),
            })
        return out, total

    async def send_reminder(self, customer_id: str, actor_id: str, actor_role: str, actor_center_id: str | None) -> dict:
        """Sends through the same approved "universal message" template staff already use to write
        a customer directly (Hi {name}, {message} — Team Blussit) — proven, already rate-capped
        against accidental repeat sends (NotificationService.send_universal_message), audited the
        same way. The only thing added here is our own cooldown and respecting the customer's own
        "no reminders/offers" switch, which that general-purpose path doesn't assume for every
        message a staff member might type."""
        cart = await self.db.shop_carts.find_one({"_id": customer_id})
        if not cart or not cart.get("items"):
            raise NotFoundException("This customer's cart is empty")
        last = _aware(cart.get("last_reminded_at"))
        if last and now() - last < timedelta(hours=REMINDER_COOLDOWN_HOURS):
            wait = REMINDER_COOLDOWN_HOURS - int((now() - last).total_seconds() // 3600)
            raise ConflictException(f"Already reminded within the last {REMINDER_COOLDOWN_HOURS} hours — try again in about {max(wait, 1)}h")
        if not ObjectId.is_valid(customer_id):
            raise NotFoundException("Customer not found")
        cust = await self.db.users.find_one({"_id": ObjectId(customer_id)})
        if not cust or not cust.get("phone"):
            raise NotFoundException("Customer not found")
        if cust.get("marketing_opt_out"):
            raise BadRequestException("They've opted out of WhatsApp reminders and offers")
        lines = await self._resolve_lines(cart["items"])
        if not lines:
            raise BadRequestException("Nothing in this cart is still available to buy")

        def _line(l: dict) -> str:
            qty_note = f" (x{l['qty']})" if l["qty"] > 1 else ""
            return f"- {l['name']}{qty_note}: {l['url']}"

        shown, rest = lines[:5], len(lines) - 5
        item_lines = "\n".join(_line(l) for l in shown) + (f"\n+ {rest} more item{'s' if rest != 1 else ''} in your cart" if rest > 0 else "")
        message = f"You still have these waiting in your cart:\n{item_lines}\n\nComplete your order: {SITE_URL}/checkout"
        result = await self.notifications.send_universal_message(actor_id, actor_role, actor_center_id, customer_id, message)
        if result["status"] != "sent":
            raise BadRequestException(_FAILURE_TEXT.get(result.get("failure") or "", result.get("error") or "Couldn't send on WhatsApp right now"))
        await self.db.shop_carts.update_one({"_id": customer_id}, {"$set": {"last_reminded_at": now()}})
        return {"sent": True}
