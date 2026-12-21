"""ACID wraps (money design §6.2, audit A1/A2/A9/CW1/CW2/CP1) — captain wallet,
withdrawal review, coupon usage; plus the read-only wallet / coupon health
checks. The local Mongo is a replica set, so these are real transactions.

Crash injection: the SECOND write of a pair is made to raise; the FIRST must
be rolled back with it (no balance moved without its history row, no counter
bumped without its usage row, no status claimed without its debit)."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from app.core.exceptions import BadRequestException
from app.services.coupon_service import CouponService
from app.services.customer_wallet_service import CustomerWalletService
from app.services.wallet_health import captain_wallet_drift, coupon_counter_drift, customer_wallet_drift
from app.services.wallet_service import WalletService

from tests.factories import make_captain, make_customer, make_service_center
from tests.test_coupon_bundles_redeem import make_bundle


class Boom(Exception):
    pass


def _failing(collection, method: str):
    """A stand-in for a Motor collection whose `method` raises."""
    class _Stub:
        def __getattr__(self, name):
            return getattr(collection, name)

        async def _boom(self, *a, **k):
            raise Boom(method)

    stub = _Stub()
    setattr(stub, method, stub._boom)
    return stub


@pytest.fixture
async def rig(db, cleanup):
    center_id = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center_id)}))
    captain_id = await make_captain(db, center_id, wallet_balance=0.0)
    cleanup.append(("users", {"_id": ObjectId(captain_id)}))
    cleanup.append(("captain_wallets", {"captain_id": captain_id}))
    cleanup.append(("wallet_transactions", {"captain_id": captain_id}))
    cleanup.append(("withdrawal_requests", {"captain_id": captain_id}))
    cleanup.append(("finance_entries", {"source": "wallet_withdrawal"}))
    return {"db": db, "captain_id": captain_id, "center_id": center_id}


async def _balance(db, captain_id) -> float:
    return (await db.captain_wallets.find_one({"captain_id": captain_id}))["balance"]


# ---------------------------------------------------------------- A1 / CW1


async def test_wallet_balance_and_history_row_land_together(rig, db):
    svc, cid = WalletService(db), rig["captain_id"]
    await svc.credit(cid, 120.0, None, "seed")
    await svc.debit(cid, 20.0, None, "cash", allow_negative=True)
    rows = await db.wallet_transactions.find({"captain_id": cid}).sort("created_at", 1).to_list(None)
    assert [r["balance_after"] for r in rows] == [120.0, 100.0]
    assert await _balance(db, cid) == 100.0


async def test_a_crash_between_the_balance_and_its_row_moves_nothing(rig, db):
    svc, cid = WalletService(db), rig["captain_id"]
    await svc.credit(cid, 100.0, None, "seed")
    svc.txn_repo = SimpleNamespace(collection=_failing(db.wallet_transactions, "insert_one"))
    with pytest.raises(Boom):
        await svc.admin_adjust(cid, -40.0, "correction")
    assert await _balance(db, cid) == 100.0                       # the $inc was rolled back
    assert await db.wallet_transactions.count_documents({"captain_id": cid}) == 1


async def test_a_keyed_delta_posted_twice_changes_the_balance_once(rig, db):
    svc, cid = WalletService(db), rig["captain_id"]
    await svc.post_delta(cid, 30.0, None, "job", key=f"t:{cid}:1")
    with pytest.raises(DuplicateKeyError):
        await svc.post_delta(cid, 30.0, None, "job", key=f"t:{cid}:1")
    assert await _balance(db, cid) == 30.0
    assert await db.wallet_transactions.count_documents({"captain_id": cid}) == 1


async def test_a_post_inside_the_callers_transaction_rolls_back_with_it(rig, db):
    from app.services.customer_wallet_service import in_transaction

    svc, cid = WalletService(db), rig["captain_id"]

    async def _work(s):
        await svc.post_delta(cid, 55.0, None, "inside", session=s, key=f"t:{cid}:in")
        raise Boom("caller failed after the wallet post")

    with pytest.raises(Boom):
        await in_transaction(db, _work)
    wallet = await db.captain_wallets.find_one({"captain_id": cid})
    assert (wallet or {}).get("balance", 0) == 0
    assert await db.wallet_transactions.count_documents({"captain_id": cid}) == 0


async def test_guarded_debit_still_refuses_and_leaves_no_row(rig, db):
    svc, cid = WalletService(db), rig["captain_id"]
    await svc.credit(cid, 10.0, None, "seed")
    with pytest.raises(BadRequestException):
        await svc.debit(cid, 50.0, None, "too much", allow_negative=False)
    assert await _balance(db, cid) == 10.0
    assert await db.wallet_transactions.count_documents({"captain_id": cid}) == 1


# ---------------------------------------------------------------- A2 / CW2


async def _pending_withdrawal(db, svc, cid, amount=60.0):
    await svc.credit(cid, 100.0, None, "earnings")
    return await svc.request_withdrawal(cid, amount)


async def test_approving_a_withdrawal_claims_and_debits_together(rig, db):
    svc, cid = WalletService(db), rig["captain_id"]
    req = await _pending_withdrawal(db, svc, cid)
    out = await svc.review_withdrawal(req["id"], "approved", "admin", None)
    assert out["status"] == "approved"
    assert await _balance(db, cid) == 40.0
    row = await db.wallet_transactions.find_one({"captain_id": cid, "description": "Wallet withdrawal to bank account"})
    assert row and row["amount"] == 60.0 and row["balance_after"] == 40.0


async def test_a_crash_after_the_claim_leaves_the_request_pending_and_nothing_debited(rig, db):
    svc, cid = WalletService(db), rig["captain_id"]
    req = await _pending_withdrawal(db, svc, cid)
    svc.txn_repo = SimpleNamespace(collection=_failing(db.wallet_transactions, "insert_one"))
    with pytest.raises(Boom):
        await svc.review_withdrawal(req["id"], "approved", "admin", None)
    # The claim was rolled back with the debit: still pending, still reviewable.
    assert (await db.withdrawal_requests.find_one({"_id": ObjectId(req["id"])}))["status"] == "pending"
    assert await _balance(db, cid) == 100.0
    svc2 = WalletService(db)
    assert (await svc2.review_withdrawal(req["id"], "approved", "admin", None))["status"] == "approved"
    assert await _balance(db, cid) == 40.0


async def test_an_approval_the_balance_no_longer_covers_hands_nothing_back_by_hand(rig, db):
    svc, cid = WalletService(db), rig["captain_id"]
    req = await _pending_withdrawal(db, svc, cid, amount=90.0)
    await svc.debit(cid, 50.0, None, "cash collected", allow_negative=True)     # balance now 50
    with pytest.raises(BadRequestException, match="no longer has"):
        await svc.review_withdrawal(req["id"], "approved", "admin", None)
    assert (await db.withdrawal_requests.find_one({"_id": ObjectId(req["id"])}))["status"] == "pending"
    assert await _balance(db, cid) == 50.0


async def test_parallel_approvals_debit_exactly_once(rig, db):
    svc, cid = WalletService(db), rig["captain_id"]
    req = await _pending_withdrawal(db, svc, cid)
    results = await asyncio.gather(
        *[WalletService(db).review_withdrawal(req["id"], "approved", f"admin{i}", None) for i in range(5)],
        return_exceptions=True,
    )
    assert sum(1 for r in results if not isinstance(r, BaseException)) == 1
    assert all(isinstance(r, BadRequestException) for r in results if isinstance(r, BaseException))
    assert await _balance(db, cid) == 40.0
    assert await db.wallet_transactions.count_documents({"captain_id": cid, "description": "Wallet withdrawal to bank account"}) == 1


async def test_cancelling_an_approved_withdrawal_returns_the_money_with_a_row(rig, db):
    svc, cid = WalletService(db), rig["captain_id"]
    req = await _pending_withdrawal(db, svc, cid)
    await svc.review_withdrawal(req["id"], "approved", "admin", None)
    out = await svc.review_withdrawal(req["id"], "rejected", "admin", "bank rejected")
    assert out["status"] == "rejected" and out["returned_to_wallet"] is True
    assert await _balance(db, cid) == 100.0
    assert await db.wallet_transactions.count_documents({"captain_id": cid, "description": {"$regex": "returned to wallet"}}) == 1


# ---------------------------------------------------------------- FN1: Finance debit on paid


async def test_marking_a_withdrawal_paid_writes_one_finance_debit(rig, db):
    svc, cid = WalletService(db), rig["captain_id"]
    req = await _pending_withdrawal(db, svc, cid)
    await svc.review_withdrawal(req["id"], "approved", "admin", None)
    assert await db.finance_entries.count_documents({"source": "wallet_withdrawal", "source_id": req["id"]}) == 0
    await svc.review_withdrawal(req["id"], "paid", "admin", "UTR 123", reviewer_role="admin")
    entries = await db.finance_entries.find({"source": "wallet_withdrawal", "source_id": req["id"]}).to_list(None)
    assert len(entries) == 1
    e = entries[0]
    assert e["type"] == "debit" and e["amount_paise"] == 6000 and e["category"] == "Captain Wallet Payout"
    assert e["locked"] is True and e["service_center_id"] == rig["center_id"] and e["is_deleted"] is False
    # Paying again is refused and still leaves one entry.
    with pytest.raises(BadRequestException):
        await svc.review_withdrawal(req["id"], "paid", "admin", None)
    assert await db.finance_entries.count_documents({"source": "wallet_withdrawal", "source_id": req["id"]}) == 1
    # No money moves on 'paid': the wallet was debited at approval.
    assert await _balance(db, cid) == 40.0


async def test_a_finance_entry_failure_keeps_the_request_approved(rig, db, monkeypatch):
    svc, cid = WalletService(db), rig["captain_id"]
    req = await _pending_withdrawal(db, svc, cid)
    await svc.review_withdrawal(req["id"], "approved", "admin", None)

    from app.services.finance_service import FinanceService

    async def boom(self, **kwargs):
        raise Boom("finance down")

    monkeypatch.setattr(FinanceService, "create_system_entry", boom)
    with pytest.raises(Boom):
        await svc.review_withdrawal(req["id"], "paid", "admin", None)
    assert (await db.withdrawal_requests.find_one({"_id": ObjectId(req["id"])}))["status"] == "approved"
    monkeypatch.undo()
    assert (await svc.review_withdrawal(req["id"], "paid", "admin", None))["status"] == "paid"
    assert await db.finance_entries.count_documents({"source": "wallet_withdrawal", "source_id": req["id"]}) == 1


async def test_a_franchise_paid_center_makes_no_finance_entry(rig, db):
    await db.service_centers.update_one(
        {"_id": ObjectId(rig["center_id"])}, {"$set": {"operation": {"type": "franchise", "captain_pay_managed_by": "franchise"}}},
    )
    svc, cid = WalletService(db), rig["captain_id"]
    req = await _pending_withdrawal(db, svc, cid)
    await svc.review_withdrawal(req["id"], "approved", "admin", None)
    await svc.review_withdrawal(req["id"], "paid", "admin", None)
    assert await db.finance_entries.count_documents({"source": "wallet_withdrawal", "source_id": req["id"]}) == 0


# ---------------------------------------------------------------- coupons (A9 / CP1)


async def _coupon(db, cleanup, **overrides) -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    code = f"ACID{ObjectId()}"[:14].upper()
    doc = {
        "code": code, "coupon_type": "flat", "value": 100.0, "min_order_value": 0.0, "max_discount_amount": None,
        "usage_limit_per_user": 1, "total_usage_limit": None, "total_used": 0, "valid_from": now - timedelta(days=1),
        "valid_until": now + timedelta(days=5), "is_active": True, "offer_kind": "standard", "is_deleted": False, **overrides,
    }
    res = await db.coupons.insert_one(doc)
    cid = str(res.inserted_id)
    cleanup.append(("coupons", {"_id": res.inserted_id}))
    cleanup.append(("coupon_user_usage", {"coupon_id": cid}))
    cleanup.append(("coupon_usages", {"coupon_id": cid}))
    return code, cid


async def _customer(db, cleanup) -> str:
    uid = await make_customer(db)
    cleanup.append(("users", {"_id": ObjectId(uid)}))
    return uid


async def _counters(db, cid, uid):
    c = await db.coupons.find_one({"_id": ObjectId(cid)})
    u = await db.coupon_user_usage.find_one({"_id": f"{cid}:{uid}"})
    rows = await db.coupon_usages.count_documents({"coupon_id": cid, "user_id": uid})
    return c.get("total_used", 0), (u or {}).get("used", 0), rows


async def test_a_crash_before_the_usage_row_burns_no_counter(db, cleanup):
    code, cid = await _coupon(db, cleanup, usage_limit_per_user=2)
    uid = await _customer(db, cleanup)
    svc = CouponService(db)
    svc.usage_repo = SimpleNamespace(collection=_failing(db.coupon_usages, "insert_one"), count_for_user=svc.usage_repo.count_for_user)
    with pytest.raises(Boom):
        await svc.record_usage(cid, uid, "bk-1")
    assert await _counters(db, cid, uid) == (0, 0, 0)          # both counters rolled back with the row
    await CouponService(db).record_usage(cid, uid, "bk-1")     # and the use is still available
    assert await _counters(db, cid, uid) == (1, 1, 1)


async def test_recording_the_same_booking_twice_is_one_use(db, cleanup):
    code, cid = await _coupon(db, cleanup, usage_limit_per_user=3)
    uid = await _customer(db, cleanup)
    svc = CouponService(db)
    await svc.record_usage(cid, uid, "bk-same")
    await svc.record_usage(cid, uid, "bk-same")
    assert await _counters(db, cid, uid) == (1, 1, 1)


async def test_a_refused_total_limit_leaves_no_counter_behind(db, cleanup):
    code, cid = await _coupon(db, cleanup, usage_limit_per_user=5, total_usage_limit=1, total_used=1)
    uid = await _customer(db, cleanup)
    with pytest.raises(BadRequestException, match="usage limit"):
        await CouponService(db).record_usage(cid, uid, "bk-1")
    assert (await _counters(db, cid, uid))[1:] == (0, 0)


async def test_parallel_redemptions_never_exceed_the_total_limit(db, cleanup):
    code, cid = await _coupon(db, cleanup, usage_limit_per_user=1, total_usage_limit=3)
    users = [await _customer(db, cleanup) for _ in range(8)]
    results = await asyncio.gather(
        *[CouponService(db).record_usage(cid, u, f"bk-{i}") for i, u in enumerate(users)], return_exceptions=True,
    )
    assert sum(1 for r in results if not isinstance(r, BaseException)) == 3
    assert all(isinstance(r, BadRequestException) for r in results if isinstance(r, BaseException))
    assert (await db.coupons.find_one({"_id": ObjectId(cid)}))["total_used"] == 3
    assert await db.coupon_usages.count_documents({"coupon_id": cid}) == 3
    assert await coupon_counter_drift(db) == [] or all(r["coupon_id"] != cid for r in await coupon_counter_drift(db))


async def test_a_crash_while_giving_a_use_back_keeps_the_use_and_its_row(db, cleanup):
    code, cid = await _coupon(db, cleanup, usage_limit_per_user=1)
    uid = await _customer(db, cleanup)
    await CouponService(db).record_usage(cid, uid, "bk-1")
    svc = CouponService(db)
    svc.repo = SimpleNamespace(
        find_by_code=svc.repo.find_by_code, _oid=svc.repo._oid, collection=_failing(db.coupons, "update_one"),
    )
    with pytest.raises(Boom):
        await svc.reverse_usage(code, uid, "bk-1")
    assert await _counters(db, cid, uid) == (1, 1, 1)           # the row delete was rolled back too
    await CouponService(db).reverse_usage(code, uid, "bk-1")
    assert await _counters(db, cid, uid) == (0, 0, 0)
    await CouponService(db).reverse_usage(code, uid, "bk-1")    # a replay gives nothing back twice
    assert await _counters(db, cid, uid) == (0, 0, 0)


async def test_bundle_code_use_is_all_or_nothing_and_replay_safe(db, cleanup):
    bundle, codes = await make_bundle(db, cleanup, uses=2, per_user=1)
    uid = await _customer(db, cleanup)
    code = await db.coupon_codes.find_one({"code": codes[0]})
    code_id = str(code["_id"])
    cleanup.append(("coupon_user_usage", {"coupon_id": code_id}))
    svc = CouponService(db)
    coupon = await svc.codes.find_effective_by_id(code_id)

    svc.codes = SimpleNamespace(collection=_failing(db.coupon_codes, "update_one"))
    with pytest.raises(Boom):
        await svc._record_bundle_usage(coupon, uid, "bk-1")
    assert (await db.coupon_codes.find_one({"_id": code["_id"]}))["used_count"] == 0
    assert await db.coupon_usages.count_documents({"coupon_id": code_id}) == 0
    assert await db.coupon_user_usage.count_documents({"coupon_id": code_id, "used": {"$gt": 0}}) == 0

    svc = CouponService(db)
    await svc._record_bundle_usage(coupon, uid, "bk-1")
    await svc._record_bundle_usage(coupon, uid, "bk-1")         # replay
    assert (await db.coupon_codes.find_one({"_id": code["_id"]}))["used_count"] == 1
    assert await db.coupon_usages.count_documents({"coupon_id": code_id}) == 1


# ---------------------------------------------------------------- read-only health checks


async def test_customer_wallet_drift_flags_a_hand_edited_balance_only(db, cleanup):
    uid = await _customer(db, cleanup)
    cleanup.append(("customer_wallets", {"customer_id": uid}))
    cleanup.append(("customer_wallet_ledger", {"customer_id": uid}))
    wallet = CustomerWalletService(db)
    await wallet.post(uid, 100.0, "adjustment", key=f"h:{uid}:1", actor_id="seed-admin", actor_role="admin", note="seed")
    await wallet.post(uid, -30.0, "adjustment", key=f"h:{uid}:2")
    assert await customer_wallet_drift(db, [uid]) == []
    await db.customer_wallets.update_one({"customer_id": uid}, {"$inc": {"balance": 5}})
    rows = await customer_wallet_drift(db, [uid])
    assert len(rows) == 1 and rows[0]["customer_id"] == uid
    assert rows[0]["balance"] == 75.0 and rows[0]["ledger_sum"] == 70.0 and rows[0]["difference"] == 5.0


async def test_captain_wallet_drift_flags_a_hand_edited_balance_only(rig, db):
    svc, cid = WalletService(db), rig["captain_id"]
    await svc.credit(cid, 100.0, None, "a")
    await svc.debit(cid, 25.0, None, "b", allow_negative=True)
    assert await captain_wallet_drift(db, [cid]) == []
    await svc.admin_adjust(cid, -10.0, "fix")                    # adjustment rows use the last balance_after
    assert await captain_wallet_drift(db, [cid]) == []
    await db.captain_wallets.update_one({"captain_id": cid}, {"$inc": {"balance": 3}})
    rows = await captain_wallet_drift(db, [cid])
    assert len(rows) == 1 and rows[0]["difference"] == 3.0 and rows[0]["basis"] == "last_balance_after"


async def test_coupon_counter_drift_flags_a_counter_without_rows(db, cleanup):
    code, cid = await _coupon(db, cleanup, usage_limit_per_user=2)
    uid = await _customer(db, cleanup)
    await CouponService(db).record_usage(cid, uid, "bk-1")
    assert [r for r in await coupon_counter_drift(db) if r["coupon_id"] == cid] == []
    await db.coupons.update_one({"_id": ObjectId(cid)}, {"$inc": {"total_used": 1}})
    await db.coupon_user_usage.update_one({"_id": f"{cid}:{uid}"}, {"$inc": {"used": 1}})
    found = {(r["kind"], r["counter"], r["rows"]) for r in await coupon_counter_drift(db) if r["coupon_id"] == cid}
    assert found == {("total", 2, 1), ("per_user", 2, 1)}
