"""No commission cap (2026-12-25): a manager or admin may give a captain ANY percent (0–100) or ANY fixed rupee amount per booking —
even above the booking's value. It posts, is paid, and is subtracted in Finance / center profit (profit may go negative); no clamp,
no money-check finding, no divide-by-zero. Real routes and services, local Mongo."""
import pytest
from bson import ObjectId

from app.services import booking_money as bm
from app.services import center_profit as cp
from app.services import finance_picture as fp
from app.services import money_check_service as mcs
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.payroll_helpers import API, complete_job, dues, ledger, make_payroll, rig, set_pay
from tests.test_payroll_invoices import pay_body, today

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _fresh():
    cp.clear_cache()
    fp.clear_cache()
    yield
    cp.clear_cache()
    fp.clear_cache()


async def test_percent_100_is_accepted_at_terms_and_posts_the_whole_base(db):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 100})
        b = await complete_job(db, s)
        base = bm.commission_base_paise(b)
        assert base > 0 and await dues(db, s["cap"]["id"]) == base
        # a percent override of 100 is fine too; above 100 is not a percent
        r = await c.put(f"{API}/bookings/{b['_id']}/commission", json={"percent": 100, "reason": "Full share"}, headers=s["mgr"]["h"])
        assert r.status_code == 200, r.text
        r = await c.put(f"{API}/bookings/{b['_id']}/commission", json={"percent": 101, "reason": "Too much"}, headers=s["mgr"]["h"])
        assert r.status_code == 422
        r = await set_pay(c, s["mgr"]["h"], s["cap"]["id"], basis="commission", commission={"mode": "percent", "percent": 101})
        assert r.status_code == 422


async def test_a_fixed_amount_above_the_booking_value_posts_pays_and_hits_finance_and_profit(db):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "per_booking", "percent": 0})
        b = await complete_job(db, s)
        bid = str(b["_id"])
        base = bm.commission_base_paise(b)
        big = base * 5
        # set per booking, way above the booking's value
        r = await c.put(f"{API}/bookings/{bid}/commission", json={"amount_paise": big, "reason": "Rescue job, paid extra"}, headers=s["admin"]["h"])
        assert r.status_code == 200, r.text
        assert r.json()["data"]["amount_paise"] == big
        assert await dues(db, s["cap"]["id"]) == big
        assert [x["amount_paise"] for x in await ledger(db, s["cap"]["id"], kind="commission")] == [big]
        # the money check raises nothing about the amount (no over-the-cap or out-of-step finding)
        data = await mcs.MoneyCheckService(db).check(bid)
        assert not [f for f in data["findings"] if f["code"] in ("X2", "D10", "D11")], data["findings"]
        assert not (data["payroll"] or {}).get("difference")

        # an extra on top is not capped either (still no cap at the pay-time check)
        adj = await c.post(f"{API}/captains/{s['cap']['id']}/adjustments", json={
            "kind": "commission_extra", "amount_paise": base, "note": "Extra", "booking_id": bid, "idempotency_key": "k-nocap-1"}, headers=s["mgr"]["h"])
        assert adj.status_code == 200, adj.text
        total = big + base
        assert await dues(db, s["cap"]["id"]) == total

        # Finance: the captain-pay accrued figure is the whole amount, uncapped
        today_ = today()
        pay = await fp.captain_pay(db, today_, today_, s["center_id"])
        assert pay["accrued"] == pytest.approx(total / 100) and pay["payable_now"] == pytest.approx(total / 100)
        by_center = await fp.payroll_accrued_by_center(db, today_, today_)
        assert by_center.get(s["center_id"]) == total
        # center profit: the cost is subtracted in full and the profit goes negative
        prof = await cp.center_profit(db, today_, today_, [s["center_id"]])
        [row] = [r for r in prof["rows"] if r["center_id"] == s["center_id"]]
        assert row["captain_pay"] == pytest.approx(total / 100)
        assert row["profit"] == pytest.approx(row["earned"] + row["plan_wash_revenue"] - row["captain_pay"] - row["franchise_share"] - row["center_costs"] - row["refunds"])
        assert row["captain_pay"] > row["earned"] and row["profit"] < 0
        assert row["margin_pct"] is not None and row["margin_pct"] < 0
        assert prof["totals"]["profit"] == pytest.approx(row["profit"])

        # and it can be PAID in full: the invoice settles the whole amount
        pv = (await c.get(f"{API}/captains/{s['cap']['id']}/pay-preview", params={"kind": "commission", "from": today_, "to": today_}, headers=s["mgr"]["h"])).json()["data"]
        assert pv["gross_paise"] == total and pv["can_pay"] is True
        r = await c.post(f"{API}/captains/{s['cap']['id']}/pay-invoice", json=pay_body(
            kind="commission", from_date=today_, to_date=today_, expected_gross_paise=total), headers=s["mgr"]["h"])
        assert r.status_code == 200, r.text
        assert r.json()["data"]["paid_paise"] == total
        assert await dues(db, s["cap"]["id"]) == 0
        # the paid commission still counts as the accrued cost in the period
        fp.clear_cache()
        assert (await fp.captain_pay(db, today_, today_, s["center_id"]))["accrued"] == pytest.approx(total / 100)


async def test_manager_logged_job_and_a_cut_below_the_booking_value_work_with_any_amount(db, monkeypatch):
    s = await rig(db)
    monkeypatch.setattr("app.services.booking_service._ist_today", lambda: "2999-12-31")
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "per_booking", "percent": 0})
        b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
        await db.bookings.update_one({"_id": ObjectId(b["id"])}, {"$set": {"captain_id": s["cap"]["id"], "status": "assigned"}})
        base_guess = 1_000_000  # ₹10,000 — far above any wash price
        r = await c.post(f"/api/v1/bookings/{b['id']}/mark-done", json={"commission_amount_paise": base_guess, "send_whatsapp": False}, headers=s["mgr"]["h"])
        assert r.status_code == 200, r.text
        assert await dues(db, s["cap"]["id"]) == base_guess
        # editing the amount by hand again (down to 0, then up) just posts the differences
        for amount in (0, 777_700):
            r = await c.put(f"{API}/bookings/{b['id']}/commission", json={"amount_paise": amount, "reason": "Fixed after review"}, headers=s["mgr"]["h"])
            assert r.status_code == 200, r.text
            assert await dues(db, s["cap"]["id"]) == amount


async def test_commission_follows_the_new_price_after_services_are_added_and_a_discount_given(db):
    """A booking that grew (a service added on site) and then got a discount: the captain's percent commission is a cut of
    the CURRENT total — not the price it was booked at (founder 2026-12-29)."""
    from app.services.booking_adjust_service import BookingAdjustService
    from app.services.booking_service import BookingService
    from tests import test_feat_booking_helpers as fb
    from tests.payroll_helpers import dues

    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 10})
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    booked_total = float((await db.bookings.find_one({"_id": ObjectId(b["id"])}))["total_amount"])
    await db.bookings.update_one({"_id": ObjectId(b["id"])}, {"$set": {
        "captain_id": s["cap"]["id"], "status": "service_started", "vehicle_verified": True,
    }})
    polish = await db.services.find_one({"slug": "exterior-polish"})
    out = await BookingService(db).add_services_on_site(b["id"], [str(polish["_id"])], {}, s["mgr"]["id"], "manager", s["center_id"])
    assert out["added_total"] > 0
    await BookingAdjustService(db).add_discount(
        b["id"], 20, "Loyal customer", {"id": s["mgr"]["id"], "role": "manager", "center": s["center_id"]}, scope="visit", default_reason="Test",
    )
    after = await db.bookings.find_one({"_id": ObjectId(b["id"])})
    new_total = float(after["total_amount"])
    assert new_total == pytest.approx(booked_total + out["added_total"] - 20)

    await BookingService(db).capture_after_photo_and_complete(b["id"], await fb.hb.snap(db, s["cap"]["id"], "after"), s["cap"]["id"])
    done = await db.bookings.find_one({"_id": ObjectId(b["id"])})
    base = bm.commission_base_paise(done)
    assert base == round(new_total * 100)  # no tip / travel / tax on this job: the base IS the new total
    assert done["commission_base_paise"] == base
    assert await dues(db, s["cap"]["id"]) == round(base * 0.10)
