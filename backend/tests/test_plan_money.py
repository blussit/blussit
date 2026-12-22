"""PlanMoney (money programme, wave 2, worker P — docs/MONEY_SINGLE_SOURCE.md §8): plans on the single-writer pattern.

  * every sale (manager cash, online, auto-pay cycle, custom cart) = ONE transaction that writes the pass, the order row, the
    coupon use AND one keyed entity event; a crash at the event rolls the whole sale back; a replay changes nothing;
  * the selling CENTER is stamped (manager: his; self-serve: the customer's home center; unknown → left empty);
  * refunds are APPENDED to `refund_history` (a second refund never overwrites the first), once per refund id, and the running
    total stays in `refunded_amount_paise`; every refund has its keyed event;
  * cancel / upgrade write their history event in the same transaction as the status change;
  * a plan wash is spent INSIDE the booking's own transaction — a crash leaves no free wash — and carries a staff-only
    `plan_wash_value_paise` whose values add up to the pass's price exactly;
  * `finance_picture.plan_unused_washes` names the prepaid washes still to deliver; nothing here ever credits a customer wallet.

Local Mongo only; the Razorpay client is stubbed (see test_acid_plans_payments)."""
import pytest
from bson import ObjectId

from app.core.exceptions import BadRequestException
from app.schemas.subscription_schema import SubscribeRequest
from app.services import money_events as me
from app.services import plan_money as pm
from app.services.booking_service import BookingService, _redact_financials
from app.services.payment_service import PaymentService
from app.services.plan_money import PlanMoney
from app.services.subscription_service import UserSubscriptionService
from app.utils.timezone import now_ist
from tests import test_feat_booking_helpers as fb
from tests.test_acid_plans_payments import _Boom, _payload, gateway, rig  # noqa: F401 — fixtures
from tests.test_feat_booking_plans import _custom_pass, _req
from tests.test_money_agreement import _leave_no_adjustment_rows_behind, _leave_no_bookings_behind, _no_staff_throttle  # noqa: F401
from tests.test_money_events import ledger_on  # noqa: F401 — the switch fixture
from tests.test_rebook_replay import _request as _combo_request, rig as combo_rig  # noqa: F401 — a combo + a customer
from tests.factories import make_service_center

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def _leave_no_plan_orders_behind(db):
    """The shared session database: paid subscription orders left here make Analytics' plan revenue (tests/test_scale_parity) read
    money no fixture of that file knows about. Remove the orders (and passes) a test here created."""
    orders = {d["_id"] async for d in db.payment_orders.find({}, {"_id": 1})}
    passes = {d["_id"] async for d in db.user_subscriptions.find({}, {"_id": 1})}
    yield
    await db.payment_orders.delete_many({"_id": {"$nin": list(orders)}})
    await db.user_subscriptions.delete_many({"_id": {"$nin": list(passes)}})


async def _events(db, entity_id, entity_type="plan_sale"):
    return await me.entity_events_of(db, entity_type, entity_id)


# ---------------------------------------------------------------- the per-wash split (pure)


def _sub(price_paise, total, **kw):
    return {"cycle_price_paise": price_paise, "total_service_count": total, "remaining_service_count": total, **kw}


def _spend(sub, consumption):
    """What the booking transaction does: value from the state BEFORE the spend, then the counters move."""
    value = pm.wash_value_paise(sub, consumption)
    spent = sum(pm.consumption_by_group(consumption).values())
    after = {**sub, "remaining_service_count": sub["remaining_service_count"] - spent}
    if "by_service" in consumption:
        after["remaining_by_service"] = {k: int(v) - int(consumption["by_service"].get(k, 0)) for k, v in (sub.get("remaining_by_service") or {}).items()}
    return value, after


async def test_flat_pass_values_add_up_to_the_price_exactly():
    # ₹1,000.00 over 3 washes does not divide: the wash that EMPTIES the pass takes the odd paisa
    sub = _sub(100000, 3)
    got = []
    for _ in range(3):
        value, sub = _spend(sub, {"flat_count": 1})
        got.append(value)
    assert got == [33333, 33333, 33334] and sum(got) == 100000
    # the booking that spends two washes at once gets two units
    value, _ = _spend(_sub(139600, 4), {"flat_count": 2})
    assert value == 69800


async def test_custom_pass_values_follow_the_locked_per_wash_prices_in_any_order():
    base = {"total_by_service": {"a": 2, "b": 1}, "remaining_by_service": {"a": 2, "b": 1}, "unit_prices": {"a": 100.0, "b": 300.0}}
    for order in ([("a",), ("a",), ("b",)], [("b",), ("a",), ("a",)], [("a",), ("b",), ("a",)]):
        sub = _sub(70003, 3, **base)  # 70003 forces a rounding remainder
        values = []
        for (sid,) in order:
            value, sub = _spend(sub, {"by_service": {sid: 1}})
            values.append(value)
        assert sum(values) == 70003, (order, values)
        assert all(v > 0 for v in values)


async def test_a_wash_given_back_and_spent_again_gets_the_same_value():
    sub = _sub(100000, 3)
    first, after_first = _spend(sub, {"flat_count": 1})
    # cancelled → the counter goes back → the next booking sees the same state → the same value (no drift, nothing stored)
    again, _ = _spend(sub, {"flat_count": 1})
    assert first == again == 33333 and after_first["remaining_service_count"] == 2


async def test_society_passes_recognise_nothing_here_and_unknown_price_is_zero():
    assert pm.wash_value_paise({**_sub(100000, 3), "society_id": "s1"}, {"flat_count": 1}) == 0
    assert pm.wash_value_paise({"total_service_count": 3, "remaining_service_count": 3}, {"flat_count": 1}) == 0
    assert pm.unused_value_paise({**_sub(100000, 4), "remaining_service_count": 1}) == 25000
    assert pm.unused_value_paise({**_sub(100000, 4), "society_id": "s1"}) == 0


# ---------------------------------------------------------------- sell


async def test_cash_sale_writes_the_pass_the_order_the_event_and_the_center_together(rig, db, cleanup, ledger_on):
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    plan = await db.subscription_plans.find_one({"_id": ObjectId(rig["plan_id"])})
    out = await PaymentService(db)._grant_cash_subscription("mgr-1", rig["customer_id"], plan, _payload(), 1500.0, 100.0, None, 1400.0, actor_center_id=center)
    sub_id = out["subscription"]["id"]
    order = await db.payment_orders.find_one({"_id": f"subcash_{sub_id}"})
    assert order["service_center_id"] == center  # the selling center is on the ledger row itself
    events = await _events(db, f"subcash_{sub_id}")
    assert len(events) == 1 and events[0]["kind"] == "sale" and events[0]["amount_paise"] == 140000 and events[0]["key"] == f"plan_sale:subcash_{sub_id}"
    assert events[0]["center_id"] == center and events[0]["detail"]["discount_paise"] == 10000
    sub = await db.user_subscriptions.find_one({"_id": ObjectId(sub_id)})
    assert sub["cycle_price_paise"] == 140000 and sub["sale_center_id"] == center
    assert await db.customer_wallet_ledger.count_documents({"customer_id": rig["customer_id"]}) == 0  # never a wallet movement


async def test_replaying_a_sale_adds_no_second_event(rig, db, ledger_on):
    plan = await db.subscription_plans.find_one({"_id": ObjectId(rig["plan_id"])})
    out = await PaymentService(db)._grant_cash_subscription("mgr-1", rig["customer_id"], plan, _payload(), 1500.0, 0.0, None, 1500.0)
    order_id = f"subcash_{out['subscription']['id']}"
    again = await PlanMoney(db).sell(None, order_id=order_id, customer_id=rig["customer_id"], amount_paise=150000, channel="manager_cash")
    assert again["event"] is False
    assert len(await _events(db, order_id)) == 1


async def test_a_crash_at_the_event_takes_the_whole_sale_back(rig, db, monkeypatch, ledger_on):
    plan = await db.subscription_plans.find_one({"_id": ObjectId(rig["plan_id"])})

    async def boom(*a, **kw):
        raise _Boom("crash writing the event")

    monkeypatch.setattr(me, "record_entity_event", boom)
    with pytest.raises(_Boom):
        await PaymentService(db)._grant_cash_subscription("mgr-1", rig["customer_id"], plan, _payload(), 1500.0, 0.0, None, 1500.0)
    assert await db.user_subscriptions.count_documents({"customer_id": rig["customer_id"]}) == 0
    assert await db.payment_orders.count_documents({"customer_id": rig["customer_id"]}) == 0
    monkeypatch.undo()
    # ...and the same sale simply works afterwards
    await PaymentService(db)._grant_cash_subscription("mgr-1", rig["customer_id"], plan, _payload(), 1500.0, 0.0, None, 1500.0)
    assert await db.user_subscriptions.count_documents({"customer_id": rig["customer_id"]}) == 1


async def test_self_serve_sale_is_stamped_with_the_customers_home_center(rig, db, cleanup, gateway, ledger_on):
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    await db.users.update_one({"_id": ObjectId(rig["customer_id"])}, {"$set": {"home_center_id": center}})
    order = {"_id": ObjectId(), "customer_id": rig["customer_id"], "purpose": "subscription", "kind": "link", "plan_id": rig["plan_id"],
             "vehicle_type": rig["hatchback"], "priced_vehicle_type": rig["hatchback"], "amount_paise": 149900, "base_amount_paise": 149900,
             "currency": "INR", "status": "paid", "paid_at": now_ist(), "created_at": now_ist()}
    await db.payment_orders.insert_one(order)
    svc = PaymentService(db)
    got = await svc._activate_order_subscription(order)
    assert got is not None
    row = await db.payment_orders.find_one({"_id": order["_id"]})
    assert row["service_center_id"] == center and row["subscription_id"]
    events = await _events(db, order["_id"])
    assert len(events) == 1 and events[0]["center_id"] == center and events[0]["amount_paise"] == 149900
    sub = await db.user_subscriptions.find_one({"customer_id": rig["customer_id"]})
    assert sub["sale_center_id"] == center


async def test_unknown_home_center_leaves_the_sale_not_assigned(rig, db, ledger_on):
    plan = await db.subscription_plans.find_one({"_id": ObjectId(rig["plan_id"])})
    out = await PaymentService(db)._grant_cash_subscription("mgr-1", rig["customer_id"], plan, _payload(), 1500.0, 0.0, None, 1500.0)
    order = await db.payment_orders.find_one({"_id": f"subcash_{out['subscription']['id']}"})
    assert not order.get("service_center_id")
    assert (await _events(db, order["_id"]))[0]["center_id"] is None


# ---------------------------------------------------------------- refund


async def _paid_order(db, customer_id, plan_id, *, amount_paise=100000, payment_id="pay_x1"):
    order = {"_id": ObjectId(), "customer_id": customer_id, "purpose": "subscription", "kind": "link", "plan_id": plan_id,
             "amount_paise": amount_paise, "currency": "INR", "status": "paid", "razorpay_payment_id": payment_id,
             "paid_at": now_ist(), "created_at": now_ist()}
    await db.payment_orders.insert_one(order)
    return order


async def test_a_second_refund_is_appended_never_overwritten(rig, db, ledger_on):
    order = await _paid_order(db, rig["customer_id"], rig["plan_id"])
    money = PlanMoney(db)
    await money.sell(None, order_id=order["_id"], customer_id=rig["customer_id"], amount_paise=100000, channel="online")
    first = await money.refund(order, 30000, refund_id="rf1", via="webhook")
    second = await money.refund(order, 20000, refund_id="rf2", via="webhook")
    assert first["refunded_amount_paise"] == 30000 and second["refunded_amount_paise"] == 50000
    row = await db.payment_orders.find_one({"_id": order["_id"]})
    assert [(h["refund_id"], h["amount_paise"]) for h in row["refund_history"]] == [("rf1", 30000), ("rf2", 20000)]  # history kept
    assert row["refunded_amount_paise"] == 50000 and row.get("refund_status") != "refunded"
    # the same refund id twice adds nothing
    assert await money.refund(order, 30000, refund_id="rf1", via="webhook") is None
    assert (await db.payment_orders.find_one({"_id": order["_id"]}))["refunded_amount_paise"] == 50000
    # the rest comes back → fully refunded; the entity balance returns to zero
    await money.refund(order, 50000, refund_id="rf3", via="webhook")
    row = await db.payment_orders.find_one({"_id": order["_id"]})
    assert row["refund_status"] == "refunded" and len(row["refund_history"]) == 3
    events = await _events(db, order["_id"])
    assert [e["kind"] for e in events] == ["sale", "refund", "refund", "refund"]
    assert me.entity_balance(events)["total_paise"] == 0


async def test_a_gateway_refund_through_the_payment_service_keeps_the_history(rig, db, ledger_on):
    order = await _paid_order(db, rig["customer_id"], rig["plan_id"], payment_id="pay_hist")
    svc = PaymentService(db)
    assert await svc.record_refund("pay_hist", 10000, refund_id="rfA", via="webhook") == "refunded"
    assert await svc.record_refund("pay_hist", 15000, refund_id="rfB", via="webhook") == "refunded"
    assert await svc.record_refund("pay_hist", 15000, refund_id="rfB", via="webhook") == "duplicate_refund"
    row = await db.payment_orders.find_one({"_id": order["_id"]})
    assert row["refunded_amount_paise"] == 25000 and [h["refund_id"] for h in row["refund_history"]] == ["rfA", "rfB"]
    assert len(await _events(db, order["_id"])) == 2
    assert await db.customer_wallet_ledger.count_documents({"customer_id": rig["customer_id"]}) == 0


async def test_a_refund_crash_leaves_the_order_untouched_and_retries_once(rig, db, monkeypatch, ledger_on):
    order = await _paid_order(db, rig["customer_id"], rig["plan_id"])

    async def boom(*a, **kw):
        raise _Boom("crash writing the refund event")

    monkeypatch.setattr(me, "record_entity_event", boom)
    with pytest.raises(_Boom):
        await PlanMoney(db).refund(order, 40000, refund_id="rf9", via="webhook")
    row = await db.payment_orders.find_one({"_id": order["_id"]})
    assert not row.get("refunded_amount_paise") and not row.get("refund_history") and not row.get("refund_ids")
    monkeypatch.undo()
    assert (await PlanMoney(db).refund(order, 40000, refund_id="rf9", via="webhook"))["refunded_amount_paise"] == 40000


# ---------------------------------------------------------------- cancel / upgrade


async def test_cancel_writes_its_event_in_the_same_transaction(rig, db):
    await me.set_enabled(db, True, None)
    try:
        svc = UserSubscriptionService(db)
        sub = await svc.subscribe(rig["customer_id"], SubscribeRequest(plan_id=rig["plan_id"], vehicle_type=rig["hatchback"]))
        await svc.cancel(rig["customer_id"], sub["id"])
        assert (await db.user_subscriptions.find_one({"_id": ObjectId(sub["id"])}))["status"] == "cancelled"
        events = await me.entity_events_of(db, "plan_sale", f"sub:{sub['id']}")
        assert len(events) == 1 and events[0]["kind"] == "cancel" and events[0]["amount_paise"] == 0
        assert events[0]["detail"]["washes_left"] >= 0
        assert await db.customer_wallet_ledger.count_documents({"customer_id": rig["customer_id"]}) == 0
    finally:
        await me.set_enabled(db, False, None)
        await db.settings.delete_many({"key": me.SETTING_KEY})
        me.clear_flag_cache(db)


# ---------------------------------------------------------------- consume (inside the booking transaction)


async def test_a_plan_wash_is_spent_in_the_bookings_own_transaction_and_carries_its_value(db):
    s = await fb.rig(db)
    cp = await _custom_pass(db, s)
    customer = await db.users.find_one({"_id": ObjectId(s["cu"]["id"])})
    sub_before = await db.user_subscriptions.find_one({"_id": ObjectId(cp["pass_a"])})
    from app.schemas.booking_schema import QuickBookingLine

    line = QuickBookingLine(vehicle_type=cp["hatch"], vehicle_id=cp["car_a"], subscription_id=cp["pass_a"], service_ids=[cp["svc"]["star-wash"]])
    out = await BookingService(db).create_quick_booking(_req(s, line, s["keys"][0]), customer=customer, source="app")
    booking = await fb.doc(db, out["bookings"][0]["id"])
    sub_after = await db.user_subscriptions.find_one({"_id": ObjectId(cp["pass_a"])})
    assert sub_after["remaining_service_count"] == sub_before["remaining_service_count"] - 1
    # the value is the pass's price split by its locked per-wash prices, computed once at consumption
    expected = pm.wash_value_paise(sub_before, {"by_service": {cp["svc"]["star-wash"]: 1}})
    assert booking["plan_wash_value_paise"] == expected > 0
    assert "plan_wash_value_paise" not in _redact_financials(dict(booking), "customer")
    assert "plan_wash_value_paise" not in _redact_financials(dict(booking), "captain")
    assert "plan_wash_value_paise" in _redact_financials(dict(booking), "manager")


async def test_a_crash_after_the_spend_leaves_no_booking_and_no_free_wash(db, monkeypatch):
    s = await fb.rig(db)
    cp = await _custom_pass(db, s)
    customer = await db.users.find_one({"_id": ObjectId(s["cu"]["id"])})
    before = await db.user_subscriptions.find_one({"_id": ObjectId(cp["pass_a"])})
    from app.schemas.booking_schema import QuickBookingLine

    line = QuickBookingLine(vehicle_type=cp["hatch"], vehicle_id=cp["car_a"], subscription_id=cp["pass_a"], service_ids=[cp["svc"]["star-wash"]])
    real_consume = PlanMoney.consume

    async def consume_then_crash(self, *a, **kw):
        await real_consume(self, *a, **kw)
        raise _Boom("crash right after the wash was deducted")

    monkeypatch.setattr(PlanMoney, "consume", consume_then_crash)
    with pytest.raises(_Boom):
        await BookingService(db).create_quick_booking(_req(s, line, s["keys"][0]), customer=customer, source="app")
    monkeypatch.undo()
    after = await db.user_subscriptions.find_one({"_id": ObjectId(cp["pass_a"])})
    assert after["remaining_service_count"] == before["remaining_service_count"]  # the deduction was rolled back with the booking
    assert after.get("remaining_by_service") == before.get("remaining_by_service")
    assert await db.bookings.count_documents({"customer_id": s["cu"]["id"], "subscription_id": cp["pass_a"]}) == 0
    # and the same booking goes through afterwards, spending exactly one wash
    await BookingService(db).create_quick_booking(_req(s, line, s["keys"][0]), customer=customer, source="app")
    assert (await db.user_subscriptions.find_one({"_id": ObjectId(cp["pass_a"])}))["remaining_service_count"] == before["remaining_service_count"] - 1


async def test_the_last_wash_is_refused_inside_the_transaction(rig, db):
    """Two spends of the last wash: the loser is refused and nothing half-happens (the optimistic guard, now inside the txn)."""
    from app.schemas.subscription_schema import SubscribeRequest as SR
    from tests.factories import make_subscription_plan

    plan_id = await make_subscription_plan(db, vehicle_types=[], total_service_count=1)
    svc = UserSubscriptionService(db)
    sub = await svc.subscribe(rig["customer_id"], SR(plan_id=plan_id))
    consumption = await svc.plan_consumption(sub["id"], "v", [{"id": "svc", "category_id": None}], rig["customer_id"])
    first = await PlanMoney(db).consume(sub["id"], consumption)
    assert "plan_wash_value_paise" in first
    with pytest.raises(BadRequestException):
        await PlanMoney(db).consume(sub["id"], consumption)
    assert (await db.user_subscriptions.find_one({"_id": ObjectId(sub["id"])}))["remaining_service_count"] == 0
    await db.subscription_plans.delete_many({"_id": ObjectId(plan_id)})


# ---------------------------------------------------------------- the information line


async def test_unused_plan_washes_is_an_information_line_per_selling_center(rig, db, cleanup, ledger_on):
    from app.services import finance_picture

    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    plan = await db.subscription_plans.find_one({"_id": ObjectId(rig["plan_id"])})
    out = await PaymentService(db)._grant_cash_subscription("mgr-1", rig["customer_id"], plan, _payload(), 1200.0, 0.0, None, 1200.0, actor_center_id=center)
    sub = await db.user_subscriptions.find_one({"_id": ObjectId(out["subscription"]["id"])})
    total = int(sub["total_service_count"])
    line = await finance_picture.plan_unused_washes(db, center)
    assert line["info"] is True and line["passes"] == 1 and line["washes"] == total
    assert line["value"] == pytest.approx(pm.unused_value_paise(sub) / 100)
    assert line["by_center"][0]["center_id"] == center
    # a company-wide read names the same pass; and it is NOT inside any total
    assert (await finance_picture.plan_unused_washes(db))["passes"] >= 1


# ---------------------------------------------------------------- combos (one booking, one price, components recorded)


async def test_a_combo_booking_records_its_components_for_the_revenue_split(combo_rig, db):
    created = await BookingService(db).create_booking(
        combo_rig["customer_id"], _combo_request(combo_rig, combo_id=combo_rig["combo_id"]), _skip_verification_gate=True,
    )
    stored = await db.bookings.find_one({"_id": ObjectId(created["id"])})
    assert stored["subtotal"] == 777.0 and stored["combo_id"] == combo_rig["combo_id"]  # the bundle's own price
    comps = stored["combo_components"]
    assert [c["service_id"] for c in comps] == stored["service_ids"] and all(c["list_paise"] >= 0 and c["name"] for c in comps)
    assert "combo_components" not in _redact_financials(dict(stored), "customer")
    assert "combo_components" not in _redact_financials(dict(stored), "captain")
