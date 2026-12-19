"""Staff plan discounts are universal (founder 2026-12-18): finance, collections
and the KPI plan figures count what was actually CHARGED (net of the city's
tier % and the staff's extra), and the Discounts Given report shows what was
waived — per center and per staff member — beside the list price. A refund of
a discounted plan hands back what was paid, never the list price. Staff see
who gave the discount; the customer never does.

Razorpay is stubbed; local Mongo only."""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services import discount_report_service as report
from app.services.custom_plan_service import CustomPlanService
from app.services.payment_service import PaymentService
from app.services.subscription_service import UserSubscriptionService, custom_plan_refunds

from tests.factories import make_service_center
from tests.society_factories import auth, client
# The rig (two centers, per-city prices, managers, admin), the stubbed gateway and the tidy-up fixture.
from tests.test_plan_builder import _staff_body, _staff_post, _tidy, gateway, rig  # noqa: F401

pytestmark = pytest.mark.asyncio
API = "/api/v1"


def _mgr(rig, key="i"):
    return (rig[f"manager_{key}"], "manager", rig["indore"] if key == "i" else rig["mumbai"])


def _window():
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    return now - timedelta(days=1), now + timedelta(days=1)


async def _sell(rig, who, *, extra_pct=0, extra_rs=0, expected):
    body = _staff_body(rig, payment="cash", extra_discount_percent=extra_pct, extra_discount_amount=extra_rs)
    res = await _staff_post({**body, "expected_total": expected}, who)
    assert res.status_code == 200, res.text
    return res.json()["data"]["custom_plan"]


async def test_sale_is_counted_net_everywhere_and_discount_is_reported(db, rig, gateway):
    s, e = _window()
    # Indore: 4 x 400 = 1600 list, tier 5% = 80, extra 10% of 1520 = 152 and ₹100 -> charged 1268.
    plan = await _sell(rig, _mgr(rig), extra_pct=10, extra_rs=100, expected=1268)
    assert plan["total_amount"] == 1268 and plan["discount_amount"] == 332

    # Collections (what finance reads): the cash taken is the NET.
    line = (await PaymentService(db).center_collections(rig["indore"], "admin", None, None, None))["custom_plans"]
    assert line["cash_amount"] == 1268.0 and line["online_amount"] == 0.0
    # The center's plan revenue (manager KPI) is the same net.
    revenue, sold = await UserSubscriptionService(db).center_plan_revenue(rig["indore"], s, e)
    assert (revenue, sold) == (1268.0, 1)

    # The KPI figures: list price vs discount vs net, all from the same sale.
    totals = await report.plan_discount_totals(db, s, e, rig["indore"])
    assert totals["count"] == 1 and totals["list_price"] == 1600
    assert (totals["tier_discount"], totals["extra_percent_discount"], totals["extra_amount_discount"], totals["extra_discount"]) == (80, 152, 100, 252)
    assert totals["discount_total"] == 332 and totals["net"] == 1268
    assert totals["list_price"] - totals["discount_total"] == totals["net"] == revenue

    # The report by period / center / staff.
    full = await report.report_for_days(db, None, None, service_center_id=rig["indore"])
    assert full["plans"]["discount_total"] == 332 and full["total_given"] == 332 and full["given_by_staff"] == 252
    staff = {r["staff_id"]: r for r in full["by_staff"]}
    assert staff[rig["manager_i"]]["plan_extra_discount"] == 252 and staff[rig["manager_i"]]["role"] == "manager"
    assert staff[rig["manager_i"]]["staff_name"]
    # The tier part is automatic — shown as its own line, never credited to a person.
    assert staff[None]["staff_name"] == "City Discount (Automatic)" and staff[None]["plan_tier_discount"] == 80
    assert staff[rig["manager_i"]]["plan_tier_discount"] == 0 and staff[rig["manager_i"]]["total"] == 252
    centers = {r["service_center_id"]: r for r in full["by_center"]}
    assert centers[rig["indore"]]["plan_extra_discount"] == 252 and centers[rig["indore"]]["plan_tier_discount"] == 80
    assert centers[rig["indore"]]["total"] == 332


async def test_report_splits_by_center_and_staff_and_filters(db, rig, gateway):
    # Indore manager: 4 x 400, extra ₹100 -> 1600 - 80 - 100 = 1420.  Mumbai manager: 4 x 700 = 2800, tier 140, extra 10% of 2660 = 266 -> 2394.
    await _sell(rig, _mgr(rig), extra_rs=100, expected=1420)
    await _sell(rig, _mgr(rig, "m"), extra_pct=10, expected=2394)

    both = await report.report_for_days(db, None, None)
    rows = {r["staff_id"]: r for r in both["by_staff"]}
    assert rows[rig["manager_i"]]["plan_extra_discount"] == 100 and rows[rig["manager_m"]]["plan_extra_discount"] == 266
    mumbai_only = await report.report_for_days(db, None, None, service_center_id=rig["mumbai"])
    assert mumbai_only["plans"]["extra_discount"] == 266 and mumbai_only["plans"]["tier_discount"] == 140
    assert [r["service_center_id"] for r in mumbai_only["by_center"]] == [rig["mumbai"]]
    one_person = await report.report_for_days(db, None, None, staff_id=rig["manager_i"])
    assert one_person["plans"]["extra_discount"] == 100 and one_person["given_by_staff"] == 100

    # Over HTTP: admin sees the platform, a manager only their own center (and cannot open another).
    async with client() as c:
        res = await c.get(f"{API}/analytics/center-discounts/{rig['indore']}", headers=auth(*_mgr(rig)))
        assert res.status_code == 200 and res.json()["data"]["plans"]["extra_discount"] == 100
        res = await c.get(f"{API}/analytics/center-discounts/{rig['mumbai']}", headers=auth(*_mgr(rig)))
        assert res.status_code in (403, 404)
        res = await c.get(f"{API}/analytics/discounts", params={"service_center_id": rig["mumbai"]}, headers=auth(rig["admin"], "admin", None))
        assert res.status_code == 200 and res.json()["data"]["plans"]["extra_discount"] == 266
        res = await c.get(f"{API}/admin/finance/discounts", headers=auth(rig["admin"], "admin", None))
        assert res.status_code == 200 and res.json()["data"]["total_given"] >= 100 + 266
        # Not for a customer or a manager on the admin routes.
        assert (await c.get(f"{API}/analytics/discounts", headers=auth(*_mgr(rig)))).status_code == 403
        assert (await c.get(f"{API}/admin/finance/discounts", headers=auth(*_mgr(rig)))).status_code == 403
        assert (await c.get(f"{API}/analytics/discounts", headers=auth(rig["customer"], "customer", None))).status_code == 403


async def test_booking_manager_discounts_are_reported_and_cancelled_ones_are_not(db, rig):
    s, e = _window()
    now = datetime.now(timezone.utc)
    base = {"service_center_id": rig["indore"], "is_deleted": False, "manager_discount_by": rig["manager_i"], "manager_discount_at": now}
    ids = []
    for status, amount in (("completed", 50), ("completed", 30), ("cancelled", 999)):
        ids.append((await db.bookings.insert_one({**base, "status": status, "manager_discount": amount, "booking_number": f"BKDF{amount}"})).inserted_id)
    try:
        out = await report.report_for_days(db, None, None, service_center_id=rig["indore"])
        assert out["bookings"] == {"count": 2, "amount": 80.0}
        row = next(r for r in out["by_staff"] if r["staff_id"] == rig["manager_i"])
        assert row["bookings"] == 2 and row["booking_discount"] == 80.0 and row["total"] == 80.0
        assert out["total_given"] == 80.0
    finally:
        await db.bookings.delete_many({"_id": {"$in": ids}})


async def test_refund_of_a_discounted_plan_returns_what_was_paid(db, rig, gateway):
    s, e = _window()
    plan = await _sell(rig, _mgr(rig), extra_pct=10, extra_rs=100, expected=1268)
    result = await CustomPlanService(db).refund_car(
        plan["id"], "0", amount=None, reason="Moving city",
        actor_id=rig["manager_i"], actor_role="manager", actor_center_id=rig["indore"],
    )
    # 4 unused washes x 400 x (1268 / 1600) = 1268 — the money paid, not the 1600 list price.
    assert result["refund"]["amount"] == 1268
    refunds = await custom_plan_refunds(db, s, e, rig["indore"])
    assert refunds["amount"] == 1268.0
    out = await report.report_for_days(db, None, None, service_center_id=rig["indore"])
    # The sale (and its discount) stays in the period it was made; the refund sits beside it.
    assert out["plans"]["discount_total"] == 332 and out["plans"]["net"] == 1268 and out["plans"]["refunded"] == 1268.0


async def test_unpaid_and_cancelled_plans_are_not_discounts_given(db, rig, gateway):
    before = await report.report_for_days(db, None, None, service_center_id=rig["indore"])
    link = _staff_body(rig, payment="link", extra_discount_amount=100)
    res = await _staff_post({**link, "expected_total": 1420}, _mgr(rig))
    assert res.status_code == 200, res.text
    after = await report.report_for_days(db, None, None, service_center_id=rig["indore"])
    assert after["plans"] == {**before["plans"], "refunded": after["plans"]["refunded"]}  # an unpaid link is no sale yet
    assert after["total_given"] == before["total_given"]


async def test_staff_see_who_gave_the_discount_the_customer_never_does(db, rig, gateway):
    plan = await _sell(rig, _mgr(rig), extra_rs=100, expected=1420)
    sub = UserSubscriptionService(db)
    staff_view = await sub.list_for_customer(plan["customer_id"], "admin", None)
    custom = next(v for v in staff_view if v.get("custom_plan_id") == plan["id"])
    assert custom["discount_by"] == rig["manager_i"] and custom["discount_by_name"]
    assert custom["tier_discount_share"] == 80 and custom["extra_discount_share"] == 100
    assert custom["purchased_price"] == 1600 and custom["amount_paid"] == 1420
    # Admin's Purchased Plans rows carry the same columns.
    overview = await sub.admin_overview(page=1, page_size=50)
    row = next(r for r in overview["rows"] if r.get("custom_plan_id") == plan["id"])
    assert row["list_price"] == 1600 and row["amount_paid"] == 1420 and row["extra_discount_share"] == 100 and row["discount_by_name"]
    # The customer's own list has the price paid and the tier %, never who or the staff split.
    mine = next(v for v in await sub.list_my_subscriptions(plan["customer_id"]) if v.get("custom_plan_id") == plan["id"])
    assert mine["amount_paid"] == 1420
    for field in ("discount_by", "discount_by_role", "discount_by_name", "extra_discount_total", "extra_discount_share", "tier_discount_share", "extra_discount_percent"):
        assert field not in mine
    # The plan cart: staff view names the giver, the customer's own view doesn't carry it.
    staff_cart = await CustomPlanService(db).view(await db.custom_plans.find_one({"_id": ObjectId(plan["id"])}), staff=True)
    assert staff_cart["discount_by_name"] and staff_cart["extra_discount_total"] == 100
    cust_cart = await CustomPlanService(db).view(await db.custom_plans.find_one({"_id": ObjectId(plan["id"])}), staff=False)
    assert "discount_by" not in cust_cart and "discount_by_name" not in cust_cart and "discount_by_role" not in cust_cart


async def test_kpi_overviews_carry_list_discount_and_net(db, rig, gateway):
    from app.services.kpi_service import KpiService

    s, e = _window()
    ps, pe = s - timedelta(days=2), s
    await _sell(rig, _mgr(rig), extra_pct=10, extra_rs=100, expected=1268)
    mgr_view = await KpiService(db).manager_overview(rig["indore"], s, e, ps, pe)
    cur = mgr_view["current"]
    assert cur["plan_revenue"] == 1268.0 and cur["plan_list_value"] == 1600 and cur["plan_discount_given"] == 332
    assert cur["plan_extra_discount_given"] == 252
    assert cur["plan_list_value"] - cur["plan_discount_given"] == cur["plan_revenue"]
    assert mgr_view["previous"]["plan_discount_given"] == 0
    admin_view = await KpiService(db).overview(s, e, ps, pe)
    assert admin_view["current"]["plan_discount_given"] >= 332 and "plan_list_value" in admin_view["current"]
