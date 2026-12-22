"""Payroll Difference (MONEY_SINGLE_SOURCE §6.3): which bookings payroll has already paid, what the
difference is when their money changes afterwards, and the admin's two decisions — Add Dated Entry and
Leave Payroll As It Is. Real services on the local test database; no HTTP except where noted."""
import pytest
from bson import ObjectId

from app.core.dependencies import CurrentUser
from app.core.exceptions import BadRequestException
from app.services.payroll_difference import (
    ack_difference, add_dated_entry, ack_is_current, payroll_difference_map, payroll_done_map,
)
from app.services.payroll_service import PayrollService
from tests import test_fix_core_helpers as h
from tests.payroll_helpers import API, complete_job, dues, ledger, make_payroll, rig

pytestmark = pytest.mark.asyncio


def admin_of(s):
    return CurrentUser(id=s["admin"]["id"], role="admin")


async def set_commission(c, s, bid, amount, reason="Agreed"):
    r = await c.put(f"{API}/bookings/{bid}/commission", json={"amount_paise": amount, "reason": reason}, headers=s["mgr"]["h"])
    assert r.status_code == 200, r.text
    return r.json()["data"]


async def mark_paid(c, s, bid):
    r = await c.post(f"{API}/captains/{s['cap']['id']}/commissions/mark-paid", json={"booking_ids": [bid]}, headers=s["mgr"]["h"])
    assert r.status_code == 200, r.text


async def paid_booking(db, c, s, amount=10000):
    """A completed commission booking whose commission (set by hand) was paid (marked paid)."""
    await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 40})
    b = await complete_job(db, s)
    bid = str(b["_id"])
    await set_commission(c, s, bid, amount)
    await mark_paid(c, s, bid)
    return bid


# ------------------------------------------------------------------ the done map


class _Counting:
    """Counts the reads a function makes on a database, to prove the batching."""

    def __init__(self, db):
        self._db, self.n = db, 0

    def __getattr__(self, name):
        coll = getattr(self._db, name)
        outer = self

        class _C:
            def __getattr__(self, m):
                attr = getattr(coll, m)
                if m in ("find", "find_one", "aggregate", "count_documents", "distinct"):
                    def counted(*a, **k):
                        outer.n += 1
                        return attr(*a, **k)

                    return counted
                return attr

        return _C()


async def test_done_map_names_every_kind_of_proof_and_ignores_void_invoices(db, cleanup):
    # hand-built bare bookings (no created_at) must not stay in the shared session database: the KPI parity tests read EVERY booking
    cleanup.append(("bookings", {"commission_captain_id": "capA", "commission_posted_paise": {"$exists": True}, "created_at": {"$exists": False}}))
    cleanup.append(("payroll_settlements", {"captain_id": "capA", "key": {"$in": ["s-1"]}}))
    cleanup.append(("payroll_invoices", {"captain_id": "capA", "key": {"$in": ["k-1", "k-2"]}}))
    docs = {}
    for name in ("copy", "row", "invoice", "void_invoice", "unpaid"):
        r = await db.bookings.insert_one({"booking_number": name, "commission_captain_id": "capA", "commission_posted_paise": 1000, "status": "completed"})
        docs[name] = str(r.inserted_id)
    await db.bookings.update_one({"_id": ObjectId(docs["copy"])}, {"$set": {"commission_settled_by": {"capA": 1000}}})
    await db.payroll_settlements.insert_one({"booking_id": docs["row"], "captain_id": "capA", "amount_paise": 700, "kind": "settle", "key": "s-1"})
    await db.payroll_invoices.insert_one({"captain_id": "capA", "status": "paid", "number": "INV-1", "key": "k-1", "ledger_id": "l-1", "lines": [{"booking_id": docs["invoice"]}]})
    await db.payroll_invoices.insert_one({"captain_id": "capA", "status": "void", "number": "INV-2", "key": "k-2", "ledger_id": "l-2", "lines": [{"booking_id": docs["void_invoice"]}]})
    got = await payroll_done_map(db, list(docs.values()))
    assert {k: got[v]["done"] for k, v in docs.items()} == {"copy": True, "row": True, "invoice": True, "void_invoice": False, "unpaid": False}
    assert got[docs["row"]]["settled_by"] == {"capA": 700}
    assert got[docs["invoice"]]["invoiced_by"] == ["capA"]


async def test_done_map_is_at_most_three_queries_for_fifty_bookings(db, cleanup):
    cleanup.append(("bookings", {"commission_captain_id": "capA", "commission_posted_paise": {"$exists": True}, "created_at": {"$exists": False}}))
    cleanup.append(("payroll_settlements", {"captain_id": "capA", "key": {"$regex": "^s-"}}))
    ids = []
    for i in range(50):
        r = await db.bookings.insert_one({"booking_number": f"B{i}", "commission_captain_id": "capA", "commission_posted_paise": 100 * i, "status": "completed"})
        ids.append(str(r.inserted_id))
    for i in range(0, 50, 5):
        await db.payroll_settlements.insert_one({"booking_id": ids[i], "captain_id": "capA", "amount_paise": 50, "kind": "settle", "key": f"s-{i}"})
    counting = _Counting(db)
    got = await payroll_done_map(counting, ids)  # ids, not docs: the booking read counts too
    assert counting.n <= 3, counting.n
    assert sum(1 for v in got.values() if v["done"]) == 10
    counting = _Counting(db)
    docs = await db.bookings.find({"_id": {"$in": [ObjectId(i) for i in ids]}}).to_list(None)
    await payroll_done_map(counting, docs)
    assert counting.n <= 2, counting.n


# ------------------------------------------------------------------ the difference


async def test_a_discount_on_a_paid_booking_shows_a_difference_and_posts_nothing(db):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 40})
        b = await complete_job(db, s)
        bid = str(b["_id"])
        await mark_paid(c, s, bid)
        rows_before = await ledger(db, s["cap"]["id"], kind="commission")
        posted = sum(r["amount_paise"] for r in rows_before)
        assert posted > 0
        # a discount after the captain was paid: the booking is worth less now
        await db.bookings.update_one({"_id": b["_id"]}, {"$set": {"total_amount": float(b["total_amount"]) - 100.0, "manager_discount": 100.0, "discount_amount": 100.0}})
        await PayrollService(db).sync_commission(bid)
        assert len(await ledger(db, s["cap"]["id"], kind="commission")) == len(rows_before)  # nothing posted
        assert await dues(db, s["cap"]["id"]) == posted        # marking paid moves no money: what he is owed is unchanged
        d = (await payroll_difference_map(db, [bid]))[bid]
        assert d["done"] and d["posted_paise"] == posted and d["target_paise"] < posted and d["difference_paise"] == d["target_paise"] - posted
        assert d["acked"] is False and d["captain_id"] == s["cap"]["id"]
        fresh = await db.bookings.find_one({"_id": b["_id"]})
        assert fresh["commission_paid_target_paise"] == d["target_paise"] and fresh["commission_posted_paise"] == posted


async def test_a_refund_after_payment_is_a_difference_not_a_reversal(db):
    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 40})
        b = await complete_job(db, s)
        bid = str(b["_id"])
        await mark_paid(c, s, bid)
        await db.bookings.update_one({"_id": b["_id"]}, {"$set": {"payment_status": "refunded"}})
        await PayrollService(db).sync_commission(bid)
        d = (await payroll_difference_map(db, [bid]))[bid]
        assert d["target_paise"] == 0 and d["difference_paise"] == -d["posted_paise"] < 0
        assert await dues(db, s["cap"]["id"]) == d["posted_paise"]


async def test_a_part_settled_booking_keeps_syncing_its_unsettled_part_down_to_the_floor(db):
    s = await rig(db)
    async with h.client() as c:
        bid = await paid_booking(db, c, s, 10000)             # 10,000 posted and settled
        r = await set_commission(c, s, bid, 15000)           # edited up: frozen, needs a dated entry
        assert r["needs_dated_entry"] is True and r["difference_paise"] == 5000
        await add_dated_entry(db, bid, s["cap"]["id"], admin_of(s), "More dirt, agreed after payment")
        assert sum(x["amount_paise"] for x in await ledger(db, s["cap"]["id"], kind="commission")) == 15000   # 5,000 of it unsettled
        r = await set_commission(c, s, bid, 12000)           # the unsettled part moves by itself …
        assert r["synced"] is True and not r.get("needs_dated_entry")
        assert sum(x["amount_paise"] for x in await ledger(db, s["cap"]["id"], kind="commission")) == 12000
        r = await set_commission(c, s, bid, 4000)            # … but never below what was settled
        assert sum(x["amount_paise"] for x in await ledger(db, s["cap"]["id"], kind="commission")) == 10000
        assert r["needs_dated_entry"] is True and r["difference_paise"] == -6000


# ------------------------------------------------------------------ the dated entry


async def test_a_dated_entry_posts_once_amount_from_the_ledger_with_a_trail(db):
    s = await rig(db)
    async with h.client() as c:
        bid = await paid_booking(db, c, s, 10000)
        await set_commission(c, s, bid, 7000, "Customer got a discount")
        # the booking's own cached copy has drifted — the amount must still come from the LEDGER rows
        await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"commission_posted_paise": 99999}})
        res = await add_dated_entry(db, bid, s["cap"]["id"], admin_of(s), "Discount given after the captain was paid")
        assert res["duplicate"] is False and res["amount_paise"] == -3000 and res["target_paise"] == 7000
        rows = await ledger(db, s["cap"]["id"], kind="commission", adjustment_kind="dated_correction")
        assert len(rows) == 1
        row = rows[0]
        assert row["amount_paise"] == -3000 and row["rule"] == "dated_correction" and row["key"].startswith(f"pcorr:{bid}:{s['cap']['id']}:")
        assert row["corr"] and row["base_paise"] > 0 and row["event_day"] and row["entry_date"]
        assert row["actor_role"] == "admin" and "Discount given" in row["note"] + row["reason"]
        assert sum(x["amount_paise"] for x in await ledger(db, s["cap"]["id"], kind="commission")) == 7000
        fresh = await db.bookings.find_one({"_id": ObjectId(bid)})
        assert fresh["commission_posted_paise"] == 7000
        # the audit entry exists and the captain was told
        assert await db.audit_logs.find_one({"action": "PAYROLL_DATED_CORRECTION", "target_id": bid})
        assert await db.notifications.find_one({"user_id": s["cap"]["id"], "title": "A correction was added to your commission"})
        # replay / double click: nothing more is posted
        again = await add_dated_entry(db, bid, s["cap"]["id"], admin_of(s), "Discount given after the captain was paid")
        assert again["duplicate"] is True
        assert await db.payroll_ledger.count_documents({"booking_id": bid, "adjustment_kind": "dated_correction"}) == 1
        assert (await payroll_difference_map(db, [bid]))[bid]["difference_paise"] == 0


async def test_a_dated_entry_needs_a_reason_and_a_real_captain(db):
    s = await rig(db)
    async with h.client() as c:
        bid = await paid_booking(db, c, s)
        with pytest.raises(BadRequestException):
            await add_dated_entry(db, bid, s["cap"]["id"], admin_of(s), "   ")
        with pytest.raises(Exception):
            await add_dated_entry(db, bid, str(ObjectId()), admin_of(s), "Whatever")


async def test_a_dated_entry_for_a_clean_booking_is_a_harmless_no_op(db):
    s = await rig(db)
    async with h.client() as c:
        bid = await paid_booking(db, c, s)
        res = await add_dated_entry(db, bid, s["cap"]["id"], admin_of(s), "Nothing to do")
        assert res["duplicate"] is True and res["amount_paise"] == 0


async def test_two_dated_entries_at_once_post_one_row(db):
    import asyncio

    s = await rig(db)
    async with h.client() as c:
        bid = await paid_booking(db, c, s, 10000)
        await set_commission(c, s, bid, 6000)
        results = await asyncio.gather(
            add_dated_entry(db, bid, s["cap"]["id"], admin_of(s), "Tap one"), add_dated_entry(db, bid, s["cap"]["id"], admin_of(s), "Tap two"),
            return_exceptions=True,
        )
        assert sum(1 for r in results if isinstance(r, dict) and not r["duplicate"]) == 1
        assert await db.payroll_ledger.count_documents({"booking_id": bid, "adjustment_kind": "dated_correction"}) == 1
        assert sum(x["amount_paise"] for x in await ledger(db, s["cap"]["id"], kind="commission")) == 6000


# ------------------------------------------------------------------ "leave payroll as it is"


async def test_leave_payroll_as_it_is_is_remembered_until_the_pair_changes(db):
    s = await rig(db)
    async with h.client() as c:
        bid = await paid_booking(db, c, s, 10000)
        await set_commission(c, s, bid, 8000)
        before = sum(x["amount_paise"] for x in await ledger(db, s["cap"]["id"], kind="commission"))
        res = await ack_difference(db, bid, s["cap"]["id"], admin_of(s), "Customer goodwill — the business absorbs it")
        assert res["acknowledged"] is True and res["difference_paise"] == -2000
        # no number moved
        assert sum(x["amount_paise"] for x in await ledger(db, s["cap"]["id"], kind="commission")) == before
        doc = await db.bookings.find_one({"_id": ObjectId(bid)})
        assert doc["money_ack"]["payroll"]["posted_paise"] == 10000 and doc["money_ack"]["payroll"]["target_paise"] == 8000
        d = (await payroll_difference_map(db, [bid]))[bid]
        assert d["acked"] is True and ack_is_current(doc, 10000, 8000)
        # an amount-0 `ack` event keeps the decision on the booking's money history
        ev = await db.booking_adjustments.find_one({"booking_id": bid, "kind": "ack"})
        assert ev and ev["amount_paise"] == 0 and ev["detail"]["difference_paise"] == -2000 and ev["actor_role"] == "admin"
        # a later change moves the target: the old decision is stale and the booking is flagged again
        await set_commission(c, s, bid, 5000)
        d = (await payroll_difference_map(db, [bid]))[bid]
        assert d["difference_paise"] == -5000 and d["acked"] is False
        # nothing left to leave once it matches
        await add_dated_entry(db, bid, s["cap"]["id"], admin_of(s), "Now correct it")
        with pytest.raises(BadRequestException):
            await ack_difference(db, bid, s["cap"]["id"], admin_of(s), "Nothing to leave")
