"""
Captain cash mismatches: the cash a captain is recorded as holding (`captain_cash_collected`, the figure behind the
manager's "Take Cash") against what the booking actually received (`amount_paid`).

The case (2026-12-20): a job was completed and the captain was recorded as taking ₹1,809; on the spot the customer
paid ₹1,800 (the captain gave a ₹9 discount), and an admin then recorded the ₹9 as a discount on the service only
(no wallet credit). The booking received ₹1,800, but the captain stayed recorded as holding ₹1,809.

One place holds the rules, used by BOTH the admin screen (`/payroll/captain-cash/*`) and the repair script
(`app/scripts/reconcile_captain_due.py`):

  * `scan`  — reads only. Every completed, captain-done booking where the recorded cash is above what was received,
    sorted into "fixable" and "needs a decision":
      - the customer was already credited the difference in wallet money → the books are consistent as they stand;
      - the manager already took (some of) that cash → it is no longer the captain's to correct;
  * `correct_booking` — the one guarded write: the captain's held cash (and the cash-method split) drop to what was
    received, the captain's own pay wallet follows (MoneyService.settle_captain_wallet — what he owes / is owed moves
    with the cash he really holds), and nothing else: no customer wallet, no totals, no discounts report.
  * `CaptainCashReconcileService.apply` — the admin's explicit selection, re-checked against the CURRENT booking at
    the moment of the click, idempotent, one booking at a time.

A second, wider mismatch is handled by the same screen (founder, 2026-12-20 — the Finance vs Analytics ₹76 gap): a
booking whose money RECEIVED by method (`paid_cash + paid_online`, what Finance counts) is above what the booking actually
received (`amount_paid`, what its bill after discounts allows), with no wallet credit and no refund flag against it — a
discount that was recorded after the money was, so the customer simply gave less at the door. `correct_received` takes the
excess off `paid_cash` (never online money — that is a refund to decide), leaving everything else alone. New discounts keep
the two equal by themselves (MoneyService.on_price_change); this repairs the bookings written before that.

NOT a boot task and never imported by startup: it runs only when an admin presses the button (or someone runs the
script).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.exceptions import ConflictException
from app.models.enums import BookingStatus
from app.services import booking_money as bm
from app.services.booking_money import EPSILON, r2


def inr(value: float) -> str:
    """₹1,809 / ₹1,809.50 — whole rupees stay whole."""
    value = r2(value)
    return f"₹{value:,.0f}" if abs(value - round(value)) < EPSILON else f"₹{value:,.2f}"


def unreturned(booking: dict) -> float:
    """Cash the captain still holds for this booking (not yet handed in to the business)."""
    held = bm.captain_cash_held(booking)
    return r2(held - min(held, r2(booking.get("captain_cash_returned"))))


async def _still_in_wallet(db: AsyncIOMotorDatabase, booking: dict, linked: float) -> float:
    """What of `linked` (the credits posted against the booking) is still in the customer's wallet: capped by the customer's CURRENT
    balance, so a credit an admin already took back with an unlinked adjustment no longer reads 'already credited'. Only asked
    when a credit row exists, so it costs nothing for a clean booking."""
    if linked <= EPSILON or not booking.get("customer_id"):
        return r2(linked)
    wallet = await db.customer_wallets.find_one({"customer_id": str(booking["customer_id"])}, {"balance": 1})
    from app.services.money_invariants import remaining_wallet_credit

    return remaining_wallet_credit(linked, float((wallet or {}).get("balance") or 0))


async def wallet_credit_for(db: AsyncIOMotorDatabase, booking_id: str, booking: dict | None = None) -> float:
    """Wallet money the customer was given back for this booking when its price went down (and is still in the wallet)."""
    total = 0.0
    async for row in db.customer_wallet_ledger.find({"booking_id": booking_id, "key": {"$regex": f"^price:{booking_id}:"}}, {"amount": 1}):
        total += float(row.get("amount") or 0)
    return await _still_in_wallet(db, booking, r2(total)) if booking is not None else r2(total)


def raw_over(booking: dict) -> float:
    """How much more cash the booking is recorded as held by its captain than the booking received (0 = consistent)."""
    if bm.captain_wallet_exempt(booking) or booking.get("status") != BookingStatus.COMPLETED.value:
        return 0.0
    return r2(max(0.0, bm.captain_cash_held(booking) - bm.amount_paid_of(booking)))


def stale_over(booking: dict) -> float:
    """`raw_over`, limited to the cash the captain still holds — what a repair may take off his figure."""
    over = raw_over(booking)
    if over <= EPSILON:
        return 0.0
    left = unreturned(booking)
    return r2(max(0.0, min(over, left))) if left > EPSILON else 0.0


async def correct_booking(db: AsyncIOMotorDatabase, booking: dict, over: float, *, actor: dict | None = None, via: str = "admin", session=None) -> dict:
    """Take `over` off the cash this booking's captain is recorded as holding. Guarded on the exact values read, so a
    booking that changed in between is left alone ({"ok": False}). With an `actor` the correction also leaves a history
    row and an audit entry. ONE transaction (or the caller's, via `session`): the booking write, its ledger event, the captain
    wallet following it, the history row and the audit entry stand or fall together — nothing is swallowed. Returns
    {"ok", "held_before", "held_after"}."""
    from app.services.money_service import MoneyService, received_by_method

    booking_id = str(booking["_id"])
    held_before = bm.captain_cash_held(booking)
    held_after = r2(held_before - over)
    cash_in, online_in = received_by_method(booking)
    if booking.get("paid_cash") is None and booking.get("paid_online") is None:
        cash_in = held_before
    # A discount made after 2026-12-20 already took its share off the by-method received money (received == the bill);
    # an older one did not. Cut the cash split only by what is STILL above the received amount — never twice.
    still_above_bill = r2(max(0.0, cash_in + online_in - bm.amount_paid_of(booking)))
    cash_cut = r2(min(over, still_above_bill))
    guard: dict = {"_id": booking["_id"], "status": BookingStatus.COMPLETED.value}
    # every money field the new values were computed from: a tip or payment landing between the read and the write conflicts
    for field in ("captain_cash_collected", "captain_cash_returned", "paid_cash", "paid_online", "amount_paid", "money_rev"):
        guard[field] = booking.get(field) if booking.get(field) is not None else {"$in": [None]}
    now = datetime.now(timezone.utc)
    marker = {"at": now, "was": held_before, "now": held_after, "script": via}
    if actor:
        marker["by"] = actor.get("id")
    from app.services import money_events
    from app.services.customer_wallet_service import in_transaction

    async def _write(s):
        res = await db.bookings.update_one(guard, {
            "$set": {
                "captain_cash_collected": held_after, "paid_cash": r2(max(0.0, cash_in - cash_cut)), "paid_online": online_in,
                "captain_cash_reconciled": marker, "updated_at": now,
            },
            "$inc": {"money_rev": 1},
        }, session=s)
        if not res.matched_count:
            return res
        await money_events.record_write(db, s, booking, booking_id, "legacy_correction", actor=actor, detail={"source": "legacy_correction", "via": via})
        await MoneyService(db).settle_captain_wallet([booking_id], session=s)  # the captain wallet follows, in the same transaction
        if actor:
            note = f"Captain cash corrected from {inr(held_before)} to {inr(held_after)} — on-the-spot discount of {inr(over)}"
            from app.repositories.booking_repository import BookingStatusHistoryRepository
            from app.services.audit_service import AuditService

            await BookingStatusHistoryRepository(db).create(
                {"booking_id": booking_id, "status": BookingStatus.COMPLETED.value, "changed_by": actor.get("id"), "note": note}, session=s,
            )
            await AuditService(db).log_action(
                actor.get("id"), actor.get("role"), "CAPTAIN_CASH_RECONCILED", "payroll", booking_id,
                {"booking_number": booking.get("booking_number"), "captain_id": booking.get("captain_id"), "was": held_before, "now": held_after,
                 "difference": over, "via": via},
                service_center_id=booking.get("service_center_id"), session=s,
            )
        return res

    hit = await in_transaction(db, _write, session)
    if not hit.matched_count:
        return {"ok": False, "held_before": held_before, "held_after": held_after}
    return {"ok": True, "held_before": held_before, "held_after": held_after}


async def correct_handed_in(db: AsyncIOMotorDatabase, booking: dict, over: float, *, actor: dict, session=None) -> dict:
    """Admin-approved 'Correct Cash To ₹X' for a booking whose cash was recorded, handed in and receipted ABOVE what the customer
    really paid (a discount was added afterwards just to make the counts match — nobody ever received it). Lowers, in ONE
    transaction: `paid_cash`, `captain_cash_collected`, `captain_cash_returned` (by the part that was already handed in) and that
    booking's allocation on the cash receipt(s) (the receipt keeps its row, with a `corrections` entry). The captain's wallet posts
    the collection delta and the receipt delta together, so its balance does not change by a rupee — nobody is credited. Never the
    customer wallet, never payroll, never `payments[]` (history). Guarded on every money field read."""
    from app.services.money_service import MoneyService
    from app.services.payroll_service import PayrollService

    booking_id = str(booking["_id"])
    held = bm.captain_cash_held(booking)
    returned = r2(booking.get("captain_cash_returned"))
    cash_in = r2(booking.get("paid_cash"))
    if over <= EPSILON or held + EPSILON < over or cash_in + EPSILON < over:
        return {"ok": False}
    after_held = r2(held - over)
    returned_cut = r2(max(0.0, returned - after_held))  # the part of the surplus that was already handed in
    payroll = PayrollService(db)
    if returned_cut > EPSILON:
        available = sum(r["amount_paise"] for r in await payroll.hand_in_allocations(booking_id, session))
        if available < round(returned_cut * 100):
            return {"ok": False, "message": "The Cash Receipt For This Booking Is Void Or Was Set Against A Payment — Check It In Captain Pay, Then Decide."}
    guard: dict = {"_id": booking["_id"], "status": BookingStatus.COMPLETED.value}
    for field in ("captain_cash_collected", "captain_cash_returned", "paid_cash", "paid_online", "amount_paid", "money_rev"):
        guard[field] = booking.get(field) if booking.get(field) is not None else {"$in": [None]}
    now = datetime.now(timezone.utc)
    who = await payroll.actor_info(_ActorRef(actor))
    from app.services import money_events
    from app.services.customer_wallet_service import in_transaction

    async def _write(s):
        res = await db.bookings.update_one(guard, {
            "$set": {"paid_cash": r2(cash_in - over), "captain_cash_collected": after_held,
                     "captain_cash_returned": r2(returned - returned_cut), "updated_at": now},
            "$inc": {"money_rev": 1},
        }, session=s)
        if not res.matched_count:
            return res
        await money_events.record_write(db, s, booking, booking_id, "legacy_correction", actor=actor, detail={"source": "legacy_correction", "code": "D1", "handed_in_cut": returned_cut})
        if returned_cut > EPSILON:
            lowered = await payroll.lower_hand_in(s, booking_id, round(returned_cut * 100), who, "Discount was never received — correcting the recorded cash")
            if lowered < round(returned_cut * 100):
                raise ConflictException("The cash receipt changed while you were looking — check again.")
        await MoneyService(db).settle_captain_wallet([booking_id], session=s)  # the collection delta; the receipt delta is already in
        note = (f"Cash corrected from {inr(held)} to {inr(after_held)} — the {inr(over)} discount was never received, so the captain's "
                f"hand-in and its receipt come down too; his wallet balance does not change")
        from app.repositories.booking_repository import BookingStatusHistoryRepository
        from app.services.audit_service import AuditService

        await BookingStatusHistoryRepository(db).create(
            {"booking_id": booking_id, "status": BookingStatus.COMPLETED.value, "changed_by": actor.get("id"), "note": note}, session=s,
        )
        await AuditService(db).log_action(
            actor.get("id"), actor.get("role"), "CAPTAIN_CASH_CORRECTED", "payroll", booking_id,
            {"booking_number": booking.get("booking_number"), "captain_id": booking.get("captain_id"), "was": held, "now": after_held,
             "difference": r2(over), "handed_in_cut": returned_cut},
            service_center_id=booking.get("service_center_id"), session=s,
        )
        return res

    hit = await in_transaction(db, _write, session)
    if not hit.matched_count:
        return {"ok": False}
    return {"ok": True, "was": held, "now": after_held, "handed_in_cut": returned_cut}


class _ActorRef:
    """The few attributes `PayrollService.actor_info` reads off a CurrentUser."""

    def __init__(self, actor: dict):
        self.id, self.role = actor.get("id"), actor.get("role")


def raw_received_above_bill(booking: dict) -> float:
    """How much more the by-method received money (what Finance counts) is than the booking's received amount (0 =
    consistent; legacy bookings without the split can't differ)."""
    if booking.get("status") in (BookingStatus.CANCELLED.value,) or booking.get("is_deleted"):
        return 0.0
    if booking.get("paid_cash") is None and booking.get("paid_online") is None:
        return 0.0
    from app.services.money_service import received_by_method

    cash_in, online_in = received_by_method(booking)
    return r2(max(0.0, cash_in + online_in - bm.amount_paid_of(booking)))


async def correct_received(db: AsyncIOMotorDatabase, booking: dict, over: float, *, actor: dict | None = None, via: str = "admin", session=None,
                           allow_online: bool = False) -> dict:
    """Take `over` off the CASH the booking is recorded as having received, so received == its bill. Guarded on the exact
    money fields read; nothing else is touched (no wallet, no totals, no captain figure, no discount record).

    `allow_online` (an admin-approved Legacy Correction only): when the cash cannot cover `over`, the rest comes off the ONLINE
    figure — but only if no paid gateway order names the booking (so the online money was only typed by staff). That is
    re-verified inside the transaction, so it can never cut money the gateway really took."""
    from app.services.money_service import received_by_method

    booking_id = str(booking["_id"])
    cash_in, online_in = received_by_method(booking)
    online_cut = 0.0
    if allow_online:
        online_cut = r2(max(0.0, over - cash_in))
    elif over > cash_in + EPSILON:
        return {"ok": False, "was": r2(cash_in + online_in), "now": r2(cash_in + online_in)}
    cash_after = r2(cash_in - (over - online_cut))
    online_after = r2(online_in - online_cut)
    guard: dict = {"_id": booking["_id"]}
    for field in ("paid_cash", "paid_online", "amount_paid", "money_rev"):
        guard[field] = booking.get(field) if booking.get(field) is not None else {"$in": [None]}
    now = datetime.now(timezone.utc)
    marker = {"at": now, "was": r2(cash_in + online_in), "now": r2(cash_after + online_after), "script": via}
    if actor:
        marker["by"] = actor.get("id")
    from app.services import money_events
    from app.services.customer_wallet_service import in_transaction

    async def _write(s):
        if online_cut > EPSILON:
            from app.core.exceptions import BadRequestException

            paid_orders = await db.payment_orders.count_documents(
                {"status": "paid", "$or": [{"booking_id": booking_id}, {"booking_ids": booking_id}]}, limit=1, session=s,
            )
            if paid_orders:
                raise BadRequestException("A Paid Gateway Order Exists For This Booking — The Online Amount Can't Be Lowered Here.")
        res = await db.bookings.update_one(guard, {
            "$set": {"paid_cash": cash_after, "paid_online": online_after, "received_reconciled": marker, "updated_at": now},
            "$inc": {"money_rev": 1},
        }, session=s)
        if not res.matched_count:
            return res
        await money_events.record_write(db, s, booking, booking_id, "legacy_correction", actor=actor, detail={"source": "legacy_correction", "via": via})
        if actor:
            note = (f"Received money corrected from {inr(cash_in + online_in)} to {inr(cash_after + online_after)} — "
                    + ("the online amount had no gateway payment behind it" if online_cut > EPSILON else f"a discount of {inr(over)} was recorded after payment"))
            from app.repositories.booking_repository import BookingStatusHistoryRepository
            from app.services.audit_service import AuditService

            await BookingStatusHistoryRepository(db).create(
                {"booking_id": booking_id, "status": booking.get("status") or BookingStatus.COMPLETED.value, "changed_by": actor.get("id"), "note": note}, session=s,
            )
            await AuditService(db).log_action(
                actor.get("id"), actor.get("role"), "RECEIVED_RECONCILED", "payroll", booking_id,
                {"booking_number": booking.get("booking_number"), "was": r2(cash_in + online_in), "now": r2(cash_after + online_after), "difference": over, "via": via, "online_lowered": online_cut},
                service_center_id=booking.get("service_center_id"), session=s,
            )
        return res

    hit = await in_transaction(db, _write, session)
    if not hit.matched_count:
        return {"ok": False, "was": r2(cash_in + online_in), "now": r2(cash_after + online_after)}
    return {"ok": True, "was": r2(cash_in + online_in), "now": r2(cash_after + online_after)}


async def wallet_money_for(db: AsyncIOMotorDatabase, booking_id: str, booking: dict | None = None) -> float:
    """Wallet credit posted against this booking (an overpayment held for the customer, or a price-drop refund) that is still
    in the customer's wallet."""
    total = 0.0
    async for row in db.customer_wallet_ledger.find(
        {"booking_id": booking_id, "key": {"$regex": f"^(over:|price:{booking_id}:)"}}, {"amount": 1},
    ):
        total += float(row.get("amount") or 0)
    return await _still_in_wallet(db, booking, r2(total)) if booking is not None else r2(total)


def _row(booking: dict, over: float) -> dict:
    held = bm.captain_cash_held(booking)
    return {
        "booking_id": str(booking["_id"]), "booking_number": booking.get("booking_number"),
        "captain_id": booking.get("captain_id"), "service_center_id": booking.get("service_center_id"),
        "total": bm.total_of(booking), "received": bm.amount_paid_of(booking),
        "held_before": held, "held_after": r2(held - over), "difference": over, "kind": "captain_cash",
    }


def _received_row(booking: dict, over: float) -> dict:
    from app.services.money_service import received_by_method

    cash_in, online_in = received_by_method(booking)
    recorded = r2(cash_in + online_in)
    return {
        "booking_id": str(booking["_id"]), "booking_number": booking.get("booking_number"),
        "captain_id": booking.get("captain_id"), "service_center_id": booking.get("service_center_id"),
        "total": bm.total_of(booking), "received": bm.amount_paid_of(booking),
        # The same columns as a captain-cash row: "Captain Holds" reads as the money recorded as received.
        "held_before": recorded, "held_after": r2(recorded - over), "difference": over, "kind": "received_above_bill",
    }


def scope_of(actor: dict | None) -> list[str] | None:
    """The centers an actor may see money for: None = all (an admin, or a supervisor with no center restriction), a list = only
    those (a manager: his own center; a restricted supervisor: his scope). Anyone else: nothing."""
    if not actor or actor.get("role") == "admin":
        return None
    if actor.get("role") == "manager":
        return [actor["center"]] if actor.get("center") else []
    if actor.get("role") == "supervisor":
        scope = actor.get("center_scope")
        return None if scope is None else [str(c) for c in scope]
    return []


class CaptainCashReconcileService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db

    async def _classify(self, booking: dict) -> tuple[str, dict]:
        """("fixable" | "decide" | "fine", row). The strict rules of the admin screen: only a clean case is fixable."""
        over = raw_over(booking)
        if over <= EPSILON:
            return "fine", _row(booking, 0.0)
        row = _row(booking, over)
        credited = await wallet_credit_for(self.db, str(booking["_id"]), booking)
        if credited > EPSILON:
            row.update(
                wallet_credit=credited, reason="wallet_credited",
                reason_text=f"The Customer Still Has {inr(credited)} In Their Wallet For This Booking. Take It Back From Their Wallet Or Leave It.",
            )
            return "decide", row
        left = unreturned(booking)
        if left + EPSILON < over:
            row.update(
                reason="cash_taken",
                reason_text="The Manager Already Took This Cash." if left <= EPSILON else f"The Manager Already Took Part Of This Cash. Only {inr(left)} Is Still With The Captain.",
            )
            return "decide", row
        row.update(reason=None, reason_text=None)
        return "fixable", row

    async def _classify_received(self, booking: dict) -> tuple[str, dict]:
        """("fixable" | "decide" | "fine", row) for the received-above-bill mismatch."""
        over = raw_received_above_bill(booking)
        if over <= EPSILON:
            return "fine", _received_row(booking, 0.0)
        row = _received_row(booking, over)
        credited = await wallet_money_for(self.db, str(booking["_id"]), booking)
        if credited > EPSILON:
            row.update(
                wallet_credit=credited, reason="wallet_credited",
                reason_text=f"The Customer Still Has {inr(credited)} In Their Wallet For This Booking. Take It Back From Their Wallet Or Leave It.",
            )
            return "decide", row
        if r2(booking.get("refund_due_amount")) > EPSILON:
            row.update(
                reason="refund_due",
                reason_text=f"A Refund Of {inr(booking.get('refund_due_amount'))} Is Already Marked Due. Settle It There.",
            )
            return "decide", row
        from app.services.money_service import received_by_method

        cash_in, _online = received_by_method(booking)
        if over > cash_in + EPSILON:
            gateway = await self.db.payment_orders.count_documents(
                {"status": "paid", "$or": [{"booking_id": str(booking["_id"])}, {"booking_ids": str(booking["_id"])}]}, limit=1,
            )
            if not gateway:
                row.update(
                    reason="online_typed",
                    reason_text="The Online Amount Was Typed By Staff — No Gateway Payment Exists For It. Lower It In Needs Review, Or Leave It.",
                )
                return "decide", row
            row.update(
                reason="online_surplus",
                reason_text="The Extra Was Paid Online. Refund It From The Payment Dashboard — It Can't Be Corrected Here.",
            )
            return "decide", row
        row.update(reason=None, reason_text=None)
        return "fixable", row

    async def _names(self, rows: list[dict]) -> None:
        captain_ids = {r["captain_id"] for r in rows if r.get("captain_id") and ObjectId.is_valid(r["captain_id"])}
        center_ids = {r["service_center_id"] for r in rows if r.get("service_center_id") and ObjectId.is_valid(r["service_center_id"])}
        captains = {str(u["_id"]): u.get("full_name") async for u in self.db.users.find({"_id": {"$in": [ObjectId(i) for i in captain_ids]}}, {"full_name": 1})} if captain_ids else {}
        centers = {str(c["_id"]): c.get("name") async for c in self.db.service_centers.find({"_id": {"$in": [ObjectId(i) for i in center_ids]}}, {"name": 1})} if center_ids else {}
        for r in rows:
            r["captain_name"] = captains.get(r.get("captain_id"))
            r["center_name"] = centers.get(r.get("service_center_id"))

    async def preview(
        self, *, center_id: str | None = None, captain_id: str | None = None, days: int = 90, limit: int = 500,
        center_scope: list[str] | None = None,
    ) -> dict:
        """Reads only: {"fixable": [...], "needs_decision": [...]}. `center_scope` (a supervisor's / manager's centers; None =
        all) narrows every query — another center's bookings are not listed, not even by asking for its id."""
        if center_scope is not None and (not center_scope or (center_id and center_id not in center_scope)):
            return {"fixable": [], "needs_decision": []}
        flt: dict = {
            "status": BookingStatus.COMPLETED.value, "is_deleted": {"$ne": True}, "captain_id": {"$nin": [None, ""]},
            "completed_by_role": {"$ne": "manager"}, "completed_at": {"$gte": datetime.now(timezone.utc) - timedelta(days=days)},
        }
        if center_id:
            flt["service_center_id"] = center_id
        elif center_scope is not None:
            flt["service_center_id"] = {"$in": center_scope}
        if captain_id:
            flt["captain_id"] = captain_id
        out: dict = {"fixable": [], "needs_decision": []}
        async for b in self.db.bookings.find(flt).sort([("completed_at", -1), ("_id", 1)]).limit(max(limit, 1) * 4):
            kind, row = await self._classify(b)
            if kind == "fine":
                continue
            if kind == "fixable":
                row["action"] = f"Captain Cash {inr(row['held_before'])} → {inr(row['held_after'])}. No Wallet Change."
                out["fixable"].append(row)
            else:
                row["action"] = None
                out["needs_decision"].append(row)
            if len(out["fixable"]) + len(out["needs_decision"]) >= limit:
                break
        # The wider mismatch: money recorded as received above the bill (any completed booking — a manager's own job too).
        rflt: dict = {
            "status": BookingStatus.COMPLETED.value, "is_deleted": {"$ne": True},
            "scheduled_date": {"$gte": datetime.now() - timedelta(days=days)},
            "$expr": {"$gt": [
                {"$add": [{"$ifNull": ["$paid_cash", 0]}, {"$ifNull": ["$paid_online", 0]}]},
                {"$add": [{"$ifNull": ["$amount_paid", 0]}, EPSILON]},
            ]},
        }
        if center_id:
            rflt["service_center_id"] = center_id
        elif center_scope is not None:
            rflt["service_center_id"] = {"$in": center_scope}
        if captain_id:
            rflt["captain_id"] = captain_id
        seen_ids = {r["booking_id"] for r in out["fixable"] + out["needs_decision"]}
        async for b in self.db.bookings.find(rflt).sort([("scheduled_date", -1), ("_id", 1)]).limit(max(limit, 1) * 4):
            if str(b["_id"]) in seen_ids:
                continue
            kind, row = await self._classify_received(b)
            if kind == "fine":
                continue
            if kind == "fixable":
                row["action"] = f"Money Received {inr(row['held_before'])} → {inr(row['held_after'])}. No Wallet Change."
                out["fixable"].append(row)
            else:
                row["action"] = None
                out["needs_decision"].append(row)
            if len(out["fixable"]) + len(out["needs_decision"]) >= limit:
                break
        await self._names(out["fixable"] + out["needs_decision"])
        return out

    async def apply(self, booking_ids: list[str], actor: dict) -> dict:
        """Fix exactly the bookings the admin ticked — each re-read and re-classified NOW. Returns
        {"fixed": [...], "already_correct": [...], "needs_decision": [...], "refused": [...]}; nothing is changed
        for anything but "fixed"."""
        out: dict = {"fixed": [], "already_correct": [], "needs_decision": [], "refused": []}
        seen: set[str] = set()
        for raw_id in booking_ids:
            bid = str(raw_id or "").strip()
            if not bid or bid in seen:
                continue
            seen.add(bid)
            booking = await self.db.bookings.find_one({"_id": ObjectId(bid)}) if ObjectId.is_valid(bid) else None
            scope = scope_of(actor)
            if not booking or booking.get("is_deleted") or (scope is not None and booking.get("service_center_id") not in scope):
                # another center's booking looks exactly like one that does not exist
                out["refused"].append({"booking_id": bid, "reason": "Booking Not Found."})
                continue
            number = booking.get("booking_number")
            if booking.get("status") != BookingStatus.COMPLETED.value:
                out["refused"].append({"booking_id": bid, "booking_number": number, "reason": "Only A Completed Booking Can Be Corrected."})
                continue
            # The captain's recorded cash first (a captain job); then the received-money split (any completed job).
            kind, row = ("fine", _row(booking, 0.0))
            if not bm.captain_wallet_exempt(booking):
                kind, row = await self._classify(booking)
            if kind == "decide":
                out["needs_decision"].append({"booking_id": bid, "booking_number": number, "reason": row["reason"], "reason_text": row["reason_text"]})
                continue
            if kind == "fixable":
                done = await correct_booking(self.db, booking, row["difference"], actor=actor, via="admin")
                if done["ok"]:
                    out["fixed"].append({**row, "held_after": done["held_after"]})
                    booking = await self.db.bookings.find_one({"_id": booking["_id"]}) or booking
                else:
                    out["refused"].append({"booking_id": bid, "booking_number": number, "reason": "The Booking Changed While You Were Looking. Check Again."})
                    continue
            rkind, rrow = await self._classify_received(booking)
            if rkind == "decide":
                out["needs_decision"].append({"booking_id": bid, "booking_number": number, "reason": rrow["reason"], "reason_text": rrow["reason_text"]})
            elif rkind == "fixable":
                done = await correct_received(self.db, booking, rrow["difference"], actor=actor, via="admin")
                if done["ok"]:
                    out["fixed"].append({**rrow, "held_after": done["now"]})
                else:
                    out["refused"].append({"booking_id": bid, "booking_number": number, "reason": "The Booking Changed While You Were Looking. Check Again."})
            elif kind == "fine":
                out["already_correct"].append({"booking_id": bid, "booking_number": number, "held": row["held_before"]})
        return out
