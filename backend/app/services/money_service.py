"""
Booking money (spec docs/FEATURE_PLAN_WALLET_EDITS_PLANS_2026-10-07.md
§1.2, §1.5, §2 MONEY): every movement of a booking's money against the
customer wallet and the captain wallet goes through here.

  apply_wallet_at_create  inside the create transaction — a negative balance
                          rides on the first paying car (wallet_due_carried,
                          reserved on the wallet), a positive one is spent
                          (wallet_applied, debited now, guarded on balance).
  apply_payment           the ONE way money received (online order, payment
                          link, captain QR, cash) lands on bookings: split
                          over the cars' amount_due, idempotent on its key,
                          one transaction; anything beyond what is due is a
                          REFUND DUE on the booking (never auto-credited).
  on_booking_cancelled    inside the cancel transaction — the wallet balance
                          the booking spent goes back to the wallet; what the
                          customer paid is a refund due (the charge kept
                          from it first; a debit when it is bigger).
  on_price_change         inside an edit / add-on transaction — recompute
                          due and status; an overpaid booking returns its
                          spent wallet balance and books the rest as a refund
                          due; returns the fields to write.
  NO AUTOMATIC WALLET CREDIT (founder 2026-12-21): only an admin's explicit
  "Add To Customer Wallet" puts paid money on a wallet.
  settle_captain_wallet   posts only the delta between what a booking should
                          leave on its captain's wallet (earning once done −
                          cash he holds) and what was already posted.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from bson import ObjectId
from pymongo import ReturnDocument

from app.core.exceptions import BadRequestException
from app.models.enums import CustomerWalletEntryKind as Kind
from app.services import booking_money as bm
from app.services import money_events
from app.services.booking_money import EPSILON, r2
from app.services.customer_wallet_service import CustomerWalletService, in_transaction

logger = logging.getLogger(__name__)

CASH = bm.CASH
ONLINE = bm.ONLINE


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _oid(value) -> ObjectId | None:
    value = str(value or "")
    return ObjectId(value) if ObjectId.is_valid(value) else None


# Re-exported: the one definition lives in booking_money (many callers import it from here).
received_by_method = bm.received_by_method


def captain_cash_shift(booking: dict, over: float) -> float:
    """How much of `over` (money the customer paid above the new, lower bill) comes off the cash the booking's captain
    still holds — never more than he holds unreturned (cash the manager already took stays taken), never more than the
    cash received for the booking, and nothing for a booking no captain is wallet-answerable for (a manager's own job)."""
    booking = booking or {}
    if bm.captain_wallet_exempt(booking):
        return 0.0
    held = bm.captain_cash_held(booking)
    unreturned = r2(held - min(held, r2(booking.get("captain_cash_returned"))))
    if unreturned <= EPSILON:
        return 0.0
    cash_in, _online = received_by_method(booking)
    if booking.get("paid_cash") is None and booking.get("paid_online") is None:
        cash_in = held  # an older booking: the cash the captain holds IS the cash it received
    return r2(max(0.0, min(over, unreturned, cash_in)))


# Every intent that may start a money transaction (a new writer adds its name here — a test pins the list).
INTENTS = frozenset({
    "apply_payment", "cancel", "price_change", "settle_captain_wallet", "record_tip", "logged_discount", "logged_job", "restore",
})
# The ones that change what Finance / Analytics show.
REVENUE_INTENTS = frozenset({"apply_payment", "cancel", "price_change", "record_tip", "logged_discount", "logged_job", "restore"})


class MoneyService:
    def __init__(self, db):
        self.db = db
        self.bookings = db.bookings
        self.wallet = CustomerWalletService(db)

    # ------------------------------------------------------------------
    # The one commit (docs/MONEY_SINGLE_SOURCE.md S1.2, §6.2)
    # ------------------------------------------------------------------

    async def commit(
        self, intent: str, body, *, session=None, settle_booking_ids=None, payroll_booking_ids=None, post=None,
        touch=None, actor: dict | None = None,
    ):
        """Run one money INTENT as ONE ACID transaction: `body(session)` (the intent's reads, guarded writes, wallet
        postings), then — still inside the same transaction — the obligations the intent names:
          settle_booking_ids   the captain wallet follows (`settle_captain_wallet`)
          payroll_booking_ids  commission / franchise share are re-evaluated (`after_booking_money_change`)
        (each a list, or a callable of the body's result returning one; both default to none, so an intent that never had
        them behaves exactly as before). After the commit — only when this call opened the transaction, never inside a
        caller's — `post(result)` runs (broadcast, announcements: soft side effects, they may fail without undoing money)
        and the Finance roll-up cache is dropped for an intent that moves revenue, so the next screen read is fresh.
        No other code starts a money transaction; every writer passes through here."""
        if intent not in INTENTS:
            raise ValueError(f"Unknown money intent {intent!r}")

        async def _do(s):
            # The event log (Stage 2, docs/MONEY_SINGLE_SOURCE.md §6): while its admin switch is on, remember how the touched
            # bookings looked BEFORE the body wrote, and write the ledger events of the change in THIS transaction.
            on = await money_events.enabled(self.db)
            scope, token = money_events.open_scope(on)
            try:
                ids_touched = (touch(s) if callable(touch) else touch) if touch else None
                if on and ids_touched:
                    await money_events.capture(self.db, s, scope, ids_touched)
                result = await body(s)
                ids = settle_booking_ids(result) if callable(settle_booking_ids) else settle_booking_ids
                if ids:
                    await self.settle_captain_wallet([str(i) for i in ids], session=s)
                ids = payroll_booking_ids(result) if callable(payroll_booking_ids) else payroll_booking_ids
                if ids:
                    from app.services.payroll_hooks import after_bookings_money_change

                    await after_bookings_money_change(self.db, [str(i) for i in ids], session=s)
                if on and ids_touched:
                    corr = uuid.uuid4().hex
                    for bid in ids_touched:
                        await money_events.sync_after(self.db, s, bid, intent, actor=actor, corr=corr)
                return result
            finally:
                money_events.close_scope(token)

        result = await in_transaction(self.db, _do, session)
        if session is None:
            if intent in REVENUE_INTENTS:
                self._drop_report_cache()
            if post is not None:
                await post(result)
        return result

    @staticmethod
    def _drop_report_cache() -> None:
        try:
            from app.services import finance_service

            finance_service.clear_cache()
        except Exception:  # noqa: BLE001 — a cache is never worth failing a payment for
            logger.debug("Could not drop the Finance cache", exc_info=True)

    # ------------------------------------------------------------------
    # Create
    # ------------------------------------------------------------------

    async def apply_wallet_at_create(self, customer_id: str, draft_cars: list[dict], session, *, actor: dict | None = None) -> list[dict]:
        """Inside BOOKING's create transaction (`session`), on the booking
        docs about to be inserted (each with its `_id`). Returns the same
        docs with money fields set:
          - every car: wallet_applied, amount_paid (0), wallet_due_carried,
            amount_due;
          - balance < 0: the debt not already riding on another unpaid
            booking is added to the first car with something to pay (else
            the first car) — total_amount and platform_earning grow by it,
            `wallet_due_carried` records it, and it is reserved on the wallet
            (released if this booking is cancelled before it is paid;
            cleared — a credit — when it is paid);
          - balance > 0: spent on the cars in order (`wallet_applied`,
            debited now, guarded on the balance) — a car it covers fully is
            payment_status "paid".
        The caller recomputes awaiting/pending from the returned
        total_amount / amount_due (a carried debt makes a ₹0 plan car payable)."""
        cars = list(draft_cars or [])
        for car in cars:
            if car.get("_id") is None:
                raise BadRequestException("Internal error: a booking needs its id before the wallet is applied.")
            car.setdefault("wallet_applied", 0.0)
            car.setdefault("amount_paid", 0.0)
            car.setdefault("wallet_due_carried", 0.0)
        if not customer_id or not cars:
            return cars
        summary = await self.wallet.summary(customer_id, session=session)
        actor = actor or {}
        touched: set[int] = set()
        if summary["previous_balance_due"] > EPSILON:
            carry = summary["previous_balance_due"]
            index = next((i for i, c in enumerate(cars) if bm.total_of(c) > 0), 0)
            car = cars[index]
            car["wallet_due_carried"] = r2(float(car.get("wallet_due_carried") or 0) + carry)
            car["total_amount"] = r2(bm.total_of(car) + carry)
            car["platform_earning"] = r2(float(car.get("platform_earning") or 0) + carry)
            await self.wallet.reserve_carry(customer_id, carry, session)
            touched.add(index)
        elif summary["credit_available"] > EPSILON:
            available = summary["credit_available"]
            for index, car in enumerate(cars):
                due = max(0.0, r2(bm.total_of(car) - bm.wallet_applied_of(car) - float(car.get("amount_paid") or 0)))
                use = r2(min(available, due))
                if use <= EPSILON:
                    continue
                await self.wallet.post(
                    customer_id, -use, Kind.BOOKING_PAYMENT.value, key=f"apply:{car['_id']}",
                    booking_id=str(car["_id"]), booking_number=car.get("booking_number"),
                    actor_id=actor.get("id"), actor_role=actor.get("role"), require_balance=True, session=session,
                    note=f"Used for {car.get('booking_number') or 'a booking'}",
                )
                car["wallet_applied"] = r2(bm.wallet_applied_of(car) + use)
                available = r2(available - use)
                touched.add(index)
                if available <= EPSILON:
                    break
        for index, car in enumerate(cars):
            car["amount_due"] = max(0.0, r2(bm.total_of(car) - bm.wallet_applied_of(car) - float(car.get("amount_paid") or 0)))
            if index in touched:
                car["payment_status"] = bm.status_for(bm.total_of(car), bm.wallet_applied_of(car), car.get("amount_paid"))
        return cars

    async def quote_lines(self, customer_id: str | None) -> dict:
        """For the quote (BOOKING): {"previous_balance_due", "wallet_credit"}."""
        if not customer_id:
            return {"previous_balance_due": 0.0, "wallet_credit": 0.0, "balance": 0.0}
        s = await self.wallet.summary(customer_id)
        return {"previous_balance_due": s["previous_balance_due"], "wallet_credit": s["credit_available"], "balance": s["balance"]}

    # ------------------------------------------------------------------
    # Payments
    # ------------------------------------------------------------------

    async def apply_payment(
        self,
        booking_ids: list[str],
        amount: float,
        *,
        method: str,
        key: str,
        session=None,
        actor_id: str | None = None,
        actor_role: str | None = None,
        captain_cash_by: str | None = None,
        collected_by: str | None = None,
        set_fields: dict | None = None,
        note: str | None = None,
    ) -> dict:
        """Money received (`amount` rupees, `method` online|cash) for these
        cars, split over what each still owes (visit order). One
        transaction; idempotent on `key` (a payment already on a car is a
        no-op). Cancelled / deleted / already-paid cars take nothing — what
        no car owes is a REFUND DUE on the first car (`refund_due_amount`, an admin decides) — never credited to the wallet.
        `captain_cash_by`: the captain who took this cash at the door (the
        captain wallet then owes it — see settle_captain_wallet).

        Returns {"already", "applied", "excess" (= "refund_due"), "newly_paid" (ids that are
        now fully paid), "cars" (docs after), "customer_id", "wallet_entry" (always None now)}."""
        amount = r2(amount)
        oids = [o for o in (_oid(i) for i in booking_ids) if o is not None]
        if not oids:
            raise BadRequestException("No booking to apply the payment to.")

        async def _do(s):
            cars = await self.bookings.find({"_id": {"$in": oids}}, session=s).to_list(length=50)
            if not cars:
                raise BadRequestException("Booking not found.")
            cars.sort(key=lambda c: (int(c.get("group_offset_minutes") or 0), str(c["_id"])))
            if any(key in (c.get("payment_keys") or []) for c in cars):
                return {"already": True, "applied": 0.0, "excess": 0.0, "newly_paid": [], "cars": cars,
                        "customer_id": cars[0].get("customer_id"), "wallet_entry": None}
            remaining = amount
            newly_paid: list[str] = []
            after_docs = []
            customer_id = cars[0].get("customer_id")
            now = _now()
            for car in cars:
                due = bm.amount_due(car)
                take = r2(min(due, remaining)) if remaining > EPSILON else 0.0
                remaining = r2(remaining - take)
                after_docs.append(await self._write_payment(
                    car, take, method=method, key=key, now=now, session=s, actor_id=actor_id, actor_role=actor_role,
                    captain_cash_by=captain_cash_by, collected_by=collected_by, set_fields=set_fields,
                ))
                if take > EPSILON and bm.is_paid(after_docs[-1]):
                    newly_paid.append(str(car["_id"]))
            entry = None
            if remaining > EPSILON:
                lead = cars[0]
                # Money received beyond what was due is still money received
                # by that method — and cash beyond it is still in the
                # captain's hand (his wallet owes it to the platform).
                extra: dict = {"paid_cash" if method == CASH else "paid_online": remaining}
                if method == CASH and captain_cash_by:
                    extra["captain_cash_collected"] = remaining
                # What no car owes is a REFUND DUE on the lead car (staff-only, an admin decides: wallet / by hand / none) —
                # never put on the customer's wallet automatically (founder 2026-12-21).
                await self.bookings.update_one(
                    {"_id": lead["_id"]},
                    {"$inc": {**extra, "refund_due_amount": remaining, "refund_due_held": remaining},
                     "$set": {"refund_due_at": now, "refund_due_reason": note or f"Paid ₹{amount:g} ({method}) when ₹{r2(amount - remaining):g} was due"}},
                    session=s,
                )
                after_docs[0] = await self.bookings.find_one({"_id": lead["_id"]}, session=s)
            return {"already": False, "applied": r2(amount - remaining), "excess": remaining, "refund_due": remaining,
                    "newly_paid": newly_paid, "cars": after_docs, "customer_id": customer_id, "wallet_entry": entry, "method": method,
                    "lead_number": cars[0].get("booking_number")}

        return await self.commit(
            "apply_payment", _do, session=session, post=self.after_payment, touch=[str(i) for i in booking_ids],
            actor={"id": actor_id, "role": actor_role},
        )

    async def _write_payment(
        self, car: dict, take: float, *, method: str, key: str, now, session, actor_id, actor_role,
        captain_cash_by: str | None, collected_by: str | None, set_fields: dict | None,
    ) -> dict:
        paid_before = bm.amount_paid_of(car)
        paid_after = r2(paid_before + take)
        cash, online = received_by_method(car)
        fields: dict = {
            "amount_paid": paid_after,
            # The captain-wallet bookkeeping is pinned BEFORE the cash moves
            # (legacy bookings infer it from how they settled).
            "captain_wallet_posted": bm.captain_wallet_posted(car),
            "captain_cash_collected": bm.captain_cash_held(car),
            "paid_cash": cash,
            "paid_online": online,
            "wallet_applied": bm.wallet_applied_of(car),
            "updated_at": now,
        }
        if take > EPSILON:
            if method == CASH:
                fields["paid_cash"] = r2(cash + take)
                if captain_cash_by:
                    fields["captain_cash_collected"] = r2(fields["captain_cash_collected"] + take)
                    fields["cash_collected_by"] = captain_cash_by
                    fields["cash_collected_at"] = now
                elif collected_by:
                    fields["cash_collected_by"] = collected_by
                    fields["cash_collected_at"] = now
            else:
                fields["paid_online"] = r2(online + take)
            fields["payment_method"] = method
            fields.update(set_fields or {})
        projected = {**car, **fields}
        status = bm.status_for(bm.total_of(projected), bm.wallet_applied_of(projected), paid_after)
        if car.get("payment_status") in ("refund_due", "refunded") or car.get("status") == "cancelled":
            status = car.get("payment_status")
        fields["payment_status"] = status
        fields["amount_due"] = bm.amount_due({**projected, "payment_status": status})
        # A previous negative balance carried by this booking is settled once
        # this booking's money covers it (debt first).
        carried = r2(car.get("wallet_due_carried"))
        clear = carried > EPSILON and not car.get("wallet_due_cleared") and paid_after + EPSILON >= carried
        if status == bm.PAID and r2(car.get("discount_absorbed")) > EPSILON:
            fields["discount_absorbed"] = 0.0  # the money now matches the discounted bill: nothing left to match
        if clear:
            fields["wallet_due_cleared"] = True
            fields["wallet_due_cleared_at"] = now
        update = {
            "$set": fields,
            "$push": {
                "payment_keys": key,
                "payments": {"key": key, "amount": take, "method": method, "at": now, "by": actor_id, "role": actor_role},
            },
        }
        updated = await self.bookings.find_one_and_update(
            {"_id": car["_id"], "payment_keys": {"$ne": key}}, update, session=session, return_document=ReturnDocument.AFTER,
        )
        if updated is None:
            raise BadRequestException("This payment was just applied — refresh.")
        if clear and car.get("customer_id"):
            await self.wallet.release_carry(car["customer_id"], carried, session)
            await self.wallet.post(
                car["customer_id"], carried, Kind.PREVIOUS_BALANCE_PAID.value, key=f"carry_paid:{car['_id']}",
                booking_id=str(car["_id"]), booking_number=car.get("booking_number"), session=session,
                note=f"Previous balance paid with {car.get('booking_number') or 'a booking'}",
            )
        return updated

    async def after_payment(self, result: dict, *, confirm_note: str | None = None) -> None:
        """Post-commit side effects of apply_payment: tell the customer about
        an overpayment credit; confirm cars parked waiting for payment."""
        if not result or result.get("already"):
            return
        entry = result.get("wallet_entry")
        if entry and entry.get("created"):
            await self.wallet.announce(result.get("customer_id"), entry)
        if (result.get("refund_due") or 0) > EPSILON:
            # Money received above the bill: a refund due for an admin to decide — never silent.
            try:
                from app.services.payment_service import PaymentService

                await PaymentService(self.db)._alert_admins(
                    "Refund Due", f"₹{result['refund_due']:g} was paid above the bill on {result.get('lead_number') or 'a booking'} — open it and decide.",
                )
            except Exception:  # noqa: BLE001 — the booking row carries the refund due either way
                logger.exception("Could not alert admins about a refund due on %s", result.get("lead_number"))
        # Paid / part-paid / wallet-credited: the customer's booking page and
        # lists, the captain's job and the center's queue and dashboard show
        # the new money now (cash at the door, an online payment, a link).
        if result.get("applied") or result.get("excess"):
            from app.services.booking_service import BookingService

            service = BookingService(self.db)
            for car in result.get("cars") or []:
                try:
                    await service._broadcast_booking_changed(car)
                except Exception:  # noqa: BLE001 — a missed ping never undoes a payment
                    logger.warning("Could not ping %s after its payment", car.get("_id"), exc_info=True)
        if confirm_note and result.get("newly_paid"):
            from app.services.booking_service import BookingService

            service = BookingService(self.db)
            for booking_id in result["newly_paid"]:
                try:
                    await service.confirm_awaiting_payment_booking(booking_id, confirm_note)
                except Exception:  # noqa: BLE001 — the money stands; the queue shows it
                    logger.exception("Could not confirm %s after its payment", booking_id)

    # ------------------------------------------------------------------
    # Cancellation
    # ------------------------------------------------------------------

    async def on_booking_cancelled(
        self,
        cars: list,
        *,
        charge_amount: float = 0.0,
        plan_car_ids: list[str] | None = None,
        actor: dict | None = None,
        session=None,
        charge_id: str | None = None,
        reason: str | None = None,
    ) -> dict:
        """Inside the cancel transaction (`session`), AFTER the cars were
        written cancelled (or in the same transaction anyway). `cars`: the
        cancelled bookings (docs or ids) — re-read here, in the session, so
        a payment that committed a moment before is included and one after
        sees "cancelled" (it then goes to the wallet as an overpayment).

        Money (founder 2026-12-21): the wallet credit the booking spent goes back to the wallet; what the customer PAID is a
        refund due on the booking (the charge is kept from it first; whatever it cannot cover is a debit of the wallet; an
        unpaid booking cancelled late is a debit of the charge). Nothing paid is ever credited to the wallet. A previous balance carried
        by an unpaid car goes back onto the wallet's open debt. Plan cars
        carry no charge (BOOKING passes charge_amount already decided for
        the visit); their paid extras are returned like any payment.
        Business/system cancels pass charge_amount 0. Idempotent: a car
        already settled is skipped, the ledger key covers the visit.

        Returns {"credited", "charge", "net", "balance", "wallet_line",
        "refunds": {booking_id: amount}, "entry"}."""
        actor = actor or {"id": "system", "role": "system"}
        ids = [str(c.get("_id") or c.get("id")) if isinstance(c, dict) else str(c) for c in cars or []]
        oids = [o for o in (_oid(i) for i in ids) if o is not None]
        charge = max(0.0, r2(charge_amount))

        async def _do(s):
            fresh = await self.bookings.find({"_id": {"$in": oids}}, session=s).to_list(length=50)
            fresh.sort(key=lambda c: (int(c.get("group_offset_minutes") or 0), str(c["_id"])))
            pending = [c for c in fresh if not c.get("cancel_money_settled")]
            if not pending:
                return {"credited": 0.0, "charge": 0.0, "net": 0.0, "balance": None, "wallet_line": "", "refunds": {}, "entry": None}
            customer_id = pending[0].get("customer_id")
            refunds: dict[str, float] = {}
            now = _now()
            # What the cancel gives back splits in two (founder 2026-12-21: a wallet is never credited automatically):
            #  - the customer's OWN wallet balance spent on the booking comes straight back to the wallet (a restoration), and
            #  - the money they PAID (cash / online) is a REFUND DUE on the booking (staff-only; an admin decides: add to
            #    wallet / refunded by hand / none) — the cancellation charge is kept from it first.
            charge_left = charge
            wallet_total = 0.0
            due_total = 0.0
            paid_total = 0.0
            for car in pending:
                back = bm.refundable(car)
                wallet_part = r2(min(bm.wallet_applied_of(car), back))
                paid_part = r2(back - wallet_part)
                kept = r2(min(charge_left, paid_part))
                charge_left = r2(charge_left - kept)
                due = r2(paid_part - kept)
                refunds[str(car["_id"])] = due
                wallet_total = r2(wallet_total + wallet_part)
                due_total = r2(due_total + due)
                paid_total = r2(paid_total + paid_part)
                carried = r2(car.get("wallet_due_carried"))
                if carried > EPSILON and not car.get("wallet_due_cleared") and customer_id:
                    await self.wallet.release_carry(customer_id, carried, s)
                fields: dict = {"cancel_money_settled": True, "cancel_money_settled_at": now, "amount_due": 0.0, "updated_at": now}
                if due > EPSILON:
                    fields.update({
                        "payment_status": bm.REFUND_DUE, "refund_due_at": now, "refund_due_reason": "booking cancelled after it was paid",
                        "refund_due_amount": r2(r2(car.get("refund_due_amount")) + due),
                    })
                    if wallet_part > EPSILON:
                        fields.update({"refunded_to": "wallet", "refunded_amount": wallet_part, "refunded_at": now})
                elif back > EPSILON:
                    fields.update({
                        "payment_status": bm.REFUNDED, "refunded_to": "wallet" if wallet_part > EPSILON else "cancellation_charge",
                        "refunded_amount": wallet_part, "refunded_at": now,
                    })
                await self.bookings.update_one({"_id": car["_id"], "cancel_money_settled": {"$ne": True}}, {"$set": fields}, session=s)
            credited = r2(wallet_total + due_total + max(0.0, charge - charge_left))
            # The wallet moves only by its own money back, less any charge the paid money could not cover.
            net = r2(wallet_total - charge_left)
            entry = None
            cancel_key = "cancel:" + ",".join(sorted(str(c["_id"]) for c in pending))
            if customer_id and abs(net) > EPSILON:
                numbers = " + ".join(str(c.get("booking_number") or "") for c in pending)
                parts = []
                if wallet_total > EPSILON:
                    parts.append(f"₹{wallet_total:g} of your wallet balance returned")
                if charge_left > EPSILON:
                    parts.append(f"₹{charge_left:g} cancellation charge")
                entry = await self.wallet.post(
                    customer_id, net, Kind.BOOKING_PAYMENT.value if net > 0 else Kind.CANCELLATION_CHARGE.value,
                    key=cancel_key, booking_id=str(pending[0]["_id"]), booking_number=numbers,
                    actor_id=actor.get("id"), actor_role=actor.get("role"), actor_name=actor.get("name"), session=s,
                    note=f"{numbers} cancelled — " + ", ".join(parts) + (f" ({reason})" if reason else ""),
                    meta={"charge": charge, "charge_from_wallet": charge_left, "wallet_returned": wallet_total, "refund_due": due_total,
                          "charge_id": charge_id, "plan_car_ids": plan_car_ids or []},
                )
            if charge_id and _oid(charge_id) is not None:
                await self.db.customer_charges.update_one(
                    {"_id": _oid(charge_id)},
                    {"$set": {"status": "settled", "settled_via": "wallet" if entry else "paid_money",
                              # what the WALLET really paid of this charge (the rest came out of the booking's paid money):
                              # a later waiver restores only this much to the wallet; the rest is owed back as a refund due
                              "wallet_debited": r2(charge_left) if entry else 0.0,
                              "wallet_key": cancel_key if entry else None, "updated_at": now}},
                    session=s,
                )
            balance = (entry or {}).get("balance")
            if balance is None and customer_id:
                balance = await self.wallet.balance(customer_id, session=s)
            line = CustomerWalletService.wallet_line(net, balance or 0.0) if abs(net) > EPSILON else ""
            if due_total > EPSILON:
                line = (line + " " if line else "") + f"Your ₹{due_total:g} refund will be reviewed — we'll contact you."
            return {
                "credited": credited, "charge": charge, "net": net, "balance": balance, "wallet_line": line,
                "refunds": refunds, "refund_due": due_total, "wallet_returned": wallet_total, "entry": entry, "customer_id": customer_id,
            }

        return await self.commit(
            "cancel", _do, session=session, actor=actor,
            touch=[str(c["_id"]) if isinstance(c, dict) else str(c) for c in cars],
        )

    # ------------------------------------------------------------------
    # Price changes (customer edit, on-site add-on, manager discount / tip)
    # ------------------------------------------------------------------

    async def on_price_change(
        self, booking_before: dict, booking_after: dict, *, actor: dict | None = None, reason: str = "", session=None,
        paid_adjust: float = 0.0, credit_cap: float | None = None, kind: Kind = Kind.PRICE_REDUCED, allow_cancelled: bool = False,
        captain_cash_follows: bool = False, discount_drop: float = 0.0, refund_cap: float | None = None,
        discount_lowered: float = 0.0,
    ) -> dict:
        """Inside BOOKING's edit / add-on transaction. `booking_after` carries
        the NEW total_amount (which must still include wallet_due_carried and
        any legacy cancellation_charge). Re-reads the booking in `session`
        for its money, then:
          - paid + wallet credit spent > new total → the wallet balance the booking spent goes back to the wallet; the money
            the customer PAID above the new bill is a refund due (`refund_due_amount`, an admin decides — never auto-credited);
          - otherwise the difference becomes due.
        Returns {"fields": {...to $set on the booking...}, "wallet_credit",
        "amount_due", "due_delta", "entry", "booking_id"}. BOOKING writes
        `fields` in the same transaction, guarded on its own before-state,
        then calls after_price_change() once committed.

        Booking-edit extras (default off, so every older caller is unchanged):
        `paid_adjust` — an admin's signed correction to the money received
        (the surplus is worked out on paid + paid_adjust); `credit_cap` — the
        wallet credit never exceeds this (a discount can return only what the
        customer actually paid for THIS booking, less what a manager already
        paid back; the rest of the surplus just stops counting as received);
        `kind` — the ledger row's kind; `allow_cancelled` — read-only maths on
        a cancelled booking (never used to move money).

        `captain_cash_follows` (a discount / price cut AFTER the captain took
        the cash): the customer paid less at the door, so the part of the
        surplus the captain still holds (cash he has not handed in) comes off
        his held cash instead of going to the customer's wallet — the same
        figure the manager's "Take Cash" shows. Cash already handed in is
        never touched; whatever the captain's hands don't cover still goes to
        the wallet as before. Returned as `captain_cash_shift`.

        `discount_drop` (founder 2026-12-20: a DISCOUNT NEVER CREDITS THE CUSTOMER'S WALLET): the part of this price
        reduction that is a discount (a manager / admin / captain discount, a bigger coupon). Money the customer
        already paid for that part is never posted to the wallet — it comes off the captain's cash if he holds it,
        else it is a `refund_due` the admin settles by hand (booked on the booking as `refund_due_amount`, no wallet
        movement). Only the rest of the reduction (a removed service, a lower price) can still go back to the wallet,
        under `credit_cap`. Every discount path goes through `settle_after_discount`, which sets this."""
        actor = actor or {"id": "system", "role": "system"}
        booking_id = str(booking_before.get("_id") or booking_before.get("id"))

        async def _do(s):
            fresh = await self.bookings.find_one({"_id": _oid(booking_id)}, session=s) or booking_before
            if not allow_cancelled and (fresh.get("status") == "cancelled" or fresh.get("is_deleted")):
                raise BadRequestException("This booking was cancelled — it can't be changed.")
            old = bm.money_view(fresh)
            new_total = bm.total_of(booking_after)
            applied = old["wallet_applied"]
            paid = r2(old["amount_paid"] + paid_adjust)
            if paid < -EPSILON:
                raise BadRequestException("That would take more out of the payments than was ever received.")
            paid = max(0.0, paid)
            excess = r2(applied + paid - new_total)
            entry = None
            credited = 0.0
            shift = 0.0
            refund_due = 0.0
            over_for_held = 0.0
            cut_cash = cut_online = 0.0
            handed_cut = 0.0
            online_is_gateway = True
            restored_online = 0.0
            # A discount raised while something was still due only shrank that due (no money to match it against yet): it is
            # remembered (`discount_absorbed`) so that when the bill later falls below the money received — a service
            # removed — that part of the surplus is still the discount's, never wallet money (C4).
            absorbed_before = r2(fresh.get("discount_absorbed"))
            absorbed_after = absorbed_before
            if excess > EPSILON:
                give_back = r2(min(applied, excess))
                applied = r2(applied - give_back)
                over = r2(excess - give_back)
                over_for_held = over
                if captain_cash_follows and over > EPSILON:
                    shift = captain_cash_shift(fresh, over)
                paid = r2(paid - over)
                pool = r2(excess - shift)
                eff_drop = r2(max(0.0, discount_drop) + absorbed_before)
                # What the discount covers is never wallet money: the captain's cash took it first, the rest is a refund
                # due (admin-settled by hand), so only `pool - discount_left` can ever go to the wallet.
                discount_left = r2(max(0.0, min(excess, eff_drop) - shift))
                absorbed_after = r2(max(0.0, eff_drop - min(excess, eff_drop)))
                wallet_room = r2(max(0.0, pool - discount_left))
                ceiling = wallet_room if credit_cap is None else min(wallet_room, max(0.0, credit_cap))
                credited = r2(ceiling)
                # What the customer simply GAVE LESS of at the door (cash — the captain's, or a manager's own job) leaves the
                # recorded money RECEIVED with the discount, so received == the new total and Finance counts no phantom
                # money. Only money that really arrived another way is a refund due (online gateway money, or the wallet
                # balance spent on the booking); the discount never credits the wallet.
                d_total = r2(min(excess, eff_drop))
                give_back_d = r2(min(give_back, d_total))
                d_over = r2(min(over, max(0.0, d_total - give_back_d)))
                cut = r2(max(shift, d_over))
                cash_in, online_in = received_by_method(fresh)
                # The tip is received money in its own bucket and is never part of what a discount gives back (C1): the
                # cut comes off the service money in each bucket first; only if that is not enough does it reach a tip.
                tip_in, tip_amount = bm.tip_bucket(fresh)
                free_cash = r2(max(0.0, cash_in - (tip_amount if tip_in == "paid_cash" else 0.0)))
                free_online = r2(max(0.0, online_in - (tip_amount if tip_in == "paid_online" else 0.0)))
                cut_cash = r2(min(cut, max(free_cash, shift)))
                cut_online = r2(min(cut - cut_cash, free_online))
                spill = r2(cut - cut_cash - cut_online)  # beyond all service money: the old rule (cash first, then online)
                if spill > EPSILON:
                    extra_cash = r2(min(spill, max(0.0, cash_in - cut_cash)))
                    cut_cash = r2(cut_cash + extra_cash)
                    cut_online = r2(cut_online + spill - extra_cash)
                # Online money that was only TYPED by staff (no paid gateway order names this booking) never reached us: a discount
                # lowers it like cash and nothing is owed back. Real gateway money stays a refund due (an admin decides).
                online_is_gateway = True
                if cut_online > EPSILON and d_over > EPSILON:
                    online_is_gateway = await self._has_paid_gateway(booking_id, s)
                refund_due = r2(give_back_d + (cut_online if d_over > EPSILON and online_is_gateway else 0.0))
                # The cash the captain ALREADY handed in follows the discounted price too (founder 12-21: a discount is never received
                # by anyone): what the discount takes off beyond the cash he still holds comes off his recorded collection AND
                # off his hand-in and its receipt, so his wallet nets to exactly what it was.
                if captain_cash_follows and d_over > EPSILON and cut_cash > EPSILON and not bm.captain_wallet_exempt(fresh) and fresh.get("captain_id"):
                    want = r2(max(0.0, min(cut_cash, bm.captain_cash_held(fresh)) - shift))
                    want = r2(min(want, r2(fresh.get("captain_cash_returned"))))
                    if want > EPSILON:
                        from app.services.payroll_service import PayrollService

                        who = {"id": actor.get("id"), "name": actor.get("name") or actor.get("role") or "System", "role": actor.get("role")}
                        lowered = await PayrollService(self.db).lower_hand_in(
                            s, booking_id, round(want * 100), who, f"Discount given after the cash was handed in — never received ({reason or 'discount'})",
                        )
                        handed_cut = r2(lowered / 100)
                if refund_cap is not None:
                    # Never more than the customer really paid for this booking (less what a manager already paid back).
                    refund_due = r2(min(refund_due, max(0.0, refund_cap)))
                rev = int(fresh.get("money_rev") or 0)
                if credited > EPSILON:
                    # Founder 2026-12-21: money the customer PAID above the new bill is never put on the wallet by the system —
                    # it is a refund due (an admin decides). Only the customer's OWN wallet balance spent on this booking goes
                    # back to the wallet (a restoration, not new money).
                    wallet_back = r2(min(credited, max(0.0, give_back - give_back_d)))
                    extra_due = r2(credited - wallet_back)
                    if extra_due > EPSILON:
                        refund_due = r2(refund_due + extra_due)
                    credited = wallet_back
                if credited > EPSILON:
                    entry = await self.wallet.post(
                        fresh["customer_id"], credited, Kind.BOOKING_PAYMENT.value, key=f"price:{booking_id}:{rev}",
                        booking_id=booking_id, booking_number=fresh.get("booking_number"),
                        actor_id=actor.get("id"), actor_role=actor.get("role"), actor_name=actor.get("name"), session=s,
                        note=f"{fresh.get('booking_number')}: ₹{old['total']:g} → ₹{new_total:g} — wallet balance returned" + (f" ({reason})" if reason else ""),
                        meta={"price_kind": kind.value},
                    )
            else:
                excess = 0.0
                absorbed_after = r2(absorbed_before + (max(0.0, discount_drop) if applied + paid > EPSILON else 0.0))
                # A refund due the customer is still owed (they paid online above a discounted bill) is used up by a discount
                # that is lowered or removed: they already paid that money, so nothing is owed any more.
                prev_rd = r2(fresh.get("refund_due_amount"))
                if prev_rd > EPSILON and discount_lowered > EPSILON and new_total > old["total"] + EPSILON:
                    due_after_rise = max(0.0, r2(new_total - applied - paid))
                    restore = r2(min(prev_rd, max(0.0, due_after_rise - old["amount_due"]), discount_lowered))
                    if restore > EPSILON:
                        paid = r2(paid + restore)
                        restored_online = restore
            status = bm.status_for(new_total, applied, paid)
            due = max(0.0, r2(new_total - applied - paid))
            if discount_lowered > EPSILON:
                absorbed_after = r2(max(0.0, absorbed_after - discount_lowered))
            current_md = booking_after.get("manager_discount")
            if current_md is not None:
                absorbed_after = r2(min(absorbed_after, max(0.0, float(current_md or 0))))
            fields = {
                "wallet_applied": applied,
                "amount_paid": paid,
                "amount_due": due,
                "payment_status": status,
                "money_rev": int(fresh.get("money_rev") or 0) + 1,
                # Pinned before anything else moves (legacy inference).
                "captain_wallet_posted": bm.captain_wallet_posted(fresh),
                "captain_cash_collected": bm.captain_cash_held(fresh),
            }
            if fresh.get("paid_cash") is None and fresh.get("paid_online") is None:
                fields["paid_cash"], fields["paid_online"] = received_by_method(fresh)
            if abs(absorbed_after - absorbed_before) > EPSILON:
                fields["discount_absorbed"] = absorbed_after  # staff-only bookkeeping, never shown (see booking_service hidden fields)
            # By-method money (paid_cash + paid_online) is the money that really came in; `amount_paid` just dropped by `over`
            # and the by-method money was cut by `cut_cash + cut_online` (a discount's part, already a liability). What stays above
            # `amount_paid` is money still in our hands that is owed back: tracked in `refund_due_held` so check D1 can name it.
            held_delta = r2(max(0.0, over_for_held - cut_cash - cut_online)) if excess > EPSILON else 0.0
            if held_delta > EPSILON:
                fields["refund_due_held"] = r2(r2(fresh.get("refund_due_held")) + held_delta)
            if refund_due > EPSILON or restored_online > EPSILON:
                # Visible to staff only (never serialised to a customer or a captain): money the customer already
                # paid above the discounted bill — no wallet credit, the admin settles it by hand.
                fields["refund_due_amount"] = r2(max(0.0, r2(fresh.get("refund_due_amount")) - restored_online + refund_due))
                if refund_due > EPSILON:
                    fields["refund_due_at"] = _now()
                    fields["refund_due_reason"] = (reason or "price changed after it was paid")[:200]
            if restored_online > EPSILON:
                cash_in, online_in = received_by_method(fresh)
                fields["paid_cash"], fields["paid_online"] = cash_in, r2(online_in + restored_online)
            if cut_cash > EPSILON or cut_online > EPSILON:
                cash_in, online_in = received_by_method(fresh)
                fields["paid_cash"] = r2(max(0.0, cash_in - cut_cash))
                fields["paid_online"] = r2(max(0.0, online_in - cut_online))
            if shift > EPSILON or handed_cut > EPSILON:
                fields["captain_cash_collected"] = r2(bm.captain_cash_held(fresh) - shift - handed_cut)
            if handed_cut > EPSILON:
                fields["captain_cash_returned"] = r2(r2(fresh.get("captain_cash_returned")) - handed_cut)
            return {
                "booking_id": booking_id, "fields": fields, "wallet_credit": credited, "surplus": excess, "amount_due": due,
                "captain_cash_shift": shift, "handed_in_cut": handed_cut, "refund_due": refund_due,
                "refund_due_online": bool((cut_online > EPSILON and online_is_gateway) or (refund_due > EPSILON and give_back > EPSILON)),
                "received_cut_cash": cut_cash, "received_cut_online": cut_online, "restored_online": restored_online,
                "amount_paid": paid, "wallet_applied": applied, "payment_status": status,
                "due_delta": r2(due - old["amount_due"]), "entry": entry, "customer_id": fresh.get("customer_id"),
            }

        return await self.commit("price_change", _do, session=session)

    async def _has_paid_gateway(self, booking_id: str, session=None) -> bool:
        """A PAID gateway order names this booking (alone or inside a group order): the online money is real."""
        row = await self.db.payment_orders.find_one(
            {"status": "paid", "$or": [{"booking_id": booking_id}, {"booking_ids": booking_id}]}, {"_id": 1}, session=session,
        )
        return row is not None

    async def settle_after_discount(
        self, booking_before: dict, booking_after: dict, *, discount_drop: float, actor: dict | None = None, reason: str = "",
        session=None, captain_cash_follows: bool = True, credit_cap: float | None = 0.0, **kw,
    ) -> dict:
        """THE one money step of every discount path (manager / admin Give Discount, the captain's on-the-spot
        discount, an admin edit that adds a discount): a discount NEVER credits the customer's wallet — the customer
        simply paid less at the door, an adjustment on our side. Money already paid above the discounted bill comes off
        the cash the captain holds when he holds it, else it becomes `refund_due_amount` on the booking (admin settles
        it by hand; online refunds stay manual). `credit_cap` defaults to 0 (no wallet at all); an admin edit that also
        REMOVES a paid service passes the cap for that part only, and the removed-service refund keeps its rules."""
        return await self.on_price_change(
            booking_before, booking_after, actor=actor, reason=reason, session=session, credit_cap=credit_cap,
            captain_cash_follows=captain_cash_follows, discount_drop=max(0.0, float(discount_drop or 0.0)), **kw,
        )

    async def after_price_change(self, results: list[dict] | dict, reason: str = "Booking price changed") -> None:
        """Post-commit for on_price_change: void the open payment links made
        for the old amount, tell the customer about a wallet credit, and
        confirm a booking left waiting for a payment that is no longer due."""
        results = [results] if isinstance(results, dict) else list(results or [])
        ids = [r["booking_id"] for r in results if r and r.get("booking_id")]
        if not ids:
            return
        try:
            from app.services.payment_service import PaymentService

            await PaymentService(self.db).void_open_links(ids, reason)
        except Exception:  # noqa: BLE001 — never raises by contract
            logger.exception("Could not void links after a price change on %s", ids)
        for r in results:
            entry = r.get("entry")
            if entry and entry.get("created"):
                await self.wallet.announce(r.get("customer_id"), entry)
            if r.get("amount_due", 1) <= EPSILON:
                try:
                    from app.services.booking_service import BookingService

                    await BookingService(self.db).confirm_awaiting_payment_booking(r["booking_id"], "Confirmed — nothing left to pay")
                except Exception:  # noqa: BLE001
                    logger.exception("Could not confirm %s after a price change", r.get("booking_id"))

    # ------------------------------------------------------------------
    # Tips (docs/MONEY_SINGLE_SOURCE.md S1.4) — the ONE writer of a tip
    # ------------------------------------------------------------------

    async def record_tip(
        self, primary_id: str, visit_ids: list[str], amount: float, actor_id: str, tip_method: str = "cash",
        share: float | None = None, share_captain_id: str | None = None, session=None,
    ) -> dict | None:
        """The tip intent: set the visit's tip on `primary_id` (never on a second car), how it was handed over
        (`tip_method`, cash | online) and how much of it belongs to the job's captain (`share` rupees: None = keep the
        share it has, 0 = none). Returns the primary car's booking AFTER the write (None when no car was found).

        The tip is business revenue on EVERY completed job: it joins the total and `platform_earning` together
        (total = captain earning + platform earning still holds) and is received money in the bucket of ITS method,
        so nothing is due because of it. It is never the captain's money except the explicit share: his earning, his
        commission base (`bm.commission_base_paise` excludes the tip) and his cash in hand stay as they were. The
        share moves from the platform's part to his on a captain job; a manager-done job's `platform_earning` stays the
        gross and the share is paid through payroll (the caller's `_apply_tip_share`, in the same transaction).
        Guarded on what was read — two quick edits, or a payment landing in between, retry and never lose money."""
        from app.utils.timezone import now_ist

        tip_method = "online" if tip_method == "online" else "cash"

        async def _do(s):
            now = now_ist()
            updated = None
            for vid in dict.fromkeys([*visit_ids, primary_id]):
                oid = _oid(vid)
                car = await self.bookings.find_one({"_id": oid, "is_deleted": {"$ne": True}}, session=s) if oid else None
                if not car:
                    continue
                old = float(car.get("tip_amount") or 0)
                target = float(amount) if vid == primary_id else 0.0
                new_method = tip_method if target > 0 else None
                old_share = float(car.get("tip_captain_share") or 0)
                if vid == primary_id:
                    new_share = old_share if share is None else float(share)
                    if target <= 0:
                        new_share = 0.0
                    if new_share > target + 1e-9:
                        raise BadRequestException("The captain's share can't be more than the tip.")
                    if new_share > 0 and not share_captain_id:
                        raise BadRequestException("There is no captain on this job to share the tip with.")
                else:
                    new_share = 0.0  # a tip never sits on a second car
                share_delta = round(new_share - old_share, 2)
                if old == target and vid != primary_id and share_delta == 0:
                    continue
                delta = round(target - old, 2)
                inc = {"total_amount": delta}
                fields = {"tip_amount": target, "tip_method": new_method, "tip_updated_by": actor_id, "tip_updated_at": now, "updated_at": now}
                guard = {"_id": car["_id"], "tip_amount": car.get("tip_amount"), "tip_method": car.get("tip_method"),
                         "tip_captain_share": car.get("tip_captain_share")}
                if share_delta != 0 or new_share != old_share:
                    fields["tip_captain_share"] = new_share
                    fields["tip_share_captain_id"] = share_captain_id if new_share > 0 else None
                    fields["tip_shared_by"] = actor_id
                    inc["tip_share_rev"] = 1
                if car.get("completed_by_role") != "manager":
                    inc["platform_earning"] = round(delta - share_delta, 2)
                    if share_delta:
                        inc["captain_earning"] = share_delta
                    fields["tip_received"] = target > 0
                    if car.get("captain_id") and car.get("captain_cash_collected") is None:
                        # Freeze the captain's cash at its pre-tip value: the legacy fallback (bm.captain_cash_held)
                        # reads the whole total, which would otherwise pull the tip into his wallet debt next time.
                        fields["captain_cash_collected"] = bm.captain_cash_held(car)
                else:
                    inc["platform_earning"] = delta
                received_before = bm.amount_paid_of(car)
                if car.get("amount_paid") is not None:
                    inc["amount_paid"] = delta
                else:
                    fields["amount_paid"] = max(0.0, round(received_before + delta, 2))
                cash, online = bm.move_tip_buckets(car, old, target, new_method)
                fields.update({"paid_cash": max(0.0, round(cash, 2)), "paid_online": max(0.0, round(online, 2))})
                guard.update({"paid_cash": car.get("paid_cash"), "paid_online": car.get("paid_online")})
                if abs(delta) > bm.EPSILON and car.get("payment_status") not in (bm.REFUND_DUE, bm.REFUNDED):
                    fields["payment_status"] = bm.status_for(
                        bm.total_of(car) + delta, bm.wallet_applied_of(car), received_before + delta,
                    )
                result = await self.bookings.find_one_and_update(
                    guard, {"$set": fields, "$inc": inc}, return_document=ReturnDocument.AFTER, session=s,
                )
                if result is None:
                    raise BadRequestException("This job's tip just changed — refresh and try again.")
                if vid == primary_id:
                    updated = result
            return updated

        return await self.commit("record_tip", _do, session=session, touch=[str(i) for i in visit_ids], actor={"id": actor_id})

    # ------------------------------------------------------------------
    # A bill re-stated in one step (restore from the recycle bin, logged job)
    # ------------------------------------------------------------------

    async def restate_bill(self, car: dict, fields: dict, *, unset: dict | None = None, session=None) -> dict:
        """Write `fields` (a bill computed by the pure helpers in booking_money — `restored_after_delete_fields`,
        `reclaimed_charge_fields`) onto the booking, bumping `money_rev` so the optimistic guards and the per-revision
        wallet / payroll keys see the change, inside the caller's transaction. `car` is updated in place and returned.
        The one write path for these two bills; the formulas live in booking_money, not in the caller."""
        async def _do(s):
            update: dict = {"$set": {**fields, "updated_at": _now()}, "$inc": {"money_rev": 1}}
            if unset:
                update["$unset"] = dict(unset)
            await self.bookings.update_one({"_id": car["_id"]}, update, session=s)
            car.update(fields)
            car["money_rev"] = int(car.get("money_rev") or 0) + 1
            return car

        return await self.commit("restore", _do, session=session, touch=[str(car["_id"])])

    async def logged_discount(self, car_ids: list[str], shares: list[float], actor_id: str | None, *, session=None) -> list[dict]:
        """A manager gave the customer a discount on a LOGGED (already done, fully paid) visit: `shares[i]` whole
        rupees off car i. Recorded as the booking's own manager discount — total, platform earning and the money the
        manager took all show the discounted bill (`bm.logged_job_money`) — guarded on `money_rev` (a concurrent write
        makes this retry, never overwrites) and bumping it. Returns the updated bookings (raw)."""
        from app.utils.timezone import now_ist

        async def _do(s):
            now = now_ist()
            out: list[dict] = []
            for car_id, share in zip(car_ids, shares):
                oid = _oid(car_id)
                car = await self.bookings.find_one({"_id": oid}, session=s) if oid else None
                if not car:
                    raise BadRequestException("A booking of this visit is gone — try again.")
                share = r2(share)
                new_total = r2(r2(car.get("total_amount")) - share)
                rev = int(car.get("money_rev") or 0)
                fields = {
                    "total_amount": new_total,
                    # A logged job pays no captain (captain_earning 0): the discount comes off the platform's share only.
                    "platform_earning": new_total,
                    "discount_amount": r2(r2(car.get("discount_amount")) + share),
                    "manager_discount": share,
                    "manager_discount_by": actor_id,
                    "manager_discount_at": now,
                    **bm.logged_job_money(new_total, car.get("payment_method"), paid=not car.get("completed_unpaid")),
                    **({"payment_status": bm.PENDING} if car.get("completed_unpaid") else {}),
                    "money_rev": rev + 1,
                    "updated_at": now,
                }
                guard = {"_id": oid, "money_rev": rev} if rev else {"_id": oid, "money_rev": {"$in": [None, 0]}}
                updated = await self.bookings.find_one_and_update(guard, {"$set": fields}, return_document=ReturnDocument.AFTER, session=s)
                if updated is None:
                    raise BadRequestException("This job's money just changed — try again.")
                out.append(updated)
            return out

        return await self.commit("logged_discount", _do, session=session, touch=[str(i) for i in car_ids], actor={"id": actor_id})

    # ------------------------------------------------------------------
    # Captain wallet: delta settlement
    # ------------------------------------------------------------------

    async def _pay_mode(self, booking: dict, session=None) -> tuple[str, dict]:
        """("legacy" | "payroll", fields to stamp on the booking). The mode is
        decided once — when the job is COMPLETED — from the captain's basis that
        day, then frozen per (booking, captain). Before completion nothing is
        earned either way, so nothing is stamped."""
        captain_id = booking.get("captain_id")
        if booking.get("captain_pay_mode") and booking.get("captain_pay_mode_for") == captain_id:
            return booking["captain_pay_mode"], {}
        from app.services import payroll_terms as pt

        captain = await self.db.users.find_one({"_id": _oid(captain_id)}, {"pay": 1}, session=session) if _oid(captain_id) else None
        mode = "payroll" if pt.is_payroll(captain) else "legacy"
        if booking.get("status") != "completed":
            return mode, {}
        return mode, {"captain_pay_mode": mode, "captain_pay_mode_for": captain_id}

    async def settle_captain_wallet(self, booking_ids: list[str], session=None, description: str | None = None) -> list[dict]:
        """For each booking, post to its captain's wallet only the difference
        between where it should leave him (captain_earning once completed −
        cash he took from the customer for it) and what was already posted
        (`captain_wallet_posted`). Idempotent (a second call posts nothing)
        and race-safe (guarded on the posted amount, inside a transaction;
        the ledger row carries a unique key). Manager-done / logged jobs and
        bookings with no captain are skipped. Late penalties already sit in
        captain_earning. Returns [{booking_id, captain_id, delta, posted}]."""
        from app.services.wallet_service import WalletService

        wallets = WalletService(self.db)
        out: list[dict] = []
        for booking_id in booking_ids:
            oid = _oid(booking_id)
            if oid is None:
                continue

            async def _do(s, oid=oid):
                b = await self.bookings.find_one({"_id": oid}, session=s)
                if not b or bm.captain_wallet_exempt(b):
                    return None
                posted = bm.captain_wallet_posted(b)
                # §7.13 D2: a salary / commission captain is paid from the payroll
                # ledger, never per job through the wallet — the earning credit is
                # off, the cash he holds is still owed. The mode is frozen on the
                # booking once it completes, so a later change of terms never
                # claws back (or double-pays) a job already settled.
                mode, stamp = await self._pay_mode(b, s)
                target = bm.captain_wallet_target(b, pays_earning=mode != "payroll")
                delta = r2(target - posted)
                if abs(delta) <= EPSILON:
                    if b.get("captain_wallet_posted") is None and (b.get("wallet_settled") or posted):
                        stamp = {**stamp, "captain_wallet_posted": posted}
                    if stamp:
                        await self.bookings.update_one(
                            {"_id": oid, "captain_wallet_rev": b.get("captain_wallet_rev")}, {"$set": stamp}, session=s,
                        )
                    return None
                rev = int(b.get("captain_wallet_rev") or 0) + 1
                guard = {"_id": oid, "captain_wallet_rev": b.get("captain_wallet_rev")}
                done = await self.bookings.update_one(
                    guard,
                    {"$set": {"captain_wallet_posted": target, "captain_wallet_rev": rev, "captain_wallet_captain_id": b["captain_id"],
                              "captain_cash_collected": bm.captain_cash_held(b), "updated_at": _now(), **stamp}},
                    session=s,
                )
                if not done.modified_count:
                    raise BadRequestException("The booking just changed — try again.")
                number = b.get("booking_number")
                if description:
                    line = description.format(number=number)  # a caller's own wording (e.g. a tip share)
                elif delta > 0:
                    line = f"Payout for booking {number}"
                else:
                    line = f"Platform share of cash for booking {number}"
                await wallets.post_delta(b["captain_id"], delta, str(oid), line, session=s, key=f"cw:{oid}:{rev}")
                return {"booking_id": str(oid), "captain_id": b["captain_id"], "delta": delta, "posted": target}

            try:
                row = await self.commit("settle_captain_wallet", _do, session=session)
            except BadRequestException:
                if session is not None:
                    raise
                # A concurrent settle moved it first: the re-run sees its result.
                row = await self.commit("settle_captain_wallet", _do, session=None)
            if row:
                out.append(row)
        return out

    # ------------------------------------------------------------------
    # Reports
    # ------------------------------------------------------------------

    async def wallet_totals(self) -> dict:
        """Admin lines: credit held for customers, and debt they owe."""
        rows = await self.db.customer_wallets.aggregate([
            {"$group": {
                "_id": None,
                "credits_held": {"$sum": {"$cond": [{"$gt": ["$balance", 0]}, "$balance", 0]}},
                "credit_customers": {"$sum": {"$cond": [{"$gt": ["$balance", 0]}, 1, 0]}},
                "dues_outstanding": {"$sum": {"$cond": [{"$lt": ["$balance", 0]}, {"$multiply": [-1, "$balance"]}, 0]}},
                "due_customers": {"$sum": {"$cond": [{"$lt": ["$balance", 0]}, 1, 0]}},
            }},
        ]).to_list(length=1)
        row = rows[0] if rows else {}
        payouts = await self.db.customer_wallet_ledger.aggregate([
            {"$match": {"kind": Kind.PAYOUT.value}},
            {"$group": {"_id": None, "amount": {"$sum": "$amount"}, "count": {"$sum": 1}}},
        ]).to_list(length=1)
        p = payouts[0] if payouts else {}
        return {
            "credits_held": r2(row.get("credits_held")),
            "credit_customers": int(row.get("credit_customers") or 0),
            "dues_outstanding": r2(row.get("dues_outstanding")),
            "due_customers": int(row.get("due_customers") or 0),
            "payouts_amount": r2(-(p.get("amount") or 0)),
            "payouts_count": int(p.get("count") or 0),
        }


# ----------------------------------------------------------------------
# Boot-time migrations (idempotent — safe on every boot)
# ----------------------------------------------------------------------


async def migrate_open_charges_to_wallet(db) -> int:
    """Open late-cancellation charges (the old "added to your next booking"
    model) become wallet debits: each charge is settled (status open →
    settled, guarded) and debited on the wallet with key `charge:{id}` in
    one transaction. Charges already carried by a booking ("applied") are
    left on it. Returns how many moved."""
    wallet = CustomerWalletService(db)
    moved = 0
    rows = await db.customer_charges.find({"status": "open"}, {"_id": 1}).to_list(length=None)
    for row in rows:
        async def _do(s, cid=row["_id"]):
            charge = await db.customer_charges.find_one_and_update(
                {"_id": cid, "status": "open"},
                {"$set": {"status": "settled", "settled_via": "wallet", "wallet_key": f"charge:{cid}", "updated_at": _now()},
                 "$push": {"history": {"at": _now(), "action": "moved_to_wallet", "by": "system", "by_name": "System",
                                       "role": "system", "from": None, "to": None, "note": "Charged to the customer's wallet"}}},
                session=s,
            )
            if charge is None:
                return False
            amount = r2(charge.get("amount"))
            if amount > EPSILON:
                await wallet.post(
                    charge["customer_id"], -amount, Kind.CHARGE_MIGRATED.value, key=f"charge:{cid}",
                    booking_id=charge.get("source_booking_id"), booking_number=charge.get("source_booking_number"),
                    actor_id="system", actor_role="system", session=s,
                    note=f"Late cancellation of {charge.get('source_booking_number')}",
                )
            return True

        try:
            if await in_transaction(db, _do):
                moved += 1
        except Exception:  # noqa: BLE001 — one bad row must not stop the boot
            logger.exception("Could not move charge %s to the wallet", row["_id"])
    return moved


async def migrate_legacy_tip_method(db) -> int:
    """MONEY-2: a tip saved before `tip_method` existed is a CASH tip. The
    old code counted it in the job's payment-method bucket, so on a
    manager-done job paid online it sits in paid_online: it moves to
    paid_cash (amount_paid unchanged). One server-side update per doc,
    idempotent — only tips with no tip_method are touched."""
    move = {"$and": [
        {"$eq": ["$completed_by_role", "manager"]},
        {"$ne": [{"$ifNull": ["$amount_paid", None]}, None]},
        {"$ne": ["$payment_method", CASH]},
        {"$gte": [{"$ifNull": ["$paid_online", -1]}, "$tip_amount"]},
    ]}
    result = await db.bookings.update_many(
        {"tip_amount": {"$gt": 0}, "tip_method": {"$exists": False}},
        [
            {"$set": {"_tip_move": move}},
            {"$set": {
                "paid_online": {"$cond": ["$_tip_move", {"$round": [{"$subtract": ["$paid_online", "$tip_amount"]}, 2]}, "$paid_online"]},
                "paid_cash": {"$cond": ["$_tip_move", {"$round": [{"$add": [{"$ifNull": ["$paid_cash", 0]}, "$tip_amount"]}, 2]}, "$paid_cash"]},
                "tip_method": CASH,
            }},
            {"$unset": "_tip_move"},
        ],
    )
    return result.modified_count


async def backfill_booking_money(db) -> int:
    """Materialise amount_paid / wallet_applied / amount_due on bookings
    written before them (one server-side update; idempotent — only docs
    missing amount_paid). Also gives legacy tips their method (cash) —
    migrate_legacy_tip_method — since this already runs at every boot."""
    received = {"$in": ["$payment_status", ["paid", "refund_due", "refunded"]]}
    total = {"$ifNull": ["$total_amount", 0]}
    result = await db.bookings.update_many(
        {"amount_paid": {"$exists": False}},
        [{"$set": {
            "wallet_applied": {"$ifNull": ["$wallet_applied", 0]},
            "amount_paid": {"$cond": [received, total, 0]},
            "amount_due": {"$cond": [
                {"$or": [received, {"$eq": ["$status", "cancelled"]}]}, 0, {"$max": [0, total]},
            ]},
        }}],
    )
    try:
        await migrate_legacy_tip_method(db)
    except Exception:  # noqa: BLE001 — never blocks the money backfill
        logger.exception("Could not give legacy tips their method")
    return result.modified_count
