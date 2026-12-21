"""
One place that says what the two revenue numbers mean, and why they differ — to the paisa.

  EARNED   (Analytics "Earned Today" / "Revenue")  the billed value of the washes COMPLETED in the period, after every
           discount, tips included: sum of `total_amount` of completed bookings by their completion day. It is read
           through `KpiService._window_totals` — the very function Analytics uses — so the two can never drift.
  RECEIVED (Finance "Money Received")  money actually received for non-cancelled bookings scheduled in the period
           (cash + online, `paid_cash + paid_online`), minus what managers paid back and what was refunded to customers —
           PaymentService.admin_collections' `net_collected`, the Collections page's number.

They are different measures by design (accrual vs cash), so they only agree when every wash was completed on its
scheduled day, paid in full by cash/online and nothing else moved. `reconcile` turns the difference into named lines
that add up exactly:

    Earned + Σ lines = Received (before paybacks)         and     Received − paybacks − refunds to customers = Finance "Money Received"

Per booking, e = total if it was completed in the period else 0, r = paid_cash + paid_online if it is in Finance's
window else 0. The difference r − e is filed under exactly one line:

  paid_ahead       in Finance's window but not completed in the period  (prepaid / in progress / completed another day)  + r
  completed_off_day completed in the period but scheduled outside Finance's window                                         − total
  wallet           both: the part of the bill paid from the customer's wallet credit (not cash/online)                     − wallet
  not_collected    both: completed with money still due                                                                    − due
  above_bill       both: whatever is left — money recorded as received beyond the bill (a discount given after the money
                   was recorded is the usual cause). Zero when the books are consistent; anything here is a thing to fix.

Every bucket expression (paid / total / wallet / due / refunded) comes from report_buckets — the same definition KPI,
Collections, the manager dashboard and the Discounts report sum; the builders are re-exported here for callers.

Read-only. Never imported at boot.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.services import report_buckets
from app.services.booking_money import EPSILON, r2
from app.services.report_buckets import (  # noqa: F401 — the one builder, re-exported
    BUCKETS, CASH, DUE, PAID, PLAN_KEPT, REFUNDED, TOTAL, WALLET, collection_group, plan_money, society_money, sum_bucket,
)
from app.services.kpi_service import KpiService, _completed_in, _window_match
from app.services.payment_service import PaymentService
from app.utils.timezone import now_ist

LINES = (
    ("paid_ahead", "Paid For Visits Not Completed In This Period", "Money received for bookings scheduled in the period that weren't completed in it (paid ahead, still in progress, or completed another day)."),
    ("completed_off_day", "Completed In This Period, Scheduled Another Day", "Washes completed in the period whose scheduled day is outside it."),
    ("wallet", "Paid From Customer Wallet Credit", "Part of the bill the customer settled with wallet credit — earned now, received earlier."),
    ("not_collected", "Completed, Not Collected Yet", "Billed on completed washes but not received yet. These are genuinely unpaid until the payment is recorded on the booking."),
    ("above_bill", "Recorded Above The Bill", "Money recorded as received beyond the bill — usually a discount given after the money was recorded, or an amount typed in by staff. Should be ₹0; review each booking below and approve a fix, or leave it as it is."),
)
LINE_KEYS = tuple(k for k, _l, _h in LINES)

# Named, but outside the Earned → Received arithmetic (it is a cash-position fact, not a revenue difference): cash a
# captain ALREADY handed in is never rewritten, so a discount given after that leaves the business holding more cash than
# the booking's received figure. Shown beside the lines so nothing is an unexplained remainder.
MEMO_LINES = (
    ("gateway_unapplied", "Received At Gateway, Not Yet Applied", "Money Razorpay received that no total has applied yet (a payment that needs attention). It is in none of the figures above — apply or refund it from the Collections attention list so Finance ties to the Razorpay settlement report."),
    ("discount_after_hand_in", "Discount Given After Cash Was Handed In", "Cash handed in to the manager before a later discount lowered the bill — the business holds this much more cash than the bookings received. Nothing is wrong; it is named so it never looks like a gap."),
)


def _day_bounds(date_from: str | None, date_to: str | None):
    """(from, to) as inclusive IST days -> aware-IST [s, e) bounds, exactly as KpiService.resolve_period builds them for
    a custom range."""
    from app.services.kpi_service import resolve_period

    today = now_ist().date().isoformat()
    s, e, _ps, _pe = resolve_period(None, date_from or today, date_to or today)
    return s, e


def _in_finance(fs: datetime, fe: datetime) -> dict:
    return {"$and": [
        {"$ne": ["$status", "cancelled"]},
        {"$gte": ["$scheduled_date", fs]}, {"$lt": ["$scheduled_date", fe]},
    ]}


class RevenueLedger:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db

    @staticmethod
    def _scope(center_id: str | None) -> dict:
        return {"service_center_id": center_id} if center_id else {}

    async def earned(self, date_from: str | None, date_to: str | None, center_id: str | None = None) -> float:
        """What Analytics shows as the bookings revenue of the period — the same function, so the same number."""
        s, e = _day_bounds(date_from, date_to)
        totals = await KpiService(self.db)._window_totals(s, e, self._scope(center_id) or None)
        return r2(totals["revenue"])

    def _match(self, s, e, fs, fe, center_id: str | None) -> dict:
        scope = self._scope(center_id)
        return {
            "is_deleted": {"$ne": True}, **scope,
            "$or": [
                *_window_match(s, e)["$or"],
                {"scheduled_date": {"$gte": fs, "$lt": fe}, "status": {"$ne": "cancelled"}},
            ],
        }

    async def reconcile(self, date_from: str | None, date_to: str | None, center_id: str | None = None) -> dict:
        """{"period", "earned", "received_gross", "paid_back", "received_net", "lines": [...], "unexplained"}. Money in
        rupees. `unexplained` is what the lines fail to account for — 0 by construction; a non-zero value is a bug."""
        s, e = _day_bounds(date_from, date_to)
        w = PaymentService._collections_window(date_from or now_ist().date().isoformat(), date_to or now_ist().date().isoformat())
        fs, fe = w["$gte"], w["$lt"]
        in_a = _completed_in(s, e)
        in_f = _in_finance(fs, fe)
        paid, total, wallet, due = report_buckets.PAID, report_buckets.TOTAL, report_buckets.WALLET, report_buckets.DUE
        both = {"$and": [in_a, in_f]}
        f_only = {"$and": [in_f, {"$not": [in_a]}]}
        a_only = {"$and": [in_a, {"$not": [in_f]}]}

        def sum_if(cond, value):
            return {"$sum": {"$cond": [cond, value, 0]}}

        def n_if(cond, value):
            return {"$sum": {"$cond": [{"$and": [cond, {"$gt": [{"$abs": value}, EPSILON]}]}, 1, 0]}}

        resid = {"$add": [{"$subtract": [paid, total]}, wallet, due]}
        handed_in = {"$max": [0, {"$subtract": [
            {"$min": [{"$ifNull": ["$captain_cash_returned", 0]}, {"$ifNull": ["$captain_cash_collected", 0]}]},
            report_buckets.CASH,
        ]}]}
        rows = await self.db.bookings.aggregate([
            {"$match": self._match(s, e, fs, fe, center_id)},
            {"$group": {
                "_id": None,
                "earned": sum_if(in_a, total), "received": sum_if(in_f, paid),
                "paid_ahead": sum_if(f_only, paid), "paid_ahead_n": n_if(f_only, paid),
                "completed_off_day": sum_if(a_only, total), "completed_off_day_n": n_if(a_only, total),
                "wallet": sum_if(both, wallet), "wallet_n": n_if(both, wallet),
                "not_collected": sum_if(both, due), "not_collected_n": n_if(both, due),
                "above_bill": sum_if(both, resid), "above_bill_n": n_if(both, resid),
                "discount_after_hand_in": sum_if(in_f, handed_in), "discount_after_hand_in_n": n_if(in_f, handed_in),
                # RZ3: money handed back to customers on refunded bookings in the same window.
                "refunded": sum_if(in_f, report_buckets.REFUNDED), "refunded_n": n_if(in_f, report_buckets.REFUNDED),
            }},
        ], allowDiskUse=True).to_list(length=1)
        g = rows[0] if rows else {}
        gv = lambda k: r2(g.get(k) or 0)  # noqa: E731
        amounts = {
            "paid_ahead": gv("paid_ahead"), "completed_off_day": -gv("completed_off_day"),
            "wallet": -gv("wallet"), "not_collected": -gv("not_collected"), "above_bill": gv("above_bill"),
        }
        earned, received = gv("earned"), gv("received")
        back = await PaymentService(self.db)._paid_back(date_from, date_to)
        paid_back = r2((back.get(center_id) or {}).get("amount", 0.0)) if center_id else r2(sum(v["amount"] for v in back.values()))
        refunded = gv("refunded")
        lines = [
            {"key": k, "label": label, "hint": hint, "amount": amounts[k], "count": int(g.get(f"{k}_n") or 0)}
            for k, label, hint in LINES
        ]
        unexplained = r2(earned + sum(amounts.values()) - received)
        memo = [
            {"key": k, "label": label, "hint": hint, "amount": gv(k), "count": int(g.get(f"{k}_n") or 0)}
            for k, label, hint in MEMO_LINES
            if k != "gateway_unapplied"
        ]
        if not center_id:
            # FN2: money Razorpay received that no total applied yet — platform-wide, a current-state figure (not windowed).
            from app.services.payment_service import _SIDE_LEDGER_KINDS

            un = await report_buckets.gateway_unapplied(self.db, _SIDE_LEDGER_KINDS)
            meta = next(m for m in MEMO_LINES if m[0] == "gateway_unapplied")
            memo.append({"key": meta[0], "label": meta[1], "hint": meta[2], "amount": un["amount"], "count": un["count"]})
        received_net = r2(received - paid_back - refunded)
        plan_earned, plan_received = await self._plan_sales(s, e, date_from, date_to, center_id)
        return {
            "period": {"from": date_from, "to": date_to},
            "earned": earned, "received_gross": received, "paid_back": paid_back, "refunded": refunded,
            "received_net": received_net,
            # Plan sales sit beside the bookings on BOTH screens (Analytics 'Revenue Earned' = bookings + plan sales; Finance 'Money
            # Received' + 'Plan Sales'): the totals below are the two headline numbers each screen shows, from the SAME readers.
            "plan_sales": plan_received, "plan_earned": plan_earned, "plan_wallet_refunds": r2(plan_earned - plan_received),
            "earned_total": r2(earned + plan_earned), "received_total": r2(received_net + plan_received),
            "lines": lines, "memo_lines": memo, "unexplained": unexplained,
        }

    async def _plan_sales(self, s: datetime, e: datetime, date_from: str | None, date_to: str | None, center_id: str | None) -> tuple[float, float]:
        """(plan money counted on the Analytics side, plan money counted on the Finance side) for the period.

        Analytics: `KpiService._plan_revenue` + `_society_revenue` (what plan sales KEPT — paid minus gateway refunds). Finance:
        `FinanceService._bookings_earning(...)['plan_paise']` (the same, minus custom-plan cars given back to a customer's wallet).
        The two differ only by that wallet money, which the response names (`plan_wallet_refunds`) so nothing is unexplained. A
        center-scoped view uses the one center-scoped reader on both sides."""
        kpi = KpiService(self.db)
        if center_id:
            kept = r2((await report_buckets.plan_money(self.db, s, e, center_id))["kept_paise"] / 100)
            soc = await kpi._society_revenue(s, e, center_id)
            total = r2(kept + soc)
            return total, total
        from app.services.finance_service import FinanceService

        lo, hi = FinanceService.period_days(date_from, date_to)
        earned = r2(await kpi._plan_revenue(s, e) + await kpi._society_revenue(s, e))
        fin = await FinanceService(self.db)._bookings_earning(lo, hi)
        return earned, r2(fin["plan_paise"] / 100)

    async def drill(self, line: str, date_from: str | None, date_to: str | None, center_id: str | None = None, limit: int = 200) -> list[dict]:
        """The bookings behind one reconciliation line (same conditions as `reconcile`), biggest difference first."""
        if line not in LINE_KEYS:
            return []
        s, e = _day_bounds(date_from, date_to)
        w = PaymentService._collections_window(date_from or now_ist().date().isoformat(), date_to or now_ist().date().isoformat())
        fs, fe = w["$gte"], w["$lt"]
        in_a, in_f = _completed_in(s, e), _in_finance(fs, fe)
        paid, total, wallet, due = report_buckets.PAID, report_buckets.TOTAL, report_buckets.WALLET, report_buckets.DUE
        both = {"$and": [in_a, in_f]}
        resid = {"$add": [{"$subtract": [paid, total]}, wallet, due]}
        diff = {
            "paid_ahead": paid, "completed_off_day": {"$multiply": [-1, total]}, "wallet": {"$multiply": [-1, wallet]},
            "not_collected": {"$multiply": [-1, due]}, "above_bill": resid,
        }[line]
        cond = {
            "paid_ahead": {"$and": [in_f, {"$not": [in_a]}]}, "completed_off_day": {"$and": [in_a, {"$not": [in_f]}]},
            "wallet": both, "not_collected": both, "above_bill": both,
        }[line]
        rows = await self.db.bookings.aggregate([
            {"$match": self._match(s, e, fs, fe, center_id)},
            {"$addFields": {"_diff": diff, "_in": cond}},
            {"$match": {"_in": True, "$expr": {"$gt": [{"$abs": "$_diff"}, EPSILON]}}},
            {"$sort": {"_diff": -1, "_id": 1}}, {"$limit": max(1, min(limit, 500))},
            {"$project": {
                "booking_number": 1, "status": 1, "scheduled_date": 1, "service_center_id": 1, "total_amount": 1,
                "wallet_applied": 1, "amount_paid": 1, "paid_cash": 1, "paid_online": 1, "payment_status": 1, "_diff": 1,
            }},
        ], allowDiskUse=True).to_list(length=limit)
        out = []
        for b in rows:
            sched = b.get("scheduled_date")
            out.append({
                "booking_id": str(b["_id"]), "booking_number": b.get("booking_number"), "status": b.get("status"),
                "scheduled_date": sched.date().isoformat() if isinstance(sched, datetime) else None,
                "total": r2(b.get("total_amount")), "received": r2((b.get("paid_cash") or 0) + (b.get("paid_online") or 0)),
                "wallet": r2(b.get("wallet_applied")), "difference": r2(b.get("_diff")),
            })
        return out
