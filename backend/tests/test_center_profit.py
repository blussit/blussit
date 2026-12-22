"""Center profit (12-22, docs/audits/2026-12-22-kpi-audit.md §3): the per-center bridge
Earned + Plan Wash Revenue − Captain Pay − Franchise Share − Center Costs − Refunds = Profit, from the SAME builders every other
screen reads. Runs in a window years before any other test data (2018-05-14) and is narrowed to this file's own centers, so exact
rupees can be asserted — including that Σ rows == totals and that the figures agree with KPI / Finance / the reconciliation.
"""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services import center_profit as cp
from app.services import finance_picture as fp
from app.services.kpi_service import KpiService, resolve_period
from app.services.revenue_ledger import RevenueLedger
from app.utils.timezone import IST
from tests.factories import make_captain, make_service_center
from tests.test_fix_core_helpers import manager as make_manager_auth
from tests.test_kpi_definitions import FULL, _b as _kpi_b
from tests.test_supervisor_rbac import _admin, _supervisor
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio

D1, D2 = "2018-05-14", "2018-05-15"
BASE = "/api/v1/analytics"


def _b(center, number, customer, **kw) -> dict:
    """A booking scheduled / completed on this file's day (2018-05-14), not the KPI file's."""
    kw.setdefault("sched", D1)
    return _kpi_b(center, number, customer, **kw)


def _entry(center, title, paise, **extra) -> dict:
    doc = {
        "title": title, "type": "debit", "amount_paise": paise, "entry_date": D1, "category": "Rent", "description": "", "done_by": "Sam",
        "reference": None, "service_center_id": center, "created_by": "t", "is_deleted": False, "deleted_by": None, "deleted_at": None,
        "delete_reason": None, "created_at": datetime.now(timezone.utc),
    }
    doc.update(extra)
    return doc


def _pay(center, captain, kind, paise, **extra) -> dict:
    return {"key": f"cpt:{ObjectId()}", "captain_id": captain, "service_center_id": center, "kind": kind, "amount_paise": paise,
            "event_day": D1, "entry_date": D1, "is_deleted": False, **extra}


@pytest.fixture(autouse=True)
def _fresh():
    cp.clear_cache()
    fp.clear_cache()
    yield
    cp.clear_cache()
    fp.clear_cache()


@pytest.fixture
async def world(db, cleanup):
    """Center A: a legacy-wallet captain's cash wash (tip + franchise share), a payroll-captain wash, a plan wash with plan-wash pay,
    a completed-but-unpaid wash, a society wash (payroll bonus + wallet credit), a manual cost, a head-office cost, a locked payout,
    a manual refund and a payback. Center B: one online wash and a captain's commission."""
    a, b = await make_service_center(db), await make_service_center(db)
    for cid, city in ((a, f"ProfCityA{a[-5:]}"), (b, f"ProfCityB{b[-5:]}")):
        await db.service_centers.update_one({"_id": ObjectId(cid)}, {"$set": {"location.city": city}})
        cleanup.append(("service_centers", {"_id": ObjectId(cid)}))
    cap_wallet = await make_captain(db, a)  # a wallet ("legacy") captain of center A
    cleanup.append(("users", {"_id": ObjectId(cap_wallet)}))
    cleanup.append(("captain_wallets", {"captain_id": cap_wallet}))
    cap_pay, cap_b = str(ObjectId()), str(ObjectId())

    docs = [
        # legacy wallet captain: his captain_earning is a cost; the tip is inside the total; ₹90 partner share on it
        _b(a, "PF-A1", "c1", total=1000.0, tip_amount=50.0, captain_id=cap_wallet, captain_earning=80.0, franchise_posted_paise=9000),
        # payroll captain: what the commission sync POSTED is the cost; his computed captain_earning is never paid
        _b(a, "PF-A2", "c2", total=900.0, manager_discount=100.0, captain_pay_mode="payroll", commission_captain_id=cap_pay,
           commission_posted_paise=40000, captain_earning=45.0),
        # a plan wash: bills ₹0, recognised ₹250 of the pass, plan-wash pay ₹60 on the payroll ledger
        _b(a, "PF-A3", "c3", total=0.0, subscription_id="sub-pf", plan_wash_value_paise=25000, captain_pay_mode="payroll",
           commission_captain_id=cap_pay, commission_posted_paise=6000),
        # completed, nothing received: dues
        _b(a, "PF-A4", "c4", total=600.0, paid=False, captain_pay_mode="payroll", commission_captain_id=cap_pay),
        _b(b, "PF-B1", "c5", total=2000.0, method="online", captain_pay_mode="payroll", commission_captain_id=cap_b, commission_posted_paise=100000),
        # cancelled: never earned
        _b(a, "PF-A5", "c6", status="cancelled", total=700.0, paid=False),
    ]
    res = await db.bookings.insert_many(docs)
    cleanup.append(("bookings", {"_id": {"$in": res.inserted_ids}}))

    await db.payroll_ledger.insert_many([
        _pay(a, cap_pay, "commission", 40000), _pay(a, cap_pay, "commission", 6000, adjustment_kind="plan_wash"),
        _pay(a, cap_pay, "bonus", 2000, adjustment_kind="society_wash"),  # society wash pay (payroll captain)
        _pay(a, cap_pay, "payout", -30000),  # a payment of accrued pay: NOT an accrual
        _pay(b, cap_b, "commission", 100000),
        _pay(a, cap_pay, "commission", 99999, event_day="2018-06-01", entry_date="2018-06-01"),  # another period
    ])
    cleanup.append(("payroll_ledger", {"captain_id": {"$in": [cap_pay, cap_b]}}))
    await db.wallet_transactions.insert_one({"captain_id": cap_wallet, "type": "credit", "amount": 30.0, "key": f"cp:soc:{ObjectId()}",
                                             "created_at": datetime(2018, 5, 14, 11, tzinfo=IST), "balance_after": 30.0})
    cleanup.append(("wallet_transactions", {"captain_id": cap_wallet}))

    manual_a = _entry(a, "Garage rent", 70000)
    manual_ho = _entry("head_office", "Software", 30000)
    other_period = _entry(a, "Old rent", 55555, entry_date="2018-06-01")
    locked = _entry(a, "Payout", 500000, source="payroll_payout", source_id=f"pp{ObjectId()}", locked=True)
    refund_entry = _entry(a, "Refund", 10000, source="customer_refund", source_id=f"cr{ObjectId()}", locked=True)
    credit = _entry(a, "Product sale", 90000, type="credit")
    await db.finance_entries.insert_many([manual_a, manual_ho, other_period, locked, refund_entry, credit])
    cleanup.append(("finance_entries", {"service_center_id": {"$in": [a, "head_office"]}, "created_by": "t"}))
    await db.customer_paybacks.insert_one({"service_center_id": a, "amount": 150.0, "wallet_amount": 0.0, "goodwill_amount": 0.0, "method": "cash",
                                           "created_at": datetime(2018, 5, 14, 8, tzinfo=IST), "customer_id": "c1", "booking_id": "x", "key": f"pb:{ObjectId()}"})
    cleanup.append(("customer_paybacks", {"service_center_id": a}))
    return {"a": a, "b": b, "cap_wallet": cap_wallet}


def _row(report, center):
    return next(r for r in report["rows"] if r["center_id"] == center)


# ------------------------------------------------------------------ the numbers


async def test_rows_and_totals_tie_exactly_and_the_bridge_sums_to_profit(db, world):
    a, b = world["a"], world["b"]
    rep = await cp.center_profit(db, D1, D1, [a, b])
    ra, rb = _row(rep, a), _row(rep, b)
    # center A: earned 1000 + 900 + 0 + 600; plan wash 250; pay 400 + 60 + 20 (payroll) + 80 (wallet captain) + 30 (society wallet);
    # franchise 90; manual cost 700; refunds ON EARNED = 0 (the payback 150 + manual refund 100 are cash refunds of money that was
    # never inside earned: `refunds_cash`, outside profit — 12-22 review fix)
    assert (ra["washes"], ra["earned"], ra["plan_wash_revenue"]) == (4, 2500.0, 250.0)
    assert ra["captain_pay"] == 590.0 and ra["franchise_share"] == 90.0 and ra["center_costs"] == 700.0 and ra["refunds"] == 0.0
    assert ra["refunds_cash"] == 250.0
    assert ra["profit"] == 1370.0 and ra["margin_pct"] == round(1370 / 2750 * 100, 1)
    assert ra["dues"] == 600.0 and ra["received"] == 1900.0 - 250.0  # PAID of A1 + A2, minus what was given back
    assert (rb["washes"], rb["earned"], rb["captain_pay"], rb["profit"], rb["received"]) == (1, 2000.0, 1000.0, 1000.0, 2000.0)
    # nothing is lost or invented between the rows, the totals and the bridge
    for k in ("washes", "earned", "plan_wash_revenue", "captain_pay", "franchise_share", "center_costs", "refunds", "profit", "received", "dues"):
        assert round(ra[k] + rb[k], 2) == rep["totals"][k], k
    br = rep["bridge"]
    assert round(br["earned"] + br["plan_wash_revenue"] - br["captain_pay"] - br["franchise_share"] - br["center_costs"] - br["refunds"], 2) == br["profit"]
    assert br == {k: rep["totals"][k] for k in br} and rep["basis"] == "accrual_completed_day"


async def test_the_figures_equal_what_kpi_finance_and_the_reconciliation_show(db, world):
    a = world["a"]
    s, e, _ps, _pe = resolve_period(None, D1, D1)
    row = _row(await cp.center_profit(db, D1, D1, [a]), a)
    assert row["earned"] == (await KpiService(db)._window_totals(s, e, {"service_center_id": a}))["revenue"] == (await RevenueLedger(db).reconcile(D1, D1, a))["earned"]
    # captain pay: the payroll part IS finance_picture.captain_pay accrued; the wallet captain's earning and society credit sit beside it
    assert row["captain_pay"] == round((await fp.captain_pay(db, D1, D1, a))["accrued"] + 80.0 + 30.0, 2)
    assert row["dues"] == (await fp.dues(db, a))["amount"]
    assert row["received"] == (await fp.received(db, D1, D1, a))["bookings"]


async def test_costs_that_are_settlements_or_other_income_are_not_center_costs(db, world):
    a = world["a"]
    rep = await cp.center_profit(db, D1, D1, [a])
    # manual ₹700 only: not the locked ₹5,000 payroll payout, not the 'customer refund' record (counted in refunds), not the ₹900 credit,
    # not another period's entry
    assert _row(rep, a)["center_costs"] == 700.0
    rows = await cp.drill(db, "center_costs", D1, D1, [a])
    assert [r["amount"] for r in rows] == [700.0] and rows[0]["note"] == "Garage rent"


async def test_head_office_costs_are_never_split_and_only_a_caller_covering_every_center_sees_them(db, world):
    a = world["a"]
    allc = await cp.center_profit(db, D1, D1, None)
    assert allc["unallocated"]["center_costs"] >= 300.0  # this file's head-office ₹300 (other data is far away in time)
    assert _row(allc, a)["center_costs"] == 700.0  # unchanged by the head-office entry
    assert allc["unallocated"]["profit_after_unallocated"] == round(allc["totals"]["profit"] - allc["unallocated"]["center_costs"], 2)
    assert (await cp.center_profit(db, D1, D1, [a]))["unallocated"] is None


async def test_a_wash_belongs_to_the_ist_day_it_was_completed(db, cleanup):
    c = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(c)}))
    late = _b(c, "PF-L1", "c1", total=111.0, closed_at=datetime(2018, 5, 14, 23, 30, tzinfo=IST), completed_at=datetime(2018, 5, 14, 23, 30, tzinfo=IST))
    early = _b(c, "PF-L2", "c2", total=222.0, closed_at=datetime(2018, 5, 15, 0, 30, tzinfo=IST), completed_at=datetime(2018, 5, 15, 0, 30, tzinfo=IST))
    res = await db.bookings.insert_many([late, early])
    cleanup.append(("bookings", {"_id": {"$in": res.inserted_ids}}))
    assert _row(await cp.center_profit(db, D1, D1, [c]), c)["earned"] == 111.0
    cp.clear_cache()
    assert _row(await cp.center_profit(db, D2, D2, [c]), c)["earned"] == 222.0
    cp.clear_cache()
    assert _row(await cp.center_profit(db, D1, D2, [c]), c)["earned"] == 333.0


async def test_the_report_is_repeatable_and_read_only(db, world):
    a = world["a"]
    before = await db.bookings.count_documents({}), await db.finance_entries.count_documents({}), await db.payroll_ledger.count_documents({})
    one = await cp.center_profit(db, D1, D1, [a])
    cp.clear_cache()
    two = await cp.center_profit(db, D1, D1, [a])
    assert one == two
    assert before == (await db.bookings.count_documents({}), await db.finance_entries.count_documents({}), await db.payroll_ledger.count_documents({}))


async def test_each_line_can_be_drilled_to_the_records_behind_it(db, world):
    a = world["a"]
    row = _row(await cp.center_profit(db, D1, D1, [a]), a)
    earned = await cp.drill(db, "earned", D1, D1, [a])
    assert round(sum(r["amount"] for r in earned), 2) == row["earned"] and {r["number"] for r in earned} == {"PF-A1", "PF-A2", "PF-A4"}
    plan = await cp.drill(db, "plan_wash_revenue", D1, D1, [a])
    assert [(r["number"], r["amount"]) for r in plan] == [("PF-A3", 250.0)]
    pay = await cp.drill(db, "captain_pay", D1, D1, [a])
    assert round(sum(r["amount"] for r in pay), 2) == row["captain_pay"] - 30.0  # the society wallet credit has no ledger row to list
    fr = await cp.drill(db, "franchise_share", D1, D1, [a])
    assert [(r["number"], r["amount"]) for r in fr] == [("PF-A1", 90.0)]
    assert await cp.drill(db, "refunds", D1, D1, [a]) == [] and row["refunds"] == 0.0
    cash = await cp.drill(db, "refunds_cash", D1, D1, [a])
    assert round(sum(r["amount"] for r in cash), 2) == row["refunds_cash"] == 250.0 and {r["kind"] for r in cash} == {"payback", "manual_refund"}
    assert await cp.drill(db, "profit", D1, D1, [a]) == []  # not a bridge line


# ------------------------------------------------------------------ who may read it


async def test_admin_and_scoped_supervisor_and_manager(db, cleanup, world):
    a, b = world["a"], world["b"]
    admin, ha = await _admin(db)
    _uid, hs = await _supervisor(db, cleanup, FULL, center_scope=[a])
    mgr = await make_manager_auth(db, a)
    q = f"start={D1}&end={D1}"
    async with _client() as c:
        # admin: any center, with the unallocated block
        r = (await c.get(f"{BASE}/center-profit?{q}&center_id={b}", headers=ha)).json()["data"]
        assert [x["center_id"] for x in r["rows"]] == [b] and r["unallocated"] is None
        # a supervisor limited to A: no center named = MY centers, never the company, no unallocated costs
        mine = (await c.get(f"{BASE}/center-profit?{q}", headers=hs)).json()["data"]
        assert [x["center_id"] for x in mine["rows"]] == [a] and mine["unallocated"] is None
        assert mine["totals"]["earned"] == 2500.0 and mine["bridge"]["profit"] == _row(mine, a)["profit"]
        # a foreign center is a 404 — it must not even confirm the center exists — for the report and for every drill
        assert (await c.get(f"{BASE}/center-profit?{q}&center_id={b}", headers=hs)).status_code == 404
        assert (await c.get(f"{BASE}/center-profit/lines/earned?{q}&center_id={b}", headers=hs)).status_code == 404
        own = (await c.get(f"{BASE}/center-profit/lines/refunds_cash?{q}", headers=hs)).json()["data"]
        assert own["line"] == "refunds_cash" and round(sum(x["amount"] for x in own["rows"]), 2) == 250.0
        # a manager never sees profit
        assert (await c.get(f"{BASE}/center-profit?{q}", headers=mgr["h"])).status_code == 403
        assert (await c.get(f"{BASE}/center-profit/lines/earned?{q}", headers=mgr["h"])).status_code == 403
        # an unknown line / period is a clean refusal, and the route needs a login
        assert (await c.get(f"{BASE}/center-profit/lines/profit?{q}", headers=ha)).status_code == 422
        assert (await c.get(f"{BASE}/center-profit?period=weekly", headers=ha)).status_code == 400
        assert (await c.get(f"{BASE}/center-profit?{q}")).status_code in (401, 403)


async def test_a_supervisor_without_the_reports_section_is_refused(db, cleanup, world):
    _uid, h = await _supervisor(db, cleanup, {"finance": {"view": True, "edit": False}}, center_scope=[world["a"]])
    async with _client() as c:
        assert (await c.get(f"{BASE}/center-profit?start={D1}&end={D1}", headers=h)).status_code == 403


async def test_a_city_selector_narrows_to_that_citys_centers(db, cleanup, world):
    a, b = world["a"], world["b"]
    doc = await db.service_centers.find_one({"_id": ObjectId(b)}, {"location": 1})
    admin, ha = await _admin(db)
    async with _client() as c:
        r = (await c.get(f"{BASE}/center-profit?start={D1}&end={D1}&city={doc['location']['city']}", headers=ha)).json()["data"]
    assert [x["center_id"] for x in r["rows"]] == [b] and r["totals"]["earned"] == 2000.0 and a not in [x["center_id"] for x in r["rows"]]
