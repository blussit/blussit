"""Two simple things a manager needs next to captain pay (§7.15):

* **Cash received from a captain** — the captain took cash from customers at
  the door; when he hands it over, the manager records it here. The captain's
  wallet goes up by the amount, each booking remembers how much of its cash was
  handed in (`captain_cash_returned`), and a receipt keeps the trail. A receipt
  can be undone. A cash offset against pay (`cash_offset_paise`) uses the same
  bookkeeping, so the two never disagree.
* **Mark commission paid / unpaid** — for bookings that were paid some other
  way (an advance, a plain payment, cash in hand) so they must not be paid
  again. It moves no money; it only settles the booking, exactly as an invoice
  line does, and can be undone.

Everything is guarded on the booking's own values inside one transaction, so a
double tap or two managers at once can't count anything twice.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from app.core.authz import ensure_own_center
from app.core.exceptions import BadRequestException, ConflictException, NotFoundException
from app.services import booking_money as bm
from app.services import payroll_terms as pt
from app.services.customer_wallet_service import in_transaction
from app.services.payroll_base import iso, ist_day, rupees_text, today_ist
from app.services.payroll_invoices import InvoiceMixin
from app.services.payroll_months import _utc_bounds, check_month
from app.services.payroll_salary import month_bounds

MAX_BOOKINGS = 1000


def _paise(rupees) -> int:
    return bm.paise(rupees)


class CashMixin(InvoiceMixin):
    # ================= mark commission paid / unpaid =================

    async def _commission_totals(self, cid: str, booking_ids: list[str], session=None) -> dict[str, int]:
        if not booking_ids:
            return {}
        rows = await self.ledger.aggregate([
            {"$match": {"captain_id": cid, "kind": {"$in": ["commission", "commission_adjust"]}, "booking_id": {"$in": booking_ids}}},
            {"$group": {"_id": "$booking_id", "p": {"$sum": "$amount_paise"}}},
        ], session=session).to_list(length=None)
        return {r["_id"]: int(r["p"] or 0) for r in rows}

    async def _marked_totals(self, cid: str, booking_ids: list[str], session=None) -> dict[str, int]:
        if not booking_ids:
            return {}
        rows = await self.db.payroll_settlements.aggregate([
            {"$match": {"captain_id": cid, "booking_id": {"$in": booking_ids}, "kind": {"$in": ["mark", "unmark"]}}},
            {"$group": {"_id": "$booking_id", "p": {"$sum": "$amount_paise"}}},
        ], session=session).to_list(length=None)
        return {r["_id"]: int(r["p"] or 0) for r in rows}

    async def mark_commissions_paid(self, captain_id: str, booking_ids: list[str] | None, month: str | None, reason: str | None, actor) -> dict:
        """Settle bookings that were already paid outside an invoice. No money moves."""
        captain = await self.captain_or_404(captain_id, actor.role, actor.service_center_id)
        cid = str(captain["_id"])
        who = await self.actor_info(actor)
        flt: dict = {"commission_captain_id": cid, "status": "completed", "is_deleted": {"$ne": True}}
        if booking_ids:
            ids = [ObjectId(b) for b in booking_ids if ObjectId.is_valid(str(b))]
            if len(ids) != len(set(booking_ids)):
                raise NotFoundException("Booking not found")
            flt["_id"] = {"$in": ids}
        else:
            first, last = month_bounds(check_month(month))
            lo, hi = _utc_bounds(first, last)
            flt["completed_at"] = {"$gte": lo, "$lt": hi}

        async def _do(s):
            docs = await self.bookings.find(flt, session=s).limit(MAX_BOOKINGS).to_list(length=MAX_BOOKINGS)
            totals = await self._commission_totals(cid, [str(d["_id"]) for d in docs], s)
            done, amount = [], 0
            for b in docs:
                bid = str(b["_id"])
                total = totals.get(bid, 0)
                settled = int(((b.get("commission_settled_by") or {}).get(cid)) or 0)
                diff = total - settled
                if diff <= 0:
                    continue  # nothing owing (or a recovery) — leave it to an invoice
                field = f"commission_settled_by.{cid}"
                guard: dict = {"_id": b["_id"]}
                guard.update({"$or": [{field: 0}, {field: {"$exists": False}}, {field: None}]} if settled == 0 else {field: settled})
                hit = await self.bookings.update_one(guard, {"$set": {field: total}}, session=s)
                if not hit.matched_count:
                    raise ConflictException("A booking was just paid or changed by someone else — try again.")
                await self.bookings.update_one({"_id": b["_id"], "commission_captain_id": cid}, {"$set": {"commission_settled_paise": total}}, session=s)
                await self.db.payroll_settlements.insert_one({
                    "invoice_id": None, "invoice_number": None, "captain_id": cid, "booking_id": bid, "booking_number": b.get("booking_number"),
                    "amount_paise": diff, "kind": "mark", "key": f"mk:{bid}:{uuid.uuid4().hex}", "note": (reason or "")[:200],
                    "actor_id": who["id"], "actor_name": who["name"], "created_at": datetime.now(timezone.utc),
                }, session=s)
                done.append(b.get("booking_number"))
                amount += diff
            return done, amount

        done, amount = await in_transaction(self.db, _do, None)
        if done:
            await self.audit(who, "PAYROLL_MARK_PAID", cid, {"captain_id": cid, "bookings": done[:50], "count": len(done), "amount_paise": amount, "reason": reason}, captain.get("service_center_id"))
        return {"count": len(done), "amount_paise": amount, "bookings": done,
                "message": f"{len(done)} {'booking' if len(done) == 1 else 'bookings'} marked paid ({rupees_text(amount)})." if done else "Nothing was left to mark — they are already paid."}

    async def mark_commissions_unpaid(self, captain_id: str, booking_ids: list[str], reason: str, actor) -> dict:
        """Undo a "mark paid" (only that part — money paid by an invoice stays paid)."""
        captain = await self.captain_or_404(captain_id, actor.role, actor.service_center_id)
        cid = str(captain["_id"])
        who = await self.actor_info(actor)
        if not booking_ids:
            raise BadRequestException("Pick the bookings to mark unpaid.")

        async def _do(s):
            marked = await self._marked_totals(cid, booking_ids, s)
            done, amount = [], 0
            for bid in booking_ids:
                if not ObjectId.is_valid(str(bid)):
                    raise NotFoundException("Booking not found")
                b = await self.bookings.find_one({"_id": ObjectId(bid)}, session=s)
                if not b:
                    raise NotFoundException("Booking not found")
                ensure_own_center(actor.role, actor.service_center_id, b.get("service_center_id"))
                settled = int(((b.get("commission_settled_by") or {}).get(cid)) or 0)
                take = min(marked.get(bid, 0), settled)
                if take <= 0:
                    continue
                field = f"commission_settled_by.{cid}"
                hit = await self.bookings.update_one({"_id": b["_id"], field: settled}, {"$inc": {field: -take}}, session=s)
                if not hit.matched_count:
                    raise ConflictException("A booking was just changed by someone else — try again.")
                await self.bookings.update_one({"_id": b["_id"], "commission_captain_id": cid}, {"$inc": {"commission_settled_paise": -take}}, session=s)
                await self.db.payroll_settlements.insert_one({
                    "invoice_id": None, "invoice_number": None, "captain_id": cid, "booking_id": bid, "booking_number": b.get("booking_number"),
                    "amount_paise": -take, "kind": "unmark", "key": f"unmk:{bid}:{uuid.uuid4().hex}", "note": reason[:200],
                    "actor_id": who["id"], "actor_name": who["name"], "created_at": datetime.now(timezone.utc),
                }, session=s)
                done.append(b.get("booking_number"))
                amount += take
            return done, amount

        done, amount = await in_transaction(self.db, _do, None)
        if done:
            await self.audit(who, "PAYROLL_MARK_UNPAID", cid, {"captain_id": cid, "bookings": done[:50], "count": len(done), "amount_paise": amount, "reason": reason}, captain.get("service_center_id"))
        return {"count": len(done), "amount_paise": amount, "bookings": done,
                "message": f"{len(done)} {'booking' if len(done) == 1 else 'bookings'} marked unpaid." if done else "Nothing to undo — those were paid by an invoice, not marked by hand."}

    # ================= cash held by a captain =================

    @staticmethod
    def booking_cash(b: dict) -> dict:
        """What the captain took in cash for this booking, what he handed in, what he still holds (paise)."""
        collected = _paise(bm.captain_cash_held(b)) if not bm.captain_wallet_exempt(b) else 0
        returned = min(collected, _paise(b.get("captain_cash_returned")))
        return {"collected_paise": collected, "returned_paise": returned, "held_paise": collected - returned}

    async def _cash_bookings(self, cid: str, session=None, booking_id: str | None = None) -> list[dict]:
        flt: dict = {
            "$or": [{"captain_id": cid}, {"captain_wallet_captain_id": cid}], "status": "completed", "is_deleted": {"$ne": True},
            "completed_by_role": {"$ne": "manager"},
        }
        if booking_id:
            flt["_id"] = ObjectId(booking_id)
        docs = await self.bookings.find(flt, session=session).sort([("completed_at", 1), ("_id", 1)]).limit(MAX_BOOKINGS).to_list(length=MAX_BOOKINGS)
        return [d for d in docs if self.booking_cash(d)["collected_paise"] > 0]

    async def cash_position(self, captain_id: str, actor) -> dict:
        captain = await self.captain_or_404(captain_id, actor.role, actor.service_center_id)
        cid = str(captain["_id"])
        rows = []
        for b in await self._cash_bookings(cid):
            c = self.booking_cash(b)
            if c["held_paise"] > 0:
                rows.append({"booking_id": str(b["_id"]), "booking_number": b.get("booking_number"), "completed_at": iso(b.get("completed_at")),
                             "day": ist_day(b.get("completed_at")), **c})
        receipts = await self.db.captain_cash_receipts.find({"captain_id": cid}).sort([("created_at", -1)]).limit(30).to_list(length=30)
        return {
            "captain_id": cid, "captain_name": captain.get("full_name"), "held_paise": sum(r["held_paise"] for r in rows),
            "bookings": rows[:200], "receipts": [self.receipt_view(r) for r in receipts],
        }

    @staticmethod
    def receipt_view(r: dict) -> dict:
        return {
            "id": str(r["_id"]), "captain_id": r.get("captain_id"), "amount_paise": int(r.get("amount_paise") or 0), "kind": r.get("kind"),
            "status": r.get("status"), "note": r.get("note"), "allocations": r.get("allocations") or [], "actor_name": r.get("actor_name"),
            "corrections": [{**c, "at": iso(c.get("at"))} for c in (r.get("corrections") or [])],
            "invoice_number": r.get("invoice_number"), "created_at": iso(r.get("created_at")), "void": (
                {**r["void"], "at": iso(r["void"].get("at"))} if isinstance(r.get("void"), dict) else None
            ),
        }

    async def return_cash_in(
        self, s, cid: str, amount_paise: int, *, booking_id: str | None, kind: str, note: str | None, who: dict, center_id: str | None,
        key: str, invoice_id: str | None = None, invoice_number: str | None = None, strict: bool = True, post_wallet: bool = True,
    ) -> dict:
        """Inside a transaction: take `amount_paise` of the captain's held cash
        off his bookings (oldest first, or just `booking_id`), lift his wallet
        by the same, and write the receipt. `strict` refuses more than he holds;
        otherwise whatever the bookings don't cover only moves the wallet."""
        docs = await self._cash_bookings(cid, s, booking_id)
        left, allocations = amount_paise, []
        for b in docs:
            if left <= 0:
                break
            take = min(left, self.booking_cash(b)["held_paise"])
            if take <= 0:
                continue
            guard = {"_id": b["_id"], "captain_cash_returned": b.get("captain_cash_returned")} if b.get("captain_cash_returned") is not None else {
                "_id": b["_id"], "$or": [{"captain_cash_returned": {"$exists": False}}, {"captain_cash_returned": None}]
            }
            hit = await self.bookings.update_one(guard, {"$set": {"captain_cash_returned": bm.r2(float(b.get("captain_cash_returned") or 0) + take / 100)}}, session=s)
            if not hit.matched_count:
                raise ConflictException("A booking was just changed by someone else — try again.")
            allocations.append({"booking_id": str(b["_id"]), "booking_number": b.get("booking_number"), "amount_paise": take})
            left -= take
        if left > 0 and (strict or booking_id):
            held = amount_paise - left
            raise BadRequestException(
                f"This captain holds only {rupees_text(held)} of cash" + (" for this booking" if booking_id else "") + f" — you can't receive {rupees_text(amount_paise)}."
            )
        if post_wallet:
            from app.services.wallet_service import WalletService

            await WalletService(self.db).post_delta(cid, amount_paise / 100, booking_id, note or "Cash handed over to the business", session=s, key=f"cashrx:{key}")
        receipt = {
            "_id": ObjectId(), "captain_id": cid, "service_center_id": center_id, "amount_paise": amount_paise, "kind": kind, "status": "active",
            "note": note, "allocations": allocations, "unallocated_paise": left, "key": key, "invoice_id": invoice_id, "invoice_number": invoice_number,
            "actor_id": who["id"], "actor_name": who["name"], "actor_role": who["role"], "void": None, "created_at": datetime.now(timezone.utc),
        }
        await self.db.captain_cash_receipts.insert_one(receipt, session=s)
        return receipt

    async def receive_cash(self, captain_id: str, amount_paise: int, booking_id: str | None, note: str | None, idempotency_key: str, actor) -> dict:
        captain = await self.captain_or_404(captain_id, actor.role, actor.service_center_id)
        cid = str(captain["_id"])
        who = await self.actor_info(actor)
        key = f"rx:{cid}:{idempotency_key}"
        existing = await self.db.captain_cash_receipts.find_one({"key": key})
        if existing:
            return {**self.receipt_view(existing), "duplicate": True}
        if booking_id:
            if not ObjectId.is_valid(booking_id):
                raise NotFoundException("Booking not found")
            b = await self.bookings.find_one({"_id": ObjectId(booking_id), "is_deleted": {"$ne": True}}, {"captain_id": 1, "captain_wallet_captain_id": 1})
            if not b or cid not in (b.get("captain_id"), b.get("captain_wallet_captain_id")):
                raise NotFoundException("Booking not found")

        async def _do(s):
            return await self.return_cash_in(
                s, cid, amount_paise, booking_id=booking_id, kind="received", note=note, who=who, center_id=captain.get("service_center_id"), key=key,
            )

        try:
            receipt = await in_transaction(self.db, _do, None)
        except (DuplicateKeyError, BadRequestException, ConflictException):
            # The same tap twice at once: the first landed, so this is its duplicate, not an error.
            existing = await self.db.captain_cash_receipts.find_one({"key": key})
            if not existing:
                raise
            return {**self.receipt_view(existing), "duplicate": True}
        await self.audit(who, "CAPTAIN_CASH_RECEIVED", str(receipt["_id"]), {
            "captain_id": cid, "amount_paise": amount_paise, "bookings": [a["booking_number"] for a in receipt["allocations"]][:50], "note": note,
        }, captain.get("service_center_id"))
        await self.notify(
            cid, f"{rupees_text(amount_paise)} cash received from you",
            f"{who['name']} recorded {rupees_text(amount_paise)} of cash you handed over" + (f" ({', '.join(a['booking_number'] for a in receipt['allocations'][:3])})" if receipt["allocations"] else "") + ".",
            str(receipt["_id"]), whatsapp=False,
        )
        return {**self.receipt_view(receipt), "duplicate": False}

    async def undo_receipt_in(self, s, receipt: dict, reason: str, who: dict, *, post_wallet: bool = True) -> None:
        """Inside a transaction: put a receipt's cash back on the captain's bookings and wallet."""
        done = await self.db.captain_cash_receipts.update_one(
            {"_id": receipt["_id"], "status": "active"},
            {"$set": {"status": "void", "void": {"at": datetime.now(timezone.utc), "by": who["name"], "by_id": who["id"], "reason": reason[:200]}}}, session=s,
        )
        if not done.matched_count:
            raise ConflictException("This receipt was just undone.")
        for a in receipt.get("allocations") or []:
            await self.bookings.update_one({"_id": ObjectId(a["booking_id"])}, {"$inc": {"captain_cash_returned": -a["amount_paise"] / 100}}, session=s)
        if post_wallet:
            from app.services.wallet_service import WalletService

            await WalletService(self.db).post_delta(
                receipt["captain_id"], -int(receipt["amount_paise"]) / 100, None, "Cash receipt undone", session=s, key=f"cashrx-void:{receipt['key']}",
            )

    # ---- a discount that landed AFTER the cash was handed in: the hand-in follows the discounted price ----------------------
    # (founder 12-21: the discount was never received by anyone — not the customer's wallet, not the captain, not the manager —
    #  so the cash the captain recorded, handed in and the receipt for it all come down to what was really paid.)

    async def hand_in_allocations(self, booking_id: str, session=None) -> list[dict]:
        """The receipts whose allocation for this booking can be lowered: active, a plain 'cash received' receipt (not a cash offset
        against a payment/invoice), newest first. Each row: {receipt, index, amount_paise}."""
        rows = []
        cursor = self.db.captain_cash_receipts.find(
            {"allocations.booking_id": booking_id, "status": "active", "kind": "received", "invoice_id": None}, session=session,
        ).sort("created_at", -1)
        async for receipt in cursor:
            for i, a in enumerate(receipt.get("allocations") or []):
                if a.get("booking_id") == booking_id and int(a.get("amount_paise") or 0) > 0:
                    rows.append({"receipt": receipt, "index": i, "amount_paise": int(a["amount_paise"])})
        return rows

    async def lower_hand_in(self, s, booking_id: str, reduce_paise: int, who: dict, reason: str) -> int:
        """Inside a transaction: take `reduce_paise` off this booking's hand-in receipts (newest first) and post the matching
        −delta on the captain's wallet, so — together with the collection posting following the lowered `captain_cash_collected`
        — his wallet nets to exactly what it was: nobody is ever credited. The receipt row stays (amount + allocation reduced, a
        `corrections` entry appended); a void/offset/invoice receipt is never touched. Returns the paise lowered (≤ asked)."""
        from app.services.wallet_service import WalletService

        left = int(reduce_paise)
        for row in await self.hand_in_allocations(booking_id, s):
            if left <= 0:
                break
            receipt, i, cur = row["receipt"], row["index"], row["amount_paise"]
            take = min(left, cur)
            done = await self.db.captain_cash_receipts.update_one(
                {"_id": receipt["_id"], "status": "active", "amount_paise": int(receipt["amount_paise"]), f"allocations.{i}.amount_paise": cur},
                {
                    "$set": {f"allocations.{i}.amount_paise": cur - take},
                    "$inc": {"amount_paise": -take},
                    "$push": {"corrections": {
                        "at": datetime.now(timezone.utc), "by": who.get("name"), "by_id": who.get("id"), "booking_id": booking_id,
                        "reduce_paise": take, "was_paise": cur, "reason": (reason or "")[:200],
                    }},
                },
                session=s,
            )
            if not done.matched_count:
                raise ConflictException("This cash receipt was just changed by someone else — try again.")
            await WalletService(self.db).post_delta(
                receipt["captain_id"], -take / 100, booking_id, "Cash receipt corrected — the customer paid less than recorded", session=s,
                key=f"cashrx:corr:{receipt['key']}:{booking_id}:{cur}",
            )
            left -= take
        return int(reduce_paise) - left

    async def void_receipt(self, receipt_id: str, reason: str, actor) -> dict:
        if not ObjectId.is_valid(receipt_id or ""):
            raise NotFoundException("Receipt not found")
        receipt = await self.db.captain_cash_receipts.find_one({"_id": ObjectId(receipt_id)})
        if not receipt:
            raise NotFoundException("Receipt not found")
        captain = await self.captain_or_404(receipt["captain_id"], actor.role, actor.service_center_id)
        if receipt.get("kind") != "received":
            raise BadRequestException("This cash was set against a payment — cancel that payment's invoice instead.")
        if receipt.get("status") != "active":
            return {**self.receipt_view(receipt), "duplicate": True}
        who = await self.actor_info(actor)

        async def _do(s):
            await self.undo_receipt_in(s, receipt, reason, who)

        await in_transaction(self.db, _do, None)
        await self.audit(who, "CAPTAIN_CASH_RECEIPT_UNDONE", receipt_id, {"captain_id": receipt["captain_id"], "amount_paise": receipt["amount_paise"], "reason": reason}, captain.get("service_center_id"))
        return {**self.receipt_view(await self.db.captain_cash_receipts.find_one({"_id": receipt["_id"]})), "duplicate": False}

    # ================= one booking's captain money =================

    async def booking_captain_money(self, booking_id: str, actor) -> dict:
        if not ObjectId.is_valid(booking_id or ""):
            raise NotFoundException("Booking not found")
        b = await self.bookings.find_one({"_id": ObjectId(booking_id), "is_deleted": {"$ne": True}})
        if not b:
            raise NotFoundException("Booking not found")
        ensure_own_center(actor.role, actor.service_center_id, b.get("service_center_id"))
        commission_cid = b.get("commission_captain_id")
        cash_cid = b.get("captain_wallet_captain_id") or b.get("captain_id")
        cid = commission_cid or b.get("captain_id")
        captain = await self.users.find_one({"_id": ObjectId(cid), "role": "captain"}) if cid and ObjectId.is_valid(str(cid)) else None
        out = {
            "booking_id": str(b["_id"]), "booking_number": b.get("booking_number"), "status": b.get("status"), "captain_id": cid,
            "captain_name": (captain or {}).get("full_name"), "basis": pt.basis_of(captain) if captain else None,
            "finance_impact": await self.finance_impact_for(b.get("service_center_id")), "commission": None, "cash": None, "adjustments": [],
        }
        if not captain:
            return out
        if b.get("status") == "completed" and commission_cid:
            row = await self.booking_commission_row(b)
            await self._attach_payment_state(commission_cid, [row])
            marked = (await self._marked_totals(commission_cid, [str(b["_id"])])).get(str(b["_id"]), 0)
            row["marked_paise"] = marked
            out["commission"] = row
        cash = self.booking_cash(b) if cash_cid else None
        if cash and cash["collected_paise"] > 0:
            receipts = await self.db.captain_cash_receipts.find({"allocations.booking_id": str(b["_id"]), "status": "active"}).sort([("created_at", -1)]).limit(10).to_list(length=10)
            out["cash"] = {**cash, "captain_id": cash_cid, "receipts": [self.receipt_view(r) for r in receipts]}
        adj = await self.ledger.find({"booking_id": str(b["_id"]), "kind": {"$in": ["bonus", "deduction", "commission_adjust"]}}).sort([("created_at", -1)]).limit(30).to_list(length=30)
        out["adjustments"] = [self._entry(r) for r in adj]
        out["today"] = today_ist()
        return out

    # ================= edit / delete a previous entry (admin) =================

    _MANUAL_KINDS = ("bonus", "deduction", "allowance", "commission_adjust")

    async def _manual_entry(self, ledger_id: str, actor, session=None) -> tuple[dict, dict]:
        if not ObjectId.is_valid(ledger_id or ""):
            raise NotFoundException("Entry not found")
        orig = await self.ledger.find_one({"_id": ObjectId(ledger_id)}, session=session)
        if not orig:
            raise NotFoundException("Entry not found")
        captain = await self.captain_or_404(orig["captain_id"], actor.role, actor.service_center_id, session=session)
        if orig.get("kind") not in self._MANUAL_KINDS or not orig.get("adjustment_kind") or orig.get("voids"):
            raise BadRequestException(
                "Only a bonus, deduction, allowance or commission extra / cut you added by hand can be changed here. "
                "A payment is deleted from its own row; a booking's commission is changed with Edit on that booking."
            )
        return orig, captain

    async def delete_entry(self, ledger_id: str, reason: str, actor) -> dict:
        """Take a hand-made entry off the books: a reversing row (same kind, opposite amount) keeps the
        trail; dues move by exactly the entry's amount."""
        return await self._change_entry(ledger_id, None, None, reason, actor)

    async def edit_entry(self, ledger_id: str, amount_paise: int | None, note: str | None, reason: str, actor) -> dict:
        """Change a hand-made entry's amount and / or note: the old row is reversed and a new one written, together."""
        if amount_paise is None and note is None:
            raise BadRequestException("Change the amount or the note.")
        return await self._change_entry(ledger_id, amount_paise, note, reason, actor)

    async def _ensure_entry_not_paid(self, orig: dict, new_amount: int, session) -> None:
        """Paid payroll is never rewritten (founder rule): an entry that is already on a paid invoice, or an extra / cut
        that a paid commission invoice already settled, is not edited or deleted — the correction is a NEW entry dated today."""
        again = "Add A New Dated Entry Instead (a new bonus, deduction or commission extra / cut dated today)."
        if orig["kind"] in ("bonus", "deduction", "allowance"):
            if await self.db.payroll_invoices.find_one(
                {"lines.ledger_id": str(orig["_id"]), "status": {"$in": ["paid", "issued"]}}, {"_id": 1}, session=session,
            ):
                raise BadRequestException(f"This entry is already on a paid invoice for the captain, so it can't be changed. {again}")
        elif orig["kind"] == "commission_adjust" and orig.get("booking_id") and ObjectId.is_valid(orig["booking_id"]):
            b = await self.bookings.find_one({"_id": ObjectId(orig["booking_id"])}, {"commission_settled_by": 1}, session=session)
            settled = int(((b or {}).get("commission_settled_by") or {}).get(orig["captain_id"], 0))
            if settled > 0:
                totals = await self.ledger.aggregate([
                    {"$match": {"booking_id": orig["booking_id"], "kind": {"$in": ["commission", "commission_adjust"]}, "captain_id": orig["captain_id"]}},
                    {"$group": {"_id": None, "p": {"$sum": "$amount_paise"}}},
                ], session=session).to_list(length=1)
                total = int(totals[0]["p"]) if totals else 0
                if total - int(orig["amount_paise"]) + int(new_amount) < settled:  # would reach into what payroll already paid
                    raise BadRequestException(f"This extra / cut is already part of a paid commission, so it can't be changed. {again}")

    async def _change_entry(self, ledger_id: str, amount_paise: int | None, note: str | None, reason: str, actor) -> dict:
        who = await self.actor_info(actor)
        delete = amount_paise is None and note is None
        key_rev = f"rev:{ledger_id}"
        if await self.by_key(key_rev):
            raise BadRequestException("This entry was already changed or deleted — reload the page.")
        cfg = await self.settings()

        async def _do(s):
            orig, captain = await self._manual_entry(ledger_id, actor, s)
            cid = orig["captain_id"]
            sign = 1 if int(orig["amount_paise"]) >= 0 else -1
            new_amount = int(orig["amount_paise"]) if amount_paise is None else sign * int(amount_paise)
            await self._ensure_entry_not_paid(orig, 0 if delete else new_amount, s)
            if orig["kind"] == "commission_adjust" and not delete and orig.get("booking_id"):
                fresh = await self.bookings.find_one({"_id": ObjectId(orig["booking_id"])}, session=s)
                base = bm.commission_base_paise(fresh or {})
                cap = int(base * cfg["max_commission_percent"] / 100 + 1e-9)
                adj = await self.ledger.aggregate([
                    {"$match": {"booking_id": orig["booking_id"], "kind": "commission_adjust", "captain_id": cid}},
                    {"$group": {"_id": None, "paise": {"$sum": "$amount_paise"}}},
                ], session=s).to_list(length=1)
                total = int((fresh or {}).get("commission_posted_paise") or 0) + int((adj or [{"paise": 0}])[0]["paise"] or 0) - int(orig["amount_paise"]) + new_amount
                if total > cap:
                    raise BadRequestException(f"A booking's commission can't be more than {cfg['max_commission_percent']:g}% of its value ({rupees_text(cap)}).")
                if total < 0:
                    raise BadRequestException("That would take this booking's commission below ₹0.")
            common = {
                "captain_id": cid, "service_center_id": orig.get("service_center_id"), "kind": orig["kind"], "adjustment_kind": orig.get("adjustment_kind"),
                "booking_id": orig.get("booking_id"), "booking_number": orig.get("booking_number"), "actor_id": who["id"], "actor_name": who["name"], "actor_role": who["role"],
            }
            await self.post({**common, "amount_paise": -int(orig["amount_paise"]), "voids": ledger_id, "key": key_rev,
                             "note": f"{'Deleted' if delete else 'Replaced'}: {reason}"[:300]}, session=s)
            new_row = None
            if not delete:
                new_row = await self.post({**common, "amount_paise": new_amount, "replaces": ledger_id, "key": f"new:{ledger_id}",
                                           "note": (note if note is not None else orig.get("note")) or None}, session=s)
            return orig, captain, new_row, new_amount

        try:
            orig, captain, new_row, new_amount = await in_transaction(self.db, _do, None)
        except DuplicateKeyError:
            raise BadRequestException("This entry was already changed or deleted — reload the page.") from None
        was = int(orig["amount_paise"])
        await self.audit(who, "PAYROLL_ENTRY_DELETED" if delete else "PAYROLL_ENTRY_EDITED", ledger_id, {
            "captain_id": orig["captain_id"], "kind": orig["kind"], "from_paise": was, "to_paise": None if delete else new_amount, "reason": reason,
            "note_from": orig.get("note"), "note_to": None if delete else (note if note is not None else orig.get("note")),
        }, orig.get("service_center_id"))
        what = f"{rupees_text(abs(was))} {orig.get('adjustment_kind', 'entry').replace('_', ' ')}"
        await self.notify(
            orig["captain_id"], "An entry on your account was corrected",
            f"{who['name']} {'removed' if delete else 'changed'} the {what}" + ("" if delete else f" to {rupees_text(abs(new_amount))}") + f": {reason}", ledger_id, whatsapp=False,
        )
        dues = (await self.repo.dues(orig["captain_id"]))["dues_paise"]
        return {"deleted": delete, "dues_paise": dues, "entry": await self.entry_view(new_row) if new_row else None}

    # ================= what makes up the amount owed =================

    async def owed_breakdown(self, captain_id: str, actor) -> dict:
        """Dues explained, with no second calculation: dues is still the ledger's sum; this lists the
        bookings whose commission is not settled yet, and what is left (advances, deductions, salary)."""
        captain = await self.captain_or_404(captain_id, actor.role, actor.service_center_id)
        cid = str(captain["_id"])
        dues = (await self.repo.dues(cid))["dues_paise"]
        totals = {
            r["_id"]: int(r["p"] or 0) for r in await self.ledger.aggregate([
                {"$match": {"captain_id": cid, "kind": {"$in": ["commission", "commission_adjust"]}, "booking_id": {"$type": "string"}}},
                {"$group": {"_id": "$booking_id", "p": {"$sum": "$amount_paise"}}},
            ]).to_list(length=None)
        }
        ids = [ObjectId(b) for b in totals if ObjectId.is_valid(b)]
        rows, unsettled_sum = [], 0
        if ids:
            for b in await self.bookings.find({"_id": {"$in": ids}}, {"booking_number": 1, "completed_at": 1, "commission_settled_by": 1}).to_list(length=len(ids)):
                bid = str(b["_id"])
                settled = int(((b.get("commission_settled_by") or {}).get(cid)) or 0)
                left = totals.get(bid, 0) - settled
                if left == 0:
                    continue
                unsettled_sum += left
                rows.append({"booking_id": bid, "booking_number": b.get("booking_number"), "day": ist_day(b.get("completed_at")),
                             "commission_paise": totals.get(bid, 0), "unsettled_paise": left})
        rows.sort(key=lambda r: r["day"] or "", reverse=True)
        return {
            "dues_paise": dues, "unsettled_paise": unsettled_sum, "other_paise": dues - unsettled_sum, "bookings": rows[:60],
            "truncated": len(rows) > 60,
        }
