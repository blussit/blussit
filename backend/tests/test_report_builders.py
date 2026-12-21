"""One definition of every report bucket and of "what a plan sale kept" (report_buckets.py) — the same figure on every
screen (12-21, S1.7/S1.8).

Pinned here:
  * PL1  a plan refunded at Razorpay is not revenue ANYWHERE (KPI, manager dashboard, Collections, Finance, the plan list);
         before this, KPI and the manager dashboard counted it gross while Finance subtracted it
  * PL2  custom-plan cars refunded to a customer's WALLET reduce Finance plan sales (they already reduced KPI)
  * PL7  a refunded society payment reduces society revenue everywhere (one reader)
  * RZ3  money handed back on a `refunded` booking leaves "Money Received" — named, never an unexplained gap
  * FN2  money Razorpay received but no total applied is counted in full (not capped at the 50 shown) and named
  * the buckets are one object: PaymentService's expressions ARE report_buckets', the Earned figure Analytics shows is the
    one the Collections report bills and the reconciliation starts from."""
from datetime import datetime, timezone

import pytest
from bson import ObjectId

from app.services import finance_service, report_buckets
from app.services.finance_service import FinanceService
from app.services.kpi_service import KpiService, resolve_period
from app.services.manager_dashboard_service import ManagerDashboardService
from app.services.payment_service import PaymentService
from app.services.revenue_ledger import RevenueLedger
from app.services.society_service import society_revenue
from app.services.subscription_service import UserSubscriptionService
from app.utils.timezone import IST
from tests.factories import make_service_center
from tests.test_feat_finance_helpers import clean  # noqa: F401 — fixture

pytestmark = pytest.mark.asyncio

DAY = "2019-07-10"  # a day no other suite books or sells into
NEXT = "2019-07-11"


def _utc_noon(day: str) -> datetime:
    """Noon IST of `day` as the naive-UTC instant payment_orders.created_at is stored in."""
    return datetime.strptime(day, "%Y-%m-%d").replace(hour=12, tzinfo=IST).astimezone(timezone.utc).replace(tzinfo=None)


def _ist(day: str, hour: int = 12) -> datetime:
    return datetime.strptime(day, "%Y-%m-%d").replace(hour=hour, tzinfo=IST)


def _order(center: str, rupees: int, *, refunded: int = 0, kind: str | None = None, purpose: str = "subscription", **kw) -> dict:
    doc = {
        "purpose": purpose, "status": "paid", "amount_paise": rupees * 100, "created_at": _utc_noon(DAY),
        "service_center_id": center, "customer_id": str(ObjectId()), "plan_id": kw.pop("plan_id", str(ObjectId())),
        "razorpay_order_id": f"order_{ObjectId()}" if kind != "cash" else None,
    }
    if kind:
        doc["kind"] = kind
    if refunded:
        doc["refunded_amount_paise"] = refunded * 100
        doc["refunded_at"] = _utc_noon(DAY)
        if refunded >= rupees:
            doc["refund_status"] = "refunded"
    doc.update(kw)
    return doc


async def _center(db, cleanup) -> str:
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    cleanup.append(("payment_orders", {"service_center_id": center}))
    cleanup.append(("society_payments", {"service_center_id": center}))
    cleanup.append(("custom_plans", {"service_center_id": center}))
    cleanup.append(("bookings", {"service_center_id": center}))
    return center


async def _plan_figures(db, center: str) -> dict:
    """The plan-sale figure each screen shows for the same center and day."""
    s, e, ps, pe = resolve_period(None, DAY, DAY)
    kpi = (await KpiService(db).manager_overview(center, s, e, ps, pe))["current"]
    dash = await ManagerDashboardService(db)._plan_sales(center, s, e)
    centre_roll = await PaymentService(db)._custom_plan_line(PaymentService(db)._utc_window(DAY, DAY), center)
    reader = await report_buckets.plan_money(db, s, e, center)
    rows, _total = await UserSubscriptionService(db).plan_purchases(s, e, 1, 50, center)
    return {
        "reader": reader["kept_paise"] / 100, "kpi": kpi["plan_revenue"], "dashboard": dash["revenue"],
        "list_net": round(sum(r["net_amount"] for r in rows), 2), "custom_line": centre_roll["online_amount"] + centre_roll["cash_amount"],
    }


# ---------------------------------------------------------------- PL1

async def test_a_plan_refunded_at_razorpay_is_not_revenue_on_any_screen(db, cleanup):
    """A ₹1,000 plan refunded in FULL at Razorpay and a ₹600 plan refunded ₹200: Finance already netted them; KPI and the
    manager dashboard counted ₹1,600. Now one reader — all of them keep ₹400 + ... = ₹600 + ₹0."""
    center = await _center(db, cleanup)
    await db.payment_orders.insert_many([
        _order(center, 1000, refunded=1000),  # whole payment came back
        _order(center, 600, refunded=200),    # part of it came back
        _order(center, 800),                  # untouched
    ])
    fig = await _plan_figures(db, center)
    assert fig["reader"] == fig["kpi"] == fig["dashboard"] == fig["list_net"] == 400 + 800
    # Finance's Collections line for the same orders (platform window, subscriptions) says the same thing.
    finance_service.clear_cache()
    roll = await PaymentService(db).admin_collections(DAY, DAY)
    sub = roll["subscriptions"]
    assert round(sub["online_amount"] + sub["cash_amount"], 2) == 1200.0
    # sold counts: the fully refunded plan is not a sale on Finance's line, every paid order is a sale on the KPI tile
    assert sub["count"] == 2
    money = await report_buckets.plan_money(db, *resolve_period(None, DAY, DAY)[:2], center)
    assert (money["count"], money["count_kept"]) == (3, 2)
    assert (money["gross_paise"], money["refunded_paise"], money["kept_paise"]) == (240000, 120000, 120000)


async def test_a_cash_plan_sale_and_a_custom_cart_are_kept_the_same_way(db, cleanup):
    center = await _center(db, cleanup)
    await db.payment_orders.insert_many([
        _order(center, 500, kind="cash"),
        _order(center, 1500, purpose="custom_plan", refunded=300, plan_id="custom"),
    ])
    s, e = resolve_period(None, DAY, DAY)[:2]
    money = await report_buckets.plan_money(db, s, e, center)
    assert money["kept_paise"] == 50000 + 120000 and money["cash_kept_paise"] == 50000 and money["cash_count"] == 1
    line = await PaymentService(db)._custom_plan_line(PaymentService(db)._utc_window(DAY, DAY), center)
    assert line["online_amount"] == 1200.0 and line["cash_amount"] == 0.0 and line["count"] == 1


# ---------------------------------------------------------------- PL2

async def test_cars_refunded_to_a_wallet_reduce_finance_plan_sales(db, clean, cleanup):
    """KPI already showed `plan_revenue_net = plan_revenue − wallet refunds`; Finance's plan sales ignored them."""
    center = await _center(db, cleanup)
    await db.payment_orders.insert_one(_order(center, 1000, purpose="custom_plan", plan_id="custom", kind="link"))
    await db.custom_plans.insert_one({
        "service_center_id": center, "is_deleted": False, "created_at": _ist(DAY),
        "cars": [{"status": "refunded", "refund": {"amount": 300.0, "at": _ist(DAY, 15)}}, {"status": "active"}],
    })
    finance_service.clear_cache()
    roll = await PaymentService(db).admin_collections(DAY, DAY)
    assert roll["custom_plans"]["wallet_refunded"] >= 300.0
    book = await FinanceService(db)._bookings_earning(DAY, DAY)
    other = await FinanceService(db)._bookings_earning("2019-07-12", "2019-07-12")  # a day with nothing in it
    assert book["plan_paise"] - other["plan_paise"] == 100000 - 30000
    s, e, ps, pe = resolve_period(None, DAY, DAY)
    kpi = (await KpiService(db).manager_overview(center, s, e, ps, pe))["current"]
    assert kpi["plan_revenue"] - kpi["plan_refunds"] == kpi["plan_revenue_net"] == 700.0


# ---------------------------------------------------------------- PL7

async def test_a_refunded_society_payment_reduces_society_revenue_everywhere(db, cleanup):
    center = await _center(db, cleanup)
    online = f"order_{ObjectId()}"
    await db.payment_orders.insert_one(_order(center, 900, purpose="society", refunded=400, razorpay_order_id=online))
    await db.payment_orders.insert_one(_order(center, 50, purpose="subscription", razorpay_order_id=None))  # an order with NO gateway id
    await db.society_payments.insert_many([
        {"society_id": "s1", "service_center_id": center, "amount": 900, "method": "online", "razorpay_order_id": online, "created_at": _utc_noon(DAY)},
        {"society_id": "s1", "service_center_id": center, "amount": 300, "method": "cash", "razorpay_order_id": None, "created_at": _utc_noon(DAY)},
    ])
    s, e, ps, pe = resolve_period(None, DAY, DAY)
    soc = await society_revenue(db, s, e, center)
    assert soc["amount"] == 500 + 300 and soc["gross"] == 1200 and soc["refunded"] == 400
    assert soc["cash_amount"] == 300 and soc["online_amount"] == 500  # the cash row never borrows an unrelated order's refund
    assert (await KpiService(db).manager_overview(center, s, e, ps, pe))["current"]["society_revenue"] == 800
    assert (await ManagerDashboardService(db)._plan_sales(center, s, e))["society"]["revenue"] == 800


async def test_society_ledger_and_the_collections_line_agree(db, cleanup):
    center = await _center(db, cleanup)
    online = f"order_{ObjectId()}"
    await db.payment_orders.insert_one(_order(center, 700, purpose="society", refunded=700, razorpay_order_id=online))
    await db.society_payments.insert_one(
        {"society_id": "s2", "service_center_id": center, "amount": 700, "method": "online", "razorpay_order_id": online, "created_at": _utc_noon(DAY)},
    )
    roll = await PaymentService(db).admin_collections(DAY, DAY)
    s, e = resolve_period(None, DAY, DAY)[:2]
    soc = await society_revenue(db, s, e)
    assert round(roll["society"]["online_amount"] + roll["society"]["cash_amount"], 2) == soc["amount"] == 0.0


# ---------------------------------------------------------------- RZ3

async def test_money_handed_back_on_a_refunded_booking_leaves_money_received(db, cleanup):
    """A ₹500 online payment fully refunded: the booking still holds paid_online ₹500 and `refunded_amount` = its bill (₹800).
    Money Received must not count it, and Earned → Received must still add up to the paisa."""
    center = await _center(db, cleanup)
    base = {
        "service_center_id": center, "is_deleted": False, "created_at": _ist(DAY, 8), "scheduled_date": datetime.strptime(DAY, "%Y-%m-%d").replace(hour=10),
        "captain_earning": 0.0,
    }
    await db.bookings.insert_many([
        {**base, "booking_number": f"RZ{ObjectId()}", "status": "completed", "closed_at": _ist(DAY), "total_amount": 400.0, "wallet_applied": 0.0,
         "amount_paid": 400.0, "paid_cash": 400.0, "paid_online": 0.0, "payment_status": "paid", "payment_method": "cash"},
        {**base, "booking_number": f"RZ{ObjectId()}", "status": "completed", "closed_at": _ist(DAY), "total_amount": 800.0, "wallet_applied": 0.0,
         "amount_paid": 500.0, "paid_cash": 0.0, "paid_online": 500.0, "payment_status": "refunded", "refunded_amount": 800.0, "payment_method": "online"},
    ])
    finance_service.clear_cache()
    roll = await PaymentService(db).admin_collections(DAY, DAY)
    row = next(r for r in roll["rows"] if r["service_center_id"] == center)
    assert (row["cash_amount"], row["online_amount"]) == (400.0, 500.0)  # what came in is unchanged…
    assert row["refunded_amount"] == 500.0                                  # …capped at what was received, not the bill
    assert row["net_collected"] == 400.0                                    # …and the refund is not money kept
    rec = await RevenueLedger(db).reconcile(DAY, DAY, center)
    assert rec["received_gross"] == 900.0 and rec["refunded"] == 500.0 and rec["received_net"] == 400.0
    assert rec["unexplained"] == 0.0
    finance = await FinanceService(db)._bookings_earning(DAY, DAY)
    assert finance["net_paise"] >= 40000


# ---------------------------------------------------------------- FN2

async def test_gateway_money_not_yet_applied_is_counted_in_full(db, cleanup):
    """The attention list shows 50 rows; the figure must not stop there. Refund / dispute side-ledger rows and rows already
    handed back are not 'received and unapplied'."""
    center = await _center(db, cleanup)
    before = await report_buckets.gateway_unapplied(db, ["refund_due", "duplicate_payment", "amount_mismatch", "refund_failed", "dispute"])
    docs = [
        {"purpose": "subscription", "status": "paid_attention", "resolved_at": None, "amount_paise": 10000, "service_center_id": center, "flagged_at": _ist(DAY)}
        for _ in range(55)
    ]
    docs.append({"purpose": "subscription", "status": "paid_attention", "resolved_at": None, "amount_paise": 99999, "kind": "dispute", "service_center_id": center})
    docs.append({"purpose": "subscription", "status": "paid_attention", "resolved_at": None, "amount_paise": 77777, "refund_status": "refunded", "service_center_id": center})
    await db.payment_orders.insert_many(docs)
    after = await report_buckets.gateway_unapplied(db, ["refund_due", "duplicate_payment", "amount_mismatch", "refund_failed", "dispute"])
    assert after["count"] - before["count"] == 55 and round(after["amount"] - before["amount"], 2) == 5500.0
    roll = await PaymentService(db).admin_collections(DAY, DAY)
    assert roll["attention_total"]["count"] == after["count"] and len(roll["attention"]) == 50
    rec = await RevenueLedger(db).reconcile(DAY, DAY)
    memo = {m["key"]: m for m in rec["memo_lines"]}
    assert memo["gateway_unapplied"]["count"] == after["count"] and memo["gateway_unapplied"]["amount"] == after["amount"]
    summary = await FinanceService(db).summary(DAY, DAY)
    assert summary["gateway_unapplied_count"] == after["count"] and "bank" in summary["total_balance_definition"]


# ---------------------------------------------------------------- one definition

async def test_the_buckets_are_one_object_everywhere(db):
    assert PaymentService._CASH is report_buckets.CASH and PaymentService._ONLINE is report_buckets.ONLINE
    assert PaymentService._DUE is report_buckets.DUE and PaymentService._RECEIVED is report_buckets.RECEIVED_STATUS
    assert PaymentService._COLLECTION_GROUP == report_buckets.collection_group()
    from app.services import discount_report_service, kpi_service, revenue_ledger

    assert kpi_service._window_match is report_buckets.window_match and kpi_service._completed_in is report_buckets.completed_in
    assert revenue_ledger.DUE is report_buckets.DUE and revenue_ledger.PAID is report_buckets.PAID
    assert discount_report_service._CAPTAIN_PART is report_buckets.CAPTAIN_DISCOUNT
    assert report_buckets.PLAN_ORDER_PURPOSES == ["subscription", "custom_plan"]
    from app.services import subscription_service

    assert subscription_service.PLAN_ORDER_PURPOSES is report_buckets.PLAN_ORDER_PURPOSES


async def test_earned_is_the_same_number_on_analytics_collections_and_the_reconciliation(db, cleanup):
    center = await _center(db, cleanup)
    base = {
        "service_center_id": center, "is_deleted": False, "created_at": _ist(DAY, 8), "scheduled_date": datetime.strptime(DAY, "%Y-%m-%d").replace(hour=10),
        "status": "completed", "closed_at": _ist(DAY), "captain_earning": 0.0, "wallet_applied": 0.0, "payment_status": "paid",
    }
    await db.bookings.insert_many([
        {**base, "booking_number": f"EQ{ObjectId()}", "total_amount": 950.0, "amount_paid": 950.0, "paid_cash": 950.0, "paid_online": 0.0, "tip_amount": 50.0, "manager_discount": 20.0},
        {**base, "booking_number": f"EQ{ObjectId()}", "total_amount": 2199.0, "amount_paid": 2199.0, "paid_cash": 0.0, "paid_online": 2199.0},
    ])
    s, e = resolve_period(None, DAY, DAY)[:2]
    totals = await KpiService(db)._window_totals(s, e, {"service_center_id": center})
    roll = await PaymentService(db).admin_collections(DAY, DAY)
    row = next(r for r in roll["rows"] if r["service_center_id"] == center)
    rec = await RevenueLedger(db).reconcile(DAY, DAY, center)
    assert totals["revenue"] == row["billed_amount"] == rec["earned"] == 3149.0
    assert (totals["tips"], row["tip_amount"]) == (50.0, 50.0) and (totals["manager_discounts"], row["manager_discount_amount"]) == (20.0, 20.0)
    assert rec["received_net"] == row["net_collected"] == 3149.0 and rec["unexplained"] == 0.0


async def test_analytics_earned_and_finance_received_are_one_bridge_with_plan_sales(db, clean, cleanup):
    """12-21 (founder: 'both must work the same way'). Analytics' headline 'Revenue Earned' = bookings earned + plan sales; Finance's
    'Money Received' + 'Plan Sales'. The reconciliation now carries BOTH headline totals from the same readers, so the two screens
    differ only by named lines — including plan money a custom-plan car gave back to a customer's wallet."""
    center = await _center(db, cleanup)
    base = {
        "service_center_id": center, "is_deleted": False, "created_at": _ist(DAY, 8), "scheduled_date": datetime.strptime(DAY, "%Y-%m-%d").replace(hour=10),
        "status": "completed", "closed_at": _ist(DAY), "captain_earning": 0.0, "wallet_applied": 0.0, "payment_status": "paid",
    }
    await db.bookings.insert_many([
        {**base, "booking_number": f"BR{ObjectId()}", "total_amount": 900.0, "amount_paid": 900.0, "paid_cash": 900.0, "paid_online": 0.0},
        # completed but nothing received yet (the 'Completed, Not Collected Yet' line)
        {**base, "booking_number": f"BR{ObjectId()}", "total_amount": 400.0, "amount_paid": 0.0, "paid_cash": 0.0, "paid_online": 0.0, "payment_status": "pending", "amount_due": 400.0},
    ])
    await db.payment_orders.insert_many([_order(center, 1000, purpose="custom_plan", plan_id="custom", kind="link"), _order(center, 600, refunded=200)])
    await db.custom_plans.insert_one({
        "service_center_id": center, "is_deleted": False, "created_at": _ist(DAY),
        "cars": [{"status": "refunded", "refund": {"amount": 300.0, "at": _ist(DAY, 15)}}, {"status": "active"}],
    })
    finance_service.clear_cache()
    s, e, ps, pe = resolve_period(None, DAY, DAY)
    rec = await RevenueLedger(db).reconcile(DAY, DAY, None)
    kpi = (await KpiService(db).overview(s, e, ps, pe))["current"]
    fin = await FinanceService(db).summary(DAY, DAY)
    # the Analytics headline IS the reconciliation's earned total; the Finance headline pair IS its received total
    assert kpi["combined_revenue"] == rec["earned_total"] == rec["earned"] + rec["plan_earned"]
    assert round(fin["bookings_earning"] + fin["plan_sales"], 2) == rec["received_total"]
    assert fin["plan_sales"] == rec["plan_sales"] and rec["unexplained"] == 0.0
    # …and the gap between the two screens is fully named: not-collected line + plan money a car gave back to a wallet
    gap = round(rec["earned_total"] - rec["received_total"], 2)
    named = round(-sum(l["amount"] for l in rec["lines"]) + rec["plan_wallet_refunds"], 2)
    assert gap == named and rec["plan_wallet_refunds"] == 300.0
    assert next(l for l in rec["lines"] if l["key"] == "not_collected")["amount"] == -400.0
