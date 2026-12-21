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
from app.services.city_pricing import center_city, city_key, display_city_for, price_city_of, pricing_city, resolve_city
from app.services.custom_plan_service import OPEN_STATUSES, CustomPlanService
from app.utils.money import round_rupees
from app.utils.timezone import now_ist

logger = logging.getLogger(__name__)

SOURCE = "plan_builder"


class PlanBuilderService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.carts = CustomPlanService(db)

    async def config(self, city: str | None = None) -> dict:
        # A customer's city ("Noida") means the serving center's city ("Delhi/NCR"), whose tiers apply.
        return {"tiers": await settings_store.get_tiers(self.db, await price_city_of(self.db, city)), "max_per_service": settings_store.MAX_PER_SERVICE}

    async def _served_city(self, name: str | None) -> str:
        """The visitor's city spelt as the served list spells it; a city we
        don't serve (or none) is "" — primary prices."""
        # Accepts the customer-facing name ("Noida") or the center's own city; answers the city whose prices apply.
        return await pricing_city(self.db, name)

    # ------------------------------------------------------------------
    # Which center — and so which city's prices
    # ------------------------------------------------------------------

    async def resolve_center(
        self, payload, *, actor_role: str | None, actor_center_id: str | None, customer_id: str | None = None, city_only_ok: bool = False,
    ) -> dict | None:
        """A manager: their own center. An admin: the one they picked, else
        the one serving the address. A customer / visitor: ONLY the one
        serving the address (a center id sent by them is ignored). With
        `city_only_ok` (the quote) a visitor who hasn't given an address yet
        gets None — priced by their city until the address decides the center."""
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
            if not staff and city_only_ok:
                return None  # a visitor still choosing: priced by their city, no center yet
            raise BadRequestException("Add your address to see your price." if not staff else "Pick the service center, or the customer's address.")
        center, _km = await bookings._resolve_service_center(address, allow_pinless=staff, city=getattr(payload, "city", None))
        return center

    # ------------------------------------------------------------------
    # Pricing (one function: CustomPlanService._price)
    # ------------------------------------------------------------------

    @staticmethod
    def _staff_extras(payload, actor_role: str | None) -> tuple[int, int]:
        """(extra %, extra ₹) staff give on top of the city's tier discount.
        Only a manager / admin may — a customer or visitor who sends either
        is refused, never quietly priced differently."""
        percent, amount = int(payload.extra_discount_percent or 0), int(payload.extra_discount_amount or 0)
        if not (percent or amount):
            return 0, 0
        if actor_role not in ("manager", "admin"):
            raise ForbiddenException("Only a manager or admin can give an extra discount.")
        return percent, amount

    async def _priced(
        self, payload, center: dict | None, *, actor_role: str, customer_id: str | None, resolve: bool, saved_cars: bool = True,
        car: CustomPlanCar | None = None, city: str | None = None, extras: tuple[int, int] = (0, 0),
    ) -> tuple[dict, int]:
        """(the priced cart, total washes). `car` = the named car (create);
        without it the quote prices the car TYPE alone. The city is the
        center's; with no center yet (a visitor still choosing) it is the
        city passed in ("" = primary prices)."""
        items = [CustomPlanItem(service_id=i.service_id, count=i.count) for i in payload.items]
        washes = sum(i.count for i in items)
        city = center_city(center) if center else (city or "")
        percent, _next = settings_store.discount_for(await settings_store.get_tiers(self.db, city), washes)
        car = car or CustomPlanCar(vehicle_type=payload.vehicle_type_id, items=items)
        car = car.model_copy(update={"items": items})
        priced = await self.carts._price(
            [car], extras[1], actor_role, customer_id, resolve=resolve, saved_cars=saved_cars, city=city, percent=percent,
            extra_percent=extras[0],
        )
        return priced, washes

    async def _view(self, priced: dict, center: dict | None, washes: int, city: str | None = None, *, picked: str | None = None, address: dict | None = None) -> dict:
        city = center_city(center) if center else (city or "")
        # What the customer is told: their pick when the center covers it, else the location's own city — never the
        # center's management name (`city` stays that key, for prices and staff screens).
        if center:
            shown = display_city_for(center, picked, address)
        else:
            found = await resolve_city(self.db, picked) if picked else None
            shown = found["display"] if found else city
        car = priced["cars"][0]
        subtotal = int(round_rupees(priced["subtotal"]))
        discount = int(round_rupees(priced["discount_amount"]))
        total = subtotal - discount
        percent = int(priced.get("discount_percent") or 0)
        tiers = await settings_store.get_tiers(self.db, city)
        _p, nxt = settings_store.discount_for(tiers, washes)
        return {
            "service_center_id": str(center["_id"]) if center else None, "center_name": center.get("name") if center else None,
            "city": city, "display_city": shown, "tiers": tiers,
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
            # discount_amount = tier + staff's extra; the steps, in order:
            "tier_discount_amount": int(priced.get("tier_discount_amount") or 0),
            "extra_discount_percent": int(priced.get("extra_discount_percent") or 0),
            "extra_discount_percent_amount": int(priced.get("extra_discount_percent_amount") or 0),
            "extra_discount_amount": int(priced.get("extra_discount_amount") or 0),
            "extra_discount_total": int(priced.get("extra_discount_total") or 0),
            "total": total, "per_wash_effective": int(round_rupees(total / washes)) if washes else 0,
            "next_tier": {"min_washes": nxt["min_washes"], "percent": nxt["percent"], "more_washes": nxt["min_washes"] - washes} if nxt else None,
        }

    @staticmethod
    def _shown(payload) -> dict:
        """What names the city the customer is told: their pick and their address's own city."""
        a = getattr(payload, "address", None)
        return {"picked": getattr(payload, "city", None), "address": {"city": getattr(a, "city", None)} if a is not None else None}

    async def quote(self, payload, *, actor_role: str | None = None, actor_center_id: str | None = None, customer_id: str | None = None) -> dict:
        center = await self.resolve_center(
            payload, actor_role=actor_role, actor_center_id=actor_center_id, customer_id=customer_id, city_only_ok=True,
        )
        city = "" if center else await self._served_city(payload.city)
        priced, washes = await self._priced(
            payload, center, actor_role=actor_role or "customer", customer_id=None, resolve=False, saved_cars=False, city=city,
            extras=self._staff_extras(payload, actor_role),
        )
        return await self._view(priced, center, washes, city, **self._shown(payload))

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

        self._staff_extras(payload, "customer")
        center = await self.resolve_center(payload, actor_role="customer", actor_center_id=None, customer_id=customer_id)
        car = await self._car(payload, customer_id)
        priced, washes = await self._priced(payload, center, actor_role="customer", customer_id=customer_id, resolve=False, car=car)
        quote = await self._view(priced, center, washes, **self._shown(payload))
        self._ensure_total(quote, payload.expected_total)
        if quote["total"] <= 0:
            raise BadRequestException("This plan has nothing to pay — pick at least one wash.")
        # Only now is the plate saved on the account (nothing was written before the total was agreed).
        priced, washes = await self._priced(payload, center, actor_role="customer", customer_id=customer_id, resolve=True, car=car)
        await self.carts._refuse_cars_on_live_pass(customer_id, priced["cars"])
        # One open plan of their own at a time: an abandoned earlier try is closed.
        await self._close_open_builder_carts(customer_id)
        cart = await self.carts.save_priced_cart(
            customer_id, str(center["_id"]), priced, actor_id=customer_id, actor_role="customer", extra={"source": SOURCE},
        )
        checkout = await PaymentService(self.db).create_order(
            customer_id, CreateOrderRequest(purpose="custom_plan", custom_plan_id=str(cart["_id"])),
        )
        return {**checkout, "custom_plan_id": str(cart["_id"]), "quote": quote}

    async def _close_open_builder_carts(self, customer_id: str) -> None:
        """An abandoned earlier try is closed — and its unpaid payment link is
        voided, so a stale link can never be paid against a closed plan."""
        now = now_ist()
        async for old in self.carts.carts.find(
            {"customer_id": customer_id, "created_by": customer_id, "source": SOURCE, "status": {"$in": list(OPEN_STATUSES)}},
        ):
            await self.carts._void_links(old, "the customer started a new plan")
            await self.carts.carts.update_one(
                {"_id": old["_id"], "status": {"$in": list(OPEN_STATUSES)}},
                {"$set": {"status": "cancelled", "cancelled_at": now, "updated_at": now}},
            )

    # ------------------------------------------------------------------
    # A visitor (not signed in): name + mobile + plate + address, mobile proven
    # with the booking OTP, paid through a Razorpay payment link
    # ------------------------------------------------------------------

    async def create_for_guest(self, payload) -> dict:
        from pymongo import ReturnDocument

        from app.services.auth_service import AuthService
        from app.services.custom_plan_service import TEMPLATE_PLAN_ID, _paise
        from app.services.payment_service import PaymentService
        from app.utils.phone import BUSINESS_NUMBER_MESSAGE, is_business_whatsapp_number

        self._staff_extras(payload, None)
        phone = payload.customer_phone
        if not phone:
            raise BadRequestException("Enter your mobile number.")
        if not payload.customer_name or len(payload.customer_name) < 2:
            raise BadRequestException("Enter your name.")
        if payload.vehicle_id or not payload.registration_number:
            raise BadRequestException("Enter your car's number plate.")
        if is_business_whatsapp_number(phone):
            raise BadRequestException(BUSINESS_NUMBER_MESSAGE)
        auth = AuthService(self.db)
        if not (payload.phone_otp or payload.phone_access_token):
            await auth.require_phone_proof(phone, None, None)  # the "verify your number" refusal
        # Checking a one-time code spends it — so everything that can refuse
        # this plan (out of area, a service not sold there, a changed price)
        # runs first, and a corrected retry keeps its code.
        center = await self.resolve_center(payload, actor_role="customer", actor_center_id=None, customer_id=None)
        car = await self._car(payload, None)
        priced, washes = await self._priced(payload, center, actor_role="customer", customer_id=None, resolve=False, saved_cars=False, car=car)
        quote = await self._view(priced, center, washes, **self._shown(payload))
        self._ensure_total(quote, payload.expected_total)
        if quote["total"] <= 0:
            raise BadRequestException("This plan has nothing to pay — pick at least one wash.")
        await auth.require_phone_proof(phone, payload.phone_otp, payload.phone_access_token)
        customer = await auth.ensure_customer_by_phone(phone, payload.customer_name)
        customer = await auth.mark_phone_proven(customer)
        customer_id = str(customer["_id"])
        priced, washes = await self._priced(payload, center, actor_role="customer", customer_id=customer_id, resolve=True, car=car)
        await self.carts._refuse_cars_on_live_pass(customer_id, priced["cars"])
        await self._close_open_builder_carts(customer_id)
        cart = await self.carts.save_priced_cart(
            customer_id, str(center["_id"]), priced, actor_id=customer_id, actor_role="customer", extra={"source": SOURCE},
        )
        amount_paise = _paise(cart["total_amount"])
        made = await PaymentService(self.db).create_link_order(
            purpose="custom_plan", customer_id=customer_id, amount_paise=amount_paise, description=self.carts._describe(cart),
            reference={
                "plan_id": TEMPLATE_PLAN_ID, "custom_plan_id": str(cart["_id"]), "custom_plan_revision": 1,
                "car_count": len(cart.get("cars") or []), "base_amount_paise": _paise(cart.get("subtotal")),
                "discount_paise": _paise(cart.get("discount_amount")),
            },
            issued_by=customer_id, service_center_id=cart.get("service_center_id"), reference_prefix=f"cpl-{str(cart['_id'])[-10:]}",
        )
        marked = await self.carts.carts.find_one_and_update(
            {"_id": cart["_id"], "status": {"$in": list(OPEN_STATUSES)}, "revision": 1},
            {"$set": {"status": "awaiting_payment", "updated_at": now_ist()}, "$addToSet": {"link_order_ids": made["order_id"]}},
            return_document=ReturnDocument.AFTER,
        )
        if marked:
            # The same link by WhatsApp, in case the tab is closed before they pay.
            await self.carts._send_link_message(marked, amount_paise / 100, made["short_url"])
        return {
            "payment_link": made["short_url"], "amount": amount_paise / 100, "custom_plan_id": str(cart["_id"]), "quote": quote,
            "customer_id": customer_id,  # for the audit row only — the route removes it from the response
        }

    # ------------------------------------------------------------------
    # Staff sale: link or cash
    # ------------------------------------------------------------------

    async def create_for_staff(self, payload, *, actor_id: str, actor_role: str, actor_center_id: str | None) -> dict:
        if actor_role not in ("manager", "admin"):
            raise ForbiddenException("Only a manager or admin can sell a plan for a customer.")
        extras = self._staff_extras(payload, actor_role)
        center = await self.resolve_center(payload, actor_role=actor_role, actor_center_id=actor_center_id, customer_id=payload.customer_id)
        center_id = str(center["_id"])
        # Same customer rules as a staff custom plan: known to the center for saved cars.
        preview_customer, saved_cars = await self.carts._customer_for(payload, actor_role, actor_center_id, create=False)
        preview_id = str(preview_customer["_id"]) if preview_customer else None
        car = await self._car(payload, preview_id if saved_cars else None)
        priced, washes = await self._priced(
            payload, center, actor_role=actor_role, customer_id=preview_id, resolve=False, saved_cars=saved_cars, car=car, extras=extras,
        )
        quote = await self._view(priced, center, washes, **self._shown(payload))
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
            payload, center, actor_role=actor_role, customer_id=customer_id, resolve=True, saved_cars=saved_cars, car=car, extras=extras,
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
