"""
Money REVIEW — the "Needs Review" report for OLDER bookings (docs/MONEY_SINGLE_SOURCE.md §4 stage 3, §5.4, §6.3).

Founder request (12-21): "for previous bookings … highlight those and ask for fix with suggestion". Every booking whose money
does not add up is HIGHLIGHTED, shows ONE plain-words SUGGESTED FIX with the numbers (current → suggested) and the action that
carries it out, and WAITS for an admin to approve it — one at a time, or "Fix Selected" where every ticked row is still re-read
and re-checked at its own click. Nothing is ever fixed by itself.

What it uses (nothing here is a new formula):
  * the D / X checks of `money_invariants` over the booking + the batched rows of the other tables (`MoneyCheckService.load_related`
    — one `$in` query per table for a whole page, never per row);
  * the payroll Difference (`payroll_difference`): a booking whose payroll is already paid is "Needs Your Decision: Payroll Already
    Paid — Add A New Dated Entry?" — never fixed automatically;
  * `money_events.parity`: does the booking's money history (events) agree with the booking's own numbers? (information only —
    the history catches up on the next money change; it never blocks or changes a number).
Reference rule (founder 12-20): the booking's OWN received amount is the truth; other tables are corrected TO it. A booking whose
received amount is itself inconsistent with its bill is "Needs Your Decision".

The only thing stored is a tiny derived marker on the booking — `money_review: {codes, status, at}` — written ONLY by this module
(the scan, and the fixes/decisions that refresh it), so Admin Bookings can filter "Needs Money Review" without a join. It is a
cache: it never feeds a money figure, never changes `money_rev`, and a stale marker is cleaned the first time the row is read.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import UpdateOne

from app.services import booking_money as bm
from app.services import money_events
from app.services import money_invariants as inv
from app.services.money_check_service import FIX_LABELS, MAX_PAGE, MoneyCheckService, _HEALTH_EXCLUDE, _inr, fixer_for, is_acked, present

logger = logging.getLogger(__name__)

STATUS_FIX, STATUS_DECIDE, STATUS_INFO, STATUS_CLEAN = "fix", "decide", "info", "clean"
PAGE_SIZE = MAX_PAGE
MAX_SCAN_SLICE = 500
DEFAULT_SCAN_SLICE = 200
# Everything a finding may be called, in plain words (the codes of money_check_service.CHECK_NAMES plus the two this report adds).
NAMES = {
    "D1": "Received By Method", "D2": "Amount Due", "D3": "Received Vs Bill", "D4": "Captain Cash", "D5": "Captain + Platform Share", "D6": "Bill Rows",
    "D7": "Discount Parts", "D8": "Refund Due", "D9": "Tip", "D10": "Payroll", "D11": "Captain Wallet",
    "X1": "Captain Wallet Rows", "X2": "Payroll Rows", "X3": "Customer Wallet Rows", "X4": "Cash Receipts", "X5": "Gateway Orders", "X6": "Paybacks",
    "X7": "History Row", "D12": "Completed, Payment Due", "X8": "Plan Counters", "X9": "Franchise Rows", "PAYROLL": "Payroll Already Paid", "E1": "Money History",
}


# ---------------------------------------------------------------------------------------------------------------------
# pure: one finding → one plain sentence + the numbers + the action


def _num(v: Any) -> Any:
    return round(float(v), 2) if isinstance(v, (int, float)) and not isinstance(v, bool) else v


def _txt(v: Any) -> str:
    return _inr(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)


def suggest(booking: dict, finding: dict) -> dict:
    """One review line for a check finding: `{code, name, status, suggestion, current, suggested, actions[]}`.
    status ∈ can_fix | needs_decision | info. `current` = what the booking says, `suggested` = what it should say."""
    p = present(booking, finding)
    code = finding["code"]
    cur, sug = p["booking_says"], p["other_says"]
    fixer = fixer_for(finding) if not p["acked"] else None
    if finding["severity"] == inv.INFO:
        status = "info"
    elif fixer and not finding.get("needs_decision"):
        status = "can_fix"
    else:
        status = "needs_decision"
    c, s = _txt(cur), _txt(sug)
    text: str
    if status == "can_fix":
        if code == "D1":
            text = f"Cash and online add up to {c} but the customer paid {s} — lower the cash received to {s}."
        elif code == "D2":
            text = (f"Amount due shows {c} but the amounts say {s} — correct the amount due to {s}." if isinstance(cur, (int, float))
                    else f"Payment status says '{c}' but the amounts say '{s}' — correct the status to '{s}'.")
        elif code == "D4":
            text = f"Captain cash held shows {c} but the customer paid {s} — lower the captain's held cash to {s}."
        elif code == "D9":
            text = "The tip is missing from the money it was paid in — move it there; the total received stays the same."
        elif code in ("D11", "X1"):
            text = f"Captain wallet shows {c} for this booking but it should be {s} — correct the captain wallet posting."
        else:
            text = f"{finding['message']} — approve to correct it to {s}."
    elif status == "needs_decision":
        if code == "D3":
            text = f"The customer paid {c} against a bill of {s} — refund the extra, or leave it as it is."
        elif code == "D1" and finding.get("handed_in"):
            text = (f"The customer paid {s} but {c} was recorded, and the captain already handed it in — the extra was a discount nobody received. "
                    f"Correct the cash, the captain's hand-in and its receipt to {s}; the captain's wallet balance does not change. Or leave it as it is.")
        elif code == "D1" and finding.get("online"):
            text = f"Online money recorded ({c}) is above what the booking received ({s}) and no gateway payment exists for it — lower the online amount to {s}, or leave it as it is."
        elif code == "D1" and finding.get("wallet_left"):
            text = (f"The customer still has {_inr(finding['wallet_left'])} in their wallet for this booking — take it back from their wallet "
                    f"(Customers → Wallet → Adjust), then fix the cash; or leave it as it is.")
        elif code == "D1":
            text = f"Online money recorded ({c}) is above what the booking received ({s}) — the customer may be owed a refund; decide."
        elif code == "D4":
            text = f"Captain is recorded holding {c} but only {s} was received — check the cash, then decide."
        elif code == "D12":
            from app.services.payroll_base import ist_day

            day = ist_day((booking or {}).get("completed_at")) or "an earlier day"
            reason = ((booking or {}).get("completed_unpaid") or {}).get("reason")
            text = (f"Completed on {day} but {_inr(finding['found'])} is still due"
                    + (f" (marked: {reason})" if reason else "")
                    + " — ask the captain if cash was taken, then record the payment, or leave it if the customer owes it.")
        elif code in ("D8",):
            text = f"{finding['message']} — check the refund and decide."
        else:
            text = f"{finding['message']} — needs your decision."
    else:
        text = f"{finding['message']} — nothing to do; named so the books explain themselves."
    actions: list[dict] = []
    if status == "can_fix":
        actions.append({"type": "fix", "label": "Approve Fix", "code": code})
    if status == "needs_decision" and fixer and finding.get("fix_label"):
        # a decision that still has ONE safe fix on offer (e.g. lower an online amount nobody paid): the admin picks Fix or Leave.
        actions.append({"type": "fix", "label": finding["fix_label"], "code": code})
    if status == "needs_decision" and code == "D12":
        actions.append({"type": "pay", "label": "Record Payment", "code": code})
    if status == "needs_decision" and p["can_leave"]:
        actions.append({"type": "leave", "label": "Leave As It Is", "code": code})
    if status == "needs_decision":
        actions.append({"type": "open", "label": "Open Booking", "code": code})
    return {
        "code": code, "name": NAMES.get(code, code), "status": status, "suggestion": text, "current": _num(cur), "suggested": _num(sug),
        "fix_label": finding.get("fix_label") or FIX_LABELS.get(code), "actions": actions,
    }


def payroll_item(diff: dict, names: dict[str, str]) -> dict | None:
    """The 'Payroll Already Paid' review line from the payroll Difference (None when there is nothing to decide)."""
    if not diff or not diff.get("done") or not diff.get("difference_paise") or diff.get("acked"):
        return None
    items = [
        {**i, "captain_name": names.get(i.get("captain_id")), "difference": bm.r2(int(i.get("difference_paise") or 0) / 100)}
        for i in diff.get("items") or [] if int(i.get("difference_paise") or 0)
    ] or [{"captain_id": diff.get("captain_id"), "captain_name": names.get(diff.get("captain_id")), "posted_paise": diff["posted_paise"],
           "target_paise": diff["target_paise"], "difference_paise": diff["difference_paise"], "difference": bm.r2(diff["difference_paise"] / 100)}]
    posted, correct, d = diff["posted_paise"] / 100, diff["target_paise"] / 100, diff["difference_paise"] / 100
    return {
        "code": "PAYROLL", "name": NAMES["PAYROLL"], "status": "needs_decision",
        "suggestion": (f"Needs Your Decision: Payroll Already Paid — Add A Correction Entry? Posted {_inr(posted)}, this booking now earns {_inr(correct)} "
                       f"(difference {_inr(d)}). Add a correction entry of {_inr(d)}, or leave payroll as it is."),
        "current": _num(posted), "suggested": _num(correct), "difference": _num(d), "items": items, "fix_label": None,
        "actions": [{"type": "payroll_add", "label": "Add Correction Entry"}, {"type": "payroll_leave", "label": "Leave Payroll As It Is"}],
    }


def parity_item(booking: dict, events: list[dict]) -> dict | None:
    """Information only: the booking's money history disagrees with the booking's own numbers (a writer skipped the log). It
    catches itself up on the next money change; nothing to approve."""
    if not events:
        return None
    gaps = money_events.parity(booking, events)
    if not gaps:
        return None
    keys = ", ".join(sorted({g["key"] for g in gaps}))
    return {
        "code": "E1", "name": NAMES["E1"], "status": "info", "current": None, "suggested": None, "fix_label": None, "actions": [],
        "suggestion": f"The money history is behind this booking's numbers ({keys}) — it catches up on the next money change; nothing to approve.",
    }


def classify(lines: list[dict]) -> str:
    if any(i["status"] == "needs_decision" for i in lines):
        return STATUS_DECIDE
    if any(i["status"] == "can_fix" for i in lines):
        return STATUS_FIX
    return STATUS_INFO if lines else STATUS_CLEAN


def marker_of(lines: list[dict], now: datetime | None = None) -> dict | None:
    """The cache stored on the booking: only what an admin has to act on (fix / decide) — info lines never flag a booking."""
    todo = [i for i in lines if i["status"] in ("can_fix", "needs_decision")]
    if not todo:
        return None
    return {"codes": sorted({i["code"] for i in todo}), "status": STATUS_DECIDE if any(i["status"] == "needs_decision" for i in todo) else STATUS_FIX,
            "at": now or datetime.now(timezone.utc)}


# ---------------------------------------------------------------------------------------------------------------------
# the service


class MoneyReviewService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.check = MoneyCheckService(db)

    # ------------------------------------------------------------------ analysis (batched)

    async def _events(self, ids: list[str]) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        if not ids:
            return out
        async for e in self.db.booking_adjustments.find(
            {"booking_id": {"$in": ids}, "ledger_event": True}, {"booking_id": 1, "seq": 1, "kind": 1, "amount_paise": 1, "detail": 1, "ledger_event": 1},
        ):
            out.setdefault(e["booking_id"], []).append(e)
        return out

    async def analyse(self, bookings: list[dict]) -> dict[str, list[dict]]:
        """Review lines per booking id. ≤ 11 + 2 queries for ANY number of bookings (one per table), never per row."""
        ids = [str(b["_id"]) for b in bookings]
        if not ids:
            return {}
        related = await self.check.load_related(bookings)
        diffs = await self.check._difference(bookings, related)  # noqa: SLF001 — one payroll Difference reader
        events = await self._events(ids)
        captain_ids = [i.get("captain_id") for d in diffs.values() for i in (d.get("items") or [])] + [d.get("captain_id") for d in diffs.values()]
        names = await self.check._names([c for c in captain_ids if c])  # noqa: SLF001
        out: dict[str, list[dict]] = {}
        for b in bookings:
            bid = str(b["_id"])
            findings = [f for f in self.check._findings(b, related.get(bid, {})) if not is_acked(b, f)]  # noqa: SLF001
            diff = diffs.get(bid)
            pay = payroll_item(diff, names) if diff else None
            if pay:  # the dedicated payroll line replaces the plain 'commission differs' findings
                findings = [f for f in findings if f["code"] not in ("D10", "X2")]
            lines = [suggest(b, f) for f in findings]
            if pay:
                lines.append(pay)
            par = parity_item(b, events.get(bid) or [])
            if par:
                lines.append(par)
            out[bid] = lines
        return out

    # ------------------------------------------------------------------ marker

    async def refresh_marker(self, booking_id: str) -> str | None:
        """Re-run the review for ONE booking and set / clear its marker (called after a fix, a Leave As It Is and a payroll
        decision). A cache write: no `money_rev` bump, no `updated_at`. Returns the new marker status (None = clean)."""
        if not ObjectId.is_valid(booking_id or ""):
            return None
        b = await self.db.bookings.find_one({"_id": ObjectId(booking_id)})
        if not b or b.get("is_deleted"):
            return None
        lines = (await self.analyse([b])).get(booking_id, [])
        marker = marker_of(lines)
        await self.db.bookings.update_one({"_id": b["_id"]}, {"$set": {"money_review": marker}} if marker else {"$unset": {"money_review": ""}})
        return marker["status"] if marker else None

    # ------------------------------------------------------------------ scan (admin-run, a bounded slice per call)

    async def scan(self, *, days: int | None = 90, center_id: str | None = None, cursor: str | None = None, limit: int = DEFAULT_SCAN_SLICE) -> dict:
        """Review one slice of bookings in the window (oldest `_id` first) and set / clear their markers. The caller loops with
        `next_cursor` until `done`. Reads the bookings + one batched read per other table; writes ONLY the small markers."""
        limit = max(1, min(int(limit or DEFAULT_SCAN_SLICE), MAX_SCAN_SLICE))
        flt: dict = {"is_deleted": {"$ne": True}}
        if days:
            flt["scheduled_date"] = {"$gte": datetime.now() - timedelta(days=int(days))}
        if center_id:
            flt["service_center_id"] = center_id
        if cursor and ObjectId.is_valid(cursor):
            flt["_id"] = {"$gt": ObjectId(cursor)}
        batch = [b async for b in self.db.bookings.find(flt, _HEALTH_EXCLUDE).sort("_id", 1).limit(limit)]
        analysed = await self.analyse(batch)
        ops: list[UpdateOne] = []
        counts = {"fix": 0, "decide": 0, "info": 0, "clean": 0}
        now = datetime.now(timezone.utc)
        for b in batch:
            lines = analysed.get(str(b["_id"]), [])
            counts[classify(lines)] += 1
            marker = marker_of(lines, now)
            old = b.get("money_review") or {}
            if marker is None and old:
                ops.append(UpdateOne({"_id": b["_id"]}, {"$unset": {"money_review": ""}}))
            elif marker and (old.get("codes") != marker["codes"] or old.get("status") != marker["status"]):
                ops.append(UpdateOne({"_id": b["_id"]}, {"$set": {"money_review": marker}}))
        if ops:
            await self.db.bookings.bulk_write(ops, ordered=False)
        return {
            "scanned": len(batch), "flagged": counts["fix"] + counts["decide"], **{f"{k}_count": v for k, v in counts.items()},
            "next_cursor": str(batch[-1]["_id"]) if batch else cursor, "done": len(batch) < limit,
        }

    # ------------------------------------------------------------------ the list the admin reviews

    async def listing(self, *, page: int = 1, page_size: int = PAGE_SIZE, status: str | None = None, code: str | None = None, center_id: str | None = None,
                      captain_id: str | None = None) -> dict:
        """The marked bookings, newest first, each with its LIVE review lines (re-run now, so what the admin sees is what a click
        would act on). A row that turned out clean is un-marked and left out."""
        page = max(1, int(page))
        page_size = max(1, min(int(page_size), PAGE_SIZE))
        flt: dict = {"is_deleted": {"$ne": True}, "money_review.status": {"$in": [status] if status in (STATUS_FIX, STATUS_DECIDE) else [STATUS_FIX, STATUS_DECIDE]}}
        if code:
            # one check ("D1") or several ("D1,D3,D4") — the cash / received dialogs open this same list pre-filtered
            wanted = [c for c in code.split(",") if c]
            flt["money_review.codes"] = wanted[0] if len(wanted) == 1 else {"$in": wanted}
        if center_id:
            flt["service_center_id"] = center_id
        if captain_id:
            flt["captain_id"] = captain_id
        total = await self.db.bookings.count_documents(flt)
        rows = await self.db.bookings.find(flt).sort([("scheduled_date", -1), ("_id", -1)]).skip((page - 1) * page_size).limit(page_size).to_list(length=page_size)
        analysed = await self.analyse(rows)
        from app.services.booking_service import BookingService

        enriched = {d["id"]: d for d in await BookingService(self.db)._enrich_bookings(rows)}  # noqa: SLF001 — customer / car type / service labels
        centers = {str(c["_id"]): c.get("name") async for c in self.db.service_centers.find({"_id": {"$in": [ObjectId(r["service_center_id"]) for r in rows if r.get("service_center_id") and ObjectId.is_valid(r["service_center_id"])]}}, {"name": 1})}
        out: list[dict] = []
        cleared: list[ObjectId] = []
        summary = {"fix": 0, "decide": 0}
        for b in rows:
            bid = str(b["_id"])
            lines = analysed.get(bid, [])
            row_status = classify(lines)
            if row_status in (STATUS_CLEAN, STATUS_INFO):
                cleared.append(b["_id"])
                continue
            e = enriched.get(bid, {})
            summary[row_status] += 1
            out.append({
                "booking_id": bid, "booking_number": b.get("booking_number"), "scheduled_date": e.get("scheduled_date"), "scheduled_slot": b.get("scheduled_slot"),
                "customer_name": e.get("customer_name"), "service_center_id": b.get("service_center_id"), "center_name": centers.get(b.get("service_center_id") or ""),
                "car_type": e.get("vehicle_type_name"), "service": e.get("combo_name") or ", ".join(e.get("service_names") or []) or None,
                "total": bm.total_of(b), "received": bm.amount_paid_of(b), "status": row_status, "findings": lines,
            })
        if cleared:
            await self.db.bookings.update_many({"_id": {"$in": cleared}}, {"$unset": {"money_review": ""}})
        counts = {s: await self.db.bookings.count_documents({"is_deleted": {"$ne": True}, "money_review.status": s, **({"service_center_id": center_id} if center_id else {})}) for s in (STATUS_FIX, STATUS_DECIDE)}
        # The list is a cache of the last scan (plus what each click re-checks): say WHEN it was last scanned.
        newest = await self.db.bookings.find_one({"is_deleted": {"$ne": True}, "money_review.at": {"$exists": True}, **({"service_center_id": center_id} if center_id else {})},
                                                 {"money_review.at": 1}, sort=[("money_review.at", -1)])
        as_of = ((newest or {}).get("money_review") or {}).get("at")
        return {"page": page, "page_size": page_size, "total": total, "rows": out, "cleared": len(cleared), "counts": counts,
                "as_of": as_of.isoformat() if hasattr(as_of, "isoformat") else as_of}

    # ------------------------------------------------------------------ approve

    async def fix_selected(self, items: list[dict], actor: dict) -> dict:
        """'Fix Selected' / 'Approve Fix': every ticked (booking, code) pair is fixed on its OWN — re-read, re-checked and written
        guarded on the values it read (`MoneyCheckService.fix`); a payroll-paid booking or a difference that needs a person is
        refused as 'needs_decision', never fixed. Markers are refreshed by each fix."""
        result = await self.check.fix_selected(items, actor)
        for bid in {i["booking_id"] for i in items[:MAX_PAGE]}:
            try:
                await self.refresh_marker(bid)
            except Exception:  # noqa: BLE001 — the fix already happened; the marker is only a cache
                logger.warning("Money review: marker refresh failed for %s", bid, exc_info=True)
        return result

    async def one(self, booking_id: str, actor: dict) -> dict:
        """The review lines of one booking, live (the drawer / a row refresh)."""
        b = await self.check._booking(booking_id, actor)  # noqa: SLF001 — same scope rules as the Money Check
        lines = (await self.analyse([b])).get(booking_id, [])
        return {"booking_id": booking_id, "booking_number": b.get("booking_number"), "status": classify(lines), "findings": lines}
