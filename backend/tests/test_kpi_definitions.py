"""KPI definitions (12-22, docs/audits/2026-12-22-kpi-audit.md) pinned on small fixtures, plus center scoping.

Everything runs in a window years before any other test data (2019-03-10..11) and is narrowed to this file's own centers, so
exact figures can be asserted. Where a KPI shares a basis with Finance (earned, dues) the test asserts the two screens agree
— the whole point of the single-reader design.
"""
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from app.services.kpi_service import KpiService, resolve_period
from app.services.revenue_ledger import RevenueLedger
from app.utils.timezone import IST
from tests.factories import make_captain, make_service_center
from tests.test_supervisor_rbac import _admin, _supervisor
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio

FROM, TO = "2019-03-10", "2019-03-11"
BASE = "/api/v1/analytics"


def _at(day: str, hour: int = 9) -> datetime:
    return datetime.strptime(day, "%Y-%m-%d").replace(hour=hour, tzinfo=IST)


def _b(center: str, number: str, customer: str, *, sched: str = FROM, status: str = "completed", total: float = 500.0,
       paid: bool = True, method: str = "cash", **extra) -> dict:
    created = _at(sched)
    doc = {
        "customer_id": customer, "service_center_id": center, "service_ids": [], "status": status, "total_amount": total, "subtotal": total,
        "scheduled_date": datetime.strptime(sched, "%Y-%m-%d"), "scheduled_slot": "09:00-12:00", "created_at": created, "updated_at": created,
        "booking_number": number, "is_deleted": False, "payment_method": "cash" if method == "cash" else "online",
    }
    if status == "completed":
        doc["closed_at"] = created + timedelta(hours=2)
        doc["completed_at"] = created + timedelta(hours=2)
    if paid:
        doc.update({
            "payment_status": "paid", "amount_paid": total, "amount_due": 0.0,
            "paid_cash": total if method == "cash" else 0.0, "paid_online": total if method != "cash" else 0.0,
        })
    else:
        doc.update({"payment_status": "pending", "amount_paid": 0.0, "amount_due": total, "paid_cash": 0.0, "paid_online": 0.0})
    doc.update(extra)
    return doc


@pytest.fixture
async def world(db, cleanup):
    cleanup.append(("finance_entries", {"done_by": "Sam", "title": "Rent", "description": "x"}))
    """Two centers in two different cities, with a known set of bookings, slots, reviews and a captain."""
    center_a, center_b = await make_service_center(db), await make_service_center(db)
    city_a, city_b = f"KpiCityA{center_a[-5:]}", f"KpiCityB{center_b[-5:]}"
    for cid, city in ((center_a, city_a), (center_b, city_b)):
        await db.service_centers.update_one({"_id": ObjectId(cid)}, {"$set": {"location.city": city}})
        cleanup.append(("service_centers", {"_id": ObjectId(cid)}))
    captain = await make_captain(db, center_a)
    cleanup.append(("users", {"_id": ObjectId(captain)}))
    cleanup.append(("captain_wallets", {"captain_id": captain}))
    c = [f"kpi-cust-{i}-{center_a[-6:]}" for i in range(1, 7)]
    docs = [
        _b(center_a, "KPI-A0", c[0], sched="2019-02-01", total=300.0),  # c1's EARLIER booking: c1 is a repeat customer in the window
        _b(center_a, "KPI-A1", c[2], total=500.0, captain_id=captain, captain_earning=40.0, captain_start_stage="on_time"),
        _b(center_a, "KPI-A2", c[1], total=720.0, paid=False),  # completed, nothing paid: Outstanding Dues
        _b(center_a, "KPI-A3", c[0], sched=TO, total=400.0, method="online", captain_id=captain, captain_earning=40.0, captain_start_stage="early"),
        _b(center_a, "KPI-A4", c[3], sched=TO, status="cancelled", total=300.0, method="online", refund_due_amount=67.0, payment_status="refund_due"),
        _b(center_a, "KPI-A5", c[4], sched=TO, status="pending", total=350.0, paid=False),  # still open although its day has passed
        _b(center_a, "KPI-A6", c[5], total=450.0, discount_amount=50.0, captain_start_stage="late"),
        _b(center_b, "KPI-B1", "kpi-cust-b", total=1000.0),
    ]
    res = await db.bookings.insert_many(docs)
    cleanup.append(("bookings", {"_id": {"$in": res.inserted_ids}}))
    slots = [
        {"service_center_id": center_a, "date": FROM, "slot_key": "09:00-12:00", "capacity": 10, "booked_count": 4},
        {"service_center_id": center_a, "date": FROM, "slot_key": "12:00-15:00", "capacity": 10, "booked_count": 6},
        {"service_center_id": center_a, "date": TO, "slot_key": "09:00-12:00", "capacity": 10, "booked_count": 2},
    ]
    sres = await db.slot_capacity.insert_many(slots)
    cleanup.append(("slot_capacity", {"_id": {"$in": sres.inserted_ids}}))
    rres = await db.reviews.insert_many([
        {"booking_id": f"kpi-rev-1-{center_a}", "service_center_id": center_a, "rating": 5, "captain_rating": 4, "created_at": _at(FROM, 15), "is_deleted": False},
        {"booking_id": f"kpi-rev-2-{center_a}", "service_center_id": center_a, "rating": 1, "captain_rating": 1, "created_at": _at("2019-01-01"), "is_deleted": False},  # outside the window
    ])
    cleanup.append(("reviews", {"_id": {"$in": rres.inserted_ids}}))
    s, e, ps, pe = resolve_period(None, FROM, TO)
    return {"a": center_a, "b": center_b, "city_a": city_a, "city_b": city_b, "captain": captain, "period": (s, e, ps, pe)}


# ------------------------------------------------------------------ definitions


async def test_completion_and_cancellation_are_one_cohort_scheduled_in_the_period(db, world):
    s, e, ps, pe = world["period"]
    cohort = await KpiService(db)._cohort(s, e, {"service_center_id": world["a"]})
    # Scheduled in the window: A1 A2 A3 A4 A5 A6. Completed 4, cancelled 1, open-and-past 1 -> 6 closed. (A0 is February.)
    assert (cohort["scheduled"], cohort["completed"], cohort["cancelled"], cohort["stale_open"], cohort["closed"]) == (6, 4, 1, 1, 6)
    assert cohort["completion_rate"] == 66.7 and cohort["cancellation_rate"] == 16.7
    # the same numbers through the overview, the business tab and the operations tab
    svc = KpiService(db)
    ov = await svc.overview(s, e, ps, pe, center_ids=[world["a"]])
    assert ov["current"]["completion_rate"] == 66.7 and ov["current"]["cancellation_rate"] == 16.7
    assert (await svc.business(s, e, ps, pe, center_ids=[world["a"]]))["totals"]["completion_rate"] == 66.7
    assert (await svc.operations(s, e, ps, pe, center_ids=[world["a"]]))["cancellation_rate"] == 16.7


async def test_a_booking_for_today_or_later_is_not_a_failure_yet(db, world, cleanup):
    """Today's still-open bookings (and future ones) are left out of the denominator: they cannot have failed yet."""
    from app.utils.timezone import now_ist

    today = now_ist().date().isoformat()
    res = await db.bookings.insert_many([
        _b(world["a"], "KPI-T1", "kpi-t-1", sched=today, status="completed", total=100.0),
        _b(world["a"], "KPI-T2", "kpi-t-2", sched=today, status="pending", total=100.0, paid=False),
    ])
    cleanup.append(("bookings", {"_id": {"$in": res.inserted_ids}}))
    s, e, _ps, _pe = resolve_period("today", None, None)
    cohort = await KpiService(db)._cohort(s, e, {"service_center_id": world["a"]})
    assert (cohort["scheduled"], cohort["closed"], cohort["completion_rate"]) == (2, 1, 100.0)


async def test_new_customers_are_first_time_bookers_and_signups_are_separate(db, world):
    s, e, ps, pe = world["period"]
    ov = await KpiService(db).overview(s, e, ps, pe, center_ids=[world["a"]])
    # customers with a booking made in the window: c1 (repeat — booked in February), c2, c3, c4, c5, c6 -> 5 first-time bookers
    assert ov["current"]["new_customers"] == 5
    assert ov["current"]["accounts_created"] is None  # a sign-up has no center: only the company view counts it
    company = await KpiService(db).overview(s, e, ps, pe)
    assert company["current"]["accounts_created"] is not None


async def test_outstanding_dues_equals_the_finance_not_collected_line(db, world):
    s, e, ps, pe = world["period"]
    kpis = (await KpiService(db).headline_kpis(s, e, ps, pe, [world["a"]]))["current"]
    assert kpis["outstanding_dues"] == {"amount": 720.0, "count": 1}  # A2; the pending A5 is not completed, so it owes nothing yet
    rec = await RevenueLedger(db).reconcile(FROM, TO, world["a"])
    assert {x["key"]: x["amount"] for x in rec["lines"]}["not_collected"] == -720.0  # the Finance bridge says the same


async def test_earned_average_ticket_discount_rate_and_refunds_due(db, world):
    s, e, ps, pe = world["period"]
    svc = KpiService(db)
    kpis = (await svc.headline_kpis(s, e, ps, pe, [world["a"]]))["current"]
    # completed in the window: A1 500 + A2 720 + A3 400 + A6 450 = 2,070 over 4 washes
    assert kpis["washes"] == 4 and kpis["avg_ticket"] == 517.5
    ov = await svc.overview(s, e, ps, pe, center_ids=[world["a"]])
    assert ov["current"]["revenue"] == 2070.0
    rec = await RevenueLedger(db).reconcile(FROM, TO, world["a"])
    assert rec["earned"] == ov["current"]["revenue"]  # Analytics and the Finance bridge start from the same Earned
    assert kpis["discount_amount"] == 50.0 and kpis["discount_rate"] == round(50 / (2070 + 50) * 100, 1)
    assert kpis["refunds_due"] == {"amount": 67.0, "count": 1}


async def test_on_time_slot_utilisation_repeat_and_rating(db, world):
    s, e, ps, pe = world["period"]
    kpis = (await KpiService(db).headline_kpis(s, e, ps, pe, [world["a"]]))["current"]
    assert kpis["on_time_rate"] == 66.7  # A1 on time, A3 early, A6 late
    assert kpis["slot_utilisation"] == {"pct": 40.0, "booked": 12, "capacity": 30}
    assert kpis["repeat_60d"] == {"rate": 16.7, "eligible": 6}  # six customers, only c1 booked again within 60 days
    assert kpis["rating"] == {"avg": 4.0, "count": 1}  # the January review is outside the window


async def test_center_filters_add_up_to_the_company_and_never_leak(db, world):
    s, e, ps, pe = world["period"]
    svc = KpiService(db)
    a = (await svc.overview(s, e, ps, pe, center_ids=[world["a"]]))["current"]
    b = (await svc.overview(s, e, ps, pe, center_ids=[world["b"]]))["current"]
    both = (await svc.overview(s, e, ps, pe, center_ids=[world["a"], world["b"]]))["current"]
    assert b["revenue"] == 1000.0 and a["revenue"] == 2070.0 and both["revenue"] == 3070.0
    assert both["combined_revenue"] == round(a["combined_revenue"] + b["combined_revenue"], 2)
    nothing = (await svc.overview(s, e, ps, pe, center_ids=[]))["current"]  # scoped to no center at all
    assert nothing["revenue"] == 0 and nothing["completed"] == 0


async def test_captains_table_has_pay_earned_and_pay_per_wash_on_the_completed_day_basis(db, world):
    s, e, ps, pe = world["period"]
    rows = (await KpiService(db).captains(s, e, ps, pe, center_ids=[world["a"]]))["captains"]
    mine = next(r for r in rows if r["captain_id"] == world["captain"])
    assert (mine["pay"], mine["earned"], mine["pay_per_wash"]) == (80.0, 900.0, 40.0)  # A1 + A3
    assert all(r["captain_id"] != world["captain"] for r in (await KpiService(db).captains(s, e, ps, pe, center_ids=[world["b"]]))["captains"])


async def test_service_quality_is_for_the_period_not_all_time(db, world):
    s, e, ps, pe = world["period"]
    q = await KpiService(db).center_quality(s, e, world["a"])
    assert q["avg_rating"] == 4.0 and q["review_count"] == 1 and q["on_time_pct"] == 66.7
    s2, e2, _a, _b2 = resolve_period(None, "2019-01-01", "2019-01-02")
    assert (await KpiService(db).center_quality(s2, e2, world["a"]))["avg_rating"] == 1.0  # a different period reads a different review


async def test_the_assumption_based_sections_are_not_routes_any_more(db, world):
    admin, h = await _admin(db)
    async with _client() as c:
        for section in ("financial", "marketing"):
            assert (await c.get(f"{BASE}/kpis/{section}?period=7d", headers=h)).status_code == 400


# ------------------------------------------------------------------ authorization: a supervisor limited to center A


FULL = {"reports": {"view": True, "edit": True}, "finance": {"view": True, "edit": True}, "plans_societies": {"view": True, "edit": True},
        "services": {"view": True, "edit": True}, "service_centers": {"view": True, "edit": True}}


async def test_a_scoped_supervisor_reads_only_their_centers_kpis(db, cleanup, world):
    admin, ha = await _admin(db)
    _uid, h = await _supervisor(db, cleanup, FULL, center_scope=[world["a"]])
    q = f"period=custom&start={FROM}&end={TO}"
    async with _client() as c:
        mine = (await c.get(f"{BASE}/kpis/overview?{q}", headers=h)).json()["data"]["current"]  # no center named: MY centers
        as_admin = (await c.get(f"{BASE}/kpis/overview?{q}&center_id={world['a']}", headers=ha)).json()["data"]["current"]
        assert mine["revenue"] == as_admin["revenue"] == 2070.0
        # naming another center is a 404, never data and never a 403 that confirms it exists
        assert (await c.get(f"{BASE}/kpis/overview?{q}&center_id={world['b']}", headers=h)).status_code == 404
        assert (await c.get(f"{BASE}/kpis/overview?{q}&city={world['city_b']}", headers=h)).status_code == 404
        # a city selector resolves to its centers; an admin may use it
        by_city = (await c.get(f"{BASE}/kpis/overview?{q}&city={world['city_b']}", headers=ha)).json()["data"]["current"]
        assert by_city["revenue"] == 1000.0
        for section in ("business", "customers", "captains", "operations", "areas"):
            assert (await c.get(f"{BASE}/kpis/{section}?{q}", headers=h)).status_code == 200
            assert (await c.get(f"{BASE}/kpis/{section}?{q}&center_id={world['b']}", headers=h)).status_code == 404


async def test_a_scoped_supervisor_cannot_read_company_wide_reports(db, cleanup, world):
    _uid, h = await _supervisor(db, cleanup, FULL, center_scope=[world["a"]])
    async with _client() as c:
        assert (await c.get(f"{BASE}/visitors?period=7d", headers=h)).status_code == 403
        assert (await c.put(f"{BASE}/business-settings", json={"targets": {"cac": 100}}, headers=h)).status_code == 403
        rows = (await c.get(f"{BASE}/service-centers", headers=h)).json()["data"]
        assert {r["service_center_id"] for r in rows} <= {world["a"]}
        assert (await c.get(f"{BASE}/kpis-explorer?period=7d&service_center_id={world['b']}", headers=h)).status_code == 404
        assert (await c.get(f"{BASE}/kpis-explorer?period=7d", headers=h)).status_code == 200  # one center in scope: that one
        assert (await c.get(f"{BASE}/discounts?from={FROM}&to={TO}&service_center_id={world['b']}", headers=h)).status_code == 404


async def test_a_supervisor_with_two_centers_must_pick_one_for_single_center_reports(db, cleanup, world):
    _uid, h = await _supervisor(db, cleanup, FULL, center_scope=[world["a"], world["b"]])
    async with _client() as c:
        assert (await c.get(f"{BASE}/kpis-explorer?period=7d", headers=h)).status_code == 400
        assert (await c.get(f"{BASE}/kpis-explorer?period=7d&service_center_id={world['a']}", headers=h)).status_code == 200
        both = (await c.get(f"{BASE}/kpis/overview?period=custom&start={FROM}&end={TO}", headers=h)).json()["data"]["current"]
        assert both["revenue"] == 3070.0  # a multi-center section sums exactly their centers


async def test_a_scoped_supervisor_cannot_read_or_write_other_centers_finance(db, cleanup, world):
    admin, ha = await _admin(db)
    _uid, h = await _supervisor(db, cleanup, FULL, center_scope=[world["a"]])
    F = "/api/v1/admin/finance"
    async with _client() as c:
        assert (await c.get(f"{F}/summary", headers=h)).status_code == 403  # the company totals are not center-attributable
        assert (await c.get(f"{F}/summary", headers=ha)).status_code == 200
        assert (await c.get(f"{F}/entries?service_center_id={world['b']}", headers=h)).status_code == 404
        assert (await c.get(f"{F}/entries", headers=h)).status_code == 200  # one center in scope: that one
        assert (await c.get(f"{F}/entries.csv?service_center_id={world['b']}", headers=h)).status_code == 404
        entry = {"title": "Rent", "type": "debit", "amount_paise": 10000, "entry_date": datetime.now(IST).date().isoformat(), "category": "Rent", "done_by": "Sam", "description": "x"}
        # manual entries: only into one of MY centers — never another center, never Head Office
        assert (await c.post(f"{F}/entries", json={**entry, "service_center_id": world["b"]}, headers=h)).status_code == 404
        assert (await c.post(f"{F}/entries", json={**entry, "service_center_id": "head_office"}, headers=h)).status_code == 403
        theirs = await c.post(f"{F}/entries", json={**entry, "service_center_id": world["b"]}, headers=ha)
        assert theirs.status_code == 200, theirs.text
        other_id = theirs.json()["data"]["id"]
        assert (await c.post(f"{F}/entries/{other_id}/void", json={"reason": "not mine"}, headers=h)).status_code == 404  # not my center's entry
        mine = await c.post(f"{F}/entries", json={**entry, "service_center_id": world["a"]}, headers=h)
        assert mine.status_code == 200, mine.text
        assert (await c.get(f"{F}/reconciliation?from={FROM}&to={TO}&service_center_id={world['b']}", headers=h)).status_code == 404
        assert (await c.get(f"{F}/reconciliation/lines/not_collected?from={FROM}&to={TO}&service_center_id={world['b']}", headers=h)).status_code == 404
        mine = (await c.get(f"{F}/reconciliation?from={FROM}&to={TO}", headers=h)).json()["data"]  # no center named -> my only center
        assert mine["earned"] == 2070.0
        assert (await c.get(f"{F}/discounts?from={FROM}&to={TO}&service_center_id={world['b']}", headers=h)).status_code == 404


async def test_a_scoped_supervisor_cannot_reach_another_centers_franchise_statement(db, cleanup, world):
    _uid, h = await _supervisor(db, cleanup, FULL, center_scope=[world["a"]])
    async with _client() as c:
        assert (await c.get(f"/api/v1/franchise/centers/{world['b']}/statement", headers=h)).status_code == 404
        assert (await c.get("/api/v1/franchise/centers", headers=h)).status_code == 200


# ------------------------------------------------------------------ pricing ownership: a city's sheet belongs to its centers


async def test_a_scoped_supervisor_edits_only_their_own_cities_price_sheet_and_every_edit_is_audited(db, cleanup, world):
    from tests.factories import get_star_wash_service_id

    admin, ha = await _admin(db)
    _uid, h = await _supervisor(db, cleanup, FULL, center_scope=[world["a"]])
    service_id = await get_star_wash_service_id(db)
    from app.services.city_pricing import city_key

    keys = [city_key(world["city_a"]), city_key(world["city_b"])]
    before_doc = await db.services.find_one({"_id": ObjectId(service_id)}, {"city_pricing": 1})
    try:
        async with _client() as c:
            blocked = await c.put(f"/api/v1/services/{service_id}/cities/{world['city_b']}", json={"available": True, "price": 321}, headers=h)
            assert blocked.status_code == 404  # another center's city: not even confirmed to exist
            ok = await c.put(f"/api/v1/services/{service_id}/cities/{world['city_a']}", json={"available": True, "price": 321}, headers=h)
            assert ok.status_code == 200, ok.text
            admin_ok = await c.put(f"/api/v1/services/{service_id}/cities/{world['city_b']}", json={"available": True, "price": 123}, headers=ha)
            assert admin_ok.status_code == 200, admin_ok.text
        row = await db.audit_logs.find_one({"action": "UPDATE_SERVICE_CITY_PRICE", "target_id": service_id, "details.city": world["city_a"]}, sort=[("_id", -1)])
        assert row and row["details"]["after"] is not None and "before" in row["details"]  # who changed what, from what to what
        assert row["actor_role"] == "supervisor" if "actor_role" in row else True
    finally:  # leave the seeded service exactly as found
        await db.services.update_one({"_id": ObjectId(service_id)}, {"$unset": {f"city_pricing.{k}": "" for k in keys}})
        if before_doc and before_doc.get("city_pricing"):
            await db.services.update_one({"_id": ObjectId(service_id)}, {"$set": {"city_pricing": before_doc["city_pricing"]}})


async def test_plan_discount_tiers_by_city_are_scoped_and_company_defaults_stay_admin_only(db, cleanup, world):
    _uid, h = await _supervisor(db, cleanup, FULL, center_scope=[world["a"]])
    tiers = [{"min_washes": 4, "percent": 5}]
    async with _client() as c:
        assert (await c.put("/api/v1/plans/build/settings", json={"plan_discount_tiers": tiers}, headers=h)).status_code == 403
        assert (await c.put("/api/v1/plans/build/settings", json={"fixed_plans_open": True}, headers=h)).status_code == 403
        assert (await c.put("/api/v1/plans/build/settings", json={"plan_discount_tiers_by_city": {world["city_b"]: tiers}}, headers=h)).status_code == 404
