"""CaptainPay (12-22): what a captain earns for plan washes, society washes and combos — rates the admin owns, one posting path per
amount, the same number in Finance (`finance_picture.plan_wash_cost` / `captain_pay`), paid payroll never rewritten.

The rates live in one settings row (`captain_pay_rates`); every test that sets them removes it again (the database is shared)."""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services import captain_pay
from app.services import finance_picture
from app.services.customer_wallet_service import in_transaction
from app.services.payroll_difference import payroll_difference_map
from app.services.payroll_service import PayrollService
from app.services.pricing_service import PricingService
from tests import test_fix_core_helpers as h
from tests.payroll_helpers import API, complete_job, dues, ledger, make_payroll, rig

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def clean_rates(db):
    await db.settings.delete_many({"key": captain_pay.RATES_KEY})
    yield
    await db.settings.delete_many({"key": captain_pay.RATES_KEY})


async def _rates(db, services: dict, society: int | None = None):
    return await captain_pay.set_rates(db, {"services": services, "society_per_wash_rupees": society}, "test-admin")


async def _plan_wash(db, s) -> dict:
    """A completed plan-covered wash: ₹0 bill, the plan covered the booking's own services."""
    from app.services.booking_service import BookingService
    from tests import test_feat_booking_helpers as fb

    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    d = await fb.doc(db, b["id"])
    await db.bookings.update_one({"_id": d["_id"]}, {"$set": {
        "subscription_id": "sub1", "subtotal": 1000.0, "discount_amount": 1000.0, "manager_discount": 0.0, "total_amount": 0.0,
        "travel_charge": 0.0, "wallet_due_carried": 0.0, "tip_amount": 0.0, "amount_due": 0.0, "captain_id": s["cap"]["id"],
        "subscription_consumption": {"covered_service_ids": [str(x) for x in d["service_ids"]], "by_service": {str(x): 1 for x in d["service_ids"]}},
        "status": "service_started", "vehicle_verified": True, "service_started_at": datetime.now(timezone.utc) - timedelta(minutes=30),
    }})
    await BookingService(db).capture_after_photo_and_complete(b["id"], await fb.hb.snap(db, s["cap"]["id"], "after"), s["cap"]["id"])
    return await fb.doc(db, b["id"])


# ------------------------------------------------------------------------------------------------------ rates: admin-owned data


async def test_rates_are_validated_whole_rupees_known_services_and_a_ceiling(db, clean_rates):
    svc = await db.services.find_one({}, {"_id": 1})
    sid = str(svc["_id"])
    out = await _rates(db, {sid: {"default_rupees": 70, "by_city": {"Indore": 90}}}, society=50)
    assert out["services"][sid]["default_paise"] == 7000 and out["services"][sid]["by_city"] == {"indore": 9000}
    assert out["society_per_wash_paise"] == 5000
    assert captain_pay.service_rate_paise(out, sid, "INDORE ") == 9000 and captain_pay.service_rate_paise(out, sid, "Noida") == 7000
    for bad in ({sid: {"default_rupees": 12.5}}, {sid: {"default_rupees": 5001}}, {sid: {"default_rupees": -1}}, {str(ObjectId()): {"default_rupees": 10}}):
        with pytest.raises(Exception):
            await _rates(db, bad)
    assert (await db.settings_history.count_documents({"key": captain_pay.RATES_KEY})) >= 1  # who changed what, before/after


async def test_no_rates_means_nothing_changes_from_today(db, clean_rates):
    rates = await captain_pay.get_rates(db)
    assert rates["services"] == {} and rates["society_per_wash_paise"] is None
    assert captain_pay.plan_wash_default_paise(rates, {"subscription_id": "x", "subscription_consumption": {"covered_service_ids": ["a"]}}) is None
    assert await captain_pay.fee_service_doc(db, services=[{"_id": "a", "captain_fee": 40}], consumption={"covered_service_ids": ["a"]}) is None


async def test_rates_routes_are_admin_write_manager_read_and_audited(db, clean_rates):
    s = await rig(db)
    svc = await db.services.find_one({}, {"_id": 1})
    sid = str(svc["_id"])
    body = {"services": {sid: {"default_rupees": 60, "by_city": {}}}, "society_per_wash_rupees": 40}
    async with h.client() as c:
        assert (await c.put(f"{API}/captain-pay-rates", json=body, headers=s["mgr"]["h"])).status_code == 403
        assert (await c.put(f"{API}/captain-pay-rates", json=body, headers=s["cu"]["h"])).status_code in (401, 403)
        r = await c.put(f"{API}/captain-pay-rates", json=body, headers=s["admin"]["h"])
        assert r.status_code == 200, r.text
        got = await c.get(f"{API}/captain-pay-rates", headers=s["mgr"]["h"])
        assert got.status_code == 200 and got.json()["data"]["services"][sid]["default_rupees"] == 60 and got.json()["data"]["society_per_wash_rupees"] == 40
        assert (await c.put(f"{API}/captain-pay-rates", json={"services": {sid: {"default_rupees": 5001}}}, headers=s["admin"]["h"])).status_code in (400, 422)
        assert (await c.get(f"{API}/captain-pay-rates", headers=s["cu"]["h"])).status_code in (401, 403)
    assert await db.audit_logs.count_documents({"action": "CAPTAIN_PAY_RATES_SET"}) >= 1


# --------------------------------------------------------------------------------------------------------------- plan washes


async def test_a_commission_captain_earns_the_rate_the_same_day_without_a_manager_typing_it(db, clean_rates):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 50})
        probe = await _plan_wash(db, s)               # no rate yet: today's behaviour — 'not set', nothing earned
        assert probe["commission_state"] == "pending" and await dues(db, s["cap"]["id"]) == 0
        sids = [str(x) for x in probe["service_ids"]]
        await _rates(db, {sids[0]: {"default_rupees": 70, "by_city": {}}})
        d = await _plan_wash(db, s)
        bid = str(d["_id"])
        assert d["commission_state"] == "accrued" and d["commission_posted_paise"] == 7000
        assert d["commission_plan_wash_default_paise"] == 7000 and d.get("commission_plan_wash_paise") is None
        rows = [r for r in await ledger(db, s["cap"]["id"], kind="commission") if r["booking_id"] == bid]
        assert len(rows) == 1 and rows[0]["rule"] == "plan_wash" and rows[0]["amount_paise"] == 7000 and rows[0]["event_day"]
        row = (await c.get(f"{API}/captains/{s['cap']['id']}/commissions", headers=s["mgr"]["h"])).json()["data"]
        mine = next(r for r in (row["rows"] if isinstance(row, dict) and "rows" in row else row) if r["booking_id"] == bid)
        assert mine["not_set"] is False and mine["plan_wash_paise"] == 7000 and mine["plan_wash_source"] == "rate"
        # a later rate change never moves a wash that was already earned
        await _rates(db, {sids[0]: {"default_rupees": 120, "by_city": {}}})
        await PayrollService(db).sync_commission(bid)
        assert (await db.bookings.find_one({"_id": d["_id"]}))["commission_posted_paise"] == 7000
        # a manager's typed amount still wins
        assert (await c.put(f"{API}/bookings/{bid}/commission", json={"amount_paise": 9500, "reason": "Extra work"}, headers=s["mgr"]["h"])).status_code == 200
        assert (await db.bookings.find_one({"_id": d["_id"]}))["commission_posted_paise"] == 9500


async def test_a_city_rate_beats_the_default(db, clean_rates):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 50})
        probe = await _plan_wash(db, s)
        sid = str(probe["service_ids"][0])
        city = probe.get("service_city")
        await _rates(db, {sid: {"default_rupees": 70, "by_city": {city: 95}}})
        d = await _plan_wash(db, s)
        assert d["commission_posted_paise"] == 9500


async def test_a_salary_captain_earns_nothing_extra_for_a_plan_wash(db, clean_rates):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "salary", salary_monthly_paise=3000000)
        probe = await _plan_wash(db, s)
        await _rates(db, {str(probe["service_ids"][0]): {"default_rupees": 70, "by_city": {}}})
        d = await _plan_wash(db, s)
        assert d.get("commission_posted_paise") in (0, None) and not [r for r in await ledger(db, s["cap"]["id"], kind="commission")]


async def test_plan_wash_pay_after_payroll_is_paid_becomes_a_payroll_difference_never_a_rewrite(db, clean_rates):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 50})
        probe = await _plan_wash(db, s)
        await _rates(db, {str(probe["service_ids"][0]): {"default_rupees": 70, "by_city": {}}})
        d = await _plan_wash(db, s)
        bid = str(d["_id"])
        r = await c.post(f"{API}/captains/{s['cap']['id']}/commissions/mark-paid", json={"booking_ids": [bid]}, headers=s["mgr"]["h"])
        assert r.status_code == 200, r.text
        before = len(await ledger(db, s["cap"]["id"], kind="commission"))
        r = await c.put(f"{API}/bookings/{bid}/commission", json={"amount_paise": 12000, "reason": "Agreed later"}, headers=s["mgr"]["h"])
        assert r.status_code == 200 and r.json()["data"]["needs_dated_entry"] is True
        assert len(await ledger(db, s["cap"]["id"], kind="commission")) == before          # nothing posted behind the payroll's back
        assert (await payroll_difference_map(db, [bid]))[bid]["difference_paise"] == 12000 - 7000


async def test_fee_for_a_legacy_wallet_captains_plan_wash_uses_the_rate_not_the_flat_fee(db, clean_rates):
    sid_a, sid_b = str(ObjectId()), str(ObjectId())
    services = [{"_id": ObjectId(sid_a), "captain_fee": 40}, {"_id": ObjectId(sid_b), "captain_fee": None}]
    default = float((await PricingService(db).get_pricing_config())["default_captain_service_fee"])
    # a rate for the covered service only: it replaces that service's fee; the rest of the booking keeps its normal fee
    await db.settings.update_one({"key": captain_pay.RATES_KEY}, {"$set": {"value": {"services": {sid_a: {"default_paise": 7000, "by_city": {}}}, "society_per_wash_paise": None}}}, upsert=True)
    doc = await captain_pay.fee_service_doc(db, services=services, quantities={sid_a: 2}, consumption={"covered_service_ids": [sid_a]}, price=999)
    assert doc == {"captain_fee": round(70 * 2 + default, 2)}
    split = await PricingService(db).calculate_split(1000.0, 0.0, doc)
    assert split["captain_service_pay"] == doc["captain_fee"] and split["captain_earning"] == doc["captain_fee"]
    # no rate for any covered service → today's behaviour (None = use the first service's own fee)
    assert await captain_pay.fee_service_doc(db, services=services, consumption={"covered_service_ids": [sid_b]}) is None


# -------------------------------------------------------------------------------------------------------------------- combos


async def test_a_combo_pays_its_own_fee_else_the_sum_of_its_services_capped_at_the_price(db):
    a, b = {"_id": ObjectId(), "captain_fee": 40}, {"_id": ObjectId(), "captain_fee": 30}
    explicit = await captain_pay.fee_service_doc(db, services=[a, b], combo={"captain_fee": 55, "price": 500}, price=500)
    assert explicit == {"captain_fee": 55.0}
    summed = await captain_pay.fee_service_doc(db, services=[a, b], combo={"price": 500}, price=500)
    assert summed == {"captain_fee": 70.0}
    capped = await captain_pay.fee_service_doc(db, services=[a, b], combo={"price": 60}, price=60)
    assert capped == {"captain_fee": 60.0}
    # a normal single-service job is untouched
    assert await captain_pay.fee_service_doc(db, services=[a], combo=None, price=300) is None


async def test_a_combos_captain_fee_is_set_and_cleared_through_the_admin_api(db):
    s = await rig(db)
    svcs = await db.services.find({"is_deleted": {"$ne": True}, "is_addon": {"$ne": True}}, {"_id": 1}).limit(2).to_list(length=2)
    ids = [str(x["_id"]) for x in svcs]
    async with h.client() as c:
        r = await c.post("/api/v1/combo-offers", json={"name": "CP Combo", "service_ids": ids, "price": 500, "captain_fee": 65}, headers=s["admin"]["h"])
        assert r.status_code in (200, 201), r.text
        cid = r.json()["data"]["id"]
        assert (await db.combo_offers.find_one({"_id": ObjectId(cid)}))["captain_fee"] == 65
        r = await c.put(f"/api/v1/combo-offers/{cid}", json={"captain_fee": None}, headers=s["admin"]["h"])
        assert r.status_code == 200, r.text
        assert (await db.combo_offers.find_one({"_id": ObjectId(cid)})).get("captain_fee") is None
    await db.combo_offers.delete_many({"_id": ObjectId(cid)})


# ---------------------------------------------------------------------------------------------------------------- society washes


def _wash(s, society="soc1", vehicle="veh1", day="2026-12-22", **extra) -> dict:
    return {"visit_id": "v1", "society_id": society, "center_id": s["center_id"], "captain_id": s["cap"]["id"], "date": day, "vehicle_id": vehicle, **extra}


async def _mark(db, wash, undo=False):
    async def _run(session):
        return await (captain_pay.on_wash_unmarked if undo else captain_pay.on_wash_marked)(db, session, wash)

    return await in_transaction(db, _run)


async def test_a_society_wash_accrues_once_reverses_once_and_can_be_marked_again(db, clean_rates):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 50})
    await _rates(db, {}, society=50)
    w = _wash(s)
    assert (await _mark(db, w))["paise"] == 5000
    assert await _mark(db, w) is None                                       # a replay is a no-op
    rows = await ledger(db, s["cap"]["id"], adjustment_kind="society_wash")
    assert [r["amount_paise"] for r in rows] == [5000] and rows[0]["kind"] == "bonus" and rows[0]["event_day"] == "2026-12-22" and rows[0]["service_center_id"] == s["center_id"]
    assert await dues(db, s["cap"]["id"]) == 5000
    assert (await _mark(db, w, undo=True))["paise"] == -5000
    assert await _mark(db, w, undo=True) is None
    assert await dues(db, s["cap"]["id"]) == 0
    assert (await _mark(db, w))["paise"] == 5000                              # marked again after a correction
    assert await dues(db, s["cap"]["id"]) == 5000 and len(await ledger(db, s["cap"]["id"], adjustment_kind="society_wash")) == 3


async def test_a_legacy_wallet_captain_gets_a_keyed_wallet_credit_and_a_salary_captain_nothing(db, clean_rates):
    s = await rig(db)
    await _rates(db, {}, society=50)
    from tests.payroll_helpers import wallet

    before = await wallet(db, s["cap"]["id"])
    w = _wash(s, society="soc2")
    assert (await _mark(db, w))["mode"] == "wallet"
    assert await wallet(db, s["cap"]["id"]) == before + 50
    assert await _mark(db, w) is None and await wallet(db, s["cap"]["id"]) == before + 50
    await _mark(db, w, undo=True)
    assert await wallet(db, s["cap"]["id"]) == before
    async with h.client() as c:
        await make_payroll(c, s, "salary", salary_monthly_paise=3000000)
    assert await _mark(db, _wash(s, society="soc3")) is None                  # salary captain: ₹0, his salary pays him
    assert not await ledger(db, s["cap"]["id"], adjustment_kind="society_wash")


async def test_no_society_rate_means_no_accrual_and_a_failed_transaction_leaves_nothing(db, clean_rates):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 50})
    assert await _mark(db, _wash(s, society="soc4")) is None
    await _rates(db, {}, society=50)

    async def _boom(session):
        await captain_pay.on_wash_marked(db, session, _wash(s, society="soc5"))
        raise RuntimeError("crash after the posting")

    with pytest.raises(RuntimeError):
        await in_transaction(db, _boom)
    assert not await ledger(db, s["cap"]["id"], adjustment_kind="society_wash", wash_ref="soc5:2026-12-22:veh1")
    assert await db.booking_adjustments.count_documents({"entity_type": "captain_pay", "entity_id": "soc5:2026-12-22:veh1"}) == 0


# ------------------------------------------------------------------------------------------------------------------- Finance


async def test_finance_shows_plan_and_society_pay_and_accrued_minus_paid_is_payable(db, clean_rates):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 50})
        probe = await _plan_wash(db, s)
        await _rates(db, {str(probe["service_ids"][0]): {"default_rupees": 70, "by_city": {}}}, society=50)
        d = await _plan_wash(db, s)
    from app.services.payroll_base import ist_day as to_ist_day

    lo = hi = to_ist_day((await db.bookings.find_one({"_id": d["_id"]}))["completed_at"])
    await _mark(db, _wash(s, society="soc6", day=lo))
    finance_picture.clear_cache()
    cost = await finance_picture.plan_wash_cost(db, lo, hi, s["center_id"])
    assert cost["pending"] is False
    lines = {x["key"]: x for x in cost["lines"]}
    assert lines["plan_wash"]["amount"] == 70.0 and lines["plan_wash"]["count"] == 2            # two plan washes completed; the probe had no rate: ₹0 posted
    assert lines["society_wash"]["amount"] == 50.0 and lines["society_wash"]["count"] == 1
    assert cost["amount"] == 120.0 and cost["count"] == 3
    cp = await finance_picture.captain_pay(db, lo, hi, s["center_id"])
    assert cp["accrued"] == 120.0 and cp["paid"] == 0.0 and cp["payable_now"] == 120.0
    # pay him ₹100: accrued − paid = payable, from the one definition
    r = await PayrollService(db).post({"captain_id": s["cap"]["id"], "service_center_id": s["center_id"], "kind": "payout", "amount_paise": -10000,
                                       "key": f"cp-test-payout-{ObjectId()}", "note": "test payout", "actor_id": None, "actor_name": "t", "actor_role": "admin"})
    assert r
    cp = await finance_picture.captain_pay(db, lo, hi, s["center_id"])
    assert cp["accrued"] - cp["paid"] == cp["payable_now"] == 20.0
    summary = await finance_picture.summary(db, lo, hi, s["center_id"])
    assert summary["plan_wash_cost"]["amount"] == 120.0 and summary["captain_pay"]["payable_now"] == 20.0


async def test_each_plan_wash_row_has_one_captain_pay_event_when_money_history_is_on(db, clean_rates):
    from app.services import money_events

    s = await rig(db)
    await money_events.set_enabled(db, True, "t")
    try:
        async with h.client() as c:
            await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 50})
            probe = await _plan_wash(db, s)
            await _rates(db, {str(probe["service_ids"][0]): {"default_rupees": 70, "by_city": {}}})
            d = await _plan_wash(db, s)
        bid = str(d["_id"])
        events = await db.booking_adjustments.find({"entity_type": "captain_pay", "entity_id": bid}).to_list(length=10)
        assert len(events) == 1 and events[0]["amount_paise"] == 7000 and events[0]["captain_id"] == s["cap"]["id"]
        await PayrollService(db).sync_commission(bid)                                      # a replay adds none
        assert await db.booking_adjustments.count_documents({"entity_type": "captain_pay", "entity_id": bid}) == 1
    finally:
        await money_events.set_enabled(db, False, "t")
