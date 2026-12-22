"""
Admin full edit of a booking (founder 2026-10-28): PATCH /admin/bookings/{id}.

Only an admin may change a booking in ANY state — completed and cancelled
included — and every edit:

  - names a reason (kept in the immutable history),
  - is planned first (all validation and catalogue reads), then applied in ONE
    Mongo transaction, serialised with every other change to the customer's
    visit and guarded on the booking's version (409 when it moved on),
  - recomputes the money ONCE, incrementally, from the components that
    changed (price lines, travel, discount, add-ons, tip) — so a booking whose
    stored total carries history (first-wash price, plan extras, a carried
    balance) never drifts to a formula's value — and sends the difference
    through MoneyService.on_price_change: paid beyond the new total goes back
    to the customer's wallet (ledger kind `adjustment`, capped at what they
    actually paid for this booking), a higher total becomes due,
  - never rewrites a payment: the `payments[]` / `payment_keys[]` rows
    (Razorpay-verified or cash) are append-only; a correction is a signed
    entry in `payment_adjustments[]` and in `booking_adjustments`, linked to
    the payment it corrects,
  - moves the captain's wallet by a delta ledger entry (settle_captain_wallet)
    — a completed job's earning appears, disappears or moves to another
    captain as new, reversible rows, never as an edited history,
  - leaves one `booking_adjustments` row (field-level before / after, actor,
    reason, money before / after) and one audit-log entry,
  - supports `dry_run` (the real transaction, aborted: the exact impact) and
    `idempotency_key` (a retry replays the first answer).

What it will not do (it says so, with the reason): re-open a cancelled booking,
reprice a plan-covered wash, change a cancelled booking's money (that was
settled to the wallet when it was cancelled — use the wallet adjustment), or
edit a booking in the recycle bin (restore it first).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.exceptions import BadRequestException, ForbiddenException, NotFoundException
from app.models.enums import BookingStatus, CustomerWalletEntryKind as Kind, NotificationType
from app.schemas.booking_adjust_schema import PaymentAdjustment
from app.schemas.booking_schema import BookingRescheduleRequest
from app.services import booking_money as bm
from app.services.city_pricing import center_city, city_key, display_city_for, localized
from app.services.booking_adjust_service import (
    EPSILON, BookingAdjustService, StaleBooking, booking_version, discount_cap_message, discount_stamp, discountable_rupees,
    money_after_discount, money_snapshot, payback_cap,
)
from app.services.booking_money import r2
from app.services.booking_service import (
    _ALLOWED_TRANSITIONS, _resolve_slot_window, _slot_cutoff_passed, _ensure_within_advance_window,
)
from app.services.money_service import received_by_method
from app.utils.serializers import serialize_doc
from app.utils.timezone import now_ist, to_ist

logger = logging.getLogger(__name__)

_OPEN = frozenset({
    BookingStatus.AWAITING_PAYMENT.value, BookingStatus.PENDING.value, BookingStatus.ASSIGNED.value, BookingStatus.RESCHEDULED.value,
})
_ON_SITE = frozenset({BookingStatus.CAPTAIN_ON_THE_WAY.value, BookingStatus.SERVICE_STARTED.value})
# Sent back to one of these = nobody is on the job any more (the captain is released).
_UNASSIGNED = frozenset({BookingStatus.AWAITING_PAYMENT.value, BookingStatus.PENDING.value, BookingStatus.RESCHEDULED.value})
# Cars that carry a captain's progress and move with the lead when it is sent back.
_IN_PROGRESS = frozenset({BookingStatus.ASSIGNED.value, BookingStatus.CAPTAIN_ON_THE_WAY.value, BookingStatus.SERVICE_STARTED.value})
# Evidence kept on the booking (progress_archive) when a job is sent back.
_ARCHIVE_KEYS = (
    "captain_id", "assigned_at", "estimated_start_at", "heading_at", "heading_location", "vehicle_verified", "vehicle_verified_at",
    "arrival_location", "arrival_flagged", "arrival_distance_m", "service_started_at", "before_photo", "after_photo",
    "completed_at", "captain_start_stage", "late_penalty_pct", "late_penalty_amount", "equipment_used",
)
_STATUS_LABELS = {
    "awaiting_payment": "Awaiting Payment", "pending": "Pending", "assigned": "Assigned", "rescheduled": "Rescheduled",
    "captain_on_the_way": "Captain On The Way", "service_started": "Service Started", "completed": "Completed", "cancelled": "Cancelled",
}
MAX_ADMIN_EDITS = 60


class _Preview(Exception):
    def __init__(self, result: dict):
        super().__init__("dry run")
        self.result = result


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _label(status: str | None) -> str:
    return _STATUS_LABELS.get(status or "", (status or "").replace("_", " ").title())


def _change(car: dict, field: str, label: str, old, new) -> dict:
    return {"booking_id": str(car["_id"]), "booking_number": car.get("booking_number"), "field": field, "label": label, "from": old, "to": new}


class BookingAdminEditService:
    def __init__(self, db):
        self.db = db
        self.adj = BookingAdjustService(db)
        self.svc = self.adj.svc
        self.repo = self.svc.repo
        self.money = self.svc.money
        self.adjustments = db.booking_adjustments

    # ------------------------------------------------------------------
    # Entry
    # ------------------------------------------------------------------

    async def edit(self, booking_id: str, payload, actor: dict) -> dict:
        if actor.get("role") != "admin":
            raise ForbiddenException("Only an admin can edit a booking this way.")
        booking = await self.repo.find_by_id(booking_id, include_deleted=True) if ObjectId.is_valid(str(booking_id or "")) else None
        if not booking:
            raise NotFoundException("Booking not found")
        if booking.get("is_deleted"):
            raise BadRequestException("This booking is in the recycle bin — restore it before editing it.")
        key = f"aedit:{booking_id}:{payload.idempotency_key}" if payload.idempotency_key else None
        if key:
            done = await self.adjustments.find_one({"key": key})
            if done is not None:
                return {**(done.get("result") or {}), "already_applied": True}
        fields_asked = payload.changed_fields()
        if not fields_asked:
            raise BadRequestException("Nothing to change — pick at least one field.")
        version0 = booking_version(booking)
        if payload.expected_version and payload.expected_version != version0:
            raise StaleBooking("This booking changed while you were editing it — refresh and try again.")
        if not payload.dry_run:
            await self.adj.throttle(actor["id"], 120)
        if await self.adjustments.count_documents({"booking_id": booking_id, "kind": "admin_edit", "ledger_event": {"$ne": True}}) >= MAX_ADMIN_EDITS:
            raise BadRequestException("This booking has been edited too many times — review its history first.")
        visit = await self.svc._visit_cars(booking) if booking.get("status") != BookingStatus.CANCELLED.value else [booking]
        if not any(str(c["_id"]) == booking_id for c in visit):
            visit = [booking]
        plan = await self._plan(booking, visit, payload)
        who = await self.svc.charges.actor(actor["id"], "admin")
        when = _now()
        await self._prepare_address(plan, booking, payload)

        async def _do(session):
            plan.reset()
            await self.svc._touch_customer(booking["customer_id"], session)
            if plan.new_customer:
                await self.svc._touch_customer(plan.new_customer["id"], session)
            fresh = {}
            for car in visit:
                row = await self.repo.find_by_id(str(car["_id"]), session=session)
                if not row:
                    raise StaleBooking("This booking changed while you were editing it — refresh and try again.")
                fresh[str(car["_id"])] = row
            lead = fresh[booking_id]
            if booking_version(lead) != version0:
                raise StaleBooking("This booking changed while you were editing it — refresh and try again.")
            result = await self._apply(plan, payload, fresh, lead, who, when, session)
            if payload.dry_run:
                raise _Preview(result)
            row = {
                "booking_id": booking_id, "booking_number": lead.get("booking_number"), "customer_id": lead["customer_id"],
                "service_center_id": lead.get("service_center_id"), "kind": "admin_edit",
                "seq": await self.adjustments.count_documents({"booking_id": booking_id}, session=session) + 1,
                "key": key or f"aedit:{booking_id}:r{int(lead.get('admin_edit_rev') or 0) + 1}",
                "actor_id": actor["id"], "actor_role": "admin", "actor_name": who.get("name"), "reason": payload.reason,
                "fields": fields_asked, "changes": result["changes"], "before": result["money"]["before"],
                "after": result["money"]["after"], "wallet_credit": result["money"]["wallet_credit"],
                "refund_due": result["money"].get("refund_due", 0.0), "payment_adjustments": plan.payment_rows, "created_at": when, "result": result,
            }
            try:
                await self.adjustments.insert_one(row, session=session)
            except DuplicateKeyError:
                raise StaleBooking("This edit was just applied — refresh and try again.") from None
            return result

        try:
            async with await self.db.client.start_session() as session:
                result = await session.with_transaction(_do)
        except _Preview as preview:
            return {**preview.result, "dry_run": True}
        except DuplicateKeyError:
            raise BadRequestException("That change would clash with another booking of the same customer (same car and slot).") from None
        await self._after(booking, visit, plan, payload, result, actor, who)
        return result

    # ------------------------------------------------------------------
    # Planning (reads and validation; nothing is written)
    # ------------------------------------------------------------------

    async def _plan(self, booking: dict, visit: list[dict], p) -> "_Plan":
        plan = _Plan(booking, visit)
        status = booking.get("status")
        closed = status in (BookingStatus.COMPLETED.value, BookingStatus.CANCELLED.value)
        cancelled = status == BookingStatus.CANCELLED.value
        money_asked = any([
            p.service_ids is not None, p.vehicle_type, p.remove_coupon, p.remove_added_services, p.manager_discount is not None,
            p.tip_amount is not None, p.payment_adjustments, p.recompute_travel,
        ])
        if cancelled and money_asked:
            raise BadRequestException(
                "This booking was cancelled and its money is already settled (a refund due for an admin to decide) — "
                "use the booking's refund due or the customer's wallet adjustment for money corrections."
            )
        if cancelled and p.status and p.status != "cancelled":
            raise BadRequestException("A cancelled booking can't be re-opened — make a new booking (or restore it from the recycle bin if it was deleted).")
        # An admin may correct a booking whose center was since paused or archived.
        center = await self.svc.center_repo.find_by_id(booking["service_center_id"], include_deleted=True)
        if not center:
            raise NotFoundException("Service center not found")
        plan.center = center
        customer_id = booking["customer_id"]

        # -- notes
        if p.customer_notes is not None:
            for car in visit:
                if car.get("status") != BookingStatus.COMPLETED.value or str(car["_id"]) == str(booking["_id"]):
                    plan.visit(car, "customer_notes", "Customer Notes", p.customer_notes)
        if p.alternate_contact_name is not None:
            plan.visit_all("alternate_contact_name", "Alternate Contact Name", p.alternate_contact_name)
        if p.alternate_contact_phone is not None:
            plan.visit_all("alternate_contact_phone", "Alternate Contact Phone", p.alternate_contact_phone)
        if p.admin_notes is not None:
            plan.target("admin_notes", "Admin Notes", p.admin_notes)

        # -- customer
        if p.customer_id and p.customer_id != customer_id:
            new = await self.db.users.find_one({"_id": ObjectId(p.customer_id), "role": "customer", "is_deleted": {"$ne": True}})
            if not new or new.get("status") in ("suspended", "inactive"):
                raise NotFoundException("That customer doesn't exist (or isn't active).")
            for car in visit:
                if car.get("subscription_id") or bm.wallet_applied_of(car) > EPSILON or r2(car.get("wallet_due_carried")) > EPSILON or r2(car.get("paid_back_total")) > EPSILON:
                    raise BadRequestException(
                        f"{car.get('booking_number')} is tied to the current customer's plan or wallet — refund or settle that first, then move it."
                    )
            plan.new_customer = {"id": str(new["_id"]), "phone": new.get("phone"), "name": new.get("full_name")}
            old = await self.db.users.find_one({"_id": ObjectId(customer_id)}, {"full_name": 1, "phone": 1}) or {}
            for car in visit:
                plan.visit(car, "customer_id", "Customer", plan.new_customer["id"], display=(old.get("full_name"), new.get("full_name")))
                plan.visit(car, "customer_phone", "Customer Phone", new.get("phone"))
            if any(bm.amount_paid_of(c) > EPSILON for c in visit):
                plan.warnings.append("The payments already made stay with this booking, but were made by the previous customer.")
            customer_id = plan.new_customer["id"]

        # -- schedule
        if p.scheduled_date is not None:
            await self._plan_schedule(plan, booking, visit, p, center, closed)

        # -- address / center
        if p.address is not None or p.recompute_center or p.recompute_travel:
            await self._plan_address(plan, booking, visit, p, center, customer_id, status)

        # -- services & prices
        if p.service_ids is not None or p.vehicle_type or p.remove_coupon or p.remove_added_services:
            await self._plan_services(plan, booking, p, customer_id)

        # -- captain
        if p.captain_id or p.clear_captain:
            await self._plan_captain(plan, booking, visit, p, status)
        elif p.commission_amount_paise is not None:
            if status == BookingStatus.COMPLETED.value and booking.get("completed_by_role") == "manager":
                await self._plan_washer(plan, booking, visit, p)
            else:
                raise BadRequestException("A commission amount only applies to a job the manager or admin did personally.")

        # -- money inputs
        if p.manager_discount is not None:
            plan.md_target = int(p.manager_discount)
        if p.tip_amount is not None:
            plan.tip_target = int(p.tip_amount)
            plan.tip_method = p.tip_method
        elif p.tip_method:
            plan.tip_method = p.tip_method
        plan.adjustments = list(p.payment_adjustments or [])
        for a in plan.adjustments:
            if a.payment_key and a.payment_key not in (booking.get("payment_keys") or []) and not str(a.payment_key).startswith("adj:"):
                raise BadRequestException(f"There is no payment '{a.payment_key}' on this booking.")

        # -- status
        if p.status and p.status != status:
            self._plan_status(plan, booking, p, status)
            if plan.status:
                await self._plan_revert(plan, booking, p, status)
        if p.completed_at is not None and (p.status == "completed" or status == BookingStatus.COMPLETED.value):
            if p.completed_at.replace(tzinfo=None) > datetime.utcnow() + timedelta(days=1):
                raise BadRequestException("The completion time can't be in the future.")
            plan.completed_at = p.completed_at
        elif p.completed_at is not None:
            raise BadRequestException("A completion time only applies to a completed booking.")
        return plan

    async def _plan_schedule(self, plan, booking, visit, p, center, closed: bool) -> None:
        policy = await self.svc.policy_service.get_policy()
        new_day = to_ist(p.scheduled_date).strftime("%Y-%m-%d")
        old_day = self.svc._seat_key_of(booking)["date"]
        slot = p.scheduled_slot
        if new_day == old_day and slot == booking["scheduled_slot"]:
            return
        try:
            start, end = _resolve_slot_window(center, p.scheduled_date, slot, policy)
        except Exception as exc:  # noqa: BLE001 — a slot that isn't one of the center's
            raise BadRequestException("That isn't one of this center's time slots.") from exc
        status = booking.get("status")
        if status in _ON_SITE:
            raise BadRequestException("The captain is already on the way or working — complete or cancel the booking before moving it.")
        movers = [c for c in visit if c.get("status") not in (BookingStatus.COMPLETED.value, BookingStatus.CANCELLED.value)]
        if status == BookingStatus.COMPLETED.value or status == BookingStatus.CANCELLED.value or not movers:
            plan.visit_all("scheduled_date", "Date", p.scheduled_date, display=(old_day, new_day), only_ids=[str(booking["_id"])])
            plan.visit_all("scheduled_slot", "Time Slot", slot, display=(booking["scheduled_slot"], slot), only_ids=[str(booking["_id"])])
            plan.visit_all("slot_start", "slot_start", start, silent=True, only_ids=[str(booking["_id"])])
            plan.visit_all("slot_end", "slot_end", end, silent=True, only_ids=[str(booking["_id"])])
            return
        _ensure_within_advance_window(p.scheduled_date, policy)
        if _slot_cutoff_passed(start, policy):
            raise BadRequestException("This slot is no longer available to book — please pick another slot.")
        from app.services.subscription_service import ensure_subscription_covers_date

        for car in movers:
            await ensure_subscription_covers_date(self.db, car.get("subscription_id"), p.scheduled_date)
        plan.move = {"date": new_day, "old_date": old_day, "slot": slot, "start": start, "end": end, "ids": [str(c["_id"]) for c in movers],
                     "req": BookingRescheduleRequest(scheduled_date=p.scheduled_date, scheduled_slot=slot)}
        plan.changes_text.append(_change(booking, "scheduled_date", "Date", old_day, new_day))
        plan.changes_text.append(_change(booking, "scheduled_slot", "Time Slot", booking["scheduled_slot"], slot))

    @staticmethod
    def _moved_city(new_center: dict | None, car: dict) -> dict:
        """The city fields when a booking moves to another center: the price city of the new center, and the city the
        customer is told — their pick when the new center covers it, else the address's own city."""
        if not new_center:
            return {}
        return {
            "service_city": center_city(new_center),
            "display_city": display_city_for(new_center, car.get("display_city"), car.get("address_snapshot")),
        }

    async def _plan_address(self, plan, booking, visit, p, center, customer_id, status) -> None:
        old = await self.svc._address_of(booking) or {}
        probe = None
        new_address = None
        distance_km = None
        if p.address is not None:
            a = p.address
            probe = {"latitude": a.latitude, "longitude": a.longitude, "pincode": a.pincode or old.get("pincode") or ""}
            plan.address_in = a
        if p.recompute_center or p.recompute_travel:
            probe = probe or {k: old.get(k) for k in ("latitude", "longitude", "pincode")}
            try:
                served, distance_km = await self.svc._resolve_service_center(probe, allow_pinless=True)
            except BadRequestException as exc:
                raise BadRequestException(f"The address can't be served: {exc.message}") from exc
            if p.recompute_center and str(served["_id"]) != booking["service_center_id"]:
                # A finished job belongs to the center that did it: its money,
                # commission, franchise share and history all point there.
                if status == BookingStatus.COMPLETED.value or any(c.get("status") == BookingStatus.COMPLETED.value for c in visit):
                    raise BadRequestException(
                        "A completed booking stays with the center that did the job — it can't move to another center "
                        "(nor can a visit that has a completed car)."
                    )
                if status not in _OPEN and status != BookingStatus.CANCELLED.value:
                    raise BadRequestException("Only a booking that hasn't started can move to another center.")
                if p.scheduled_date is not None:
                    raise BadRequestException("Change the center and the time in two separate edits.")
                plan.new_center = served
        if p.address is not None:
            a = p.address
            new_address = {
                "label": old.get("label") or "Home", "line1": a.line1, "line2": None, "landmark": a.landmark,
                "city": a.city or old.get("city") or "—", "state": a.state or old.get("state") or "—",
                "pincode": a.pincode or old.get("pincode") or "", "latitude": a.latitude, "longitude": a.longitude,
            }
            plan.new_address = new_address
            plan.changes_text.append(_change(booking, "address", "Address", old.get("line1"), a.line1))
            if (old.get("latitude"), old.get("longitude")) != (a.latitude, a.longitude):
                plan.changes_text.append(_change(booking, "map_pin", "Map Pin",
                                                 f"{old.get('latitude')}, {old.get('longitude')}", f"{a.latitude}, {a.longitude}"))
        if p.recompute_travel:
            holder = next((c for c in visit if r2(c.get("travel_charge")) > EPSILON), None)
            if holder is not None and str(holder["_id"]) != str(booking["_id"]):
                raise BadRequestException(f"The travel charge sits on {holder.get('booking_number')} — recompute it there.")
            ids = list(booking.get("service_ids") or [])
            services = [s for s in [await self.svc.service_repo.find_by_id(i) for i in ids] if s]
            terms = self.svc._car_terms(services, bool(booking.get("subscription_id")))
            target = {**old, **(new_address or {})}
            charge_km, source = await self.svc.charge_distance_km(plan.new_center or center, target, float(distance_km or booking.get("distance_km") or 0))
            quote = await self.svc.pricing_service.travel_quote(charge_km, plan.new_center or center)
            new_travel = float(quote["charge"]) if terms["charges_travel"] else 0.0
            plan.travel = {"charge": new_travel, "km": quote["distance_km"], "source": source, "distance_km": float(distance_km or 0),
                           "free_km": quote["free_km"], "per_km_rate": quote["per_km_rate"]}
            plan.changes_text.append(_change(booking, "travel_charge", "Travel Charge", r2(booking.get("travel_charge")), new_travel))

    async def _plan_services(self, plan, booking, p, customer_id) -> None:
        svc = self.svc
        if booking.get("subscription_id") and (p.service_ids is not None or p.vehicle_type):
            raise BadRequestException("This wash is covered by the customer's plan, so its service or car can't be repriced. Cancel it and book again.")
        car = booking
        fields: dict = {}
        subtotal = r2(car.get("subtotal"))
        coupon_discount = max(0.0, r2(car.get("discount_amount")) - r2(car.get("manager_discount")))
        earning = r2(car.get("captain_earning"))
        if p.service_ids is not None or p.vehicle_type:
            edit = SimpleNamespace(vehicle_id=None, vehicle_type=p.vehicle_type, service_ids=p.service_ids, service_quantities=p.service_quantities)
            cplan = await svc._edit_car_plan(car, edit, customer_id)
            first_time = bool(car.get("first_time_eligible")) if car.get("first_time_eligible") is not None else await svc._first_time_of(car, {str(car["_id"])})
            city = center_city(plan.new_center) or await svc._city_of_booking(car)
            priced = await svc._price_services(
                customer_id=customer_id, services=cplan["services"], quantities=cplan["quantities"], combo=cplan["combo"],
                vehicle_type=cplan["vehicle_type"], vehicle_id=cplan["vehicle_id"], first_time_eligible=first_time,
                subscription_id=None, coupon_code=None, scheduled_date=car.get("scheduled_date"),
                city=city, kept_addons=cplan["kept_addons"],
                # Moved to another city: that city must sell it.
                kept_services=cplan["kept_services"] if city_key(city) == city_key(await svc._city_of_booking(car)) else frozenset(),
            )
            subtotal, coupon_discount = float(priced["subtotal"]), 0.0
            # A newly added line with no Cash On Service: the balance is paid online from now on.
            added = [localized(s, city) for s in cplan["services"] if str(s["_id"]) not in cplan["kept_services"]]
            no_cash = svc._car_terms(added, bool(car.get("subscription_id")))["prepaid_service"]
            if no_cash:
                fields.update({"prepaid_only": True, "cash_blocked": True})
                plan.warnings.append(f"{no_cash} has no cash on service — anything still due is paid online.")
            if car.get("coupon_code") and not p.remove_coupon:
                coupon_discount, why = await svc._held_coupon_discount(
                    car, subtotal, cplan["services"], cplan["quantities"], cplan["vehicle_type"], first_time,
                )
                if why:
                    plan.warnings.append(f"Coupon {car['coupon_code']} no longer applies ({why}) — it was removed.")
                    fields["coupon_code"] = None
                    plan.release_coupon = car["coupon_code"]
            fields.update({
                "vehicle_id": cplan["vehicle_id"], "vehicle_type": cplan["vehicle_type"], "vehicle_label": cplan["vehicle_label"],
                "vehicle_registration_number": cplan["vehicle_registration_number"], "visit_line_key": cplan["visit_line_key"],
                "service_ids": cplan["service_ids"], "combo_id": car.get("combo_id") if cplan["combo"] else None,
                "service_quantities": {sid: q for sid, q in cplan["quantities"].items() if q > 1},
                "subtotal": round(subtotal, 2), "duration_minutes": cplan["duration_minutes"],
            })
            from app.services.captain_pay import fee_service_doc

            fee_doc = await fee_service_doc(
                svc.db, services=cplan["services"], quantities=cplan["quantities"], combo=cplan["combo"], price=subtotal,
                consumption=car.get("subscription_consumption"), city=car.get("service_city"),
            )
            split = await svc.pricing_service.calculate_split(
                subtotal, float(car.get("distance_km") or 0), fee_doc or (cplan["services"][0] if cplan["services"] else None),
            )
            # A tip's share already given to the captain stays in his earning.
            tip_share = float(car.get("tip_captain_share") or 0) if car.get("completed_by_role") != "manager" else 0.0
            fields.update({
                "captain_travel_pay": split["captain_travel_pay"], "captain_service_pay": split["captain_service_pay"],
                "captain_earning": round(float(split["captain_earning"] or 0) + tip_share, 2),
            })
            earning = float(split["captain_earning"] or 0) + tip_share
            names = [s.get("name") for s in cplan["services"]]
            old_names = [s.get("name") for s in [await svc.service_repo.find_by_id(i) for i in (car.get("service_ids") or [])] if s]
            plan.changes_text.append(_change(car, "services", "Services", ", ".join(map(str, old_names)), ", ".join(map(str, names))))
            if cplan["vehicle_type"] != car.get("vehicle_type"):
                plan.changes_text.append(_change(car, "vehicle_type", "Car Type", car.get("vehicle_label"), cplan["vehicle_label"]))
        if p.remove_coupon and car.get("coupon_code"):
            coupon_discount = 0.0
            fields["coupon_code"] = None
            plan.release_coupon = car["coupon_code"]
            plan.changes_text.append(_change(car, "coupon_code", "Coupon", car.get("coupon_code"), None))
        if p.remove_added_services:
            added = list(car.get("added_services") or [])
            idx = sorted(set(p.remove_added_services))
            if any(i < 0 or i >= len(added) for i in idx):
                raise BadRequestException("There's no such added service on this booking.")
            gone = [added[i] for i in idx]
            kept = [e for i, e in enumerate(added) if i not in idx]
            removed_total = r2(sum(float(e.get("amount") or 0) for e in gone))
            fields["added_services"] = kept
            fields["added_services_total"] = max(0.0, r2(r2(car.get("added_services_total")) - removed_total))
            fields["duration_minutes"] = max(30, int(fields.get("duration_minutes") or car.get("duration_minutes") or 60)
                                             - sum(int(e.get("duration_minutes") or 0) for e in gone))
            plan.changes_text.append(_change(car, "added_services", "Added Services", ", ".join(str(e.get("name")) for e in gone), None))
        plan.service_fields = fields
        plan.subtotal_new = subtotal
        plan.coupon_discount_new = min(coupon_discount, subtotal)
        plan.earning_new = earning

    async def _plan_captain(self, plan, booking, visit, p, status) -> None:
        """Change who is on the job — at ANY status (admin only). A job still in progress keeps all
        its progress (it is the same job continuing); a finished one is re-attributed, with the
        old captain's money reversed and the new one credited."""
        if status == BookingStatus.CANCELLED.value:
            raise BadRequestException("A cancelled booking has no captain to change.")
        if status == BookingStatus.COMPLETED.value and booking.get("completed_by_role") == "manager":
            await self._plan_washer(plan, booking, visit, p)
            return
        releasing = p.status in _UNASSIGNED
        if p.clear_captain and (status in _ON_SITE or status == BookingStatus.COMPLETED.value) and not releasing:
            raise BadRequestException(
                "Pick the new captain — or send the booking back to Pending on the Status tab to release the captain."
            )
        if p.captain_id:
            captain = await self.db.users.find_one({"_id": ObjectId(p.captain_id), "role": "captain", "is_deleted": {"$ne": True}})
            if not captain or captain.get("status") != "active":
                raise BadRequestException("That captain doesn't exist or isn't active.")
            if captain.get("service_center_id") != (plan.new_center and str(plan.new_center["_id"]) or booking["service_center_id"]):
                raise BadRequestException("That captain belongs to a different service center than the booking.")
            plan.captain = {"id": p.captain_id, "name": captain.get("full_name")}
            await self._ensure_captain_change_allowed(visit, p.captain_id)
        else:
            plan.captain = {"id": None, "name": None}
        # The history reads names, not ids.
        old_id = booking.get("captain_id")
        old = await self.db.users.find_one({"_id": ObjectId(old_id)}, {"full_name": 1}) if old_id and ObjectId.is_valid(old_id) else None
        plan.captain["old_name"] = (old or {}).get("full_name")

    async def _ensure_captain_change_allowed(self, visit: list[dict], new_id: str) -> None:
        """A finished job's captain money is rewritten by a change. What was already paid out for it
        is NOT refused: the commission engine reverses the old captain's posting (his next pay shows a
        deduction line, his dues go negative) and the new captain starts from zero. Only a tip shared
        with the old captain blocks it (remove that share first)."""
        for car in visit:
            old = car.get("captain_id")
            if car.get("status") != BookingStatus.COMPLETED.value or not old or old == new_id:
                continue
            if float(car.get("tip_captain_share") or 0) > 0:
                raise BadRequestException(
                    f"{car.get('booking_number')} has a tip shared with its captain — remove the share first (Edit Tip), change the captain, then share the tip again."
                )

    async def _plan_washer(self, plan, booking, visit, p) -> None:
        """A job the manager / admin did personally has no `captain_id`; who washed it is its
        commission captain. Set, change or clear him (and the commission amount) at any time."""
        from app.services.payroll_service import PayrollService

        cars = [c for c in visit if c.get("completed_by_role") == "manager" and c.get("status") == BookingStatus.COMPLETED.value]
        old_id = booking.get("commission_captain_id") or None
        new_id = None if p.clear_captain else (p.captain_id or old_id)
        changing = new_id != old_id
        if not changing and p.commission_amount_paise is None:
            return
        if not new_id and p.commission_amount_paise is not None:
            raise BadRequestException("Pick the captain who did this job to record their commission.")
        for car in cars:
            if changing and float(car.get("tip_captain_share") or 0) > 0:
                raise BadRequestException(
                    f"{car.get('booking_number')} has a tip shared with its captain — remove the share first (Edit Tip), change the captain, then share the tip again."
                )
        amount = p.commission_amount_paise
        if amount is None and changing and new_id:
            carried = sum(int(c.get("commission_override_paise") or 0) for c in cars)
            amount = carried or None
        payroll = PayrollService(self.db)
        center_id = booking["service_center_id"]
        spec = None
        if new_id:
            try:
                spec = await payroll.validate_done_job_commission(center_id, new_id, amount)
            except BadRequestException:
                if p.commission_amount_paise is not None or amount is None:
                    raise
                amount = None  # the carried amount doesn't suit this captain (not paid by commission) — record him without one
                spec = await payroll.validate_done_job_commission(center_id, new_id, None)
        if spec:
            fields = payroll.done_job_fields(spec, cars)
        else:
            fields = {str(c["_id"]): {"commission_captain_id": new_id} for c in cars}
        if changing or amount is None:
            for cid_, f in fields.items():
                if amount is None:
                    f.update({"commission_override_paise": None, "commission_override_percent": None, "commission_override_reason": None, "commission_plan_wash_paise": None})
        names = {}
        for uid in {old_id, new_id} - {None}:
            row = await self.db.users.find_one({"_id": ObjectId(uid)}, {"full_name": 1}) if ObjectId.is_valid(str(uid)) else None
            names[uid] = (row or {}).get("full_name")
        plan.washer = {
            "old_id": old_id, "new_id": new_id, "old_name": names.get(old_id), "new_name": names.get(new_id),
            "fields": fields, "changing": changing, "amount": amount,
        }

    async def _plan_revert(self, plan, booking, p, status) -> None:
        """Sending a booking BACK (in progress / assigned / done → Pending or Assigned):
        the admin found something wrong, so the old captain must not stay fixed on it.
        Pending releases the captain; Assigned keeps him but starts the job over."""
        target = plan.status
        went_back = status in _ON_SITE or status == BookingStatus.COMPLETED.value or (
            status == BookingStatus.ASSIGNED.value and target in _UNASSIGNED
        )
        if not went_back or target not in (_UNASSIGNED | {BookingStatus.ASSIGNED.value}):
            return
        release = target in _UNASSIGNED
        if release and p.captain_id:
            raise BadRequestException("Pending means no captain — pick the Assigned status to put a captain on it.")
        plan.revert = {"from": status, "to": target, "release": release}
        if release and plan.captain is None:
            old_id = booking.get("captain_id")
            old = await self.db.users.find_one({"_id": ObjectId(old_id)}, {"full_name": 1}) if old_id and ObjectId.is_valid(old_id) else None
            plan.captain = {"id": None, "name": None, "old_name": (old or {}).get("full_name")}

    def _plan_status(self, plan, booking, p, status) -> None:
        new = p.status
        if new == BookingStatus.CANCELLED.value:
            if status == BookingStatus.COMPLETED.value:
                raise BadRequestException("A completed booking can't be cancelled — refund the customer through their wallet instead.")
            plan.cancel = True
            plan.changes_text.append(_change(booking, "status", "Status", _label(status), _label(new)))
            return
        normal = new in _ALLOWED_TRANSITIONS.get(status, set()) or (new == BookingStatus.PENDING.value and status == BookingStatus.RESCHEDULED.value)
        if not p.force_status and not normal:
            raise BadRequestException(
                f"{_label(status)} → {_label(new)} isn't a normal step. Tick 'Override The Status Rules' if you really mean it."
            )
        plan.forced = not normal
        plan.status = new
        plan.changes_text.append(_change(booking, "status", "Status", _label(status), _label(new)))

    async def _prepare_address(self, plan: "_Plan", booking: dict, p) -> None:
        """The customer's saved address for the new place — found or created
        BEFORE the transaction: AddressService writes the customer's user
        document, which the transaction already holds (writing it from inside
        would wait on itself). A preview never saves one."""
        if plan.new_address is None:
            return
        owner = plan.new_customer["id"] if plan.new_customer else booking["customer_id"]
        if p.dry_run:
            plan.saved_address = {"_id": ObjectId(), "owner_id": owner, **plan.new_address}
            return
        from app.schemas.profile_schema import AddressCreateRequest
        from app.services.profile_service import AddressService

        addresses = AddressService(self.db)
        match, has_saved = await addresses.find_same_place(owner, plan.new_address)
        if match:
            plan.saved_address = match
            return
        made = await addresses.create(owner, AddressCreateRequest(
            label="Home", line1=plan.new_address["line1"], landmark=plan.new_address.get("landmark"), city=plan.new_address["city"],
            state=plan.new_address["state"], pincode=plan.new_address["pincode"] or "000000",
            latitude=plan.new_address["latitude"], longitude=plan.new_address["longitude"], is_default=not has_saved,
        ))
        plan.saved_address = await self.svc.address_repo.find_by_id(made["id"])

    # ------------------------------------------------------------------
    # Applying (inside the transaction)
    # ------------------------------------------------------------------

    async def _apply(self, plan: "_Plan", p, fresh: dict, lead: dict, who: dict, when: datetime, session) -> dict:
        svc = self.svc
        booking_id = str(lead["_id"])
        status_before = lead.get("status")
        before = money_snapshot(lead)
        changes = list(plan.changes_text)
        captain_before = lead.get("captain_id")
        visit_ids = list(fresh)
        center_id = str(plan.new_center["_id"]) if plan.new_center else lead["service_center_id"]
        sets: dict[str, dict] = {cid: {} for cid in visit_ids}
        for cid, fields in plan.visit_fields.items():
            sets[cid].update(fields)
        changes.extend(plan.visit_changes)
        target_set = sets[booking_id]
        target_set.update(plan.target_fields)
        target_set.update(plan.service_fields)

        # -- address (saved for the customer beforehand; frozen on every live car)
        if plan.saved_address is not None:
            from app.services.profile_service import address_snapshot

            snap = address_snapshot(plan.saved_address)
            for cid, row in fresh.items():
                if row.get("status") != BookingStatus.CANCELLED.value:
                    sets[cid].update({"address_id": str(plan.saved_address["_id"]), "address_snapshot": snap})

        # -- travel
        if plan.travel is not None:
            target_set.update({
                "travel_charge": plan.travel["charge"], "travel_charge_km": plan.travel["km"] if plan.travel["charge"] else None,
                "travel_charge_source": plan.travel["source"] if plan.travel["charge"] else None,
                "travel_free_km": plan.travel.get("free_km") if plan.travel["charge"] else None,
                "travel_per_km_rate": plan.travel.get("per_km_rate") if plan.travel["charge"] else None,
            })

        # -- seat moves: schedule, then center
        rows = [fresh[cid] for cid in visit_ids]
        move_ctx = None
        moved_ids: set[str] = set()
        if plan.move:
            mv = plan.move
            await svc._raise_if_customer_conflict(
                (plan.new_customer or {}).get("id") or lead["customer_id"], mv["start"], mv["end"], booking_id, lead.get("booking_group_id"), session=session,
            )
            await svc._backfill_seats(rows, session)
            move_ctx = await svc._seat_move_begin(session, rows, mv["ids"], plan.center, mv["date"], mv["slot"])
            for cid in mv["ids"]:
                car = fresh[cid]
                rf = svc._reschedule_fields(car, mv["req"], mv["start"], mv["end"])
                if car.get("status") == BookingStatus.AWAITING_PAYMENT.value:
                    rf.update({"status": BookingStatus.AWAITING_PAYMENT.value, "awaiting_assignment_since": None})
                sets[cid].update(rf)
                moved_ids.add(cid)
        if plan.new_center is not None:
            changes.append(_change(lead, "service_center_id", "Service Center", plan.center.get("name"), plan.new_center.get("name")))
            if status_before in _OPEN:
                for cid, car in fresh.items():
                    if car.get("status") in (BookingStatus.CANCELLED.value, BookingStatus.COMPLETED.value):
                        continue
                    sets[cid].update({"service_center_id": center_id, **self._moved_city(plan.new_center, car)})
                    if car.get("status") in (BookingStatus.ASSIGNED.value,):
                        sets[cid].update({"captain_id": None, "status": BookingStatus.PENDING.value, "assigned_at": None, "estimated_start_at": None})
            else:
                for cid in visit_ids:
                    if (fresh.get(cid) or {}).get("status") == BookingStatus.COMPLETED.value:
                        continue  # a finished job never changes center
                    sets[cid].update({"service_center_id": center_id, **self._moved_city(plan.new_center, fresh.get(cid) or {})})

        # -- captain
        if plan.captain is not None:
            new_captain = plan.captain["id"]
            if new_captain:
                await svc._ensure_captain_assignable(new_captain, center_id, session)
            for cid, car in fresh.items():
                st = car.get("status")
                if st == BookingStatus.CANCELLED.value:
                    continue
                # Clearing the captain only ever touches cars that haven't been worked or finished.
                if not new_captain and st == BookingStatus.COMPLETED.value and cid != booking_id:
                    continue
                old_c = car.get("captain_id")
                s_ = sets[cid]
                s_["captain_id"] = new_captain
                if new_captain and st in (BookingStatus.PENDING.value, BookingStatus.RESCHEDULED.value) and not plan.status:
                    s_.update({"status": BookingStatus.ASSIGNED.value, "assigned_at": now_ist()})
                if not new_captain and st == BookingStatus.ASSIGNED.value and not plan.status:
                    s_.update({"status": BookingStatus.PENDING.value, "assigned_at": None, "estimated_start_at": None})
                if new_captain != old_c and old_c:
                    # Same job, different person: progress stays, the money and the evidence follow the change.
                    plan.captain_moves.append({"cid": cid, "old": old_c, "new": new_captain})
                    if new_captain:
                        s_["self_assigned"] = False
                    if not plan.revert and st in (*_IN_PROGRESS, BookingStatus.COMPLETED.value):
                        penalty = float(car.get("late_penalty_amount") or 0)
                        if penalty > 0:
                            # The late-start penalty was his, for his start — it doesn't pass to the next captain.
                            s_.update({
                                "captain_service_pay": round(float(car.get("captain_service_pay") or 0) + penalty, 2),
                                "captain_earning": round(float(car.get("captain_earning") or 0) + penalty, 2),
                            })
                            if cid != booking_id:
                                s_["platform_earning"] = round(float(car.get("platform_earning") or 0) - penalty, 2)
                        s_.update({"late_penalty_pct": 0, "late_penalty_amount": 0, "captain_start_stage": None})
                    # A release (sent back to Pending) keeps its own `previous_captain_ids` and archive.
                    if not (plan.revert and plan.revert["release"]):
                        plan.pushes.setdefault(cid, {})["previous_captain_ids"] = old_c
                    plan.pushes.setdefault(cid, {})["captain_change_log"] = {
                        "at": when, "by": who.get("id"), "by_name": who.get("name"), "from": old_c, "to": new_captain,
                        "from_name": plan.captain.get("old_name"), "to_name": plan.captain.get("name"), "status": st, "reason": p.reason,
                    }
            if new_captain != captain_before:
                changes.append(_change(lead, "captain_id", "Captain", plan.captain.get("old_name"), plan.captain.get("name")))

        # -- washer: who did a job the manager / admin did personally (its commission captain)
        if plan.washer is not None:
            from app.services.payroll_base import ist_day
            from app.services.payroll_difference import paid_floor
            from app.services.payroll_service import PayrollService

            W = plan.washer
            for cid, fields in W["fields"].items():
                car = fresh.get(cid)
                if not car:
                    continue
                fields = dict(fields)
                if W["changing"]:
                    # The commission engine follows ONE captain per booking: the old captain's posting is
                    # reversed here (a ledger row against HIS balance) before the booking points at the next.
                    rev0 = int(car.get("commission_rev") or 0)
                    posted = int(car.get("commission_posted_paise") or 0)
                    old = car.get("commission_captain_id")
                    # Paid payroll is never touched (founder rule): what payroll already covered stays with the old
                    # captain (it shows as a Payroll Difference for an admin to decide); only the unpaid part is reversed.
                    paid = await paid_floor(self.db, car, old, session) if (old and posted != 0) else 0
                    if old and posted - paid > 0:
                        await PayrollService(self.db).post({
                            "captain_id": old, "service_center_id": car.get("service_center_id"), "kind": "commission", "amount_paise": -(posted - paid),
                            "booking_id": cid, "booking_number": car.get("booking_number"), "key": f"cm:{cid}:{rev0 + 1}",
                            "note": f"Commission reversed — booking {car.get('booking_number')} (captain changed by an admin)",
                            "rule": "reversal", "corr": f"mr{int(car.get('money_rev') or 0)}", **({"event_day": ist_day(car.get("completed_at"))} if ist_day(car.get("completed_at")) else {}),
                            "actor_id": who.get("id"), "actor_name": who.get("name"), "actor_role": "admin",
                        }, session=session)
                        rev0 += 1
                    fields.update({
                        "commission_posted_paise": 0, "commission_rev": rev0, "commission_mode_snapshot": None,
                        "commission_rate_snapshot": None, "commission_state": "none",
                    })
                sets[cid].update(fields)
            changes.append(_change(lead, "washer", "Washed By", W["old_name"] or "Done Personally", W["new_name"] or "Done Personally"))
            if W["amount"] is not None:
                changes.append(_change(lead, "commission_amount_paise", "Commission (₹)", None, round(int(W["amount"]) / 100, 2)))

        # -- status
        if plan.status:
            target_set["status"] = plan.status
            if plan.status == BookingStatus.COMPLETED.value:
                done_at = plan.completed_at or when
                target_set.update({"completed_at": done_at, "closed_at": done_at, "completed_by_role": lead.get("completed_by_role") or "admin"})
            elif status_before == BookingStatus.COMPLETED.value:
                target_set.update({"completed_at": None, "closed_at": None, "completed_unpaid": None})
            if plan.status in (BookingStatus.CAPTAIN_ON_THE_WAY.value, BookingStatus.SERVICE_STARTED.value, BookingStatus.ASSIGNED.value, BookingStatus.COMPLETED.value):
                effective_captain = (plan.captain or {}).get("id", lead.get("captain_id")) if plan.captain is not None else lead.get("captain_id")
                if not effective_captain:
                    raise BadRequestException("Pick a captain for that status.")
            # A forward move skips steps the captain never took: give the job the times the rest of the
            # system (payroll month, KPIs, the customer timeline) reads, without photos or GPS (an admin's
            # correction), and mark it so the history says it was forced.
            order = {
                BookingStatus.CAPTAIN_ON_THE_WAY.value: 2, BookingStatus.SERVICE_STARTED.value: 3, BookingStatus.COMPLETED.value: 4,
            }
            rank_new, rank_old = order.get(plan.status, 0), order.get(status_before, 0)
            if rank_new > rank_old and rank_new >= 2:
                if rank_new >= 2 and not lead.get("heading_at"):
                    target_set["heading_at"] = when
                if rank_new >= 3:
                    if not lead.get("vehicle_verified"):
                        target_set.update({"vehicle_verified": True, "vehicle_verified_at": when})
                    if not lead.get("service_started_at"):
                        target_set["service_started_at"] = plan.completed_at or when
                target_set.update({"admin_forced": True, "admin_forced_at": when})
            elif plan.status == BookingStatus.ASSIGNED.value and not lead.get("assigned_at") and not plan.revert:
                target_set["assigned_at"] = when
        elif plan.completed_at is not None:
            target_set.update({"completed_at": plan.completed_at, "closed_at": plan.completed_at})
            changes.append(_change(lead, "completed_at", "Completed At", str(lead.get("completed_at")), str(plan.completed_at)))

        # -- sent back: reset the progress, archive the evidence, give the stock back
        if plan.revert:
            await self._apply_revert(plan, fresh, booking_id, target_set, sets, when, who, changes, captain_before, session)

        # -- money (only for a booking that is still live)
        money_result = None
        merged = {**lead, **target_set}
        if lead.get("status") != BookingStatus.CANCELLED.value:
            money_result = await self._money(plan, p, lead, merged, target_set, who, when, session, changes)
        # -- carry the money fields of other cars (none) and write every car
        written: dict[str, dict] = {}
        for cid, row in fresh.items():
            fields = dict(sets[cid])
            if cid == booking_id:
                fields["admin_edited_at"] = when
                fields["admin_edited_by"] = who.get("id")
                fields["updated_at"] = when
            elif fields:
                fields["updated_at"] = when
            if not fields:
                written[cid] = row
                continue
            guard = {"_id": row["_id"], "is_deleted": {"$ne": True}, "status": row.get("status"), "scheduled_slot": row.get("scheduled_slot")}
            update: dict = {"$set": fields}
            if cid == booking_id:
                guard.update({"total_amount": row.get("total_amount"), "money_rev": row.get("money_rev"), "amount_paid": row.get("amount_paid")})
                update["$inc"] = {"admin_edit_rev": 1}
                if plan.payment_rows:
                    update["$push"] = {"payment_adjustments": {"$each": plan.payment_rows}}
            if cid in plan.pushes:
                update.setdefault("$push", {}).update(plan.pushes[cid])
            done = await self.repo.collection.find_one_and_update(guard, update, session=session, return_document=ReturnDocument.AFTER)
            if done is None:
                raise StaleBooking("This booking changed while you were editing it — refresh and try again.")
            written[cid] = done
        if move_ctx is not None:
            if await svc._seat_move_finish(session, move_ctx, plan.move["ids"], moved_ids, center_id, plan.move["date"], plan.move["slot"]):
                written[plan.move["ids"][0]] = await self.repo.find_by_id(plan.move["ids"][0], session=session)
        if plan.new_center is not None and status_before in _OPEN:
            # Free the old seat, take one at the new center on the same day and slot.
            old_lead = fresh[booking_id]
            holder = next((c for c in rows if c.get("holds_seat") is True), None)
            if holder is not None:
                await svc._release_seat(await self.repo.find_by_id(str(holder["_id"]), session=session) or holder, session)
            if not plan.move:
                key = svc._seat_key_of(old_lead)
                await svc._take_seat(session, plan.new_center, booking_id, key["date"], old_lead["scheduled_slot"])
        # -- captain wallet: take the old captain's EARNING back, then settle as the booking now stands.
        # The cash a captain physically took from the customer stays his to hand over (it is not moved
        # to the next captain): only the earning part of his posting is reversed, and his cash is
        # remembered on the booking (`prev_cash_holders`) so changing back never counts it twice.
        captain_moved: list[str] = []
        for mv in plan.captain_moves:
            car = fresh[mv["cid"]]
            captain_moved.append(mv["cid"])
            if bm.captain_wallet_exempt(car):
                continue
            posted = bm.captain_wallet_posted(car)
            cash = bm.captain_cash_held(car)
            earning_part = r2(posted + cash)
            rev = int(car.get("captain_wallet_rev") or 0) + 1
            if abs(earning_part) > EPSILON:
                from app.services.wallet_service import WalletService

                await WalletService(self.db).post_delta(
                    mv["old"], -earning_part, mv["cid"], f"Reversed — {car.get('booking_number')} reassigned by an admin",
                    session=session, key=f"cwmove:{mv['cid']}:r{rev}",
                )
            holders = [h for h in (car.get("prev_cash_holders") or []) if isinstance(h, dict)]
            back = next((h for h in holders if h.get("captain_id") == mv["new"]), None)
            if abs(earning_part) <= EPSILON and cash <= EPSILON and back is None:
                continue
            fields = {
                "captain_wallet_posted": -float(back["amount"]) if back else 0.0,
                "captain_cash_collected": float(back["amount"]) if back else 0.0,
                "captain_wallet_rev": rev,
            }
            keep = [h for h in holders if h is not back]
            if cash > EPSILON:
                keep.append({"captain_id": mv["old"], "amount": cash, "at": when})
            fields["prev_cash_holders"] = keep
            await self.repo.collection.update_one({"_id": car["_id"]}, {"$set": fields}, session=session)
        captain_delta = 0.0
        after_doc = await self.repo.find_by_id(booking_id, session=session)
        if lead.get("status") != BookingStatus.CANCELLED.value and not plan.cancel:
            pay_mode, _stamp = await self.money._pay_mode(after_doc, session) if after_doc.get("captain_id") else ("legacy", {})
            target = bm.captain_wallet_target(after_doc, pays_earning=pay_mode != "payroll")
            posted_now = bm.captain_wallet_posted(after_doc)
            captain_delta = r2(target - posted_now)
            if not p.dry_run:
                await self.money.settle_captain_wallet([booking_id, *[c for c in captain_moved if c != booking_id]], session=session)
        if not p.dry_run:
            # Commission and franchise share follow the booking as it now stands (status
            # away from completed, a new captain, a discount …) — same transaction.
            from app.services.payroll_hooks import after_bookings_money_change

            await after_bookings_money_change(self.db, list(written), session=session)
        after_doc = await self.repo.find_by_id(booking_id, session=session)
        after = money_snapshot(after_doc)
        credit = r2((money_result or {}).get("wallet_credit"))
        due_up = r2(max(0.0, after["amount_due"] - before["amount_due"]))
        if plan.cancel:
            refund = bm.refundable(after_doc)
            warnings = [*plan.warnings, f"It will be cancelled (no charge) and ₹{refund:g} becomes a refund due to the customer (an admin decides — not added to their wallet automatically)."]
        else:
            refund = 0.0
            warnings = list(plan.warnings)
        result = {
            "booking_id": booking_id, "booking_number": lead.get("booking_number"), "changed": True, "dry_run": bool(p.dry_run),
            "changes": changes, "warnings": warnings,
            "money": {
                "before": before, "after": after, "customer_owes": due_up, "wallet_credit": credit,
                "wallet_refund_on_cancel": refund, "captain_wallet_delta": captain_delta,
                "captain_cash_shift": r2((money_result or {}).get("captain_cash_shift")),
                "refund_due": r2((money_result or {}).get("refund_due")),
            },
            "version": booking_version(after_doc), "already_applied": False,
            "message": self._summary(before, after, credit, due_up, plan.cancel, r2((money_result or {}).get("captain_cash_shift")), r2((money_result or {}).get("refund_due"))),
        }
        plan.money_result = money_result
        plan.after_doc = after_doc
        plan.written = written
        return result

    async def _apply_revert(self, plan, fresh, booking_id, target_set, sets, when, who, changes, captain_before, session) -> None:
        """What "send it back" really does to the car(s) of the visit that were in
        progress with the captain: the same clean slate `captain_cancel` leaves
        (heading/arrival/geo reset, late-start penalty handed back, issue flags
        cleared), plus the photos and times, which are archived — never lost — on
        `progress_archive`. A released job also loses its assignment and times; a
        job kept on its captain (Assigned) keeps both and simply starts over."""
        rev = plan.revert
        release = rev["release"]
        to_status = rev["to"]
        for cid, car in fresh.items():
            lead_car = cid == booking_id
            if not lead_car and (car.get("status") not in _IN_PROGRESS or car.get("status") == to_status):
                continue
            if lead_car and car.get("status") == to_status:
                continue
            fields = {
                "heading_at": None, "heading_location": None, "geo_checks": {}, "geo_last_fix_at": None, "geo_override": False,
                "location_warning": None, "vehicle_verified": False, "vehicle_verified_at": None,
                "arrival_location": None, "arrival_flagged": False, "arrival_distance_m": None, "arrival_no_gps": False,
                "arrival_code_failures": 0, "arrival_code_locked": False, "arrival_code_locked_at": None, "start_lockout_lifted": None,
                "service_started_at": None, "before_photo": None, "before_photo_flagged": False, "before_photo_distance_m": None,
                "after_photo": None, "after_photo_flagged": False, "after_photo_distance_m": None,
                "actual_duration_minutes": None, "delay_minutes": None, "quick_completion_flagged": False, "equipment_used": [],
                "captain_start_stage": None, "late_penalty_pct": 0, "late_penalty_amount": 0,
                "issue_flag": None, "issue_resolved": True, "resolved_issue_flag": None, "issue_notes": None,
                "admin_reopened_at": when,
            }
            if release:
                previous = list(car.get("previous_captain_ids", []))
                if car.get("captain_id") and car["captain_id"] not in previous:
                    previous.append(car["captain_id"])
                fields.update({
                    "captain_id": None, "assigned_at": None, "estimated_start_at": None, "self_assigned": False,
                    "previous_captain_ids": previous,
                })
            if not lead_car:
                fields["status"] = to_status
            penalty = float(car.get("late_penalty_amount") or 0)
            if penalty:
                # His late-start penalty leaves with the start it was charged for (as captain_cancel does).
                fields["captain_service_pay"] = round(float(car.get("captain_service_pay") or 0) + penalty, 2)
                fields["captain_earning"] = round(float(car.get("captain_earning") or 0) + penalty, 2)
                fields["platform_earning"] = round(float(car.get("platform_earning") or 0) - penalty, 2)
            # The stock he took out at "heading out" goes back into the center's store.
            for item in car.get("equipment_used") or []:
                qty = int(item.get("quantity") or 0)
                if qty > 0 and ObjectId.is_valid(str(item.get("inventory_item_id") or "")):
                    await self.svc.inventory_repo.collection.update_one(
                        {"_id": ObjectId(item["inventory_item_id"]), "service_center_id": car["service_center_id"]},
                        {"$inc": {"quantity_available": qty}}, session=session,
                    )
            archive = {k: car.get(k) for k in _ARCHIVE_KEYS if car.get(k) not in (None, False, {}, [], 0)}
            archive.update({
                "reverted_at": when, "reverted_by": who.get("id"), "reverted_by_name": who.get("name"),
                "from_status": car.get("status"), "to_status": to_status, "released": release,
            })
            plan.pushes.setdefault(cid, {})["progress_archive"] = archive
            (target_set if lead_car else sets[cid]).update(fields)
            if not lead_car:
                plan.released.append(cid)
        if release and captain_before:
            changes.append(_change(fresh[booking_id], "captain_released", "Captain Released", plan.captain.get("old_name"), None))
        elif not release:
            changes.append(_change(fresh[booking_id], "progress_reset", "Job Progress Reset", _label(rev["from"]), _label(to_status)))

    async def _money(self, plan, p, lead, merged, target_set, who, when, session, changes) -> dict | None:
        old_md = r2(lead.get("manager_discount"))
        old_tip = r2(lead.get("tip_amount"))
        subtotal = plan.subtotal_new if plan.subtotal_new is not None else r2(lead.get("subtotal"))
        total_disc_old = r2(lead.get("discount_amount"))
        coupon_old = max(0.0, r2(total_disc_old - old_md))
        reprice = bool(plan.service_fields) or plan.md_target is not None or plan.coupon_discount_new is not None
        coupon_part = plan.coupon_discount_new if plan.coupon_discount_new is not None else coupon_old
        travel_new = r2(target_set.get("travel_charge", lead.get("travel_charge")))
        d_travel = r2(travel_new - r2(lead.get("travel_charge")))
        d_added = r2(r2(target_set.get("added_services_total", lead.get("added_services_total"))) - r2(lead.get("added_services_total")))
        # a tip belongs to a job that is done
        tip_new = old_tip if plan.tip_target is None else float(plan.tip_target)
        will_be_done = (plan.status or lead.get("status")) == BookingStatus.COMPLETED.value
        if plan.tip_target is not None and tip_new > 0 and not will_be_done:
            raise BadRequestException("A tip can only be recorded on a completed booking.")
        d_tip = r2(tip_new - old_tip)
        total_old = bm.total_of(lead)
        # The bill with no manager discount on it, after these changes — and the
        # part of it a discount may take: the SAME rule as Give Discount.
        undiscounted = r2(total_old + old_md + (subtotal - r2(lead.get("subtotal"))) - (coupon_part - coupon_old) + d_travel + d_added + d_tip)
        md = old_md
        if reprice:
            limit = discountable_rupees({**lead, "total_amount": undiscounted, "manager_discount": 0, "tip_amount": tip_new})
            if plan.md_target is None:
                md = min(old_md, float(limit))
            elif plan.md_target > limit:
                raise BadRequestException(discount_cap_message(limit))
            else:
                md = float(plan.md_target)
        discount_total = round(coupon_part + md, 2) if reprice else total_disc_old
        earning_old = r2(lead.get("captain_earning"))
        # (a job sent back hands the late-start penalty back — that earning is already in target_set)
        earning_new = plan.earning_new if plan.earning_new is not None else r2(target_set.get("captain_earning", earning_old))
        total_new = r2(undiscounted - md)
        if total_new < -EPSILON:
            raise BadRequestException("That would make the total negative.")
        total_new = max(0.0, total_new)
        if plan.md_target is not None or abs(md - old_md) > EPSILON:
            # the SAME stamp (and captain-share clamp) as Give Discount — one place builds it
            target_set.update(discount_stamp(lead, md, by=who.get("id"), when=when, reason=p.reason))
            changes.append(_change(lead, "manager_discount", "Discount", old_md, md))
        if plan.service_fields or plan.md_target is not None or plan.coupon_discount_new is not None:
            target_set["discount_amount"] = discount_total
            if plan.coupon_discount_new is not None and abs(plan.coupon_discount_new - max(0.0, total_disc_old - old_md)) > EPSILON:
                changes.append(_change(lead, "coupon_discount", "Coupon Discount", max(0.0, total_disc_old - old_md), plan.coupon_discount_new))
        if plan.tip_target is not None and abs(d_tip) > EPSILON:
            target_set.update({"tip_amount": tip_new, "tip_updated_by": who.get("id"), "tip_updated_at": when})
            changes.append(_change(lead, "tip_amount", "Tip", old_tip, tip_new))
        method = plan.tip_method or lead.get("tip_method") or "cash"
        if plan.tip_method and tip_new > 0:
            target_set["tip_method"] = method
        if tip_new <= 0 and plan.tip_target is not None:
            target_set["tip_method"] = None
            if lead.get("tip_received"):
                target_set["tip_received"] = False
        # the bill and the platform's share: the SAME formula as Give Discount (this edit also moves other price lines)
        target_set.update(money_after_discount(lead, md, total_new=total_new, earning_delta=earning_new - earning_old))
        if abs(total_new - total_old) > EPSILON:
            changes.append(_change(lead, "total_amount", "Total", total_old, total_new))
        # money received: the tip handed over with a manager's bill, then the admin's corrections
        cash, online = received_by_method(lead)
        # a tip a manager recorded on a captain job (set_tip) is received money too
        manager_done = lead.get("completed_by_role") == "manager" or bool(lead.get("tip_received"))
        paid_adjust = 0.0
        if manager_done and abs(d_tip) > EPSILON:
            # the tip moves between the two received-money buckets by the ONE rule (booking_money), the same as the tip intent
            cash, online = bm.move_tip_buckets(lead, old_tip, tip_new, method)
            paid_adjust += d_tip
        rows = []
        cap_cash = r2(lead.get("captain_cash_collected")) if lead.get("captain_cash_collected") is not None else bm.captain_cash_held(lead)
        rev = int(lead.get("admin_edit_rev") or 0) + 1
        # "How Was It Paid?" — an edit that COMPLETES a booking asks what was received, judged on the bill AFTER this edit's discount:
        # what staff say they received is recorded as a payment in this same edit; what is still owed is stamped so the Money Check can
        # say WHY a completed booking shows Payment Due (no outcome from an older app = not paid, "No Payment Decision Recorded").
        if plan.status == BookingStatus.COMPLETED.value and lead.get("status") != BookingStatus.COMPLETED.value:
            # (the SAME request's own payment adjustments already count as received: "Record A Payment" + "How Was It Paid?" must
            # not both be applied for one rupee)
            due_after = r2(max(0.0, total_new - r2(lead.get("wallet_applied")) - bm.amount_paid_of(lead) - sum(a.delta for a in plan.adjustments)))
            if due_after > EPSILON:
                res = self.svc._resolve_staff_payment(
                    p.payment_outcome, p.amount_received, p.payment_method, p.unpaid_reason, due_after, prepaid_only=bool(lead.get("prepaid_only")),
                )
                got = (due_after if res["limit"] is None else res["limit"]) if res["method"] else 0.0
                if got > EPSILON:
                    plan.adjustments = [*plan.adjustments, PaymentAdjustment(delta=got, method=res["method"], note="Recorded when completing")]
                if res["unpaid_reason"] and due_after - got > EPSILON:
                    target_set["completed_unpaid"] = {"reason": res["unpaid_reason"], "by": who.get("id"), "at": when}
        for i, a in enumerate(plan.adjustments):
            paid_adjust += a.delta
            if a.method == "cash":
                cash = r2(cash + a.delta)
            else:
                online = r2(online + a.delta)
            if a.affects_captain_cash:
                cap_cash = r2(cap_cash + a.delta)
            rows.append({
                "key": f"adj:{lead['_id']}:{rev}:{i}", "amount": a.delta, "method": a.method, "adjusts": a.payment_key,
                "note": a.note, "reason": p.reason, "at": when, "by": who.get("id"), "role": "admin",
            })
            changes.append(_change(lead, "payment", "Payment Correction", a.payment_key or "Received", f"{'+' if a.delta > 0 else '−'}₹{abs(a.delta):g} ({a.method})"))
        plan.payment_rows = rows
        if cash < -EPSILON or online < -EPSILON:
            raise BadRequestException("That would take more out of the cash or online payments than was ever received.")
        cap = max(0.0, r2(bm.paid_by_customer(lead) + paid_adjust - r2(lead.get("paid_back_total"))))
        # A price cut after the captain took the cash: the surplus comes off the cash he still holds (the manager's
        # "Take Cash" follows the bill) unless the admin is correcting the payments by hand in the same edit.
        # A discount NEVER credits the wallet: whatever part of this price cut is a bigger discount (the manager
        # discount or a coupon) comes off the captain's cash or becomes a refund due; only a removed service / a lower
        # price can still go back to the wallet, under `cap`.
        discount_drop = max(0.0, r2(discount_total - total_disc_old)) if reprice else 0.0
        money = await self.money.settle_after_discount(
            lead, {**merged, "total_amount": total_new}, actor=who, reason="Edited by an admin", session=session,
            paid_adjust=paid_adjust, credit_cap=cap, kind=Kind.ADJUSTMENT, captain_cash_follows=not p.payment_adjustments,
            discount_drop=discount_drop, refund_cap=cap,
            discount_lowered=max(0.0, r2(total_disc_old - discount_total)) if reprice else 0.0,
        )
        target_set.update(money["fields"])
        # What the customer gave less of (a discount after payment) leaves the recorded money received with it.
        cash = r2(cash - money.get("received_cut_cash", money.get("captain_cash_shift", 0.0)))
        online = r2(online - money.get("received_cut_online", 0.0) + money.get("restored_online", 0.0))
        target_set.update({"paid_cash": max(0.0, cash), "paid_online": max(0.0, online)})
        if plan.adjustments and any(a.affects_captain_cash for a in plan.adjustments):
            target_set["captain_cash_collected"] = max(0.0, cap_cash)
        if abs(money["fields"]["amount_paid"] - bm.amount_paid_of(lead)) > EPSILON:
            changes.append(_change(lead, "amount_paid", "Amount Paid", bm.amount_paid_of(lead), money["fields"]["amount_paid"]))
        if plan.status == BookingStatus.AWAITING_PAYMENT.value and money["amount_due"] <= EPSILON:
            raise BadRequestException("Nothing is due on this booking, so it can't be 'Awaiting Payment'.")
        return money

    @staticmethod
    def _summary(before: dict, after: dict, credit: float, due_up: float, cancel: bool, captain_cash: float = 0.0, refund_due: float = 0.0) -> str:
        bits = [f"Total ₹{before['total']:g} → ₹{after['total']:g}"]
        if after["amount_due"] != before["amount_due"]:
            bits.append(f"amount due ₹{before['amount_due']:g} → ₹{after['amount_due']:g}")
        if captain_cash > EPSILON:
            bits.append(f"₹{captain_cash:g} comes off the cash the captain holds")
        if credit > EPSILON:
            bits.append(f"₹{credit:g} of the wallet balance spent on it goes back to the customer's wallet")
        if refund_due > EPSILON:
            bits.append(f"₹{refund_due:g} was already paid — a refund due to the customer (an admin decides; not added to their wallet automatically)")
        if due_up > EPSILON:
            bits.append(f"the customer owes ₹{due_up:g} more")
        if cancel:
            bits.append("the booking will be cancelled")
        return ". ".join(bits) + "."

    # ------------------------------------------------------------------
    # After the commit
    # ------------------------------------------------------------------

    async def _after(self, booking, visit, plan, payload, result, actor, who) -> None:
        svc = self.svc
        post = svc._post_commit
        lead = plan.after_doc or booking
        bid = str(booking["_id"])
        if plan.money_result:
            await post("price-change money", lead, self.money.after_price_change([plan.money_result], "Edited by an admin"))
        if plan.release_coupon:
            await post("coupon release", lead, svc.coupon_service.reverse_usage(plan.release_coupon, booking["customer_id"], bid))
        if plan.status == BookingStatus.COMPLETED.value and booking.get("status") != BookingStatus.COMPLETED.value:
            await post("completion effects", lead, svc._after_visit_completed(lead["customer_id"], [lead], lead.get("completed_at") or _now(), send_whatsapp=False))
        if plan.cancel:
            from app.schemas.booking_schema import BookingCancelRequest

            try:
                await svc.cancel_booking(
                    bid, BookingCancelRequest(reason=f"Cancelled by an admin: {payload.reason}"[:300]), actor["id"], "admin", None,
                )
            except BadRequestException as exc:
                result.setdefault("warnings", []).append(f"The other edits were saved, but the cancel was refused: {exc.message}")
        from app.services.audit_service import AuditService

        await post("admin edit audit", lead, AuditService(self.db).log_action(
            actor["id"], "admin", "ADMIN_EDIT_BOOKING", "bookings", bid,
            {"reason": payload.reason, "fields": payload.changed_fields(), "changes": result["changes"],
             "before": result["money"]["before"], "after": result["money"]["after"], "wallet_credit": result["money"]["wallet_credit"],
             "idempotency_key": payload.idempotency_key},
            service_center_id=lead.get("service_center_id"),
        ))
        credit = r2(result["money"]["wallet_credit"])
        refund_due = r2(result["money"].get("refund_due"))
        line = f"Edited by admin {who.get('name') or ''} — {payload.reason}".strip() + (f" · ₹{credit:g} back to the wallet" if credit > EPSILON else "") + (
            f" · ₹{refund_due:g} refund due to the customer (paid online) — not added to the wallet" if refund_due > EPSILON else ""
        )
        if refund_due > EPSILON:
            await post("refund due notice", lead, self.adj._tell_refund_due(booking, lead.get("booking_number"), refund_due))
        if plan.forced:
            line += " · status forced by admin (steps skipped)"
        await post("history row", lead, svc._record_history(
            bid, BookingStatus(lead["status"]), actor["id"], line,
            changes=[{k: c[k] for k in ("booking_id", "booking_number", "field", "from", "to") if k in c} for c in result["changes"]][:30],
        ))
        for sid in plan.released:
            sib = (plan.written or {}).get(sid)
            if sib:
                await post("history row", lead, svc._record_history(
                    sid, BookingStatus(sib["status"]), actor["id"],
                    f"Sent back with {booking.get('booking_number')} by admin {who.get('name') or ''} — {payload.reason}".strip(),
                ))
        await post("admin edit notices", lead, self._tell(booking, lead, plan, result, who))
        for doc in (plan.written or {}).values():
            await svc._broadcast_booking_changed(doc)
        if plan.move:
            await svc._broadcast_slots_changed(booking["service_center_id"], plan.move["old_date"])
            await svc._broadcast_slots_changed(lead["service_center_id"], plan.move["date"])

    async def _tell(self, booking, lead, plan, result, who) -> None:
        svc = self.svc
        number = booking.get("booking_number")
        center = await svc.center_repo.find_by_id(booking["service_center_id"])
        fields = ", ".join(sorted({c["label"] for c in result["changes"]})) or "details"
        sent_back = bool(plan.revert and plan.revert["release"])
        for manager_id in await svc._manager_recipients(booking.get("service_center_id"), (center or {}).get("manager_id")):
            if sent_back:
                await svc.notifications.notify(
                    manager_id, f"Needs A New Captain — {number}",
                    f"{who.get('name') or 'An admin'} sent {number} back to {_label(lead.get('status'))}. Its captain was released — assign a new one.",
                    NotificationType.BOOKING, str(booking["_id"]), send_whatsapp=False, background=True,
                )
                continue
            await svc.notifications.notify(
                manager_id, f"Admin Edited Booking — {number}", f"{who.get('name') or 'An admin'} changed {fields} on {number}.",
                NotificationType.BOOKING, str(booking["_id"]), send_whatsapp=False, background=True,
            )
        money = result["money"]
        disc = next((c for c in result["changes"] if c["field"] == "manager_discount"), None)
        if disc is not None and lead.get("status") != BookingStatus.CANCELLED.value:
            new_d, old_d = float(disc["to"] or 0), float(disc["from"] or 0)
            due = money["after"]["amount_due"]
            if new_d <= 0:
                line = f"The Discount On Your Booking {number} Was Removed. New Amount Due: ₹{due:g}"
            elif new_d > old_d:
                line = f"A Discount Of ₹{new_d:g} Was Applied To Your Booking {number}. New Amount Due: ₹{due:g}"
            else:
                line = f"Your Booking {number} Discount Is Now ₹{new_d:g}. New Amount Due: ₹{due:g}"
            await svc.notifications.notify(
                lead["customer_id"], "Discount Applied" if new_d > 0 else "Discount Removed", line, NotificationType.BOOKING,
                str(booking["_id"]), send_whatsapp=True, background=True,
            )
        customer_facing = {"Date", "Time Slot", "Address", "Services", "Car Type", "Total", "Status", "Tip", "Payment Correction"}
        labels = {c["label"] for c in result["changes"]} - ({"Total"} if disc is not None else set())
        if customer_facing & labels and lead.get("status") != BookingStatus.CANCELLED.value:
            line = f"Your Booking {number} Was Updated By Blussit."
            if abs(money["after"]["total"] - money["before"]["total"]) > EPSILON:
                line += f" New Total: ₹{money['after']['total']:g}."
            if money["after"]["amount_due"] > EPSILON:
                line += f" Amount Due: ₹{money['after']['amount_due']:g}."
            if money["wallet_credit"] > EPSILON:
                line += f" ₹{money['wallet_credit']:g} Of Your Wallet Balance Was Returned."
            if (money.get("refund_due") or 0) > EPSILON:
                line += f" ₹{money['refund_due']:g} Will Be Refunded After We Review It."
            await svc.notifications.notify(
                lead["customer_id"], "Booking Updated", line, NotificationType.BOOKING, str(booking["_id"]), send_whatsapp=False, background=True,
            )
        if plan.washer and plan.washer["changing"]:
            if plan.washer["old_id"]:
                await svc.notifications.notify(
                    plan.washer["old_id"], "Job Changed", f"{number} is no longer credited to you — an admin changed who did it.",
                    NotificationType.BOOKING, str(booking["_id"]), send_whatsapp=False, background=True,
                )
            if plan.washer["new_id"]:
                await svc.notifications.notify(
                    plan.washer["new_id"], "Job Credited To You", f"{number} was credited to you by an admin.",
                    NotificationType.BOOKING, str(booking["_id"]), send_whatsapp=False, background=True,
                )
        old_captain = booking.get("captain_id")
        if old_captain and old_captain != lead.get("captain_id"):
            await svc.notifications.notify(
                old_captain, "Job Changed", f"{number} is no longer yours — an admin changed it.", NotificationType.BOOKING,
                str(booking["_id"]), send_whatsapp=False, background=True,
            )
        if plan.revert and not plan.revert["release"] and lead.get("captain_id") and lead.get("captain_id") == old_captain:
            await svc.notifications.notify(
                old_captain, "Job Sent Back", f"{number} was moved back to {_label(lead.get('status'))} by an admin — start it again from the beginning.",
                NotificationType.BOOKING, str(booking["_id"]), send_whatsapp=False, background=True,
            )
        if lead.get("captain_id") and lead.get("captain_id") != old_captain:
            done = lead.get("status") == BookingStatus.COMPLETED.value
            # A REAL new job (not a completed one credited afterwards) reaches the captain on WhatsApp too, in the
            # same six-field template as a manager's assignment.
            live_job = lead.get("status") not in (BookingStatus.COMPLETED.value, BookingStatus.CANCELLED.value)
            wa = {"wa_event": "captain_new_job", "wa_params": await svc._captain_job_params(lead)} if live_job else {}
            await svc.notifications.notify(
                lead["captain_id"], "Job Credited To You" if done else "New Job",
                f"{number} was credited to you by an admin — it now shows in your completed jobs and earnings." if done else f"{number} was assigned to you by an admin.",
                NotificationType.BOOKING, str(booking["_id"]), send_whatsapp=live_job, background=True, **wa,
            )
        elif (
            lead.get("captain_id") and lead.get("captain_id") == old_captain
            and lead.get("status") not in (BookingStatus.COMPLETED.value, BookingStatus.CANCELLED.value)
            and {"Date", "Time Slot", "Services", "Car Type", "Total", "Address"} & {c["label"] for c in result["changes"]}
        ):
            # The captain keeps the job but what he was told changed: one "Job updated" with the new details.
            await svc.notifications.notify(
                lead["captain_id"], "Job Changed", f"{number} was changed by an admin — check the new details.",
                NotificationType.BOOKING, str(booking["_id"]), background=True,
                wa_event="captain_job_changed", wa_params=await svc._captain_job_params(lead),
            )

    # ------------------------------------------------------------------
    # History
    # ------------------------------------------------------------------

    async def history(self, booking_id: str, limit: int = 100) -> list[dict]:
        rows = await self.adjustments.find({"booking_id": booking_id, "ledger_event": {"$ne": True}}).sort([("created_at", -1), ("_id", -1)]).limit(limit).to_list(length=limit)
        return [BookingAdjustService.adjustment_view(r) for r in rows]


class _Plan:
    """What an admin edit will do, decided before the transaction."""

    def __init__(self, booking: dict, visit: list[dict]):
        self.booking = booking
        self.visit_ids = [str(c["_id"]) for c in visit]
        self.visit_fields: dict[str, dict] = {}
        self.visit_changes: list[dict] = []
        self.target_fields: dict = {}
        self.service_fields: dict = {}
        self.changes_text: list[dict] = []
        self.warnings: list[str] = []
        self.center: dict | None = None
        self.new_center: dict | None = None
        self.new_customer: dict | None = None
        self.new_address: dict | None = None
        self.saved_address: dict | None = None
        self.address_in = None
        self.travel: dict | None = None
        self.move: dict | None = None
        self.captain: dict | None = None
        self.status: str | None = None
        self.revert: dict | None = None
        self.forced = False
        self.captain_moves: list[dict] = []
        self.washer: dict | None = None
        self.pushes: dict[str, dict] = {}
        self.released: list[str] = []
        self.cancel = False
        self.completed_at = None
        self.md_target: int | None = None
        self.tip_target: int | None = None
        self.tip_method: str | None = None
        self.adjustments: list = []
        self.payment_rows: list[dict] = []
        self.subtotal_new: float | None = None
        self.coupon_discount_new: float | None = None
        self.earning_new: float | None = None
        self.release_coupon: str | None = None
        self.money_result: dict | None = None
        self.after_doc: dict | None = None
        self.written: dict | None = None
        self._car_by_id = {str(c["_id"]): c for c in visit}

    def reset(self) -> None:
        """A retried transaction starts clean (the plan itself is read-only)."""
        self.payment_rows = []
        self.pushes = {}
        self.released = []
        self.captain_moves = []
        self.money_result = None
        self.after_doc = None
        self.written = None

    def target(self, field: str, label: str, value) -> None:
        old = self.booking.get(field)
        if old != value:
            self.target_fields[field] = value
            self.changes_text.append(_change(self.booking, field, label, old, value))

    def visit(self, car: dict, field: str, label: str, value, *, display=None, silent: bool = False) -> None:
        old = car.get(field)
        if old == value:
            return
        self.visit_fields.setdefault(str(car["_id"]), {})[field] = value
        if not silent:
            a, b = display if display else (old, value)
            self.visit_changes.append(_change(car, field, label, a, b))

    def visit_all(self, field: str, label: str, value, *, display=None, silent: bool = False, only_ids: list[str] | None = None) -> None:
        first = True
        for cid in only_ids or self.visit_ids:
            car = self._car_by_id[cid]
            if car.get("status") == BookingStatus.CANCELLED.value:
                continue
            self.visit(car, field, label, value, display=display, silent=silent or not first)
            first = False
