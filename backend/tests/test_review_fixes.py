"""Fixes from the independent review of the money change (12-21).

  F1  a charge kept from a booking's PAID money is never "restored" to the wallet when it is waived — it becomes a refund due
  F2  deciding a payment-attention row settles only the refund due THAT row stands for, by its amount, through the money writer
  F3  a supervisor limited to centers sees / fixes only those centers' bookings (cash mismatches, Money Health)
  F4  Legacy Correction / Leave-As-It-Is are admin only
  F5  the cash correction is ONE transaction (booking, event, captain wallet, history, audit, adjustment row)
  F6  a hand-set commission on a reassigned, already-paid booking never moves the old captain's paid rows to the new captain
  F8  Money Health is single-flight, truncation is reported, scoped callers get no company-wide ids
  F10 the backfill never advances past a booking that failed; the preview counts live bookings only
"""
import asyncio
from datetime import datetime, timezone

import pytest
from bson import ObjectId

from app.services import booking_money as bm
from app.services import money_backfill_service as mb
from app.services import money_check_service as mcs
from app.services.booking_service import BookingService
from app.services.customer_charge_service import CustomerChargeService
from app.services.payment_service import PaymentService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.test_captain_due_refresh import _stale_job
from tests.test_money_agreement import _fresh, _leave_no_adjustment_rows_behind, _leave_no_bookings_behind, _no_staff_throttle  # noqa: F401

pytestmark = pytest.mark.asyncio

PAYROLL = "/api/v1/payroll/money"


# ------------------------------------------------------------------------------------------------------------------ F1


async def test_f1_waiving_a_charge_kept_from_paid_money_never_credits_the_wallet(db):
    ctx = await _fresh(db)
    s = ctx.s
    a = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.slot_in(db, [a["id"]], 30)  # late: a cancellation charge applies
    d0 = await ctx.doc(a["id"])
    total = bm.total_of(d0)
    await db.bookings.update_one({"_id": ObjectId(a["id"])}, {"$set": {
        "payment_method": "online", "payment_status": "paid", "amount_paid": total, "paid_online": total, "paid_cash": 0.0, "amount_due": 0.0,
    }})
    await BookingService(db).cancel_booking(a["id"], fb.cancel(), s["cu"]["id"], "customer", None)
    charge = await db.customer_charges.find_one({"customer_id": s["cu"]["id"], "amount": {"$gt": 0}})
    assert charge and charge["status"] == "settled" and charge["settled_via"] == "paid_money" and charge["wallet_debited"] == 0.0
    fee = float(charge["amount"])
    before = await ctx.doc(a["id"])
    due_before = float(before.get("refund_due_amount") or 0)

    await CustomerChargeService(db).adjust(str(charge["_id"]), 0, "waived", actor_id=s["admin"]["id"], actor_role="admin", actor_center_id=None)

    credits = await db.customer_wallet_ledger.find({"customer_id": s["cu"]["id"], "amount": {"$gt": 0}}).to_list(None)
    assert credits == [], "a charge that was never taken from the wallet must not be given to it"
    after = await ctx.doc(a["id"])
    assert float(after["refund_due_amount"]) == pytest.approx(due_before + fee)
    assert after["payment_status"] == "refund_due" and int(after["money_rev"]) == int(before.get("money_rev") or 0) + 1
    fresh = await db.customer_charges.find_one({"_id": charge["_id"]})
    assert fresh["status"] == "waived" and float(fresh.get("wallet_credited") or 0) == 0.0 and float(fresh["refund_due_raised"]) == pytest.approx(fee)


async def test_f1_a_charge_really_taken_from_the_wallet_still_goes_back_to_it():
    # the pure rule: only what the wallet paid is restored
    split = CustomerChargeService.wallet_split
    assert split({"settled_via": "wallet"}, 100) == (100.0, 0.0)  # settled before the field existed: the wallet paid it all
    assert split({"settled_via": "wallet", "wallet_debited": 40, "wallet_credited": 0}, 100) == (40.0, 60.0)
    assert split({"settled_via": "wallet", "wallet_debited": 40, "wallet_credited": 30}, 100) == (10.0, 90.0)
    assert split({"settled_via": "paid_money", "wallet_debited": 0}, 100) == (0.0, 100.0)


# ------------------------------------------------------------------------------------------------------------------ F2


async def _due_booking(ctx, due=50.0):
    a = await fb.book(ctx.db, ctx.s["cu"], ctx.s["when"], ctx.s["keys"][0])
    await ctx.db.bookings.update_one({"_id": ObjectId(a["id"])}, {"$set": {"refund_due_amount": due, "refund_due_held": due, "payment_status": "refund_due"}})
    return a["id"]


async def _row(db, ctx, bid, kind, paise, cleanup):
    rid = f"rf_{ObjectId()}"
    await db.payment_orders.insert_one({
        "_id": rid, "kind": kind, "purpose": "booking", "customer_id": ctx.s["cu"]["id"], "booking_id": bid, "amount_paise": paise,
        "status": "paid_attention", "refund_status": "due", "resolved_at": None, "created_at": datetime.now(timezone.utc),
    })
    cleanup.append(rid)
    return rid


@pytest.fixture
async def rows(db):
    made: list[str] = []
    yield made
    await db.payment_orders.delete_many({"_id": {"$in": made}})


async def test_f2_deciding_an_unrelated_duplicate_payment_never_erases_the_bookings_own_refund_due(db, rows):
    ctx = await _fresh(db)
    ctx.db = db
    bid = await _due_booking(ctx, 50.0)
    rid = await _row(db, ctx, bid, "duplicate_payment", 50000, rows)
    await PaymentService(db).resolve_attention(rid, ctx.s["admin"]["id"], "credited the second payment", outcome="wallet")
    d = await ctx.doc(bid)
    assert float(d["refund_due_amount"]) == 50.0 and d["payment_status"] == "refund_due"  # the ₹50 discount surplus is still owed
    credit = await db.customer_wallet_ledger.find({"customer_id": ctx.s["cu"]["id"], "amount": {"$gt": 0}}).to_list(None)
    assert [round(c["amount"], 2) for c in credit] == [500.0]  # only the duplicate's own ₹500, by the admin's decision


async def test_f2_a_refund_due_row_settles_only_its_own_amount_through_the_money_writer(db, rows):
    ctx = await _fresh(db)
    ctx.db = db
    bid = await _due_booking(ctx, 50.0)
    before = await ctx.doc(bid)
    rid = await _row(db, ctx, bid, "refund_due", 3000, rows)
    await PaymentService(db).resolve_attention(rid, ctx.s["admin"]["id"], "no refund needed for this part", outcome="other")
    d = await ctx.doc(bid)
    # the row stands for ₹30 of the ₹50 — the rest is still owed, and it was written by the money writer (rev bump + history + audit)
    assert float(d["refund_due_amount"]) == pytest.approx(20.0)
    assert int(d["money_rev"]) == int(before.get("money_rev") or 0) + 1
    assert await db.booking_status_history.find_one({"booking_id": bid, "note": {"$regex": "refund due"}}) is not None
    assert await db.audit_logs.find_one({"action": "SETTLE_REFUND_DUE", "target_id": bid}) is not None


# ------------------------------------------------------------------------------------------------------------------ F3 / F4


async def _supervisor(db, cleanup, permissions, scope=None):
    from app.core.permissions import clean_permissions
    from tests.test_supervisor_rbac import _supervisor as make

    return await make(db, cleanup, clean_permissions(permissions), scope)


async def test_f3_a_center_limited_supervisor_sees_and_fixes_only_their_centers(db, cleanup):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _ = await _stale_job(db, s, admin)  # the ₹1,809 / ₹1,800 shape in s's center
    other_center, _pin = await h.center(db)
    _, scoped = await _supervisor(db, cleanup, {"finance": {"view": True, "edit": True}}, [other_center])
    _, whole = await _supervisor(db, cleanup, {"finance": {"view": True, "edit": True}}, None)
    async with h.client() as c:
        ids = lambda r: {x["booking_id"] for x in r.json()["data"]["fixable"] + r.json()["data"]["needs_decision"]}  # noqa: E731
        mine = await c.get("/api/v1/payroll/captain-cash/mismatches", params={"center_id": s["center_id"]}, headers=whole)
        assert mine.status_code == 200 and bid in ids(mine)
        for params in ({"center_id": s["center_id"]}, {}):  # asking for the other center's id, or for everything
            r = await c.get("/api/v1/payroll/captain-cash/mismatches", params=params, headers=scoped)
            assert r.status_code == 200 and bid not in ids(r)
        fix = await c.post("/api/v1/payroll/captain-cash/reconcile", json={"booking_ids": [bid]}, headers=scoped)
        assert fix.status_code == 200 and bid not in [x["booking_id"] for x in fix.json()["data"]["fixed"]]
        assert fix.json()["data"]["refused"][0]["reason"] == "Booking Not Found."
        health = await c.get(f"{PAYROLL}/health", params={"days": 31}, headers=scoped)
        assert health.status_code == 200
        data = health.json()["data"]
        assert data["scoped"] is True and s["center_id"] not in [r["service_center_id"] for r in data["by_center"]]
        assert all(x["service_center_id"] != s["center_id"] for x in data["samples"] + data["refund_due"]["items"])
        assert data["customer_wallets"]["admin_only"] and data["captain_wallets"]["admin_only"] and data["coupons"]["admin_only"]
        asked = await c.get(f"{PAYROLL}/health", params={"center_id": s["center_id"], "days": 31}, headers=scoped)
        assert asked.json()["data"]["checked"] == 0 and asked.json()["data"]["by_center"] == []
    d = await h_doc(db, bid)
    assert "captain_cash_reconciled" not in d  # the scoped fix left the stale booking exactly as it was


async def h_doc(db, bid):
    return await db.bookings.find_one({"_id": ObjectId(bid)})


async def test_f4_corrections_and_leave_as_it_is_are_admin_only(db, cleanup):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, _ = await _stale_job(db, s, admin)
    _, edit = await _supervisor(db, cleanup, {"finance": {"view": True, "edit": True}})
    async with h.client() as c:
        assert (await c.post(f"{PAYROLL}/{bid}/fix", json={"code": "D4"}, headers=edit)).status_code == 403
        assert (await c.post(f"{PAYROLL}/fix-selected", json={"items": [{"booking_id": bid, "code": "D4"}]}, headers=edit)).status_code == 403
        assert (await c.post(f"{PAYROLL}/{bid}/ack", json={"code": "D4", "reason": "leave it please"}, headers=edit)).status_code == 403
        assert (await c.post(f"{PAYROLL}/{bid}/fix", json={"code": "D4"}, headers=admin["h"])).status_code == 200


# ------------------------------------------------------------------------------------------------------------------ F5


async def test_f5_the_captain_cash_correction_is_one_transaction(db, monkeypatch):
    s = await fb.rig(db)
    admin = await h.admin(db)
    bid, bill = await _stale_job(db, s, admin)
    before = await h_doc(db, bid)
    actor = {"id": admin["id"], "role": "admin", "name": "Admin"}
    from app.services.audit_service import AuditService

    real = AuditService.log_action

    async def boom(self, *a, **k):
        raise RuntimeError("audit store down")

    monkeypatch.setattr(AuditService, "log_action", boom)
    with pytest.raises(RuntimeError):
        await mcs.MoneyCheckService(db).fix(bid, "D4", actor)
    mid = await h_doc(db, bid)
    # nothing of the correction survived: booking, money_rev, captain wallet, history, adjustment row
    assert mid["captain_cash_collected"] == before["captain_cash_collected"] and mid.get("money_rev") == before.get("money_rev")
    assert "captain_cash_reconciled" not in mid and mid.get("captain_wallet_posted") == before.get("captain_wallet_posted")
    assert await db.booking_adjustments.find_one({"key": {"$regex": f"^lc:{bid}:D4"}}) is None
    assert await db.booking_status_history.find_one({"booking_id": bid, "note": {"$regex": "Captain cash corrected"}}) is None

    monkeypatch.setattr(AuditService, "log_action", real)
    ok = await mcs.MoneyCheckService(db).fix(bid, "D4", actor)
    assert ok["status"] == "fixed"
    again = await mcs.MoneyCheckService(db).fix(bid, "D4", actor)
    assert again["status"] == "already_correct"
    assert await db.booking_adjustments.count_documents({"key": {"$regex": f"^lc:{bid}:D4"}}) == 1


# ------------------------------------------------------------------------------------------------------------------ F6


async def test_f6_a_hand_set_commission_on_a_reassigned_paid_booking_never_moves_the_old_captains_paid_rows(db):
    from app.schemas.booking_adjust_schema import AdminBookingEditRequest
    from app.services.booking_admin_edit_service import BookingAdminEditService
    from app.services.payroll_difference import payroll_difference_map
    from tests.payroll_helpers import API, complete_job, ledger, make_payroll, rig

    s = await rig(db)
    async with h.client() as c:
        await make_payroll(c, s, "commission", commission={"mode": "percent", "percent": 40})
        b = await complete_job(db, s)
        bid = str(b["_id"])
        a_id = s["cap"]["id"]
        paid_a = sum(r["amount_paise"] for r in await ledger(db, a_id, kind="commission"))
        assert paid_a > 0
        r = await c.post(f"{API}/captains/{a_id}/commissions/mark-paid", json={"booking_ids": [bid]}, headers=s["mgr"]["h"])
        assert r.status_code == 200, r.text
        # the second captain, on commission pay too
        b2 = await h.captain(db, s["center_id"], wallet=0.0)
        await db.users.update_one({"_id": ObjectId(b2["id"])}, {"$set": {"pay": {
            "basis": "commission", "commission": {"mode": "percent", "percent": 40}, "salary_monthly_paise": 0, "weekly_off": 6, "paid_leaves_per_month": 1,
            "petrol_per_day_paise": 0, "extra_day_on_off": False, "deposit_expected_paise": 0, "kit": {"provided": False, "items": []}, "pay_history": [],
            "start_date": "2026-01-01"}}})
        admin = await h.admin(db)
        await BookingAdminEditService(db).edit(bid, AdminBookingEditRequest(reason="Wrong captain was recorded", captain_id=b2["id"]), {"id": admin["id"], "role": "admin"})
        # the manager hand-sets the NEW captain's commission
        r = await c.put(f"{API}/bookings/{bid}/commission", json={"amount_paise": 3000, "reason": "Agreed on site"}, headers=s["mgr"]["h"])
        assert r.status_code == 200, r.text
        assert await _sum(db, a_id, ledger) == paid_a, "the old captain's paid rows must not move"
        sum_b = await _sum(db, b2["id"], ledger)
        diff = (await payroll_difference_map(db, [bid]))[bid]
        owed_b = sum(i["difference_paise"] for i in (diff.get("items") or []) if i["captain_id"] == b2["id"])
        # the new captain's amount is either posted or visible as a Difference — never reduced by what the OLD captain was paid
        assert sum_b + owed_b == 3000


async def _sum(db, cap, ledger):
    return sum(r["amount_paise"] for r in await ledger(db, cap, kind="commission"))


# ------------------------------------------------------------------------------------------------------------------ F8


async def test_f8_concurrent_health_polls_share_one_scan_and_report_truncation(db, monkeypatch):
    svc = mcs.MoneyCheckService
    svc._health_cache.clear()
    calls = {"n": 0}
    real = svc._scan_health

    async def slow(self, center_id, days, scope):
        calls["n"] += 1
        await asyncio.sleep(0.2)
        return await real(self, center_id, days, scope)

    monkeypatch.setattr(svc, "_scan_health", slow)
    results = await asyncio.gather(*[mcs.MoneyCheckService(db).health(days=29) for _ in range(6)])
    assert calls["n"] == 1 and all(r is results[0] for r in results)

    # the cap is reported: more bookings than the limit -> truncated
    s = await fb.rig(db)
    admin = await h.admin(db)
    await _stale_job(db, s, admin)
    await _stale_job(db, s, admin)
    svc._health_cache.clear()
    monkeypatch.setattr(mcs, "HEALTH_MAX_BOOKINGS", 1)
    data = await mcs.MoneyCheckService(db).health(center_id=s["center_id"], days=29)
    assert data["truncated"] is True and data["checked"] == 1
    svc._health_cache.clear()


# ------------------------------------------------------------------------------------------------------------------ F10


async def test_f10_the_backfill_never_advances_past_a_booking_that_failed_and_gives_up_after_three_tries(db, monkeypatch):
    s = await fb.rig(db)
    admin = await h.admin(db)
    first, _ = await _stale_job(db, s, admin)
    second, _ = await _stale_job(db, s, admin)
    svc = mb.MoneyBackfillService(db)
    await db.settings.delete_many({"key": mb.STATE_KEY})
    ids = sorted([first, second])
    real = mb.MoneyBackfillService.open_booking

    async def flaky(self, booking_id, **kw):
        if str(booking_id) == ids[0]:
            raise RuntimeError("could not open")
        return await real(self, booking_id, **kw)

    monkeypatch.setattr(mb.MoneyBackfillService, "open_booking", flaky)
    center = s["center_id"]
    out = await svc.run({"id": admin["id"], "role": "admin"}, limit=50, center_id=center, restart=True)
    st = out["state"]
    # the failing booking is the FIRST of the slice: the cursor stays in front of it and the run is not finished
    assert out["slice"]["errors"] == 1 and not st["done"] and st.get("cursor") is None and st["failing"][ids[0]] == 1
    out = await svc.run({"id": admin["id"], "role": "admin"}, limit=50, center_id=center)
    assert out["state"]["failing"][ids[0]] == 2 and not out["state"]["done"]
    out = await svc.run({"id": admin["id"], "role": "admin"}, limit=50, center_id=center)
    st = out["state"]
    assert st["failing"][ids[0]] == 3 and [g["booking_id"] for g in st["given_up"]] == [ids[0]] and st["done"]
    # the other booking was opened meanwhile and is not opened twice
    assert await db.booking_adjustments.count_documents({"booking_id": ids[1], "ledger_event": True}) == 1
    await db.settings.delete_many({"key": mb.STATE_KEY})
    await db.booking_adjustments.delete_many({"ledger_event": True, "booking_id": {"$in": ids}})


async def test_f10_the_preview_does_not_count_deleted_bookings(db):
    s = await fb.rig(db)
    admin = await h.admin(db)
    live, _ = await _stale_job(db, s, admin)
    gone, _ = await _stale_job(db, s, admin)
    svc = mb.MoneyBackfillService(db)
    before = await svc.preview(center_id=s["center_id"])
    await db.bookings.update_one({"_id": ObjectId(gone)}, {"$set": {"is_deleted": True}})
    # an old history line on the deleted booking must not make the live total look 'already opened'
    await svc.open_booking(live, actor={"id": admin["id"], "role": "admin"})
    after = await svc.preview(center_id=s["center_id"])
    assert after["bookings"] == before["bookings"] - 1
    assert after["already_opened"] == 1 and after["to_open"] == after["bookings"] - 1
    await db.booking_adjustments.delete_many({"ledger_event": True, "booking_id": {"$in": [live, gone]}})
