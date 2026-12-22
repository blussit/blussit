"""
Post-booking money tools (founder 2026-10-28).

  set_discount     A manager (his own center) or an admin gives, raises,
                   lowers or removes a discount on an EXISTING booking — the
                   discount button the customer never had. It is a TARGET
                   ("the manager discount on this booking is now ₹X"), so a
                   retry changes nothing, and it goes through the same money
                   model as everything else:

                     total_amount     −Δ      (never below the tip / carried
                                              previous balance — the bill)
                     discount_amount  +Δ      (coupon / offer / plan lines
                                              are not touched)
                     platform_earning −Δ      (the captain's earning is a
                                              share of the PRICE, not of the
                                              discount; the platform bears it)
                     amount_due / amount_paid / wallet_applied / payment_status
                                              by MoneyService.settle_after_discount:
                                              the discount first reduces what
                                              is due. When the customer has
                                              ALREADY paid more than the new
                                              total, the surplus NEVER goes to
                                              their wallet (founder 2026-12-20:
                                              the customer simply paid less at
                                              the door — an adjustment on our
                                              side): it comes off the cash the
                                              captain holds when he holds it,
                                              else it is flagged on the booking
                                              as `refund_due_amount` for an
                                              admin to settle by hand.

                   One transaction, serialised with every other change to the
                   customer's visit (the same customer-doc write cancel /
                   reschedule / edit make), guarded on the exact money it read
                   (409 on a stale `expected_version` or a concurrent change),
                   idempotent on `idempotency_key`, with one immutable
                   `booking_adjustments` row per car (before / after, actor,
                   reason, time) and an audit-log entry.

  list_adjustments the history the manager / admin drawer shows.

The admin's full edit lives in booking_admin_edit_service.py and uses the same
helpers (version token, adjustment rows, notifications).
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.authz import ensure_own_center
from app.core.exceptions import BadRequestException, ConflictException, ForbiddenException, NotFoundException, TooManyRequestsException
from app.models.enums import BookingStatus, NotificationType
from app.services.payroll_hooks import after_booking_money_change
from app.services import booking_money as bm
from app.services.booking_money import EPSILON, r2
from app.services.booking_service import BookingService
from app.services.pricing_service import PricingService
from app.utils.money import round_rupees, split_whole_rupees
from app.utils.serializers import serialize_doc

logger = logging.getLogger(__name__)

# What a manager may still discount: not started yet or in progress. A
# completed booking is the admin's alone; cancelled / deleted ones are over.
MANAGER_DISCOUNT_STATUSES = frozenset({
    BookingStatus.AWAITING_PAYMENT.value, BookingStatus.PENDING.value, BookingStatus.ASSIGNED.value,
    BookingStatus.CAPTAIN_ON_THE_WAY.value, BookingStatus.SERVICE_STARTED.value, BookingStatus.RESCHEDULED.value,
})
MAX_DISCOUNT_CHANGES = 40
# A discount is the customer paying less at the door — never money for their wallet.
WALLET_REFUSAL = "Discounts Never Go To The Customer's Wallet"
# The customer is WhatsApp'd about a discount at most this often per booking
# (the in-app line is always written) — a toggling manager can't spam them.
WHATSAPP_COOLDOWN_SECONDS = 600


class NothingToDiscount(BadRequestException):
    error_code = "NOTHING_TO_DISCOUNT"


class StaleBooking(ConflictException):
    error_code = "STALE_BOOKING"


class _Preview(Exception):
    """Raised at the end of a dry run's transaction to abort it."""

    def __init__(self, result: dict):
        super().__init__("dry run")
        self.result = result


def _now() -> datetime:
    """UTC now at millisecond precision — what Mongo stores — so a value
    written and later matched by equality (notified_at marking) agrees."""
    now = datetime.now(timezone.utc)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


def booking_version(doc: dict | None) -> str:
    """A short token that changes whenever anything an editor decides on
    changes — money, status, schedule, captain, tip, discount. The client
    echoes it back as `expected_version`; a mismatch is a 409."""
    d = doc or {}
    parts = [
        str(d.get("updated_at")), str(d.get("status")), str(d.get("total_amount")), str(d.get("amount_paid")),
        str(d.get("wallet_applied")), str(d.get("money_rev")), str(d.get("manager_discount")), str(d.get("tip_amount")),
        str(d.get("scheduled_date")), str(d.get("scheduled_slot")), str(d.get("captain_id")), str(d.get("customer_id")),
        str(d.get("service_center_id")), str(len(d.get("payment_keys") or [])),
        str(len(d.get("payment_adjustments") or [])), str(d.get("admin_edit_rev")),
    ]
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def discountable_rupees(car: dict) -> int:
    """The part of this car's bill a manager discount may take away, in whole
    rupees: the bill so far (with any discount already given added back)
    less the tip (the customer's gift) and any previous wallet balance this
    booking carries (a debt, not a price). A plan-covered wash with no extras
    has none."""
    total = bm.total_of(car)
    md = r2(car.get("manager_discount"))
    tip = r2(car.get("tip_amount"))
    carried = r2(car.get("wallet_due_carried"))
    return max(0, int(r2(total + md - tip - carried) + 1e-9))


def captain_cash_unreturned(car: dict) -> float:
    """The cash this booking's captain took from the customer and has not handed to the business yet (0 for a manager's
    own job or a booking nobody collected cash for)."""
    if bm.captain_wallet_exempt(car):
        return 0.0
    held = bm.captain_cash_held(car)
    return r2(held - min(held, r2(car.get("captain_cash_returned"))))


def money_snapshot(car: dict) -> dict:
    view = bm.money_view(car)
    return {
        "manager_discount": r2(car.get("manager_discount")), "total": view["total"], "amount_paid": view["amount_paid"],
        "wallet_applied": view["wallet_applied"], "amount_due": view["amount_due"], "payment_status": view["payment_status"],
        "platform_earning": r2(car.get("platform_earning")), "tip_amount": r2(car.get("tip_amount")),
    }


def payback_cap(car: dict) -> float:
    """The most that can go back to the customer's wallet for this booking:
    what they actually paid for it, less what a manager already paid back."""
    return max(0.0, r2(bm.paid_by_customer(car) - r2(car.get("paid_back_total"))))


# ---------------------------------------------------------------------------
# The ONE discount update — Give Discount, the captain's on-the-spot discount and an admin edit all build a car's
# discount numbers here (pure functions) and settle them through MoneyService; nothing else restates these formulas.
# ---------------------------------------------------------------------------


def discount_state(car: dict) -> dict:
    """What a staff screen needs to show (or hide) the Give Discount button — the SERVER's rule, never restated in the
    browser: the rupees a discount may still take off this car, and which staff roles may change it in its state."""
    status = car.get("status")
    open_for_admin = status != BookingStatus.CANCELLED.value and not car.get("is_deleted")
    return {
        "discountable": discountable_rupees(car),
        "discount_admin_open": open_for_admin,
        "discount_manager_open": open_for_admin and status in MANAGER_DISCOUNT_STATUSES,
    }


def discount_cap_message(limit: float) -> str:
    """The one sentence every path uses when a discount is more than the bill allows."""
    return f"The discount can't be more than the bill (₹{limit:g})."


def money_after_discount(car: dict, new_manager_discount: float, *, total_new: float | None = None, earning_delta: float = 0.0) -> dict:
    """The bill and the platform's share once this car's manager discount is `new_manager_discount`. `total_new`
    is given by an admin edit (which moves other price lines in the same step); `earning_delta` is a change to the
    captain's own earning made in that same edit. A discount comes off the platform's share, never the captain's."""
    delta = r2(r2(new_manager_discount) - r2(car.get("manager_discount")))
    total_old = bm.total_of(car)
    total = r2(total_old - delta) if total_new is None else total_new
    return {
        "total_amount": total,
        "platform_earning": r2(r2(car.get("platform_earning")) + (total - total_old) - earning_delta),
    }


def discount_stamp(car: dict, new_manager_discount: float, *, by: str | None, when: datetime, reason: str | None) -> dict:
    """Who set the manager discount, when and why — and the part the captain gave on the spot can never exceed it."""
    fields = {
        "manager_discount": float(new_manager_discount), "manager_discount_by": by, "manager_discount_at": when,
        "manager_discount_reason": reason,
    }
    if r2(new_manager_discount) < r2(car.get("captain_discount")) - EPSILON:
        fields["captain_discount"] = float(new_manager_discount)
    return fields


class BookingAdjustService:
    def __init__(self, db):
        self.db = db
        self.svc = BookingService(db)
        self.repo = self.svc.repo
        self.money = self.svc.money
        self.adjustments = db.booking_adjustments

    # ------------------------------------------------------------------
    # Access
    # ------------------------------------------------------------------

    async def _load(self, booking_id: str, actor: dict) -> dict:
        """The booking, or 404 — also for a manager outside its center: an
        id from another center must not confirm that it exists."""
        booking = await self.repo.find_by_id(booking_id) if ObjectId.is_valid(str(booking_id or "")) else None
        if not booking:
            raise NotFoundException("Booking not found")
        if actor["role"] == "manager":
            try:
                ensure_own_center("manager", actor.get("center"), booking.get("service_center_id"))
            except ForbiddenException:
                raise NotFoundException("Booking not found") from None
        elif actor["role"] != "admin":
            raise ForbiddenException("You do not have permission to perform this action")
        return booking

    async def throttle(self, actor_id: str, limit: int, window_seconds: int = 300) -> None:
        """A staff account can change money on at most `limit` bookings per
        window — a stolen or careless session can't sweep the whole queue."""
        since = _now() - timedelta(seconds=window_seconds)
        if await self.adjustments.count_documents({"actor_id": actor_id, "created_at": {"$gte": since}, "ledger_event": {"$ne": True}}) >= limit:
            raise TooManyRequestsException("Too many price changes in a short time — wait a few minutes and try again.")

    # ------------------------------------------------------------------
    # Discount
    # ------------------------------------------------------------------

    @staticmethod
    def _targets(cars: list[dict], payload) -> tuple[int, list[int]]:
        """(total discount wanted, per-car shares) in whole rupees."""
        bases = [discountable_rupees(c) for c in cars]
        bill = sum(bases)
        if payload.amount is not None:
            target = int(payload.amount)
        else:
            target = int(round_rupees(Decimal(bill) * Decimal(str(payload.percent)) / Decimal(100)))
        if target > bill:
            if bill <= 0:
                if any(c.get("subscription_id") for c in cars):
                    raise NothingToDiscount("This wash is covered by the customer's plan, so there is nothing to discount.")
                raise NothingToDiscount("There is nothing left on this booking to discount.")
            raise BadRequestException(discount_cap_message(bill))
        shares = split_whole_rupees(target, [float(b) for b in bases], caps=[float(b) for b in bases])
        return target, shares

    async def set_discount(self, booking_id: str, payload, actor: dict, *, in_session=None, defer_post: list | None = None) -> dict:
        """`actor`: {"id", "role", "center"}. Returns the result (see
        `_result`); `dry_run` runs the real transaction and aborts it.

        `in_session`: run inside the CALLER's transaction instead of opening one (mark-done / complete-for-captain put the
        discount and the completion in one commit, so the payment is recorded on the discounted bill). The work that must
        only follow a commit (notifications, audit) is then handed back through `defer_post` (a list the caller awaits
        after its own commit)."""
        if payload.payback == "wallet":
            raise BadRequestException(WALLET_REFUSAL)
        booking = await self._load(booking_id, actor)
        role = actor["role"]
        lead_key = f"disc:{booking_id}:{payload.idempotency_key}" if payload.idempotency_key else None
        if lead_key:
            done = await self.adjustments.find_one({"key": lead_key})
            if done is not None:
                return {**(done.get("result") or {}), "already_applied": True}
        if booking.get("status") == BookingStatus.CANCELLED.value:
            raise BadRequestException("This booking was cancelled — there is nothing to discount.")
        if booking.get("status") == BookingStatus.COMPLETED.value and role != "admin":
            raise ForbiddenException("A completed booking's discount can only be changed by an admin.")
        if booking.get("status") not in MANAGER_DISCOUNT_STATUSES and role != "admin":
            raise BadRequestException("This booking can't be discounted in its current state.")
        if await self.adjustments.count_documents({"booking_id": booking_id, "kind": "discount", "ledger_event": {"$ne": True}}) >= MAX_DISCOUNT_CHANGES:
            raise BadRequestException("This booking's discount has been changed too many times — ask an admin to review it.")
        if not payload.dry_run:
            await self.throttle(actor["id"], 60)
        visit = await self.svc._visit_cars(booking) if payload.scope == "visit" else [booking]
        if not any(str(c["_id"]) == booking_id for c in visit):
            visit = [booking]
        car_ids = [str(c["_id"]) for c in visit]
        customer_id = booking["customer_id"]
        who = await self.svc.charges.actor(actor["id"], role)
        when = _now()
        reason = payload.reason

        async def _do(session):
            await self.svc._touch_customer(customer_id, session)
            fresh = []
            for cid in car_ids:
                car = await self.repo.find_by_id(cid, session=session)
                if not car:
                    raise NotFoundException("Booking not found")
                fresh.append(car)
            lead = next(c for c in fresh if str(c["_id"]) == booking_id)
            if payload.expected_version and booking_version(lead) != payload.expected_version:
                raise StaleBooking("This booking changed while you were looking at it — refresh and try again.")
            for car in fresh:
                if car.get("status") == BookingStatus.CANCELLED.value or car.get("is_deleted"):
                    raise BadRequestException("This booking was cancelled — there is nothing to discount.")
                if role != "admin" and car.get("status") not in MANAGER_DISCOUNT_STATUSES:
                    if car.get("status") == BookingStatus.COMPLETED.value:
                        raise ForbiddenException("A completed booking's discount can only be changed by an admin.")
                    raise BadRequestException("This booking can't be discounted in its current state.")
            target, shares = self._targets(fresh, payload)
            if all(abs(r2(c.get("manager_discount")) - s) < EPSILON for c, s in zip(fresh, shares)):
                # Already exactly this: a retry, a double click — nothing to do.
                return None, self._result(payload, fresh, fresh, [], target, changed=False, who=who), []
            rows: list[dict] = []
            money_results: list[dict] = []
            after_docs: list[dict] = []
            for index, (car, share) in enumerate(zip(fresh, shares)):
                old_md = r2(car.get("manager_discount"))
                delta = r2(share - old_md)
                if abs(delta) < EPSILON:
                    after_docs.append(car)
                    continue
                fields = {
                    **discount_stamp(car, float(share), by=actor["id"], when=when, reason=reason),
                    "discount_amount": max(0.0, r2(r2(car.get("discount_amount")) + delta)),
                    **money_after_discount(car, float(share)),
                    "updated_at": when,
                }
                money, done = await self._discount_car(
                    car, fields, who=who, label="Discount" if share else "Discount removed", session=session, drop=max(0.0, delta),
                    settle_extra={
                        "captain_cash_follows": payload.payback in ("auto", "captain"), "refund_cap": payback_cap(car),
                        "discount_lowered": max(0.0, -delta),
                    },
                    guard_extra={}, stale="This booking's amount just changed — refresh and try again.",
                )
                money_results.append(money)
                after_docs.append(done)
                cid = str(car["_id"])
                rows.append(await self._discount_row(
                    car, done, money, session=session, key=lead_key if (lead_key and cid == booking_id) else (
                        f"disc:{cid}:{payload.idempotency_key}:v" if payload.idempotency_key else f"disc:{cid}:r{int(car.get('money_rev') or 0)}"
                    ),
                    actor=actor, who=who, reason=reason, when=when, extra={"visit_scope": payload.scope, "refund_due": money.get("refund_due", 0.0)},
                ))
            result = self._result(payload, fresh, after_docs, money_results, target, changed=True, who=who)
            for row in rows:
                row["result"] = result if row["booking_id"] == booking_id else None
            if rows and not any(r["booking_id"] == booking_id for r in rows):
                rows[0]["result"] = result
            if payload.dry_run:
                raise _Preview(result)
            if rows:
                try:
                    await self.adjustments.insert_many(rows, session=session)
                except DuplicateKeyError:
                    raise StaleBooking("This discount was just applied — refresh and try again.") from None
            return after_docs, result, money_results

        try:
            if in_session is not None:
                after_docs, result, money_results = await _do(in_session)
            else:
                async with await self.db.client.start_session() as session:
                    after_docs, result, money_results = await session.with_transaction(_do)
        except _Preview as preview:
            return {**preview.result, "dry_run": True}
        if not result.get("changed"):
            return result
        if defer_post is not None:
            defer_post.append(lambda: self._after_discount(booking, visit, after_docs, money_results, result, actor, who, payload, when))
            return result
        await self._after_discount(booking, visit, after_docs, money_results, result, actor, who, payload, when)
        return result

    async def add_discount(
        self, booking_id: str, extra: int, reason: str | None, actor: dict, *, scope: str = "booking", in_session=None, defer_post: list | None = None,
        default_reason: str = "Discount given by staff",
    ) -> dict:
        """Take `extra` MORE whole rupees off a booking (or its whole visit) — the entry point for the screens that ask 'discount,
        if any' at the moment the job is done / booked. It is `set_discount` with the target worked out here (what the bill
        already has + `extra`) and a key derived from the request, so a retry changes nothing. Same caps, same roles, same
        money path as Give Discount; a discount never becomes money received and never credits the wallet."""
        from app.schemas.booking_adjust_schema import BookingDiscountRequest

        booking = await self._load(booking_id, actor)
        cars = await self.svc._visit_cars(booking) if scope == "visit" else [booking]
        if not any(str(c["_id"]) == booking_id for c in cars):
            cars = [booking]
        existing = int(round(sum(r2(c.get("manager_discount")) for c in cars)))
        text = (reason or "").strip() or default_reason
        if len(text) < 5:
            text = f"{default_reason}: {text}"
        key = "md:" + booking_id + ":" + hashlib.sha1(f"{extra}|{text}|{scope}".encode()).hexdigest()[:12]
        payload = BookingDiscountRequest(amount=existing + int(extra), reason=text, scope=scope, payback="none", idempotency_key=key)
        return await self.set_discount(booking_id, payload, actor, in_session=in_session, defer_post=defer_post)

    async def _discount_car(
        self, car: dict, fields: dict, *, who: dict, label: str, session, drop: float, settle_extra: dict, guard_extra: dict, stale: str,
    ) -> tuple[dict, dict]:
        """THE per-car discount write — shared by Give Discount and the captain's on-the-spot discount: settle the money
        (a discount never credits the wallet; surplus comes off the captain's cash or becomes a refund due), write the
        car guarded on the exact money it read (a second tap / device can't double-apply), then the consequences that
        must ride the same transaction — the captain's wallet when his cash changed, and the commission/franchise base."""
        money = await self.money.settle_after_discount(
            car, {**car, **fields}, actor=who, reason=label, session=session, discount_drop=drop, **settle_extra,
        )
        fields.update(money["fields"])
        guard = {
            "total_amount": car.get("total_amount"), "manager_discount": car.get("manager_discount"),
            "money_rev": car.get("money_rev"), "status": car.get("status"), "amount_paid": car.get("amount_paid"),
            "wallet_applied": car.get("wallet_applied"), "is_deleted": {"$ne": True}, **guard_extra,
        }
        done = await self.repo.collection.find_one_and_update(
            {"_id": car["_id"], **guard}, {"$set": fields}, session=session, return_document=ReturnDocument.AFTER,
        )
        if done is None:
            raise StaleBooking(stale)
        cid = str(car["_id"])
        if money.get("captain_cash_shift") or money.get("handed_in_cut"):
            # The captain holds less cash now: his wallet owes the platform that much less (and a hand-in that already
            # happened came down with its receipt, posted in the same transaction — so the balance nets out).
            await self.money.settle_captain_wallet([cid], session=session)
        # A discount after the job is done changes its commission / franchise base.
        await after_booking_money_change(self.db, cid, session=session)
        return money, done

    async def _discount_row(self, car: dict, done: dict, money: dict, *, session, key: str, actor: dict, who: dict, reason: str | None, when: datetime, extra: dict) -> dict:
        """The history row of one car's discount (inserted by the caller with the others of the visit)."""
        cid = str(car["_id"])
        seq = await self.adjustments.count_documents({"booking_id": cid}, session=session) + 1
        return {
            "booking_id": cid, "booking_number": car.get("booking_number"), "customer_id": car.get("customer_id"),
            "service_center_id": car.get("service_center_id"), "kind": "discount", "seq": seq, "key": key,
            "actor_id": actor["id"], "actor_role": actor["role"], "actor_name": who.get("name"), "reason": reason,
            "before": money_snapshot(car), "after": money_snapshot(done), "wallet_credit": 0.0, "created_at": when, **extra,
        }

    def _result(self, payload, before: list[dict], after: list[dict], money_results: list[dict], target: int, *, changed: bool, who: dict) -> dict:
        cars = []
        by_after = {str(c["_id"]): c for c in after}
        refunds = {r["booking_id"]: r.get("refund_due") or 0.0 for r in money_results}
        surplus = {r["booking_id"]: r.get("surplus") or 0.0 for r in money_results}
        shifts = {r["booking_id"]: r.get("captain_cash_shift") or 0.0 for r in money_results}
        for old in before:
            cid = str(old["_id"])
            new = by_after.get(cid, old)
            cars.append({
                "booking_id": cid, "booking_number": old.get("booking_number"),
                "discount_before": r2(old.get("manager_discount")), "discount_after": r2(new.get("manager_discount")),
                "total_before": bm.total_of(old), "total_after": bm.total_of(new),
                "amount_due_before": bm.amount_due(old), "amount_due_after": bm.amount_due(new),
                "amount_paid_after": bm.amount_paid_of(new), "payment_status": bm.money_view(new)["payment_status"],
                "wallet_credit": 0.0,  # a discount never credits the wallet
                "captain_cash_shift": r2(shifts.get(cid)),
                "refund_due": r2(refunds.get(cid)),
                "not_credited": r2(max(0.0, surplus.get(cid, 0.0) - shifts.get(cid, 0.0))),
            })
        credit = 0.0
        total_due = r2(sum(c["amount_due_after"] for c in cars))
        total_after = r2(sum(c["total_after"] for c in cars))
        lead_id = str(before[0]["_id"])
        lead = next((c for c in cars if c["booking_id"] == lead_id), cars[0])
        discount_after = r2(sum(c["discount_after"] for c in cars))
        discount_before = r2(sum(c["discount_before"] for c in cars))
        if not changed:
            message = f"The discount is already ₹{discount_after:g}."
        elif discount_after <= EPSILON:
            message = f"Discount removed. New total ₹{total_after:g}, amount due ₹{total_due:g}."
        else:
            message = f"Discount set to ₹{discount_after:g}. New total ₹{total_after:g}, amount due ₹{total_due:g}."
        not_credited = r2(sum(c["not_credited"] for c in cars))
        captain_cash = r2(sum(c["captain_cash_shift"] for c in cars))
        if captain_cash > EPSILON:
            message += f" ₹{captain_cash:g} comes off the cash the captain holds."
        refund_due = r2(sum(c["refund_due"] for c in cars))
        if refund_due > EPSILON:
            message += f" ₹{refund_due:g} was already paid online — it is a refund due to the customer (not added to their wallet)."
        return {
            "booking_id": lead_id, "booking_number": lead["booking_number"], "scope": payload.scope, "changed": changed,
            "dry_run": bool(payload.dry_run), "discount_before": discount_before, "discount_after": discount_after,
            "target": float(target), "total_after": total_after, "amount_due_after": total_due, "wallet_credit": credit,
            "captain_cash_shift": captain_cash, "captain_cash_held": r2(sum(captain_cash_unreturned(c) for c in before)),
            "not_credited": not_credited, "refund_due": refund_due, "payback": payload.payback,
            "cars": cars, "message": message, "version": booking_version(by_after.get(lead_id, before[0])),
            "already_applied": False,
        }

    async def _after_discount(self, booking, visit, after_docs, money_results, result, actor, who, payload, when) -> None:
        post = self.svc._post_commit
        role = actor["role"]
        lead = next((c for c in after_docs if str(c["_id"]) == str(booking["_id"])), after_docs[0])
        await post("price-change money", lead, self.money.after_price_change(money_results, "Discount applied"))
        from app.services.audit_service import AuditService

        action = "ADMIN_GIVE_DISCOUNT" if role == "admin" else "MANAGER_GIVE_DISCOUNT"
        await post("discount audit", lead, AuditService(self.db).log_action(
            actor["id"], role, action, "bookings", str(booking["_id"]),
            {"scope": payload.scope, "reason": payload.reason, "idempotency_key": payload.idempotency_key, "payback": payload.payback,
             "before": {"manager_discount": result["discount_before"]},
             "after": {"manager_discount": result["discount_after"], "total": result["total_after"],
                       "amount_due": result["amount_due_after"]},
             "wallet_credit": 0.0, "refund_due": result.get("refund_due", 0.0), "cars": result["cars"]},
            service_center_id=booking.get("service_center_id"),
        ))
        if result.get("refund_due", 0) > EPSILON:
            await post("refund due notice", lead, self._tell_refund_due(booking, result["booking_number"], result["refund_due"]))
        for car in result["cars"]:
            note = (
                f"{who.get('name') or role.title()} {'removed the discount' if car['discount_after'] <= EPSILON else 'set the discount to ₹%g' % car['discount_after']}"
                f" — {payload.reason}"
            ) + (
                f" · ₹{car['captain_cash_shift']:g} off the captain's cash" if car["captain_cash_shift"] > EPSILON else ""
            ) + (
                f" · ₹{car['refund_due']:g} refund due to the customer (paid online) — not added to the wallet" if car["refund_due"] > EPSILON else ""
            )
            changes = [
                {"booking_id": car["booking_id"], "booking_number": car["booking_number"], "field": "discount", "from": car["discount_before"], "to": car["discount_after"]},
                {"booking_id": car["booking_id"], "booking_number": car["booking_number"], "field": "total", "from": car["total_before"], "to": car["total_after"]},
            ]
            doc = next((c for c in after_docs if str(c["_id"]) == car["booking_id"]), lead)
            if abs(car["discount_after"] - car["discount_before"]) > EPSILON:
                await post("history row", doc, self.svc._record_history(
                    car["booking_id"], BookingStatus(doc["status"]), actor["id"], note, changes=changes,
                ))
        await post("discount notices", lead, self._tell(booking, lead, result, role, who, payload, when))
        for doc in after_docs:
            await self.svc._broadcast_booking_changed(doc)

    async def _tell_refund_due(self, booking: dict, number: str, amount: float) -> None:
        """Every admin is told, in the app only: money the customer paid online above the discounted bill is a refund
        for staff to settle by hand — it is never put in the customer's wallet."""
        admins = await self.db.users.find(
            {"role": "admin", "is_deleted": {"$ne": True}, "is_active": {"$ne": False}}, {"_id": 1},
        ).to_list(length=20)
        for admin in admins:
            await self.svc.notifications.notify(
                str(admin["_id"]), f"Refund Due — {number}", f"Refund ₹{amount:g} Due To The Customer (Paid Online) on {number}. It was not added to their wallet.",
                NotificationType.BOOKING, str(booking["_id"]), send_whatsapp=False, background=True,
            )

    async def _tell(self, booking: dict, lead: dict, result: dict, role: str, who: dict, payload, when) -> None:
        customer_id = booking["customer_id"]
        number = result["booking_number"]
        due = result["amount_due_after"]
        discount = result["discount_after"]
        raised = discount > result["discount_before"] + EPSILON
        if discount <= EPSILON:
            line = f"The Discount On Your Booking {number} Was Removed. New Amount Due: ₹{due:g}"
        elif raised:
            line = f"A Discount Of ₹{discount:g} Was Applied To Your Booking {number}. New Amount Due: ₹{due:g}"
        else:
            line = f"Your Booking {number} Discount Is Now ₹{discount:g}. New Amount Due: ₹{due:g}"
        recent = await self.adjustments.find_one({
            "booking_id": result["booking_id"], "kind": "discount", "ledger_event": {"$ne": True},
            "notified_at": {"$gte": _now() - timedelta(seconds=WHATSAPP_COOLDOWN_SECONDS)},
        })
        if recent is None:
            await self.adjustments.update_many(
                {"booking_id": result["booking_id"], "kind": "discount", "created_at": when, "ledger_event": {"$ne": True}}, {"$set": {"notified_at": _now()}},
            )
        await self.svc.notifications.notify(
            customer_id, "Discount Applied" if discount > EPSILON else "Discount Removed", line, NotificationType.BOOKING,
            result["booking_id"], send_whatsapp=recent is None, background=True,
        )
        if role == "admin":
            center = await self.svc.center_repo.find_by_id(booking["service_center_id"])
            for manager_id in await self.svc._manager_recipients(booking.get("service_center_id"), (center or {}).get("manager_id")):
                await self.svc.notifications.notify(
                    manager_id, f"Admin Changed A Discount — {number}",
                    f"{who.get('name') or 'An admin'} set the discount on {number} to ₹{discount:g}. Amount due ₹{due:g}.",
                    NotificationType.BOOKING, result["booking_id"], send_whatsapp=False, background=True,
                )

    # ------------------------------------------------------------------
    # The captain's on-the-spot discount (founder 2026-12-20)
    # ------------------------------------------------------------------

    async def _captain_visit(self, booking_id: str, captain_id: str) -> tuple[dict, list[dict]]:
        """The captain's own booking (404 for anyone else's) and every live car on its visit."""
        booking = await self.repo.find_by_id(booking_id) if ObjectId.is_valid(str(booking_id or "")) else None
        if not booking or booking.get("captain_id") != captain_id:
            raise NotFoundException("Booking not found")
        await self.svc._ensure_captain_job(booking, captain_id)
        if booking.get("status") == BookingStatus.CANCELLED.value:
            raise BadRequestException("This booking was cancelled — there is nothing to discount.")
        return booking, await self.svc._visit_cars(booking)

    @staticmethod
    def _captain_discount_block(cars: list[dict], limit: int) -> str | None:
        """Why the captain can't give a discount on this visit right now (None = he can)."""
        if limit <= 0:
            return "On-the-spot discounts are switched off."
        if any(c.get("status") != BookingStatus.COMPLETED.value for c in cars):
            return "Finish the service first — a discount is given at the final payment."
        unpaid = [c for c in cars if bm.owes(c)]
        if not unpaid:
            return "Nothing is due on this visit."
        if any(c.get("prepaid_only") and bm.amount_paid_of(c) + bm.wallet_applied_of(c) <= 0 for c in unpaid):
            return "This booking is prepaid — no discount at the door."
        if any(c.get("cash_blocked") for c in unpaid):
            return "This booking has a service with no cash on service — no discount at the door."
        due = r2(sum(bm.amount_due(c) for c in unpaid))
        given = r2(sum(r2(c.get("captain_discount")) for c in cars))
        if given + 1 > limit + EPSILON:
            return "You have already given the most you can on this visit."
        if due < 2 - EPSILON:
            return "There is too little left to discount."
        return None

    async def captain_discount_state(self, cars: list[dict]) -> dict:
        """What the captain's final payment screen needs to show (or hide) the Add Discount block."""
        limit = await PricingService(self.db).captain_onspot_discount_limit()
        given = r2(sum(r2(c.get("captain_discount")) for c in cars))
        unpaid = [c for c in cars if bm.owes(c)]
        due = r2(sum(bm.amount_due(c) for c in unpaid))
        block = self._captain_discount_block(cars, limit)
        remaining = max(0, int(min(limit - given, due - 1) + 1e-9)) if block is None else 0
        return {"enabled": limit > 0, "can_give": block is None and remaining >= 1, "limit": limit, "given": given, "remaining": remaining,
                "reason": block, "amount_due": due}

    async def captain_discount(self, booking_id: str, payload, captain: dict) -> dict:
        """`captain`: {"id", "role": "captain", "center"}. A discount of whole rupees taken off what the customer still
        owes for the visit, at the final payment step, capped by `captain_onspot_discount_limit` per visit in total.
        It rides the SAME money path as a manager's discount — total / discount / due all move together, the platform
        bears it (the captain's per-job earning is not touched), the Discounts Given report counts it under the
        captain — and is idempotent on `idempotency_key`, guarded on the exact money it read (a second tap or a second
        device can't push the visit over its cap)."""
        captain_id = captain["id"]
        key = f"cdisc:{booking_id}:{payload.idempotency_key}"
        done = await self.adjustments.find_one({"key": key, "actor_id": captain_id})
        if done is not None:
            return {**(done.get("result") or {}), "already_applied": True}
        limit = await PricingService(self.db).captain_onspot_discount_limit()
        booking, visit = await self._captain_visit(booking_id, captain_id)
        block = self._captain_discount_block(visit, limit)
        if block:
            raise BadRequestException(block)
        if not payload.dry_run:
            await self.throttle(captain_id, 30)
        car_ids = [str(c["_id"]) for c in visit]
        customer_id = booking["customer_id"]
        who = await self.svc.charges.actor(captain_id, "captain")
        when = _now()
        amount = int(payload.amount)

        async def _do(session):
            await self.svc._touch_customer(customer_id, session)
            fresh = []
            for cid in car_ids:
                car = await self.repo.find_by_id(cid, session=session)
                if not car:
                    raise NotFoundException("Booking not found")
                fresh.append(car)
            if any(c.get("captain_id") != captain_id for c in fresh if bm.owes(c)):
                raise NotFoundException("Booking not found")
            reason = self._captain_discount_block(fresh, limit)
            if reason:
                raise StaleBooking(reason)
            unpaid = [c for c in fresh if bm.owes(c)]
            given = r2(sum(r2(c.get("captain_discount")) for c in fresh))
            due = r2(sum(bm.amount_due(c) for c in unpaid))
            if amount > limit - given + EPSILON:
                left = max(0, int(limit - given + 1e-9))
                raise BadRequestException(
                    f"You can give ₹{left} more on this visit (the most is ₹{limit})." if left else "You have already given the most you can on this visit."
                )
            if amount > due - 1 + EPSILON:
                raise BadRequestException(f"The discount can't be more than ₹{max(0, int(due - 1 + 1e-9))} — the customer still pays something.")
            caps = [float(max(0, int(bm.amount_due(c) - 1 + 1e-9))) for c in unpaid]
            if sum(caps) < amount:
                raise BadRequestException("That discount is too large for this bill.")
            shares = split_whole_rupees(amount, [float(bm.amount_due(c)) for c in unpaid], caps=caps)
            rows: list[dict] = []
            money_results: list[dict] = []
            after_docs: list[dict] = []
            for car, share in zip(unpaid, shares):
                if not share:
                    continue
                new_md = r2(r2(car.get("manager_discount")) + share)
                fields = {
                    "manager_discount": new_md,
                    "manager_discount_at": car.get("manager_discount_at") or when,
                    "discount_amount": r2(r2(car.get("discount_amount")) + share),
                    **money_after_discount(car, new_md),
                    "captain_discount": r2(r2(car.get("captain_discount")) + share),
                    "captain_discount_by": captain_id,
                    "captain_discount_at": when,
                    "updated_at": when,
                }
                money, updated = await self._discount_car(
                    car, fields, who=who, label="On-the-spot discount", session=session, drop=share, settle_extra={},
                    guard_extra={"captain_discount": car.get("captain_discount"), "captain_id": captain_id},
                    stale="This bill just changed — check the new amount and try again.",
                )
                money_results.append(money)
                after_docs.append(updated)
                cid = str(car["_id"])
                rows.append(await self._discount_row(
                    car, updated, money, session=session, key=key if cid == booking_id else f"{key}:{cid}",
                    actor=captain, who=who, reason="On-the-spot discount by the captain", when=when,
                    extra={"source": "captain_onspot", "visit_scope": "visit"},
                ))
            if not rows:
                raise BadRequestException("That discount is too small to share across this visit.")
            changed_ids = {str(d["_id"]) for d in after_docs}
            new_due = r2(sum(bm.amount_due(d) for d in after_docs) + sum(bm.amount_due(c) for c in unpaid if str(c["_id"]) not in changed_ids))
            new_given = r2(given + amount)
            result = {
                "booking_id": booking_id, "booking_number": booking.get("booking_number"), "amount": float(amount), "dry_run": bool(payload.dry_run),
                "amount_due_before": due, "amount_due_after": new_due, "limit": limit, "given": new_given,
                "remaining": max(0, int(min(limit - new_given, new_due - 1) + 1e-9)), "already_applied": False,
                "idempotency_key": payload.idempotency_key,
                "message": f"₹{amount} discount given. The customer pays ₹{new_due:g}.",
            }
            if payload.dry_run:
                raise _Preview(result)
            lead_row = next((r for r in rows if r["booking_id"] == booking_id), rows[0])
            lead_row["result"] = result
            try:
                await self.adjustments.insert_many(rows, session=session)
            except DuplicateKeyError:
                raise StaleBooking("This discount was just applied — refresh and check the amount.") from None
            return after_docs, result, money_results

        try:
            async with await self.db.client.start_session() as session:
                after_docs, result, money_results = await session.with_transaction(_do)
        except _Preview as preview:
            return {**preview.result, "dry_run": True}
        await self._after_captain_discount(booking, after_docs, money_results, result, captain, who)
        return result

    async def _after_captain_discount(self, booking: dict, after_docs: list[dict], money_results: list[dict], result: dict, captain: dict, who: dict) -> None:
        post = self.svc._post_commit
        lead = next((c for c in after_docs if str(c["_id"]) == str(booking["_id"])), after_docs[0])
        await post("price-change money", lead, self.money.after_price_change(money_results, "On-the-spot discount"))
        from app.services.audit_service import AuditService

        await post("discount audit", lead, AuditService(self.db).log_action(
            captain["id"], "captain", "CAPTAIN_GIVE_DISCOUNT", "bookings", str(booking["_id"]),
            {"amount": result["amount"], "amount_due_before": result["amount_due_before"], "amount_due_after": result["amount_due_after"],
             "limit": result["limit"], "given": result["given"], "idempotency_key": result.get("idempotency_key")},
            service_center_id=booking.get("service_center_id"),
        ))
        name = who.get("name") or "The captain"
        number = result["booking_number"]
        for doc in after_docs:
            await post("history row", doc, self.svc._record_history(
                str(doc["_id"]), BookingStatus(doc["status"]), captain["id"],
                f"{name} gave an on-the-spot discount of ₹{r2(doc.get('captain_discount')):g} at the final payment",
                changes=[{"booking_id": str(doc["_id"]), "booking_number": doc.get("booking_number"), "field": "total", "from": None, "to": bm.total_of(doc)}],
            ))
        # The customer reads it in the app (they were standing there — no WhatsApp); the center's managers are told.
        await post("discount notices", lead, self.svc.notifications.notify(
            booking["customer_id"], "Discount Applied", f"A Discount Of ₹{result['amount']:g} Was Applied To Your Booking {number}. Amount Due: ₹{result['amount_due_after']:g}",
            NotificationType.BOOKING, str(booking["_id"]), send_whatsapp=False, background=True,
        ))
        center = await self.svc.center_repo.find_by_id(booking["service_center_id"])
        for manager_id in await self.svc._manager_recipients(booking.get("service_center_id"), (center or {}).get("manager_id")):
            await post("manager discount notice", lead, self.svc.notifications.notify(
                manager_id, f"Captain Discount — {number}",
                f"{name} gave a ₹{result['amount']:g} discount at the door on {number}. The customer pays ₹{result['amount_due_after']:g}.",
                NotificationType.BOOKING, str(booking["_id"]), send_whatsapp=False, background=True,
            ))
        for doc in after_docs:
            await self.svc._broadcast_booking_changed(doc)

    # ------------------------------------------------------------------
    # Refund due (money the customer paid above a discounted bill)
    # ------------------------------------------------------------------

    async def resolve_refund_due(self, booking_id: str, note: str, actor: dict, action: str = "manual") -> dict:
        """Admin: decide what happens to the refund due on this booking (money the customer paid above the bill — a
        discount, a price cut, an overpayment, a cancelled paid booking). Founder 2026-12-21: the system NEVER puts it on
        the customer's wallet by itself, so the admin picks:
          "wallet"  Add To Customer Wallet — ONE keyed `admin_credit` on the customer's wallet, in the same transaction;
          "manual"  Refund Manually — it was paid back by hand (UPI / bank / cash); nothing is credited;
          "none"    No Refund Needed — the customer is owed nothing more; nothing is credited.
        Clears `refund_due_amount` (guarded on its value, so a second click is a no-op), writes a history row, the action
        on the booking and an audit entry naming the admin. Idempotent: nothing due = nothing changes."""
        if actor.get("role") != "admin":
            raise ForbiddenException("You do not have permission to perform this action")
        if action not in ("manual", "wallet", "none"):
            raise BadRequestException("Pick what to do with the refund: add to wallet, refund manually or no refund needed.")
        booking = await self._load(booking_id, actor)
        due = r2(booking.get("refund_due_amount"))
        if due <= EPSILON:
            return {"booking_id": booking_id, "booking_number": booking.get("booking_number"), "refund_due_amount": 0.0, "changed": False}
        if action == "wallet" and not booking.get("customer_id"):
            raise BadRequestException("This booking has no customer account to add the money to.")
        when = _now()
        held = r2(min(r2(booking.get("refund_due_held")), due))  # the part of the due still inside by-method money (check D1)
        from app.services.customer_wallet_service import CustomerWalletService, in_transaction

        wallet = CustomerWalletService(self.db)

        async def _do(s):
            done = await self.repo.collection.find_one_and_update(
                {"_id": booking["_id"], "refund_due_amount": booking.get("refund_due_amount")},
                {"$set": {"refund_due_amount": 0.0, "refund_due_note": note, "refund_due_action": action, "refund_due_settled_at": when,
                          "refund_due_settled_by": actor["id"], "refund_due_held": 0.0, "updated_at": when},
                 "$inc": {"refund_due_held_resolved": held}},
                return_document=ReturnDocument.AFTER, session=s,
            )
            if done is None:
                raise StaleBooking("This booking changed — refresh and try again.")
            from app.services import money_events

            await money_events.record_change(self.db, s, booking, done, "refund_due_resolve", actor=actor, detail={"action": action})
            # The same debt may also sit in the payment attention queue (a prepaid booking that was cancelled): decided once.
            await self.db.payment_orders.update_many(
                {"kind": "refund_due", "status": "paid_attention", "resolved_at": None, "refund_status": {"$ne": "refunded"},
                 "$or": [{"booking_id": booking_id}, {"booking_ids": booking_id}]},
                {"$set": {"resolved_at": when, "resolved_by": actor["id"], "resolution_note": note,
                          "resolution": {"wallet": "wallet", "manual": "refunded", "none": "other"}[action],
                          **({"credited_to_wallet": True} if action == "wallet" else {})}},
                session=s,
            )
            entry = None
            if action == "manual":
                # The money really left the business: the books show it (history event + a Finance record that nets Money Received).
                from app.services import refund_money

                await refund_money.record(
                    self.db, s, entity_id=booking_id, due_paise=int(round(due * 100)), held_paise=int(round(held * 100)),
                    center_id=done.get("service_center_id"), actor={**actor, "name": actor.get("name")}, note=note,
                    key=f"refunddue-manual:{booking_id}:{int(when.timestamp() * 1000)}", booking_number=done.get("booking_number"),
                    customer_id=done.get("customer_id"),
                )
            if action == "wallet":
                entry = await wallet.admin_credit(
                    done["customer_id"], due, reason=note, actor=actor, key=f"refunddue:{booking_id}:{int(when.timestamp() * 1000)}",
                    booking_id=booking_id, booking_number=done.get("booking_number"), session=s,
                    meta={"source": "refund_due", "refund_due_at": str(booking.get("refund_due_at") or "")},
                )
            return done, entry

        done, entry = await in_transaction(self.db, _do)
        who = await self.svc.charges.actor(actor["id"], actor["role"])
        name = who.get("name") or "An admin"
        said = {
            "wallet": f"{name} added the ₹{due:g} refund due to the customer's wallet — {note}",
            "manual": f"{name} settled the ₹{due:g} refund due to the customer by hand — {note} (not added to the wallet)",
            "none": f"{name} decided no refund is needed for the ₹{due:g} due — {note} (not added to the wallet)",
        }[action]
        post = self.svc._post_commit
        await post("history row", done, self.svc._record_history(booking_id, BookingStatus(done["status"]), actor["id"], said))
        from app.services.audit_service import AuditService

        await post("refund due audit", done, AuditService(self.db).log_action(
            actor["id"], "admin", "SETTLE_REFUND_DUE", "bookings", booking_id, {"amount": due, "note": note, "action": action},
            service_center_id=done.get("service_center_id"),
        ))
        if entry and entry.get("created"):
            await post("wallet notice", done, wallet.announce(done["customer_id"], entry, reason="Refund added to your wallet"))
        await self.svc._broadcast_booking_changed(done)
        return {"booking_id": booking_id, "booking_number": done.get("booking_number"), "refund_due_amount": 0.0, "settled": due,
                "action": action, "changed": True, "wallet": {"balance": entry.get("balance")} if entry else None}

    # ------------------------------------------------------------------
    # History
    # ------------------------------------------------------------------

    async def list_adjustments(self, booking_id: str, actor: dict, limit: int = 100) -> list[dict]:
        booking = await self._load(booking_id, actor)
        rows = await self.adjustments.find({"booking_id": str(booking["_id"]), "ledger_event": {"$ne": True}}).sort([("created_at", -1), ("_id", -1)]).limit(limit).to_list(length=limit)
        return [self.adjustment_view(r) for r in rows]

    @staticmethod
    def adjustment_view(row: dict) -> dict:
        doc = serialize_doc(dict(row))
        for hidden in ("result", "key", "notified_at"):
            doc.pop(hidden, None)
        return doc
