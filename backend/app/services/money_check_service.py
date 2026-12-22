"""
Money Check — the admin-facing face of `money_invariants` (docs/MONEY_SINGLE_SOURCE.md §5.4, §6.3, §6.6 stage 0).

Four things, none of them a new table and none of them a boot task:

  * `flags_for(booking)`       — the chip on every row of the booking list (`clean | check | fix | decide`) from the D-checks only:
                                  pure, zero queries, so a list page of 50 costs microseconds.
  * `MoneyCheckService.check`  — one booking, D + X checks (the X-checks read the other tables with ONE batched `$in` lookup per
                                  table — never per row) + the payroll Difference block.
  * `MoneyCheckService.health` — Money Health: counts per center over the last N days (cursor + projection, cached 60 s), plus
                                  the read-only wallet balance-vs-ledger checks and the coupon counter recount.
  * Legacy Correction          — one Fix per fixable check, `fix_selected` for a batch, and `ack` ("Leave As It Is").

The rules of a correction (founder 12-20 / 12-21):
  * the reference is the booking's OWN received amount (`bm.amount_paid_of`): any other field that disagrees is corrected TO it;
  * when the reference is itself inconsistent with the bill (D3) there is nothing safe to copy — "Needs Your Decision", never fixed;
  * every fix re-reads the booking at the click, re-runs the check and only then writes, guarded on the values it read, so a second
    click (or a booking that moved meanwhile) is a no-op — idempotent by construction and, for the history row, by the unique key
    `lc:{booking_id}:{code}:{money_rev}`;
  * a fix touches money FIELDS only: no customer wallet, no total, no discounts report, and it never calls
    `after_booking_money_change` — payroll that is already paid is never rewritten (a difference becomes a decision, see
    `payroll_*`);
  * every fix leaves a `booking_adjustments` row (kind `legacy_correction`), a booking-history row naming the change and an audit entry
    naming the admin.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from app.core.exceptions import BadRequestException, NotFoundException
from app.models.enums import BookingStatus
from app.services import booking_money as bm
from app.services import money_invariants as inv
from app.services.booking_money import EPSILON, r2
from app.utils.timezone import now_ist

logger = logging.getLogger(__name__)

PAYROLL_CODES = frozenset({"D10", "X2"})
# The orientation of `expected` / `found` is not the same for every check: for these codes `expected` is what the BOOKING says
# and `found` is what the other table adds up to (the other codes: `found` is the booking, `expected` is what it should be).
_BOOKING_IS_EXPECTED = frozenset({"X1", "X2", "X3", "X4", "X6", "X9"})
FIX_LABELS = {
    "D1": "Fix Received Money", "D2": "Fix Amount Due", "D4": "Fix Captain Cash", "D9": "Fix Tip Bucket",
    "D11": "Fix Captain Wallet", "X1": "Fix Captain Wallet", "X5": "Record Online Payment",
}
_CHIP_ORDER = ("clean", "check", "fix", "decide")
MAX_PAGE = 50
HEALTH_TTL_SECONDS = 60
HEALTH_MAX_BOOKINGS = 20_000
HEALTH_MAX_WALLETS = 2_000
# What the Money Health cursor leaves out (heavy, never read by a money check). An exclusion — not an allow-list — so a check can
# never silently miss a field it needs.
_HEALTH_EXCLUDE = {
    "progress_archive": 0, "geo_checks": 0, "captain_change_log": 0, "address_snapshot": 0, "photos": 0, "before_photos": 0,
    "after_photos": 0, "breadcrumbs": 0, "location_trail": 0, "customer_notes": 0,
}


# ---------------------------------------------------------------------------------------------------------------------
# pure helpers


def _norm(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    if isinstance(value, dict):
        return {k: _norm(v) for k, v in sorted(value.items())}
    return value


def _pair(f: dict) -> list:
    return [_norm(f.get("expected")), _norm(f.get("found"))]


def pays_earning(booking: dict) -> bool:
    """Same rule `MoneyService.settle_captain_wallet` uses: a payroll captain's per-job earning credit is off."""
    return (booking or {}).get("captain_pay_mode") != "payroll"


def is_acked(booking: dict, finding: dict) -> bool:
    """An admin decided 'Leave As It Is' for exactly this difference. The decision belongs to the PAIR it was made on: if the
    numbers move again it comes back."""
    ack = (booking or {}).get("money_ack") or {}
    code = finding["code"]
    if code in PAYROLL_CODES:
        p = ack.get("payroll")
        if not p:
            return False
        return int(p.get("posted_paise", -1)) == int(booking.get("commission_posted_paise") or 0) and int(p.get("target_paise", -1)) == int(booking.get("commission_paid_target_paise") or 0)
    a = ack.get(code)
    return bool(a) and _pair(finding) in (a.get("pairs") or [])


def chip_of(findings: list[dict]) -> str:
    # X7 (changed since its last history row) is background information shown in the drawer, never a reason to flag a row.
    findings = [f for f in findings if f.get("code") != "X7"]
    if any(f["severity"] == inv.DECIDE or f.get("needs_decision") for f in findings):
        return "decide"
    if any(f["severity"] == inv.FIX for f in findings):
        return "fix"
    return "check" if findings else "clean"


def flags_for(booking: dict) -> dict:
    """The list-row chip — D-checks only, zero queries. A decision the admin already made ('Leave As It Is') is not flagged again
    until its numbers change."""
    findings = [f for f in inv.check_booking(booking, pays_earning=pays_earning(booking)) if not is_acked(booking, f)]
    return {"money_flags": sorted({f["code"] for f in findings}), "money_chip": chip_of(findings)}


def fixer_for(finding: dict) -> str | None:
    """Which fixer repairs this finding (None = needs a person: nothing is copied automatically)."""
    code = finding["code"]
    if not finding.get("fixable_to_received") or code not in FIX_LABELS:
        return None
    if code == "D9" and not str(finding.get("message") or "").startswith("The "):
        return None  # a stray tip share changes the captain's pay: a decision, not a bucket move
    return code


def present(booking: dict, finding: dict) -> dict:
    code = finding["code"]
    booking_says = finding["expected"] if code in _BOOKING_IS_EXPECTED else finding["found"]
    other_says = finding["found"] if code in _BOOKING_IS_EXPECTED else finding["expected"]
    fixer = fixer_for(finding)
    acked = is_acked(booking, finding)
    return {
        "code": code, "severity": finding["severity"], "message": finding["message"],
        "booking_says": booking_says, "other_says": other_says,
        "other_label": "Other Table Shows" if code in _BOOKING_IS_EXPECTED else "It Should Be",
        "needs_decision": bool(finding.get("needs_decision")), "acked": acked,
        "fix": {"available": True, "label": finding.get("fix_label") or FIX_LABELS[fixer]} if fixer and not acked else None,
        "can_leave": bool(finding.get("needs_decision")) and code not in PAYROLL_CODES and not acked,
    }


def _inr(value) -> str:
    return inv._inr(value)  # noqa: SLF001 — one formatter for every money message


def _payroll_module():
    """P1's `payroll_difference` (done map, difference map, dated entry, ack). Imported lazily; absent = None (tests patch this)."""
    try:
        from app.services import payroll_difference

        return payroll_difference
    except ImportError:  # pragma: no cover — until the payroll worker's module lands
        return None


def _local_difference(booking: dict, related: dict) -> dict:
    """The payroll Difference block from the booking's own fields — used when the shared payroll module is not available, and as
    the shape that module is expected to return."""
    captain_id = booking.get("commission_captain_id")
    posted = int(booking.get("commission_posted_paise") or 0)
    target = int(booking.get("commission_paid_target_paise") or 0) if booking.get("commission_paid_target_paise") is not None else posted
    reasons = inv.payroll_done(booking, related)
    settled = int((booking.get("commission_settled_by") or {}).get(captain_id) or 0) if captain_id else 0
    ack = ((booking.get("money_ack") or {}).get("payroll")) or {}
    return {
        "captain_id": captain_id, "posted_paise": posted, "target_paise": target, "settled_paise": settled,
        "done": bool(reasons), "difference_paise": target - posted, "reasons": reasons,
        "acked": bool(ack) and int(ack.get("posted_paise", -1)) == posted and int(ack.get("target_paise", -1)) == target,
    }


# ---------------------------------------------------------------------------------------------------------------------
# the service


class MoneyCheckService:
    _health_cache: dict[tuple, tuple[float, dict]] = {}

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db

    # ------------------------------------------------------------------ loading

    async def _booking(self, booking_id: str, actor: dict | None = None, *, with_deleted: bool = False) -> dict:
        if not ObjectId.is_valid(booking_id or ""):
            raise NotFoundException("Booking not found")
        b = await self.db.bookings.find_one({"_id": ObjectId(booking_id)})
        if not b or (b.get("is_deleted") and not with_deleted):
            raise NotFoundException("Booking not found")
        self._in_scope(actor, b)
        return b

    @staticmethod
    def _in_scope(actor: dict | None, booking: dict) -> None:
        """A manager reaches his own center, a restricted supervisor the centers of his scope — anything else is a 404 (it must not
        even confirm the booking exists). Admin: everything."""
        if not actor or actor.get("role") == "admin":
            return
        center = booking.get("service_center_id")
        if actor.get("role") == "manager":
            if not actor.get("center") or actor.get("center") != center:
                raise NotFoundException("Booking not found")
        elif actor.get("role") == "supervisor":
            scope = actor.get("center_scope")
            if scope is not None and center not in scope:
                raise NotFoundException("Booking not found")
        else:
            raise NotFoundException("Booking not found")

    async def load_related(self, bookings: list[dict]) -> dict[str, dict]:
        """The rows of the other tables the X-checks read — ONE `$in` lookup per table for the whole list (≤ 11 queries for any
        number of bookings; a table nothing on the page refers to is not queried)."""
        ids = [str(b["_id"]) for b in bookings]
        out: dict[str, dict] = {i: {} for i in ids}
        if not ids:
            return out
        db = self.db
        has_captain = [b for b in bookings if b.get("captain_id") and not bm.captain_wallet_exempt(b)]
        if has_captain:
            for i in (str(b["_id"]) for b in has_captain):
                out[i]["wallet_transactions"] = []
            async for r in db.wallet_transactions.find({"booking_id": {"$in": [str(b["_id"]) for b in has_captain]}}, {"booking_id": 1, "type": 1, "amount": 1, "key": 1}):
                out.setdefault(r["booking_id"], {}).setdefault("wallet_transactions", []).append(r)
        for i in ids:
            out[i]["customer_wallet_ledger"] = []
        credited_customers: dict[str, set[str]] = {}
        async for r in db.customer_wallet_ledger.find({"booking_id": {"$in": ids}}, {"booking_id": 1, "kind": 1, "amount": 1, "key": 1}):
            out.setdefault(r["booking_id"], {}).setdefault("customer_wallet_ledger", []).append(r)
        if any(out[i]["customer_wallet_ledger"] for i in ids):
            # A credit an admin already took back with an unlinked wallet adjustment is not "still in the wallet": cap each booking's
            # credit by the customer's CURRENT balance — one query for the whole page, only for customers that have a credit row.
            owners = {str(b["_id"]): str(b.get("customer_id") or "") for b in bookings if out[str(b["_id"])]["customer_wallet_ledger"]}
            for bid, cid in owners.items():
                if cid:
                    credited_customers.setdefault(cid, set()).add(bid)
            balances = {w["customer_id"]: float(w.get("balance") or 0) async for w in db.customer_wallets.find({"customer_id": {"$in": list(credited_customers)}}, {"customer_id": 1, "balance": 1})}
            for cid, bids in credited_customers.items():
                for bid in bids:
                    out[bid]["customer_wallet_balance"] = balances.get(cid, 0.0)
        commission = [str(b["_id"]) for b in bookings if b.get("commission_captain_id")]
        if commission:
            for i in commission:
                out[i]["payroll_ledger"] = []
                out[i]["payroll_settlements"] = []
                out[i]["payroll_invoices"] = []
            async for r in db.payroll_ledger.find({"booking_id": {"$in": commission}, "kind": {"$in": ["commission", "commission_adjust"]}}, {"booking_id": 1, "kind": 1, "captain_id": 1, "amount_paise": 1}):
                out.setdefault(r["booking_id"], {}).setdefault("payroll_ledger", []).append(r)
            async for r in db.payroll_settlements.find({"booking_id": {"$in": commission}}, {"booking_id": 1, "captain_id": 1, "amount_paise": 1}):
                out.setdefault(r["booking_id"], {}).setdefault("payroll_settlements", []).append(r)
            async for inv_doc in db.payroll_invoices.find(
                {"lines.booking_id": {"$in": commission}, "status": {"$in": ["paid", "issued"]}}, {"number": 1, "status": 1, "lines.booking_id": 1},
            ):
                for line in inv_doc.get("lines") or []:
                    if line.get("booking_id") in out and line.get("booking_id") in commission:
                        out[line["booking_id"]].setdefault("payroll_invoices", []).append({"number": inv_doc.get("number"), "status": inv_doc.get("status")})
        cash = [str(b["_id"]) for b in bookings if not bm.captain_wallet_exempt(b)]
        if cash:
            for i in cash:
                out[i]["cash_receipts"] = []
            async for r in db.captain_cash_receipts.find({"allocations.booking_id": {"$in": cash}}, {"status": 1, "void": 1, "allocations": 1}):
                for a in r.get("allocations") or []:
                    bid = a.get("booking_id")
                    if bid in out and bid in cash:
                        out[bid].setdefault("cash_receipts", []).append({"status": r.get("status"), "void": r.get("void"), "allocations": [a]})
        for i in ids:
            out[i]["payment_orders"] = []
        async for r in db.payment_orders.find(
            {"$or": [{"booking_id": {"$in": ids}}, {"booking_ids": {"$in": ids}}], "status": "paid"}, {"booking_id": 1, "booking_ids": 1, "amount_paise": 1, "status": 1},
        ):
            for bid in {*(r.get("booking_ids") or []), *([r["booking_id"]] if r.get("booking_id") else [])}:
                if bid in out:
                    out[bid].setdefault("payment_orders", []).append(r)
        for i in ids:
            out[i]["customer_paybacks"] = []
        async for r in db.customer_paybacks.find({"booking_id": {"$in": ids}}, {"booking_id": 1, "amount": 1}):
            out.setdefault(r["booking_id"], {}).setdefault("customer_paybacks", []).append(r)
        async for r in db.booking_adjustments.aggregate([
            {"$match": {"booking_id": {"$in": ids}, "ledger_event": {"$ne": True}}}, {"$sort": {"seq": -1}},
            {"$group": {"_id": "$booking_id", "after": {"$first": "$after"}}},
        ]):
            out[r["_id"]]["last_adjustment"] = {"after": r.get("after")}
        sub_ids = {b["subscription_id"] for b in bookings if b.get("subscription_id") and ObjectId.is_valid(b["subscription_id"])}
        if sub_ids:
            subs = {str(s["_id"]): s async for s in db.user_subscriptions.find({"_id": {"$in": [ObjectId(s) for s in sub_ids]}}, {"total_service_count": 1, "remaining_service_count": 1})}
            for b in bookings:
                if b.get("subscription_id") and ObjectId.is_valid(b["subscription_id"]):
                    out[str(b["_id"])]["subscription"] = subs.get(b["subscription_id"])
        franchise = [str(b["_id"]) for b in bookings if b.get("franchise_posted_paise") is not None]
        if franchise:
            for i in franchise:
                out[i]["franchise_ledger"] = []
            async for r in db.franchise_ledger.find({"booking_id": {"$in": franchise}}, {"booking_id": 1, "amount_paise": 1}):
                out.setdefault(r["booking_id"], {}).setdefault("franchise_ledger", []).append(r)
        return out

    async def _difference(self, bookings: list[dict], related: dict[str, dict]) -> dict[str, dict]:
        """Payroll Difference per booking that has a commission captain (the shared payroll module when present)."""
        rows = [b for b in bookings if b.get("commission_captain_id")]
        if not rows:
            return {}
        mod = _payroll_module()
        if mod is not None and hasattr(mod, "payroll_difference_map"):
            got = await mod.payroll_difference_map(self.db, rows)
            return {str(k): v for k, v in (got or {}).items()}
        return {str(b["_id"]): _local_difference(b, related.get(str(b["_id"]), {})) for b in rows}

    # ------------------------------------------------------------------ reads

    def _findings(self, booking: dict, related: dict) -> list[dict]:
        return inv.check_booking_full(booking, related, pays_earning=pays_earning(booking))

    async def check(self, booking_id: str, actor: dict | None = None) -> dict:
        """One booking: D + X checks, the payroll Difference block and what an admin may do about each."""
        booking = await self._booking(booking_id, actor)
        related = (await self.load_related([booking]))[booking_id]
        return await self._payload(booking, related)

    async def _payload(self, booking: dict, related: dict) -> dict:
        bid = str(booking["_id"])
        findings = self._findings(booking, related)
        diff = (await self._difference([booking], {bid: related})).get(bid)
        shown = [present(booking, f) for f in findings]
        live = [f for f in findings if not is_acked(booking, f)]
        payroll = None
        if diff and (diff.get("difference_paise") or diff.get("done")):
            names = await self._names([i.get("captain_id") for i in diff.get("items") or []] + [diff.get("captain_id")])
            items = [{**i, "captain_name": names.get(i.get("captain_id")), "difference": r2(i["difference_paise"] / 100)} for i in diff.get("items") or []]
            payroll = {
                **{**diff, "items": items}, "captain_name": names.get(diff.get("captain_id")),
                "posted": r2(diff["posted_paise"] / 100), "correct": r2(diff["target_paise"] / 100), "difference": r2(diff["difference_paise"] / 100),
                "needs_decision": bool(diff.get("done") and diff.get("difference_paise") and not diff.get("acked")),
                "title": (
                    "Needs Your Decision: Payroll Already Paid — Add A Correction Entry?" if diff.get("done") and diff.get("difference_paise") and not diff.get("acked")
                    else "Payroll Already Paid — Left As It Is" if diff.get("done") and diff.get("acked")
                    else "Payroll Already Paid" if diff.get("done") else "Payroll Is Out Of Step With This Booking"
                ),
                "posted_text": _inr(diff["posted_paise"] / 100), "correct_text": _inr(diff["target_paise"] / 100), "difference_text": _inr(diff["difference_paise"] / 100),
            }
        return {
            "booking_id": bid, "booking_number": booking.get("booking_number"), "chip": chip_of(live), "findings": shown, "payroll": payroll,
            "received": bm.amount_paid_of(booking), "total": bm.total_of(booking), "clean": not live and not (payroll and payroll["needs_decision"]),
        }

    async def _names(self, ids: list) -> dict[str, str]:
        oids = [ObjectId(i) for i in {i for i in ids if i and ObjectId.is_valid(i)}]
        if not oids:
            return {}
        return {str(u["_id"]): u.get("full_name") async for u in self.db.users.find({"_id": {"$in": oids}}, {"full_name": 1})}

    async def check_page(self, booking_ids: list[str], actor: dict | None = None) -> dict:
        """'Check This Page': the X-checks for ≤ 50 visible rows with the batched lookups (one query per table)."""
        ids = [i for i in dict.fromkeys(booking_ids or []) if ObjectId.is_valid(i)][:MAX_PAGE]
        rows = [b async for b in self.db.bookings.find({"_id": {"$in": [ObjectId(i) for i in ids]}, "is_deleted": {"$ne": True}})]
        rows = [b for b in rows if self._visible(actor, b)]
        related = await self.load_related(rows)
        diffs = await self._difference(rows, related)
        out: dict[str, dict] = {}
        for b in rows:
            bid = str(b["_id"])
            findings = self._findings(b, related[bid])
            live = [f for f in findings if not is_acked(b, f)]
            d = diffs.get(bid)
            chip = chip_of(live)
            if d and d.get("done") and d.get("difference_paise") and not d.get("acked"):
                chip = "decide"
            out[bid] = {"chip": chip, "codes": sorted({f["code"] for f in live}), "payroll_difference_paise": (d or {}).get("difference_paise", 0) if d and d.get("done") else 0}
        return {"checked": len(out), "rows": out}

    @staticmethod
    def _visible(actor: dict | None, booking: dict) -> bool:
        try:
            MoneyCheckService._in_scope(actor, booking)
            return True
        except NotFoundException:
            return False

    # ------------------------------------------------------------------ Money Health

    _health_locks: dict[tuple, "asyncio.Lock"] = {}

    async def health(self, *, center_id: str | None = None, days: int = 30, actor: dict | None = None) -> dict:
        """Money Health. `actor` narrows it to the centers the caller may see (a supervisor's scope / a manager's center): another
        center's bookings, samples, refunds due and every customer / captain id stay out — the wallet and coupon checks are
        company-wide, so a scoped caller gets them as 'admin only'. One scan per (center, window, scope) at a time: concurrent
        polls wait for it and share its cached result (single flight)."""
        from app.services.captain_cash_reconcile_service import scope_of

        scope = scope_of(actor)
        if scope is not None and (not scope or (center_id and center_id not in scope)):
            return self._empty_health(days, scoped=True)
        key = (center_id or "", int(days), tuple(sorted(scope)) if scope is not None else None)
        hit = self._health_cache.get(key)
        if hit and time.monotonic() - hit[0] < HEALTH_TTL_SECONDS:
            return hit[1]
        lock = self._health_locks.setdefault(key, asyncio.Lock())
        async with lock:
            hit = self._health_cache.get(key)  # another poll finished the scan while this one waited
            if hit and time.monotonic() - hit[0] < HEALTH_TTL_SECONDS:
                return hit[1]
            data = await self._scan_health(center_id, int(days), scope)
            self._health_cache[key] = (time.monotonic(), data)
            return data

    @staticmethod
    def _empty_health(days: int, *, scoped: bool) -> dict:
        return {
            "window_days": int(days), "checked": 0, "truncated": False, "by_center": [], "by_code": {}, "samples": [],
            "customer_wallets": {"checked": 0, "problems": [], "admin_only": True}, "captain_wallets": {"checked": 0, "problems": [], "admin_only": True},
            "coupons": {"checked": 0, "problems": [], "admin_only": True},
            "refund_due": {"count": 0, "amount": 0.0, "items": [], "queue_count": 0, "queue_amount": 0.0},
            "scoped": scoped, "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    async def _scan_health(self, center_id: str | None, days: int, scope: list[str] | None) -> dict:
        since = datetime.now(timezone.utc) - timedelta(days=days)  # for rows stamped in UTC
        # scheduled_date is an IST calendar date stored without a zone: compare with today's IST date, never the server's clock
        flt: dict = {"is_deleted": {"$ne": True}, "scheduled_date": {"$gte": now_ist().replace(tzinfo=None) - timedelta(days=days)}}
        if center_id:
            flt["service_center_id"] = center_id
        elif scope is not None:
            flt["service_center_id"] = {"$in": scope}
        per_center: dict[str, dict] = {}
        by_code: dict[str, int] = {}
        samples: list[dict] = []
        checked = 0
        truncated = False
        cursor = self.db.bookings.find(flt, _HEALTH_EXCLUDE).sort([("scheduled_date", -1), ("_id", 1)]).batch_size(500)
        async for b in cursor:
            if checked >= HEALTH_MAX_BOOKINGS:
                truncated = True
                break
            checked += 1
            if checked % 200 == 0:
                await asyncio.sleep(0)  # the check is CPU work: let other requests run between slices
            flags = flags_for(b)
            row = per_center.setdefault(b.get("service_center_id") or "", {"service_center_id": b.get("service_center_id"), "checked": 0, "clean": 0, "check": 0, "fix": 0, "decide": 0})
            row["checked"] += 1
            row[flags["money_chip"]] += 1
            for code in flags["money_flags"]:
                by_code[code] = by_code.get(code, 0) + 1
            if flags["money_chip"] != "clean" and len(samples) < 25:
                samples.append({"booking_id": str(b["_id"]), "booking_number": b.get("booking_number"), "service_center_id": b.get("service_center_id"), **flags})
        names: dict[str, str] = {}
        oids = [ObjectId(c) for c in per_center if c and ObjectId.is_valid(c)]
        if oids:
            names = {str(c["_id"]): c.get("name") async for c in self.db.service_centers.find({"_id": {"$in": oids}}, {"name": 1})}
        for c, row in per_center.items():
            row["center_name"] = names.get(c)
        data = {
            "window_days": int(days), "checked": checked, "truncated": truncated, "by_center": sorted(per_center.values(), key=lambda r: -(r["fix"] + r["decide"])),
            "by_code": dict(sorted(by_code.items())), "samples": samples, "scoped": scope is not None,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        if scope is None:
            data.update({
                "customer_wallets": await self._customer_wallet_health(since), "captain_wallets": await self._captain_wallet_health(since),
                "coupons": await self._coupon_health(since), "refund_due": await self._refund_due_health(),
            })
        else:
            # company-wide checks (customer / captain ids, coupon counters, the payment queue) are admin-only; the refunds due
            # are listed only for the caller's own centers
            empty = self._empty_health(days, scoped=True)
            data.update({k: empty[k] for k in ("customer_wallets", "captain_wallets", "coupons")})
            data["refund_due"] = await self._refund_due_health(scope=scope)
        return data

    async def _refund_due_health(self, scope: list[str] | None = None) -> dict:
        """Open refunds due to customers (founder 2026-12-21: money a customer paid and is owed back is NEVER put on their wallet
        by the system — an admin decides). Bookings with `refund_due_amount` > 0 (all time: an old one is still owed) plus the
        open rows of the payment attention queue (a second payment, a payment for a booking that is gone, a refunded plan car).
        Read-only; at most 25 bookings listed."""
        rows = await self.db.bookings.find(
            {"refund_due_amount": {"$gt": 0}, "is_deleted": {"$ne": True}, **({"service_center_id": {"$in": scope}} if scope is not None else {})},
            {"booking_number": 1, "refund_due_amount": 1, "refund_due_reason": 1, "refund_due_at": 1, "service_center_id": 1, "status": 1},
        ).sort("refund_due_at", 1).limit(500).to_list(length=500)
        queue = [] if scope is not None else [r async for r in self.db.payment_orders.aggregate([
            {"$match": {"status": "paid_attention", "resolved_at": None, "refund_status": "due",
                        # a prepaid-then-cancelled booking is the SAME debt as its booking's `refund_due_amount` (listed above)
                        "$nor": [{"kind": "refund_due", "purpose": "booking"}]}},
            {"$group": {"_id": None, "count": {"$sum": 1}, "paise": {"$sum": {"$ifNull": ["$amount_paise", 0]}}}},
        ])]
        q = queue[0] if queue else {}
        return {
            "count": len(rows), "amount": round(sum(float(r.get("refund_due_amount") or 0) for r in rows), 2),
            "items": [
                {"booking_id": str(r["_id"]), "booking_number": r.get("booking_number"), "amount": round(float(r.get("refund_due_amount") or 0), 2),
                 "reason": r.get("refund_due_reason"), "service_center_id": r.get("service_center_id")}
                for r in rows[:25]
            ],
            "queue_count": int(q.get("count") or 0), "queue_amount": round(int(q.get("paise") or 0) / 100, 2),
        }

    async def _customer_wallet_health(self, since: datetime) -> dict:
        """I10 — balance == Σ ledger, for the customers whose wallet moved in the window (read-only)."""
        ids = [r["_id"] async for r in self.db.customer_wallet_ledger.aggregate([
            {"$match": {"created_at": {"$gte": since}}},
            {"$group": {"_id": "$customer_id"}}, {"$limit": HEALTH_MAX_WALLETS},
        ]) if r.get("_id")]
        if not ids:
            return {"checked": 0, "problems": []}
        sums = {r["_id"]: r["total"] async for r in self.db.customer_wallet_ledger.aggregate([
            {"$match": {"customer_id": {"$in": ids}}}, {"$group": {"_id": "$customer_id", "total": {"$sum": "$amount"}}},
        ])}
        problems = []
        async for w in self.db.customer_wallets.find({"customer_id": {"$in": ids}}, {"customer_id": 1, "balance": 1}):
            for f in inv.check_customer_wallet(w, [{"amount": sums.get(w["customer_id"], 0.0)}]):
                problems.append({"customer_id": w["customer_id"], "code": f["code"], "message": f["message"], "expected": f["expected"], "found": f["found"]})
        return {"checked": len(ids), "problems": problems[:50], "problem_count": len(problems)}

    async def _captain_wallet_health(self, since: datetime) -> dict:
        """CW3 — a captain's balance equals the balance recorded on his latest wallet row (read-only; the rows carry `balance_after`)."""
        rows = [r async for r in self.db.wallet_transactions.aggregate([
            {"$match": {"created_at": {"$gte": since}}}, {"$sort": {"created_at": -1, "_id": -1}},
            {"$group": {"_id": "$captain_id", "balance_after": {"$first": "$balance_after"}}}, {"$limit": HEALTH_MAX_WALLETS},
        ]) if r.get("_id")]
        if not rows:
            return {"checked": 0, "problems": []}
        problems = []
        want = {r["_id"]: r.get("balance_after") for r in rows}
        async for w in self.db.captain_wallets.find({"captain_id": {"$in": list(want)}}, {"captain_id": 1, "balance": 1}):
            last = want.get(w["captain_id"])
            if last is not None and abs(r2(w.get("balance")) - r2(last)) > inv.TOL:
                problems.append({
                    "captain_id": w["captain_id"], "code": "CW3", "expected": r2(last), "found": r2(w.get("balance")),
                    "message": f"Captain Wallet Shows {_inr(w.get('balance'))} But Its Latest Row Left {_inr(last)}",
                })
        return {"checked": len(rows), "problems": problems[:50], "problem_count": len(problems)}

    async def _coupon_health(self, since: datetime) -> dict:
        """I11 — a code's use counter == its usage rows, for the codes used in the window."""
        codes = [c async for c in self.db.coupon_codes.find({"last_used_at": {"$gte": since}}, {"used_count": 1, "code": 1}).limit(HEALTH_MAX_WALLETS)]
        if not codes:
            return {"checked": 0, "problems": []}
        counts = {r["_id"]: r["n"] async for r in self.db.coupon_usages.aggregate([
            {"$match": {"coupon_id": {"$in": [str(c["_id"]) for c in codes]}, "is_deleted": {"$ne": True}}}, {"$group": {"_id": "$coupon_id", "n": {"$sum": 1}}},
        ])}
        problems = []
        for c in codes:
            for f in inv.check_coupon_counter(c, counts.get(str(c["_id"]), 0)):
                problems.append({"coupon_id": str(c["_id"]), "code": f["code"], "coupon": c.get("code"), "message": f["message"], "expected": f["expected"], "found": f["found"]})
        return {"checked": len(codes), "problems": problems[:50], "problem_count": len(problems)}

    # ------------------------------------------------------------------ Legacy Correction

    async def fix(self, booking_id: str, code: str, actor: dict) -> dict:
        """One Fix. Re-reads the booking NOW, re-runs the check and repairs only what is still wrong:
        {"status": "fixed" | "already_correct" | "needs_decision" | "refused", "message", ...}."""
        booking = await self._booking(booking_id, actor)
        number = booking.get("booking_number")
        base = {"booking_id": booking_id, "booking_number": number, "code": code}
        if booking.get("status") == BookingStatus.CANCELLED.value:
            return {**base, "status": "refused", "message": "A Cancelled Booking Can't Be Corrected Here."}
        related = (await self.load_related([booking]))[booking_id]
        found = [f for f in self._findings(booking, related) if f["code"] == code]
        if not found:
            return {**base, "status": "already_correct", "message": "Nothing To Fix — This Booking Is Already Correct."}
        fixable = [f for f in found if fixer_for(f)]
        if not fixable:
            return {**base, "status": "needs_decision", "message": found[0]["message"]}
        finding = fixable[0]
        rev = int(booking.get("money_rev") or 0)
        from app.services.customer_wallet_service import in_transaction

        async def _run(s):
            # ONE transaction: the guarded money write, its ledger event, the captain wallet following it, the history row, the
            # audit entry and the `lc:` adjustment row stand or fall together. Nothing in here swallows an error.
            res = await getattr(self, f"_fix_{code.lower()}")(booking, finding, related, actor, session=s)
            if not res.get("ok"):
                return res
            after = await self.db.bookings.find_one({"_id": booking["_id"]}, session=s) or booking
            await self._leave_trail(booking, after, code=code, kind="legacy_correction", rev=rev, actor=actor, note=res["note"],
                                    was=res.get("was"), now=res.get("now"), session=s,
                                    write_history=not res.get("history_written"), write_audit=not res.get("audit_written"))
            return res

        try:
            result = await in_transaction(self.db, _run)
        except BadRequestException as exc:
            return {**base, "status": "refused", "message": exc.message}
        if not result.get("ok"):
            return {**base, "status": "refused", "message": result.get("message") or "The Booking Changed While You Were Looking. Check Again."}
        note = result["note"]
        await self._refresh_review_marker(booking_id)
        return {**base, "status": "fixed", "message": note, "was": result.get("was"), "now": result.get("now")}

    async def fix_selected(self, items: list[dict], actor: dict) -> dict:
        """'Fix Selected': each item is fixed on its own, in the order given, each re-checked at its own click."""
        out: dict = {"fixed": [], "already_correct": [], "needs_decision": [], "refused": []}
        seen: set[tuple] = set()
        for item in items[:MAX_PAGE]:
            key = (item.get("booking_id"), item.get("code"))
            if key in seen:
                continue
            seen.add(key)
            try:
                res = await self.fix(item["booking_id"], item["code"], actor)
            except NotFoundException:
                res = {"booking_id": item.get("booking_id"), "code": item.get("code"), "status": "refused", "message": "Booking Not Found."}
            out["fixed" if res["status"] == "fixed" else res["status"]].append(res)
        return out

    # ---- fixers: guarded writes, money fields only -------------------------------------------------------------------

    async def _fix_d1(self, booking: dict, finding: dict, related: dict, actor: dict, session=None) -> dict:
        from app.services.captain_cash_reconcile_service import correct_received

        over = r2(float(finding["found"]) - float(finding["expected"]))
        if over <= EPSILON:
            return {"ok": False, "message": "Nothing To Take Off."}
        if finding.get("handed_in"):
            from app.services.captain_cash_reconcile_service import correct_handed_in

            done = await correct_handed_in(self.db, booking, r2(float(finding["handed_in"])), actor={"id": actor["id"], "role": actor["role"]}, session=session)
            if not done["ok"]:
                return {"ok": False, "message": done.get("message") or "The Booking Changed While You Were Looking. Check Again."}
            return {"ok": True, "was": done["was"], "now": done["now"], "history_written": True, "audit_written": True,
                    "note": f"Cash corrected from {_inr(done['was'])} to {_inr(done['now'])} — the discount was never received, so the captain's hand-in and its receipt come down too (his wallet does not change)"}
        # `online`: the check proved no paid gateway order names this booking — the online figure was only typed by staff. The
        # transaction re-verifies that before it writes (a payment may have landed since the screen was opened).
        done = await correct_received(self.db, booking, over, actor={"id": actor["id"], "role": actor["role"]}, via="legacy_correction", session=session,
                                      allow_online=bool(finding.get("online")))
        if not done["ok"]:
            return {"ok": False}
        why = "the online amount had no gateway payment behind it" if finding.get("online") else f"a discount of {_inr(over)} was recorded after payment"
        return {"ok": True, "was": done["was"], "now": done["now"], "history_written": True, "audit_written": True,
                "note": f"Received money corrected from {_inr(done['was'])} to {_inr(done['now'])} — {why}"}

    async def _fix_d4(self, booking: dict, finding: dict, related: dict, actor: dict, session=None) -> dict:
        from app.services.captain_cash_reconcile_service import correct_booking, stale_over

        over = stale_over(booking)
        if over <= EPSILON:
            return {"ok": False, "message": "The Cash Is Already Handed In — Needs Your Decision."}
        done = await correct_booking(self.db, booking, over, actor={"id": actor["id"], "role": actor["role"]}, via="legacy_correction", session=session)
        if not done["ok"]:
            return {"ok": False}
        return {"ok": True, "was": done["held_before"], "now": done["held_after"], "history_written": True, "audit_written": True,
                "note": f"Captain cash corrected from {_inr(done['held_before'])} to {_inr(done['held_after'])} — on-the-spot discount of {_inr(over)}"}

    async def _fix_x5(self, booking: dict, finding: dict, related: dict, actor: dict, session=None) -> dict:
        """A gateway-paid booking that never recorded its online amount: record what the paid order proves, and nothing else."""
        from app.services import money_events

        amount = bm.amount_paid_of(booking)
        if amount <= inv.TOL or r2(booking.get("paid_cash")) + r2(booking.get("paid_online")) > inv.TOL:
            return {"ok": False, "message": "Nothing To Record."}
        guard: dict = {"_id": booking["_id"], "money_rev": booking.get("money_rev") if booking.get("money_rev") is not None else {"$in": [None]}}
        for field in ("amount_paid", "paid_cash", "paid_online"):
            guard[field] = booking.get(field) if booking.get(field) is not None else {"$in": [None]}
        hit = await self.db.bookings.update_one(
            guard, {"$set": {"paid_online": amount, "paid_cash": r2(booking.get("paid_cash")), "updated_at": datetime.now(timezone.utc)}, "$inc": {"money_rev": 1}},
            session=session,
        )
        if not hit.matched_count:
            return {"ok": False}
        await money_events.record_write(self.db, session, booking, str(booking["_id"]), "legacy_correction", actor=actor,
                                        detail={"source": "legacy_correction", "code": "X5"})
        return {"ok": True, "was": 0.0, "now": amount, "note": f"{_inr(amount)} recorded as received online — the gateway order for it is paid"}

    async def _fix_d2(self, booking: dict, finding: dict, related: dict, actor: dict, session=None) -> dict:
        view = bm.money_view(booking)
        set_: dict = {"updated_at": datetime.now(timezone.utc)}
        guard: dict = {"_id": booking["_id"], "money_rev": booking.get("money_rev") if booking.get("money_rev") is not None else {"$in": [None]}}
        was = booking.get("amount_due")
        if booking.get("amount_due") is not None and abs(r2(booking.get("amount_due")) - bm.amount_due(booking)) > inv.TOL:
            set_["amount_due"] = bm.amount_due(booking)
            guard["amount_due"] = booking.get("amount_due")
        if booking.get("payment_status") in (bm.PENDING, bm.PARTIALLY_PAID, bm.PAID) and view["payment_status"] != booking.get("payment_status"):
            set_["payment_status"] = view["payment_status"]
            guard["payment_status"] = booking.get("payment_status")
        if len(set_) == 1:
            return {"ok": False, "message": "Nothing To Fix."}
        hit = await self.db.bookings.update_one(guard, {"$set": set_, "$inc": {"money_rev": 1}}, session=session)
        if not hit.matched_count:
            return {"ok": False}
        now_due = set_.get("amount_due", was)
        return {"ok": True, "was": was, "now": now_due,
                "note": f"Amount due corrected from {_inr(was)} to {_inr(now_due)}" if "amount_due" in set_ else f"Payment status corrected to '{set_['payment_status']}'"}

    async def _fix_d9(self, booking: dict, finding: dict, related: dict, actor: dict, session=None) -> dict:
        """The tip is not in the money bucket of its method: move it there from the other bucket (the total received is unchanged)."""
        tip = r2(booking.get("tip_amount"))
        cash, online = r2(booking.get("paid_cash")), r2(booking.get("paid_online"))
        to_online = booking.get("tip_method") == "online"
        short = r2(tip - (online if to_online else cash))
        other = cash if to_online else online
        if short <= EPSILON or other + EPSILON < short:
            return {"ok": False, "message": "The Other Money Bucket Can't Cover It — Needs Your Decision."}
        new_cash, new_online = (cash - short, online + short) if to_online else (cash + short, online - short)
        guard = {"_id": booking["_id"], "paid_cash": booking.get("paid_cash") if booking.get("paid_cash") is not None else {"$in": [None]},
                 "paid_online": booking.get("paid_online") if booking.get("paid_online") is not None else {"$in": [None]}}
        from app.services import money_events
        from app.services.customer_wallet_service import in_transaction

        async def _move(s_):
            res = await self.db.bookings.update_one(
                guard, {"$set": {"paid_cash": r2(new_cash), "paid_online": r2(new_online), "updated_at": datetime.now(timezone.utc)}, "$inc": {"money_rev": 1}}, session=s_,
            )
            if res.matched_count:  # event log (Stage 2): the correction and its history line commit together
                await money_events.record_write(self.db, s_, booking, booking["_id"], "legacy_correction", actor=actor, detail={"source": "legacy_correction", "code": "D9"})
            return res

        hit = await in_transaction(self.db, _move, session)
        if not hit.matched_count:
            return {"ok": False}
        return {"ok": True, "was": {"cash": cash, "online": online}, "now": {"cash": r2(new_cash), "online": r2(new_online)},
                "note": f"Tip of {_inr(tip)} moved into the {'online' if to_online else 'cash'} money — total received unchanged"}

    async def _fix_d11(self, booking: dict, finding: dict, related: dict, actor: dict, session=None) -> dict:
        from app.services.money_service import MoneyService

        was = r2(booking.get("captain_wallet_posted"))
        await MoneyService(self.db).settle_captain_wallet([str(booking["_id"])], session=session)
        after = await self.db.bookings.find_one({"_id": booking["_id"]}, session=session) or booking
        now = r2(after.get("captain_wallet_posted"))
        if abs(now - was) <= EPSILON:
            return {"ok": False, "message": "The Captain Wallet Did Not Move — Needs Your Decision."}
        return {"ok": True, "was": was, "now": now, "note": f"Captain wallet posting corrected from {_inr(was)} to {_inr(now)}"}

    async def _fix_x1(self, booking: dict, finding: dict, related: dict, actor: dict, session=None) -> dict:
        # The wallet rows against the figure on the booking: settling re-posts the booking's own target; if the figure already
        # equals the target the rows are what differ, and that is a captain's money — a decision, not a copy.
        res = await self._fix_d11(booking, finding, related, actor, session=session)
        if not res.get("ok"):
            return {"ok": False, "message": "The Wallet Rows Differ From The Booking's Own Figure — Needs Your Decision."}
        return res

    async def _refresh_review_marker(self, booking_id: str) -> None:
        """The 'Needs Money Review' marker is a cache of this check: after a fix or a decision, set / clear it (never blocks the money)."""
        try:
            from app.services.money_review_service import MoneyReviewService

            await MoneyReviewService(self.db).refresh_marker(booking_id)
        except Exception:  # noqa: BLE001 — the fix already happened; the marker is only a cache
            logger.warning("Money review marker refresh failed for %s", booking_id, exc_info=True)

    # ---- the trail --------------------------------------------------------------------------------------------------

    async def _leave_trail(
        self, before: dict, after: dict, *, code: str, kind: str, rev: int, actor: dict, note: str, was=None, now=None,
        write_history: bool = True, write_audit: bool = True, extra: dict | None = None, session=None,
    ) -> None:
        """History row + audit entry + the `booking_adjustments` row (unique key `lc:{booking}:{code}:{rev}` — a second click for the
        same state can't write a second row). Runs INSIDE the correction's transaction (`session`): an upsert on the key (a
        duplicate-key error would abort the whole transaction) and no swallowed errors — if the trail cannot be written the
        correction is not made."""
        bid = str(before["_id"])
        from app.services.booking_adjust_service import money_snapshot

        prefix = "lc" if kind == "legacy_correction" else "ack"
        key = f"{prefix}:{bid}:{code}:{rev}"
        row = {
            "booking_id": bid, "booking_number": before.get("booking_number"), "customer_id": before.get("customer_id"),
            "service_center_id": before.get("service_center_id"), "kind": kind, "key": key,
            "code": code, "actor_id": actor["id"], "actor_role": actor.get("role"), "actor_name": actor.get("name"), "reason": note,
            "before": money_snapshot(before), "after": money_snapshot(after), "wallet_credit": 0.0, "refund_due": 0.0,
            "detail": {"was": was, "now": now, **(extra or {})}, "created_at": datetime.now(timezone.utc),
        }
        row["seq"] = await self.db.booking_adjustments.count_documents({"booking_id": bid}, session=session) + 1
        await self.db.booking_adjustments.update_one({"key": key}, {"$setOnInsert": row}, upsert=True, session=session)
        if write_history:
            from app.repositories.booking_repository import BookingStatusHistoryRepository

            await BookingStatusHistoryRepository(self.db).create(
                {"booking_id": bid, "status": after.get("status") or BookingStatus.COMPLETED.value, "changed_by": actor["id"], "note": note}, session=session,
            )
        if write_audit:
            from app.services.audit_service import AuditService

            await AuditService(self.db).log_action(
                actor["id"], actor.get("role"), "MONEY_LEGACY_CORRECTION" if kind == "legacy_correction" else "MONEY_CHECK_LEFT_AS_IT_IS", "payroll", bid,
                {"booking_number": before.get("booking_number"), "code": code, "was": was, "now": now, "note": note},
                service_center_id=before.get("service_center_id"), session=session,
            )

    # ------------------------------------------------------------------ 'Leave As It Is' (money_ack)

    async def ack(self, booking_id: str, code: str, reason: str, actor: dict) -> dict:
        """The admin decided to leave this exact difference as it is. Stored on the booking (`money_ack.<code> = {by, at, pairs,
        reason}` — one embedded key, no table) so it stops being flagged; it never changes a number, and it comes back if the
        numbers move. Also leaves an `ack` row in the money history so the books can total what was absorbed."""
        if code in PAYROLL_CODES:
            raise BadRequestException("A payroll difference is left as it is from the payroll block.")
        booking = await self._booking(booking_id, actor)
        related = (await self.load_related([booking]))[booking_id]
        found = [f for f in self._findings(booking, related) if f["code"] == code]
        if not found:
            return {"booking_id": booking_id, "code": code, "status": "already_correct", "message": "Nothing To Leave — This Booking Is Already Correct."}
        if not any(f.get("needs_decision") or f["severity"] == inv.INFO for f in found):
            return {"booking_id": booking_id, "code": code, "status": "refused", "message": "This One Can Be Fixed — Use Fix."}
        now = datetime.now(timezone.utc)
        pairs = [_pair(f) for f in found]
        rev = int(booking.get("money_rev") or 0)
        note = f"Money check {code} left as it is — {reason.strip()}"
        from app.services.customer_wallet_service import in_transaction

        async def _leave(s):
            hit = await self.db.bookings.update_one(
                {"_id": booking["_id"], "money_rev": booking.get("money_rev") if booking.get("money_rev") is not None else {"$in": [None]}},
                {"$set": {f"money_ack.{code}": {"by": actor["id"], "at": now, "pairs": pairs, "reason": reason.strip()}, "updated_at": now}},
                session=s,
            )
            if not hit.matched_count:
                return False
            after = await self.db.bookings.find_one({"_id": booking["_id"]}, session=s) or booking
            await self._leave_trail(booking, after, code=code, kind="ack", rev=rev, actor=actor, note=note, was=pairs[0][1], now=pairs[0][0],
                                    extra={"pairs": pairs}, session=s)
            return True

        if not await in_transaction(self.db, _leave):
            return {"booking_id": booking_id, "code": code, "status": "refused", "message": "The Booking Changed While You Were Looking. Check Again."}
        await self._refresh_review_marker(booking_id)
        return {"booking_id": booking_id, "code": code, "status": "left_as_it_is", "message": note}

    # ------------------------------------------------------------------ payroll Difference actions (the payroll module does the writing)

    async def payroll_add_entry(self, booking_id: str, captain_id: str, reason: str, actor: dict) -> dict:
        booking = await self._booking(booking_id, actor)
        mod = _payroll_module()
        if mod is None or not hasattr(mod, "add_dated_entry"):
            raise BadRequestException("Adding a dated payroll entry isn't available yet.")
        res = await mod.add_dated_entry(self.db, booking_id, captain_id, await self._admin(actor), reason)
        await self._refresh_review_marker(booking_id)
        return {"booking_id": booking_id, "booking_number": booking.get("booking_number"), "status": "entry_added", "result": res}

    async def payroll_leave(self, booking_id: str, captain_id: str, reason: str | None, actor: dict) -> dict:
        booking = await self._booking(booking_id, actor)
        mod = _payroll_module()
        if mod is None or not hasattr(mod, "ack_difference"):
            raise BadRequestException("Leaving a payroll difference isn't available yet.")
        res = await mod.ack_difference(self.db, booking_id, captain_id, await self._admin(actor), reason or "")
        await self._refresh_review_marker(booking_id)
        return {"booking_id": booking_id, "booking_number": booking.get("booking_number"), "status": "left_as_it_is", "result": res}

    async def _admin(self, actor: dict):
        """The payroll module takes the acting admin as a `CurrentUser`."""
        from app.core.dependencies import CurrentUser

        return CurrentUser(id=actor["id"], role=actor.get("role") or "admin", service_center_id=actor.get("center"), permissions=actor.get("permissions"), center_scope=actor.get("center_scope"))
