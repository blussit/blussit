"""Admin "Check Cash Mismatches" (12-20, Part K).

The reported case: the captain was recorded as taking ₹1,809, the customer actually paid ₹1,800 on the spot (the
captain gave a ₹9 discount) and an admin recorded the ₹9 as a discount on the service ONLY — no wallet credit. The
booking received ₹1,800; the captain's recorded cash ("Take Cash") stayed ₹1,809. Admins fix it from the app:
  GET  /payroll/captain-cash/mismatches   (reads only)
  POST /payroll/captain-cash/reconcile    (only the ticked bookings, re-checked at the click, idempotent)
Nothing but the captain's recorded cash moves — no customer wallet, no totals, no discount record."""
from datetime import datetime, timezone

import pytest
from bson import ObjectId

from app.services import booking_money as bm
from app.services.customer_wallet_service import CustomerWalletService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.test_captain_due_refresh import _cash_job, _discount, _stale_job

pytestmark = pytest.mark.asyncio

API = "/api/v1/payroll/captain-cash"


async def _preview(c, headers, **params):
    r = await c.get(f"{API}/mismatches", params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["data"]


async def _apply(c, headers, ids):
    return await c.post(f"{API}/reconcile", json={"booking_ids": ids}, headers=headers)


async def test_reported_case_preview_then_fix_to_1800_with_no_wallet_change(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _stale_job(db, s, admin)
    before = await fb.doc(db, bid)
    cust_wallet = await CustomerWalletService(db).balance(s["cu"]["id"])
    cap_wallet = await fb.hb.wallet(db, s["cap"]["id"])

    async with h.client() as c:
        data = await _preview(c, admin["h"], captain_id=s["cap"]["id"])
        assert data["needs_decision"] == []
        [row] = [r for r in data["fixable"] if r["booking_id"] == bid]
        assert row["held_before"] == pytest.approx(bill) and row["held_after"] == pytest.approx(bill - 9)
        assert row["difference"] == pytest.approx(9) and row["received"] == pytest.approx(bill - 9)
        assert row["captain_name"] and row["center_name"] and row["booking_number"]
        assert "No Wallet Change" in row["action"]
        assert (await fb.doc(db, bid))["captain_cash_collected"] == pytest.approx(bill)  # the preview writes nothing

        r = await _apply(c, admin["h"], [bid])
        assert r.status_code == 200, r.text
        out = r.json()["data"]
        assert [x["booking_id"] for x in out["fixed"]] == [bid]

    d = await fb.doc(db, bid)
    assert d["captain_cash_collected"] == pytest.approx(bill - 9) and d["paid_cash"] == pytest.approx(bill - 9)
    # only the captain's recorded cash moved: the bill, the discount and the customer's wallet are exactly as they were
    for field in ("total_amount", "amount_paid", "discount_amount", "payment_status", "wallet_applied"):
        assert d.get(field) == before.get(field), field
    assert await CustomerWalletService(db).balance(s["cu"]["id"]) == pytest.approx(cust_wallet)
    # the captain's own pay wallet follows the cash he really holds (he owes ₹9 less)
    assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(cap_wallet + 9)
    # trail: history row + audit entry naming the admin
    note = (await db.booking_status_history.find_one({"booking_id": bid, "note": {"$regex": "Captain cash corrected"}}))["note"]
    assert f"₹{bill:,.0f} to ₹{bill - 9:,.0f}" in note and "on-the-spot discount of ₹9" in note
    audit = await db.audit_logs.find_one({"action": "CAPTAIN_CASH_RECONCILED", "target_id": bid})
    assert audit and audit["actor_id"] == admin["id"] and audit["details"]["difference"] == pytest.approx(9)

    # idempotent: a second apply changes nothing
    rev = d.get("money_rev")
    async with h.client() as c:
        again = (await _apply(c, admin["h"], [bid])).json()["data"]
        assert again["fixed"] == [] and [x["booking_id"] for x in again["already_correct"]] == [bid]
        assert bid not in [r["booking_id"] for r in (await _preview(c, admin["h"]))["fixable"]]
    assert (await fb.doc(db, bid)).get("money_rev") == rev
    assert await fb.hb.wallet(db, s["cap"]["id"]) == pytest.approx(cap_wallet + 9)


async def test_a_customer_wallet_credit_means_a_decision_and_nothing_changes(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _cash_job(db, s)
    # An OLD discount (before 2026-12-20, when a discount could still credit the wallet): the ledger row is written by hand,
    # because no discount path can create one any more.
    await _discount(db, admin, bid, 9)
    await db.customer_wallet_ledger.insert_one({
        "customer_id": s["cu"]["id"], "booking_id": bid, "key": f"price:{bid}:1", "amount": 9.0, "kind": "price_reduced",
        "created_at": datetime.now(timezone.utc),
    })
    # the credit counts as "already credited" only while it is still in the wallet (an admin may have taken it back)
    await db.customer_wallets.update_one({"customer_id": s["cu"]["id"]}, {"$set": {"customer_id": s["cu"]["id"], "balance": 9.0}}, upsert=True)
    d0 = await fb.doc(db, bid)
    async with h.client() as c:
        data = await _preview(c, admin["h"], captain_id=s["cap"]["id"])
        # the discount already moved the captain's figure with the bill: nothing to fix, never offered as fixable
        assert bid not in [r["booking_id"] for r in data["fixable"]]
        # force the inconsistent shape the script calls "credited": held above received AND a wallet credit exists
        await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"captain_cash_collected": bill, "amount_paid": bill - 9}})
        data = await _preview(c, admin["h"], captain_id=s["cap"]["id"])
        [row] = [r for r in data["needs_decision"] if r["booking_id"] == bid]
        assert row["reason"] == "wallet_credited" and row["wallet_credit"] == pytest.approx(9) and "Wallet" in row["reason_text"]
        out = (await _apply(c, admin["h"], [bid])).json()["data"]
        assert out["fixed"] == [] and out["needs_decision"][0]["reason"] == "wallet_credited"
    await db.customer_wallets.delete_many({"customer_id": s["cu"]["id"]})
    d = await fb.doc(db, bid)
    assert d["captain_cash_collected"] == pytest.approx(bill)  # untouched
    assert d["total_amount"] == d0["total_amount"]


async def test_cash_the_manager_already_took_is_never_corrected(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _stale_job(db, s, admin)
    async with h.client() as c:
        # the manager took all of it
        await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"captain_cash_returned": bill}})
        data = await _preview(c, admin["h"], captain_id=s["cap"]["id"])
        [row] = [r for r in data["needs_decision"] if r["booking_id"] == bid]
        assert row["reason"] == "cash_taken" and "Already Took This Cash" in row["reason_text"]
        out = (await _apply(c, admin["h"], [bid])).json()["data"]
        assert out["fixed"] == [] and out["needs_decision"][0]["reason"] == "cash_taken"
        assert (await fb.doc(db, bid))["captain_cash_collected"] == pytest.approx(bill)

        # part of it: the captain holds less than the difference -> still a decision, still untouched
        await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"captain_cash_returned": bill - 4}})
        out = (await _apply(c, admin["h"], [bid])).json()["data"]
        assert out["fixed"] == [] and "Part Of This Cash" in out["needs_decision"][0]["reason_text"]
        assert (await fb.doc(db, bid))["captain_cash_collected"] == pytest.approx(bill)


async def test_only_admins_can_use_it(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _bill = await _stale_job(db, s, admin)
    async with h.client() as c:
        for who in (s["mgr"], s["cap"], s["cu"]):
            assert (await c.get(f"{API}/mismatches", headers=who["h"])).status_code == 403
            assert (await _apply(c, who["h"], [bid])).status_code == 403
        assert (await c.get(f"{API}/mismatches")).status_code in (401, 403)
    assert (await fb.doc(db, bid))["captain_cash_collected"] > bm.amount_paid_of(await fb.doc(db, bid))  # still stale


async def test_only_the_ticked_bookings_change(db):
    s1, s2 = await fb.rig(db), await fb.rig(db)
    admin = await h.admin(db)
    one, bill1 = await _stale_job(db, s1, admin)
    two, bill2 = await _stale_job(db, s2, admin)
    async with h.client() as c:
        ids = [r["booking_id"] for r in (await _preview(c, admin["h"]))["fixable"]]
        assert one in ids and two in ids
        out = (await _apply(c, admin["h"], [one])).json()["data"]
        assert [x["booking_id"] for x in out["fixed"]] == [one]
        # the center filter narrows the preview to that center
        only_two = await _preview(c, admin["h"], center_id=s2["center_id"])
        assert [r["booking_id"] for r in only_two["fixable"]] == [two]
    assert (await fb.doc(db, one))["captain_cash_collected"] == pytest.approx(bill1 - 9)
    assert (await fb.doc(db, two))["captain_cash_collected"] == pytest.approx(bill2)  # not ticked: untouched


async def test_not_completed_or_unknown_bookings_are_refused(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])  # booked, never completed
    async with h.client() as c:
        out = (await _apply(c, admin["h"], [b["id"], "not-an-id", str(ObjectId())])).json()["data"]
        assert out["fixed"] == [] and len(out["refused"]) == 3
        assert any("Completed" in r["reason"] for r in out["refused"])
        assert (await _apply(c, admin["h"], [])).status_code == 422  # nothing ticked is a mistake, not a no-op
    d = await fb.doc(db, b["id"])
    assert d.get("captain_cash_reconciled") is None


async def test_the_money_check_and_the_cash_mismatch_panel_agree(db):
    """Part K's panel and the booking's Money Check read the same rule (reference = what the booking received): before the fix
    both name the booking, after the fix both call it clean — and the captain's figure is the same ₹1,800 either way."""
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _stale_job(db, s, admin)
    async with h.client() as c:
        panel = await _preview(c, admin["h"], captain_id=s["cap"]["id"])
        assert bid in [r["booking_id"] for r in panel["fixable"]]
        check = (await c.get(f"/api/v1/bookings/{bid}/money-check", headers=admin["h"])).json()["data"]
        [d4] = [f for f in check["findings"] if f["code"] == "D4"]
        assert d4["booking_says"] == pytest.approx(bill) and d4["other_says"] == pytest.approx(bill - 9)
        assert (await _apply(c, admin["h"], [bid])).status_code == 200
        check = (await c.get(f"/api/v1/bookings/{bid}/money-check", headers=admin["h"])).json()["data"]
        assert check["clean"] is True and not check["findings"]
