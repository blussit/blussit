"""Money Check (12-21, docs/MONEY_SINGLE_SOURCE.md §5.4 / §6): the list chip, the per-booking check, Money Health, Legacy
Correction and 'Leave As It Is'.

The reported case — the captain recorded as holding ₹1,809, the customer paid ₹1,800 — is the worked example. A fix repairs only
money FIELDS to the booking's own received amount: no customer wallet, no total, no discounts report, and it never posts into
payroll (a paid booking becomes 'Needs Your Decision', not a rewrite)."""
from datetime import datetime, timezone

import pytest
from bson import ObjectId

from app.services import booking_money as bm
from app.services import money_check_service as mcs
from app.services.customer_wallet_service import CustomerWalletService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.test_captain_due_refresh import _cash_job, _stale_job

pytestmark = pytest.mark.asyncio

PAYROLL = "/api/v1/payroll/money"
BOOKINGS = "/api/v1/bookings"


async def _check(c, headers, bid):
    return await c.get(f"{BOOKINGS}/{bid}/money-check", headers=headers)


async def _fix(c, headers, bid, code):
    r = await c.post(f"{PAYROLL}/{bid}/fix", json={"code": code}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _codes(payload):
    return sorted({f["code"] for f in payload["findings"]})


# ------------------------------------------------------------------ the chip (pure, no queries)


async def test_chip_is_clean_fix_decide_and_remembers_a_decision(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _cash_job(db, s)
    clean = mcs.flags_for(await fb.doc(db, bid))
    assert clean == {"money_flags": [], "money_chip": "clean"}

    bid2, _ = await _stale_job(db, s, admin)  # the ₹1,809 / ₹1,800 shape
    stale = mcs.flags_for(await fb.doc(db, bid2))
    assert stale["money_chip"] == "fix" and "D4" in stale["money_flags"]

    # received above the bill with no refund recorded: the reference itself is inconsistent -> a decision
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"amount_paid": bill + 50}})
    doc = await fb.doc(db, bid)
    assert mcs.flags_for(doc)["money_chip"] == "decide" and "D3" in mcs.flags_for(doc)["money_flags"]


async def test_the_chip_is_on_staff_lists_and_never_reaches_a_customer_or_captain(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _bill = await _stale_job(db, s, admin)
    async with h.client() as c:
        staff = (await c.get(f"{BOOKINGS}/{bid}", headers=admin["h"])).json()["data"]
        assert staff["money_chip"] == "fix" and "D4" in staff["money_flags"]
        mgr_row = (await c.get(f"{BOOKINGS}/{bid}", headers=s["mgr"]["h"])).json()["data"]
        assert mgr_row["money_chip"] == "fix"
        for who in (s["cu"], s["cap"]):
            view = (await c.get(f"{BOOKINGS}/{bid}", headers=who["h"])).json()["data"]
            assert not {"money_flags", "money_chip", "money_ack"} & set(view)


# ------------------------------------------------------------------ GET /bookings/{id}/money-check


async def test_money_check_shows_what_the_booking_says_and_what_it_should_be(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _stale_job(db, s, admin)
    async with h.client() as c:
        r = await _check(c, admin["h"], bid)
        assert r.status_code == 200, r.text
        data = r.json()["data"]
    assert data["chip"] == "fix" and not data["clean"] and data["received"] == pytest.approx(bill - 9)
    [d4] = [f for f in data["findings"] if f["code"] == "D4"]
    assert d4["booking_says"] == pytest.approx(bill) and d4["other_says"] == pytest.approx(bill - 9)
    assert d4["fix"] == {"available": True, "label": "Fix Captain Cash"} and d4["other_label"] == "It Should Be"
    assert "₹" in d4["message"] and data["payroll"] is None


async def test_money_check_access(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _ = await _stale_job(db, s, admin)
    other_center, _pin = await h.center(db)
    other_mgr = await h.manager(db, other_center)
    async with h.client() as c:
        assert (await _check(c, s["mgr"]["h"], bid)).status_code == 200  # his own center
        assert (await _check(c, other_mgr["h"], bid)).status_code == 404  # another center's: must not even confirm it exists
        for who in (s["cap"], s["cu"]):
            assert (await _check(c, who["h"], bid)).status_code == 403
        assert (await c.get(f"{BOOKINGS}/{bid}/money-check")).status_code in (401, 403)


# ------------------------------------------------------------------ Legacy Correction


async def test_fix_the_reported_case_1809_to_1800_nothing_else_moves(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _stale_job(db, s, admin)
    before = await fb.doc(db, bid)
    cust = await CustomerWalletService(db).balance(s["cu"]["id"])
    cap_wallet = await fb.hb.wallet(db, s["cap"]["id"])
    payroll_rows = await db.payroll_ledger.count_documents({"booking_id": bid})

    async with h.client() as c:
        out = await _fix(c, admin["h"], bid, "D4")
        assert out["status"] == "fixed" and out["was"] == pytest.approx(bill) and out["now"] == pytest.approx(bill - 9)

        d = await fb.doc(db, bid)
        assert d["captain_cash_collected"] == pytest.approx(bill - 9) and d["paid_cash"] == pytest.approx(bill - 9)
        for field in ("total_amount", "amount_paid", "discount_amount", "payment_status", "wallet_applied"):
            assert d.get(field) == before.get(field), field
        assert await CustomerWalletService(db).balance(s["cu"]["id"]) == pytest.approx(cust)  # no customer wallet change
        assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(cap_wallet + 9)  # the captain's own wallet follows the cash he holds
        assert await db.payroll_ledger.count_documents({"booking_id": bid}) == payroll_rows  # payroll untouched

        # the trail: an adjustment row, a history row and an audit entry naming the admin
        row = await db.booking_adjustments.find_one({"booking_id": bid, "kind": "legacy_correction"})
        assert row and row["code"] == "D4" and row["actor_id"] == admin["id"] and row["key"].startswith(f"lc:{bid}:D4:")
        note = await db.booking_status_history.find_one({"booking_id": bid, "note": {"$regex": "Captain cash corrected"}})
        assert note and f"₹{bill:,.0f} to ₹{bill - 9:,.0f}" in note["note"]
        audit = await db.audit_logs.find_one({"action": "CAPTAIN_CASH_RECONCILED", "target_id": bid})
        assert audit and audit["actor_id"] == admin["id"]

        # idempotent: the second click finds nothing to fix and writes nothing
        rev = d.get("money_rev")
        again = await _fix(c, admin["h"], bid, "D4")
        assert again["status"] == "already_correct"
        assert (await fb.doc(db, bid)).get("money_rev") == rev
        assert await db.booking_adjustments.count_documents({"booking_id": bid, "kind": "legacy_correction"}) == 1
        # and the booking is now clean
        assert (await _check(c, admin["h"], bid)).json()["data"]["clean"] is True


async def test_received_above_the_bill_is_lowered_to_the_received_amount(db):
    """The ₹76 shape: money recorded by method is above what the booking received; the cash split comes down, nothing else."""
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _cash_job(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {
        "total_amount": bill - 76, "amount_paid": bill - 76, "amount_due": 0, "captain_cash_collected": bill - 76,
    }})  # paid_cash still says `bill`
    async with h.client() as c:
        data = (await _check(c, admin["h"], bid)).json()["data"]
        assert "D1" in _codes(data)
        out = await _fix(c, admin["h"], bid, "D1")
    assert out["status"] == "fixed" and out["now"] == pytest.approx(bill - 76)
    d = await fb.doc(db, bid)
    assert d["paid_cash"] == pytest.approx(bill - 76) and d["total_amount"] == pytest.approx(bill - 76) and d["amount_paid"] == pytest.approx(bill - 76)
    assert await db.booking_adjustments.count_documents({"booking_id": bid, "kind": "legacy_correction", "code": "D1"}) == 1


async def test_a_stale_due_and_status_are_recomputed(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _bill = await _cash_job(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"amount_due": 40.0}})
    async with h.client() as c:
        assert "D2" in _codes((await _check(c, admin["h"], bid)).json()["data"])
        assert (await _fix(c, admin["h"], bid, "D2"))["status"] == "fixed"
    d = await fb.doc(db, bid)
    assert d["amount_due"] == pytest.approx(bm.amount_due(d)) == pytest.approx(0)


async def test_when_the_reference_is_not_consistent_with_the_bill_nothing_is_copied(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _cash_job(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"amount_paid": bill + 50}})
    before = await fb.doc(db, bid)
    async with h.client() as c:
        data = (await _check(c, admin["h"], bid)).json()["data"]
        d3 = [f for f in data["findings"] if f["code"] == "D3"][0]
        assert d3["needs_decision"] and d3["fix"] is None and d3["can_leave"]
        out = await _fix(c, admin["h"], bid, "D3")
        assert out["status"] == "needs_decision"
    assert await fb.doc(db, bid) == before  # not one field moved


async def test_fix_selected_fixes_each_pair_at_its_own_click(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    a, bill_a = await _stale_job(db, s, admin)
    b, _ = await _cash_job(db, s)  # nothing wrong with this one
    async with h.client() as c:
        r = await c.post(f"{PAYROLL}/fix-selected", json={"items": [{"booking_id": a, "code": "D4"}, {"booking_id": b, "code": "D4"}, {"booking_id": a, "code": "D4"}]}, headers=admin["h"])
        assert r.status_code == 200, r.text
        out = r.json()["data"]
    assert [x["booking_id"] for x in out["fixed"]] == [a]
    assert [x["booking_id"] for x in out["already_correct"]] == [b]
    assert (await fb.doc(db, a))["captain_cash_collected"] == pytest.approx(bill_a - 9)


async def test_cash_already_handed_in_is_a_decision_never_a_fix(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _stale_job(db, s, admin)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"captain_cash_returned": bill}})
    async with h.client() as c:
        out = await _fix(c, admin["h"], bid, "D4")
    assert out["status"] == "needs_decision"
    assert (await fb.doc(db, bid))["captain_cash_collected"] == pytest.approx(bill)


async def test_fixes_are_for_the_finance_section_only(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _ = await _stale_job(db, s, admin)
    async with h.client() as c:
        for who in (s["mgr"], s["cap"], s["cu"]):
            assert (await c.post(f"{PAYROLL}/{bid}/fix", json={"code": "D4"}, headers=who["h"])).status_code == 403
            assert (await c.post(f"{PAYROLL}/fix-selected", json={"items": [{"booking_id": bid, "code": "D4"}]}, headers=who["h"])).status_code == 403
            assert (await c.post(f"{PAYROLL}/{bid}/ack", json={"code": "D3", "reason": "ok ok"}, headers=who["h"])).status_code == 403
            assert (await c.get(f"{PAYROLL}/health", headers=who["h"])).status_code == 403
            assert (await c.post(f"{PAYROLL}/check-page", json={"booking_ids": [bid]}, headers=who["h"])).status_code == 403
        # typed bodies: a made-up code / a free-form field is refused before anything runs
        assert (await c.post(f"{PAYROLL}/{bid}/fix", json={"code": "$where"}, headers=admin["h"])).status_code == 422
        assert (await c.post(f"{PAYROLL}/{bid}/fix", json={"code": "D4", "extra": 1}, headers=admin["h"])).status_code == 422
    assert (await fb.doc(db, bid))["captain_cash_collected"] > bm.amount_paid_of(await fb.doc(db, bid))  # still stale


# ------------------------------------------------------------------ Leave As It Is (money_ack)


async def test_leave_as_it_is_is_remembered_until_the_numbers_move(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _cash_job(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"amount_paid": bill + 50, "paid_cash": bill + 50}})
    before_total = (await fb.doc(db, bid))["total_amount"]
    async with h.client() as c:
        assert (await c.post(f"{PAYROLL}/{bid}/ack", json={"code": "D3", "reason": "Customer overpaid, will refund by hand"}, headers=admin["h"])).status_code == 200
        d = await fb.doc(db, bid)
        ack = d["money_ack"]["D3"]
        assert ack["by"] == admin["id"] and ack["reason"] and ack["pairs"] and d["total_amount"] == before_total  # changes no number
        assert mcs.flags_for(d)["money_flags"] == [] and mcs.flags_for(d)["money_chip"] == "clean"
        rows = await db.booking_adjustments.find({"booking_id": bid, "kind": "ack"}).to_list(10)
        assert len(rows) == 1 and rows[0]["code"] == "D3"
        # the numbers move again -> the same decision no longer covers it
        await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"amount_paid": bill + 80, "paid_cash": bill + 80}})
        assert "D3" in mcs.flags_for(await fb.doc(db, bid))["money_flags"]
        # a fixable difference is not 'left': use Fix
        stale, _ = await _stale_job(db, s, admin)
        r = await c.post(f"{PAYROLL}/{stale}/ack", json={"code": "D4", "reason": "leave it please"}, headers=admin["h"])
        assert r.json()["data"]["status"] == "refused"
        # payroll differences are left from the payroll block
        assert (await c.post(f"{PAYROLL}/{bid}/ack", json={"code": "D10", "reason": "payroll one"}, headers=admin["h"])).status_code == 400


# ------------------------------------------------------------------ payroll Difference

class _FakePayroll:
    def __init__(self, booking_id, captain_id):
        self.calls = []
        self.bid, self.cid = booking_id, captain_id

    async def payroll_difference_map(self, db, bookings, session=None):
        return {self.bid: {
            "captain_id": self.cid, "posted_paise": 100000, "target_paise": 80000, "settled_paise": 100000, "done": True, "difference_paise": -20000,
            "acked": False, "reasons": ["settled_on_booking"], "items": [{"captain_id": self.cid, "posted_paise": 100000, "target_paise": 80000, "settled_paise": 100000, "difference_paise": -20000, "done": True}],
        }}

    async def add_dated_entry(self, db, booking_id, captain_id, admin, reason, session=None):
        self.calls.append(("add", booking_id, captain_id, admin.id, admin.role, reason))
        return {"duplicate": False, "amount_paise": -20000}

    async def ack_difference(self, db, booking_id, captain_id, admin, reason=None, session=None):
        self.calls.append(("leave", booking_id, captain_id, admin.id, reason))
        return {"acknowledged": True}


async def test_a_paid_booking_shows_the_payroll_decision_and_the_admin_acts_through_the_payroll_module(db, monkeypatch):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _bill = await _cash_job(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"commission_captain_id": s["cap"]["id"]}})
    fake = _FakePayroll(bid, s["cap"]["id"])
    monkeypatch.setattr(mcs, "_payroll_module", lambda: fake)
    rows_before = await db.payroll_ledger.count_documents({"booking_id": bid})
    async with h.client() as c:
        data = (await _check(c, admin["h"], bid)).json()["data"]
        p = data["payroll"]
        assert p["needs_decision"] and p["title"] == "Needs Your Decision: Payroll Already Paid — Add A New Dated Entry?"
        assert (p["posted"], p["correct"], p["difference"]) == (1000.0, 800.0, -200.0) and p["difference_text"].endswith("200")
        assert p["items"][0]["captain_name"] and not data["clean"]

        r = await c.post(f"{PAYROLL}/{bid}/payroll/add-entry", json={"captain_id": s["cap"]["id"], "reason": "Discount after payment"}, headers=admin["h"])
        assert r.status_code == 200, r.text
        r = await c.post(f"{PAYROLL}/{bid}/payroll/leave", json={"captain_id": s["cap"]["id"], "reason": "Business absorbs it"}, headers=admin["h"])
        assert r.status_code == 200, r.text
        # admin only
        for who in (s["mgr"], s["cap"], s["cu"]):
            assert (await c.post(f"{PAYROLL}/{bid}/payroll/add-entry", json={"captain_id": s["cap"]["id"], "reason": "no no no"}, headers=who["h"])).status_code == 403
    assert fake.calls == [("add", bid, s["cap"]["id"], admin["id"], "admin", "Discount after payment"), ("leave", bid, s["cap"]["id"], admin["id"], "Business absorbs it")]
    assert await db.payroll_ledger.count_documents({"booking_id": bid}) == rows_before  # this layer writes nothing into payroll itself


async def test_a_fix_on_a_payroll_done_booking_never_posts_into_payroll(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _stale_job(db, s, admin)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {
        "commission_captain_id": s["cap"]["id"], "commission_posted_paise": 15000, "commission_paid_target_paise": 15000, "commission_settled_by": {s["cap"]["id"]: 15000},
    }})
    ledger = await db.payroll_ledger.count_documents({})
    async with h.client() as c:
        assert (await _fix(c, admin["h"], bid, "D4"))["status"] == "fixed"
    d = await fb.doc(db, bid)
    assert d["commission_posted_paise"] == 15000 and d["commission_settled_by"] == {s["cap"]["id"]: 15000}
    assert await db.payroll_ledger.count_documents({}) == ledger


# ------------------------------------------------------------------ cost: one lookup per table, never per row


class _CountingColl:
    def __init__(self, coll, counter, name):
        self._c, self._n, self._name = coll, counter, name

    def __getattr__(self, attr):
        target = getattr(self._c, attr)
        if attr in ("find", "find_one", "aggregate", "count_documents"):
            def wrapped(*a, **k):
                self._n.append(self._name)
                return target(*a, **k)
            return wrapped
        return target


class _CountingDB:
    def __init__(self, db):
        self._db, self.queries = db, []

    def __getattr__(self, name):
        attr = getattr(self._db, name)
        return _CountingColl(attr, self.queries, name) if hasattr(attr, "find") else attr


async def test_the_check_reads_each_other_table_once_for_a_whole_page(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    docs = []
    for _ in range(3):
        bid, _bill = await _stale_job(db, s, admin)
        docs.append(await fb.doc(db, bid))
    one = _CountingDB(db)
    await mcs.MoneyCheckService(one).load_related(docs[:1])
    many = _CountingDB(db)
    await mcs.MoneyCheckService(many).load_related(docs * 10)  # 30 rows
    assert len(many.queries) == len(one.queries) <= 11, (one.queries, many.queries)
    # and the list chip itself is pure: it needs no database at all
    assert all(mcs.flags_for(d)["money_chip"] == "fix" for d in docs)


async def test_check_this_page_is_batched_and_capped(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    a, _ = await _stale_job(db, s, admin)
    b, _ = await _cash_job(db, s)
    async with h.client() as c:
        r = await c.post(f"{PAYROLL}/check-page", json={"booking_ids": [a, b]}, headers=admin["h"])
        assert r.status_code == 200, r.text
        rows = r.json()["data"]["rows"]
        assert rows[a]["chip"] == "fix" and "D4" in rows[a]["codes"] and rows[b]["chip"] == "clean"
        assert (await c.post(f"{PAYROLL}/check-page", json={"booking_ids": [a] * 51}, headers=admin["h"])).status_code == 422


# ------------------------------------------------------------------ Money Health


async def test_money_health_counts_per_center_and_checks_wallets_read_only(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    stale, _ = await _stale_job(db, s, admin)
    ok, _ = await _cash_job(db, s)
    # a customer wallet whose balance does not equal its rows (I10), a captain wallet off its latest row (CW3)
    cu = s["cu"]["id"]
    await CustomerWalletService(db).post(cu, 100.0, "adjustment", key="health:t1", actor_id="seed-admin", actor_role="admin", note="seed")
    await db.customer_wallets.update_one({"customer_id": cu}, {"$set": {"balance": 150.0}})
    await db.wallet_transactions.insert_one({"captain_id": s["cap"]["id"], "type": "credit", "amount": 10.0, "balance_after": 999.0, "created_at": datetime.now(timezone.utc)})
    before = await fb.doc(db, stale)
    mcs.MoneyCheckService._health_cache.clear()
    async with h.client() as c:
        r = await c.get(f"{PAYROLL}/health", params={"center_id": s["center_id"], "days": 30}, headers=admin["h"])
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        [row] = [x for x in data["by_center"] if x["service_center_id"] == s["center_id"]]
        assert row["checked"] >= 2 and row["fix"] >= 1 and row["clean"] >= 1 and data["by_code"].get("D4", 0) >= 1
        assert stale in [x["booking_id"] for x in data["samples"]] and ok not in [x["booking_id"] for x in data["samples"]]
        assert any(p["customer_id"] == cu and p["code"] == "I10" for p in data["customer_wallets"]["problems"])
        assert any(p["captain_id"] == s["cap"]["id"] and p["code"] == "CW3" for p in data["captain_wallets"]["problems"])
        # cached for 60 seconds: a booking fixed meanwhile does not change the count until it expires
        await _fix(c, admin["h"], stale, "D4")
        again = (await c.get(f"{PAYROLL}/health", params={"center_id": s["center_id"], "days": 30}, headers=admin["h"])).json()["data"]
        assert again["generated_at"] == data["generated_at"]
        mcs.MoneyCheckService._health_cache.clear()
        fresh = (await c.get(f"{PAYROLL}/health", params={"center_id": s["center_id"], "days": 30}, headers=admin["h"])).json()["data"]
        assert fresh["by_center"][0]["fix"] == row["fix"] - 1
    # reading never writes
    assert (await db.customer_wallets.find_one({"customer_id": cu}))["balance"] == 150.0
    assert before["captain_cash_collected"] != (await fb.doc(db, stale))["captain_cash_collected"]  # only the explicit Fix moved it


# ------------------------------------------------------------------ supervisors (section + center scope)


async def _supervisor(db, cleanup, permissions: dict, center_scope=None):
    from app.core.permissions import clean_permissions
    from tests.test_supervisor_rbac import _supervisor as make

    return await make(db, cleanup, clean_permissions(permissions), center_scope)


async def test_a_supervisor_needs_the_finance_section_and_stays_inside_their_centers(db, cleanup):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _ = await _stale_job(db, s, admin)
    other_center, _pin = await h.center(db)
    _, view = await _supervisor(db, cleanup, {"finance": {"view": True, "edit": False}})
    _, edit = await _supervisor(db, cleanup, {"finance": {"view": True, "edit": True}})
    _, scoped = await _supervisor(db, cleanup, {"bookings": {"view": True, "edit": False}}, [other_center])
    _, nothing = await _supervisor(db, cleanup, {"website": {"view": True, "edit": False}})
    async with h.client() as c:
        assert (await _check(c, view, bid)).status_code == 200
        assert (await c.get(f"{PAYROLL}/health", headers=view)).status_code == 200
        assert (await c.post(f"{PAYROLL}/{bid}/fix", json={"code": "D4"}, headers=view)).status_code == 403  # view is not edit
        assert (await _check(c, scoped, bid)).status_code == 404  # outside his centers: not even confirmed
        assert (await _check(c, nothing, bid)).status_code == 403
        assert (await c.post(f"{PAYROLL}/{bid}/payroll/add-entry", json={"captain_id": s["cap"]["id"], "reason": "nope nope"}, headers=edit)).status_code == 403  # payroll entries: admin only
        assert (await c.post(f"{PAYROLL}/{bid}/fix", json={"code": "D4"}, headers=edit)).status_code == 403  # the admin approves each correction


async def test_the_real_payroll_module_adds_one_dated_entry_and_clears_the_difference(db):
    """End to end with the shared payroll module (not a double): a paid booking whose commission target fell gets ONE new
    dated row; nothing already paid is rewritten and a second click adds nothing."""
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _bill = await _cash_job(db, s)
    cap = s["cap"]["id"]
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {
        "commission_captain_id": cap, "commission_posted_paise": 1000, "commission_paid_target_paise": 800, "commission_base_paise": 4000,
        "commission_settled_by": {cap: 1000}, "commission_rev": 1,
    }})
    await db.payroll_ledger.insert_one({
        "captain_id": cap, "service_center_id": s["center_id"], "kind": "commission", "amount_paise": 1000, "booking_id": bid, "key": f"cm:{bid}:1",
        "entry_date": "2026-12-20", "created_at": datetime.now(timezone.utc),
    })
    async with h.client() as c:
        data = (await _check(c, admin["h"], bid)).json()["data"]
        p = data["payroll"]
        assert p["needs_decision"] and (p["posted"], p["correct"], p["difference"]) == (10.0, 8.0, -2.0)
        r = await c.post(f"{PAYROLL}/{bid}/payroll/add-entry", json={"captain_id": cap, "reason": "Discount after payment"}, headers=admin["h"])
        assert r.status_code == 200, r.text
        rows = await db.payroll_ledger.find({"booking_id": bid}).to_list(10)
        assert sorted(x["amount_paise"] for x in rows) == [-200, 1000]  # the paid row is untouched; one new dated row
        again = (await _check(c, admin["h"], bid)).json()["data"]["payroll"]
        assert again is None or not again["needs_decision"]
        await c.post(f"{PAYROLL}/{bid}/payroll/add-entry", json={"captain_id": cap, "reason": "Discount after payment"}, headers=admin["h"])
        assert await db.payroll_ledger.count_documents({"booking_id": bid}) == 2
