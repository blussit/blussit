"""Analytics "Earned" and Finance "Money Received" must reconcile to the paisa (founder, 2026-12-20: Analytics showed
₹4,949 for the day, Finance ₹5,025 — a ₹76 gap nobody could explain).

The two are different measures by design (billed value completed in the period vs money received, net of paybacks), so
they are not always equal — but every rupee of the difference must sit on a named line, and the Earned side must be the
very number Analytics shows. These tests pin both."""
import random
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services import finance_service
from app.services.kpi_service import KpiService, resolve_period
from app.services.payment_service import PaymentService
from app.services.revenue_ledger import LINE_KEYS, RevenueLedger
from app.utils.timezone import IST
from tests import test_feat_finance_helpers as fh
from tests import test_fix_core_helpers as h
from tests.factories import make_service_center
from tests.test_feat_finance_helpers import BASE, clean  # noqa: F401 — fixture

pytestmark = pytest.mark.asyncio

DAY = "2019-06-12"  # a day no other suite books into
OTHER = "2019-06-14"


def _sched(day: str, hour: int = 10) -> datetime:
    return datetime.strptime(day, "%Y-%m-%d").replace(hour=hour)  # naive IST wall clock, as scheduled_date is stored


def _closed(day: str, hour: int = 12) -> datetime:
    return datetime.strptime(day, "%Y-%m-%d").replace(hour=hour, tzinfo=IST)  # aware, as closed_at is written


def _b(center: str, n: str, **kw) -> dict:
    day = kw.pop("day", DAY)
    total = float(kw.pop("total"))
    paid_cash = float(kw.pop("cash", 0))
    paid_online = float(kw.pop("online", 0))
    wallet = float(kw.pop("wallet", 0))
    status = kw.pop("status", "completed")
    amount_paid = kw.pop("amount_paid", min(paid_cash + paid_online, max(0.0, total - wallet)))
    paid_status = kw.pop("payment_status", "paid" if amount_paid + wallet + 0.004 >= total else ("partially_paid" if amount_paid else "pending"))
    doc = {
        "service_center_id": center, "customer_id": str(ObjectId()), "booking_number": f"RC{n}{ObjectId()}", "status": status, "is_deleted": False,
        "created_at": _closed(day, 8), "scheduled_date": _sched(kw.pop("scheduled", day)),
        "total_amount": total, "wallet_applied": wallet, "amount_paid": amount_paid, "paid_cash": paid_cash, "paid_online": paid_online,
        "payment_status": paid_status, "payment_method": "cash" if paid_cash >= paid_online else "online", "captain_earning": 0.0,
    }
    if status == "completed":
        doc["closed_at"] = _closed(kw.pop("closed", day))
    doc.update(kw)
    return doc


async def _all_numbers(db, day_from=DAY, day_to=DAY, center=None):
    ledger = RevenueLedger(db)
    rec = await ledger.reconcile(day_from, day_to, center)
    s, e, ps, pe = resolve_period(None, day_from, day_to)
    ov = await KpiService(db).overview(s, e, ps, pe) if not center else await KpiService(db).manager_overview(center, s, e, ps, pe)
    return rec, ov["current"]["revenue"]


async def test_the_founders_screenshot_gap_is_two_named_lines(db, clean, cleanup):
    """3 completed washes 950 / 1800 / 2199 (= ₹4,949 on the Analytics drill-down). BK0230 was completed at ₹1,809
    cash and an admin then recorded a ₹9 discount: the bill is 1,800 but the by-method money still says 1,809. A ₹67
    prepayment for a visit later that day is in Finance's window but not completed. 4,949 + 9 + 67 = 5,025."""
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    cleanup.append(("bookings", {"service_center_id": center}))
    await db.bookings.insert_many([
        _b(center, "0231", total=950, cash=950),
        _b(center, "0230", total=1800, cash=1809, amount_paid=1800),  # the ₹9 on-the-spot discount recorded afterwards
        _b(center, "0224", total=2199, online=2199),
        _b(center, "PRE", total=399, online=67, status="assigned", amount_paid=67, payment_status="partially_paid"),
    ])
    finance_service.clear_cache()
    rec, analytics_revenue = await _all_numbers(db, center=center)
    assert analytics_revenue == 4949.0 and rec["earned"] == 4949.0
    assert rec["received_gross"] == 5025.0 and rec["received_net"] == 5025.0
    lines = {line["key"]: line for line in rec["lines"]}
    assert lines["above_bill"]["amount"] == 9.0 and lines["above_bill"]["count"] == 1
    assert lines["paid_ahead"]["amount"] == 67.0 and lines["paid_ahead"]["count"] == 1
    assert lines["wallet"]["amount"] == lines["not_collected"]["amount"] == lines["completed_off_day"]["amount"] == 0.0
    assert rec["unexplained"] == 0.0 and round(rec["earned"] + sum(x["amount"] for x in rec["lines"]), 2) == rec["received_gross"]
    # …and the drill-down names the booking behind the ₹9.
    rows = await RevenueLedger(db).drill("above_bill", DAY, DAY, center)
    assert [r["difference"] for r in rows] == [9.0] and rows[0]["booking_number"].startswith("RC0230")


async def test_finance_card_and_analytics_card_are_the_ledger_numbers(db, clean, cleanup):
    admin = await fh.admin_h(db)
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    cleanup.append(("bookings", {"service_center_id": center}))
    await db.bookings.insert_many([_b(center, "A", total=500, cash=500), _b(center, "B", total=300, online=300)])
    finance_service.clear_cache()
    async with h.client() as c:
        s = (await c.get(f"{BASE}/summary?from={DAY}&to={DAY}", headers=admin)).json()["data"]
        r = (await c.get(f"{BASE}/reconciliation?from={DAY}&to={DAY}", headers=admin)).json()["data"]
    rec, analytics = await _all_numbers(db)
    assert s["bookings_earning_paise"] == round(rec["received_net"] * 100) == 80000
    assert r["earned"] == analytics == 800.0 and r["unexplained"] == 0.0
    assert r["received_net"] == s["bookings_earning"] and all(line["amount"] == 0 for line in r["lines"])


async def test_every_line_kind_adds_up_exactly(db, clean, cleanup):
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    cleanup.append(("bookings", {"service_center_id": center}))
    await db.bookings.insert_many([
        _b(center, "OK", total=500, cash=500),
        _b(center, "WAL", total=400, cash=250, wallet=150),                                   # part paid from wallet credit
        _b(center, "DUE", total=600, cash=100, amount_paid=100, payment_status="partially_paid"),  # completed, 500 not collected
        _b(center, "PLAN", total=0, payment_method="subscription"),                            # plan-covered wash: ₹0
        _b(center, "TIP", total=620, cash=620),                                                # tip inside the total and the money
        _b(center, "OFF", total=300, cash=300, scheduled=OTHER),                               # completed today, scheduled another day
        _b(center, "LATER", total=250, cash=250, status="completed", closed=OTHER),            # scheduled today, completed later
        _b(center, "CXL", total=700, cash=700, status="cancelled"),                            # cancelled: neither side
        _b(center, "GONE", total=111, cash=111, is_deleted=True),                              # deleted: neither side
        _b(center, "ABOVE", total=1000, cash=1030, amount_paid=1000),                          # ₹30 recorded above the bill
    ])
    finance_service.clear_cache()
    rec, analytics_revenue = await _all_numbers(db, center=center)
    lines = {line["key"]: line["amount"] for line in rec["lines"]}
    assert lines == {"paid_ahead": 250.0, "completed_off_day": -300.0, "wallet": -150.0, "not_collected": -500.0, "above_bill": 30.0}
    assert rec["earned"] == analytics_revenue == 500 + 400 + 600 + 0 + 620 + 300 + 1000
    assert rec["unexplained"] == 0.0
    roll = await PaymentService(db).center_collections(center, "admin", None, DAY, DAY)
    assert round(roll["totals"]["net_collected"], 2) == rec["received_net"]


async def test_paybacks_are_the_only_step_between_gross_and_finance_net(db, clean, cleanup):
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    cleanup.append(("bookings", {"service_center_id": center}))
    await db.bookings.insert_many([_b(center, "A", total=500, cash=500)])
    finance_service.clear_cache()
    rec = await RevenueLedger(db).reconcile(DAY, DAY, center)
    roll = await PaymentService(db).center_collections(center, "admin", None, DAY, DAY)
    assert round(roll["totals"]["net_collected"], 2) == r_net(rec) == 500.0


def r_net(rec: dict) -> float:
    return round(rec["received_gross"] - rec["paid_back"], 2)


@pytest.mark.parametrize("seed", [1, 7, 42])
async def test_random_scenarios_always_reconcile(db, clean, cleanup, seed):
    """Seeded random books across two centers: for any mix, Earned == Analytics, Received == Finance, and the lines
    explain the difference exactly — all centers and each center alone."""
    rnd = random.Random(seed)
    centers = [await make_service_center(db), await make_service_center(db)]
    for c in centers:
        cleanup.append(("service_centers", {"_id": ObjectId(c)}))
        cleanup.append(("bookings", {"service_center_id": c}))
    docs = []
    for i in range(60):
        center = rnd.choice(centers)
        total = float(rnd.choice([0, 199, 349, 499, 799, 1299, 1809, 2199]))
        kind = rnd.choice(["paid_cash", "paid_online", "wallet", "due", "above", "future", "cancelled", "deleted", "off_day", "later", "tip"])
        kw: dict = {}
        if kind == "paid_cash":
            kw = {"cash": total}
        elif kind == "paid_online":
            kw = {"online": total}
        elif kind == "wallet":
            w = round(total * rnd.choice([0.25, 0.5]), 0)
            kw = {"wallet": w, "cash": total - w}
        elif kind == "due":
            part = round(total * rnd.choice([0, 0.4]), 0)
            kw = {"cash": part, "amount_paid": part, "payment_status": "partially_paid" if part else "pending"}
        elif kind == "above":
            kw = {"cash": total + rnd.choice([5, 9, 20]), "amount_paid": total}
        elif kind == "future":
            kw = {"status": rnd.choice(["pending", "assigned", "started"]), "online": round(total * 0.2), "amount_paid": round(total * 0.2), "payment_status": "partially_paid"}
        elif kind == "cancelled":
            kw = {"status": "cancelled", "cash": total}
        elif kind == "deleted":
            kw = {"cash": total, "is_deleted": True}
        elif kind == "off_day":
            kw = {"cash": total, "scheduled": OTHER}
        elif kind == "later":
            kw = {"cash": total, "closed": OTHER}
        elif kind == "tip":
            kw = {"cash": total + 30, "tip_amount": 30}
            total += 30
        docs.append(_b(center, f"R{i}", total=total, **kw))
    await db.bookings.insert_many(docs)
    finance_service.clear_cache()
    for scope in (None, centers[0], centers[1]):
        rec, analytics_revenue = await _all_numbers(db, center=scope)
        assert rec["earned"] == analytics_revenue
        assert rec["unexplained"] == 0.0, rec
        assert round(rec["earned"] + sum(x["amount"] for x in rec["lines"]), 2) == rec["received_gross"]
        if scope:
            roll = await PaymentService(db).center_collections(scope, "admin", None, DAY, DAY)
            assert round(roll["totals"]["net_collected"], 2) == rec["received_net"]
        assert {x["key"] for x in rec["lines"]} == set(LINE_KEYS)


async def test_reconciliation_route_is_admin_or_finance_only(db, clean):
    async with h.client() as c:
        assert (await c.get(f"{BASE}/reconciliation?from={DAY}&to={DAY}")).status_code in (401, 403)


# ------------------------------------------------ the source: a discount after payment keeps received == the bill


async def _discount_after_payment(db, center, number, **kw):
    """A completed ₹1,809 job whose ₹9 on-the-spot discount is recorded afterwards, through the one money step every
    discount path uses. Returns (booking_id, wallet ledger rows for it)."""
    from app.services.money_service import MoneyService

    gateway = kw.pop("gateway", False)
    doc = _b(center, number, total=1809, **kw)
    doc["total_amount"] = 1809.0
    inserted = await db.bookings.insert_one(doc)
    if gateway:  # online money that really came through Razorpay (a paid order names the booking)
        await db.payment_orders.insert_one({"purpose": "booking", "kind": "link", "status": "paid", "booking_id": str(inserted.inserted_id),
                                            "amount_paise": 180900, "created_at": datetime.now(timezone.utc), "test_tag": str(inserted.inserted_id)})
    before = await db.bookings.find_one({"_id": inserted.inserted_id})
    after = {**before, "total_amount": 1800.0}
    res = await MoneyService(db).settle_after_discount(before, after, discount_drop=9.0, actor={"id": "admin1", "role": "admin"}, reason="on the spot")
    await db.bookings.update_one({"_id": before["_id"]}, {"$set": {**res["fields"], "total_amount": 1800.0}})
    wallet = await db.customer_wallet_ledger.count_documents({"booking_id": str(before["_id"])})
    return str(before["_id"]), wallet


@pytest.mark.parametrize("case", ["captain_holds_cash", "cash_handed_in", "manager_done", "paid_online", "staff_typed_online"])
async def test_a_discount_after_payment_never_leaves_phantom_received_money(db, clean, cleanup, case):
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    cleanup.append(("bookings", {"service_center_id": center}))
    cleanup.append(("customer_wallet_ledger", {}))
    captain = str(ObjectId())
    if case == "captain_holds_cash":
        kw = {"cash": 1809, "captain_id": captain, "captain_cash_collected": 1809}
    elif case == "cash_handed_in":
        kw = {"cash": 1809, "captain_id": captain, "captain_cash_collected": 1809, "captain_cash_returned": 1809}
    elif case == "manager_done":
        kw = {"cash": 1809, "completed_by_role": "manager", "completed_by_actor_role": "manager"}
    elif case == "paid_online":
        kw = {"online": 1809, "captain_id": captain, "payment_method": "online", "gateway": True}
    else:  # staff_typed_online: no paid gateway order — the figure was only typed by staff, nobody really received it
        kw = {"online": 1809, "captain_id": captain, "payment_method": "online"}
    booking_id, wallet_rows = await _discount_after_payment(db, center, case, **kw)
    b = await db.bookings.find_one({"_id": ObjectId(booking_id)})
    assert wallet_rows == 0, "a discount never credits the customer's wallet"
    assert round((b.get("paid_cash") or 0) + (b.get("paid_online") or 0), 2) == 1800.0 == b["amount_paid"]
    rec = await RevenueLedger(db).reconcile(DAY, DAY, center)
    assert {x["key"]: x["amount"] for x in rec["lines"]}["above_bill"] == 0.0 and rec["unexplained"] == 0.0
    assert rec["earned"] == rec["received_gross"] == 1800.0
    if case == "paid_online":
        assert b.get("refund_due_amount") == 9.0  # online money really arrived: a refund to settle by hand, never the wallet
    else:
        assert not b.get("refund_due_amount")
    if case == "captain_holds_cash":
        assert b["captain_cash_collected"] == 1800.0


# ------------------------------------------------ repair of bookings already in the phantom state


async def _repair_rig(db, cleanup, **extra):
    from app.services.captain_cash_reconcile_service import CaptainCashReconcileService

    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    cleanup.append(("bookings", {"service_center_id": center}))
    cleanup.append(("customer_wallet_ledger", {}))
    doc = _b(center, "FIX", total=1800, cash=1809, amount_paid=1800, completed_by_role="manager", completed_by_actor_role="admin", **extra)
    bid = (await db.bookings.insert_one(doc)).inserted_id
    return center, str(bid), CaptainCashReconcileService(db)


async def test_repair_lists_and_fixes_received_above_the_bill_and_the_ledger_goes_to_zero(db, clean, cleanup):
    center, bid, svc = await _repair_rig(db, cleanup)
    before = await RevenueLedger(db).reconcile(DAY, DAY, center)
    assert {x["key"]: x["amount"] for x in before["lines"]}["above_bill"] == 9.0
    preview = await svc.preview(center_id=center, days=20000)
    assert [r["booking_id"] for r in preview["fixable"]] == [bid] and preview["fixable"][0]["kind"] == "received_above_bill"
    assert preview["fixable"][0]["difference"] == 9.0 and not preview["needs_decision"]
    res = await svc.apply([bid], {"id": "admin1", "role": "admin"})
    assert [f["booking_id"] for f in res["fixed"]] == [bid]
    b = await db.bookings.find_one({"_id": ObjectId(bid)})
    assert b["paid_cash"] == 1800.0 and b["amount_paid"] == 1800.0 and b["total_amount"] == 1800.0
    assert await db.customer_wallet_ledger.count_documents({"booking_id": bid}) == 0
    after = await RevenueLedger(db).reconcile(DAY, DAY, center)
    assert {x["key"]: x["amount"] for x in after["lines"]}["above_bill"] == 0.0 and after["earned"] == after["received_gross"]
    assert (await db.audit_logs.count_documents({"action": "RECEIVED_RECONCILED", "target_id": bid})) == 1
    # idempotent: a second apply changes nothing
    again = await svc.apply([bid], {"id": "admin1", "role": "admin"})
    assert not again["fixed"] and await db.bookings.find_one({"_id": ObjectId(bid)}, {"paid_cash": 1}) == {"_id": ObjectId(bid), "paid_cash": 1800.0}


async def test_repair_leaves_wallet_online_and_refund_cases_for_a_decision(db, clean, cleanup):
    center, bid, svc = await _repair_rig(db, cleanup)
    # (a) the customer still has wallet money for it (the credit is only "already credited" while it is really in the wallet)
    cid = str((await db.bookings.find_one({"_id": ObjectId(bid)})).get("customer_id") or "c")
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"customer_id": cid}})
    await db.customer_wallet_ledger.insert_one({"booking_id": bid, "key": f"price:{bid}:1", "amount": 9.0, "customer_id": cid})
    await db.customer_wallets.update_one({"customer_id": cid}, {"$set": {"customer_id": cid, "balance": 9.0}}, upsert=True)
    cleanup.append(("customer_wallets", {"customer_id": cid}))
    preview = await svc.preview(center_id=center, days=20000)
    assert not preview["fixable"] and preview["needs_decision"][0]["reason"] == "wallet_credited"
    assert "Still Has ₹9 In Their Wallet" in preview["needs_decision"][0]["reason_text"]
    # …and once the admin took it back (balance 0) the same booking is a plain fix again
    await db.customer_wallets.update_one({"customer_id": cid}, {"$set": {"balance": 0.0}})
    assert [r["booking_id"] for r in (await svc.preview(center_id=center, days=20000))["fixable"]] == [bid]
    await db.customer_wallet_ledger.delete_many({"booking_id": bid})
    # (b) a refund is already marked due
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"refund_due_amount": 9.0}})
    assert (await svc.preview(center_id=center, days=20000))["needs_decision"][0]["reason"] == "refund_due"
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$unset": {"refund_due_amount": ""}, "$set": {"paid_cash": 0.0, "paid_online": 1809.0}})
    # (c) the extra is online money: typed by staff (no gateway payment) → lower it in Needs Review; a paid gateway order → a refund to decide
    assert (await svc.preview(center_id=center, days=20000))["needs_decision"][0]["reason"] == "online_typed"
    await db.payment_orders.insert_one({"purpose": "booking", "status": "paid", "booking_id": bid, "amount_paise": 180900, "test_tag": bid})
    try:
        assert (await svc.preview(center_id=center, days=20000))["needs_decision"][0]["reason"] == "online_surplus"
    finally:
        await db.payment_orders.delete_many({"test_tag": bid})
    res = await svc.apply([bid], {"id": "admin1", "role": "admin"})
    assert not res["fixed"] and res["needs_decision"] and (await db.bookings.find_one({"_id": ObjectId(bid)}))["paid_online"] == 1809.0
