"""Tax-ready money (12-22): the exact split, the admin-owned settings and their append-only history, the immutable snapshot, and the
monthly tax report that must TIE to Finance. Everything runs in July/August 2018 (no other suite books there) and is narrowed to
this file's own centers or windows, so exact figures can be asserted."""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services import finance_picture, report_buckets, tax_money, tax_report
from app.services.payroll_hooks import after_booking_money_change
from app.services.shop_invoice_service import build_invoice_data
from app.utils.timezone import IST
from tests.factories import make_service_center
from tests.test_fix_core_helpers import manager as make_manager_auth
from tests.test_kpi_definitions import _b
from tests.test_supervisor_rbac import _admin, _supervisor
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio

M = "2018-07"
LO, HI = "2018-07-01", "2018-07-31"
BASE = "/api/v1/admin/finance"
FULL = {"finance": {"view": True, "edit": True}}
GSTIN = "23ABCDE1234F1Z5"


@pytest.fixture
async def clean_tax(db):
    """Tax settings are global: start every test without them and leave none behind."""
    async def wipe():
        await db.settings.delete_many({"key": tax_money.SETTINGS_KEY})
        await db.settings_history.delete_many({"key": tax_money.SETTINGS_KEY})
    await wipe()
    yield
    await wipe()


async def _save(db, **kw):
    base = {"gstin": GSTIN, "legal_name": "Blussit", "default_service_rate_percent": 18.0, "sac": "998714", "effective_from": "2018-07-10"}
    base.update(kw)
    return await tax_money.save_settings(db, base, "tester")


# ------------------------------------------------------------------------------------------------------------- the split


def test_split_is_exact_on_awkward_amounts_and_never_loses_a_paisa():
    for rate in (0, 5, 12, 18, 28, 12.35, 0.1):
        for amount in list(range(0, 3001)) + [99999, 123457, 1_000_000_01, 7_77_77_77]:
            taxable, tax = tax_money.split_inclusive(amount, rate)
            assert taxable + tax == amount and taxable >= 0 and tax >= 0
            if rate == 0:
                assert (taxable, tax) == (amount, 0)
    assert tax_money.split_inclusive(11800, 18) == (10000, 1800)
    assert tax_money.split_inclusive(10000, 18) == (8475, 1525)  # 8474.576… rounds half-up once, tax is the remainder
    assert tax_money.split_inclusive(0, 18) == (0, 0)
    assert tax_money.split_halves(1525) == (762, 763)  # an odd paisa goes to SGST; halves add back to the tax


def test_rate_zero_means_tax_zero_and_taxable_equals_amount():
    assert tax_money.split_inclusive(123456, 0) == (123456, 0)
    snap = tax_money.snapshot_for(tax_money.normalise({}), "2026-12-22")
    assert snap["rate_percent"] == 0 and snap["registered"] is False and snap["sac"] == "998714"


# ------------------------------------------------------------------------------------------------------------- settings


async def test_settings_validate_and_keep_an_append_only_history(db, clean_tax):
    from app.core.exceptions import BadRequestException

    for bad in ({"gstin": "NOPE"}, {"gstin": GSTIN, "state_code": "27"}, {"default_service_rate_percent": 18},  # rate without a GSTIN
                {"gstin": GSTIN, "default_service_rate_percent": 40}, {"gstin": GSTIN, "sac": "ab"}, {"gstin": GSTIN, "effective_from": "10-07-2018"}):
        with pytest.raises(BadRequestException):
            await tax_money.save_settings(db, bad, "tester")
    before = await db.settings.count_documents({"key": tax_money.SETTINGS_KEY})
    assert before == 0 and (await tax_money.get_settings(db))["default_service_rate_percent"] == 0.0  # reading never writes

    await _save(db)  # v1: 18% from 2018-07-10
    await _save(db, default_service_rate_percent=5.0, effective_from="2018-07-25")  # v2
    s = await tax_money.get_settings(db)
    assert len(s["history"]) == 1 and s["history"][0]["default_service_rate_percent"] == 18.0
    day = lambda d: tax_money.snapshot_for(s, d)  # noqa: E731
    assert (day("2018-07-05")["rate_percent"], day("2018-07-05")["registered"]) == (0.0, False)  # before it began: not registered
    assert day("2018-07-20")["rate_percent"] == 18.0 and day("2018-07-31")["rate_percent"] == 5.0
    assert tax_money.view(s)["versions"] == 2 and await db.settings_history.count_documents({"key": tax_money.SETTINGS_KEY}) >= 2


# ------------------------------------------------------------------------------------------------------------- the stamp


async def test_a_completed_booking_is_stamped_once_and_the_stamp_never_moves(db, cleanup, clean_tax):
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    await _save(db)
    doc = _b(center, "TX-S1", "tx-c1", sched="2018-07-20", total=1180.0)
    cleanup.append(("bookings", {"booking_number": "TX-S1"}))
    oid = (await db.bookings.insert_one(doc)).inserted_id
    await after_booking_money_change(db, oid)
    first = (await db.bookings.find_one({"_id": oid}))["tax_snapshot"]
    assert first["rate_percent"] == 18.0 and first["as_of"] == "2018-07-20" and first["gstin"] == GSTIN
    await _save(db, default_service_rate_percent=5.0, effective_from="2018-07-25")  # a later change…
    await after_booking_money_change(db, oid)
    assert (await db.bookings.find_one({"_id": oid}))["tax_snapshot"] == first  # …never rewrites the stamp


async def test_old_history_without_a_stamp_uses_the_rate_in_force_on_its_completion_day(db, cleanup, clean_tax):
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    await _save(db)
    await _save(db, default_service_rate_percent=5.0, effective_from="2018-07-25")
    docs = [_b(center, "TX-H1", "c", sched="2018-07-05", total=1000.0), _b(center, "TX-H2", "c", sched="2018-07-20", total=1180.0),
            _b(center, "TX-H3", "c", sched="2018-07-28", total=1050.0)]
    cleanup.append(("bookings", {"service_center_id": center}))
    await db.bookings.insert_many(docs)
    rep = await tax_report.tax_report(db, M, center_ids=[center])
    by_rate = {r["rate_percent"]: r for r in rep["rows"] if r["head"] == "services"}
    assert by_rate[0.0]["gross_paise"] == 100000 and by_rate[0.0]["tax_paise"] == 0  # before registration
    assert by_rate[18.0]["gross_paise"] == 118000 and by_rate[18.0]["taxable_paise"] == 100000 and by_rate[18.0]["tax_paise"] == 18000
    assert by_rate[5.0]["gross_paise"] == 105000 and by_rate[5.0]["taxable_paise"] == 100000 and by_rate[5.0]["tax_paise"] == 5000


async def test_a_discount_or_refund_after_completion_is_a_note_in_the_month_it_happened_never_a_change_to_the_filed_month(db, cleanup, clean_tax):
    """12-22 review fix: the month's report is Σ billed AT SUPPLY (frozen in the stamp) + the notes issued IN that month. A discount or a
    refund after completion lands in ITS month; a month already filed never changes."""
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    await _save(db)
    oid = (await db.bookings.insert_one(_b(center, "TX-D1", "c", sched="2018-07-20", total=1180.0))).inserted_id
    cleanup.append(("bookings", {"service_center_id": center}))
    cleanup.append(("booking_adjustments", {"center_id": center}))
    await after_booking_money_change(db, oid)
    stamp = (await db.bookings.find_one({"_id": oid}))["tax_snapshot"]
    assert stamp["billed_paise"] == 118000 and stamp["billed_at"] is not None  # the bill at supply is frozen with the stamp
    filed = (await tax_report.tax_report(db, M, center_ids=[center]))
    assert (filed["totals"]["taxable_paise"], filed["totals"]["tax_paise"]) == (100000, 18000)
    this_month = datetime.now(IST).strftime("%Y-%m")
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    # 1. a ₹118 discount LATER, with its ledger event: it is a credit note of the month it was given — July 2018 does not move
    await db.bookings.update_one({"_id": oid}, {"$set": {"total_amount": 1062.0, "amount_paid": 1062.0, "paid_cash": 1062.0, "updated_at": now}})
    await db.booking_adjustments.insert_one({
        "ledger_event": True, "booking_id": str(oid), "kind": "discount", "amount_paise": -11800, "ts": now,
        "ist_day": datetime.now(IST).strftime("%Y-%m-%d"), "center_id": center, "seq": 99, "detail": {"part": "manager"},
    })
    again = await tax_report.tax_report(db, M, center_ids=[center])
    assert (again["totals"]["taxable_paise"], again["totals"]["tax_paise"]) == (100000, 18000), "the filed month must not change"
    assert (await db.bookings.find_one({"_id": oid}))["tax_snapshot"] == stamp
    cur = await tax_report.tax_report(db, this_month, center_ids=[center])
    assert (cur["totals"]["taxable_paise"], cur["totals"]["tax_paise"], cur["totals"]["credit_paise"]) == (-10000, -1800, 11800)
    assert not cur["estimated"], "an event explains the change: nothing is estimated"
    assert any(x["label"].startswith("Notes Issued In Month") and x["amount_paise"] == -11800 for x in cur["extras"])
    # the tie-out still proves today's bookings: billed now + tips == Earned (the later change is named, not hidden)
    assert next(t for t in again["ties"] if t["key"] == "services")["ties"]
    assert any(x["label"].startswith("Later Changes") and x["amount_paise"] == -11800 for x in again["extras"])

    # 2. a full refund is a credit note of the day it was refunded
    await db.bookings.update_one({"_id": oid}, {"$set": {"payment_status": "refunded", "refunded_amount": 1062.0, "refunded_at": now, "updated_at": now}})
    refunded = await tax_report.tax_report(db, this_month, center_ids=[center])
    assert refunded["totals"]["credit_paise"] == 11800 + 106200  # the discount note + the refund note
    assert (await tax_report.tax_report(db, M, center_ids=[center]))["totals"]["credit_paise"] == 0


async def test_a_change_with_no_ledger_event_is_an_estimated_note_dated_by_the_last_update(db, cleanup, clean_tax):
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    await _save(db)
    oid = (await db.bookings.insert_one(_b(center, "TX-D2", "c", sched="2018-07-20", total=1180.0))).inserted_id
    cleanup.append(("bookings", {"service_center_id": center}))
    await after_booking_money_change(db, oid)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.bookings.update_one({"_id": oid}, {"$set": {"total_amount": 1062.0, "updated_at": now}})  # Money History was off: no event
    cur = await tax_report.tax_report(db, datetime.now(IST).strftime("%Y-%m"), center_ids=[center])
    assert cur["estimated"] and cur["totals"]["credit_paise"] == 11800 and cur["totals"]["estimated_paise"] == -11800
    assert (await tax_report.tax_report(db, M, center_ids=[center]))["totals"]["taxable_paise"] == 100000


async def test_an_unstamped_history_booking_is_reported_at_its_current_bill_and_flagged_estimated(db, cleanup, clean_tax):
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    await _save(db)
    cleanup.append(("bookings", {"service_center_id": center}))
    await db.bookings.insert_one(_b(center, "TX-D3", "c", sched="2018-07-21", total=1180.0))  # never passed through the hook: no stamp
    rep = await tax_report.tax_report(db, M, center_ids=[center])
    assert rep["estimated"] and rep["totals"]["taxable_paise"] == 100000 and rep["totals"]["estimated_paise"] == 118000


async def test_a_rate_change_never_moves_a_stamped_month(db, cleanup, clean_tax):
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    await _save(db, effective_from="2018-07-01")
    oid = (await db.bookings.insert_one(_b(center, "TX-D4", "c", sched="2018-07-20", total=1180.0))).inserted_id
    cleanup.append(("bookings", {"service_center_id": center}))
    await after_booking_money_change(db, oid)
    before = (await tax_report.tax_report(db, M, center_ids=[center]))["totals"]
    await _save(db, effective_from="2018-08-01", default_service_rate_percent=12.0)
    after = (await tax_report.tax_report(db, M, center_ids=[center]))["totals"]
    assert (before["taxable_paise"], before["tax_paise"]) == (after["taxable_paise"], after["tax_paise"]) == (100000, 18000)


async def test_tips_and_plan_washes_are_outside_the_taxable_value(db, cleanup, clean_tax):
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    await _save(db)
    cleanup.append(("bookings", {"service_center_id": center}))
    await db.bookings.insert_many([
        _b(center, "TX-T1", "c", sched="2018-07-20", total=1230.0, tip_amount=50.0),  # tip is inside the total, not taxable
        _b(center, "TX-T2", "c", sched="2018-07-21", total=0.0, subscription_id="plan-x"),  # a plan wash bills ₹0: taxed at the plan sale
    ])
    rep = await tax_report.tax_report(db, M, center_ids=[center])
    t = rep["totals"]
    assert t["gross_paise"] == 118000 and t["taxable_paise"] == 100000 and t["tax_paise"] == 18000
    assert {e["label"]: e["amount_paise"] for e in rep["extras"]}["Tips (Outside The Taxable Value)"] == 5000
    assert rep["ties"][0]["ties"], rep["ties"][0]  # services billed + tips == Earned (bookings)


async def test_place_of_supply_is_igst_when_the_center_is_in_another_state(db, cleanup, clean_tax):
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    await db.service_centers.update_one({"_id": ObjectId(center)}, {"$set": {"location.state": "Maharashtra"}})  # code 27; company is 23
    await _save(db)
    cleanup.append(("bookings", {"service_center_id": center}))
    await db.bookings.insert_one(_b(center, "TX-I1", "c", sched="2018-07-20", total=1180.0))
    r = next(x for x in (await tax_report.tax_report(db, M, center_ids=[center]))["rows"] if x["head"] == "services")
    assert r["place"] == "inter" and (r["igst_paise"], r["cgst_paise"], r["sgst_paise"]) == (18000, 0, 0)


# ------------------------------------------------------------------------------------------------------------- plan sales


async def test_a_plan_sale_is_taxed_once_in_the_month_it_was_paid_and_the_wash_is_not_taxed_again(db, cleanup, clean_tax):
    await _save(db, effective_from="2018-07-01")
    paid = datetime(2018, 8, 1, 10, tzinfo=IST)
    order = {"purpose": "subscription", "kind": "link", "status": "paid", "amount_paise": 118000, "refunded_amount_paise": 0,
             "created_at": datetime(2018, 7, 30, 10, tzinfo=IST), "paid_at": paid, "service_center_id": None, "test_tag": "tx-plan"}
    cleanup.append(("payment_orders", {"test_tag": "tx-plan"}))
    await db.payment_orders.insert_one(order)
    july = await tax_report.tax_report(db, "2018-07")
    aug = await tax_report.tax_report(db, "2018-08")
    assert not [r for r in july["rows"] if r["head"] == "plans"]  # minted 30 Jul, paid 1 Aug → August
    plans = [r for r in aug["rows"] if r["head"] == "plans"]
    assert len(plans) == 1 and plans[0]["taxable_paise"] == 100000 and plans[0]["tax_paise"] == 18000 and plans[0]["count"] == 1
    assert next(t for t in aug["ties"] if t["key"] == "plans")["ties"]  # = plan_money.kept for August
    # a Razorpay refund is a credit note of the month it was REFUNDED (here September) — August, already filed, does not move
    await db.payment_orders.update_one({"test_tag": "tx-plan"}, {"$set": {"refunded_amount_paise": 59000, "refunded_at": datetime(2018, 9, 10, 12, tzinfo=IST)}})
    august = [r for r in (await tax_report.tax_report(db, "2018-08"))["rows"] if r["head"] == "plans"][0]
    assert august["credit_paise"] == 0 and august["tax_paise"] == 18000
    sept = [r for r in (await tax_report.tax_report(db, "2018-09"))["rows"] if r["head"] == "plans"][0]
    assert sept["credit_paise"] == 59000 and sept["taxable_paise"] == -50000 and sept["tax_paise"] == -9000 and sept["count"] == 0
    assert next(t for t in (await tax_report.tax_report(db, "2018-08"))["ties"] if t["key"] == "plans")["ties"]


async def test_plan_sale_and_society_payment_get_a_stamp_when_recorded(db, cleanup, clean_tax):
    from app.services.plan_money import PlanMoney

    await _save(db, effective_from="2018-06-01")
    oid = (await db.payment_orders.insert_one({"purpose": "subscription", "status": "paid", "amount_paise": 50000, "paid_at": datetime(2018, 7, 3, 9, tzinfo=IST),
                                               "created_at": datetime(2018, 7, 3, 8, tzinfo=IST), "service_center_id": "x", "test_tag": "tx-stamp"})).inserted_id
    cleanup.append(("payment_orders", {"test_tag": "tx-stamp"}))
    await PlanMoney(db).sell(None, order_id=oid, customer_id=None, amount_paise=50000, center_id="x")
    stamp = (await db.payment_orders.find_one({"_id": oid}))["tax_snapshot"]
    assert stamp["rate_percent"] == 18.0 and stamp["as_of"] == "2018-07-03"
    await _save(db, default_service_rate_percent=5.0, effective_from="2018-07-04")
    await PlanMoney(db).sell(None, order_id=oid, customer_id=None, amount_paise=50000, center_id="x")
    assert (await db.payment_orders.find_one({"_id": oid}))["tax_snapshot"] == stamp  # once


# ------------------------------------------------------------------------------------------------------------- shop


def _shop_order(paid_day: datetime) -> dict:
    items = [
        {"kind": "product", "name": "Wax", "qty": 2, "unit_price": 295, "line_total": 590, "gst_rate": 18.0, "hsn": "3405"},
        {"kind": "product", "name": "Cloth", "qty": 1, "unit_price": 105, "line_total": 105, "gst_rate": 12.0, "hsn": "6307"},
    ]
    return {"order_no": "TXSHOP1", "customer_id": "c", "items": items, "subtotal": 695, "discount": 0, "shipping_fee": 49, "cod_fee": 0, "total": 744,
            "status": "confirmed", "is_deleted": False, "created_at": paid_day, "updated_at": paid_day,
            "address": {"state": "Madhya Pradesh", "name": "x"}, "payment": {"method": "online", "status": "paid", "paid_at": paid_day}}


async def test_shop_tax_equals_the_invoices_own_split_and_ties_to_finance(db, cleanup, clean_tax):
    await _save(db, effective_from="2018-06-01")
    when = datetime(2018, 7, 15, 11, tzinfo=IST)
    order = _shop_order(when)
    order["tax_snapshot"] = {"mode": "tax", "gstin": GSTIN, "as_of": "2018-07-15"}
    cleanup.append(("shop_orders", {"order_no": "TXSHOP1"}))
    await db.shop_orders.insert_one(order)
    inv = build_invoice_data(order, {"tax_mode": "tax", "gstin": GSTIN})
    rep = await tax_report.tax_report(db, M)
    shop = [r for r in rep["rows"] if r["head"] == "shop"]
    assert sum(r["tax_paise"] for r in shop) == round(inv["tax_total"] * 100)  # the old invoice split, to the paisa
    assert sum(r["gross_paise"] for r in shop) == 74400
    tie = next(t for t in rep["ties"] if t["key"] == "shop")
    assert tie["ties"], tie  # goods (ex shipping) == finance_picture.shop
    assert {e["label"]: e["amount_paise"] for e in rep["extras"]}["Shipping And COD Fee (Taxable, Not Shop Revenue)"] == 4900


# ------------------------------------------------------------------------------------------------------------- ties, csv, access


async def test_the_report_ties_to_finance_and_names_any_gap(db, cleanup, clean_tax):
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    await _save(db, effective_from="2018-06-01")
    cleanup.append(("bookings", {"service_center_id": center}))
    await db.bookings.insert_many([_b(center, "TX-R1", "c", sched="2018-07-12", total=1180.0), _b(center, "TX-R2", "c", sched="2018-07-13", total=590.0, paid=False)])
    rep = await tax_report.tax_report(db, M, center_ids=[center])
    assert rep["all_tie"], rep["ties"]
    s = tax_report.month_bounds(M)
    assert s == (LO, HI)
    assert paise_of(await finance_picture.booking_earned(db, LO, HI, center)) == next(t for t in rep["ties"] if t["key"] == "services")["finance_paise"]
    # corrupt one booking so Earned and the report disagree → the gap is shown, never hidden
    await db.bookings.update_one({"booking_number": "TX-R1"}, {"$set": {"total_amount": -50.0}})
    rep2 = await tax_report.tax_report(db, M, center_ids=[center])
    assert rep2["received"] is not None and rep2["received"]["unexplained"] == 0.0


def paise_of(rupees: float) -> int:
    return int(round(rupees * 100))


async def test_csv_has_the_rows_the_totals_and_the_tie_out(db, cleanup, clean_tax):
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    await _save(db, effective_from="2018-06-01")
    cleanup.append(("bookings", {"service_center_id": center}))
    await db.bookings.insert_one(_b(center, "TX-C1", "c", sched="2018-07-12", total=1180.0))
    text = tax_report.to_csv(await tax_report.tax_report(db, M, center_ids=[center]))
    assert text.splitlines()[0].startswith("Tax Report,2018-07,GSTIN,") and "Services,18.0,Intra-State,1,1180.00" in text
    assert "Total,,,1,1180.00" in text and "Tie-Out With Finance" in text and "Tips (Outside The Taxable Value)" in text


async def test_routes_admin_settings_finance_report_and_scoping(db, cleanup, clean_tax):
    ca, cb = await make_service_center(db), await make_service_center(db)
    for c in (ca, cb):
        cleanup.append(("service_centers", {"_id": ObjectId(c)}))
    cleanup.append(("bookings", {"service_center_id": {"$in": [ca, cb]}}))
    await _save(db, effective_from="2018-06-01")
    await db.bookings.insert_many([_b(ca, "TX-A1", "c", sched="2018-07-12", total=1180.0), _b(cb, "TX-B1", "c", sched="2018-07-12", total=590.0)])
    _admin_doc, ha = await _admin(db)
    _uid, hs = await _supervisor(db, cleanup, FULL, center_scope=[ca])
    mgr = await make_manager_auth(db, ca)
    async with _client() as c:
        assert (await c.get(f"{BASE}/tax-settings", headers=ha)).status_code == 200
        assert (await c.get(f"{BASE}/tax-settings", headers=hs)).status_code == 403
        assert (await c.put(f"{BASE}/tax-settings", json={"default_service_rate_percent": 12, "gstin": None}, headers=ha)).status_code == 400
        assert (await c.put(f"{BASE}/tax-settings", json={"gstin": GSTIN, "default_service_rate_percent": 18}, headers=hs)).status_code == 403
        ok = await c.put(f"{BASE}/tax-settings", json={"gstin": GSTIN, "default_service_rate_percent": 18, "effective_from": "2018-06-01"}, headers=ha)
        assert ok.status_code == 200 and ok.json()["data"]["registered"] is True
        assert await db.audit_logs.count_documents({"action": "TAX_SETTINGS_SET"}) >= 1
        both = (await c.get(f"{BASE}/tax-report?month={M}&center_id={ca}", headers=ha)).json()["data"]
        assert both["totals"]["gross_paise"] == 118000
        mine = (await c.get(f"{BASE}/tax-report?month={M}", headers=hs)).json()["data"]  # no center named → MY centers only
        assert mine["totals"]["gross_paise"] == 118000
        assert (await c.get(f"{BASE}/tax-report?month={M}&center_id={cb}", headers=hs)).status_code == 404
        assert (await c.get(f"{BASE}/tax-report?month={M}", headers=mgr["h"])).status_code in (401, 403)
        assert (await c.get(f"{BASE}/tax-report?month=2018-13", headers=ha)).status_code == 422
        csv = await c.get(f"{BASE}/tax-report.csv?month={M}&center_id={ca}", headers=ha)
        assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv") and "attachment" in csv.headers["content-disposition"]
