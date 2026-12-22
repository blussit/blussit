"""12-22 independent correctness review — fix group B (docs/MONEY_SINGLE_SOURCE.md §8).

  1  center profit: refunds subtract ONLY money that was inside earned (an overpayment settled by hand, or a cancelled prepaid
     booking paid back, never lowers profit; a true refund of a completed booking does)
  2  center profit: payroll pay is attributed to the BOOKING's center; a row with no center is `unallocated.captain_pay`;
     Σ rows + unallocated == `finance_picture.captain_pay()['accrued']`
  4  a custom-plan sale is recorded in the transaction that finalises the cart (a crash resumes and records it once)
  5  "No Refund Needed" on a custom-plan car refund hands the deduction back; a center's plan side nets wallet refunds like the company
  6  the per-wash value follows the NET price after a Razorpay refund
  7  the per-wash values of a pass always add up to the net price (cancel + rebook never drifts)
  8  the Outstanding Dues KPI uses the same set as `finance_picture.dues`
  9  society wallet credits are dated by the wash's `event_day`
  10 the franchise-share drill applies the supervisor scope BEFORE its limit
(item 3, the tax report, is pinned in tests/test_tax_money.py)
Local Mongo only; dates in 2018 so exact rupees can be asserted."""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services import center_profit as cp
from app.services import finance_picture as fp
from app.services import plan_money as pm
from app.services.kpi_service import KpiService
from app.services.payment_service import PaymentService
from app.utils.timezone import IST
from tests.factories import make_captain, make_service_center
from tests.test_center_profit import _entry, _pay
from tests.test_kpi_definitions import _b as _kpi_b

pytestmark = pytest.mark.asyncio

D = "2018-05-20"


def _b(center, number, customer="c", **kw) -> dict:
    kw.setdefault("sched", D)
    return _kpi_b(center, number, customer, **kw)


@pytest.fixture(autouse=True)
def _fresh():
    cp.clear_cache()
    fp.clear_cache()
    yield
    cp.clear_cache()
    fp.clear_cache()


async def _row(db, center, day=D):
    rep = await cp.center_profit(db, day, day, [center])
    return next(r for r in rep["rows"] if r["center_id"] == center), rep


# ------------------------------------------------------------------------------------------------------------ 1. refunds


async def test_a_refund_of_money_held_above_the_bill_never_lowers_profit(db, cleanup):
    """Failure A: the customer paid ₹500 online for a ₹400 bill; the ₹100 held above the bill is settled 'Refund Manually'."""
    c = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(c)}))
    cleanup.append(("bookings", {"service_center_id": c}))
    cleanup.append(("finance_entries", {"service_center_id": c}))
    await db.bookings.insert_one(_b(c, "RF-A", total=400.0, method="online", paid_online=500.0, amount_paid=400.0, refund_due_held_resolved=100.0))
    await db.finance_entries.insert_one(_entry(c, "Refund", 10000, entry_date=D, source="customer_refund", source_id=f"cr{ObjectId()}", locked=True))
    row, _ = await _row(db, c)
    assert row["earned"] == 400.0 and row["refunds"] == 0.0 and row["profit"] == 400.0
    assert row["refunds_cash"] == 100.0  # the cash view still shows the money that left (information only)


async def test_a_cancelled_prepaid_booking_paid_back_never_makes_profit_negative(db, cleanup):
    """Failure B: nothing was earned (cancelled); the manager pays the prepayment back."""
    c = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(c)}))
    cleanup.append(("bookings", {"service_center_id": c}))
    cleanup.append(("customer_paybacks", {"service_center_id": c}))
    await db.bookings.insert_one(_b(c, "RF-B", status="cancelled", total=300.0, method="online", paid_back_total=300.0))
    await db.customer_paybacks.insert_one({"service_center_id": c, "amount": 300.0, "wallet_amount": 0.0, "goodwill_amount": 0.0, "method": "cash",
                                           "created_at": datetime(2018, 5, 20, 9, tzinfo=IST), "customer_id": "c", "booking_id": "x", "key": f"pb:{ObjectId()}"})
    row, _ = await _row(db, c)
    assert row["earned"] == 0.0 and row["refunds"] == 0.0 and row["profit"] == 0.0 and row["refunds_cash"] == 300.0


async def test_a_true_refund_of_a_completed_booking_does_lower_profit(db, cleanup):
    c = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(c)}))
    cleanup.append(("bookings", {"service_center_id": c}))
    await db.bookings.insert_many([
        _b(c, "RF-C1", total=400.0, paid_back_total=150.0),                                              # goodwill payback on a washed booking
        _b(c, "RF-C2", total=500.0, payment_status="refunded", refunded_amount=500.0),                   # the whole payment refunded
    ])
    row, _ = await _row(db, c)
    assert row["earned"] == 900.0 and row["refunds"] == 650.0 and row["profit"] == 250.0
    drill = await cp.drill(db, "refunds", D, D, [c])
    assert round(sum(r["amount"] for r in drill), 2) == 650.0


# ------------------------------------------------------------------------------------------- 2. captain pay attribution


async def test_payroll_pay_follows_the_booking_center_and_headless_rows_are_unallocated(db, cleanup):
    a, b = await make_service_center(db), await make_service_center(db)
    for cid in (a, b):
        cleanup.append(("service_centers", {"_id": ObjectId(cid)}))
    cleanup.append(("bookings", {"service_center_id": {"$in": [a, b]}}))
    cap = str(ObjectId())
    res = await db.bookings.insert_one(_b(b, "AT-B1", total=1000.0, captain_pay_mode="payroll", commission_captain_id=cap))
    cleanup.append(("payroll_ledger", {"captain_id": cap}))
    await db.payroll_ledger.insert_many([
        # the captain's HOME center is A, but the job was center B's: the cost belongs where the revenue is
        _pay(a, cap, "commission", 40000, booking_id=str(res.inserted_id), event_day=D, entry_date=D),
        # a salary accrual with no booking uses the row's own center
        _pay(a, cap, "salary_accrual", 10000, event_day=D, entry_date=D),
        # no booking and no center at all: unallocated, never dropped
        _pay(None, cap, "allowance", 2500, event_day=D, entry_date=D),
    ])
    rep = await cp.center_profit(db, D, D, None)
    ra = next((r for r in rep["rows"] if r["center_id"] == a), None)
    rb = next(r for r in rep["rows"] if r["center_id"] == b)
    assert rb["captain_pay"] == 400.0 and ra["captain_pay"] == 100.0
    assert rep["unallocated"]["captain_pay"] == 25.0
    # the company figure Finance shows = Σ rows + unallocated (payroll part), one definition
    accrued = (await fp.captain_pay(db, D, D))["accrued"]
    assert accrued == round(sum(r["captain_pay"] for r in rep["rows"]) + rep["unallocated"]["captain_pay"], 2)
    # …and per center Finance agrees with the profit row
    assert (await fp.captain_pay(db, D, D, b))["accrued"] == 400.0
    # a scoped caller gets no unallocated block
    assert (await cp.center_profit(db, D, D, [b]))["unallocated"] is None


# ------------------------------------------------------------------------------------------------- 4. custom plan sale


async def test_a_custom_plan_sale_is_recorded_in_the_finalising_transaction(db, cleanup, monkeypatch):
    from app.schemas.custom_plan_schema import CustomPlanCreateRequest
    from app.services import money_events as me
    from app.services.custom_plan_service import CustomPlanService
    from app.services.plan_money import PlanMoney
    from tests.test_acid_plans_payments import _Boom
    from tests.test_feat_qa_custom_plans import _items, _mgr

    # build the fixture by hand (the pytest fixtures above are function-scoped imports)
    rig = await _make_rig(db, cleanup)
    await me.set_enabled(db, True, None)
    try:
        service = CustomPlanService(db)
        cart = await service.create(
            CustomPlanCreateRequest(customer_id=rig["customer"], cars=[{"vehicle_id": rig["car"], "items": _items(rig)}]),
            actor_id=rig["manager"], **_mgr(rig),
        )
        real = PlanMoney.sell

        async def boom(self, session, **kw):
            raise _Boom("crash writing the sale event")

        monkeypatch.setattr(PlanMoney, "sell", boom)
        with pytest.raises(_Boom):
            await service.mark_cash_paid(cart["id"], expected_revision=1, note=None, actor_id=rig["manager"], **_mgr(rig))
        doc = await db.custom_plans.find_one({"_id": ObjectId(cart["id"])})
        assert doc["status"] == "activating", "the cart must NOT turn active without its sale on the books"
        order_id = doc["payment"]["order_id"]
        assert await me.entity_events_of(db, "plan_sale", order_id) == []

        monkeypatch.setattr(PlanMoney, "sell", real)  # the stale-activation takeover resumes the same activation
        await service._activate_cars(
            doc, method="cash", actor_id=rig["manager"],
            sale={"order_id": ObjectId(order_id), "channel": "manager_cash", "actor": {"id": rig["manager"], "role": "manager"}},
        )
        done = await db.custom_plans.find_one({"_id": ObjectId(cart["id"])})
        assert done["status"] == "active"
        events = await me.entity_events_of(db, "plan_sale", order_id)
        assert len(events) == 1 and events[0]["kind"] == "sale"
        order = await db.payment_orders.find_one({"_id": ObjectId(order_id)})
        assert order["service_center_id"] == rig["center"] and order.get("tax_snapshot")
        # a second finaliser finds the cart already finalised and records nothing again
        await service._activate_cars(
            done, method="cash", actor_id=rig["manager"],
            sale={"order_id": ObjectId(order_id), "channel": "manager_cash", "actor": {"id": rig["manager"], "role": "manager"}},
        )
        assert len(await me.entity_events_of(db, "plan_sale", order_id)) == 1
        assert await db.customer_wallet_ledger.count_documents({"customer_id": rig["customer"]}) == 0
    finally:
        await me.set_enabled(db, False, None)
        await db.settings.delete_many({"key": me.SETTING_KEY})
        await db.settings_history.delete_many({"key": me.SETTING_KEY})
        me.clear_flag_cache(db)


async def _make_rig(db, cleanup):
    import itertools

    from tests.factories import get_hatchback_type_id, get_star_wash_service_id, make_customer, make_manager, make_vehicle

    center = await make_service_center(db)
    manager = await make_manager(db, center)
    customer = await make_customer(db, name="Fix3 Customer")
    hatch = await get_hatchback_type_id(db)
    car = await make_vehicle(db, customer, hatch, registration_number=f"MP09F3{next(itertools.count(1)):04d}{customer[-3:]}")
    star = await get_star_wash_service_id(db)
    for uid in (manager, customer):
        cleanup.append(("users", {"_id": ObjectId(uid)}))
    for coll, flt in (("vehicles", {"owner_id": customer}), ("custom_plans", {"customer_id": customer}), ("user_subscriptions", {"customer_id": customer}),
                      ("pass_claims", {"customer_id": customer}), ("bookings", {"customer_id": customer}), ("payment_orders", {"customer_id": customer}),
                      ("service_centers", {"_id": ObjectId(center)})):
        cleanup.append((coll, flt))
    await db.bookings.insert_one({"customer_id": customer, "service_center_id": center, "status": "completed", "is_deleted": False,
                                  "booking_number": f"BKF3{customer[-6:]}", "created_at": datetime.now(timezone.utc)})
    return {"center": center, "manager": manager, "customer": customer, "hatch": hatch, "car": car, "star": star}


# --------------------------------------------------------------------------------------- 5. plan money at center and company


async def test_no_refund_needed_on_a_custom_plan_car_hands_the_deduction_back(db, cleanup):
    from app.services.subscription_service import custom_plan_refunds

    cid = ObjectId()
    center = f"fx-center-{cid}"
    now = datetime.now(timezone.utc)
    await db.custom_plans.insert_one({
        "_id": cid, "customer_id": "cu", "service_center_id": center, "is_deleted": False, "status": "active",
        "cars": [{"vehicle_id": "v1", "status": "refunded", "refund": {"amount": 300, "at": now, "key": f"cp-refund:{cid}:v1"}}],
    })
    cleanup.append(("custom_plans", {"_id": cid}))
    row_id = f"refund_cp-refund:{cid}:v1"
    await db.payment_orders.insert_one({
        "_id": row_id, "kind": "refund_due", "purpose": "custom_plan", "customer_id": "cu", "custom_plan_id": str(cid), "service_center_id": center,
        "amount_paise": 30000, "status": "paid_attention", "refund_status": "due", "refund_key": f"cp-refund:{cid}:v1", "created_at": now, "resolved_at": None,
    })
    cleanup.append(("payment_orders", {"_id": row_id}))
    win_s, win_e = now - timedelta(days=1), now + timedelta(days=1)
    assert (await custom_plan_refunds(db, win_s, win_e, center))["amount"] == 300.0  # declared: deducted from plan money
    out = await PaymentService(db).resolve_attention(row_id, "admin-1", "customer did not want it", outcome=None)
    assert out["resolved"] is True
    assert (await custom_plan_refunds(db, win_s, win_e, center))["amount"] == 0.0, "No Refund Needed: nothing went back, the deduction is undone"
    car = (await db.custom_plans.find_one({"_id": cid}))["cars"][0]
    assert car["refund"]["waived"] is True
    # a second click finds the row resolved
    with pytest.raises(Exception):
        await PaymentService(db).resolve_attention(row_id, "admin-1", "again", outcome=None)


async def test_a_centers_plan_side_nets_custom_plan_wallet_refunds_like_the_company(db, cleanup):
    center = f"fx-plan-{ObjectId()}"
    now = datetime(2018, 5, 20, 12, tzinfo=IST)
    cid = ObjectId()
    await db.payment_orders.insert_one({
        "_id": ObjectId(), "purpose": "custom_plan", "kind": "cash", "status": "paid", "amount_paise": 100000, "paid_at": now, "created_at": now,
        "service_center_id": center, "custom_plan_id": str(cid), "test_tag": f"fx5{center}",
    })
    cleanup.append(("payment_orders", {"test_tag": f"fx5{center}"}))
    await db.custom_plans.insert_one({
        "_id": cid, "customer_id": "cu", "service_center_id": center, "is_deleted": False, "status": "active",
        "cars": [{"vehicle_id": "v1", "status": "refunded", "refund": {"amount": 200, "at": now, "key": f"k{cid}"}}],
    })
    cleanup.append(("custom_plans", {"_id": cid}))
    earned, received = await fp.plan_sides(db, D, D, center)
    assert earned == 1000.0 and received == 800.0, (earned, received)


# --------------------------------------------------------------------------------------------- 6 + 7. per-wash plan value


def _pass(price_paise: int, total: int, remaining: int) -> dict:
    return {"_id": ObjectId(), "cycle_price_paise": price_paise, "total_service_count": total, "remaining_service_count": remaining,
            "total_by_category": {}, "remaining_by_category": {}}


def test_per_wash_value_follows_the_net_price_after_a_razorpay_refund():
    sub = _pass(100000, 4, 4)
    assert pm.pool_wash_value_paise(sub, {"flat_count": 1}, refunded_paise=75000, live_value_paise=0) == 6250  # (₹1000 − ₹750) ÷ 4
    # nothing refunded: the usual quarter
    assert pm.pool_wash_value_paise(sub, {"flat_count": 1}, refunded_paise=0, live_value_paise=0) == 25000


def test_live_values_always_add_up_to_the_net_price_after_cancel_and_rebook():
    price = 100000
    # three washes spent in turn
    v1 = pm.pool_wash_value_paise(_pass(price, 3, 3), {"flat_count": 1}, live_value_paise=0)
    v2 = pm.pool_wash_value_paise(_pass(price, 3, 2), {"flat_count": 1}, live_value_paise=v1)
    v3 = pm.pool_wash_value_paise(_pass(price, 3, 1), {"flat_count": 1}, live_value_paise=v1 + v2)
    assert v1 + v2 + v3 == price
    # wash 1 is cancelled (its value leaves the live set) and the car books again: that booking is the LAST remaining wash, so it
    # takes whatever is left of the pool — the live values still add up to exactly the price (the old split gave ₹1,000.01)
    rebook = pm.pool_wash_value_paise(_pass(price, 3, 1), {"flat_count": 1}, live_value_paise=v2 + v3)
    assert v2 + v3 + rebook == price


async def test_wash_value_for_reads_the_refund_and_the_live_stamped_values(db, cleanup):
    sub = _pass(100000, 4, 4)
    sub["customer_id"] = "cu-fx6"
    await db.user_subscriptions.insert_one(sub)
    cleanup.append(("user_subscriptions", {"customer_id": "cu-fx6"}))
    sid = str(sub["_id"])
    await db.payment_orders.insert_one({"purpose": "subscription", "status": "paid", "subscription_id": sid, "subscription_ids": [sid],
                                        "amount_paise": 100000, "refunded_amount_paise": 75000, "paid_at": datetime.now(timezone.utc), "test_tag": "fx6"})
    cleanup.append(("payment_orders", {"test_tag": "fx6"}))
    assert await pm.wash_value_for(db, sub, {"flat_count": 1}) == 6250
    # one live wash already stamped ₹62.50 and one cancelled (never counts)
    await db.bookings.insert_many([
        {"subscription_id": sid, "status": "completed", "is_deleted": False, "plan_wash_value_paise": 6250, "booking_number": "FX6-1"},
        {"subscription_id": sid, "status": "cancelled", "is_deleted": False, "plan_wash_value_paise": 6250, "booking_number": "FX6-2"},
    ])
    cleanup.append(("bookings", {"booking_number": {"$in": ["FX6-1", "FX6-2"]}}))
    sub2 = {**sub, "remaining_service_count": 3}
    assert await pm.wash_value_for(db, sub2, {"flat_count": 1}) == 6250  # (25000 − 6250) ÷ 3


# --------------------------------------------------------------------------------------------------------- 8. dues KPI


async def test_the_dues_kpi_counts_the_same_bookings_as_finance_picture(db, cleanup):
    c = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(c)}))
    cleanup.append(("bookings", {"service_center_id": c}))
    await db.bookings.insert_many([
        _b(c, "DU-1", total=720.0, paid=False),
        _b(c, "DU-2", total=500.0, paid=False, payment_status="failed"),  # a completed booking can still owe with an odd stored status
        _b(c, "DU-3", total=300.0),
    ])
    kpi = await KpiService(db)._dues_snapshot({"service_center_id": c})
    pic = await fp.dues(db, c)
    assert kpi["amount"] == pic["amount"] == 1220.0 and kpi["count"] == pic["count"] == 2


# ---------------------------------------------------------------------------------------- 9. society wallet day basis


async def test_a_society_wallet_credit_is_dated_by_the_wash_day_not_the_posting_time(db, cleanup):
    a = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(a)}))
    cap = await make_captain(db, a)
    cleanup.append(("users", {"_id": ObjectId(cap)}))
    cleanup.append(("captain_wallets", {"captain_id": cap}))
    cleanup.append(("wallet_transactions", {"captain_id": cap}))
    # the wash is for 2018-05-20 but the captain marked it just after midnight (IST) on the 21st
    await db.wallet_transactions.insert_one({"captain_id": cap, "type": "credit", "amount": 30.0, "key": f"cp:soc:{ObjectId()}:a1",
                                             "created_at": datetime(2018, 5, 21, 0, 30, tzinfo=IST), "event_day": D, "balance_after": 30.0})
    on_day = await cp.center_profit(db, D, D, [a])
    next_day = await cp.center_profit(db, "2018-05-21", "2018-05-21", [a])
    assert next(r for r in on_day["rows"] if r["center_id"] == a)["captain_pay"] == 30.0
    assert next(r for r in next_day["rows"] if r["center_id"] == a)["captain_pay"] == 0.0
    cost = await fp.plan_wash_cost(db, D, D, a)
    assert next(x for x in cost["lines"] if x["key"] == "society_wash")["amount"] == 30.0
    assert next(x for x in (await fp.plan_wash_cost(db, "2018-05-21", "2018-05-21", a))["lines"] if x["key"] == "society_wash")["amount"] == 0.0
    # an older row without `event_day` falls back to the IST day it was posted
    await db.wallet_transactions.insert_one({"captain_id": cap, "type": "credit", "amount": 10.0, "key": f"cp:soc:{ObjectId()}:a1",
                                             "created_at": datetime(2018, 5, 22, 10, tzinfo=IST), "balance_after": 40.0})
    legacy = await cp.center_profit(db, "2018-05-22", "2018-05-22", [a])
    assert next(r for r in legacy["rows"] if r["center_id"] == a)["captain_pay"] == 10.0


# ------------------------------------------------------------------------------------------------ 10. drill scope first


async def test_the_franchise_drill_applies_the_scope_before_its_limit(db, cleanup):
    a, b = await make_service_center(db), await make_service_center(db)
    for cid in (a, b):
        cleanup.append(("service_centers", {"_id": ObjectId(cid)}))
    cleanup.append(("bookings", {"service_center_id": {"$in": [a, b]}}))
    # 12 bigger shares belong to center B; the one share of center A is the smallest — a limit applied BEFORE the scope would hide it
    await db.bookings.insert_many([_b(b, f"FR-B{i}", franchise_posted_paise=50000 + i) for i in range(12)] + [_b(a, "FR-A", franchise_posted_paise=100)])
    rows = await cp.drill(db, "franchise_share", D, D, [a], limit=5)
    assert [r["number"] for r in rows] == ["FR-A"]
