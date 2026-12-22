"""
The monthly TAX REPORT (12-22): taxable value and tax by head × rate for one IST month, built from the same final figures every
screen reads, with a TIE-OUT footer that proves the totals equal Finance's own numbers and names every difference.

PERIOD STABILITY: a month is Σ the amounts BILLED AT SUPPLY (frozen in the sale's tax stamp: `billed_paise`) + the CREDIT / DEBIT
NOTES issued in that month (a discount or price change after completion = the booking's ledger events after `billed_at`, by the
event's IST day; a refund by the day it was refunded). Editing, discounting or refunding later therefore never changes a month
already filed — the change appears in the month it happened. Anything that cannot be dated from the books is flagged 'Estimated'
(a booking stamped before `billed_paise` existed; a change with no ledger event because Money History was off).

HEADS (one line each, rate by the sale's immutable snapshot — see tax_money.py):
  Services       washes COMPLETED in the month (time of supply = completion day): the bill at supply after every discount, WITHOUT
                 the tip (a tip is voluntary and outside the taxable value). Plan-covered washes bill ₹0 — their value is taxed once,
                 at the plan sale, never again at the wash. Later price changes / refunds are notes in the month they happen.
  Plan Sales     monthly + custom plan sales PAID in the month (advance receipt = tax on receipt), net of Razorpay refunds.
  Society Plans  society activations / renewals applied in the month, net of Razorpay refunds.
  Shop           orders counted as sales, dated by the day paid: goods tax from the invoice's own split (per-line product rate, HSN),
                 plus shipping and the COD fee (taxable at the principal rate, as on the invoice), net of partial refunds.

Prices are tax-INCLUSIVE, so tax = the part of the amount that is tax (`tax_money.split_inclusive`); taxable + tax == amount to the
paisa on every sale, and the report sums the per-sale results (the way an invoice register would).

PLACE OF SUPPLY: a service / plan is supplied in the company's state (CGST + SGST) unless the booking's center sits in another
state with a known GST state code (IGST). Plans carry no delivery address: intra-state. Shop: the invoice's own rule.

TIE-OUT (the figures come from `finance_picture` / `report_buckets`, never recomputed here):
  Services billed (incl. tax, before refunds) + tips            = Earned for bookings (Analytics / Finance)
  Plan Sales billed − Razorpay refunds                          = Plan Sales kept (`plan_money.kept`)
  Society billed − refunds                                      = Society Sales kept (`society_money.kept`)
  Shop goods (incl. tax) − partial refunds                      = Shop (finance_picture.shop)
Any difference is shown as a line with its likely cause — a tax number that does not tie must show the gap, not hide it.

Read-only. Scoped like every report (center_selection): `center_ids` None = all centers.
"""
from __future__ import annotations

import calendar
import csv
import io
from datetime import datetime

from app.services import report_buckets, tax_money
from app.services.booking_money import r2

MAX_DOCS = 50_000  # a month is a few thousand; the cap only protects the event loop, and `truncated` says so
HEADS = ("services", "plans", "society", "shop")
HEAD_LABEL = {"services": "Services", "plans": "Plan Sales", "society": "Society Plans", "shop": "Shop"}


def month_bounds(month: str) -> tuple[str, str]:
    """'2026-12' → ('2026-12-01', '2026-12-31')."""
    try:
        y, m = int(month[:4]), int(month[5:7])
        if not (1 <= m <= 12) or len(month) != 7 or month[4] != "-":
            raise ValueError
    except (ValueError, IndexError):
        from app.core.exceptions import BadRequestException

        raise BadRequestException("The month must look like 2026-12.")
    return f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}"


def paise(rupees) -> int:
    return int(round(float(rupees or 0) * 100))


class _Acc:
    """Accumulates sales into (head, rate, place) rows."""

    def __init__(self):
        self.rows: dict[tuple, dict] = {}

    def add(self, head: str, rate: float, place: str, gross: int, credit: int, taxable: int, tax: int, sac: str | None = None, *, count: int = 1,
            note: bool = False, estimated: bool = False) -> None:
        row = self.rows.setdefault((head, float(rate), place), {
            "head": head, "label": HEAD_LABEL[head], "rate_percent": float(rate), "place": place, "sac": sac,
            "count": 0, "gross_paise": 0, "credit_paise": 0, "taxable_paise": 0, "tax_paise": 0, "notes_paise": 0, "estimated_paise": 0,
        })
        if note:  # credit / debit notes issued in the month (signed: a credit note is negative)
            row["notes_paise"] += gross - credit
        if estimated:
            row["estimated_paise"] += gross - credit
        row["count"] += count
        row["gross_paise"] += gross
        row["credit_paise"] += credit
        row["taxable_paise"] += taxable
        row["tax_paise"] += tax

    def finish(self) -> list[dict]:
        out = []
        for key in sorted(self.rows, key=lambda k: (HEADS.index(k[0]), k[1], k[2])):
            row = dict(self.rows[key])
            tax = row["tax_paise"]
            if row["place"] == "inter":
                row.update(cgst_paise=0, sgst_paise=0, igst_paise=tax)
            else:
                cgst, sgst = tax_money.split_halves(tax)
                row.update(cgst_paise=cgst, sgst_paise=sgst, igst_paise=0)
            row["net_paise"] = row["gross_paise"] - row["credit_paise"]
            out.append(row)
        return out


def _day(dt: datetime | None) -> str | None:
    return tax_money._ist_day(dt)  # noqa: SLF001 — one IST-day rule


async def _center_states(db) -> dict[str, str | None]:
    """center id → GST state code (None when unknown)."""
    from app.services.shop_invoice_service import GST_STATE_CODES

    out: dict[str, str | None] = {}
    async for c in db.service_centers.find({}, {"location.state": 1}):
        out[str(c["_id"])] = GST_STATE_CODES.get(((c.get("location") or {}).get("state") or "").strip())
    return out


def _place(company_state: str | None, center_state: str | None) -> str:
    return "inter" if (company_state and center_state and company_state != center_state) else "intra"


# ---------------------------------------------------------------------------------------------------------------- the heads


async def _services(db, acc: _Acc, settings: dict, s, e, centers: list[str] | None, states: dict) -> dict:
    match: dict = {"is_deleted": {"$ne": True}, "$expr": report_buckets.completed_in(s, e)}
    if centers is not None:
        match["service_center_id"] = {"$in": centers}
    cursor = db.bookings.aggregate([
        {"$match": match},
        {"$project": {
            "billed": {"$max": [0, {"$subtract": [report_buckets.TOTAL, report_buckets.TIP]}]}, "tip": report_buckets.TIP,
            "tax_snapshot": 1, "closed_at": 1, "completed_at": 1, "created_at": 1, "service_center_id": 1,
        }},
    ], allowDiskUse=True)
    out = {"billed": 0, "billed_at_supply": 0, "tips": 0, "count": 0, "estimated": 0, "truncated": False}
    company_state = settings.get("state_code")
    async for b in cursor:
        if out["count"] >= MAX_DOCS:
            out["truncated"] = True
            break
        out["count"] += 1
        current = paise(b["billed"])
        snap = tax_money.effective_snapshot(b, settings, _day(b.get("closed_at") or b.get("completed_at") or b.get("created_at")))
        # The bill AT SUPPLY (frozen in the stamp). A booking stamped before `billed_paise` existed is reported at its current bill and
        # flagged Estimated — it cannot be proven what it billed on the day.
        frozen = snap.get("billed_paise")
        gross = int(frozen) if frozen is not None else current
        estimated = frozen is None
        taxable, tax = tax_money.split_inclusive(gross, snap["rate_percent"])
        acc.add("services", snap["rate_percent"], _place(company_state, states.get(str(b.get("service_center_id")))), gross, 0, taxable, tax, snap["sac"],
                estimated=estimated)
        out["billed"] += current            # the tie-out side: what Earned shows today
        out["billed_at_supply"] += gross
        out["tips"] += paise(b.get("tip"))
        out["estimated"] += 1 if estimated else 0
    return out


def _naive(dt):
    return dt.replace(tzinfo=None) if isinstance(dt, datetime) and dt.tzinfo else dt


async def _service_notes(db, acc: _Acc, settings: dict, lo: str, hi: str, s, e, centers: list[str] | None, states: dict) -> dict:
    """CREDIT / DEBIT NOTES issued in the month on services already supplied:
      1. a price change after completion — the booking's ledger events (`charge` +, `discount` −) after the stamp's `billed_at`, by the
         event's IST day (needs Money History);
      2. a refund of a completed booking — by the day it was refunded;
      3. a change the books cannot date (no ledger event: Money History was off) — the part of today's bill that neither the frozen
         bill nor the events explain, dated by the booking's last update: 'Estimated'."""
    out = {"notes_paise": 0, "estimated_notes": 0}
    company_state = settings.get("state_code")

    def note(b: dict, delta: int, *, estimated: bool = False) -> None:
        if not delta:
            return
        snap = tax_money.effective_snapshot(b, settings, _day(b.get("closed_at") or b.get("completed_at") or b.get("created_at")))
        place = _place(company_state, states.get(str(b.get("service_center_id"))))
        taxable, tax = tax_money.split_inclusive(abs(delta), snap["rate_percent"])
        if delta < 0:
            acc.add("services", snap["rate_percent"], place, 0, -delta, -taxable, -tax, snap["sac"], count=0, note=True, estimated=estimated)
        else:
            acc.add("services", snap["rate_percent"], place, delta, 0, taxable, tax, snap["sac"], count=0, note=True, estimated=estimated)
        out["notes_paise"] += delta
        out["estimated_notes"] += 1 if estimated else 0

    scope = {"service_center_id": {"$in": centers}} if centers is not None else {}
    fields = {"status": 1, "tax_snapshot": 1, "closed_at": 1, "completed_at": 1, "created_at": 1, "service_center_id": 1, "tip_amount": 1,
              "total_amount": 1, "refunded_at": 1, "updated_at": 1, "payment_status": 1, "paid_cash": 1, "paid_online": 1, "amount_paid": 1,
              "refunded_amount": 1, "wallet_applied": 1, "payment_method": 1, "discount_amount": 1, "is_deleted": 1}

    # 1. price changes after completion (ledger events dated in the month)
    ev_match: dict = {"ledger_event": True, "kind": {"$in": ["charge", "discount"]}, "ist_day": {"$gte": lo, "$lte": hi}}
    if centers is not None:
        ev_match["center_id"] = {"$in": centers}
    events = await db.booking_adjustments.find(ev_match, {"booking_id": 1, "amount_paise": 1, "ts": 1, "ist_day": 1}).limit(MAX_DOCS).to_list(length=MAX_DOCS)
    from bson import ObjectId

    ids = {ev["booking_id"] for ev in events if ObjectId.is_valid(str(ev.get("booking_id")))}
    books = {str(b["_id"]): b for b in await db.bookings.find({"_id": {"$in": [ObjectId(i) for i in ids]}}, fields).to_list(length=None)} if ids else {}
    per: dict[str, int] = {}
    for ev in events:
        b = books.get(str(ev.get("booking_id")))
        if not b or b.get("status") != "completed" or b.get("is_deleted"):
            continue
        stamp = b.get("tax_snapshot") or {}
        supply = _day(b.get("closed_at") or b.get("completed_at") or b.get("created_at"))
        billed_at = _naive(stamp.get("billed_at"))
        ts = _naive(ev.get("ts"))
        if billed_at is not None and ts is not None:
            after = ts > billed_at
        else:  # not stamped (older booking): only an event on a LATER day than the supply day is a note
            after = bool(supply) and ev.get("ist_day") > supply
        if after:
            per[str(ev["booking_id"])] = per.get(str(ev["booking_id"]), 0) + int(ev.get("amount_paise") or 0)
    for bid, delta in per.items():
        note(books[bid], delta)

    # 2. refunds of completed bookings, by the day refunded
    r_match = {"is_deleted": {"$ne": True}, "status": "completed", "payment_status": "refunded", **scope,
               "$or": [{"refunded_at": {"$gte": s, "$lt": e}}, {"refunded_at": None, "updated_at": {"$gte": s, "$lt": e}}]}  # (older rows: no refunded_at)
    async for b in db.bookings.find(r_match, fields).limit(MAX_DOCS):
        taxable_bill = max(0, paise(b.get("total_amount")) - paise(b.get("tip_amount")))
        credit = min(paise(min(float(b.get("refunded_amount") or 0), float(b.get("amount_paid") or b.get("refunded_amount") or 0))), taxable_bill) if taxable_bill else 0
        note(b, -credit)

    # 3. undated changes: stamped bookings whose bill today is not explained by the frozen bill + their events, last touched in the month
    u_match = {"is_deleted": {"$ne": True}, "status": "completed", "tax_snapshot.billed_paise": {"$ne": None}, "updated_at": {"$gte": s, "$lt": e}, **scope}
    cand = await db.bookings.find(u_match, fields).limit(MAX_DOCS).to_list(length=MAX_DOCS)
    if cand:
        sums: dict[str, int] = {}
        async for r in db.booking_adjustments.aggregate([
            {"$match": {"ledger_event": True, "kind": {"$in": ["charge", "discount"]}, "booking_id": {"$in": [str(b["_id"]) for b in cand]}}},
            {"$project": {"booking_id": 1, "amount_paise": 1, "ts": 1}},
        ]):
            sums.setdefault(r["booking_id"], []).append(r)  # type: ignore[arg-type]
        for b in cand:
            stamp = b["tax_snapshot"]
            billed_at = _naive(stamp.get("billed_at"))
            explained = sum(int(r.get("amount_paise") or 0) for r in sums.get(str(b["_id"]), []) if billed_at is None or (_naive(r.get("ts")) or billed_at) > billed_at)
            current = max(0, paise(b.get("total_amount")) - paise(b.get("tip_amount")))
            unexplained = current - int(stamp["billed_paise"]) - explained
            if unexplained and _day(b.get("updated_at")) and lo <= _day(b.get("updated_at")) <= hi:
                note(b, unexplained, estimated=True)
    return out


async def _plans(db, acc: _Acc, settings: dict, s, e, centers: list[str] | None) -> dict:
    extra: dict = {}
    if centers is not None:
        extra["service_center_id"] = {"$in": centers}
    match = report_buckets.plan_order_match(s, e, None, extra)
    out = {"gross": 0, "refunded": 0, "count": 0, "truncated": False}
    async for o in db.payment_orders.find(match, {"amount_paise": 1, "refunded_amount_paise": 1, "tax_snapshot": 1, "paid_at": 1, "created_at": 1}):
        if out["count"] >= MAX_DOCS:
            out["truncated"] = True
            break
        out["count"] += 1
        gross = int(o.get("amount_paise") or 0)
        snap = tax_money.effective_snapshot(o, settings, _day(o.get("paid_at") or o.get("created_at")))
        taxable, tax = tax_money.split_inclusive(gross, snap["rate_percent"])   # billed at the sale — refunds are notes of THEIR month
        acc.add("plans", snap["rate_percent"], "intra", gross, 0, taxable, tax, snap["sac"])
        out["gross"] += gross
        out["refunded"] += min(int(o.get("refunded_amount_paise") or 0), gross)   # the tie-out side (what Plan Sales keeps today)
    return out


async def _plan_notes(db, acc: _Acc, settings: dict, s, e, centers: list[str] | None) -> dict:
    """Razorpay refunds of plan sales as credit notes in the month they were refunded (each `refund_history` entry by its own day; an
    older order without history by `refunded_at`), whatever month the plan was sold in."""
    out = {"credit_paise": 0}
    match: dict = {
        "purpose": {"$in": report_buckets.PLAN_ORDER_PURPOSES}, "status": "paid", "refunded_amount_paise": {"$gt": 0},
        "$or": [{"refund_history.at": {"$gte": s, "$lt": e}}, {"refund_history": {"$exists": False}, "refunded_at": {"$gte": s, "$lt": e}}],
    }
    if centers is not None:
        match["service_center_id"] = {"$in": centers}
    async for o in db.payment_orders.find(match, {"amount_paise": 1, "refunded_amount_paise": 1, "refund_history": 1, "refunded_at": 1, "tax_snapshot": 1, "paid_at": 1, "created_at": 1}).limit(MAX_DOCS):
        history = o.get("refund_history")
        if history:
            credit = sum(int(h.get("amount_paise") or 0) for h in history if h.get("at") and s <= _naive(h["at"]) < e)
        else:
            credit = int(o.get("refunded_amount_paise") or 0)
        credit = min(credit, int(o.get("amount_paise") or 0))
        if credit <= 0:
            continue
        snap = tax_money.effective_snapshot(o, settings, _day(o.get("paid_at") or o.get("created_at")))
        taxable, tax = tax_money.split_inclusive(credit, snap["rate_percent"])
        acc.add("plans", snap["rate_percent"], "intra", 0, credit, -taxable, -tax, snap["sac"], count=0, note=True)
        out["credit_paise"] += credit
    return out


async def _society(db, acc: _Acc, settings: dict, s, e, centers: list[str] | None) -> dict:
    match: dict = {"created_at": {"$gte": s, "$lt": e}}
    if centers is not None:
        match["service_center_id"] = {"$in": centers}
    cursor = db.society_payments.aggregate([
        {"$match": match},
        {"$lookup": {
            "from": "payment_orders", "let": {"oid": "$razorpay_order_id"},
            "pipeline": [
                {"$match": {"$expr": {"$and": [{"$ne": ["$$oid", None]}, {"$eq": ["$razorpay_order_id", "$$oid"]}]}}},
                {"$project": {"refunded_amount_paise": 1}}, {"$limit": 1},
            ],
            "as": "_order",
        }},
        {"$project": {"amount": {"$ifNull": ["$amount", 0]}, "refunded_paise": {"$ifNull": [{"$first": "$_order.refunded_amount_paise"}, 0]},
                      "tax_snapshot": 1, "created_at": 1}},
    ], allowDiskUse=True)
    out = {"gross": 0, "refunded": 0, "count": 0, "truncated": False}
    async for p in cursor:
        if out["count"] >= MAX_DOCS:
            out["truncated"] = True
            break
        out["count"] += 1
        gross = paise(p["amount"])
        credit = min(int(p.get("refunded_paise") or 0), gross)
        snap = tax_money.effective_snapshot(p, settings, _day(p.get("created_at")))
        taxable, tax = tax_money.split_inclusive(gross - credit, snap["rate_percent"])
        acc.add("society", snap["rate_percent"], "intra", gross, credit, taxable, tax, snap["sac"])
        out["gross"] += gross
        out["refunded"] += credit
    return out


async def _shop(db, acc: _Acc, settings: dict, s, e) -> dict:
    """Company-wide (orders carry no center). Goods + shipping/COD fee, tax by the invoice's own per-line split."""
    from app.services.shop_invoice_service import build_invoice_data
    from app.services.shop_order_service import COUNTED

    basis = {"$ifNull": ["$payment.paid_at", "$created_at"]}
    match = {"status": {"$in": list(COUNTED)}, "is_deleted": {"$ne": True}, "$expr": report_buckets.between(basis, s, e)}
    shop_cfg = await db.shop_settings.find_one({"_id": "singleton"}, {"gstin": 1}) or {}
    company_gstin = settings.get("gstin") or shop_cfg.get("gstin")
    out = {"goods": 0, "fees": 0, "refunded": 0, "count": 0, "truncated": False}
    async for o in db.shop_orders.find(match):
        if out["count"] >= MAX_DOCS:
            out["truncated"] = True
            break
        out["count"] += 1
        stamp = o.get("tax_snapshot") or {}
        mode = stamp.get("mode") or (o.get("invoice") or {}).get("tax_mode") or ("tax" if company_gstin else "plain")
        gstin = stamp.get("gstin") or (o.get("invoice") or {}).get("gstin") or company_gstin or ""
        refund = paise((o.get("payment") or {}).get("refund_amount")) if (o.get("payment") or {}).get("refund_partial") else 0
        try:
            data = build_invoice_data(o, {"tax_mode": mode, "gstin": gstin})
        except Exception:  # an odd legacy order: take it as goods at rate 0 rather than fail the whole report
            goods = max(0, paise(o.get("total")) - paise(o.get("shipping_fee")) - paise(o.get("cod_fee")))
            data = {"rows": [{"net": goods / 100, "taxable": goods / 100, "tax": 0.0, "rate": 0}], "extras": [], "intra": True}
        rows = data["rows"]
        goods_net = sum(paise(r["net"]) for r in rows)
        fees_net = sum(paise(x["net"]) for x in data["extras"])
        taxable_total = sum(paise(r["taxable"]) for r in rows) + sum(paise(x["taxable"]) for x in data["extras"])
        tax_total = sum(paise(r["tax"]) for r in rows) + sum(paise(x["tax"]) for x in data["extras"])
        total = goods_net + fees_net
        credit = min(refund, goods_net)
        if credit and total:  # a partial refund is a credit note at the order's blended rate
            c_tax = int(round(tax_total * credit / total))
            taxable_total -= credit - c_tax
            tax_total -= c_tax
        rate = round(100 * tax_total / taxable_total, 2) if taxable_total > 0 and tax_total > 0 else 0.0
        place = "intra" if data.get("intra", True) or mode != "tax" else "inter"
        acc.add("shop", rate, place, total, credit, taxable_total, tax_total, None)
        out["goods"] += goods_net
        out["fees"] += fees_net
        out["refunded"] += credit
    return out


# ---------------------------------------------------------------------------------------------------------------- the report


async def tax_report(db, month: str, *, center_ids: list[str] | None = None) -> dict:
    """The month's tax report. `center_ids` None = every center (company view, includes Shop and unattributed plan sales);
    a list = exactly those centers (shop is company-wide and left out of a scoped view)."""
    from app.services import finance_picture
    from app.services.kpi_service import resolve_period

    lo, hi = month_bounds(month)
    s, e, _ps, _pe = resolve_period(None, lo, hi)
    settings = await tax_money.get_settings(db)
    states = await _center_states(db)
    acc = _Acc()
    svc = await _services(db, acc, settings, s, e, center_ids, states)
    plans = await _plans(db, acc, settings, s, e, center_ids)
    soc = await _society(db, acc, settings, s, e, center_ids)
    svc_notes = await _service_notes(db, acc, settings, lo, hi, s, e, center_ids, states)
    plan_notes = await _plan_notes(db, acc, settings, s, e, center_ids)
    shop = await _shop(db, acc, settings, s, e) if center_ids is None else None
    rows = acc.finish()

    totals = {k: sum(r[k] for r in rows) for k in ("count", "gross_paise", "credit_paise", "net_paise", "taxable_paise", "tax_paise", "cgst_paise", "sgst_paise", "igst_paise", "notes_paise", "estimated_paise")}

    # ---- tie-out against Finance's own numbers (same builders every screen uses) -------------------------------------
    ties: list[dict] = []

    def tie(key: str, label: str, tax_side: int, finance_side: int, why: str) -> None:
        ties.append({"key": key, "label": label, "tax_report_paise": tax_side, "finance_paise": finance_side,
                     "difference_paise": tax_side - finance_side, "ties": tax_side == finance_side, "note": why})

    if center_ids is None:
        earned_rupees = await finance_picture.booking_earned(db, lo, hi)
    else:
        earned_rupees = sum([await finance_picture.booking_earned(db, lo, hi, c) for c in center_ids]) if center_ids else 0.0
    tie("services", "Services Billed + Tips = Earned (Bookings)", svc["billed"] + svc["tips"], paise(earned_rupees),
        "Earned counts every washed booking's bill including tips, before refunds. A gap here usually means a booking billed with a "
        "negative or missing total.")
    if center_ids is None:
        pm = await report_buckets.plan_money(db, s, e)
        sm = await report_buckets.society_money(db, s, e)
    else:
        pm = {"kept_paise": 0}
        for c in center_ids:
            one = await report_buckets.plan_money(db, s, e, direct_center_id=c)
            pm["kept_paise"] += one["kept_paise"]
        sm = {"amount": sum([float((await report_buckets.society_money(db, s, e, c)).get("amount") or 0) for c in center_ids])} if center_ids else {"amount": 0}
    tie("plans", "Plan Sales Billed − Refunds = Plan Sales Kept", plans["gross"] - plans["refunded"], int(pm["kept_paise"]),
        "Finance's Plan Sales is what customers paid minus Razorpay refunds, dated by the day paid.")
    soc_kept = paise(sm.get("amount"))
    tie("society", "Society Billed − Refunds = Society Sales Kept", soc["gross"] - soc["refunded"], soc_kept,
        "Society sales are the payments applied in the month, minus gateway refunds.")
    if shop is not None:
        fp_shop = await finance_picture.shop(db, lo, hi)
        tie("shop", "Shop Goods − Partial Refunds = Shop (Finance)", shop["goods"] - shop["refunded"], paise(fp_shop.get("revenue")),
            "Finance's Shop line is goods only (no shipping or COD fee) net of partial refunds; shipping and the COD fee are taxable "
            "but are not shop revenue, so they are listed below.")
    extras = []
    # Why a month's tax figure is NOT today's Earned: what was billed at supply vs what the bookings bill now, and the notes issued.
    later = svc["billed"] - svc["billed_at_supply"]
    extras.append({"label": "Notes Issued In Month (Credit − / Debit +)", "amount_paise": svc_notes["notes_paise"] - plan_notes["credit_paise"]})
    extras.append({"label": "Later Changes To This Month's Bookings (Reported In The Month They Happened)", "amount_paise": later})
    if svc["estimated"] or svc_notes["estimated_notes"]:
        extras.append({"label": f"Estimated: {svc['estimated']} Booking(s) Without A Frozen Bill, {svc_notes['estimated_notes']} Undated Change(s)", "amount_paise": totals["estimated_paise"]})
    if shop is not None and shop["fees"]:
        extras.append({"label": "Shipping And COD Fee (Taxable, Not Shop Revenue)", "amount_paise": shop["fees"]})
    extras.append({"label": "Tips (Outside The Taxable Value)", "amount_paise": svc["tips"]})

    received = None
    if center_ids is None or len(center_ids) <= 1:
        from app.services.revenue_ledger import RevenueLedger

        rec = await RevenueLedger(db).reconcile(lo, hi, (center_ids or [None])[0] if center_ids else None)
        received = {"earned": rec["earned"], "money_received": rec["received_net"], "unexplained": rec["unexplained"],
                    "lines": [{"label": l["label"], "amount": l["amount"], "count": l["count"]} for l in rec["lines"] if l["amount"]]}

    return {
        "month": month, "period": {"from": lo, "to": hi}, "registered": bool(settings.get("gstin")),
        "company": {"gstin": settings.get("gstin"), "legal_name": settings.get("legal_name"), "state_code": settings.get("state_code")},
        "basis": "Time of supply: services = completion day, plans = day paid. Prices are tax-inclusive. A month = bills at supply + notes issued in the month.",
        "estimated": bool(svc["estimated"] or svc_notes["estimated_notes"]),
        "rows": rows, "totals": totals, "extras": extras, "ties": ties, "all_tie": all(t["ties"] for t in ties),
        "received": received,
        "truncated": bool(svc["truncated"] or plans["truncated"] or soc["truncated"] or (shop or {}).get("truncated")),
        "notes": [
            "Tips are outside the taxable value. A discount, price change or refund after the supply is a credit / debit note in the month it happened — a month already filed never changes.",
            "Estimated rows: a booking stamped before the frozen bill existed is reported at its current bill, and a change with no ledger event (Money History off) is dated by the booking's last update.",
            "Society and shop refunds are still netted in the month of the sale.",
            "A plan wash is not taxed again: the plan sale is taxed when the money is received.",
            "Not registered (no GSTIN saved): every rate is 0 and taxable value equals the amount." if not settings.get("gstin") else
            "Rates come from each sale's own snapshot, so a later rate change never alters a past month.",
            "Intra-state supplies are shown as CGST + SGST halves; a booking in a center whose state differs from the company's state is IGST.",
        ],
    }


def to_csv(report: dict) -> str:
    """The report as a CSV an accountant can open: one row per head × rate × place, totals, then the tie-out."""
    buf = io.StringIO()
    w = csv.writer(buf)
    rupees = lambda p: f"{p / 100:.2f}"  # noqa: E731
    w.writerow(["Tax Report", report["month"], "GSTIN", report["company"].get("gstin") or "Not Registered"])
    w.writerow(["Head", "Rate %", "Place Of Supply", "Sales", "Billed (Incl. Tax)", "Credit Notes", "Net (Incl. Tax)", "Taxable Value", "CGST", "SGST", "IGST", "Total Tax"])
    for r in report["rows"]:
        w.writerow([r["label"], r["rate_percent"], "Inter-State" if r["place"] == "inter" else "Intra-State", r["count"], rupees(r["gross_paise"]), rupees(r["credit_paise"]),
                    rupees(r["net_paise"]), rupees(r["taxable_paise"]), rupees(r["cgst_paise"]), rupees(r["sgst_paise"]), rupees(r["igst_paise"]), rupees(r["tax_paise"])])
    t = report["totals"]
    w.writerow(["Total", "", "", t["count"], rupees(t["gross_paise"]), rupees(t["credit_paise"]), rupees(t["net_paise"]), rupees(t["taxable_paise"]),
                rupees(t["cgst_paise"]), rupees(t["sgst_paise"]), rupees(t["igst_paise"]), rupees(t["tax_paise"])])
    w.writerow([])
    w.writerow(["Tie-Out With Finance", "Tax Report", "Finance", "Difference", "Ties"])
    for x in report["ties"]:
        w.writerow([x["label"], rupees(x["tax_report_paise"]), rupees(x["finance_paise"]), rupees(x["difference_paise"]), "Yes" if x["ties"] else "No"])
    for x in report["extras"]:
        w.writerow([x["label"], rupees(x["amount_paise"])])
    return buf.getvalue()
