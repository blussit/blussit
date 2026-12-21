"""S1.1 — `booking_money.derive` is the ONE derivation and gives the same numbers as every helper it replaces.

(1) shape table: for every kind of booking document (legacy paid, modern part-paid with wallet, refund states, cancelled,
    completed captain job, manager-done, tip in either bucket, plan-covered) derive() equals the individual helpers;
(2) the randomised cross-screen scenarios: after EVERY step each booking's STORED money keys equal derived_fields(booking)
    — the writers and the derivation never disagree."""
import pytest

from app.services import booking_money as bm
from app.services import money_service as ms
from tests import test_money_agreement as tma
from tests.test_money_agreement import _leave_no_adjustment_rows_behind, _no_staff_throttle  # noqa: F401  (autouse fixtures)

SHAPES = {
    "legacy_paid_cash": {"total_amount": 500.0, "payment_status": "paid", "payment_method": "cash", "status": "completed", "captain_id": "c1", "captain_earning": 300.0, "wallet_settled_as": "cash"},
    "legacy_paid_online": {"total_amount": 500.0, "payment_status": "paid", "payment_method": "online", "status": "completed"},
    "legacy_unpaid": {"total_amount": 500.0, "payment_status": "pending", "payment_method": "cash", "status": "confirmed"},
    "modern_part_paid_wallet": {"total_amount": 500.0, "payment_status": "partially_paid", "amount_paid": 200.0, "wallet_applied": 50.0, "paid_online": 200.0, "paid_cash": 0.0, "status": "confirmed"},
    "modern_paid_cash_captain": {"total_amount": 500.0, "payment_status": "paid", "amount_paid": 500.0, "paid_cash": 500.0, "paid_online": 0.0, "captain_cash_collected": 500.0, "captain_id": "c1", "status": "completed", "captain_earning": 320.0},
    "refund_due": {"total_amount": 500.0, "payment_status": "refund_due", "amount_paid": 500.0, "refund_due_amount": 35.0, "status": "cancelled"},
    "refunded_legacy": {"total_amount": 500.0, "payment_status": "refunded", "payment_method": "online", "status": "cancelled"},
    "cancelled_paid": {"total_amount": 500.0, "payment_status": "paid", "amount_paid": 500.0, "status": "cancelled"},
    "manager_done": {"total_amount": 500.0, "payment_status": "paid", "amount_paid": 500.0, "paid_cash": 500.0, "captain_id": "c1", "completed_by_role": "manager", "status": "completed"},
    "tip_cash": {"total_amount": 520.0, "tip_amount": 20.0, "tip_method": "cash", "payment_status": "paid", "amount_paid": 520.0, "paid_cash": 20.0, "paid_online": 500.0, "status": "completed"},
    "tip_online": {"total_amount": 520.0, "tip_amount": 20.0, "tip_method": "online", "payment_status": "paid", "amount_paid": 520.0, "paid_cash": 0.0, "paid_online": 520.0, "status": "completed"},
    "plan_covered": {"total_amount": 100.0, "subscription_id": "s1", "discount_amount": 349.0, "manager_discount": 0.0, "payment_status": "paid", "amount_paid": 100.0, "paid_online": 100.0, "status": "completed"},
    "discounted": {"total_amount": 330.0, "discount_amount": 30.0, "manager_discount": 19.0, "captain_discount": 10.0, "payment_status": "paid", "amount_paid": 330.0, "paid_cash": 330.0, "status": "completed"},
    "empty": {},
}


@pytest.mark.parametrize("name", sorted(SHAPES))
def test_derive_equals_the_helpers_it_composes(name):
    b = SHAPES[name]
    d = bm.derive(b)
    view = bm.money_view(b)
    cash, online = bm.received_by_method(b)
    assert (d["total"], d["wallet_applied"], d["amount_paid"], d["amount_due"], d["payment_status"]) == (
        view["total"], view["wallet_applied"], view["amount_paid"], view["amount_due"], view["payment_status"])
    assert (d["paid_cash"], d["paid_online"]) == (cash, online)
    assert d["amount_paid"] == bm.amount_paid_of(b) and d["amount_due"] == bm.amount_due(b)
    assert d["captain_cash_held"] == bm.captain_cash_held(b) and d["captain_wallet_target"] == bm.captain_wallet_target(b)
    assert d["commission_base_paise"] == bm.commission_base_paise(b) and d["plan_covered_base_paise"] == bm.plan_covered_base_paise(b)
    parts = bm.discount_parts(b)
    assert d["discount"] == parts and parts["other"] >= 0
    flat = bm.derived_fields(b)
    assert flat == {
        "amount_paid": d["amount_paid"], "paid_cash": cash, "paid_online": online, "wallet_applied": d["wallet_applied"],
        "amount_due": d["amount_due"], "payment_status": d["payment_status"], "captain_cash_collected": d["captain_cash_held"],
    }
    if b.get("status") == "completed":
        assert d["platform_earning"] == round(d["total"] - d["captain_earning"], 2)
    else:
        assert d["platform_earning"] is None


def test_the_split_has_one_definition():
    assert ms.received_by_method is bm.received_by_method
    assert (ms.CASH, ms.ONLINE) == (bm.CASH, bm.ONLINE) == ("cash", "online")


def test_the_tip_bucket_follows_the_tip_method():
    assert bm.tip_bucket({"tip_amount": 20.0, "tip_method": "online"}) == ("paid_online", 20.0)
    assert bm.tip_bucket({"tip_amount": 20.0}) == ("paid_cash", 20.0)
    assert bm.tip_bucket({}) == ("paid_cash", 0.0)


STORED_KEYS = ("amount_paid", "paid_cash", "paid_online", "wallet_applied", "amount_due", "payment_status", "captain_cash_collected")


@pytest.mark.asyncio
@pytest.mark.parametrize("seed", [11, 42, 101, 2026, 4242, 777])
async def test_stored_money_keys_equal_the_derivation_after_every_step(db, seed, monkeypatch):
    original = tma.audit

    async def audit_with_parity(ctx):
        found = list(await original(ctx))
        for d in await ctx.docs():
            want = bm.derived_fields(d)
            for key in STORED_KEYS:
                have = d.get(key)
                if have is None:
                    continue
                ok = have == want[key] if isinstance(have, str) else abs(float(have) - float(want[key])) <= 0.0051
                if not ok:
                    found.append((f"PARITY:{key}", f"{d['booking_number']}: stored {have!r} but derive() says {want[key]!r}"))
        return found

    monkeypatch.setattr(tma, "audit", audit_with_parity)
    ctx = await tma.run_scenario(db, seed)
    assert len(ctx.log) >= 8
    assert not ctx.violations, tma._fmt(ctx)
