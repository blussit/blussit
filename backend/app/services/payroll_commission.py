"""Commission engine (§7.13 D4–D8, D17). A completed booking earns its captain
a cut of `commission_base_paise` — a fixed percent (frozen on the booking at
first completion) or an amount set per booking, plus a hand-set override.
Posting is delta-keyed by a guarded revision on the booking (`cm:{booking}:{rev}`,
the same pattern as MoneyService.settle_captain_wallet), so completion, a later
edit, a refund, a delete/restore or a reassignment each post only the
difference.

PAID PAYROLL IS FROZEN (founder rule 2026-12-21, MONEY_SINGLE_SOURCE §6.3). The part of a
booking's commission that payroll has already covered (a settled amount, a settlement row or a
paid invoice line — see payroll_difference.paid_floor) is never touched by a sync: no delta, no
recovery, no reversal, no captain move. Anything ABOVE that floor keeps syncing automatically, so a
part-settled booking is not stuck. What the booking is now worth (`commission_paid_target_paise`)
is always kept current, so the gap to what was posted is visible as a Payroll Difference
(payroll_difference.payroll_difference_map) and an admin decides: `add_dated_entry` (one new row
dated today) or `ack_difference` (leave it)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from bson import ObjectId

from app.core.authz import ensure_own_center
from app.core.exceptions import BadRequestException, NotFoundException
from app.services import booking_money as bm
from app.services import captain_pay
from app.services import payroll_terms as pt
from app.services.customer_wallet_service import in_transaction
from app.services.payroll_base import PayrollBase, ist_day, rupees_text, share_of_paise, split_by_weight, today_ist
from app.services.payroll_difference import covered_floor, ledger_totals, payroll_difference_map, payroll_done_map

logger = logging.getLogger(__name__)


def pct_of(base_paise: int, percent: float) -> int:
    """percent of base, half-up to a whole paisa (the one shared rule — payroll_base.share_of_paise)."""
    return share_of_paise(base_paise, percent)


def cap_of(base_paise: int, max_percent: float) -> int:
    return int(base_paise * max_percent / 100 + 1e-9)


class CommissionMixin(PayrollBase):
    # ---------- the sync (called from every money / status path) ----------

    async def sync_commission(self, booking, session=None) -> dict | None:
        """Bring one booking's commission posting in step with its state.
        `booking` is a doc or an id. Idempotent; returns
        {booking_id, captain_id, target_paise, posted_paise, rows} when it
        changed anything, else None. Inside the caller's transaction when a
        session is given."""
        oid = booking.get("_id") if isinstance(booking, dict) else (ObjectId(str(booking)) if ObjectId.is_valid(str(booking or "")) else None)
        if oid is None:
            return None
        cfg = await self.settings(session)

        async def _do(s):
            return await self._sync_in(s, oid, cfg)

        try:
            return await in_transaction(self.db, _do, session)
        except BadRequestException:
            if session is not None:
                raise
            return await in_transaction(self.db, _do, None)  # a concurrent sync moved it first

    async def _sync_in(self, s, oid: ObjectId, cfg: dict) -> dict | None:
        b = await self.bookings.find_one({"_id": oid}, session=s)
        if not b:
            return None
        old_cid = b.get("commission_captain_id")
        posted = int(b.get("commission_posted_paise") or 0)
        completed = b.get("status") == "completed"
        if not completed and not old_cid:
            return None
        # Who earns it: the booking's captain; a manager-done job earns only for the
        # captain the manager named (D17).
        cid = old_cid if b.get("completed_by_role") == "manager" else b.get("captain_id")
        alive = completed and not b.get("is_deleted") and b.get("payment_status") not in ("refunded", "refund_due")
        captain = None
        eligible = False
        committed = False
        if cid and alive and ObjectId.is_valid(str(cid)):
            captain = await self.users.find_one(
                {"_id": ObjectId(cid), "role": "captain"}, {"pay": 1, "service_center_id": 1, "full_name": 1, "created_at": 1}, session=s,
            )
            if captain:
                committed = old_cid == cid and b.get("commission_mode_snapshot") in ("percent", "per_booking")
                legacy_stamp = b.get("captain_pay_mode") == "legacy" and b.get("captain_pay_mode_for") == cid
                eligible = (committed or pt.basis_of(captain) == "commission") and not (legacy_stamp and not committed)

        if not eligible and not old_cid:
            return None  # never earned commission, nothing to post or reverse
        base = bm.commission_base_paise(b) if eligible else 0
        target = 0
        state = "none"
        mode, rate = b.get("commission_mode_snapshot"), b.get("commission_rate_snapshot")
        plan_base, decided = 0, False
        set_fields: dict = {}
        unset_fields: dict = {}
        if eligible:
            if not committed:
                mode, rate = pt.commission_percent_at(captain, ist_day(b.get("completed_at")) or today_ist())
                set_fields.update({"commission_mode_snapshot": mode, "commission_rate_snapshot": rate})
                # reassigned: the old captain's override doesn't carry over — but one a manager set FOR the captain who earns it now does
                if old_cid and old_cid != cid and b.get("commission_override_captain_id") != cid:
                    unset_fields.update({
                        "commission_override_paise": "", "commission_override_percent": "", "commission_override_reason": "", "commission_plan_wash_paise": "",
                        "commission_override_captain_id": "",
                    })
                    b = {**b, "commission_override_paise": None, "commission_override_percent": None, "commission_plan_wash_paise": None}
            override_pct = b.get("commission_override_percent")
            override_paise = b.get("commission_override_paise")
            plan_base = bm.plan_covered_base_paise(b)
            wash = b.get("commission_plan_wash_paise")
            # A plan wash with no amount typed by hand earns the admin's rate for the services the plan covered (CaptainPay) — fixed
            # at the first sync so a later rate change never moves a wash that was already earned (or paid).
            default_wash = None
            if plan_base > 0 and wash is None and override_pct is None and override_paise is None:
                default_wash = b.get("commission_plan_wash_default_paise")
                if default_wash is None:
                    default_wash = await captain_pay.default_plan_wash_paise(self.db, b, s)
                    if default_wash is not None:
                        set_fields["commission_plan_wash_default_paise"] = int(default_wash)
            wash_eff = wash if wash is not None else default_wash
            decided = override_pct is not None or override_paise is not None
            if override_pct is not None:
                target = pct_of(base, float(override_pct))
                if target != override_paise:
                    set_fields["commission_override_paise"] = target
            elif override_paise is not None:
                target = int(override_paise)
            elif plan_base > 0:
                # A plan / pass-covered wash is never auto-computed (§7.14): the manager sets
                # its amount; the paid extras on the booking follow the captain's own rule.
                extras = max(0, base - plan_base)
                target = (pct_of(extras, float(rate or 0)) if mode == "percent" else 0) + int(wash_eff or 0)
            elif mode == "per_booking":
                target = 0
            else:
                target = pct_of(base, float(rate or 0))
            target = min(target, cap_of(base, cfg["max_commission_percent"]))
            waiting = (plan_base > 0 and wash_eff is None) or (plan_base <= 0 and mode == "per_booking")
            state = "pending" if (waiting and not decided) else "accrued"

        # (captain, delta, note, rule): rule says WHY the row exists — traceability for the accountant (Q1).
        ops: list[tuple[str, int, str, str]] = []
        number = b.get("booking_number")
        if old_cid and posted != 0 and (not eligible or old_cid != cid):
            ops.append((old_cid, -posted, f"Commission reversed — booking {number}", "reversal"))
            posted = 0
        rule = "override" if decided else ("plan_wash" if plan_base > 0 else "auto")
        if eligible and target - posted != 0:
            if posted == 0:
                how = f" ({float(rate):g}% of {rupees_text(base)})" if (mode == "percent" and not decided and plan_base <= 0 and rate) else (" (set by hand)" if decided else (" (plan wash rate)" if (plan_base > 0 and wash is None) else ""))
                note = f"Commission for booking {number}{how}"
            else:
                note = f"Booking {number} was edited — commission {rupees_text(posted)} → {rupees_text(target)}"
            ops.append((cid, target - posted, note, rule))
            posted = target

        # Extra / cut rows set by hand on this booking go with it when it stops earning.
        adj_ops = await self._adjustment_reversals(s, b, cid if eligible else None)

        # ---- paid payroll is frozen: only what is ABOVE what payroll already covered may move ----
        posted_before = int(b.get("commission_posted_paise") or 0)
        want_captain = None  # the captain who should earn it now, when the paid captain keeps the booking
        frozen = False
        floor = 0
        if (ops or adj_ops) and old_cid and posted_before != 0:
            done = (await payroll_done_map(self.db, [b], s)).get(str(oid)) or {}
            if done.get("done"):
                totals = (await ledger_totals(self.db, [str(oid)], s)).get(str(oid), {}).get(old_cid)
                floor = covered_floor(done, totals, old_cid)
                frozen = floor > 0
        if frozen:
            same_captain = bool(eligible and old_cid == cid)
            ops, adj_ops = [], []  # hand extras/cuts are part of what was paid; they are never reversed behind its back
            posted = posted_before
            if same_captain:
                if posted_before > floor:  # an unsettled remainder exists: it follows the booking, never below the floor
                    new_posted = max(target, floor)
                    if new_posted != posted_before:
                        ops.append((old_cid, new_posted - posted_before, f"Booking {number} was edited — commission {rupees_text(posted_before)} → {rupees_text(new_posted)}", rule))
                        posted = new_posted
            else:
                # Reassigned, deleted, refunded: the paid captain keeps what was covered; only the unsettled part is reversed.
                if posted_before > floor:
                    ops.append((old_cid, -(posted_before - floor), f"Commission reversed — booking {number}", "reversal"))
                    posted = floor
                if eligible:
                    want_captain = cid  # a Payroll Difference item for the captain who should earn it now
                set_fields, unset_fields = {}, {}
            logger.info(
                "Payroll already paid for booking %s — commission target %s paise, posted %s, paid floor %s: nothing above the floor moved automatically",
                oid, target, posted, floor,
            )
        fields = {"commission_base_paise": base, "commission_paid_target_paise": target, "commission_posted_paise": posted}
        if frozen:
            if want_captain:
                fields["commission_target_captain_id"] = want_captain
        else:
            fields["commission_state"] = state
            if eligible:
                fields["commission_captain_id"] = cid
                mirror = int((b.get("commission_settled_by") or {}).get(cid, 0))  # §7.14: this captain's settled amount
                if mirror != int(b.get("commission_settled_paise") or 0):
                    fields["commission_settled_paise"] = mirror
            if b.get("commission_target_captain_id"):
                unset_fields = {**unset_fields, "commission_target_captain_id": ""}
        changed = {k: v for k, v in fields.items() if b.get(k) != v}
        changed.update({k: v for k, v in set_fields.items() if b.get(k) != v})
        if frozen and not want_captain and b.get("commission_target_captain_id"):
            unset_fields = {**unset_fields, "commission_target_captain_id": ""}
        if not ops and not adj_ops and not changed and not unset_fields:
            return None
        rev0 = int(b.get("commission_rev") or 0)
        new_rev = rev0 + len(ops) + (1 if adj_ops else 0)
        update: dict = {"$set": {**changed, "commission_rev": new_rev, "updated_at": datetime.now(timezone.utc)}}
        if unset_fields:
            update["$unset"] = unset_fields
        done_w = await self.bookings.update_one({"_id": oid, "commission_rev": b.get("commission_rev")}, update, session=s)
        if not done_w.modified_count:
            raise BadRequestException("The booking just changed — try again.")
        rows = []
        trace = {
            "corr": f"mr{int(b.get('money_rev') or 0)}", "base_paise": int(base or b.get("commission_base_paise") or 0),
            "rate_percent": rate if mode == "percent" else None, "mode": mode, "event_day": ist_day(b.get("completed_at")),
        }
        if not trace["event_day"]:
            trace.pop("event_day")  # never store null: a row without one falls back to its posting day in the month figures
        for i, (cap_id, delta, note, why) in enumerate(ops, start=1):
            center = await self._center_of_captain(cap_id, captain if cap_id == cid else None, s)
            row = await self.post({
                "captain_id": cap_id, "service_center_id": center, "kind": "commission", "amount_paise": delta, "booking_id": str(oid),
                "booking_number": number, "key": f"cm:{oid}:{rev0 + i}", "note": note, "rule": why, **trace,
                "actor_id": None, "actor_name": "System", "actor_role": "system",
            }, session=s)
            rows.append(row)
        for cap_id, delta in adj_ops:
            center = await self._center_of_captain(cap_id, None, s)
            await self.post({
                "captain_id": cap_id, "service_center_id": center, "kind": "commission_adjust", "amount_paise": delta, "booking_id": str(oid),
                "booking_number": number, "key": f"cmadj:{oid}:{cap_id}:{new_rev}", "note": f"Extra / cut reversed — booking {number}",
                "rule": "reversal", **trace, "actor_id": None, "actor_name": "System", "actor_role": "system",
            }, session=s)
        await captain_pay.note_plan_wash_rows(self.db, s, b, rows)  # one keyed captain_pay event per plan-wash row (history)
        result = {"booking_id": str(oid), "captain_id": cid, "target_paise": target, "posted_paise": posted, "rows": len(rows) + len(adj_ops)}
        if frozen:
            held_back = (target if (eligible and not want_captain) else 0) - posted + (target if want_captain else 0)
            result.update({"frozen": held_back != 0, "paid_floor_paise": floor, "difference_paise": held_back, "captain_id": old_cid or cid})
        return result

    async def _center_of_captain(self, captain_id: str, captain: dict | None, session) -> str | None:
        if captain is None and ObjectId.is_valid(str(captain_id or "")):
            captain = await self.users.find_one({"_id": ObjectId(captain_id)}, {"service_center_id": 1}, session=session)
        return (captain or {}).get("service_center_id")

    async def _adjustment_reversals(self, s, b: dict, keep_captain: str | None) -> list[tuple[str, int]]:
        """Net commission_extra / commission_cut rows on this booking for every
        captain that should no longer carry them."""
        rows = await self.ledger.aggregate([
            {"$match": {"booking_id": str(b["_id"]), "kind": "commission_adjust"}},
            {"$group": {"_id": "$captain_id", "paise": {"$sum": "$amount_paise"}}},
        ], session=s).to_list(length=10)
        return [(r["_id"], -int(r["paise"])) for r in rows if int(r["paise"] or 0) != 0 and r["_id"] != keep_captain]

    # ---------- reading one booking's commission ----------

    async def booking_commission_row(self, b: dict, cfg: dict | None = None) -> dict:
        cfg = cfg or await self.settings()
        base = int(b.get("commission_base_paise") if b.get("commission_base_paise") is not None else bm.commission_base_paise(b))
        posted = int(b.get("commission_posted_paise") or 0)
        adj = 0
        rows = await self.ledger.aggregate([
            {"$match": {"booking_id": str(b["_id"]), "kind": "commission_adjust", "captain_id": b.get("commission_captain_id")}},
            {"$group": {"_id": None, "paise": {"$sum": "$amount_paise"}}},
        ]).to_list(length=1)
        if rows:
            adj = int(rows[0]["paise"] or 0)
        mode = b.get("commission_mode_snapshot")
        plan_base = bm.plan_covered_base_paise(b)
        wash = b.get("commission_plan_wash_paise")
        decided = b.get("commission_override_paise") is not None or b.get("commission_override_percent") is not None
        return {
            "id": str(b["_id"]), "booking_id": str(b["_id"]), "booking_number": b.get("booking_number"),
            "completed_at": b.get("completed_at").isoformat() if hasattr(b.get("completed_at"), "isoformat") else None,
            "customer_name": b.get("customer_name"), "vehicle_type": b.get("vehicle_label") or b.get("vehicle_type"), "service_name": b.get("service_name"),
            "base_paise": base, "rate_percent": b.get("commission_rate_snapshot"), "mode": mode,
            "amount_paise": posted + adj, "auto_paise": posted, "adjustments_paise": adj,
            "edited": decided or wash is not None,
            "not_set": b.get("commission_state") == "pending",
            "plan_covered": plan_base > 0, "plan_base_paise": plan_base,
            "plan_wash_paise": wash if wash is not None else b.get("commission_plan_wash_default_paise"),
            "plan_wash_source": "hand" if wash is not None else ("rate" if b.get("commission_plan_wash_default_paise") is not None else None),
            "max_paise": cap_of(base, cfg["max_commission_percent"]), "max_percent": cfg["max_commission_percent"],
            "reason": b.get("commission_override_reason"),
            "captain_id": b.get("commission_captain_id"),
        }

    # ---------- set one booking's commission by hand ----------

    async def set_booking_commission(self, booking_id: str, amount_paise: int | None, percent: float | None, reason: str, actor) -> dict:
        if not ObjectId.is_valid(booking_id or ""):
            raise NotFoundException("Booking not found")
        b = await self.bookings.find_one({"_id": ObjectId(booking_id), "is_deleted": {"$ne": True}})
        if not b:
            raise NotFoundException("Booking not found")
        ensure_own_center(actor.role, actor.service_center_id, b.get("service_center_id"))
        if b.get("status") != "completed":
            raise BadRequestException("Commission is set once the job is completed.")
        cid = b.get("commission_captain_id") if b.get("completed_by_role") == "manager" else b.get("captain_id")
        captain = await self.users.find_one({"_id": ObjectId(cid), "role": "captain"}) if cid and ObjectId.is_valid(str(cid)) else None
        if not captain:
            raise BadRequestException("This job has no captain to pay a commission to.")
        if pt.basis_of(captain) != "commission" and not (b.get("commission_captain_id") == cid and b.get("commission_mode_snapshot")):
            raise BadRequestException(f"{captain.get('full_name') or 'This captain'} isn't on commission — set their pay terms to commission first.")
        cfg = await self.settings()
        base = bm.commission_base_paise(b)
        cap = cap_of(base, cfg["max_commission_percent"])
        plan_base = bm.plan_covered_base_paise(b)
        extras_auto = 0
        if plan_base > 0:
            # The amount is for the plan-covered WASH; paid extras follow the captain's rule (§7.14).
            mode_now, rate_now = b.get("commission_mode_snapshot"), b.get("commission_rate_snapshot")
            if not mode_now:
                mode_now, rate_now = pt.commission_percent_at(captain, ist_day(b.get("completed_at")) or today_ist())
            extras_auto = pct_of(max(0, base - plan_base), float(rate_now or 0)) if mode_now == "percent" else 0
            target = int(amount_paise) if amount_paise is not None else pct_of(plan_base, float(percent))
            cap_target = target + extras_auto
        else:
            target = int(amount_paise) if amount_paise is not None else pct_of(base, float(percent))
            cap_target = target
        adj = int((await self.ledger.aggregate([
            {"$match": {"booking_id": booking_id, "kind": "commission_adjust", "captain_id": cid}},
            {"$group": {"_id": None, "paise": {"$sum": "$amount_paise"}}},
        ]).to_list(length=1) or [{"paise": 0}])[0]["paise"] or 0)
        if cap_target + adj > cap:
            raise BadRequestException(self.cap_message(cfg["max_commission_percent"], cap, base, "booking"))
        who = await self.actor_info(actor)
        before = {"posted_paise": int(b.get("commission_posted_paise") or 0), "override_paise": b.get("commission_override_paise"), "plan_wash_paise": b.get("commission_plan_wash_paise")}

        async def _do(s):
            fresh = await self.bookings.find_one({"_id": b["_id"]}, session=s)
            if fresh.get("status") != "completed" or fresh.get("is_deleted"):
                raise BadRequestException("This booking just changed — refresh and try again.")
            sets = {
                "commission_override_reason": reason, "commission_override_by": who["id"], "commission_override_at": datetime.now(timezone.utc),
                "commission_override_captain_id": cid,  # whose amount this is: it survives a reassignment only for him
            }
            update: dict = {"$set": sets}
            if plan_base > 0:
                sets["commission_plan_wash_paise"] = target
                update["$unset"] = {"commission_override_percent": "", "commission_override_paise": ""}
            else:
                sets["commission_override_paise"] = target
                if percent is not None:
                    sets["commission_override_percent"] = float(percent)
                else:
                    update["$unset"] = {"commission_override_percent": ""}
            # The booking's commission captain is NEVER overwritten here: rows already posted (and perhaps paid) belong to the captain
            # they were posted for. A reassigned booking is first brought level by the normal sync (the old captain's unpaid part is
            # reversed, what was paid stays his, the new captain's amount becomes a Payroll Difference) and only then does the hand-set
            # amount apply to the captain who earns it now.
            if fresh.get("commission_captain_id") and fresh.get("commission_captain_id") != cid:
                await self._sync_in(s, b["_id"], cfg)
            await self.bookings.update_one({"_id": b["_id"]}, update, session=s)
            return await self._sync_in(s, b["_id"], cfg)

        result = await in_transaction(self.db, _do, None)
        after = await self.bookings.find_one({"_id": b["_id"]})
        center = captain.get("service_center_id")
        await self.audit(who, "PAYROLL_COMMISSION_SET", booking_id, {
            "captain_id": cid, "reason": reason, "base_paise": base, "before": before,
            "after": {"posted_paise": int(after.get("commission_posted_paise") or 0), "override_paise": target, "percent": percent, "plan_wash": plan_base > 0},
        }, center)
        if base > 0 and target * 100 / base > cfg["commission_alert_percent"]:
            await self.notify_admins(
                "High commission set",
                f"{captain.get('full_name')} — booking {b.get('booking_number')}: {rupees_text(target)} is {target * 100 / base:.0f}% of {rupees_text(base)} "
                f"(set by {who['name']}). Reason: {reason}",
                booking_id,
            )
        diff = (await payroll_difference_map(self.db, [after])).get(booking_id) or {}
        needs = bool(diff.get("done") and diff.get("difference_paise") and not diff.get("acked"))
        out = {**await self.booking_commission_row(after, cfg), "synced": bool(result) and not needs}
        if needs:
            # Payroll was already paid for this booking: the new amount is saved on the booking but NOT posted.
            out.update({
                "needs_dated_entry": True, "difference_paise": int(diff["difference_paise"]),
                "message": "Payroll was already paid for this booking, so nothing was changed in the captain's pay. "
                           "Add A Dated Entry to pay or recover the difference, or leave payroll as it is.",
            })
        return out

    # ---------- manager-done jobs (D17) ----------

    async def validate_done_job_commission(
        self, center_id: str, captain_id: str | None, amount_paise: int | None, default_captain_id: str | None = None,
    ) -> dict | None:
        """Checks a manager's "who washed it, and what do they earn" before the
        job is written (founder 2026-11-23: a RUPEE amount, ≤ the cap of the job's
        value, self-operated centers only). Returns {captain_id, captain,
        amount_paise, cfg} or None when nothing accrues (no captain, or a
        franchise center where the partner pays captains)."""
        center = await self.center_of(center_id)
        franchise = (self.operation_of(center).get("type") or "self_operated") == "franchise"
        if franchise:
            if amount_paise is not None:
                raise BadRequestException("Commission is managed by the franchise partner at this center.")
            return None
        cid = captain_id or (default_captain_id if amount_paise is not None else None)
        if not cid:
            if amount_paise is not None:
                raise BadRequestException("Pick the captain who did this job to record their commission.")
            return None
        captain = await self.users.find_one({"_id": ObjectId(cid), "role": "captain", "is_deleted": {"$ne": True}}) if ObjectId.is_valid(str(cid)) else None
        if not captain or captain.get("service_center_id") != center_id:
            raise BadRequestException("That captain isn't part of this service center.")
        cfg = await self.settings()
        if amount_paise is not None and pt.basis_of(captain) != "commission":
            raise BadRequestException(f"{captain.get('full_name')} isn't paid by commission — leave the commission empty.")
        return {"captain_id": str(cid), "captain": captain, "amount_paise": amount_paise, "cfg": cfg}

    @staticmethod
    def cap_message(max_percent: float, cap_paise: int, base_paise: int, what: str = "job") -> str:
        return f"Commission can't be more than {max_percent:g}% ({rupees_text(cap_paise)}) of this {rupees_text(base_paise)} {what}."

    def done_job_fields(self, spec: dict, cars: list[dict]) -> dict[str, dict]:
        """{car id: booking fields} recording the named captain and the commission
        amount the manager typed (an override), split over the cars by value."""
        out: dict[str, dict] = {}
        bases = [bm.commission_base_paise(c) for c in cars]
        amounts: list[int] = [0] * len(cars)
        if spec["amount_paise"] is not None:
            max_percent = spec["cfg"]["max_commission_percent"]
            caps = [cap_of(base, max_percent) for base in bases]
            if int(spec["amount_paise"]) > sum(caps):
                raise BadRequestException(self.cap_message(max_percent, sum(caps), sum(bases)))
            amounts = split_by_weight(int(spec["amount_paise"]), bases, caps)
        for i, car in enumerate(cars):
            fields: dict = {"commission_captain_id": spec["captain_id"]}
            if spec["amount_paise"] is not None:
                fields["commission_override_paise"] = int(amounts[i] or 0)
                fields["commission_override_reason"] = "Set when the manager recorded the job"
            out[str(car["_id"])] = fields
        return out

    async def apply_done_job_commission(self, spec: dict, booking_ids: list[str], session=None) -> None:
        """A manager-LOGGED job: stamp the captain + override on the finished
        cars and sync their commission, one transaction per car — or, with the caller's `session`, inside the
        caller's own transaction (the logged job's discount, tip and commission commit together)."""
        cars = [c for c in [await self.bookings.find_one({"_id": ObjectId(i)}, session=session) for i in booking_ids] if c]
        fields_by_id = self.done_job_fields(spec, cars)
        cfg = spec["cfg"]
        for car in cars:
            cid = str(car["_id"])

            async def _do(s, cid=cid, car=car):
                await self.bookings.update_one({"_id": car["_id"]}, {"$set": fields_by_id[cid]}, session=s)
                return await self._sync_in(s, car["_id"], cfg)

            await in_transaction(self.db, _do, session)
