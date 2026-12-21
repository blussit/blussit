"""Payroll Difference — what a booking's commission is worth NOW versus what payroll already posted,
and the two things an admin may do about it once the captain has been PAID (MONEY_SINGLE_SOURCE §6.3).

Founder rule (2026-12-21): payroll already paid / invoiced for a completed booking is never touched
automatically. The commission sync (payroll_commission) still keeps `commission_paid_target_paise`
current, so the gap is always visible; nothing is posted into paid money until an admin decides:

  * `add_dated_entry`  — ONE new commission row dated today (a correction after payment). The next
                         commission invoice picks it up as the existing "revised" line.
  * `ack_difference`   — "Leave Payroll As It Is". Remembered on the booking (`money_ack.payroll`)
                         and as an amount-0 `ack` event row, keyed to the exact (posted, target) pair,
                         so a later change that moves either number re-opens the item.

Everything here reads the ledger (Σ of `payroll_ledger` commission rows) as the truth for "posted";
the booking's `commission_posted_paise` is only a cache.

Public API (other workers code against exactly these):
  payroll_done_map(db, bookings, session=None)        ≤ 3 batched queries for any list
  payroll_difference_map(db, bookings, session=None)  + 1 ledger aggregate
  add_dated_entry(db, booking_id, captain_id, admin, reason, session=None)
  ack_difference(db, booking_id, captain_id, admin, reason, session=None)
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from app.core.authz import ensure_own_center
from app.core.exceptions import BadRequestException, NotFoundException
from app.services.customer_wallet_service import in_transaction

logger = logging.getLogger(__name__)

LIVE_INVOICE_STATUS = ("paid", "issued")
_DONE_PROJECTION = {
    "commission_captain_id": 1, "commission_target_captain_id": 1, "commission_posted_paise": 1, "commission_paid_target_paise": 1,
    "commission_settled_by": 1, "commission_base_paise": 1, "commission_rev": 1, "captain_id": 1, "service_center_id": 1,
    "booking_number": 1, "money_ack": 1, "completed_at": 1, "commission_mode_snapshot": 1, "commission_rate_snapshot": 1,
}


def _oid(x) -> ObjectId | None:
    return ObjectId(str(x)) if ObjectId.is_valid(str(x or "")) else None


async def _load(db, bookings, session=None) -> dict[str, dict]:
    """{booking_id: doc} for a list of docs and/or ids (one query for the ids that were not already docs)."""
    docs: dict[str, dict] = {}
    ids: list[ObjectId] = []
    for x in bookings or []:
        if isinstance(x, dict):
            docs[str(x["_id"])] = x
        elif _oid(x) is not None:
            ids.append(_oid(x))
    ids = [i for i in ids if str(i) not in docs]
    if ids:
        for d in await db.bookings.find({"_id": {"$in": ids}}, _DONE_PROJECTION, session=session).to_list(length=len(ids)):
            docs[str(d["_id"])] = d
    return docs


# ---------------------------------------------------------------- is payroll done?


async def payroll_done_map(db, bookings, session=None) -> dict[str, dict]:
    """Which of these bookings already have commission PAID out (or invoiced)?

    `bookings` = docs and/or ids. Returns {booking_id: {done, captain_id, settled_paise, settled_by, invoiced_by, reasons[]}}:
      settled_by   {captain_id: paise}  net of `payroll_settlements` (settle/mark − unsettle/unmark), never lower than
                   the booking's own `commission_settled_by` copy — whichever shows MORE is trusted (freeze more, never less)
      invoiced_by  [captain_id]         captains with a line on a live (paid/issued) invoice for the booking
      settled_paise Σ settled_by
    A booking is done when any captain has a settled amount > 0 or an invoiced line. At most 3 queries for the whole
    list, however long: the booking docs (only for ids), `payroll_settlements` (one `$group`), `payroll_invoices` (one find);
    all indexed on `booking_id` (payroll_repository.py)."""
    docs = await _load(db, bookings, session)
    out: dict[str, dict] = {}
    for bid, b in docs.items():
        by = {c: int(p or 0) for c, p in (b.get("commission_settled_by") or {}).items() if int(p or 0) > 0}
        out[bid] = {"done": False, "captain_id": b.get("commission_captain_id"), "settled_paise": 0, "settled_by": by, "invoiced_by": [], "reasons": []}
    if not out:
        return out
    ids = list(out)
    for r in await db.payroll_settlements.aggregate([
        {"$match": {"booking_id": {"$in": ids}}},
        {"$group": {"_id": {"b": "$booking_id", "c": "$captain_id"}, "p": {"$sum": "$amount_paise"}}},
    ], session=session).to_list(length=None):
        item = out.get(r["_id"]["b"])
        if item is not None and int(r["p"] or 0) > 0:
            c = r["_id"]["c"]
            item["settled_by"][c] = max(item["settled_by"].get(c, 0), int(r["p"]))
    for inv in await db.payroll_invoices.find(
        {"status": {"$in": list(LIVE_INVOICE_STATUS)}, "lines.booking_id": {"$in": ids}}, {"number": 1, "captain_id": 1, "lines.booking_id": 1}, session=session,
    ).to_list(length=None):
        for line in inv.get("lines") or []:
            item = out.get(line.get("booking_id"))
            if item is not None:
                if inv.get("captain_id") not in item["invoiced_by"]:
                    item["invoiced_by"].append(inv.get("captain_id"))
                item["reasons"].append(f"invoice:{inv.get('number')}")
    for item in out.values():
        item["settled_paise"] = sum(item["settled_by"].values())
        item["reasons"] = [f"settled:{c}" for c in item["settled_by"]] + item["reasons"]
        item["done"] = bool(item["settled_by"] or item["invoiced_by"])
    return out


async def ledger_totals(db, booking_ids: list[str], session=None) -> dict[str, dict[str, dict[str, int]]]:
    """{booking_id: {captain_id: {"commission": paise, "adjust": paise}}} — Σ of the ledger rows, one aggregate."""
    out: dict[str, dict[str, dict[str, int]]] = {}
    if not booking_ids:
        return out
    for r in await db.payroll_ledger.aggregate([
        {"$match": {"booking_id": {"$in": list(booking_ids)}, "kind": {"$in": ["commission", "commission_adjust"]}}},
        {"$group": {"_id": {"b": "$booking_id", "c": "$captain_id", "k": "$kind"}, "p": {"$sum": "$amount_paise"}}},
    ], session=session).to_list(length=None):
        slot = out.setdefault(r["_id"]["b"], {}).setdefault(r["_id"]["c"], {"commission": 0, "adjust": 0})
        slot["commission" if r["_id"]["k"] == "commission" else "adjust"] += int(r["p"] or 0)
    return out


def covered_floor(done: dict, totals: dict | None, captain_id: str) -> int:
    """Paise of this captain's AUTOMATIC commission posting that payroll has already covered (paid / invoiced) and
    that therefore must never move. Hand extras / cuts (`commission_adjust`) are part of what an invoice settles, so
    they are taken out: the floor is for the engine's own posting only. 0 when nothing was paid."""
    totals = totals or {"commission": 0, "adjust": 0}
    settled = int((done.get("settled_by") or {}).get(captain_id, 0))
    if captain_id in (done.get("invoiced_by") or []):
        settled = max(settled, int(totals["commission"]) + int(totals["adjust"]))  # an invoice line covers whatever existed
    return max(0, settled - int(totals["adjust"])) if settled > 0 else 0


async def paid_floor(db, booking: dict, captain_id: str, session=None) -> int:
    """`covered_floor` for one booking + captain (≤ 4 queries; used inside the commission sync only when it would post)."""
    bid = str(booking["_id"])
    done = (await payroll_done_map(db, [booking], session)).get(bid) or {}
    if not done.get("done"):
        return 0
    totals = (await ledger_totals(db, [bid], session)).get(bid, {}).get(captain_id)
    return covered_floor(done, totals, captain_id)


# ---------------------------------------------------------------- the difference


def ack_is_current(booking: dict, posted_paise: int, target_paise: int) -> bool:
    """True while an admin's "Leave Payroll As It Is" still covers this exact (posted, target) pair. An old decision
    never hides a new difference: if either number moved since, the ack is stale and the booking is flagged again."""
    ack = ((booking.get("money_ack") or {}).get("payroll")) or None
    if not ack:
        return False
    return int(ack.get("posted_paise") or 0) == int(posted_paise) and int(ack.get("target_paise") or 0) == int(target_paise)


async def payroll_difference_map(db, bookings, session=None) -> dict[str, dict]:
    """{booking_id: {captain_id, posted_paise, target_paise, settled_paise, done, difference_paise, acked, reasons[], items[]}}.

    `posted_paise` is Σ of the LEDGER's commission rows over every captain (never the booking copy); `target_paise` is
    what the engine says the booking's commission is now worth (`commission_paid_target_paise`, kept current even when
    frozen); `difference_paise = target − posted`, summed over `items` — one per captain that has posted rows or should
    now earn: {captain_id, posted_paise, target_paise, settled_paise, difference_paise, done}. A reassigned paid booking
    therefore shows the old captain at −posted and the new captain at +target. Bookings with no commission at all
    (no captain, no rows, no target) are left out. Queries: the done map (≤ 3) + 1 ledger aggregate."""
    docs = await _load(db, bookings, session)
    if not docs:
        return {}
    done = await payroll_done_map(db, list(docs.values()), session)
    totals = await ledger_totals(db, list(docs), session)
    out: dict[str, dict] = {}
    for bid, b in docs.items():
        cur = b.get("commission_captain_id")
        want = b.get("commission_target_captain_id") or cur
        target = int(b.get("commission_paid_target_paise") or 0)
        by_captain = totals.get(bid, {})
        if not by_captain and not want and not target:
            continue
        info = done.get(bid) or {"done": False, "settled_by": {}, "invoiced_by": [], "reasons": [], "settled_paise": 0}
        items = []
        for c in sorted(set(by_captain) | ({want} if want else set())):
            posted_c = int((by_captain.get(c) or {}).get("commission", 0))
            target_c = target if c == want else 0
            floor_c = int(info["settled_by"].get(c, 0))
            item_done = floor_c > 0 or c in info["invoiced_by"]
            items.append({
                "captain_id": c, "posted_paise": posted_c, "target_paise": target_c, "settled_paise": floor_c,
                "difference_paise": target_c - posted_c, "done": item_done,
            })
        posted = sum(i["posted_paise"] for i in items)
        diff = sum(i["difference_paise"] for i in items)
        out[bid] = {
            "captain_id": want, "posted_paise": posted, "target_paise": target, "settled_paise": info["settled_paise"], "done": info["done"],
            "difference_paise": diff, "acked": bool(diff) and ack_is_current(b, posted, target), "reasons": info["reasons"], "items": items,
        }
    return out


# ---------------------------------------------------------------- the admin's two decisions


async def add_dated_entry(db, booking_id, captain_id: str, admin, reason: str, session=None) -> dict:
    """"Add Dated Entry": post this captain's difference on this booking (target − Σ ledger commission rows) as ONE new
    `commission` row dated today, `adjustment_kind: "dated_correction"`. The paid rows are never rewritten. It carries `corr`,
    `base_paise`, `rate_percent`, `mode`, `rule`, `event_day` and the admin's reason, key `pcorr:{booking}:{captain}:{corr}`
    (corr = the booking's commission revision), and moves the booking's cached `commission_posted_paise` with it — all in
    ONE transaction together with the audit entry. The captain is told AFTER the commit. Replaying it posts nothing
    (the difference is already 0, and the key is unique). Returns {duplicate, captain_id, amount_paise, posted_paise,
    target_paise, key}."""
    from app.services import payroll_terms as pt
    from app.services.payroll_base import ist_day, rupees_text, today_ist
    from app.services.payroll_service import PayrollService

    oid = _oid(booking_id)
    if oid is None:
        raise NotFoundException("Booking not found")
    reason = (reason or "").strip()
    if not reason:
        raise BadRequestException("Say why the dated entry is being added.")
    if not _oid(captain_id):
        raise BadRequestException("Pick the captain this entry is for.")
    svc = PayrollService(db)
    who = await svc.actor_info(admin)
    first = await db.bookings.find_one({"_id": oid}, {"service_center_id": 1})
    if not first:
        raise NotFoundException("Booking not found")
    ensure_own_center(admin.role, admin.service_center_id, first.get("service_center_id"))
    captain = await db.users.find_one({"_id": _oid(captain_id), "role": "captain"}, {"full_name": 1, "pay": 1, "service_center_id": 1, "created_at": 1})
    if not captain:
        raise BadRequestException("That captain was not found.")

    async def _do(s):
        b = await db.bookings.find_one({"_id": oid}, session=s)
        item = ((await payroll_difference_map(db, [b], s)).get(str(oid)) or {"items": []})
        mine = next((i for i in item["items"] if i["captain_id"] == captain_id), None)
        diff = int(mine["difference_paise"]) if mine else 0
        if diff == 0:
            return {"duplicate": True, "captain_id": captain_id, "amount_paise": 0, "posted_paise": int(mine["posted_paise"]) if mine else 0,
                    "target_paise": int(mine["target_paise"]) if mine else 0, "key": None}
        rev0 = int(b.get("commission_rev") or 0)
        key = f"pcorr:{oid}:{captain_id}:{rev0}"
        cur = b.get("commission_captain_id")
        want = b.get("commission_target_captain_id") or cur
        sets: dict = {"commission_rev": rev0 + 1, "updated_at": datetime.now(timezone.utc)}
        unsets: dict = {"money_ack.payroll": ""}
        mode, rate = b.get("commission_mode_snapshot"), b.get("commission_rate_snapshot")
        if captain_id == want:
            sets["commission_posted_paise"] = int(mine["target_paise"])
            if cur != captain_id:  # the booking now follows the captain who should earn it
                mode, rate = pt.commission_percent_at(captain, ist_day(b.get("completed_at")) or today_ist())
                sets.update({
                    "commission_captain_id": captain_id, "commission_mode_snapshot": mode, "commission_rate_snapshot": rate,
                    "commission_state": "accrued", "commission_settled_paise": int((b.get("commission_settled_by") or {}).get(captain_id, 0)),
                })
                unsets.update({"commission_override_paise": "", "commission_override_percent": "", "commission_override_reason": "", "commission_plan_wash_paise": ""})
            unsets["commission_target_captain_id"] = ""
        elif captain_id == cur:
            sets["commission_posted_paise"] = int(mine["posted_paise"]) + diff
        done = await db.bookings.update_one(
            {"_id": oid, "commission_rev": b.get("commission_rev")}, {"$set": sets, "$unset": unsets}, session=s,
        )
        if not done.modified_count:
            raise BadRequestException("The booking just changed — refresh and try again.")
        number = b.get("booking_number")
        await svc.post({
            "captain_id": captain_id, "service_center_id": captain.get("service_center_id") or b.get("service_center_id"), "kind": "commission",
            "amount_paise": diff, "booking_id": str(oid), "booking_number": number, "key": key, "adjustment_kind": "dated_correction",
            "note": f"Commission for booking {number} corrected after payment ({rupees_text(mine['posted_paise'])} → {rupees_text(mine['target_paise'])}) — {reason[:160]}",
            "corr": f"cr{rev0}", "base_paise": int(b.get("commission_base_paise") or 0), "rate_percent": rate if mode == "percent" else None, "mode": mode,
            "rule": "dated_correction", "reason": reason[:300],
            **({"event_day": ist_day(b.get("completed_at"))} if ist_day(b.get("completed_at")) else {}),
            "actor_id": who["id"], "actor_name": who["name"], "actor_role": who["role"],
        }, session=s)
        await svc.audit(who, "PAYROLL_DATED_CORRECTION", str(oid), {
            "captain_id": captain_id, "amount_paise": diff, "posted_paise": int(mine["posted_paise"]), "target_paise": int(mine["target_paise"]), "reason": reason, "key": key,
        }, b.get("service_center_id"), session=s)
        return {"duplicate": False, "captain_id": captain_id, "amount_paise": diff, "posted_paise": int(mine["posted_paise"]) + diff,
                "target_paise": int(mine["target_paise"]), "key": key, "number": number}

    try:
        res = await in_transaction(db, _do, session)
    except DuplicateKeyError:
        return {"duplicate": True, "captain_id": captain_id, "amount_paise": 0, "key": None}
    if not res["duplicate"]:
        # AFTER the commit — a notice can never fail or hold up the money.
        amount = res["amount_paise"]
        await svc.notify(
            captain_id, "A correction was added to your commission",
            f"Booking {res['number']}: {'+' if amount > 0 else '−'}{rupees_text(abs(amount))} dated today — {reason[:120]}", str(oid), whatsapp=amount > 0,
        )
    return {k: v for k, v in res.items() if k != "number"}


async def ack_difference(db, booking_id, captain_id: str | None, admin, reason: str | None = None, session=None) -> dict:
    """"Leave Payroll As It Is": an admin looked at this booking's payroll difference and decided to leave it.
    Sets `bookings.money_ack.payroll = {by, by_id, at, posted_paise, target_paise, reason}` (one embedded key, no table) AND
    appends an amount-0 `ack` event to `booking_adjustments` (so the accountant can total what the business absorbed), both
    in one transaction with the audit entry. The ack covers ONLY that exact pair — see `ack_is_current`. It never changes a
    number. `captain_id` names the captain the decision was taken for (kept in the event)."""
    from app.services.payroll_service import PayrollService

    oid = _oid(booking_id)
    if oid is None:
        raise NotFoundException("Booking not found")
    svc = PayrollService(db)
    who = await svc.actor_info(admin)
    first = await db.bookings.find_one({"_id": oid}, {"service_center_id": 1})
    if not first:
        raise NotFoundException("Booking not found")
    ensure_own_center(admin.role, admin.service_center_id, first.get("service_center_id"))

    async def _do(s):
        b = await db.bookings.find_one({"_id": oid}, session=s)
        item = (await payroll_difference_map(db, [b], s)).get(str(oid))
        if not item or item["difference_paise"] == 0:
            raise BadRequestException("Nothing to leave — this booking's payroll already matches.")
        posted, target = int(item["posted_paise"]), int(item["target_paise"])
        at = datetime.now(timezone.utc)
        ack = {"by": who["name"], "by_id": who["id"], "at": at, "posted_paise": posted, "target_paise": target, "reason": (reason or "")[:300] or None}
        await db.bookings.update_one({"_id": oid}, {"$set": {"money_ack.payroll": ack}}, session=s)
        seq = await db.booking_adjustments.count_documents({"booking_id": str(oid)}, session=s) + 1
        await db.booking_adjustments.insert_one({
            "booking_id": str(oid), "booking_number": b.get("booking_number"), "customer_id": b.get("customer_id"),
            "service_center_id": b.get("service_center_id"), "kind": "ack", "seq": seq, "key": f"ack:payroll:{oid}:{posted}:{target}:{int(b.get('commission_rev') or 0)}",
            "amount_paise": 0, "actor_id": who["id"], "actor_role": who["role"], "actor_name": who["name"],
            "reason": (reason or "Leave payroll as it is")[:300],
            "detail": {"scope": "payroll", "captain_id": captain_id, "posted_paise": posted, "target_paise": target, "difference_paise": int(item["difference_paise"])},
            "created_at": at,
        }, session=s)
        await svc.audit(who, "PAYROLL_LEFT_AS_IS", str(oid), {"posted_paise": posted, "target_paise": target, "captain_id": captain_id, "reason": reason}, b.get("service_center_id"), session=s)
        return {"acknowledged": True, "posted_paise": posted, "target_paise": target, "difference_paise": int(item["difference_paise"])}

    try:
        return await in_transaction(db, _do, session)
    except DuplicateKeyError:
        raise BadRequestException("This decision was just recorded — refresh.") from None
