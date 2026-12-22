"""Stage 3 — the "Needs Review" report for OLDER bookings (docs/MONEY_SINGLE_SOURCE.md §6.6, app/services/money_review_service.py).

Founder request: every previous booking whose money does not add up is HIGHLIGHTED, shows ONE plain-words suggested fix with
current → suggested numbers, and waits for an admin to approve it. Nothing is fixed by itself; a payroll-paid booking is only ever
a decision; no wallet moves; the small marker the scan leaves on a booking is a cache that clears when the booking is fixed."""
from datetime import datetime

import pytest
from bson import ObjectId

from app.services import money_backfill_service as mb
from app.services import money_check_service as mcs
from app.services import money_events as me
from app.services import money_invariants as inv
from app.services import money_review_service as mrs
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.test_captain_due_refresh import _cash_job, _stale_job
from tests.test_money_agreement import _leave_no_adjustment_rows_behind, _leave_no_bookings_behind, _no_staff_throttle  # noqa: F401
from tests.test_money_check import _CountingDB, _FakePayroll, _supervisor

pytestmark = pytest.mark.asyncio

PAYROLL = "/api/v1/payroll/money"
BOOKINGS = "/api/v1/bookings"


@pytest.fixture(autouse=True)
async def _tidy(db):
    yield
    await db.booking_adjustments.delete_many({"ledger_event": True})
    await db.settings.delete_many({"key": {"$in": [mb.STATE_KEY, me.SETTING_KEY]}})
    me.clear_flag_cache(db)


async def _scan(c, admin, center, **extra):
    r = await c.post(f"{PAYROLL}/review/scan", json={"center_id": center, "days": None, **extra}, headers=admin["h"])
    assert r.status_code == 200, r.text
    return r.json()["data"]


async def _list(c, admin, center, **params):
    r = await c.get(f"{PAYROLL}/review", params={"center_id": center, **params}, headers=admin["h"])
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _row(data, bid):
    return next((r for r in data["rows"] if r["booking_id"] == bid), None)


def _line(row, code):
    return next(f for f in row["findings"] if f["code"] == code)


# ------------------------------------------------------------------ found, highlighted, with a plain suggestion


async def test_the_1809_case_is_highlighted_with_a_suggested_fix(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _stale_job(db, s, admin)  # the captain is recorded holding the bill; the customer paid ₹9 less
    async with h.client() as c:
        scan = await _scan(c, admin, s["center_id"])
        assert scan["flagged"] >= 1 and scan["done"] and scan["scanned"] >= 1
        data = await _list(c, admin, s["center_id"])
    row = _row(data, bid)
    assert row and row["status"] == "fix" and row["total"] == pytest.approx(bill - 9) and row["received"] == pytest.approx(bill - 9)
    assert row["booking_number"] and row["customer_name"] and row["center_name"] and "car_type" in row and "service" in row
    d4 = _line(row, "D4")
    assert d4["status"] == "can_fix" and d4["name"] == "Captain Cash"
    assert d4["suggestion"] == (f"Captain cash held shows {inv._inr(bill)} but the customer paid {inv._inr(bill - 9)} — lower the captain's held cash to {inv._inr(bill - 9)}.")
    assert d4["current"] == pytest.approx(bill) and d4["suggested"] == pytest.approx(bill - 9)
    assert [a["type"] for a in d4["actions"]] == ["fix"] and d4["actions"][0]["label"] == "Approve Fix"
    marker = (await fb.doc(db, bid))["money_review"]
    assert marker["codes"] == ["D4"] and marker["status"] == "fix"
    assert data["counts"]["fix"] >= 1 and data["total"] >= 1


async def test_the_76_after_payment_discount_case_is_highlighted(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _cash_job(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {
        "total_amount": bill - 76, "amount_paid": bill - 76, "amount_due": 0, "captain_cash_collected": bill - 76,
    }})  # the discount landed after the money was recorded: paid_cash still says the old bill
    async with h.client() as c:
        await _scan(c, admin, s["center_id"])
        row = _row(await _list(c, admin, s["center_id"]), bid)
    d1 = _line(row, "D1")
    assert d1["status"] == "can_fix"
    assert d1["suggestion"] == f"Cash and online add up to {inv._inr(bill)} but the customer paid {inv._inr(bill - 76)} — lower the cash received to {inv._inr(bill - 76)}."
    assert d1["current"] == pytest.approx(bill) and d1["suggested"] == pytest.approx(bill - 76)


async def test_can_fix_and_needs_your_decision_are_told_apart(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _cash_job(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"amount_paid": bill + 50}})  # received above the bill: the reference itself is inconsistent
    async with h.client() as c:
        await _scan(c, admin, s["center_id"])
        data = await _list(c, admin, s["center_id"])
        row = _row(data, bid)
        d3 = _line(row, "D3")
        assert row["status"] == "decide" and d3["status"] == "needs_decision"
        assert d3["suggestion"] == f"The customer paid {inv._inr(bill + 50)} against a bill of {inv._inr(bill)} — refund the extra, or leave it as it is."
        assert {a["type"] for a in d3["actions"]} == {"leave", "open"}  # never an 'Approve Fix': nothing safe to copy
        # asking for the fix anyway changes nothing
        r = await c.post(f"{PAYROLL}/review/fix-selected", json={"items": [{"booking_id": bid, "code": "D3"}]}, headers=admin["h"])
        assert r.status_code == 200 and r.json()["data"]["needs_decision"][0]["status"] == "needs_decision"
        by_status = await _list(c, admin, s["center_id"], status="decide")
        assert _row(by_status, bid) and (await _list(c, admin, s["center_id"], status="fix"))["rows"] == []
        assert _row(await _list(c, admin, s["center_id"], code="D3"), bid)
    assert (await fb.doc(db, bid))["amount_paid"] == bill + 50


# ------------------------------------------------------------------ approve: once, individually re-checked, nothing else moves


async def test_approving_a_fix_corrects_it_exactly_once_and_clears_the_marker(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _stale_job(db, s, admin)
    cap_wallet = await fb.hb.wallet(db, s["cap"]["id"])
    credits = await db.customer_wallet_ledger.count_documents({"customer_id": s["cu"]["id"]})
    payroll_rows = await db.payroll_ledger.count_documents({})
    before = await fb.doc(db, bid)
    async with h.client() as c:
        await _scan(c, admin, s["center_id"])
        assert (await fb.doc(db, bid)).get("money_review")
        flagged = await c.get(BOOKINGS, params={"needs_money_review": True, "service_center_id": s["center_id"]}, headers=admin["h"])
        assert flagged.status_code == 200 and bid in str(flagged.json()["data"])
        r = await c.post(f"{PAYROLL}/review/fix-selected", json={"items": [{"booking_id": bid, "code": "D4"}]}, headers=admin["h"])
        assert r.status_code == 200, r.text
        out = r.json()["data"]
        assert [x["status"] for x in out["fixed"]] == ["fixed"] and out["fixed"][0]["was"] == pytest.approx(bill) and out["fixed"][0]["now"] == pytest.approx(bill - 9)
        again = await c.post(f"{PAYROLL}/review/fix-selected", json={"items": [{"booking_id": bid, "code": "D4"}]}, headers=admin["h"])
        assert again.json()["data"]["already_correct"][0]["status"] == "already_correct" and not again.json()["data"]["fixed"]
        data = await _list(c, admin, s["center_id"])
        assert _row(data, bid) is None
        gone = await c.get(BOOKINGS, params={"needs_money_review": True, "service_center_id": s["center_id"]}, headers=admin["h"])
        assert bid not in str(gone.json()["data"])
    d = await fb.doc(db, bid)
    assert "money_review" not in d  # the marker cleared with the fix
    assert d["captain_cash_collected"] == pytest.approx(bill - 9)
    # nothing else moved: totals, the customer's wallet, payroll
    for k in ("total_amount", "amount_paid", "discount_amount", "tip_amount"):
        assert d.get(k) == before.get(k), k
    assert await db.customer_wallet_ledger.count_documents({"customer_id": s["cu"]["id"]}) == credits
    assert await db.customer_wallet_ledger.count_documents({"booking_id": bid, "amount": {"$gt": 0}}) == 0
    assert await db.payroll_ledger.count_documents({}) == payroll_rows
    assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(cap_wallet + 9)  # the captain's held cash moved, as Part K does
    assert await db.booking_adjustments.count_documents({"booking_id": bid, "kind": "legacy_correction", "code": "D4"}) == 1


async def test_fix_selected_rechecks_every_row_at_its_own_click(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    stale, bill = await _stale_job(db, s, admin)
    async with h.client() as c:
        r = await c.post(f"{PAYROLL}/review/fix-selected", json={"items": [
            {"booking_id": stale, "code": "D4"},     # still wrong -> fixed
            {"booking_id": stale, "code": "D9"},     # not wrong at all -> nothing to fix
            {"booking_id": str(ObjectId()), "code": "D4"},  # no such booking -> refused
        ]}, headers=admin["h"])
    out = r.json()["data"]
    assert [x["code"] for x in out["fixed"]] == ["D4"] and [x["code"] for x in out["already_correct"]] == ["D9"] and len(out["refused"]) == 1
    assert (await fb.doc(db, stale))["captain_cash_collected"] == pytest.approx(bill - 9)


# ------------------------------------------------------------------ payroll already paid: a decision, never a rewrite


async def test_a_payroll_paid_booking_is_a_decision_and_is_never_fixed_automatically(db, monkeypatch):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _bill = await _cash_job(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {
        "commission_captain_id": s["cap"]["id"], "commission_posted_paise": 100000, "commission_paid_target_paise": 80000,
        "commission_settled_by": {s["cap"]["id"]: 100000},
    }})
    monkeypatch.setattr(mcs, "_payroll_module", lambda: _FakePayroll(bid, s["cap"]["id"]))
    ledger = await db.payroll_ledger.count_documents({})
    async with h.client() as c:
        await _scan(c, admin, s["center_id"])
        row = _row(await _list(c, admin, s["center_id"]), bid)
        assert row and row["status"] == "decide"
        pay = _line(row, "PAYROLL")
        assert pay["status"] == "needs_decision" and pay["suggestion"].startswith("Needs Your Decision: Payroll Already Paid — Add A Correction Entry?")
        assert (pay["current"], pay["suggested"], pay["difference"]) == (1000.0, 800.0, -200.0)
        assert [a["type"] for a in pay["actions"]] == ["payroll_add", "payroll_leave"] and pay["items"][0]["captain_id"] == s["cap"]["id"]
        assert not any(f["code"] in ("D10", "X2") for f in row["findings"])  # the dedicated line replaces the plain 'commission differs'
        # approving it as a plain fix is refused — payroll is the admin's explicit 'Add Dated Entry' only
        r = await c.post(f"{PAYROLL}/review/fix-selected", json={"items": [{"booking_id": bid, "code": "D10"}]}, headers=admin["h"])
    assert r.json()["data"]["needs_decision"][0]["status"] == "needs_decision" and not r.json()["data"]["fixed"]
    d = await fb.doc(db, bid)
    assert d["commission_posted_paise"] == 100000 and d["commission_settled_by"] == {s["cap"]["id"]: 100000}
    assert await db.payroll_ledger.count_documents({}) == ledger


# ------------------------------------------------------------------ the marker is only a cache; the history line is information


async def test_a_stale_marker_clears_itself_the_first_time_the_row_is_read(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _ = await _cash_job(db, s)  # a clean booking
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"money_review": {"codes": ["D4"], "status": "fix", "at": datetime.utcnow()}}})
    async with h.client() as c:
        data = await _list(c, admin, s["center_id"])
    assert _row(data, bid) is None and data["cleared"] >= 1
    assert "money_review" not in await fb.doc(db, bid)


async def test_a_history_that_fell_behind_is_information_only(db):
    s = await fb.rig(db)
    bid, _ = await _cash_job(db, s)
    assert await mb.MoneyBackfillService(db).open_booking(bid, actor={"id": "a", "role": "admin"}) == "opened"
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"captain_earning": 123.0}})  # a writer that skipped the log
    lines = (await mrs.MoneyReviewService(db).analyse([await fb.doc(db, bid)]))[bid]
    e1 = next(i for i in lines if i["code"] == "E1")
    assert e1["status"] == "info" and e1["actions"] == [] and "captain_earning" in e1["suggestion"]
    assert mrs.marker_of([e1]) is None  # information never flags a booking


async def test_the_review_marker_never_reaches_a_customer_or_captain(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _ = await _stale_job(db, s, admin)
    async with h.client() as c:
        await _scan(c, admin, s["center_id"])
        staff = (await c.get(f"{BOOKINGS}/{bid}", headers=admin["h"])).json()["data"]
        assert staff["money_review"]["status"] == "fix"
        for who in (s["cu"], s["cap"]):
            assert "money_review" not in (await c.get(f"{BOOKINGS}/{bid}", headers=who["h"])).json()["data"]


# ------------------------------------------------------------------ scan: bounded, resumable, writes only markers


async def test_the_scan_walks_in_bounded_slices_and_writes_only_markers(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _ = await _stale_job(db, s, admin)
    before = await fb.doc(db, bid)
    svc = mrs.MoneyReviewService(db)
    got = await svc.scan(days=None, center_id=s["center_id"], limit=1)
    assert got["scanned"] == 1 and got["next_cursor"]
    done = await svc.scan(days=None, center_id=s["center_id"], cursor=got["next_cursor"], limit=500)
    assert done["done"]
    after = await fb.doc(db, bid)
    assert {k: v for k, v in after.items() if k not in ("money_review", "updated_at")} == {k: v for k, v in before.items() if k not in ("money_review", "updated_at")}
    assert after["money_rev"] == before["money_rev"]  # a cache write, not a money write
    assert after["money_review"]["codes"] == ["D4"]
    # nothing to do the second time: the marker is not rewritten
    marker_at = after["money_review"]["at"]
    await svc.scan(days=None, center_id=s["center_id"])
    assert (await fb.doc(db, bid))["money_review"]["at"] == marker_at


# ------------------------------------------------------------------ cost + access


async def test_a_page_of_fifty_reads_each_table_once(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    docs = []
    for _ in range(2):
        bid, _bill = await _stale_job(db, s, admin) if not docs else (await _cash_job(db, s))
        docs.append(await fb.doc(db, bid))
        break
    one = _CountingDB(db)
    await mrs.MoneyReviewService(one).analyse(docs[:1])
    many = _CountingDB(db)
    got = await mrs.MoneyReviewService(many).analyse([{**docs[0], "_id": ObjectId()} for _ in range(50)])  # 50 rows
    assert len(got) == 50 and len(many.queries) == len(one.queries) <= 14, (one.queries, many.queries)


async def test_the_review_routes_are_admin_only(db, cleanup):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _ = await _stale_job(db, s, admin)
    _, sup = await _supervisor(db, cleanup, {"finance": {"view": True, "edit": True}})
    scan = {"center_id": s["center_id"]}
    fix = {"items": [{"booking_id": bid, "code": "D4"}]}
    async with h.client() as c:
        for who in (s["mgr"]["h"], s["cap"]["h"], s["cu"]["h"], sup):
            assert (await c.post(f"{PAYROLL}/review/scan", json=scan, headers=who)).status_code == 403
            assert (await c.get(f"{PAYROLL}/review", headers=who)).status_code == 403
            assert (await c.post(f"{PAYROLL}/review/fix-selected", json=fix, headers=who)).status_code == 403
        assert (await c.get(f"{PAYROLL}/review")).status_code in (401, 403)
        assert (await c.post(f"{PAYROLL}/review/scan", json={"limit": 5000}, headers=admin["h"])).status_code == 422
        assert (await c.post(f"{PAYROLL}/review/fix-selected", json={"items": [{"booking_id": "x", "code": "D4"}]}, headers=admin["h"])).status_code == 422
        assert (await c.get(f"{PAYROLL}/review", params={"status": "bogus"}, headers=admin["h"])).status_code == 422
    assert (await fb.doc(db, bid))["captain_cash_collected"] > 0 and "money_review" not in await fb.doc(db, bid)  # nobody changed anything


async def test_the_admin_center_list_filters_to_the_bookings_that_need_a_money_review(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    stale, _ = await _stale_job(db, s, admin)
    async with h.client() as c:
        await _scan(c, admin, s["center_id"])
        flagged = await c.get(f"{BOOKINGS}/center/{s['center_id']}", params={"needs_money_review": True}, headers=admin["h"])
        assert flagged.status_code == 200, flagged.text
        ids = [b["id"] for b in flagged.json()["data"]]
        assert stale in ids
        for i in ids:  # only marked bookings come back
            assert (await fb.doc(db, i)).get("money_review"), i
        everything = await c.get(f"{BOOKINGS}/center/{s['center_id']}", headers=admin["h"])
        assert stale in [b["id"] for b in everything.json()["data"]]


# ------------------------------------------------------------------ 12-21: ONE list for the Finance / cash dialogs (pre-filtered)


async def test_the_cash_and_finance_dialogs_open_the_same_list_narrowed_by_check_and_captain(db):
    """`code` may be a list ('D4,D1,D3') and `captain_id` narrows to one captain's jobs — the same endpoint, the same rows."""
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _ = await _stale_job(db, s, admin)  # the ₹1,809 / ₹1,800 shape (D4)
    center = (await fb.doc(db, bid))["service_center_id"]
    captain = (await fb.doc(db, bid))["captain_id"]
    async with h.client() as c:
        await _scan(c, admin, center)
        assert _row(await _list(c, admin, center, code="D4,D1,D3"), bid)
        assert _row(await _list(c, admin, center, code="D4,D1,D3", captain_id=captain), bid)
        assert _row(await _list(c, admin, center, code="D9,D11"), bid) is None  # other checks only
        assert _row(await _list(c, admin, center, captain_id="0" * 24), bid) is None  # another captain's jobs
        bad = await c.get(f"{PAYROLL}/review", params={"code": "D4;drop"}, headers=admin["h"])
        assert bad.status_code == 422  # a typed pattern, never a free string


def test_this_year_is_a_named_analytics_period():
    from app.services.kpi_service import resolve_period
    from app.utils.timezone import now_ist

    s, e, ps, pe = resolve_period("this_year", None, None)
    today = now_ist().replace(hour=0, minute=0, second=0, microsecond=0)
    assert (s.month, s.day, s.year) == (1, 1, today.year) and e == today.replace(hour=0) + (e - today.replace(hour=0)) and (e - s).days >= 1
    assert pe == s and ps < s


async def test_the_handed_in_case_reads_in_plain_words_with_fix_and_leave(db):
    """BK0230 shape in the review list: 'Correct Cash To ₹X' beside 'Leave As It Is' (never an auto-fix); nobody is owed anything."""
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _cash_job(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {
        "total_amount": bill - 9, "amount_paid": bill - 9, "amount_due": 0.0, "paid_cash": bill, "captain_cash_collected": bill, "captain_cash_returned": bill,
        "manager_discount": 9.0, "discount_amount": 9.0,
    }})
    async with h.client() as c:
        await _scan(c, admin, s["center_id"])
        row = _row(await _list(c, admin, s["center_id"]), bid)
    line = _line(row, "D1")
    assert line["status"] == "needs_decision" and [a["type"] for a in line["actions"]] == ["fix", "leave", "open"]
    assert line["actions"][0]["label"] == f"Correct Cash To {inv._inr(bill - 9)}"
    assert "already handed it in" in line["suggestion"] and "does not change" in line["suggestion"] and "owed" not in line["suggestion"].lower()