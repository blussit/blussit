"""The paid-payroll freeze and its guards (MONEY_SINGLE_SOURCE §6.3, founder rule 2026-12-21): payroll already
paid / invoiced is never touched automatically; unpaid commission keeps syncing; a paid month, a paid invoice's
entries and a paid booking's tip share are never rewritten; shared rounding; the split that lost money."""
import pytest
from bson import ObjectId

from app.services.payroll_base import share_of_paise, split_by_weight
from app.services.payroll_difference import payroll_difference_map
from app.services.payroll_service import PayrollService
from tests import test_fix_core_helpers as h
from tests.payroll_helpers import API, complete_job, dues, ledger, make_payroll, rig

pytestmark = pytest.mark.asyncio


async def mark_paid(c, s, bid):
    r = await c.post(f"{API}/captains/{s['cap']['id']}/commissions/mark-paid", json={"booking_ids": [bid]}, headers=s["mgr"]["h"])
    assert r.status_code == 200, r.text


# ------------------------------------------------------------------ the freeze


async def test_an_unpaid_commission_still_follows_the_booking_automatically(db):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 40})
        b = await complete_job(db, s)
        bid = str(b["_id"])
        before = sum(r["amount_paise"] for r in await ledger(db, s["cap"]["id"], kind="commission"))
        await db.bookings.update_one({"_id": b["_id"]}, {"$set": {"total_amount": float(b["total_amount"]) - 100.0, "manager_discount": 100.0, "discount_amount": 100.0}})
        await PayrollService(db).sync_commission(bid)
        after = sum(r["amount_paise"] for r in await ledger(db, s["cap"]["id"], kind="commission"))
        assert after < before                                   # control: nothing paid ⇒ the old, automatic behaviour
        assert (await payroll_difference_map(db, [bid]))[bid]["difference_paise"] == 0


async def test_a_paid_booking_that_gets_a_discount_posts_nothing_but_keeps_its_target_current(db):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 40})
        b = await complete_job(db, s)
        bid = str(b["_id"])
        await mark_paid(c, s, bid)
        rows = len(await ledger(db, s["cap"]["id"]))
        await db.bookings.update_one({"_id": b["_id"]}, {"$set": {"total_amount": float(b["total_amount"]) - 50.0, "manager_discount": 50.0, "discount_amount": 50.0}})
        res = await PayrollService(db).sync_commission(bid)
        assert res["frozen"] is True and res["difference_paise"] < 0
        assert len(await ledger(db, s["cap"]["id"])) == rows
        # a replay of the same sync changes nothing at all
        assert await PayrollService(db).sync_commission(bid) is None


async def test_the_manager_is_told_a_dated_entry_is_needed_when_editing_a_paid_commission(db):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "per_booking", "percent": 0})
        b = await complete_job(db, s)
        bid = str(b["_id"])
        assert (await c.put(f"{API}/bookings/{bid}/commission", json={"amount_paise": 9000, "reason": "Agreed"}, headers=s["mgr"]["h"])).status_code == 200
        await mark_paid(c, s, bid)
        r = await c.put(f"{API}/bookings/{bid}/commission", json={"amount_paise": 12000, "reason": "More work"}, headers=s["mgr"]["h"])
        data = r.json()["data"]
        assert r.status_code == 200 and data["needs_dated_entry"] is True and data["synced"] is False
        assert "Dated Entry" in data["message"]
        assert (await db.bookings.find_one({"_id": b["_id"]}))["commission_override_paise"] == 12000   # saved on the booking …
        assert sum(x["amount_paise"] for x in await ledger(db, s["cap"]["id"], kind="commission")) == 9000   # … but not posted


async def test_new_commission_rows_carry_their_trail(db):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 40})
        b = await complete_job(db, s)
        row = (await ledger(db, s["cap"]["id"], kind="commission"))[0]
        assert row["rule"] == "auto" and row["mode"] == "percent" and row["rate_percent"] == 40
        assert row["base_paise"] > 0 and row["event_day"] and row["corr"].startswith("mr")
        assert row["entry_date"] == row["event_day"] or row["entry_date"]  # entry_date (posting day) stays


# ------------------------------------------------------------------ guards


async def test_a_hand_entry_on_a_paid_invoice_cannot_be_edited_or_deleted(db):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "salary", salary_monthly_paise=3000000)
        cid = s["cap"]["id"]
        r = await c.post(f"{API}/captains/{cid}/adjustments", json={"kind": "bonus", "amount_paise": 50000, "note": "Festival", "idempotency_key": "g-bonus-1"}, headers=s["mgr"]["h"])
        assert r.status_code == 200, r.text
        entry = await db.payroll_ledger.find_one({"captain_id": cid, "kind": "bonus"})
        # the bonus is a line of a paid salary invoice
        await db.payroll_invoices.insert_one({"captain_id": cid, "kind": "salary", "status": "paid", "number": "INV-G-1", "key": "g-inv-1", "ledger_id": "g-led-1", "lines": [{"type": "bonus", "ledger_id": str(entry["_id"])}]})
        r = await c.post(f"{API}/entries/{entry['_id']}/delete", json={"reason": "Wrong"}, headers=s["admin"]["h"])
        assert r.status_code == 400 and "Dated Entry" in r.json()["message"]
        r = await c.put(f"{API}/entries/{entry['_id']}", json={"amount_paise": 10000, "reason": "Wrong"}, headers=s["admin"]["h"])
        assert r.status_code == 400 and "Dated Entry" in r.json()["message"]
        assert await db.payroll_ledger.count_documents({"voids": str(entry["_id"])}) == 0


async def test_a_commission_extra_inside_a_paid_commission_cannot_be_changed_but_one_after_payment_can(db):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "per_booking", "percent": 0})
        b = await complete_job(db, s)
        bid, cid = str(b["_id"]), s["cap"]["id"]
        assert (await c.put(f"{API}/bookings/{bid}/commission", json={"amount_paise": 9000, "reason": "Agreed"}, headers=s["mgr"]["h"])).status_code == 200
        r = await c.post(f"{API}/captains/{cid}/adjustments", json={"kind": "commission_extra", "amount_paise": 1000, "booking_id": bid, "note": "Heavy", "idempotency_key": "g-extra-1"}, headers=s["mgr"]["h"])
        assert r.status_code == 200, r.text
        extra = await db.payroll_ledger.find_one({"captain_id": cid, "kind": "commission_adjust"})
        await mark_paid(c, s, bid)                              # 9,000 + 1,000 settled
        r = await c.post(f"{API}/entries/{extra['_id']}/delete", json={"reason": "Wrong"}, headers=s["admin"]["h"])
        assert r.status_code == 400 and "Dated Entry" in r.json()["message"]
        # an extra added AFTER payment is not part of what was paid — it can still be corrected
        r = await c.post(f"{API}/captains/{cid}/adjustments", json={"kind": "commission_extra", "amount_paise": 500, "booking_id": bid, "note": "Late extra", "idempotency_key": "g-extra-2"}, headers=s["mgr"]["h"])
        assert r.status_code == 200, r.text
        late = await db.payroll_ledger.find_one({"captain_id": cid, "kind": "commission_adjust", "amount_paise": 500})
        r = await c.post(f"{API}/entries/{late['_id']}/delete", json={"reason": "Not needed"}, headers=s["admin"]["h"])
        assert r.status_code == 200, r.text


async def test_re_finalizing_a_paid_month_never_posts_into_that_month(db):
    from app.services.payroll_salary import previous_month
    from app.utils.timezone import now_ist

    s = await rig(db)
    cid = s["cap"]["id"]
    month = previous_month(now_ist().date().isoformat()[:7])
    async with h.client() as c:
        await make_payroll(c, s, "salary", salary_monthly_paise=3000000, weekly_off_days=[6], effective_from=month + "-01")
        r = await c.post(f"{API}/captains/{cid}/months/{month}/finalize", json={"override_amount_paise": 1000000, "reason": "Agreed payable"}, headers=s["admin"]["h"])
        assert r.status_code == 200, r.text
        first = await ledger(db, cid, kind="salary_accrual", period=month)
        assert first and first[0]["entry_date"] <= f"{month}-31"
        await db.payroll_invoices.insert_one({"captain_id": cid, "kind": "salary", "month": month, "status": "paid", "number": "INV-G-2", "key": "g-inv-2", "ledger_id": "g-led-2", "lines": [], "paid_paise": 1})
        # an admin pays attention to a changed attendance → the computed salary differs; a re-finalize posts the DIFFERENCE …
        r = await c.post(f"{API}/captains/{cid}/months/{month}/finalize", json={"override_amount_paise": 900000, "reason": "Corrected after it was paid"}, headers=s["admin"]["h"])
        assert r.status_code == 200, r.text
        rows = await ledger(db, cid, kind="salary_accrual", period=month)
        assert len(rows) == 2 and rows[1]["amount_paise"] == -100000
        # … dated TODAY (the paid month's own figures never move); `period` still says which month it belongs to
        assert rows[1]["entry_date"] == now_ist().date().isoformat() and rows[1]["period"] == month


async def test_a_tip_share_for_a_commission_captain_is_frozen_once_the_booking_is_paid(db):
    from app.core.exceptions import BadRequestException
    from app.services.booking_service import BookingService

    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 40})
        b = await complete_job(db, s)
        bid, cid = str(b["_id"]), s["cap"]["id"]
        # a tip share already posted for the captain on this booking
        await db.payroll_ledger.insert_one({
            "captain_id": cid, "kind": "bonus", "adjustment_kind": "tip_share", "booking_id": bid, "amount_paise": 2000, "key": f"tip:{bid}:1",
            "is_deleted": False, "entry_date": "2026-01-01", "created_at": b["created_at"],
        })
        await BookingService(db)._ensure_tip_share_editable(bid, cid)         # nothing paid yet: fine
        await mark_paid(c, s, bid)
        with pytest.raises(BadRequestException) as exc:
            await BookingService(db)._ensure_tip_share_editable(bid, cid)
        assert "already paid" in str(exc.value).lower()


# ------------------------------------------------------------------ precision


def test_one_half_up_rule_for_commission_and_franchise():
    from app.services.franchise_service import _share_of
    from app.services.payroll_commission import pct_of

    for percent in (5, 7.5, 10, 12.35, 17.5, 20, 22.25, 33.33, 40, 45):
        for base in list(range(0, 3000, 7)) + [34900, 99999, 123457, 1000001]:
            assert pct_of(base, percent) == _share_of(base, percent) == share_of_paise(base, percent)
    assert share_of_paise(1, 50) == 1 and share_of_paise(3, 50) == 2 and share_of_paise(0, 40) == 0 and share_of_paise(100, 0) == 0


def test_a_capped_share_hands_its_excess_to_the_cars_that_still_have_room():
    # ₹50.00 over two cars (weights 3:1) capped at ₹25.00 / ₹30.00 — the typed amount used to lose ₹12.50
    assert split_by_weight(5000, [3, 1], [2500, 3000]) == [2500, 2500]
    assert sum(split_by_weight(5000, [3, 1], [2500, 3000])) == 5000
    # no caps / roomy caps: the plain largest-remainder split is unchanged
    assert split_by_weight(1000, [1, 1, 1]) == [334, 333, 333]
    assert split_by_weight(1000, [3, 1], [1000, 1000]) == [750, 250]
    # when the caps cannot hold the amount the caller's pre-check refuses it; the split itself never exceeds a cap
    assert split_by_weight(5000, [1, 1], [1000, 1000]) == [1000, 1000]
    assert split_by_weight(0, [1, 2]) == [0, 0] and split_by_weight(7, []) == []


async def test_a_months_earned_follows_the_job_day_for_automatic_rows_and_the_posting_day_otherwise(db):
    cid = "cap-month-test"
    base = {"captain_id": cid, "kind": "commission", "is_deleted": False, "created_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc)}
    await db.payroll_ledger.insert_many([
        {**base, "key": "m-1", "amount_paise": 1000, "event_day": "2026-11-30", "entry_date": "2026-12-02", "rule": "auto"},              # job done in Nov, adjusted on 2 Dec
        {**base, "key": "m-2", "amount_paise": -300, "event_day": "2026-11-30", "entry_date": "2026-12-02", "rule": "dated_correction"},  # admin's correction after payment: posting day
        {**base, "key": "m-3", "amount_paise": 500, "entry_date": "2026-12-05"},                                                         # legacy row: posting day
    ])
    svc = PayrollService(db)
    _, december, _ = await svc._figures([cid], "2026-12")
    _, november, _ = await svc._figures([cid], "2026-11")
    assert december[cid]["commission"] == 200      # −300 + 500
    assert november[cid]["commission"] == 1000
