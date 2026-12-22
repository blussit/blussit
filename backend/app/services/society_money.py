"""
SocietyMoney — the ONE intent API for society-plan money (docs/MONEY_SINGLE_SOURCE.md §8). Tables stay separate
(`society_enrollments`, `society_payments`, the passes in `user_subscriptions`, `society_attendance`); each method is called INSIDE
the transaction that writes them and appends ONE keyed entity event (entity `society_payment`; skipped while the
`money_ledger_write` switch is off, a replay is a no-op).

    sell        an activation / a monthly renewal was paid (online, cash)       → event `sale` (+paid)
    refund      cars were cancelled: online-paid cars become a refund due       → event `refund_due` (−amount) per car, a cash
                (the money is still with us and nothing refunds it by itself;     car records `cancel` (0: the manager holds the cash)
                the admin decides — Add To Customer Wallet / Refund Manually / No Refund Needed)
    mark_washed the captain marked cars washed on a society visit                → ONE transaction: the attendance row, one
                wash record per car carrying captain / center / visit ids, one keyed event per car, and the
                `on_wash_marked` hook the captain-pay worker extends.

A society wash is NOT a booking: nothing about its pay lives here — `on_wash_marked` is the single place the captain-pay side
plugs in (default: no-op).
"""
from __future__ import annotations

import logging

from app.services import money_events
from app.services.plan_money import paise

logger = logging.getLogger(__name__)

ENTITY = "society_payment"


class SocietyMoney:
    def __init__(self, db):
        self.db = db

    # -- sell / renew -------------------------------------------------------------------------------------------------

    async def sell(self, session, *, payment: dict, enrollment: dict, kind: str = "activation", actor_id: str | None = None) -> dict | None:
        """Append the `sale` event for one `society_payments` ledger row (written in this same transaction)."""
        pid = str(payment["_id"])
        from app.services import tax_money
        from app.utils.timezone import now_ist

        await tax_money.stamp_order(self.db, "society_payments", {"_id": payment["_id"]},
                                    tax_money._ist_day(payment.get("created_at")) or now_ist().date().isoformat(), session,  # noqa: SLF001
                                    billed_paise=paise(payment.get("amount")))
        return await money_events.record_entity_event(
            self.db, session, ENTITY, pid, "sale" if kind == "activation" else "renewal", paise(payment.get("amount")),
            key=f"society_payment:{pid}", actor={"id": actor_id, "role": "system"} if actor_id else None,
            center_id=payment.get("service_center_id") or enrollment.get("service_center_id"), customer_id=payment.get("customer_id"),
            detail={"society_id": payment.get("society_id"), "enrollment_id": payment.get("enrollment_id"), "method": payment.get("method"),
                    "gross_paise": paise(payment.get("gross_amount")), "discount_paise": paise(payment.get("discount_amount")),
                    "coupon_code": payment.get("coupon_code"), "car_count": payment.get("car_count"),
                    "subscription_ids": list(payment.get("subscription_ids") or [])},
        )

    # -- refund (cancel) --------------------------------------------------------------------------------------------

    async def refund(self, session, *, enrollment: dict, cancelled: list[dict], actor_id: str | None, reason: str | None = None) -> int:
        """One keyed event per cancelled car. Returns how many were recorded. Moves no money itself."""
        written = 0
        for sub in cancelled:
            sid = str(sub["_id"])
            online = sub.get("payment_method") == "online" and float(sub.get("amount_paid") or 0) > 0
            ledger = await self.db.society_payments.find_one({"subscription_ids": sid}, {"_id": 1}, sort=[("created_at", -1)], session=session)
            entity_id = str(ledger["_id"]) if ledger else f"sub:{sid}"
            event = await money_events.record_entity_event(
                self.db, session, ENTITY, entity_id, "refund_due" if online else "cancel",
                -paise(sub.get("amount_paid")) if online else 0, key=f"society_cancel:{sid}",
                actor={"id": actor_id, "role": "staff"} if actor_id else None,
                center_id=sub.get("service_center_id") or enrollment.get("service_center_id"), customer_id=sub.get("customer_id"),
                detail={"subscription_id": sid, "enrollment_id": str(enrollment["_id"]), "reason": (reason or "")[:200],
                        "mode": "online_refund_due" if online else "cash_with_manager"},
            )
            written += 1 if event else 0
        return written

    # -- mark washed ------------------------------------------------------------------------------------------------

    @staticmethod
    async def on_wash_marked(db, session, wash: dict) -> None:
        """HOOK — called inside the mark-washed transaction, once per car newly marked washed on a visit. `wash` =
        {visit_id, society_id, center_id, captain_id, date, vehicle_id, subscription_id, enrollment_id, customer_id, washed_at}.
        Accrues the admin's per-wash captain pay (services/captain_pay.py: commission captain → payroll bonus row, legacy wallet captain →
        keyed wallet credit, salary captain ₹0; nothing when no rate is set)."""
        from app.services import captain_pay

        await captain_pay.on_wash_marked(db, session, wash)

    @staticmethod
    async def on_wash_unmarked(db, session, wash: dict) -> None:
        """HOOK — a car that was marked washed earlier on the same visit was un-marked (a correction). Same shape as
        `on_wash_marked`; reverses what captain_pay accrued for that wash (once)."""
        from app.services import captain_pay

        await captain_pay.on_wash_unmarked(db, session, wash)

    async def mark_washed(
        self, *, attendance: dict, society: dict, captain_id: str, wanted: list[str], by_vehicle: dict[str, dict], session=None,
    ) -> dict:
        """ONE transaction: set the visit's washed cars to `wanted`, keep one wash record per car (`washes`: captain / center /
        visit ids), append a keyed event per newly washed car (and per un-marked one), call the hooks. A repeat of the same call
        changes nothing."""
        from app.services.customer_wallet_service import in_transaction
        from app.utils.timezone import now_ist

        att_id = attendance["_id"]
        before_ids = list(attendance.get("washed_vehicle_ids") or [])
        added = [v for v in wanted if v not in before_ids]
        removed = [v for v in before_ids if v not in wanted]

        def _wash(v: str, at) -> dict:
            sub = by_vehicle.get(v) or {}
            return {
                "visit_id": str(att_id), "society_id": str(society["_id"]), "center_id": society.get("service_center_id"),
                "captain_id": captain_id, "date": attendance.get("date"), "vehicle_id": v,
                "subscription_id": str(sub["_id"]) if sub.get("_id") else None, "enrollment_id": sub.get("enrollment_id"),
                "customer_id": sub.get("customer_id"), "washed_at": at,
            }

        async def _run(s):
            now = now_ist()
            update: dict = {"$set": {"washed_vehicle_ids": wanted, "washed_updated_at": now, "updated_at": now}}
            new_rows = [_wash(v, now) for v in added]
            if new_rows:
                update["$push"] = {"washes": {"$each": new_rows}}
            await self.db.society_attendance.update_one({"_id": att_id}, update, session=s)
            if removed:
                await self.db.society_attendance.update_one({"_id": att_id}, {"$pull": {"washes": {"vehicle_id": {"$in": removed}}}}, session=s)
            actor = {"id": captain_id, "role": "captain"}
            for row in new_rows:
                await money_events.record_entity_event(
                    self.db, s, ENTITY, f"wash:{att_id}", "wash", 0, key=f"society_wash:{att_id}:{row['vehicle_id']}", actor=actor,
                    center_id=row["center_id"], customer_id=row["customer_id"], captain_id=captain_id,
                    detail={k: row[k] for k in ("visit_id", "society_id", "date", "vehicle_id", "subscription_id", "enrollment_id")},
                )
                await self.on_wash_marked(self.db, s, row)
            for v in removed:
                row = _wash(v, now)
                await money_events.record_entity_event(
                    self.db, s, ENTITY, f"wash:{att_id}", "wash_removed", 0, key=f"society_wash_rm:{att_id}:{v}:{len(before_ids)}", actor=actor,
                    center_id=row["center_id"], customer_id=row["customer_id"], captain_id=captain_id,
                    detail={k: row[k] for k in ("visit_id", "society_id", "date", "vehicle_id", "subscription_id", "enrollment_id")},
                )
                await self.on_wash_unmarked(self.db, s, row)
            return {"added": added, "removed": removed}

        return await in_transaction(self.db, _run, session)
