"""
PlanMoney — the ONE intent API for plan money (fixed monthly plans, custom "Build Your Plan" carts and the plan side of society
passes). docs/MONEY_SINGLE_SOURCE.md §8; tables stay separate, nothing is merged.

Every public method is ONE Mongo transaction: it writes the domain tables (the pass in `user_subscriptions`, the sale's ledger row in
`payment_orders`, the coupon usage row, counters …) AND appends ONE keyed entity event (`money_events.record_entity_event`,
entity `plan_sale`; a replay is a no-op, and the event is skipped while the `money_ledger_write` switch is off). The money FIGURES
are never read from here: `report_buckets.plan_money` / `finance_picture` are the only readers.

    sell      a plan was paid for (online, manager cash, manager link, auto-pay cycle, custom cart)
              — stamps the SELLING CENTER on the order row (manager: his center; self-serve: the customer's home center at
                purchase, else left empty → "Not Assigned"), appends `sale`
    refund    money Razorpay returned for the sale — APPENDS to `refund_history` (never overwrites an earlier refund), keeps
              `refunded_amount_paise` as the cache of the running total, appends `refund`
    cancel    a plan was cancelled — appends `cancel` (amount 0; carries the unused washes and their value)
    upgrade   a mid-cycle plan switch — appends `upgrade` (amount 0)
    consume   a booking spends one plan wash — INSIDE the booking's own transaction (a crash can no longer leave a free wash);
              returns the wash's recognised VALUE

Revenue recognition per wash (information only — Finance "Plan Sales" stays cash-at-sale): a plan-covered booking carries a
staff-only `plan_wash_value_paise`, computed once at consumption (never recomputed): the pass's price split across its washes, each
rounded half-up, the wash that EMPTIES the pass taking the rounding remainder — so the values of one pass add up to its price
exactly. The value is "what is LEFT of the pass's net price, split over the washes left" (`wash_value_for`): the pool is the
cycle price minus what Razorpay refunded on the sale minus the values already stamped on the pass's LIVE (not cancelled, not
deleted) bookings, so a cancelled wash that is given back and spent again re-draws from the same pool, a refund shrinks the
washes still to come, and the live values always add up to exactly the net price. `wash_value_paise` without a pool (no DB at
hand) keeps the old stateless split.
"""
from __future__ import annotations

import logging
from decimal import ROUND_HALF_UP, Decimal

from app.services import money_events

logger = logging.getLogger(__name__)

ENTITY = "plan_sale"
PLAN_PURPOSES = frozenset({"subscription", "custom_plan", "society"})
KIND_SALE, KIND_REFUND, KIND_CANCEL, KIND_UPGRADE = "sale", "refund", "cancel", "upgrade"


def paise(rupees) -> int:
    """Rupees → whole paise, half-up, once (the repo's rupee floats are rounded to 2 decimals)."""
    return int((Decimal(str(rupees or 0)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def half_up(numerator: int | Decimal, denominator: int | Decimal) -> int:
    if not denominator:
        return 0
    return int((Decimal(numerator) / Decimal(denominator)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


# ----------------------------------------------------------------------------------------------------------------------
# revenue recognition per wash (pure)


def cycle_price_paise(sub: dict) -> int:
    """What this pass (this cycle) was paid, in paise: the stamped `cycle_price_paise`, else what the customer paid
    (`subscription_service.plan_price_paid` — the one derive-on-read rule), else 0 (unknown)."""
    stamped = sub.get("cycle_price_paise")
    if stamped is not None:
        return max(0, int(stamped))
    from app.services.subscription_service import plan_price_paid

    return max(0, paise(plan_price_paid(sub)))


def _units(sub: dict) -> list[tuple[str | None, int, int]]:
    """The pass's washes as [(key, quota, unit_weight)] — one group for a flat/category pass, one per service for a custom pass
    (weighted by its locked per-wash price)."""
    by_service = {str(k): int(v) for k, v in (sub.get("total_by_service") or {}).items() if int(v) > 0}
    if by_service:
        prices = {str(k): float(v or 0) for k, v in (sub.get("unit_prices") or {}).items()}
        return [(sid, qty, max(1, paise(prices.get(sid, 0)))) for sid, qty in by_service.items()]
    total = sum(int(v) for v in (sub.get("total_by_category") or {}).values()) or int(sub.get("total_service_count") or 0)
    return [(None, total, 1)] if total > 0 else []


def unit_values(sub: dict, price: int | None = None) -> dict[str | None, int]:
    """The base value of ONE wash per group (half-up), before the last-wash remainder. `price` overrides the cycle price (the NET
    price after a Razorpay refund)."""
    price = cycle_price_paise(sub) if price is None else max(0, int(price))
    groups = _units(sub)
    weight_total = sum(qty * weight for _, qty, weight in groups)
    return {key: half_up(price * weight, weight_total) for key, _, weight in groups} if weight_total else {}


def consumption_by_group(consumption: dict) -> dict[str | None, int]:
    if "by_service" in consumption:
        return {str(k): int(v) for k, v in consumption["by_service"].items() if int(v) > 0}
    if "by_category" in consumption:
        return {None: sum(int(v) for v in consumption["by_category"].values() if int(v) > 0)}
    return {None: max(0, int(consumption.get("flat_count") or 0))}


def wash_value_paise(sub: dict, consumption: dict) -> int:
    """The recognised value of the wash(es) a booking spends from `sub` (its state BEFORE the spend). Society passes recognise
    their revenue through `society_payments` and carry 0 here."""
    if sub.get("society_id"):
        return 0
    price = cycle_price_paise(sub)
    groups = _units(sub)
    if price <= 0 or not groups:
        return 0
    base = unit_values(sub)
    spent_now = consumption_by_group(consumption)
    value = 0
    for key, count in spent_now.items():
        if key is None and key not in base and len(base) == 1:
            key = next(iter(base))
        value += base.get(key, 0) * count
    remaining_after = int(sub.get("remaining_service_count") or 0) - sum(spent_now.values())
    if remaining_after <= 0:
        # the wash that empties the pass takes the rounding remainder: a pass's values add up to its price exactly
        value += price - sum(base[key] * qty for key, qty, _ in groups if key in base)
    return max(0, value)


def _remaining_groups(sub: dict) -> dict[str | None, int]:
    """Washes LEFT on the pass per group (same keys as `_units`)."""
    if sub.get("total_by_service"):
        return {str(k): max(0, int(v)) for k, v in (sub.get("remaining_by_service") or {}).items()}
    left = sum(int(v) for v in (sub.get("remaining_by_category") or {}).values()) or int(sub.get("remaining_service_count") or 0)
    return {None: max(0, left)}


def pool_wash_value_paise(sub: dict, consumption: dict, *, refunded_paise: int = 0, live_value_paise: int = 0) -> int:
    """Value of the wash(es) a booking spends, from the pass's NET pool: (cycle price − refunded − the values already stamped on
    its live bookings) split by weight over the washes left; the wash that EMPTIES the pass takes the whole remaining pool, so the
    live values add up to the net price exactly — after a refund, a cancel and a rebook alike."""
    if sub.get("society_id"):
        return 0
    net = max(0, cycle_price_paise(sub) - max(0, int(refunded_paise)))
    pool = max(0, net - max(0, int(live_value_paise)))
    groups = {key: (qty, weight) for key, qty, weight in _units(sub)}
    if net <= 0 or not groups:
        return 0
    left = _remaining_groups(sub)
    spent_now = consumption_by_group(consumption)
    if len(groups) == 1 and None in spent_now:
        only = next(iter(groups))
        spent_now = {only: spent_now[None]}
        if only is not None and only not in left:
            left = {only: next(iter(left.values()), 0)}
    elif len(groups) == 1 and None in left:
        only = next(iter(groups))
        left = {only: left[None]}
    remaining_weight = sum(max(0, left.get(k, 0)) * groups[k][1] for k in groups)
    spent_weight = sum(max(0, n) * groups.get(k, (0, 1))[1] for k, n in spent_now.items())
    remaining_after = sum(max(0, left.get(k, 0)) for k in groups) - sum(max(0, n) for n in spent_now.values())
    if remaining_weight <= 0:
        return 0
    if remaining_after <= 0:
        return pool
    return min(pool, half_up(pool * spent_weight, remaining_weight))


async def wash_value_for(db, sub: dict, consumption: dict, session=None) -> int:
    """The recognised value of the wash a booking is spending from `sub` (its state BEFORE the spend): the net pool described
    above. Two cheap indexed reads (the sale's refunded amount; Σ the live stamped values), both inside the booking's session."""
    if sub.get("society_id"):
        return 0
    sid = str(sub["_id"])
    refunded = 0
    order = await db.payment_orders.find_one(
        {"$or": [{"subscription_id": sid}, {"subscription_ids": sid}], "status": "paid"},
        {"refunded_amount_paise": 1, "subscription_ids": 1, "amount_paise": 1}, sort=[("paid_at", -1)], session=session,
    )
    if order and len(order.get("subscription_ids") or [sid]) == 1:
        refunded = min(int(order.get("refunded_amount_paise") or 0), int(order.get("amount_paise") or 0))
    rows = await db.bookings.aggregate([
        {"$match": {"subscription_id": sid, "is_deleted": {"$ne": True}, "status": {"$ne": "cancelled"}, "plan_wash_value_paise": {"$gt": 0}}},
        {"$group": {"_id": None, "v": {"$sum": "$plan_wash_value_paise"}}},
    ], session=session).to_list(length=1)
    live = int(rows[0]["v"]) if rows else 0
    return pool_wash_value_paise(sub, consumption, refunded_paise=refunded, live_value_paise=live)


def unused_value_paise(sub: dict, refunded_paise: int = 0) -> int:
    """What the washes still left on a live pass are worth (information line "Unused Plan Washes"), on the NET price."""
    if sub.get("society_id"):
        return 0
    base = unit_values(sub, max(0, cycle_price_paise(sub) - max(0, int(refunded_paise))))
    if not base:
        return 0
    remaining_by_service = {str(k): int(v) for k, v in (sub.get("remaining_by_service") or {}).items()}
    if sub.get("total_by_service"):
        return sum(base.get(sid, 0) * max(0, n) for sid, n in remaining_by_service.items())
    left = sum(int(v) for v in (sub.get("remaining_by_category") or {}).values()) or int(sub.get("remaining_service_count") or 0)
    return base.get(None, 0) * max(0, left)


async def resolve_center(db, customer_id: str | None, session=None) -> str | None:
    """The center a SELF-SERVE sale belongs to: the customer's home center at the moment of purchase (None → "Not Assigned")."""
    from bson import ObjectId

    if not customer_id or not ObjectId.is_valid(str(customer_id)):
        return None
    user = await db.users.find_one({"_id": ObjectId(str(customer_id))}, {"home_center_id": 1}, session=session)
    return (user or {}).get("home_center_id") or None


# ----------------------------------------------------------------------------------------------------------------------
# intents


class PlanMoney:
    def __init__(self, db):
        self.db = db

    # -- sell -------------------------------------------------------------------------------------------------------

    async def sell(
        self, session, *, order_id, customer_id: str | None, amount_paise: int, plan_id: str | None = None,
        subscription_ids: list[str] | None = None, channel: str = "online", center_id: str | None = None, discount_paise: int = 0,
        coupon_code: str | None = None, actor: dict | None = None, kind: str = "sale", cycle: int | None = None,
    ) -> dict:
        """Record ONE plan sale inside the caller's transaction (the transaction that creates the pass / writes the ledger row).

        Stamps the selling center on the order (`service_center_id`, only when the row has none) and the day the money came in
        (`paid_at`, only when missing), and appends the keyed `sale` event. `cycle` makes an auto-pay renewal's key unique per cycle."""
        entity_id = str(order_id)
        center = center_id
        if not center:
            existing = await self.db.payment_orders.find_one({"_id": order_id}, {"service_center_id": 1, "customer_id": 1}, session=session)
            center = (existing or {}).get("service_center_id") or await resolve_center(self.db, customer_id or (existing or {}).get("customer_id"), session)
        if center:
            await self.db.payment_orders.update_one(
                {"_id": order_id, "$or": [{"service_center_id": None}, {"service_center_id": ""}, {"service_center_id": {"$exists": False}}]},
                {"$set": {"service_center_id": center}}, session=session,
            )
        # Tax: the sale's immutable rate snapshot, as of the day the money came in (advance receipt). Once; never overwritten.
        from app.services import tax_money

        paid_row = await self.db.payment_orders.find_one({"_id": order_id}, {"paid_at": 1, "created_at": 1}, session=session) or {}
        from app.utils.timezone import now_ist

        await tax_money.stamp_order(self.db, "payment_orders", {"_id": order_id}, tax_money._ist_day(paid_row.get("paid_at") or paid_row.get("created_at")) or now_ist().date().isoformat(), session, billed_paise=int(amount_paise))  # noqa: SLF001
        if kind == "renewal" and len(subscription_ids or []) == 1:
            # a renewed cycle is priced by what THIS cycle charged (the base the per-wash value splits)
            from bson import ObjectId

            if ObjectId.is_valid(str(subscription_ids[0])):
                await self.db.user_subscriptions.update_one(
                    {"_id": ObjectId(str(subscription_ids[0]))}, {"$set": {"cycle_price_paise": int(amount_paise)}}, session=session,
                )
        key = f"plan_sale:{entity_id}" + (f":c{cycle}" if cycle is not None else "")
        event = await money_events.record_entity_event(
            self.db, session, ENTITY, entity_id, kind, int(amount_paise), key=key, actor=actor, center_id=center, customer_id=customer_id,
            detail={"channel": channel, "plan_id": plan_id, "subscription_ids": list(subscription_ids or []),
                    "discount_paise": int(discount_paise or 0), "coupon_code": coupon_code},
        )
        return {"center_id": center, "event": event is not None}

    # -- refund -----------------------------------------------------------------------------------------------------

    async def refund(
        self, order: dict, amount_paise: int, *, refund_id: str | None, via: str, actor: dict | None = None, session=None,
    ) -> dict | None:
        """Money Razorpay returned for this sale, ONE transaction. Each refund is APPENDED to `refund_history`
        ({refund_id, amount_paise, via, at}) — a second refund never overwrites the first; `refunded_amount_paise` stays as the
        cache of the running total and `refund_status` flips to "refunded" once the whole payment is back. Once per refund id
        (the filter lets each id add its amount exactly once). Returns the order AFTER the refund, or None when this refund id was
        already applied (a replay)."""
        from pymongo import ReturnDocument

        from app.services.customer_wallet_service import in_transaction
        from app.utils.timezone import now_ist

        order_id = order["_id"]

        async def _run(s):
            guard: dict = {"_id": order_id}
            if refund_id:
                guard["refund_ids"] = {"$ne": refund_id}
            now = now_ist()
            entry = {"refund_id": refund_id, "amount_paise": int(amount_paise), "via": via, "at": now}
            update: dict = {"$inc": {"refunded_amount_paise": int(amount_paise)}, "$set": {"refunded_at": now},
                            "$push": {"refund_history": entry}}
            if refund_id:
                update["$addToSet"] = {"refund_ids": refund_id}
            after = await self.db.payment_orders.find_one_and_update(guard, update, return_document=ReturnDocument.AFTER, session=s)
            if after is None:
                return None
            if int(after.get("refunded_amount_paise") or 0) >= int(after.get("amount_paise") or 0):
                await self.db.payment_orders.update_one({"_id": order_id}, {"$set": {"refund_status": "refunded"}}, session=s)
                after["refund_status"] = "refunded"
            running = int(after.get("refunded_amount_paise") or 0)
            if after.get("purpose") not in PLAN_PURPOSES:
                return after  # a booking's payment order: its history is the booking's own ledger (MoneyService events)
            await money_events.record_entity_event(
                self.db, s, ENTITY, str(order_id), KIND_REFUND, -int(amount_paise),
                key=f"plan_refund:{order_id}:{refund_id or running}", actor=actor, center_id=after.get("service_center_id"),
                customer_id=after.get("customer_id"),
                detail={"refund_id": refund_id, "via": via, "running_refunded_paise": running},
            )
            return after

        return await in_transaction(self.db, _run, session)

    async def refund_due(
        self, session, *, order_id, customer_id: str | None, amount_paise: int, key: str, center_id: str | None = None,
        actor: dict | None = None, detail: dict | None = None,
    ) -> dict | None:
        """A part of the sale was DECLARED refundable (a custom-plan car's unused washes): the money is still with us until the
        admin settles it (Add To Customer Wallet / Refund Manually / No Refund Needed — never automatic). History only — the
        refund-due row in the payment queue is the working record; plan sales already drop by it (`plan_money.wallet_refunded`)."""
        return await money_events.record_entity_event(
            self.db, session, ENTITY, str(order_id), "refund_due", -int(amount_paise), key=f"plan_refund_due:{key}", actor=actor,
            center_id=center_id, customer_id=customer_id, detail=dict(detail or {}),
        )

    # -- cancel / upgrade (history only: no money moves) ----------------------------------------------------------

    async def cancel(self, session, sub: dict, *, actor: dict | None = None, reason: str | None = None) -> dict | None:
        """A plan was cancelled: the history row says what was left on it (washes and their value). Moves no money — a refund is a
        separate, explicit step (RefundMoney / the payment queue)."""
        sid = str(sub["_id"])
        order = await self.db.payment_orders.find_one({"subscription_id": sid}, {"_id": 1, "service_center_id": 1}, session=session)
        entity_id = str(order["_id"]) if order else f"sub:{sid}"
        center = (order or {}).get("service_center_id") or sub.get("service_center_id") or sub.get("sale_center_id")
        return await money_events.record_entity_event(
            self.db, session, ENTITY, entity_id, KIND_CANCEL, 0, key=f"plan_cancel:{sid}", actor=actor, center_id=center,
            customer_id=sub.get("customer_id"),
            detail={"subscription_id": sid, "reason": (reason or "")[:200], "washes_left": int(sub.get("remaining_service_count") or 0),
                    "unused_value_paise": unused_value_paise(sub)},
        )

    async def upgrade(self, session, sub: dict, *, from_plan_id: str | None, to_plan_id: str, actor: dict | None = None) -> dict | None:
        sid = str(sub["_id"])
        order = await self.db.payment_orders.find_one({"subscription_id": sid}, {"_id": 1, "service_center_id": 1}, session=session)
        entity_id = str(order["_id"]) if order else f"sub:{sid}"
        return await money_events.record_entity_event(
            self.db, session, ENTITY, entity_id, KIND_UPGRADE, 0, key=f"plan_upgrade:{sid}:{from_plan_id}:{to_plan_id}", actor=actor,
            center_id=(order or {}).get("service_center_id") or sub.get("service_center_id"), customer_id=sub.get("customer_id"),
            detail={"subscription_id": sid, "from_plan_id": from_plan_id, "to_plan_id": to_plan_id},
        )

    # -- consume ----------------------------------------------------------------------------------------------------

    async def consume(self, subscription_id: str, consumption: dict, *, session=None) -> dict:
        """A booking spends its plan wash(es). With a `session` this runs INSIDE the booking's own transaction (the booking
        insert and the spend commit together or not at all); the caller stamps the returned `plan_wash_value_paise` on the booking."""
        from app.services.subscription_service import UserSubscriptionService

        return await UserSubscriptionService(self.db).commit_consumption(subscription_id, consumption, session=session)
