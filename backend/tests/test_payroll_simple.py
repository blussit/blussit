"""The four actions on a captain's pay (pay, take cash, pay allowance, deduct): one balance behind them, so a
deduction or an advance comes off the next payment and an allowance is never taken back."""
import pytest

from tests import test_fix_core_helpers as h
from tests.payroll_helpers import API, dues, key, ledger, make_payroll, rig
from tests.test_payroll_invoices import finance_total, jobs, last_month, pay_body, pay_commission, preview, reconcile, today

pytestmark = pytest.mark.asyncio


async def _adjust(c, s, kind: str, paise: int):
    r = await c.post(f"{API}/captains/{s['cap']['id']}/adjustments", json={"kind": kind, "amount_paise": paise, "note": "test entry", "idempotency_key": key()}, headers=s["mgr"]["h"])
    assert r.status_code == 200, r.text


async def _money(c, s, kind: str, paise: int):
    r = await c.post(f"{API}/captains/{s['cap']['id']}/payments", json={"kind": kind, "method": "cash", "amount_paise": paise, "idempotency_key": key()}, headers=s["mgr"]["h"])
    assert r.status_code == 200, r.text
    return r.json()["data"]


async def test_a_deduction_comes_off_the_commission_payment(db):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 40})
        await jobs(db, s, 2)
        total = await dues(db, s["cap"]["id"])
        await _adjust(c, s, "deduction", 5000)
        pv = (await preview(c, s, kind="commission", from_date=today(), to_date=today())).json()["data"]
        assert pv["recovered_paise"] == 5000 and pv["due_paise"] == total - 5000
        r = await pay_commission(c, s, expected_gross_paise=pv["due_paise"])
        assert r.status_code == 200, r.text
        paid = r.json()["data"]
        assert paid["paid_paise"] == total - 5000 and paid["recovered_paise"] == 5000 and paid["dues_paise"] == 0
        rows = (await c.get(f"{API}/captains/{s['cap']['id']}/commissions", headers=s["mgr"]["h"])).json()["data"]
        assert {x["payment_state"] for x in rows} == {"paid"}
        assert (await reconcile(c, s))["ok"] is True


async def test_an_advance_comes_off_the_salary_month_and_the_month_reads_paid(db):
    s = await rig(db)
    async with h.client() as c:
        # A weekly-off day earns nothing, so on a Saturday/Sunday "this month so far" (a captain who only
        # started today) would be 0 — keep today a working day whatever day the suite runs on.
        from datetime import date as _date
        off_day = (_date.fromisoformat(today()).weekday() + 3) % 7
        await make_payroll(c, s, "salary", salary_monthly_paise=1_500_000, weekly_off_days=[off_day])
        month = last_month()
        first = (await preview(c, s, kind="salary", month=month)).json()["data"]
        if first["due_paise"] <= 0:  # the captain only started this month
            month = today()[:7]
            await c.post(f"{API}/captains/{s['cap']['id']}/attendance", json={"date": today(), "status": "present", "note": "was here"}, headers=s["mgr"]["h"])
            first = (await preview(c, s, kind="salary", month=month)).json()["data"]
        salary = first["due_paise"]
        assert salary > 0
        advance = salary // 4
        await _money(c, s, "advance", advance)
        pv = (await preview(c, s, kind="salary", month=month)).json()["data"]
        assert pv["recovered_paise"] == advance and pv["due_paise"] == salary - advance
        r = await c.post(f"{API}/captains/{s['cap']['id']}/pay-invoice", json=pay_body(kind="salary", month=month, expected_gross_paise=pv["due_paise"]), headers=s["mgr"]["h"])
        assert r.status_code == 200, r.text
        assert r.json()["data"]["paid_paise"] == salary - advance and r.json()["data"]["dues_paise"] == 0
        after = (await preview(c, s, kind="salary", month=month)).json()["data"]
        assert after["due_paise"] == 0 and after["status"] == "paid"


async def test_an_allowance_is_earned_and_paid_at_once_and_a_void_undoes_both(db):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 40})
        await jobs(db, s, 1)
        owed = await dues(db, s["cap"]["id"])
        books = await finance_total(db, s)
        row = await _money(c, s, "allowance", 20000)
        assert await dues(db, s["cap"]["id"]) == owed  # nothing to recover, nothing extra to pay
        assert await finance_total(db, s) - books == 20000
        assert [x["amount_paise"] for x in await ledger(db, s["cap"]["id"], kind="allowance")] == [20000]
        # the commission payment is not reduced by it
        pv = (await preview(c, s, kind="commission", from_date=today(), to_date=today())).json()["data"]
        assert pv["due_paise"] == owed and pv["recovered_paise"] == 0
        r = await c.post(f"{API}/payments/{row['id']}/void", json={"reason": "Entered twice"}, headers=s["mgr"]["h"])
        assert r.status_code == 200, r.text
        assert await dues(db, s["cap"]["id"]) == owed and await finance_total(db, s) == books
        assert sum(x["amount_paise"] for x in await ledger(db, s["cap"]["id"], kind="allowance")) == 0
        assert (await reconcile(c, s))["ok"] is True
