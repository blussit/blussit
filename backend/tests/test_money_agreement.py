"""Cross-screen money agreement (docs/MONEY_SINGLE_SOURCE.md §4.1 stage 0, task S0.2).

Seeded, randomised scenarios drive the REAL service methods (create, online/cash payment, tip, tip share, manager / captain /
admin discount, admin price edit up and down, remove a service, cancel with a fee, waive the fee, hand the cash over, resolve a
refund due). After EVERY step the audit asserts

  * the per-booking invariants (money_invariants D1–D11 and the X-checks over the booking's own rows), and
  * that every screen reads the SAME money: Analytics "Earned", Finance "Money Received" (RevenueLedger.reconcile), the
    Collections page, the manager's Take Cash (payroll cash), the Discounts Given report, the booking view and the WhatsApp
    bot's payment text — each against an oracle computed from the booking documents through `booking_money`.

Scenarios that fail TODAY are listed in SEED_XFAIL / the named tests with `xfail(strict=True)` and the root cause (file:line):
that list is the worklist for the money design. A fix flips the test to XPASS (strict → fails) and the mark is removed.
Run:  ./scripts/dev.sh test tests/test_money_agreement.py
"""
import itertools
import random
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from bson import ObjectId

from app.core.exceptions import AppException
from app.schemas.booking_adjust_schema import AdminBookingEditRequest, BookingDiscountRequest, CaptainDiscountRequest
from app.services import booking_money as bm
from app.services import discount_report_service, finance_service
from app.services import money_invariants as mi
from app.services.booking_adjust_service import BookingAdjustService
from app.services.booking_admin_edit_service import BookingAdminEditService
from app.services.booking_service import BookingService
from app.services.customer_charge_service import CustomerChargeService
from app.services.kpi_service import KpiService
from app.services.payment_service import PaymentService
from app.services.payroll_service import PayrollService
from app.services.revenue_ledger import RevenueLedger
from app.services.whatsapp_bot_service import WhatsAppBotService
from app.utils.timezone import now_ist
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.test_captain_due_refresh import _complete

pytestmark = pytest.mark.asyncio

TOL = 0.011
_N = itertools.count(1)


@pytest.fixture(autouse=True)
def _no_staff_throttle(monkeypatch):
    """A scenario makes dozens of staff money changes in seconds — far above the real per-actor throttle (60 / 5 min)."""
    async def _free(self, actor_id, limit, window_seconds=300):
        return None

    monkeypatch.setattr(BookingAdjustService, "throttle", _free)


@pytest.fixture(autouse=True)
async def _leave_no_adjustment_rows_behind(db):
    """The test database lives for the whole session and the staff throttle counts `booking_adjustments` rows per actor in
    the last 5 minutes: these scenarios write hundreds, which would rate-limit every later test that uses the same admin."""
    yield
    await db.booking_adjustments.delete_many({})


@pytest.fixture(autouse=True)
async def _leave_no_bookings_behind(db):
    """Same shared session database: the KPI parity tests (test_scale_parity) read EVERY booking and some scenario bookings are
    built by hand without `created_at`. Remove what a test created so later files see the data they expect."""
    # Also the people and wallets a scenario makes: the shared database is paged (e.g. the first 50 customers), so hundreds of
    # leftover users push other files' own users off page one.
    names = ["bookings", "users", "captain_wallets", "customer_wallets", "customer_wallet_ledger", "wallet_transactions"]
    before = {n: [d["_id"] async for d in db[n].find({}, {"_id": 1})] for n in names}
    # Seat counters follow the bookings: removing bookings directly must give the seats back, or the nightly drift check
    # (and the test that asserts a quiet log) sees counters of bookings that no longer exist.
    seats = ["slot_capacity", "daily_capacity", "slot_holds"]
    seat_docs = {n: [d async for d in db[n].find({})] for n in seats}
    yield
    for n in names:
        await db[n].delete_many({"_id": {"$nin": before[n]}})
    for n in seats:
        await db[n].delete_many({})
        if seat_docs[n]:
            await db[n].insert_many(seat_docs[n])

# ------------------------------------------------------------------------------------------------------------------------
# the worklist: seeds that fail today -> {violation code: root cause}. Filled from a real run; see the report.
# ------------------------------------------------------------------------------------------------------------------------
SEEDS = [11, 23, 42, 77, 101, 2026, 31337, 4242, 5, 9001, 65537, 777]
_C1 = ("C1 — money_service.py on_price_change (the `cut_cash = min(cut, cash_in)` step, ~l.528-570): a discount after payment is cut from paid_cash "
       "first, and paid_cash holds the tip that was handed over in cash — the tip leaves its bucket (D9) and Finance / Collections then split cash and "
       "online wrongly (see test_a_discount_never_eats_the_cash_tip)")
_C2 = ("C2 — Part K rule in money_service.captain_cash_shift / on_price_change: cash the captain already handed in is never touched while the booking's "
       "received drops with a later discount, so the business holds more cash than any 'received' figure and no field names the difference "
       "(see test_a_discount_after_the_cash_was_handed_in_leaves_an_unnamed_surplus)")
SEED_XFAIL: dict[int, str] = {}  # C1 / C2 / C4 fixed 12-21 (money_service on_price_change; named memo line in revenue_ledger)


def _r(v) -> float:
    return round(float(v or 0), 2)


class Ctx:
    def __init__(self, db, s, seed):
        self.db, self.s, self.seed = db, s, seed
        self.rng = random.Random(seed)
        self.ids: list[str] = []
        self.refused: list[str] = []
        self.log: list[str] = []
        self.violations: list[tuple[int, str, str, str]] = []  # (step no, step, code, detail)
        self.extra_service: str | None = None

    async def doc(self, bid):
        return await fb.doc(self.db, bid)

    async def docs(self):
        return [await self.doc(i) for i in self.ids]


def _app_error(exc: Exception) -> bool:
    return isinstance(exc, AppException)


async def _mgr(ctx):
    return {"id": ctx.s["mgr"]["id"], "role": "manager", "center": ctx.s["center_id"]}


async def _admin(ctx):
    return {"id": ctx.s["admin"]["id"], "role": "admin", "center": None}


# ------------------------------------------------------------------------------------------------------------------------
# steps — each returns a short description when it did something, None when its precondition was not met
# ------------------------------------------------------------------------------------------------------------------------


async def st_create(ctx):
    if len(ctx.ids) >= 3:
        return None
    keys = ctx.s["keys"]
    b = await fb.book(ctx.db, ctx.s["cu"], ctx.s["when"], keys[len(ctx.ids) % len(keys)])
    ctx.ids.append(b["id"])
    d = await ctx.doc(b["id"])
    return f"create total={d['total_amount']}"


async def _pick(ctx, pred):
    ds = [d for d in await ctx.docs() if pred(d)]
    return ctx.rng.choice(ds) if ds else None


def _live(d):
    return d["status"] not in ("cancelled", "completed") and not d.get("is_deleted")


def _done(d):
    return d["status"] == "completed"


async def st_complete(ctx):
    d = await _pick(ctx, _live)
    if not d:
        return None
    await _complete(ctx.db, ctx.s, str(d["_id"]))
    return f"complete {d['booking_number']}"


async def st_pay_online(ctx):
    d = await _pick(ctx, lambda d: d["status"] != "cancelled" and bm.amount_due(d) >= 2)
    if not d:
        return None
    due = bm.amount_due(d)
    amount = due if ctx.rng.random() < 0.6 else float(max(1, int(due * ctx.rng.uniform(0.2, 0.9))))
    await fb.pay_online(ctx.db, str(d["_id"]), amount)
    return f"pay_online {d['booking_number']} {amount}"


async def st_collect_cash(ctx):
    d = await _pick(ctx, lambda d: _done(d) and bm.amount_due(d) >= 1 and d.get("captain_id"))
    if not d:
        return None
    await PaymentService(ctx.db).captain_collect_cash(str(d["_id"]), ctx.s["cap"]["id"], bm.amount_due(d))
    return f"collect_cash {d['booking_number']}"


async def st_tip(ctx):
    d = await _pick(ctx, _done)
    if not d:
        return None
    amount = ctx.rng.choice([0, 10, 20, 50, 100])
    method = ctx.rng.choice(["cash", "online"])
    await BookingService(ctx.db).set_tip(str(d["_id"]), amount, ctx.s["mgr"]["id"], "manager", ctx.s["center_id"], tip_method=method)
    return f"tip {d['booking_number']} {amount} {method}"


async def st_tip_share(ctx):
    d = await _pick(ctx, lambda d: _done(d) and float(d.get("tip_amount") or 0) > 0 and d.get("captain_id") and d.get("completed_by_role") != "manager")
    if not d:
        return None
    tip = float(d["tip_amount"])
    share = float(ctx.rng.choice([0, int(tip // 2), int(tip)]))
    await BookingService(ctx.db).set_tip(
        str(d["_id"]), tip, ctx.s["mgr"]["id"], "manager", ctx.s["center_id"], tip_method=d.get("tip_method") or "cash", tip_captain_share=share,
    )
    return f"tip_share {d['booking_number']} {share}"


def _discount_amount(ctx, d, cap=60):
    room = max(0, int(bm.total_of(d) - float(d.get("tip_amount") or 0) - 1))
    return ctx.rng.randint(1, max(1, min(cap, room)))


async def st_manager_discount(ctx):
    d = await _pick(ctx, lambda d: _live(d) and d["status"] != "completed")
    if not d:
        return None
    amount = _discount_amount(ctx, d)
    await BookingAdjustService(ctx.db).set_discount(
        str(d["_id"]), BookingDiscountRequest(amount=amount, reason="Customer paid a little less"), await _mgr(ctx),
    )
    return f"manager_discount {d['booking_number']} {amount}"


async def st_admin_discount(ctx):
    d = await _pick(ctx, lambda d: d["status"] != "cancelled" and bm.total_of(d) > 50)
    if not d:
        return None
    amount = _discount_amount(ctx, d, cap=40)
    await BookingAdjustService(ctx.db).set_discount(
        str(d["_id"]), BookingDiscountRequest(amount=amount, reason="Customer paid a little less"), await _admin(ctx),
    )
    return f"admin_discount {d['booking_number']} {amount}"


async def st_captain_discount(ctx):
    d = await _pick(ctx, lambda d: _done(d) and bm.amount_due(d) >= 5 and d.get("captain_id"))
    if not d:
        return None
    amount = ctx.rng.randint(1, 4)
    await BookingAdjustService(ctx.db).captain_discount(
        str(d["_id"]), CaptainDiscountRequest(amount=amount, idempotency_key=f"agree-{next(_N):06d}"),
        {"id": ctx.s["cap"]["id"], "role": "captain", "center": ctx.s["center_id"]},
    )
    return f"captain_discount {d['booking_number']} {amount}"


async def st_admin_edit_discount(ctx):
    d = await _pick(ctx, lambda d: d["status"] != "cancelled" and bm.total_of(d) > 60)
    if not d:
        return None
    amount = ctx.rng.randint(1, 40)
    await BookingAdminEditService(ctx.db).edit(
        str(d["_id"]), AdminBookingEditRequest(manager_discount=amount, reason="Customer paid a little less"), {"id": ctx.s["admin"]["id"], "role": "admin"},
    )
    return f"admin_edit_discount {d['booking_number']} {amount}"


async def _other_service(ctx) -> str | None:
    if ctx.extra_service is None:
        from tests.factories import get_star_wash_service_id

        star = await get_star_wash_service_id(ctx.db)
        rows = [x for x in await fb.services(ctx.db, addon=False) if str(x["_id"]) != star]
        ctx.extra_service = str(rows[0]["_id"]) if rows else ""
    return ctx.extra_service or None


async def st_admin_edit_price_up(ctx):
    other = await _other_service(ctx)
    d = await _pick(ctx, lambda d: _live(d) and len(d.get("service_ids") or []) == 1)
    if not d or not other:
        return None
    await BookingAdminEditService(ctx.db).edit(
        str(d["_id"]), AdminBookingEditRequest(service_ids=[*d["service_ids"], other], reason="Customer asked for one more service"),
        {"id": ctx.s["admin"]["id"], "role": "admin"},
    )
    return f"admin_edit_price_up {d['booking_number']}"


async def st_remove_service(ctx):
    d = await _pick(ctx, lambda d: d["status"] != "cancelled" and len(d.get("service_ids") or []) == 2)
    if not d:
        return None
    await BookingAdminEditService(ctx.db).edit(
        str(d["_id"]), AdminBookingEditRequest(service_ids=[d["service_ids"][0]], reason="Customer dropped a service"), {"id": ctx.s["admin"]["id"], "role": "admin"},
    )
    return f"remove_service {d['booking_number']}"


async def st_cancel(ctx):
    d = await _pick(ctx, _live)
    if not d:
        return None
    if ctx.rng.random() < 0.6:
        await fb.slot_in(ctx.db, [str(d["_id"])], ctx.rng.choice([30, 90, 600]))
    await BookingService(ctx.db).cancel_booking(str(d["_id"]), fb.cancel(), ctx.s["cu"]["id"], "customer", None)
    return f"cancel {d['booking_number']}"


async def st_waive_fee(ctx):
    ch = await ctx.db.customer_charges.find_one({"customer_id": ctx.s["cu"]["id"], "status": {"$in": ["open", "settled"]}, "amount": {"$gt": 0}})
    if not ch:
        return None
    await CustomerChargeService(ctx.db).adjust(str(ch["_id"]), 0, "waived in test", actor_id=ctx.s["admin"]["id"], actor_role="admin", actor_center_id=None)
    return f"waive_fee {ch['_id']}"


async def st_hand_over(ctx):
    d = await _pick(ctx, lambda d: _done(d) and d.get("captain_id") and d.get("completed_by_role") != "manager" and PayrollService.booking_cash(d)["held_paise"] > 0)
    if not d:
        return None
    held = PayrollService.booking_cash(d)["held_paise"]
    take = held if ctx.rng.random() < 0.6 else max(100, (held // 200) * 100)
    actor = SimpleNamespace(id=ctx.s["admin"]["id"], role="admin", service_center_id=None)
    await PayrollService(ctx.db).receive_cash(ctx.s["cap"]["id"], take, str(d["_id"]), "handed over", f"agree-{next(_N):06d}", actor)
    return f"hand_over {d['booking_number']} {take}"


async def st_resolve_refund(ctx):
    d = await _pick(ctx, lambda d: float(d.get("refund_due_amount") or 0) > 0)
    if not d:
        return None
    await BookingAdjustService(ctx.db).resolve_refund_due(str(d["_id"]), "Settled by hand in test", await _admin(ctx))
    return f"resolve_refund {d['booking_number']}"


STEPS = [
    (st_create, 3), (st_complete, 4), (st_pay_online, 3), (st_collect_cash, 3), (st_tip, 2), (st_tip_share, 1),
    (st_manager_discount, 2), (st_admin_discount, 2), (st_captain_discount, 2), (st_admin_edit_discount, 2),
    (st_admin_edit_price_up, 1), (st_remove_service, 1), (st_cancel, 1), (st_waive_fee, 1), (st_hand_over, 2), (st_resolve_refund, 1),
]


# ------------------------------------------------------------------------------------------------------------------------
# the audit — what must agree after every step
# ------------------------------------------------------------------------------------------------------------------------


async def related_rows(db, d: dict) -> dict:
    bid = str(d["_id"])
    return {
        "wallet_transactions": await db.wallet_transactions.find({"booking_id": bid}).to_list(None),
        "customer_wallet_ledger": await db.customer_wallet_ledger.find({"booking_id": bid}).to_list(None),
        "cash_receipts": await db.captain_cash_receipts.find({"allocations.booking_id": bid}).to_list(None),
        "customer_paybacks": await db.customer_paybacks.find({"booking_id": bid}).to_list(None),
        "last_adjustment": await db.booking_adjustments.find_one({"booking_id": bid}, sort=[("seq", -1)]),
    }


async def audit(ctx) -> list[tuple[str, str]]:
    """Every disagreement right now, as (code, detail). Empty = all screens tell the same story."""
    db, s = ctx.db, ctx.s
    out: list[tuple[str, str]] = []
    docs = await ctx.docs()
    # 1. invariants per booking (the row alone + the rows in other tables)
    for d in docs:
        for f in mi.check_booking_full(d, await related_rows(db, d)):
            if f["severity"] != mi.INFO:
                out.append((f"INV:{f['code']}", f"{d['booking_number']}: {f['message']}"))
    live = [d for d in docs if d["status"] != "cancelled" and not d.get("is_deleted")]
    completed = [d for d in live if d["status"] == "completed"]

    # 2. the revenue screens over the window that covers both the completion day (today) and the scheduled day
    today = now_ist().date().isoformat()
    when = s["when"]
    lo, hi = min(today, when), max(today, when)
    finance_service.clear_cache()
    rec = await RevenueLedger(db).reconcile(lo, hi, s["center_id"])
    earned_oracle = _r(sum(bm.total_of(d) for d in completed))
    in_window = [d for d in live if d.get("scheduled_date") and lo <= d["scheduled_date"].date().isoformat() <= hi]
    # Money the booking no longer applies because the customer's wallet was credited for it (a removed service, an overpayment):
    # it really arrived, so Finance still counts it — the one legitimate gap between "received" and the booking's own amount.
    credits = _r(sum(float(r["amount"]) for r in await db.customer_wallet_ledger.find(
        {"booking_id": {"$in": [str(d["_id"]) for d in in_window]}, "kind": {"$in": ["price_reduced", "overpayment", "adjustment"]}, "amount": {"$gt": 0}}).to_list(None)))
    # The same gap, now that a wallet is never credited automatically: money paid above the bill is a REFUND DUE on the booking
    # (open `refund_due_amount`, or decided and moved to `refund_due_resolved_total`) — it really arrived, so Finance counts it.
    refund_explained = _r(sum(_r(d.get("refund_due_held")) + _r(d.get("refund_due_held_resolved")) for d in in_window))
    received_oracle = _r(sum(bm.amount_paid_of(d) for d in in_window) + credits + refund_explained)
    if abs(rec["earned"] - earned_oracle) > TOL:
        out.append(("SCR:earned", f"Analytics Earned {rec['earned']} vs bookings' own totals {earned_oracle}"))
    if abs(rec["received_gross"] - received_oracle) > TOL:
        out.append(("SCR:received", f"Finance Money Received {rec['received_gross']} vs what the bookings received {received_oracle}"))
    if abs(rec["unexplained"]) > TOL:
        out.append(("SCR:unexplained", f"Earned→Received bridge leaves {rec['unexplained']} unexplained"))
    above = next((x for x in rec["lines"] if x["key"] == "above_bill"), {"amount": 0})
    above_oracle = _r(sum(float(r["amount"]) for r in await db.customer_wallet_ledger.find(
        {"booking_id": {"$in": [str(d["_id"]) for d in completed]}, "kind": {"$in": ["price_reduced", "overpayment", "adjustment"]}, "amount": {"$gt": 0}}).to_list(None))
        + sum(_r(d.get("refund_due_held")) + _r(d.get("refund_due_held_resolved")) for d in completed))
    if abs(above["amount"] - above_oracle) > TOL:
        out.append(("SCR:above_bill", f"{above['amount']} recorded above the bill ({above.get('count')} bookings) beyond what the wallet explains"))
    analytics = await KpiService(db).manager_overview(s["center_id"], *_period(lo, hi))
    if abs(analytics["current"]["revenue"] - earned_oracle) > TOL:
        out.append(("SCR:analytics_page", f"Analytics page revenue {analytics['current']['revenue']} vs {earned_oracle}"))

    # 3. Collections (per center)
    col = await PaymentService(db).center_collections(s["center_id"], "admin", None, lo, hi)
    t = col["totals"]
    if abs(t["net_collected"] - rec["received_net"]) > TOL:
        out.append(("SCR:collections_vs_finance", f"Collections net {t['net_collected']} vs Finance {rec['received_net']}"))
    if abs(t["billed_amount"] - earned_oracle) > TOL:
        out.append(("SCR:collections_billed", f"Collections billed {t['billed_amount']} vs completed bookings' totals {earned_oracle}"))
    due_oracle = _r(sum(bm.amount_due(d) for d in completed))
    if abs(t["uncollected_amount"] - due_oracle) > TOL:
        out.append(("SCR:collections_uncollected", f"Collections uncollected {t['uncollected_amount']} vs amount due on completed bookings {due_oracle}"))
    tips_oracle = _r(sum(float(d.get("tip_amount") or 0) for d in completed))
    if abs(t["tip_amount"] - tips_oracle) > TOL:
        out.append(("SCR:collections_tips", f"Collections tips {t['tip_amount']} vs {tips_oracle}"))
    md_oracle = _r(sum(float(d.get("manager_discount") or 0) for d in completed))
    if abs(t["manager_discount_amount"] - md_oracle) > TOL:
        out.append(("SCR:collections_discounts", f"Collections manager discount {t['manager_discount_amount']} vs {md_oracle}"))

    # 4. the manager's Take Cash (payroll cash) against the bookings
    actor = SimpleNamespace(id=s["admin"]["id"], role="admin", service_center_id=None)
    pos = await PayrollService(db).cash_position(s["cap"]["id"], actor)
    held_oracle = round(sum(max(0.0, bm.captain_cash_held(d) - min(bm.captain_cash_held(d), _r(d.get("captain_cash_returned")))) for d in completed
                            if not bm.captain_wallet_exempt(d)) * 100)
    if abs(pos["held_paise"] - held_oracle) > 1:
        out.append(("SCR:take_cash", f"Take Cash {pos['held_paise'] / 100} vs captain_cash_collected−returned {held_oracle / 100}"))
    for d in completed:
        if not bm.captain_wallet_exempt(d):
            held = PayrollService.booking_cash(d)["held_paise"] / 100
            if held > bm.amount_paid_of(d) + TOL:
                out.append(("SCR:take_cash_above_received", f"{d['booking_number']}: captain holds {held} but the booking received {bm.amount_paid_of(d)}"))

    # 5. Discounts Given report
    day_report = await discount_report_service.report_for_days(db, today, today, service_center_id=s["center_id"])
    report_total = _r(day_report["bookings"]["amount"])
    discount_oracle = _r(sum(float(d.get("manager_discount") or 0) for d in live))
    if abs(report_total - discount_oracle) > TOL:
        out.append(("SCR:discounts_report", f"Discounts Given report {report_total} vs discounts on the bookings {discount_oracle}"))

    # 6. booking view + WhatsApp text
    for d in live:
        view = bm.money_view(d)
        text = WhatsAppBotService._pay_text(d)
        if ("paid ✅" in text) != (view["payment_status"] == "paid" and view["total"] > 0):
            out.append(("SCR:bot_status", f"{d['booking_number']}: bot says '{text}' but the booking view says {view['payment_status']}"))
        if view["total"] > 0 and f"₹{view['total']:g}" not in text:
            out.append(("SCR:bot_total", f"{d['booking_number']}: bot says '{text}' but the bill is {view['total']}"))

    # 7. captain wallet = opening 500 + Σ posted per booking + Σ hand-overs
    wallet = await fb.hb.wallet(db, s["cap"]["id"])
    posted = sum(bm.captain_wallet_posted(d) for d in docs)
    receipts = sum(int(r.get("amount_paise") or 0) for r in await db.captain_cash_receipts.find({"captain_id": s["cap"]["id"], "status": "active"}).to_list(None)) / 100
    if abs(wallet - (500.0 + posted + receipts)) > TOL:
        out.append(("SCR:captain_wallet", f"Captain wallet {wallet} vs 500 + posted {posted} + hand-overs {receipts}"))
    return out


def _period(lo, hi):
    from app.services.kpi_service import resolve_period

    s_, e_, ps, pe = resolve_period(None, lo, hi)
    return s_, e_, ps, pe


async def run_scenario(db, seed: int, steps: int = 60) -> Ctx:
    await db.settings.delete_many({"key": "pricing_config"})
    s = await fb.rig(db)
    s["admin"] = await h.admin(db)
    ctx = Ctx(db, s, seed)
    population = [fn for fn, w in STEPS for _ in range(w)]
    names = {fn: fn.__name__ for fn, _ in STEPS}
    await st_create(ctx)
    for n in range(1, steps + 1):
        if len(ctx.log) >= 26:
            break
        fn = ctx.rng.choice(population)
        try:
            what = await fn(ctx)
        except Exception as exc:  # a business refusal is fine; anything else is a bug the test must show
            if not _app_error(exc):
                raise
            ctx.refused.append(f"{names[fn]}: {exc}")
            what = None
        if what is None:
            continue
        ctx.log.append(what)
        for code, detail in await audit(ctx):
            ctx.violations.append((n, what, code, detail))
    return ctx


def _fmt(ctx: Ctx) -> str:
    seen, lines = set(), []
    for n, what, code, detail in ctx.violations:
        if (code, detail) in seen:
            continue
        seen.add((code, detail))
        lines.append(f"  step {n} [{what}] {code}: {detail}")
    return f"seed {ctx.seed}: {len(ctx.violations)} violations, steps: {ctx.log}\n" + "\n".join(lines[:40])


def _seed_param(seed):
    reason = SEED_XFAIL.get(seed)
    return pytest.param(seed, marks=pytest.mark.xfail(strict=True, reason=reason)) if reason else seed


@pytest.mark.parametrize("seed", [_seed_param(x) for x in SEEDS])
async def test_every_screen_agrees_after_every_step(db, seed):
    ctx = await run_scenario(db, seed)
    assert len(ctx.log) >= 8, f"scenario barely did anything: {ctx.log} / refused {ctx.refused}"
    assert not ctx.violations, _fmt(ctx)


# ========================================================================================================================
# deterministic scenarios: the founder's incidents and the divergences of docs/MONEY_SINGLE_SOURCE.md §5.7
# ========================================================================================================================


async def _fresh(db):
    await db.settings.delete_many({"key": "pricing_config"})
    s = await fb.rig(db)
    s["admin"] = await h.admin(db)
    return Ctx(db, s, 0)


async def _complete_cash(ctx, n=1):
    """n completed cash jobs the captain took the money for."""
    out = []
    for i in range(n):
        b = await fb.book(ctx.db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][i % len(ctx.s["keys"])])
        ctx.ids.append(b["id"])
        await _complete(ctx.db, ctx.s, b["id"])
        d = await ctx.doc(b["id"])
        await PaymentService(ctx.db).captain_collect_cash(b["id"], ctx.s["cap"]["id"], bm.amount_due(d))
        out.append(b["id"])
    return out


def _codes(found):
    return sorted({c for c, _d in found})


async def test_the_audit_sees_planted_drift_so_a_green_run_means_something(db):
    """Negative control: corrupt the books by hand the way a missed writer would and the audit must name each break."""
    ctx = await _fresh(db)
    ids = await _complete_cash(ctx, 2)
    assert await audit(ctx) == []
    await db.bookings.update_one({"_id": ObjectId(ids[0])}, {"$inc": {"paid_cash": 9.0}})            # the ₹9 / ₹76 shape
    await db.bookings.update_one({"_id": ObjectId(ids[1])}, {"$inc": {"captain_cash_collected": 9.0}})  # the ₹1,809 shape
    codes = _codes(await audit(ctx))
    assert {"INV:D1", "INV:D4", "SCR:received", "SCR:above_bill", "SCR:take_cash_above_received"} <= set(codes), codes


async def test_incident_1809_vs_1800_take_cash_follows_an_on_site_discount(db):
    ctx = await _fresh(db)
    (bid,) = await _complete_cash(ctx, 1)
    bill = bm.total_of(await ctx.doc(bid))
    await BookingAdjustService(db).set_discount(bid, BookingDiscountRequest(amount=9, reason="Customer paid a little less"), await _admin(ctx))
    d = await ctx.doc(bid)
    assert d["captain_cash_collected"] == pytest.approx(bill - 9) and bm.amount_paid_of(d) == pytest.approx(bill - 9)
    assert await audit(ctx) == []


async def test_incident_76_three_washes_and_after_payment_discounts_leave_finance_equal_to_the_bookings(db):
    ctx = await _fresh(db)
    ids = await _complete_cash(ctx, 3)
    for bid, amount in zip(ids, (9, 20, 47)):
        await BookingAdjustService(db).set_discount(bid, BookingDiscountRequest(amount=amount, reason="Customer paid a little less"), await _admin(ctx))
    await fb.pay_online(db, (await _fresh_unpaid(ctx)), 67)  # a ₹67 prepayment for a later visit, still scheduled
    assert await audit(ctx) == []
    rec = await RevenueLedger(db).reconcile(*(lambda t: (min(t, ctx.s["when"]), max(t, ctx.s["when"])))(now_ist().date().isoformat()), ctx.s["center_id"])
    assert rec["unexplained"] == 0 and next(x for x in rec["lines"] if x["key"] == "above_bill")["amount"] == 0


async def _fresh_unpaid(ctx) -> str:
    b = await fb.book(ctx.db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][-1])
    ctx.ids.append(b["id"])
    return b["id"]


async def test_waiving_a_cancellation_fee_on_a_part_paid_carrier_keeps_received_by_method_equal(db):
    """D1 (§5.7) — fixed 12-21: `_lower_carriers` no longer carries its own copy of the surplus rule; the carrier's new price goes
    through `MoneyService.on_price_change`, the one rule every price cut uses. Money received above the new bill is WALLET CREDIT
    (W6, by design: the gateway money really came in, so paid_cash/paid_online still count it and the wallet row names the part that
    is no longer this booking's). The booking therefore reads received == amount_paid and by-method − received == that credit."""
    ctx = await _fresh(db)
    a = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    await fb.slot_in(db, [a["id"]], 30)
    await BookingService(db).cancel_booking(a["id"], fb.cancel(), ctx.s["cu"]["id"], "customer", None)
    charge = await db.customer_charges.find_one({"customer_id": ctx.s["cu"]["id"], "amount": {"$gt": 0}})
    assert charge, "a late unpaid cancel must leave a fee on account"
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][1])
    ctx.ids.append(b["id"])
    d = await ctx.doc(b["id"])
    assert float(d.get("wallet_due_carried") or 0) > 0, "the fee must ride on the next booking"
    # A carrier that has received more than the booking will cost once the fee is gone, with its debt not yet cleared
    # (a payment racing the waiver): written directly because the normal pay path clears the debt as soon as it is covered.
    await db.bookings.update_one({"_id": ObjectId(b["id"])}, {"$set": {
        "amount_paid": 400.0, "paid_online": 400.0, "paid_cash": 0.0, "payment_status": "partially_paid", "amount_due": 29.0,
        "wallet_due_cleared": False,
    }})
    await CustomerChargeService(db).adjust(str(charge["_id"]), 0, "waived", actor_id=ctx.s["admin"]["id"], actor_role="admin", actor_center_id=None)
    d = await ctx.doc(b["id"])
    cash, online = d.get("paid_cash") or 0, d.get("paid_online") or 0
    assert await db.customer_wallet_ledger.find_one({"booking_id": b["id"], "amount": {"$gt": 0}}) is None, "never the wallet (2026-12-21)"
    credited = round(float(d.get("refund_due_amount") or 0), 2)
    assert credited > 0, "the surplus above the new price must be named a refund due"
    assert round(cash + online - bm.amount_paid_of(d), 2) == pytest.approx(credited), (
        f"by-method {cash}+{online} vs received {bm.amount_paid_of(d)} vs wallet credit {credited}")
    assert round(float(d.get("amount_due") or 0), 2) == 0.0 and d.get("payment_status") == "paid"
    assert int(d.get("money_rev") or 0) >= 1, "the booking money was written through the guarded path"
    assert await audit(ctx) == []


async def test_a_logged_job_discount_is_written_through_the_guarded_money_path(db, cleanup):
    """D2 (§5.7): create_manager_logged_visit / _apply_logged_discount write amount_paid / amount_due / paid_* directly,
    with no `money_rev` bump — unguarded against a concurrent write and invisible to the optimistic guard."""
    from tests.test_manager_done_jobs import _log, _track
    from app.schemas.booking_schema import QuickBookingLine
    from tests.factories import get_hatchback_type_id, get_star_wash_service_id, make_manager, make_service_center

    center = await make_service_center(db, pincode="452066")
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    mgr = await make_manager(db, center)
    rig = {"hatchback": await get_hatchback_type_id(db), "star": await get_star_wash_service_id(db)}
    phone = "9666600777"
    _track(cleanup, phone)
    res = await BookingService(db).create_manager_logged_visit(
        _log(rig, phone, discount_amount=50, lines=[QuickBookingLine(vehicle_type=rig["hatchback"], quantity=1, service_ids=[rig["star"]])]),
        manager_id=mgr, manager_center_id=center,
    )
    d = await db.bookings.find_one({"_id": ObjectId(res["bookings"][0]["id"])})
    assert mi.check_booking(d) == [] and d["manager_discount"] == 50
    assert int(d.get("money_rev") or 0) >= 1, "the logged-job money was written without the optimistic `money_rev` guard"


async def test_the_three_amount_due_formulas_agree_on_legacy_and_modern_documents(db):
    """D8 (§5.7): `bm.amount_due` (Python), `PaymentService._DUE` (Mongo expression behind Collections / Finance) and the
    reconcile expression must give one answer for every shape of booking, legacy included."""
    docs = [
        {"total_amount": 500.0, "payment_status": "paid", "payment_method": "cash"},                                   # legacy paid, no amount_paid
        {"total_amount": 500.0, "payment_status": "pending", "payment_method": "cash"},                                # legacy unpaid
        {"total_amount": 500.0, "payment_status": "partially_paid", "amount_paid": 200.0, "wallet_applied": 50.0},     # modern part-paid + wallet
        {"total_amount": 500.0, "payment_status": "paid", "amount_paid": 450.0, "wallet_applied": 50.0},               # modern paid
        {"total_amount": 500.0, "payment_status": "refunded", "payment_method": "online"},                             # legacy money went back
        {"total_amount": 500.0, "payment_status": "refund_due", "amount_paid": 500.0},                                 # refund due
        {"total_amount": 500.0, "payment_status": "paid", "amount_paid": 500.0, "status": "cancelled"},                # cancelled
    ]
    tag = f"due-formula-{next(_N)}"
    for i, d in enumerate(docs):
        d.update({"booking_number": f"{tag}-{i}", "is_deleted": False, "status": d.get("status", "completed")})
    await db.bookings.insert_many([dict(d) for d in docs])
    rows = await db.bookings.aggregate([
        {"$match": {"booking_number": {"$regex": f"^{tag}"}}},
        {"$addFields": {"mongo_due": PaymentService._DUE}}, {"$sort": {"booking_number": 1}},
    ]).to_list(None)
    for d, row in zip(docs, rows):
        assert row["mongo_due"] == pytest.approx(bm.amount_due(d)), f"{d}: Mongo says {row['mongo_due']}, booking_money says {bm.amount_due(d)}"


async def test_whatsapp_cash_message_names_what_is_still_due_not_the_bill(db, cleanup, monkeypatch):
    """D4b (§5.7): the 'pay the captain ₹X in cash' text in the bot's cash branch sums `total_amount`, not `amount_due`."""
    from tests.test_fix_notify_bot import _RUN, _customer, _payload
    from tests.factories import make_service_center

    uid, phone = await _customer(db, cleanup)
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    await db.whatsapp_conversations.insert_one({"wa_id": f"91{phone}", "customer_id": uid, "state": None, "data": {}, "city_asked": True})
    res = await db.bookings.insert_one({
        "booking_number": f"BK-CASHAMT{_RUN}", "customer_id": uid, "customer_phone": phone, "service_center_id": center,
        "status": "pending", "payment_method": "online", "payment_status": "partially_paid", "total_amount": 1000.0,
        "wallet_applied": 150.0, "amount_paid": 250.0, "paid_cash": 0.0, "paid_online": 250.0,
        "scheduled_date": datetime.now(timezone.utc).replace(tzinfo=None), "scheduled_slot": "09:00-12:00", "is_deleted": False,
    })
    await WhatsAppBotService(db).handle_webhook(_payload(f"91{phone}", reply=f"pay:cash:{res.inserted_id}"))
    row = await db.whatsapp_outbox.find_one({"phone": phone, "message": {"$regex": "in cash after the wash"}})
    assert row, "the bot must answer the cash choice"
    assert "₹600" in row["message"] and "₹1000" not in row["message"], row["message"]


async def test_a_discount_never_eats_the_cash_tip(db):
    ctx = await _fresh(db)
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    ctx.ids.append(b["id"])
    await fb.pay_online(db, b["id"], 349.0)
    await _complete(db, ctx.s, b["id"])
    await BookingService(db).set_tip(b["id"], 20, ctx.s["mgr"]["id"], "manager", ctx.s["center_id"], tip_method="cash")
    assert await audit(ctx) == []
    await BookingAdjustService(db).set_discount(b["id"], BookingDiscountRequest(amount=35, reason="Customer paid a little less"), await _admin(ctx))
    d = await ctx.doc(b["id"])
    assert d["paid_cash"] >= 20, f"the ₹20 cash tip left paid_cash: {d['paid_cash']}"
    assert await audit(ctx) == []


async def test_a_discount_after_the_cash_was_handed_in_lowers_the_hand_in_and_names_nothing(db):
    """12-21 (founder): a discount is never received by anyone, so cash already handed in follows the discounted price — collected, handed-in and
    the receipt all come down; there is nothing left to name and the Earned → Received bridge has no 'after hand-in' remainder."""
    ctx = await _fresh(db)
    (bid,) = await _complete_cash(ctx, 1)
    held = PayrollService.booking_cash(await ctx.doc(bid))["held_paise"]
    actor = SimpleNamespace(id=ctx.s["admin"]["id"], role="admin", service_center_id=None)
    await PayrollService(db).receive_cash(ctx.s["cap"]["id"], held, bid, "handed over", f"agree-{next(_N):06d}", actor)
    await BookingAdjustService(db).set_discount(bid, BookingDiscountRequest(amount=9, reason="Customer paid a little less"), await _admin(ctx))
    assert await audit(ctx) == []
    d = await ctx.doc(bid)
    assert d["paid_cash"] == d["captain_cash_collected"] == d["captain_cash_returned"] == pytest.approx(held / 100 - 9)
    today = now_ist().date().isoformat()
    rec = await RevenueLedger(db).reconcile(min(today, ctx.s["when"]), max(today, ctx.s["when"]), ctx.s["center_id"])
    named = next(x for x in rec["memo_lines"] if x["key"] == "discount_after_hand_in")
    assert named["label"] == "Discount Given After Cash Was Handed In" and named["amount"] == 0 and named["count"] == 0
    assert rec["unexplained"] == 0


async def test_a_discount_share_never_reaches_the_wallet_when_a_service_is_removed_later(db):
    ctx = await _fresh(db)
    b = await fb.book(db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    bid = b["id"]
    ctx.ids.append(bid)
    await fb.pay_online(db, bid, 349.0)
    await BookingAdjustService(db).set_discount(bid, BookingDiscountRequest(amount=19, reason="Customer paid a little less"), await _admin(ctx))
    other = await _other_service(ctx)
    d = await ctx.doc(bid)
    admin = {"id": ctx.s["admin"]["id"], "role": "admin"}
    await BookingAdminEditService(db).edit(bid, AdminBookingEditRequest(service_ids=[*d["service_ids"], other], reason="Customer asked for one more"), admin)
    await BookingAdjustService(db).set_discount(bid, BookingDiscountRequest(amount=26, reason="Customer paid a little less"), await _admin(ctx))
    d = await ctx.doc(bid)
    await BookingAdminEditService(db).edit(bid, AdminBookingEditRequest(service_ids=[d["service_ids"][0]], reason="Customer dropped a service"), admin)
    credits = await db.customer_wallet_ledger.find({"booking_id": bid, "amount": {"$gt": 0}}).to_list(None)
    assert credits == [], f"a discount credited the wallet: {[(r['kind'], r['amount']) for r in credits]}"
