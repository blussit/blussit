"""Build Your Plan (founder 2026-12-18): the customer chooses a car type, which
washes and how many of each; the discount grows with the number of washes
(admin tiers) and every price is the city price of the service center that
will do the washes.

There is exactly ONE pricing function: CustomPlanService._price — the same code
that prices a staff-built custom plan, now city-aware (services/city_pricing)
and able to apply a tier percent. The quote, the customer purchase and the
staff sale all call it; a client total is only compared (`expected_total`) and
a change is refused (PRICE_CHANGED), never charged.

Purchase reuses the custom plan cart end to end: the customer's cart is saved
as a draft, paid through the normal Razorpay checkout (purpose "custom_plan",
settled by _apply_order_paid -> CustomPlanService.activate_from_payment) and a
staff sale sends the cart's link or takes cash through the cart's own methods.
The plan stores the city, the discount percent and each service's per-wash
price paid, so what the customer paid never moves when a city price changes;
it is redeemable only in that city (subscription_service._custom_consumption).
"""
import logging

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.authz import resolve_grant_center_id
from app.core.exceptions import BadRequestException, ForbiddenException, NotFoundException
from app.schemas.custom_plan_schema import CustomPlanCar, CustomPlanItem
from app.services import plan_builder_settings as settings_store
from app.services.city_pricing import center_city
from app.services.custom_plan_service import OPEN_STATUSES, CustomPlanService
from app.utils.money import round_rupees
from app.utils.timezone import now_ist

logger = logging.getLogger(__name__)

SOURCE = "plan_builder"


class PlanBuilderService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.carts = CustomPlanService(db)

    async def config(self) -> dict:
        return {"tiers": await settings_store.get_tiers(self.db), "max_per_service": settings_store.MAX_PER_SERVICE}

    # ------------------------------------------------------------------
    # Which center — and so which city's prices
    # ------------------------------------------------------------------

    async def resolve_center(self, payload, *, actor_role: str | None, actor_center_id: str | None, customer_id: str | None = None) -> dict:
        """A manager: their own center. An admin: the one they picked, else
        the one serving the address. A customer / visitor: ONLY the one
        serving the address (a center id sent by them is ignored)."""
        from app.services.booking_service import BookingService

        bookings = BookingService(self.db)
        staff = actor_role in ("manager", "admin")
        if actor_role == "manager":
            center_id = resolve_grant_center_id("manager", actor_center_id, None)
            return await bookings.chosen_center(center_id)
        if actor_role == "admin" and payload.service_center_id:
            return await bookings.chosen_center(payload.service_center_id)
        address: dict | None = None
        if payload.address_id and customer_id:
            saved = await self.db.addresses.find_one({"_id": ObjectId(payload.address_id), "is_deleted": {"$ne": True}})
            if not saved or str(saved.get("owner_id")) != str(customer_id):
                raise NotFoundException("Address not found")
            address = {"latitude": saved.get("latitude"), "longitude": saved.get("longitude"), "pincode": (saved.get("pincode") or "").strip()}
        elif payload.address is not None:
            a = payload.address
            address = {"latitude": a.latitude, "longitude": a.longitude, "pincode": (a.pincode or "").strip()}
        if address is None or (address["latitude"] is None and not address["pincode"]):
            raise BadRequestException("Add your address to see your price." if not staff else "Pick the service center, or the customer's address.")
        center, _km = await bookings._resolve_service_center(address, allow_pinless=staff)
        return center

    # ------------------------------------------------------------------
    # Pricing (one function: CustomPlanService._price)
    # ------------------------------------------------------------------

    async def _priced(
        self, payload, center: dict, *, actor_role: str, customer_id: str | None, resolve: bool, saved_cars: bool = True, car: CustomPlanCar | None = None,
    ) -> tuple[dict, int]:
        """(the priced cart, total washes). `car` = the named car (create);
        without it the quote prices the car TYPE alone."""
        items = [CustomPlanItem(service_id=i.service_id, count=i.count) for i in payload.items]
        washes = sum(i.count for i in items)
        percent, _next = settings_store.discount_for(await settings_store.get_tiers(self.db), washes)
        car = car or CustomPlanCar(vehicle_type=payload.vehicle_type_id, items=items)
        car = car.model_copy(update={"items": items})
        priced = await self.carts._price(
            [car], 0, actor_role, customer_id, resolve=resolve, saved_cars=saved_cars, city=center_city(center), percent=percent,
        )
        return priced, washes

    async def _view(self, priced: dict, center: dict, washes: int) -> dict:
        city = center_city(center)
        car = priced["cars"][0]
        subtotal = int(round_rupees(priced["subtotal"]))
        discount = int(round_rupees(priced["discount_amount"]))
        total = subtotal - discount
        percent = int(priced.get("discount_percent") or 0)
        _p, nxt = settings_store.discount_for(await settings_store.get_tiers(self.db), washes)
        return {
            "service_center_id": str(center["_id"]), "center_name": center.get("name"), "city": city,
            "vehicle_type_id": car.get("vehicle_type"), "vehicle_type_name": car.get("vehicle_type_name"),
            "lines": [
                {
                    "service_id": i["service_id"], "name": i["service_name"], "count": int(i["count"]),
                    "unit_price": int(round_rupees(i["unit_price"])), "line_total": int(round_rupees(i["line_total"])),
                    "online_only": bool(i.get("online_only")),
                }
                for i in car["items"]
            ],
            "total_washes": washes, "discount_percent": percent, "subtotal": subtotal, "discount_amount": discount,
            "total": total, "per_wash_effective": int(round_rupees(total / washes)) if washes else 0,
            "next_tier": {"min_washes": nxt["min_washes"], "percent": nxt["percent"], "more_washes": nxt["min_washes"] - washes} if nxt else None,
        }

    async def quote(self, payload, *, actor_role: str | None = None, actor_center_id: str | None = None, customer_id: str | None = None) -> dict:
        center = await self.resolve_center(payload, actor_role=actor_role, actor_center_id=actor_center_id, customer_id=customer_id)
        priced, washes = await self._priced(payload, center, actor_role=actor_role or "customer", customer_id=None, resolve=False, saved_cars=False)
        return await self._view(priced, center, washes)

    # ------------------------------------------------------------------
    # The car
    # ------------------------------------------------------------------

    async def _car(self, payload, customer_id: str | None) -> CustomPlanCar:
        if payload.vehicle_id:
            if not customer_id:
                raise BadRequestException("Pick the customer first to use one of their saved cars.")
            vehicle = await self.db.vehicles.find_one({"_id": ObjectId(payload.vehicle_id), "owner_id": customer_id, "is_deleted": {"$ne": True}})
            if not vehicle:
                raise NotFoundException("Vehicle not found")
            if vehicle.get("vehicle_type") != payload.vehicle_type_id:
                raise BadRequestException("That car isn't this car type — pick the car type it is, or another car.")
            return CustomPlanCar(vehicle_id=payload.vehicle_id, items=[CustomPlanItem(service_id=i.service_id, count=i.count) for i in payload.items])
        return CustomPlanCar(
            vehicle_type=payload.vehicle_type_id, registration_number=payload.registration_number,
            items=[CustomPlanItem(service_id=i.service_id, count=i.count) for i in payload.items],
        )

    @staticmethod
    def _ensure_total(quote: dict, expected_total: int) -> None:
        if int(expected_total) != int(quote["total"]):
            from app.services.booking_service import PriceChangedException

            raise PriceChangedException(
                f"The price is now ₹{quote['total']} — please check it and confirm again.", {"total": quote["total"], "quote": quote},
            )

    # ------------------------------------------------------------------
    # Customer purchase -> Razorpay checkout
    # ------------------------------------------------------------------

    async def create_for_customer(self, customer_id: str, payload) -> dict:
        from app.schemas.payment_schema import CreateOrderRequest
        from app.services.payment_service import PaymentService

        center = await self.resolve_center(payload, actor_role="customer", actor_center_id=None, customer_id=customer_id)
        car = await self._car(payload, customer_id)
        priced, washes = await self._priced(payload, center, actor_role="customer", customer_id=customer_id, resolve=False, car=car)
        quote = await self._view(priced, center, washes)
        self._ensure_total(quote, payload.expected_total)
        if quote["total"] <= 0:
            raise BadRequestException("This plan has nothing to pay — pick at least one wash.")
        # Only now is the plate saved on the account (nothing was written before the total was agreed).
        priced, washes = await self._priced(payload, center, actor_role="customer", customer_id=customer_id, resolve=True, car=car)
        await self.carts._refuse_cars_on_live_pass(customer_id, priced["cars"])
        # One open plan of their own at a time: an abandoned earlier try is closed.
        now = now_ist()
        await self.carts.carts.update_many(
            {"customer_id": customer_id, "created_by": customer_id, "source": SOURCE, "status": {"$in": list(OPEN_STATUSES)}},
            {"$set": {"status": "cancelled", "cancelled_at": now, "updated_at": now}},
        )
        cart = await self.carts.save_priced_cart(
            customer_id, str(center["_id"]), priced, actor_id=customer_id, actor_role="customer", extra={"source": SOURCE},
        )
        checkout = await PaymentService(self.db).create_order(
            customer_id, CreateOrderRequest(purpose="custom_plan", custom_plan_id=str(cart["_id"])),
        )
        return {**checkout, "custom_plan_id": str(cart["_id"]), "quote": quote}

    # ------------------------------------------------------------------
    # Staff sale: link or cash
    # ------------------------------------------------------------------

    async def create_for_staff(self, payload, *, actor_id: str, actor_role: str, actor_center_id: str | None) -> dict:
        if actor_role not in ("manager", "admin"):
            raise ForbiddenException("Only a manager or admin can sell a plan for a customer.")
        center = await self.resolve_center(payload, actor_role=actor_role, actor_center_id=actor_center_id, customer_id=payload.customer_id)
        center_id = str(center["_id"])
        # Same customer rules as a staff custom plan: known to the center for saved cars.
        preview_customer, saved_cars = await self.carts._customer_for(payload, actor_role, actor_center_id, create=False)
        preview_id = str(preview_customer["_id"]) if preview_customer else None
        car = await self._car(payload, preview_id if saved_cars else None)
        priced, washes = await self._priced(payload, center, actor_role=actor_role, customer_id=preview_id, resolve=False, saved_cars=saved_cars, car=car)
        quote = await self._view(priced, center, washes)
        self._ensure_total(quote, payload.expected_total)
        if payload.payment == "cash":
            online = [line["name"] for line in quote["lines"] if line["online_only"]]
            if online:
                raise BadRequestException(f"{', '.join(online)} can only be paid online — send the payment link instead.")
        if quote["total"] <= 0:
            raise BadRequestException("This plan has nothing to pay — pick at least one wash.")
        customer, saved_cars = await self.carts._customer_for(payload, actor_role, actor_center_id)
        customer_id = str(customer["_id"])
        car = await self._car(payload, customer_id if saved_cars else None)
        priced, washes = await self._priced(
            payload, center, actor_role=actor_role, customer_id=customer_id, resolve=True, saved_cars=saved_cars, car=car,
        )
        await self.carts._refuse_cars_on_live_pass(customer_id, priced["cars"])
        cart = await self.carts.save_priced_cart(
            customer_id, center_id, priced, actor_id=actor_id, actor_role=actor_role, note=payload.note, extra={"source": SOURCE},
        )
        cart_id = str(cart["_id"])
        actor = {"actor_id": actor_id, "actor_role": actor_role, "actor_center_id": actor_center_id}
        if payload.payment == "cash":
            result = await self.carts.mark_cash_paid(cart_id, expected_revision=1, note=payload.note, **actor)
            return {"payment": "cash", "quote": quote, "custom_plan": result["custom_plan"], "activated": result.get("activated"), "skipped": result.get("skipped")}
        sent = await self.carts.send_link(cart_id, expected_revision=1, send_whatsapp=payload.send_whatsapp, **actor)
        return {"payment": "link", "quote": quote, "custom_plan": sent["custom_plan"], "short_url": sent["short_url"], "amount": sent["amount"], "sent": sent["sent"]}
