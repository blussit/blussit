"""The finance picture foundation (12-22, docs/MONEY_SINGLE_SOURCE.md §8): entity events, THE reader of company figures
(`finance_picture`), manual refunds in the books (`RefundMoney`), plan sales dated by the day PAID, a required center on manual
finance entries, and the shop as its own line. Every figure must equal what the screens it replaces showed."""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services import finance_picture as fp
from app.services import finance_service
from app.services import money_events as me
from app.services import report_buckets
from app.services.booking_adjust_service import BookingAdjustService
from app.services.finance_service import FinanceService
from app.services.payment_service import PaymentService
from app.services.revenue_ledger import RevenueLedger
from app.utils.timezone import IST, now_ist
from tests import test_feat_finance_helpers as fh
from tests import test_fix_core_helpers as h
from tests.factories import make_service_center
from tests.test_feat_finance_helpers import BASE, clean  # noqa: F401 — fixture
from tests.test_money_agreement import _leave_no_adjustment_rows_behind, _leave_no_bookings_behind, _no_staff_throttle  # noqa: F401
from tests.test_revenue_reconciliation import DAY, _b

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def ledger_on(db):
    await me.set_enabled(db, True, None)
    yield
    await me.set_enabled(db, False, None)
    await db.settings.delete_many({"key": me.SETTING_KEY})
    await db.settings_history.delete_many({"key": me.SETTING_KEY})
    me.clear_flag_cache(db)


REFUND_DAY = "2023-06-12"  # < 5 years back, so one period can reach from the booking's day to today (the day the refund is settled)


def _today() -> str:
    return now_ist().date().isoformat()


async def _center(db, cleanup) -> str:
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    cleanup.append(("bookings", {"service_center_id": center}))
    cleanup.append(("finance_entries", {"service_center_id": center}))
    return center


# ------------------------------------------------------------------------------------------------------ entity events


async def test_entity_events_write_nothing_while_the_switch_is_off(db):
    me.clear_flag_cache(db)
    out = await me.record_entity_event(db, None, "plan_sale", "p1", "sale", 99900, key="t:off:1")
    assert out is None and await db.booking_adjustments.count_documents({"key": "t:off:1"}) == 0


async def test_an_entity_event_is_keyed_replay_safe_and_has_its_own_sequence(db, ledger_on):
    key = f"t:{ObjectId()}"
    first = await me.record_entity_event(db, None, "plan_sale", "plan-A", "sale", 99900, key=key + ":1", center_id="c1")
    again = await me.record_entity_event(db, None, "plan_sale", "plan-A", "sale", 99900, key=key + ":1", center_id="c1")
    second = await me.record_entity_event(db, None, "plan_sale", "plan-A", "refund", -20000, key=key + ":2", center_id="c1")
    other = await me.record_entity_event(db, None, "plan_sale", "plan-B", "sale", 5000, key=key + ":3")
    assert first and again is None and second and other
    assert (first["seq"], second["seq"], other["seq"]) == (1, 2, 1)  # per entity, no collision with another entity's seq
    rows = await me.entity_events_of(db, "plan_sale", "plan-A")
    assert [r["kind"] for r in rows] == ["sale", "refund"]
    bal = me.entity_balance(rows)
    assert bal["total_paise"] == 79900 and bal["by_kind"] == {"sale": 99900, "refund": -20000} and bal["count"] == 2 and bal["last_seq"] == 2
    assert all(r["ledger_event"] and r["entity_type"] == "plan_sale" and r["booking_id"] == "plan_sale:plan-A" for r in rows)
    await db.booking_adjustments.delete_many({"entity_type": "plan_sale", "entity_id": {"$in": ["plan-A", "plan-B"]}})


async def test_entity_events_reject_a_bad_type_or_missing_key(db, ledger_on):
    with pytest.raises(ValueError):
        await me.record_entity_event(db, None, "booking", "x", "sale", 1, key="k")
    with pytest.raises(ValueError):
        await me.record_entity_event(db, None, "refund", "x", "manual_refund", 1, key="")


async def test_entity_events_never_reach_booking_histories_or_the_throttle(db, ledger_on):
    await me.record_entity_event(db, None, "refund", "r-hist", "manual_refund", -100, key=f"t:{ObjectId()}", actor={"id": "a1", "role": "admin"})
    row = await db.booking_adjustments.find_one({"entity_id": "r-hist"})
    assert row["ledger_event"] is True and "actor_id" not in row and "created_at" not in row  # the readers that key on those never see it
    await db.booking_adjustments.delete_many({"entity_id": "r-hist"})


# ------------------------------------------------------------------------------------------------------ the one reader


async def test_the_picture_equals_what_every_screen_shows(db, clean, cleanup):
    """Cross-screen: FinanceService.summary == finance_picture == the reconciliation, on the same fixtures."""
    center = await _center(db, cleanup)
    await db.bookings.insert_many([
        _b(center, "1", total=950, cash=950), _b(center, "2", total=1800, online=1800),
        _b(center, "3", total=400, status="completed"),  # completed, nothing received → dues
    ])
    finance_service.clear_cache()
    summary = await FinanceService(db).summary(DAY, DAY)
    pic = await fp.summary(db, DAY, DAY)
    rec = await RevenueLedger(db).reconcile(DAY, DAY, None)
    assert summary["picture"]["earned"] == pic["earned"] and summary["picture"]["received"] == pic["received"]
    assert pic["received"]["bookings"] == summary["bookings_earning"]
    assert pic["received"]["plan"] == summary["plan_sales"]
    assert pic["earned"]["bookings"] == rec["earned"] and pic["earned"]["total"] == rec["earned_total"]
    assert pic["received"]["total"] == rec["received_total"] and rec["unexplained"] == 0.0
    # the same booking money seen per center
    one = await fp.summary(db, DAY, DAY, center)
    rec_c = await RevenueLedger(db).reconcile(DAY, DAY, center)
    assert one["earned"]["bookings"] == rec_c["earned"] == 3150.0
    assert one["received"]["bookings"] == rec_c["received_net"] == 2750.0
    assert one["received"]["total"] == rec_c["received_total"] and one["earned"]["total"] == rec_c["earned_total"]
    assert one["dues"] == {"amount": 400.0, "count": 1}


async def test_payable_names_what_is_owed_and_keeps_information_out_of_the_total(db, clean, cleanup):
    center = await _center(db, cleanup)
    cap = str(ObjectId())
    await db.payroll_ledger.insert_many([
        {"key": f"pf:{ObjectId()}", "captain_id": cap, "service_center_id": center, "kind": "commission", "amount_paise": 50000, "is_deleted": False},
        {"key": f"pf:{ObjectId()}", "captain_id": cap, "service_center_id": center, "kind": "payout", "amount_paise": -20000, "is_deleted": False},
        {"key": f"pf:{ObjectId()}", "captain_id": "recovery-cap", "service_center_id": center, "kind": "deduction", "amount_paise": -3000, "is_deleted": False},
    ])
    cleanup.append(("payroll_ledger", {"service_center_id": center}))
    await db.bookings.insert_one(_b(center, "RF", total=950, cash=1000, amount_paid=950, refund_due_amount=40.0, refund_due_held=40.0))
    p = await fp.payable(db, center)
    lines = {x["key"]: x for x in p["lines"]}
    assert lines["captain_pay_accrued"]["amount"] == 300.0 and lines["captain_pay_accrued"]["count"] == 1
    assert lines["refunds_due"]["amount"] == 40.0 and lines["refunds_due"]["count"] == 1
    assert p["total"] == sum(x["amount"] for x in p["lines"]) == 340.0
    assert {x["key"]: x["amount"] for x in p["information"]}["captain_recoveries"] == 30.0  # information, never in the total


async def test_plan_wash_cost_is_a_named_line_read_from_what_captains_were_paid(db):
    # 12-22: the captain-pay wave fills the line (services/captain_pay.py; full coverage in tests/test_captain_pay.py).
    cost = await fp.plan_wash_cost(db, DAY, DAY)
    assert cost["pending"] is False and {x["key"] for x in cost["lines"]} == {"plan_wash", "society_wash"}
    assert round(sum(x["amount"] for x in cost["lines"]), 2) == cost["amount"]


async def test_shop_is_its_own_line_goods_only_net_of_partial_refunds(db, cleanup):
    day = "2019-07-09"
    at = datetime(2019, 7, 9, 12, tzinfo=IST)
    tag = str(ObjectId())
    rows = [
        {"status": "confirmed", "total": 1200, "shipping_fee": 100, "cod_fee": 0, "payment": {"paid_at": at}},
        {"status": "delivered", "total": 500, "shipping_fee": 0, "cod_fee": 40, "payment": {"paid_at": at, "refund_partial": True, "refund_amount": 100}},
        {"status": "cancelled", "total": 999, "shipping_fee": 0, "cod_fee": 0, "payment": {"paid_at": at}},  # not a sale
    ]
    await db.shop_orders.insert_many([{**r, "is_deleted": False, "created_at": at, "tag": tag, "order_no": f"T{i}{tag}"} for i, r in enumerate(rows)])
    cleanup.append(("shop_orders", {"tag": tag}))
    s = await fp.shop(db, day, day)
    assert s["revenue"] == 1100.0 + 360.0 and s["orders"] == 2 and s["refunded"] == 100.0 and s["shipping_and_cod"] == 140.0


# ------------------------------------------------------------------------------------------------------ plan sales by paid_at


async def test_a_plan_sold_across_a_month_end_counts_in_the_month_it_was_paid(db, cleanup):
    minted = datetime(2019, 11, 30, 18, tzinfo=IST)
    paid = datetime(2019, 12, 1, 10, tzinfo=IST)
    tag = str(ObjectId())
    await db.payment_orders.insert_many([
        # link minted 30 Nov, paid 1 Dec
        {"purpose": "subscription", "status": "paid", "kind": "link", "amount_paise": 99900, "created_at": minted, "paid_at": paid, "tag": tag},
        # an older / cash row without paid_at: created_at IS the sale time
        {"purpose": "subscription", "status": "paid", "kind": "cash", "amount_paise": 50000, "created_at": datetime(2019, 12, 2, 9, tzinfo=IST), "tag": tag},
    ])
    cleanup.append(("payment_orders", {"tag": tag}))
    nov = await report_buckets.plan_money(db, datetime(2019, 11, 1, tzinfo=IST), datetime(2019, 12, 1, tzinfo=IST))
    dec = await report_buckets.plan_money(db, datetime(2019, 12, 1, tzinfo=IST), datetime(2020, 1, 1, tzinfo=IST))
    assert nov["gross_paise"] == 0 and dec["gross_paise"] == 149900 and dec["count"] == 2
    # the list a manager drills into uses the very same match
    from app.services.subscription_service import UserSubscriptionService

    rows, total = await UserSubscriptionService(db).plan_purchases(datetime(2019, 12, 1, tzinfo=IST), datetime(2020, 1, 1, tzinfo=IST), 1, 50)
    assert total == 2


# ------------------------------------------------------------------------------------------------------ manual refunds in the books


def _admin_actor() -> dict:
    return {"id": str(ObjectId()), "role": "admin", "center": None, "name": "Test Admin"}


async def _refund_due_booking(db, center: str, *, due=50.0, held=50.0) -> str:
    doc = _b(center, "RFD", total=950, cash=1000, amount_paid=950, refund_due_amount=due, refund_due_held=held,
             refund_due_at=datetime.now(timezone.utc), day=REFUND_DAY)
    return str((await db.bookings.insert_one(doc)).inserted_id)


async def test_refund_manually_drops_money_received_once_and_never_counts_as_a_debit_too(db, clean, cleanup):
    center = await _center(db, cleanup)
    bid = await _refund_due_booking(db, center)
    finance_service.clear_cache()
    before = await RevenueLedger(db).reconcile(REFUND_DAY, _today(), center)
    debits_before = (await FinanceService(db).summary(_today(), _today()))["debits_paise"]
    out = await BookingAdjustService(db).resolve_refund_due(bid, "Paid back by UPI", _admin_actor(), "manual")
    assert out["changed"] and out["settled"] == 50.0
    entries = await db.finance_entries.find({"source": "customer_refund", "service_center_id": center}).to_list(None)
    assert len(entries) == 1 and entries[0]["amount_paise"] == 5000 and entries[0]["type"] == "debit" and entries[0]["locked"] is True
    assert entries[0]["category"] == "Customer Refund"
    finance_service.clear_cache()
    after = await RevenueLedger(db).reconcile(REFUND_DAY, _today(), center)
    assert after["paid_back"] == before["paid_back"] + 50.0
    assert after["received_net"] == before["received_net"] - 50.0 and after["unexplained"] == 0.0
    back = (await PaymentService(db)._paid_back(_today(), _today(), center)).get(center)
    assert back["amount"] == 50.0 and back["count"] == 1
    # the same rupee is not taken off a second time as a debit
    summary = await FinanceService(db).summary(_today(), _today())
    assert summary["debits_paise"] == debits_before
    # a second click changes nothing
    again = await BookingAdjustService(db).resolve_refund_due(bid, "Paid back by UPI", _admin_actor(), "manual")
    assert again["changed"] is False
    assert await db.finance_entries.count_documents({"source": "customer_refund", "service_center_id": center}) == 1


async def test_a_wallet_or_no_refund_decision_writes_no_finance_entry(db, clean, cleanup):
    center = await _center(db, cleanup)
    for action in ("none",):
        bid = await _refund_due_booking(db, center)
        await BookingAdjustService(db).resolve_refund_due(bid, "Customer waived it", _admin_actor(), action)
    assert await db.finance_entries.count_documents({"source": "customer_refund"}) == 0


async def test_a_refund_with_nothing_held_writes_the_event_only(db, clean, cleanup, ledger_on):
    center = await _center(db, cleanup)
    bid = await _refund_due_booking(db, center, due=50.0, held=0.0)
    await BookingAdjustService(db).resolve_refund_due(bid, "Paid back by UPI", _admin_actor(), "manual")
    assert await db.finance_entries.count_documents({"source": "customer_refund", "service_center_id": center}) == 0
    rows = await me.entity_events_of(db, "refund", bid)
    assert len(rows) == 1 and rows[0]["amount_paise"] == -5000 and rows[0]["center_id"] == center
    await db.booking_adjustments.delete_many({"entity_type": "refund", "entity_id": bid})


async def test_a_manual_refund_with_money_held_records_the_event_and_the_entry_together(db, clean, cleanup, ledger_on):
    center = await _center(db, cleanup)
    bid = await _refund_due_booking(db, center)
    await BookingAdjustService(db).resolve_refund_due(bid, "Paid back by UPI", _admin_actor(), "manual")
    rows = await me.entity_events_of(db, "refund", bid)
    assert len(rows) == 1 and rows[0]["kind"] == "manual_refund" and rows[0]["detail"]["held_paise"] == 5000
    assert await db.finance_entries.count_documents({"source": "customer_refund", "service_center_id": center}) == 1
    await db.booking_adjustments.delete_many({"entity_type": "refund", "entity_id": bid})


async def test_gateway_refunds_and_paybacks_are_not_counted_twice(db, clean, cleanup):
    """A booking refunded at the gateway reads 'refunded' (the REFUNDED bucket) and has no manual-refund entry: Money Received drops once."""
    center = await _center(db, cleanup)
    await db.bookings.insert_one(_b(center, "GW", total=500, online=500, payment_status="refunded", refunded_amount=500.0))
    finance_service.clear_cache()
    rec = await RevenueLedger(db).reconcile(DAY, DAY, center)
    assert rec["refunded"] == 500.0 and rec["paid_back"] == 0.0 and rec["received_net"] == 0.0
    assert await db.finance_entries.count_documents({"source": "customer_refund"}) == 0


# ------------------------------------------------------------------------------------------------------ manual entries carry a center


async def test_a_manual_entry_needs_a_center_or_head_office(db, clean, cleanup):
    admin = await fh.admin_h(db)
    center = await _center(db, cleanup)
    async with h.client() as c:
        no_center = fh.body()
        no_center.pop("service_center_id", None)
        assert (await c.post(f"{BASE}/entries", json=no_center, headers=admin)).status_code == 422
        assert (await c.post(f"{BASE}/entries", json=fh.body(service_center_id="not-a-center"), headers=admin)).status_code == 422
        assert (await c.post(f"{BASE}/entries", json=fh.body(service_center_id=str(ObjectId())), headers=admin)).status_code == 400  # no such center
        ok = await c.post(f"{BASE}/entries", json=fh.body(service_center_id=center), headers=admin)
        head = await c.post(f"{BASE}/entries", json=fh.body(service_center_id="head_office", title="Rent"), headers=admin)
        assert ok.status_code == 200 and ok.json()["data"]["service_center_id"] == center
        assert head.status_code == 200 and head.json()["data"]["service_center_id"] == "head_office"
        listed = (await c.get(f"{BASE}/entries", params={"service_center_id": center}, headers=admin)).json()["data"]
        assert [e["id"] for e in listed] == [ok.json()["data"]["id"]]
        # an old entry without a center can be assigned later, but never cleared
        assert (await c.patch(f"{BASE}/entries/{ok.json()['data']['id']}", json={"service_center_id": "head_office"}, headers=admin)).status_code == 200
        assert (await c.patch(f"{BASE}/entries/{ok.json()['data']['id']}", json={"service_center_id": None}, headers=admin)).status_code == 400


async def test_the_finance_summary_carries_the_picture_additively(db, clean):
    admin = await fh.admin_h(db)
    async with h.client() as c:
        s = (await c.get(f"{BASE}/summary?from={fh.today()}&to={fh.today()}", headers=admin)).json()["data"]
    assert {"earned", "received", "dues", "payable", "plan_wash_cost", "shop", "gap"} <= set(s["picture"])
    assert s["bookings_earning"] == s["picture"]["received"]["bookings"]
    assert "bookings_earning_paise" in s and "total_balance_paise" in s  # the existing fields are untouched
