"""
Captain wallet engine.

Rules (mirrors Rapido-style captain wallets, per platform requirements):
- The balance MAY go negative — on purpose, and only through job
  settlement: a captain who took cash from a customer holds the platform's
  money, and his wallet owes it back (a negative balance = money owed to the
  business, recovered from later earnings or handed in to the manager). The
  balance can NOT be taken negative by anything the captain asks for: a
  withdrawal is approved only while the balance covers it (allow_negative
  False, guarded in the same write), and admin corrections are explicit.
- A captain needs at least `minimum_balance` (default ₹50) in their wallet
  before a manager is allowed to assign them a new booking (when the
  admin's wallet_gating_enabled policy is on) — this caps the platform's
  cash-collection exposure.
- JOB SETTLEMENT (MoneyService.settle_captain_wallet, feature plan 1.5):
  per booking the wallet nets to  captain_earning (once the job is
  completed) − cash the captain took from the customer for it, posted as
  DELTAS against the booking's `captain_wallet_posted` (post_delta, keyed,
  inside a transaction). Completion credits his earning; a later doorstep
  cash collection debits the cash he now holds; an on-site add-on paid by
  QR changes nothing; nothing is ever posted twice.
- WITHDRAWAL: captain requests a payout of their wallet balance to their
  bank account. A request moves pending → approved (the amount is debited,
  once) → paid (the admin made the bank transfer; no money moves), or
  pending → rejected, or approved → rejected (payout cancelled: the amount
  is credited back). Nothing else (ADM-10: "approved" could never become
  "paid", and "paid" straight from pending skipped the approval step).
- TOPUP: captain (or admin, as a correction) adds money to reach the
  minimum balance.
"""
from datetime import datetime, timezone

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from app.core.exceptions import BadRequestException, ForbiddenException, NotFoundException
from app.models.enums import WalletTransactionType, WithdrawalStatus
from app.repositories.wallet_repository import CaptainWalletRepository, WalletTransactionRepository, WithdrawalRequestRepository
from app.utils.serializers import serialize_doc, serialize_list


# The withdrawal review state machine (ADM-10): current status → the
# statuses an admin may move it to. Each move is one guarded claim on the
# current status, so concurrent reviews take exactly one transition.
_WITHDRAWAL_MOVES: dict[str, set[str]] = {
    WithdrawalStatus.PENDING.value: {WithdrawalStatus.APPROVED.value, WithdrawalStatus.REJECTED.value},
    WithdrawalStatus.APPROVED.value: {WithdrawalStatus.PAID.value, WithdrawalStatus.REJECTED.value},
}


class WalletService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.wallet_repo = CaptainWalletRepository(db)
        self.txn_repo = WalletTransactionRepository(db)
        self.withdrawal_repo = WithdrawalRequestRepository(db)

    async def get_or_create_wallet(self, captain_id: str) -> dict:
        # Atomic upsert: the old find-then-create raced under concurrency
        # and could mint DUPLICATE wallets for one captain (caught by
        # tests/test_wallet_atomicity.py). One guarded upsert + the unique
        # captain_id index make that structurally impossible.
        from pymongo import ReturnDocument

        return await self.wallet_repo.collection.find_one_and_update(
            {"captain_id": captain_id},
            {"$setOnInsert": {"captain_id": captain_id, "balance": 0, "minimum_balance": 50.0}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )

    async def get_wallet_view(self, captain_id: str) -> dict:
        wallet = await self.get_or_create_wallet(captain_id)
        return serialize_doc(wallet)

    async def is_eligible_for_assignment(self, captain_id: str, policy: dict | None = None) -> bool:
        # Admin-toggleable — see BookingPolicyService's wallet_gating_enabled
        # doc comment. Off by default since there's no real top-up path yet.
        if policy is not None and not policy.get("wallet_gating_enabled", False):
            return True
        wallet = await self.get_or_create_wallet(captain_id)
        return wallet["balance"] >= wallet.get("minimum_balance", 50.0)


    async def _atomic_balance_change(
        self, captain_id: str, delta: float, txn_type: str, booking_id: str | None, description: str,
        allow_negative: bool = True, session=None, key: str | None = None,
    ) -> dict:
        """THE only way a balance ever changes: a single guarded
        find_one_and_update with $inc, so two concurrent operations can
        never overwrite each other (C1 in AUDIT.md — this is real money).
        When allow_negative is False the guard `balance >= -delta` is part
        of the filter itself: an insufficient balance makes the update
        match nothing instead of racing past the check.

        ACID (audit A1/CW1): the balance `$inc` and its `wallet_transactions`
        row are ONE transaction — either both land or neither does, so the
        wallet can never move without its history row. A caller already in a
        transaction passes its `session` and joins it; otherwise this opens
        its own."""
        from app.services.customer_wallet_service import in_transaction

        if session is None:
            # The wallet is created OUTSIDE the transaction (an idempotent
            # upsert): two transactions upserting the same new wallet would
            # collide on the unique captain_id index.
            await self.get_or_create_wallet(captain_id)

        async def _run(s):
            return await self._balance_change_in(
                s, captain_id, delta, txn_type, booking_id, description, allow_negative, key,
            )

        return await in_transaction(self.db, _run, session)

    async def _balance_change_in(
        self, session, captain_id: str, delta: float, txn_type: str, booking_id: str | None, description: str,
        allow_negative: bool, key: str | None,
    ) -> dict:
        from pymongo import ReturnDocument

        query: dict = {"captain_id": captain_id}
        if delta < 0 and not allow_negative:
            query["balance"] = {"$gte": round(-delta, 2)}
        updated = await self.wallet_repo.collection.find_one_and_update(
            query,
            {"$inc": {"balance": round(delta, 2)},
             "$setOnInsert": {"captain_id": captain_id, "minimum_balance": 50.0}},
            # Inside a transaction the wallet is created by this same write
            # (a separate upsert would run outside it).
            upsert=(delta >= 0 or allow_negative),
            return_document=ReturnDocument.AFTER,
            session=session,
        )
        if updated is None:
            raise BadRequestException(
                "This action would take the captain's wallet negative. "
                "The captain must top up before taking more cash bookings."
            )
        new_balance = round(updated["balance"], 2)
        row = {
            "captain_id": captain_id,
            "wallet_id": str(updated["_id"]),
            "type": txn_type,
            "amount": round(abs(delta), 2),
            "balance_after": new_balance,
            "booking_id": booking_id,
            "description": description,
        }
        if key:
            # Unique (sparse) — a delta posted twice would collide here.
            row["key"] = key
        now = datetime.now(timezone.utc)
        await self.txn_repo.collection.insert_one(
            {**row, "created_at": now, "updated_at": now, "is_deleted": False}, session=session,
        )
        return serialize_doc(updated)

    async def post_delta(
        self, captain_id: str, delta: float, booking_id: str | None, description: str, *, session=None, key: str | None = None,
    ) -> dict:
        """A signed change (credit > 0, debit < 0) that may take the wallet
        negative — the captain-wallet settlement of a booking (see
        MoneyService.settle_captain_wallet)."""
        txn_type = WalletTransactionType.CREDIT.value if delta >= 0 else WalletTransactionType.DEBIT.value
        return await self._atomic_balance_change(
            captain_id, delta, txn_type, booking_id, description, allow_negative=True, session=session, key=key,
        )

    async def credit(self, captain_id: str, amount: float, booking_id: str | None, description: str) -> dict:
        return await self._atomic_balance_change(captain_id, amount, WalletTransactionType.CREDIT.value, booking_id, description)

    async def debit(self, captain_id: str, amount: float, booking_id: str | None, description: str, allow_negative: bool = False) -> dict:
        return await self._atomic_balance_change(
            captain_id, -amount, WalletTransactionType.DEBIT.value, booking_id, description, allow_negative=allow_negative
        )

    async def admin_adjust(self, captain_id: str, amount: float, description: str) -> dict:
        """Positive amount credits, negative amount debits. For manual
        corrections only — and only on an existing captain's wallet (ADM-09:
        a customer id or a garbage id used to mint a wallet and move money
        into it)."""
        captain = await self.db.users.find_one(
            {"_id": ObjectId(captain_id), "role": "captain", "is_deleted": {"$ne": True}}, {"_id": 1},
        ) if ObjectId.is_valid(captain_id) else None
        if not captain:
            raise NotFoundException("Captain not found")
        return await self._atomic_balance_change(captain_id, amount, WalletTransactionType.ADJUSTMENT.value, None, description)

    async def request_withdrawal(self, captain_id: str, amount: float) -> dict:
        # §7.13 D2: a salary / commission captain is paid from the Salary page (their
        # per-job wallet earning is off), so there is nothing to withdraw here.
        from app.services import payroll_terms as pt

        user = await self.db.users.find_one({"_id": ObjectId(captain_id)}, {"pay": 1}) if ObjectId.is_valid(captain_id or "") else None
        if pt.is_payroll(user):
            raise BadRequestException("Your pay is managed from the Salary page — ask your manager. Withdrawals are only for per-job wallet earnings.")
        wallet = await self.get_or_create_wallet(captain_id)
        if amount > wallet["balance"]:
            raise BadRequestException(
                f"You asked for ₹{amount:g} but your wallet balance is ₹{wallet['balance']:g} — request ₹{wallet['balance']:g} or less.",
                {"requested": amount, "balance": wallet["balance"]},
            )
        # One pending request at a time — stacking N requests each
        # individually ≤ balance let the SUM exceed it, and only the second
        # approval would discover that (after the first already paid out).
        pending = await self.withdrawal_repo.count({"captain_id": captain_id, "status": WithdrawalStatus.PENDING.value})
        if pending:
            raise BadRequestException("You already have a withdrawal request waiting for review.")
        try:
            created = await self.withdrawal_repo.create({"captain_id": captain_id, "amount": amount, "status": WithdrawalStatus.PENDING.value})
        except DuplicateKeyError:
            # Parallel requests all passed the count above; the partial
            # unique index (one pending row per captain) let one through.
            raise BadRequestException("You already have a withdrawal request waiting for review.")
        return serialize_doc(created)

    async def list_my_withdrawals(self, captain_id: str, page: int, page_size: int):
        items, total = await self.withdrawal_repo.list_for_captain(captain_id, page, page_size)
        return serialize_list(items), total

    async def list_pending_withdrawals(self, page: int, page_size: int, status: str = WithdrawalStatus.PENDING.value):
        """The admin's queues: "pending" (to approve / reject) and
        "approved" (debited, awaiting the bank transfer → mark paid)."""
        items, total = await self.withdrawal_repo.list_pending(page, page_size, status)
        # Who asked — one batched lookup for the page, never one per row.
        ids = list({i.get("captain_id") for i in items if i.get("captain_id") and ObjectId.is_valid(i["captain_id"])})
        names = {
            str(u["_id"]): u.get("full_name")
            for u in await self.db.users.find({"_id": {"$in": [ObjectId(x) for x in ids]}}, {"full_name": 1}).to_list(length=len(ids))
        } if ids else {}
        rows = serialize_list(items)
        for row in rows:
            row["captain_name"] = names.get(row.get("captain_id") or "")
        return rows, total

    async def review_withdrawal(
        self, withdrawal_id: str, status: str, reviewer_id: str, note: str | None, reviewer_role: str = "admin",
    ) -> dict:
        withdrawal = await self.withdrawal_repo.find_by_id(withdrawal_id)
        if not withdrawal:
            raise NotFoundException("Withdrawal request not found")
        current = withdrawal.get("status") or WithdrawalStatus.PENDING.value
        if status not in _WITHDRAWAL_MOVES.get(current, set()):
            if current == WithdrawalStatus.PENDING.value and status == WithdrawalStatus.PAID.value:
                raise BadRequestException(
                    "Approve this request first — approving takes the amount from the captain's wallet; "
                    "mark it paid once the bank transfer is done."
                )
            raise BadRequestException(f"This withdrawal request has already been reviewed — it is {current}.")

        now = datetime.now(timezone.utc)
        if status == WithdrawalStatus.PAID.value:
            fields = {"status": status, "paid_by": reviewer_id, "paid_at": now, "payout_note": note}
        elif current == WithdrawalStatus.APPROVED.value:  # approved → rejected: payout cancelled
            fields = {"status": status, "rejected_by": reviewer_id, "rejected_at": now, "review_note": note, "returned_to_wallet": True}
        else:
            fields = {"status": status, "reviewed_by": reviewer_id, "reviewed_at": now, "review_note": note}

        # Reads for the Finance entry (paid only) happen BEFORE the transaction
        # so it stays short.
        finance = await self._payout_finance_context(withdrawal, reviewer_id) if status == WithdrawalStatus.PAID.value else None
        captain_id = withdrawal["captain_id"]
        if status != WithdrawalStatus.PAID.value:
            await self.get_or_create_wallet(captain_id)

        # ONE transaction (audit A2/CW2): the claim of the current state, the
        # wallet movement + its history row and the Finance entry all land
        # together or not at all. The claim is a guarded write on the current
        # status, so a double-click (or two admins) takes exactly one
        # transition — the loser's write conflicts, retries and sees
        # "already reviewed". A debit that no longer fits the balance rolls
        # the claim back with everything else: nothing to hand back by hand.
        from app.services.customer_wallet_service import in_transaction

        async def _run(s):
            claimed = await self.withdrawal_repo.update_if(withdrawal_id, {"status": withdrawal.get("status")}, fields, session=s)
            if claimed is None:
                raise BadRequestException("This withdrawal request has already been reviewed")
            if current == WithdrawalStatus.PENDING.value and status == WithdrawalStatus.APPROVED.value:
                try:
                    await self._balance_change_in(
                        s, captain_id, -withdrawal["amount"], WalletTransactionType.DEBIT.value, None,
                        "Wallet withdrawal to bank account", False, None,
                    )
                except BadRequestException:
                    # The debit's own wording is about cash bookings; this is
                    # the balance having dropped since the request.
                    raise BadRequestException(
                        f"The captain's wallet no longer has ₹{withdrawal['amount']:g} — reject this request, "
                        "or ask them to request a smaller amount."
                    )
            elif current == WithdrawalStatus.APPROVED.value and status == WithdrawalStatus.REJECTED.value:
                await self._balance_change_in(
                    s, captain_id, withdrawal["amount"], WalletTransactionType.CREDIT.value, None,
                    "Withdrawal cancelled — amount returned to wallet", True, None,
                )
            elif status == WithdrawalStatus.PAID.value and finance is not None:
                await self._post_payout_finance_entry({**withdrawal, "payout_note": note}, finance, reviewer_id, reviewer_role, s)
            return claimed

        claimed = await in_transaction(self.db, _run)
        return serialize_doc(claimed)

    async def _payout_finance_context(self, withdrawal: dict, reviewer_id: str) -> dict | None:
        """What the Finance entry for a paid payout needs, or None when no entry
        is due (a franchise partner pays this center's captains — nothing
        reaches Blussit Finance, same rule as every captain payment)."""
        from app.services.franchise_service import captain_pay_finance_impact

        captain_id = withdrawal.get("captain_id")
        captain = await self.db.users.find_one(
            {"_id": ObjectId(captain_id)}, {"full_name": 1, "service_center_id": 1},
        ) if ObjectId.is_valid(captain_id or "") else None
        center_id = (captain or {}).get("service_center_id")
        center = await self.db.service_centers.find_one({"_id": ObjectId(center_id)}) if center_id and ObjectId.is_valid(center_id) else None
        if not captain_pay_finance_impact(center):
            return None
        reviewer = await self.db.users.find_one({"_id": ObjectId(reviewer_id)}, {"full_name": 1}) if ObjectId.is_valid(reviewer_id or "") else None
        return {
            "captain_name": (captain or {}).get("full_name") or "Captain",
            "center_id": center_id,
            "done_by": (reviewer or {}).get("full_name") or "Admin",
        }

    async def _post_payout_finance_entry(self, withdrawal: dict, finance: dict, reviewer_id: str, reviewer_role: str, session) -> None:
        """The bank transfer that settles an approved withdrawal is money out of
        the business (audit FN1). One locked Finance debit per request —
        idempotent on (source, source_id), written inside the same transaction
        as the 'paid' status so one can never exist without the other."""
        from app.services.finance_service import FinanceService
        from app.utils.timezone import now_ist

        amount_paise = int(round(float(withdrawal["amount"]) * 100))
        if amount_paise <= 0:
            return
        await FinanceService(self.db).create_system_entry(
            title=f"Captain wallet payout — {finance['captain_name']}"[:120],
            type="debit", amount_paise=amount_paise, category="Captain Wallet Payout",
            source="wallet_withdrawal", source_id=str(withdrawal["_id"]),
            service_center_id=finance["center_id"], done_by=finance["done_by"],
            actor_id=reviewer_id or "system", actor_role=reviewer_role or "admin",
            entry_date=now_ist().date().isoformat(), description=(withdrawal.get("payout_note") or "")[:400], session=session,
        )

    async def update_bank_details(self, captain_id: str, payload: dict) -> dict:
        wallet = await self.get_or_create_wallet(captain_id)
        updated = await self.wallet_repo.update_by_id(str(wallet["_id"]), payload)
        return serialize_doc(updated)
