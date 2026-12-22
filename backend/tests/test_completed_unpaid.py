"""'Completed, Payment Due' (founder 12-22): a booking staff mark completed that still owes money must say WHY, and the person who
closes it instead of the captain must be ASKED how it was paid (after any discount) — never closed silently.

  D12   completed + still due, a while after completion -> Money Check 'decide' (never 'All Money Checks Pass'), never auto-fixed
  How Was It Paid?   Mark As Done / Complete For Captain / admin edit to Completed: paid cash / paid online / part paid / not paid
  Record Payment     manager (own center) / admin records what was really received later; the 'completed with payment due' stamp goes
"""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services import booking_money as bm
from app.services import money_check_service as mcs
from app.services import money_invariants as inv
from app.services import money_review_service as mrs
from app.services.money_service import MoneyService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.test_discount_entry_points import _today_job

pytestmark = pytest.mark.asyncio

BOOKINGS = "/api/v1/bookings"


@pytest.fixture(autouse=True)
def _marked_done_on_the_bookings_day(monkeypatch):
    monkeypatch.setattr("app.services.booking_service._ist_today", lambda: "2999-12-31")


def _row(**kw) -> dict:
    base = {
        "status": "completed", "total_amount": 720.0, "amount_paid": 0.0, "amount_due": 720.0, "payment_status": "pending", "payment_method": "cash",
        "completed_at": datetime.now(timezone.utc) - timedelta(hours=2),
    }
    return {**base, **kw}


# ------------------------------------------------------------------ D12 (pure)


def test_d12_flags_a_completed_booking_that_still_owes_after_the_grace_period():
    f = inv.check_d12(_row())
    assert [x["code"] for x in f] == ["D12"] and f[0]["severity"] == "decide" and f[0]["needs_decision"] and not f[0]["fixable_to_received"]
    assert "Completed But ₹720 Is Still Due" in f[0]["message"] and f[0]["found"] == 720.0 and f[0]["expected"] == 0.0


def test_d12_waits_for_the_captain_to_collect():
    assert inv.check_d12(_row(completed_at=datetime.now(timezone.utc) - timedelta(minutes=5))) == []
    assert inv.check_d12(_row(completed_at=datetime.now(timezone.utc) - timedelta(minutes=inv.COMPLETED_UNPAID_GRACE_MINUTES + 1)))


def test_d12_never_flags_what_is_not_a_completed_unpaid_booking():
    assert inv.check_d12(_row(status="cancelled")) == []
    assert inv.check_d12(_row(is_deleted=True)) == []
    assert inv.check_d12(_row(status="assigned")) == []
    assert inv.check_d12(_row(amount_paid=720.0, amount_due=0.0, payment_status="paid")) == []  # paid
    assert inv.check_d12(_row(total_amount=0.0, amount_due=0.0, subscription_id="s1")) == []  # a plan wash covered in full
    assert inv.check_d12(_row(payment_status="refund_due")) == []


def test_d12_without_a_completion_time_on_an_old_row_is_flagged_not_hidden():
    assert inv.check_d12(_row(completed_at=None, closed_at=None))


def test_d12_is_in_the_row_checks_the_chip_and_the_review_line():
    b = _row()
    assert "D12" in inv.codes(inv.check_booking(b)) and mcs.flags_for(b)["money_chip"] == "decide"
    finding = inv.check_d12(b)[0]
    line = mrs.suggest({**b, "completed_unpaid": {"reason": "Customer Will Pay Later"}}, finding)
    assert line["name"] == "Completed, Payment Due" and line["status"] == "needs_decision"
    assert "₹720 is still due" in line["suggestion"] and "Customer Will Pay Later" in line["suggestion"]
    assert [a["type"] for a in line["actions"]][:1] == ["pay"] and {"leave", "open"} <= {a["type"] for a in line["actions"]}
    assert not any(a["type"] == "fix" for a in line["actions"])  # nothing is ever invented


async def test_the_drawer_check_never_says_all_pass_for_a_completed_unpaid_booking(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _ = await _today_job(db, s, captain_stage="captain_on_the_way")
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"status": "completed", "completed_at": datetime.now(timezone.utc) - timedelta(hours=3)}})
    async with h.client() as c:
        data = (await c.get(f"{BOOKINGS}/{bid}/money-check", headers=admin["h"])).json()["data"]
        assert not data["clean"] and "D12" in {f["code"] for f in data["findings"]}
        row = (await c.get(f"{BOOKINGS}/{bid}", headers=admin["h"])).json()["data"]
        assert row["money_chip"] == "decide" and "D12" in row["money_flags"]


# ------------------------------------------------------------------ Mark As Done: 'How Was It Paid?'


async def _mark_done(c, headers, bid, **body):
    return await c.post(f"{BOOKINGS}/{bid}/mark-done", json={"send_whatsapp": False, **body}, headers=headers)


async def _no_wallet_rows(db, bid) -> int:
    return await db.customer_wallet_ledger.count_documents({"booking_id": bid})


@pytest.mark.parametrize("outcome,method", [("paid_cash", "cash"), ("paid_online", "online")])
async def test_mark_done_paid_in_full_records_the_whole_due_by_that_method(db, outcome, method):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s)
    async with h.client() as c:
        r = await _mark_done(c, s["mgr"]["h"], bid, payment_outcome=outcome)
    assert r.status_code == 200, r.text
    d = await fb.doc(db, bid)
    assert d["status"] == "completed" and d["payment_status"] == "paid" and bm.amount_due(d) == 0 and not d.get("completed_unpaid")
    cash, online = bm.received_by_method(d)
    assert (cash, online) == ((bill, 0.0) if method == "cash" else (0.0, bill))
    assert await _no_wallet_rows(db, bid) == 0


async def test_mark_done_discount_comes_first_then_the_payment_is_on_the_discounted_bill(db):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s)
    async with h.client() as c:
        r = await _mark_done(c, s["mgr"]["h"], bid, discount_amount=9, discount_reason="Paid less", payment_outcome="paid_cash")
    assert r.status_code == 200, r.text
    d = await fb.doc(db, bid)
    assert d["total_amount"] == pytest.approx(bill - 9) and d["paid_cash"] == pytest.approx(bill - 9) and d["amount_paid"] == pytest.approx(bill - 9)
    assert bm.amount_due(d) == 0 and await _no_wallet_rows(db, bid) == 0


async def test_mark_done_part_paid_records_only_what_was_received_and_stamps_the_rest(db):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s)
    async with h.client() as c:
        r = await _mark_done(c, s["mgr"]["h"], bid, payment_outcome="part_paid", amount_received=100, payment_method="online")
    assert r.status_code == 200, r.text
    d = await fb.doc(db, bid)
    assert d["status"] == "completed" and d["amount_paid"] == 100.0 and bm.received_by_method(d) == (0.0, 100.0)
    assert bm.amount_due(d) == pytest.approx(bill - 100) and d["payment_status"] == "partially_paid"
    assert d["completed_unpaid"]["reason"] == "Part Paid" and d["completed_unpaid"]["by"]


async def test_mark_done_not_paid_records_nothing_and_says_why(db):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s)
    async with h.client() as c:
        r = await _mark_done(c, s["mgr"]["h"], bid, payment_outcome="not_paid", unpaid_reason="Customer Will Pay Later")
    assert r.status_code == 200, r.text
    d = await fb.doc(db, bid)
    assert d["status"] == "completed" and bm.amount_due(d) == pytest.approx(bill) and d["amount_paid"] in (0, 0.0, None)
    assert d["completed_unpaid"]["reason"] == "Customer Will Pay Later"
    assert (d.get("paid_cash") or 0) == 0 and (d.get("paid_online") or 0) == 0
    assert await _no_wallet_rows(db, bid) == 0


async def test_mark_done_from_an_older_app_is_not_paid_never_an_invented_payment(db):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s)
    async with h.client() as c:
        r = await _mark_done(c, s["mgr"]["h"], bid)  # no payment_outcome at all
    assert r.status_code == 200, r.text  # never refused
    d = await fb.doc(db, bid)
    assert bm.amount_due(d) == pytest.approx(bill) and d["completed_unpaid"]["reason"] == "No Payment Decision Recorded"


async def test_mark_done_refuses_a_bad_answer_before_anything_closes(db):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s)
    async with h.client() as c:
        assert (await _mark_done(c, s["mgr"]["h"], bid, payment_outcome="not_paid")).status_code == 400  # no reason
        assert (await _mark_done(c, s["mgr"]["h"], bid, payment_outcome="part_paid")).status_code == 400  # no amount
        over = await _mark_done(c, s["mgr"]["h"], bid, payment_outcome="part_paid", amount_received=int(bill) + 50)
        assert over.status_code == 400 and "more than" in over.text
    assert (await fb.doc(db, bid))["status"] != "completed"  # nothing closed


async def test_the_unpaid_stamp_is_hidden_from_the_customer_and_the_captain(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _ = await _today_job(db, s)
    async with h.client() as c:
        await _mark_done(c, s["mgr"]["h"], bid, payment_outcome="not_paid", unpaid_reason="Customer Will Pay Later")
        assert (await c.get(f"{BOOKINGS}/{bid}", headers=admin["h"])).json()["data"]["completed_unpaid"]["reason"] == "Customer Will Pay Later"
        view = (await c.get(f"{BOOKINGS}/{bid}", headers=s["cu"]["h"])).json()["data"]
        assert "completed_unpaid" not in view


# ------------------------------------------------------------------ Complete For Captain


async def _complete(c, headers, bid, **body):
    return await c.post(f"{BOOKINGS}/{bid}/complete-for-captain", json={"reason": "His phone died at the door", **body}, headers=headers)


@pytest.mark.parametrize("outcome,method", [("paid_cash", "cash"), ("paid_online", "online")])
async def test_complete_for_captain_paid_in_full(db, outcome, method):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s, captain_stage="captain_on_the_way")
    async with h.client() as c:
        r = await _complete(c, s["mgr"]["h"], bid, payment_outcome=outcome)
    assert r.status_code == 200, r.text
    d = await fb.doc(db, bid)
    assert d["status"] == "completed" and bm.amount_due(d) == 0 and not d.get("completed_unpaid")
    assert bm.received_by_method(d) == ((bill, 0.0) if method == "cash" else (0.0, bill))
    assert (d.get("captain_cash_collected") or 0) == 0  # the manager took it, never a captain's cash


async def test_complete_for_captain_part_paid_and_the_captain_collects_the_rest(db):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s, captain_stage="captain_on_the_way")
    async with h.client() as c:
        r = await _complete(c, s["mgr"]["h"], bid, discount_amount=9, payment_outcome="part_paid", amount_received=50, payment_method="cash")
    assert r.status_code == 200, r.text
    d = await fb.doc(db, bid)
    assert d["total_amount"] == pytest.approx(bill - 9) and d["amount_paid"] == 50.0 and bm.amount_due(d) == pytest.approx(bill - 9 - 50)
    assert d["completed_unpaid"]["reason"] == "Part Paid"


async def test_complete_for_captain_not_paid_yet_stamps_it(db):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s, captain_stage="captain_on_the_way")
    async with h.client() as c:
        r = await _complete(c, s["mgr"]["h"], bid, payment_outcome="not_paid", unpaid_reason="Captain Will Collect It")
    assert r.status_code == 200, r.text
    d = await fb.doc(db, bid)
    assert d["status"] == "completed" and bm.amount_due(d) == pytest.approx(bill) and d["completed_unpaid"]["reason"] == "Captain Will Collect It"


async def test_complete_for_captain_payment_failure_rolls_the_whole_close_back(db, monkeypatch):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s, captain_stage="captain_on_the_way")

    async def boom(*a, **k):
        raise RuntimeError("payment write failed")

    monkeypatch.setattr(MoneyService, "apply_payment", boom)
    async with h.client() as c:
        r = await _complete(c, s["mgr"]["h"], bid, discount_amount=9, payment_outcome="paid_cash")
    assert r.status_code == 500
    d = await fb.doc(db, bid)
    assert d["status"] == "captain_on_the_way" and not d.get("manager_discount") and not d.get("completed_unpaid")


async def test_complete_for_captain_the_older_payment_choice_still_works(db):
    s = await fb.rig(db)
    bid, bill = await _today_job(db, s, captain_stage="captain_on_the_way")
    async with h.client() as c:
        r = await _complete(c, s["mgr"]["h"], bid, payment="cash")
    assert r.status_code == 200, r.text
    assert bm.amount_due(await fb.doc(db, bid)) == 0


# ------------------------------------------------------------------ the admin edit to Completed


async def _admin_complete(c, admin, bid, **body):
    return await c.patch(
        f"/api/v1/admin/bookings/{bid}", json={"status": "completed", "force_status": True, "reason": "Captain forgot to close it", **body}, headers=admin["h"],
    )


async def test_admin_edit_to_completed_with_payment_records_it_in_the_same_edit(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _today_job(db, s, captain_stage="service_started")
    async with h.client() as c:
        r = await _admin_complete(c, admin, bid, payment_outcome="paid_cash")
    assert r.status_code == 200, r.text
    d = await fb.doc(db, bid)
    assert d["status"] == "completed" and bm.amount_due(d) == 0 and bm.received_by_method(d)[0] == pytest.approx(bill) and not d.get("completed_unpaid")


async def test_admin_edit_to_completed_without_an_answer_is_stamped_unpaid(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _today_job(db, s, captain_stage="service_started")
    async with h.client() as c:
        r = await _admin_complete(c, admin, bid)  # an older admin screen
    assert r.status_code == 200, r.text
    d = await fb.doc(db, bid)
    assert d["status"] == "completed" and bm.amount_due(d) == pytest.approx(bill) and d["completed_unpaid"]["reason"] == "No Payment Decision Recorded"


async def test_admin_edit_to_completed_not_paid_needs_a_reason_and_over_due_is_refused(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _today_job(db, s, captain_stage="service_started")
    async with h.client() as c:
        assert (await _admin_complete(c, admin, bid, payment_outcome="not_paid")).status_code == 400
        assert (await _admin_complete(c, admin, bid, payment_outcome="part_paid", amount_received=int(bill) + 10)).status_code == 400
        ok = await _admin_complete(c, admin, bid, payment_outcome="not_paid", unpaid_reason="Customer Will Pay Later")
    assert ok.status_code == 200, ok.text
    assert (await fb.doc(db, bid))["completed_unpaid"]["reason"] == "Customer Will Pay Later"


# ------------------------------------------------------------------ Record Payment (a completed booking that still owes)


async def _completed_unpaid(db, s) -> tuple[str, float]:
    bid, bill = await _today_job(db, s)
    async with h.client() as c:
        r = await _mark_done(c, s["mgr"]["h"], bid, payment_outcome="not_paid", unpaid_reason="Customer Will Pay Later")
    assert r.status_code == 200, r.text
    return bid, bill


async def test_record_payment_part_then_the_rest_clears_the_stamp(db):
    s = await fb.rig(db)
    bid, bill = await _completed_unpaid(db, s)
    async with h.client() as c:
        first = await c.post(f"{BOOKINGS}/{bid}/staff-payment", json={"amount": 100, "method": "cash", "idempotency_key": "pay-100-a"}, headers=s["mgr"]["h"])
        assert first.status_code == 200, first.text
        again = await c.post(f"{BOOKINGS}/{bid}/staff-payment", json={"amount": 100, "method": "cash", "idempotency_key": "pay-100-a"}, headers=s["mgr"]["h"])
        assert again.status_code == 200  # the same request twice records it once
        d = await fb.doc(db, bid)
        assert d["amount_paid"] == 100.0 and bm.amount_due(d) == pytest.approx(bill - 100) and d.get("completed_unpaid")
        rest = await c.post(f"{BOOKINGS}/{bid}/staff-payment", json={"amount": int(bill - 100), "method": "online", "idempotency_key": "pay-rest-b"}, headers=s["mgr"]["h"])
        assert rest.status_code == 200, rest.text
    d = await fb.doc(db, bid)
    assert bm.amount_due(d) == 0 and d["payment_status"] == "paid" and not d.get("completed_unpaid")
    assert await _no_wallet_rows(db, bid) == 0


async def test_record_payment_refuses_more_than_due_a_stranger_and_a_booking_that_is_not_completed(db):
    s = await fb.rig(db)
    other = await fb.rig(db)
    bid, bill = await _completed_unpaid(db, s)
    open_id, _ = await _today_job(db, s)
    async with h.client() as c:
        over = await c.post(f"{BOOKINGS}/{bid}/staff-payment", json={"amount": int(bill) + 1, "method": "cash"}, headers=s["mgr"]["h"])
        assert over.status_code == 400 and "more than" in over.text
        assert (await c.post(f"{BOOKINGS}/{bid}/staff-payment", json={"amount": 5, "method": "cash"}, headers=other["mgr"]["h"])).status_code in (403, 404)
        for who in (s["cu"], s["cap"]):
            assert (await c.post(f"{BOOKINGS}/{bid}/staff-payment", json={"amount": 5, "method": "cash"}, headers=who["h"])).status_code == 403
        assert (await c.post(f"{BOOKINGS}/{open_id}/staff-payment", json={"amount": 5, "method": "cash"}, headers=s["mgr"]["h"])).status_code == 400
    assert (await fb.doc(db, bid)).get("amount_paid") in (0, 0.0, None)


# ------------------------------------------------------------------ the quick filter


async def test_the_completed_payment_due_filter_lists_only_those(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    unpaid, _ = await _completed_unpaid(db, s)
    paid, _ = await _today_job(db, s)
    async with h.client() as c:
        await _mark_done(c, s["mgr"]["h"], paid, payment_outcome="paid_cash")
        mine = (await c.get(f"{BOOKINGS}/center/{s['center_id']}?payment_due=true&page_size=50", headers=s["mgr"]["h"])).json()
        ids = {b["id"] for b in mine["data"]}
        assert unpaid in ids and paid not in ids
        every = (await c.get(f"{BOOKINGS}?payment_due=true&page_size=100", headers=admin["h"])).json()
        assert unpaid in {b["id"] for b in every["data"]}
