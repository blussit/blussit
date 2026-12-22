"""
RefundMoney — what happens to the BOOKS when an admin settles a refund due BY HAND (docs/MONEY_SINGLE_SOURCE.md §8).

A refund due is money a customer paid above the bill that the system never credits to a wallet by itself. When the admin chooses
"Refund Manually" the money leaves the business (UPI / bank / cash) — so the books must show it, in ONE transaction with the
booking's own change:

  1. an ENTITY EVENT (`money_events.record_entity_event`, entity `refund`, kind `manual_refund`, amount −paise) — the history;
  2. a locked FINANCE entry (category "Customer Refund", source `customer_refund`, tagged to the booking's center, idempotent on
     its key) for the part that was still inside the booking's received money (`held`). That entry is read as PAID-BACK money
     (`report_buckets.manual_refunds` → `PaymentService._paid_back`), exactly like a manager payback: Money Received drops by it on
     every screen. FinanceService.summary leaves it out of the debits it sums, so the same rupee is never taken off twice.

Gateway (Razorpay) refunds and manager paybacks already net correctly through their own buckets — they never come here. A refund
whose money was never in Money Received (a duplicate payment, a vanished booking, a custom-plan car — its plan sale already
dropped when the refund was declared) records the event only: `held_paise = 0` writes no Finance entry.
"""
from __future__ import annotations

from app.services import money_events

SOURCE = "customer_refund"
CATEGORY = "Customer Refund"


async def record(
    db, session, *, entity_id: str, due_paise: int, held_paise: int, center_id: str | None, actor: dict, note: str, key: str,
    booking_number: str | None = None, customer_id: str | None = None,
) -> dict:
    """Record ONE manual refund settlement inside the caller's transaction.

    `due_paise`   what was paid back to the customer (the refund due that was settled).
    `held_paise`  the part of it that was still counted in the booking's received money (≤ due) — the amount Money Received drops by.
    `key`         deterministic from the settlement (e.g. `refunddue-manual:{booking}:{ts}`); a replay changes nothing.
    Returns {"event": bool, "finance_entry": id | None}."""
    due_paise, held_paise = int(max(0, due_paise)), int(max(0, min(held_paise, due_paise)))
    event = await money_events.record_entity_event(
        db, session, "refund", entity_id, "manual_refund", -due_paise, key=f"rf:{key}", actor=actor, center_id=center_id,
        customer_id=customer_id, detail={"note": (note or "")[:200], "held_paise": held_paise, "booking_number": booking_number},
    )
    entry = None
    if held_paise > 0:
        from app.services.finance_service import FinanceService

        made = await FinanceService(db).create_system_entry(
            title=f"Customer refund{f' — {booking_number}' if booking_number else ''}", type="debit", amount_paise=held_paise,
            category=CATEGORY, source=SOURCE, source_id=key, service_center_id=center_id, done_by=(actor or {}).get("name") or "Admin",
            actor_id=(actor or {}).get("id") or "system", actor_role=(actor or {}).get("role") or "admin",
            description=(note or "")[:300], session=session,
        )
        entry = made.get("id")
    return {"event": event is not None, "finance_entry": entry}
