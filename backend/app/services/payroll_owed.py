"""
What a captain is OWED, as people read it.

The payroll ledger's dues (earned − paid) still counts commission on bookings that staff marked "Already Paid": marking moves
no money, so unless an advance/payout was ALSO recorded the ledger keeps owing them. Founder rule (2026-12-26): a booking
marked paid is paid — it is not owed, and it comes back only when it is marked unpaid. `marked_not_owed` is the one place that
works out how much of the ledger's dues that is, so every screen that says "owed" (dashboard, breakdown, pay preview, the
captain's own page, Finance → Payable, leaving checks) subtracts the same number. The ledger itself and its reconciliation
checks keep using the raw sum.

Per captain:  unsettled = commission on bookings not settled;  other = dues − unsettled  (what is owed beyond those);
              not_owed = max(0, min(standing marks, other)).
When a real advance/payout covers the marked bookings, `other` is not positive and nothing is taken off twice.
"""
from bson import ObjectId

from app.services.payroll_base import ist_day


async def unsettled_commission(db, cid: str, session=None) -> tuple[list[dict], int]:
    """Completed bookings whose commission is not settled yet: ([{booking_id, booking_number, day, commission_paise,
    unsettled_paise}], their sum)."""
    totals = {
        r["_id"]: int(r["p"] or 0) for r in await db.payroll_ledger.aggregate([
            {"$match": {"captain_id": cid, "kind": {"$in": ["commission", "commission_adjust"]}, "booking_id": {"$type": "string"}}},
            {"$group": {"_id": "$booking_id", "p": {"$sum": "$amount_paise"}}},
        ], session=session).to_list(length=None)
    }
    ids = [ObjectId(b) for b in totals if ObjectId.is_valid(b)]
    rows, total = [], 0
    if ids:
        for b in await db.bookings.find({"_id": {"$in": ids}}, {"booking_number": 1, "completed_at": 1, "commission_settled_by": 1}, session=session).to_list(length=len(ids)):
            bid = str(b["_id"])
            settled = int(((b.get("commission_settled_by") or {}).get(cid)) or 0)
            left = totals.get(bid, 0) - settled
            if left == 0:
                continue
            total += left
            rows.append({"booking_id": bid, "booking_number": b.get("booking_number"), "day": ist_day(b.get("completed_at")),
                         "commission_paise": totals.get(bid, 0), "unsettled_paise": left})
    return rows, total


async def standing_marks(db, cid: str, session=None) -> list[dict]:
    """Bookings currently marked "Already Paid" by hand: [{booking_number, amount_paise}] (amount > 0)."""
    rows = await db.payroll_settlements.aggregate([
        {"$match": {"captain_id": cid, "kind": {"$in": ["mark", "unmark"]}}},
        {"$group": {"_id": "$booking_id", "p": {"$sum": "$amount_paise"}, "n": {"$first": "$booking_number"}}},
        {"$match": {"p": {"$gt": 0}}},
    ], session=session).to_list(length=500)
    return sorted(({"booking_number": r.get("n"), "amount_paise": int(r["p"])} for r in rows), key=lambda r: str(r["booking_number"]))


async def marked_not_owed(db, dues_by_captain: dict[str, int], session=None) -> dict[str, int]:
    """{captain_id: paise of the ledger's dues that sit on bookings marked paid}, only for captains that have any. Needs each
    captain's raw ledger dues (callers already hold them)."""
    if not dues_by_captain:
        return {}
    ids = list(dues_by_captain)
    marked = {
        r["_id"]: int(r["p"] or 0) for r in await db.payroll_settlements.aggregate([
            {"$match": {"captain_id": {"$in": ids}, "kind": {"$in": ["mark", "unmark"]}}},
            {"$group": {"_id": "$captain_id", "p": {"$sum": "$amount_paise"}}},
            {"$match": {"p": {"$gt": 0}}},
        ], session=session).to_list(length=None)
    }
    out: dict[str, int] = {}
    for cid, total_marked in marked.items():
        _rows, unsettled = await unsettled_commission(db, cid, session)
        flagged = max(0, min(total_marked, int(dues_by_captain[cid]) - unsettled))
        if flagged:
            out[cid] = flagged
    return out


async def owed_figures(db, repo, captain_id: str, session=None) -> dict:
    """`repo.dues` for one captain with the marked-paid part taken off: same keys, `dues_paise` is what is owed,
    plus `ledger_dues_paise` (raw) and `marked_not_owed_paise`."""
    figures = await repo.dues(captain_id, session=session)
    off = (await marked_not_owed(db, {captain_id: figures["dues_paise"]}, session)).get(captain_id, 0)
    return {**figures, "ledger_dues_paise": figures["dues_paise"], "dues_paise": figures["dues_paise"] - off, "marked_not_owed_paise": off}
