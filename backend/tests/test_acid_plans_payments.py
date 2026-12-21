"""ACID wraps for the plan / society / Razorpay / shop money paths (money programme, P4).

Each test injects a failure at the SECOND write of a multi-step money
operation and asserts the state is either fully applied or fully absent — and
that the operation can be run again safely (idempotent replay):

  A3/PL3  manager cash plan sale: pass + revenue row in one transaction
  A4/PL5  auto-pay renewal: counter + renewed pass + revenue row in one transaction
  A5/PL6  society activation / renewal: passes + enrollment + revenue row in one transaction
  A6/RZ2  duplicate payment: ledger row + wallet credit atomic, replay re-posts the keyed credit
  A7/RZ1  refund webhook: the dedupe marker is a claim (`done`), effects replay without double-counting
  A8/PL4  plan bought online: pass born with its money fields, order linked in the same transaction
  SH2-4   shop: intent-first refund, stock + coupon + order in one transaction
  CP2     plan coupon total limit counts offers already sent
  PL8/9   one derive-on-read rule for "price paid"

Local Mongo only; the Razorpay client is stubbed.
"""
import asyncio
import itertools
from types import SimpleNamespace

import pytest
from bson import ObjectId

from app.core.exceptions import BadRequestException
from app.schemas.payment_schema import CreateOrderRequest, VerifyPaymentRequest
from app.services import payment_service
from app.services.customer_wallet_service import CustomerWalletService
from app.services.payment_service import PaymentService, _expected_subscription_signature
from app.services.subscription_service import PLAN_PRICE_PAID_EXPR, UserSubscriptionService, plan_price_paid
from app.utils.timezone import now_ist

from tests.factories import get_hatchback_type_id, make_customer, make_subscription_plan

pytestmark = pytest.mark.asyncio
_seq = itertools.count(1)


class _Boom(RuntimeError):
    """The injected crash."""


class _FailingOrders:
    """Wraps a collection; `insert_one` / `update_one` raise `_Boom` when `fail_on(doc)` says so."""

    def __init__(self, real, *, insert=None, update=None):
        self._real, self._insert, self._update = real, insert, update

    def __getattr__(self, name):
        return getattr(self._real, name)

    async def insert_one(self, doc, *a, **kw):
        if self._insert and self._insert(doc):
            raise _Boom("crash on insert")
        return await self._real.insert_one(doc, *a, **kw)

    async def update_one(self, flt, upd, *a, **kw):
        if self._update and self._update(flt, upd):
            raise _Boom("crash on update")
        return await self._real.update_one(flt, upd, *a, **kw)


class _StubSubscriptions:
    def __init__(self):
        self.remote = {"status": "active", "paid_count": 1, "current_end": None}

    def create(self, payload):
        return {"id": f"sub_stub_{next(_seq):04d}", "status": "created"}

    def fetch(self, subscription_id):
        return {"id": subscription_id, **self.remote}

    def cancel(self, subscription_id, data=None):
        return {"id": subscription_id, "status": "cancelled"}


class _StubPlans:
    def create(self, payload):
        return {"id": f"plan_stub_{next(_seq):04d}"}


class _StubClient:
    def __init__(self):
        self.plan = _StubPlans()
        self.subscription = _StubSubscriptions()


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setattr(payment_service.settings, "RAZORPAY_KEY_ID", "rzp_test_stub")
    monkeypatch.setattr(payment_service.settings, "RAZORPAY_KEY_SECRET", "stub_secret_key")
    client = _StubClient()
    monkeypatch.setattr(payment_service, "_razorpay_client", lambda: client)
    return client


@pytest.fixture
async def rig(db, cleanup):
    hatchback = await get_hatchback_type_id(db)
    customer_id = await make_customer(db)
    cleanup.append(("users", {"_id": ObjectId(customer_id)}))
    cleanup.append(("user_subscriptions", {"customer_id": customer_id}))
    cleanup.append(("payment_orders", {"customer_id": customer_id}))
    cleanup.append(("customer_wallets", {"customer_id": customer_id}))
    cleanup.append(("customer_wallet_ledger", {"customer_id": customer_id}))
    plan_id = await make_subscription_plan(db, vehicle_types=[hatchback])
    cleanup.append(("subscription_plans", {"_id": ObjectId(plan_id)}))
    cleanup.append(("razorpay_plans", {"plan_id": plan_id}))
    cleanup.append(("pass_claims", {"customer_id": customer_id}))
    return {"db": db, "customer_id": customer_id, "plan_id": plan_id, "hatchback": hatchback}


def _payload(**kw):
    base = dict(vehicle_type=None, service_id=None, send_whatsapp=False)
    base.update(kw)
    return SimpleNamespace(**base)


# ------------------------------------------------------------- A3 / PL3


async def test_cash_plan_sale_crash_leaves_no_pass_and_no_cash_without_a_revenue_row(rig, db, cleanup):
    svc = PaymentService(db)
    plan = await db.subscription_plans.find_one({"_id": ObjectId(rig["plan_id"])})
    svc.orders = _FailingOrders(db.payment_orders, insert=lambda d: d.get("kind") == "cash")

    with pytest.raises(_Boom):
        await svc._grant_cash_subscription("mgr-1", rig["customer_id"], plan, _payload(), 1499.0, 0.0, None, 1499.0)

    # The pass was rolled back with the failed revenue write — never "an active plan with cash taken and no ledger row".
    assert await db.user_subscriptions.count_documents({"customer_id": rig["customer_id"]}) == 0
    assert await db.payment_orders.count_documents({"customer_id": rig["customer_id"], "kind": "cash"}) == 0

    # The very same sale can simply be done again (the pass claim was released).
    svc2 = PaymentService(db)
    done = await svc2._grant_cash_subscription("mgr-1", rig["customer_id"], plan, _payload(), 1499.0, 0.0, None, 1499.0)
    sub = await db.user_subscriptions.find_one({"customer_id": rig["customer_id"]})
    rows = await db.payment_orders.find({"customer_id": rig["customer_id"], "kind": "cash"}).to_list(length=5)
    assert len(rows) == 1 and rows[0]["_id"] == f"subcash_{sub['_id']}"
    assert rows[0]["subscription_id"] == str(sub["_id"]) and rows[0]["amount_paise"] == 149900
    # Born complete: the pass reports what was paid, with no second write.
    assert sub["payment_method"] == "cash" and sub["amount_paid"] == 1499.0 and sub["assigned_by"] == "mgr-1"
    assert done["amount"] == 1499.0


# ------------------------------------------------------------- A4 / PL5


async def _live_mandate(svc, rig):
    created = await svc.create_order(
        rig["customer_id"], CreateOrderRequest(purpose="subscription", plan_id=rig["plan_id"], auto_pay=True)
    )
    mandate_id = created["subscription_id"]
    await svc.verify_payment(rig["customer_id"], VerifyPaymentRequest(
        razorpay_subscription_id=mandate_id, razorpay_payment_id="pay_a",
        razorpay_signature=_expected_subscription_signature(mandate_id, "pay_a")))
    return mandate_id


async def test_autopay_renewal_crash_between_renewal_and_revenue_row_heals_on_the_next_sweep(rig, db, gateway):
    svc = PaymentService(db)
    mandate_id = await _live_mandate(svc, rig)
    sub = await db.user_subscriptions.find_one({"customer_id": rig["customer_id"]})
    await db.user_subscriptions.update_one({"_id": sub["_id"]}, {"$set": {"remaining_service_count": 0, "status": "expired"}})
    gateway.subscription.remote = {"status": "active", "paid_count": 2, "current_end": int((now_ist().timestamp()) + 60 * 86400)}

    real = svc.orders
    svc.orders = _FailingOrders(real, insert=lambda d: d.get("kind") == "autopay_cycle")
    with pytest.raises(_Boom):
        await svc.sync_autopay_renewals()
    svc.orders = real

    # All-or-nothing: the counter did NOT advance, the pass was NOT renewed, no revenue row — so nothing is lost,
    # the cycle is simply still waiting to be applied.
    order = await db.payment_orders.find_one({"razorpay_subscription_id": mandate_id})
    assert order["cycles_applied"] == 1
    after = await db.user_subscriptions.find_one({"_id": sub["_id"]})
    assert after["status"] == "expired" and after.get("renewal_count", 0) == 0
    assert await db.payment_orders.count_documents({"kind": "autopay_cycle", "mandate_id": mandate_id}) == 0

    # The next sweep applies it — once.
    await db.payment_orders.update_one({"razorpay_subscription_id": mandate_id}, {"$unset": {"next_check_at": ""}})
    assert await svc.sync_autopay_renewals() == 1
    after = await db.user_subscriptions.find_one({"_id": sub["_id"]})
    assert after["status"] == "active" and after["renewal_count"] == 1
    rows = await db.payment_orders.find({"kind": "autopay_cycle", "mandate_id": mandate_id}).to_list(length=5)
    assert [r["_id"] for r in rows] == [f"cycle_{mandate_id}_2"]
    assert (await db.payment_orders.find_one({"razorpay_subscription_id": mandate_id}))["cycles_applied"] == 2

    # A replay of the same remote count changes nothing.
    await db.payment_orders.update_one({"razorpay_subscription_id": mandate_id}, {"$unset": {"next_check_at": ""}})
    assert await svc.sync_autopay_renewals() == 0
    assert await db.payment_orders.count_documents({"kind": "autopay_cycle", "mandate_id": mandate_id}) == 1


async def test_two_sweepers_apply_one_cycle_exactly_once(rig, db, gateway):
    svc = PaymentService(db)
    mandate_id = await _live_mandate(svc, rig)
    sub = await db.user_subscriptions.find_one({"customer_id": rig["customer_id"]})
    gateway.subscription.remote = {"status": "active", "paid_count": 2, "current_end": int(now_ist().timestamp() + 40 * 86400)}
    mandate = await db.payment_orders.find_one({"razorpay_subscription_id": mandate_id})
    subs = UserSubscriptionService(db)
    results = await asyncio.gather(*[
        PaymentService(db)._apply_autopay_cycle(mandate, 1, now_ist(), subs) for _ in range(4)
    ], return_exceptions=True)
    outcomes = sorted(r[0] for r in results if not isinstance(r, Exception))
    assert outcomes.count("renewed") == 1, results
    assert await db.payment_orders.count_documents({"kind": "autopay_cycle", "mandate_id": mandate_id}) == 1
    assert (await db.user_subscriptions.find_one({"_id": sub["_id"]}))["renewal_count"] == 1


# ------------------------------------------------------------- A8 / PL4


async def _paid_order(db, rig, **extra):
    order = {
        "_id": ObjectId(), "purpose": "subscription", "customer_id": rig["customer_id"], "plan_id": rig["plan_id"],
        "vehicle_type": rig["hatchback"], "amount_paise": 99900, "base_amount_paise": 119900, "currency": "INR",
        "status": "paid", "razorpay_order_id": f"order_stub_{next(_seq):06d}", "created_at": now_ist(), **extra,
    }
    await db.payment_orders.insert_one(order)
    return order


async def test_online_plan_is_born_with_its_money_and_the_order_knows_its_pass(rig, db):
    order = await _paid_order(db, rig)
    sub = await PaymentService(db)._activate_order_subscription(order)
    assert sub
    row = await db.user_subscriptions.find_one({"customer_id": rig["customer_id"]})
    assert row["payment_method"] == "online" and row["amount_paid"] == 999.0 and row["purchased_price"] == 1199.0
    assert (await db.payment_orders.find_one({"_id": order["_id"]}))["subscription_id"] == str(row["_id"])


async def test_online_plan_crash_linking_the_order_creates_no_half_finished_pass(rig, db):
    order = await _paid_order(db, rig)
    svc = PaymentService(db)
    svc.orders = _FailingOrders(db.payment_orders, update=lambda f, u: "subscription_id" in (u.get("$set") or {}))
    assert await svc._activate_order_subscription(order) is None
    # No pass without its order link / money fields; the order is parked for a human instead of vanishing.
    assert await db.user_subscriptions.count_documents({"customer_id": rig["customer_id"]}) == 0
    parked = await db.payment_orders.find_one({"_id": order["_id"]})
    assert parked["status"] == "paid_attention"


# ------------------------------------------------------------- A6 / RZ2


async def test_a_duplicate_payment_parks_once_and_is_never_credited_to_the_wallet(rig, db):
    """Founder 2026-12-21: a second payment is a refund due in the admin queue — never wallet money. One keyed row, replay-safe."""
    svc = PaymentService(db)
    order = {"purpose": "booking", "customer_id": rig["customer_id"], "booking_id": str(ObjectId()), "amount_paise": 25000,
             "razorpay_order_id": "order_x", "booking_number": "BK-X"}
    wallet = CustomerWalletService(db)
    assert await svc._record_duplicate_payment(order, "pay_dup1", "webhook") == "parked"
    # Replays (webhook retry + sweep) record nothing more and credit nothing.
    assert await svc._record_duplicate_payment(order, "pay_dup1", "sweep") == "parked"
    assert await db.payment_orders.count_documents({"_id": "dup_pay_dup1"}) == 1
    row = await db.payment_orders.find_one({"_id": "dup_pay_dup1"})
    assert row["status"] == "paid_attention" and row["refund_status"] == "due" and not row.get("resolved_at")
    assert await wallet.balance(rig["customer_id"]) == 0
    assert await db.customer_wallet_ledger.find_one({"key": "dup:pay_dup1"}) is None


async def test_an_old_row_marked_credited_by_a_crash_is_left_alone_and_nothing_new_is_credited(rig, db):
    """Rows written before 2026-12-21 may say "credited to wallet" with no wallet row (the old crash). The replay no longer posts a
    credit: nothing is ever put on a wallet automatically — an admin sees the row in the queue history and decides by hand."""
    svc = PaymentService(db)
    await db.payment_orders.insert_one({
        "_id": "dup_pay_old", "kind": "duplicate_payment", "purpose": "booking", "customer_id": rig["customer_id"],
        "razorpay_payment_id": "pay_old", "amount_paise": 40000, "currency": "INR", "status": "paid", "credited_to_wallet": True,
        "created_at": now_ist(),
    })
    order = {"purpose": "booking", "customer_id": rig["customer_id"], "amount_paise": 40000, "razorpay_order_id": "order_y"}
    assert await svc._record_duplicate_payment(order, "pay_old", "sweep") == "parked"
    assert await CustomerWalletService(db).balance(rig["customer_id"]) == 0


# ------------------------------------------------------------- A7 / RZ1


async def _refundable_order(db, rig, payment_id):
    order = {"_id": ObjectId(), "purpose": "subscription", "customer_id": rig["customer_id"], "razorpay_payment_id": payment_id,
             "amount_paise": 10000, "currency": "INR", "status": "paid", "paid_at": now_ist(), "created_at": now_ist()}
    await db.payment_orders.insert_one(order)
    return order


async def test_refund_crash_midway_is_re_applied_by_the_retry_without_double_counting(rig, db, monkeypatch):
    svc = PaymentService(db)
    order = await _refundable_order(db, rig, "pay_r1")
    await db.razorpay_refunds.delete_many({"_id": "rfnd_1"})

    real = PaymentService._debit_wallet_for_refund
    calls = {"n": 0}

    async def boom(self, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise _Boom("crash after the order was credited")
        return await real(self, *a, **kw)

    monkeypatch.setattr(PaymentService, "_debit_wallet_for_refund", boom)
    with pytest.raises(_Boom):
        await svc.record_refund("pay_r1", 10000, refund_id="rfnd_1", via="webhook")
    marker = await db.razorpay_refunds.find_one({"_id": "rfnd_1"})
    assert marker["done"] is False and marker["lease_until"] is None  # claim handed back for the retry
    assert (await db.payment_orders.find_one({"_id": order["_id"]}))["refunded_amount_paise"] == 10000

    # The gateway's retry: effects re-applied, the amount NOT added a second time.
    assert await svc.record_refund("pay_r1", 10000, refund_id="rfnd_1", via="webhook") == "refunded"
    row = await db.payment_orders.find_one({"_id": order["_id"]})
    assert row["refunded_amount_paise"] == 10000 and row["refund_status"] == "refunded" and row["refund_ids"] == ["rfnd_1"]
    assert (await db.razorpay_refunds.find_one({"_id": "rfnd_1"}))["done"] is True
    # Once finished, any further delivery is a duplicate.
    assert await svc.record_refund("pay_r1", 10000, refund_id="rfnd_1", via="webhook") == "duplicate_refund"
    assert (await db.payment_orders.find_one({"_id": order["_id"]}))["refunded_amount_paise"] == 10000


async def test_refund_in_flight_under_a_live_lease_answers_duplicate_but_a_stale_one_is_taken_over(rig, db):
    svc = PaymentService(db)
    order = await _refundable_order(db, rig, "pay_r2")
    live = now_ist().replace(microsecond=0)
    from datetime import timedelta

    await db.razorpay_refunds.insert_one({"_id": "rfnd_2", "payment_id": "pay_r2", "amount_paise": 10000, "done": False,
                                          "lease_until": live + timedelta(seconds=90), "at": live})
    assert await svc.record_refund("pay_r2", 10000, refund_id="rfnd_2", via="sweep") == "duplicate_refund"
    await db.razorpay_refunds.update_one({"_id": "rfnd_2"}, {"$set": {"lease_until": live - timedelta(seconds=5)}})
    assert await svc.record_refund("pay_r2", 10000, refund_id="rfnd_2", via="sweep") == "refunded"
    assert (await db.payment_orders.find_one({"_id": order["_id"]}))["refunded_amount_paise"] == 10000


async def test_refund_marker_written_before_this_change_still_means_done(rig, db):
    svc = PaymentService(db)
    await _refundable_order(db, rig, "pay_r3")
    await db.razorpay_refunds.insert_one({"_id": "rfnd_3", "payment_id": "pay_r3", "amount_paise": 10000, "via": "webhook", "at": now_ist()})
    assert await svc.record_refund("pay_r3", 10000, refund_id="rfnd_3", via="webhook") == "duplicate_refund"


@pytest.fixture(autouse=True)
async def _clean_refund_markers(db):
    yield
    await db.razorpay_refunds.delete_many({"_id": {"$in": ["rfnd_1", "rfnd_2", "rfnd_3"]}})
    await db.payment_orders.delete_many({"_id": {"$in": ["dup_pay_dup1", "dup_pay_old"]}})


# ------------------------------------------------------------- CP2


async def test_a_plan_coupon_cannot_be_offered_beyond_its_total_limit(rig, db):
    svc = PaymentService(db)
    coupon = {"total_usage_limit": 2, "total_used": 1}
    code = f"CP2{next(_seq)}"
    # One offer already sent with this code (open link) + one use spent = the limit.
    await db.payment_orders.insert_one({"_id": ObjectId(), "purpose": "subscription", "coupon_code": code, "status": "created",
                                        "customer_id": rig["customer_id"], "created_at": now_ist()})
    with pytest.raises(BadRequestException, match="fully claimed"):
        await svc._ensure_coupon_headroom(coupon, code)
    # The same offer being re-sent is not counted against itself; an unlimited coupon is never refused.
    open_id = (await db.payment_orders.find_one({"coupon_code": code}))["_id"]
    await svc._ensure_coupon_headroom(coupon, code, [open_id])
    await svc._ensure_coupon_headroom({"total_used": 99}, code)


async def test_a_failed_coupon_count_is_visible_on_the_sale_not_silently_lost(rig, db, cleanup, monkeypatch):
    from app.services.coupon_service import CouponService

    code = f"LIMITED{next(_seq)}"
    coupon = await db.coupons.insert_one({"code": code, "is_deleted": False, "created_at": now_ist()})
    cleanup.append(("coupons", {"_id": coupon.inserted_id}))
    order_id = ObjectId()
    await db.payment_orders.insert_one({"_id": order_id, "customer_id": rig["customer_id"], "purpose": "subscription", "created_at": now_ist()})

    async def refuse(self, *a, **kw):
        raise BadRequestException("This coupon has just been fully claimed.")

    monkeypatch.setattr(CouponService, "record_usage", refuse)
    await PaymentService(db)._spend_plan_coupon(code, rig["customer_id"], "sub1", order_id)
    assert "fully claimed" in (await db.payment_orders.find_one({"_id": order_id}))["coupon_usage_error"]


# ------------------------------------------------------------- PL8 / PL9


async def test_plan_price_paid_python_and_mongo_rules_agree(db, cleanup):
    shapes = [
        {"amount_paid": 999.0, "purchased_price": 1199.0},                          # discounted online sale
        {"purchased_price": 1199.0},                                                # self-serve, nothing stamped
        {"purchased_price": 1199.0, "service_center_id": "c1"},                    # staff grant, amount unknown
        {"amount_paid": 0.0, "purchased_price": 1199.0, "service_center_id": "c1"},  # free grant
        {"amount_paid": 500.0, "service_center_id": "c1"},
    ]
    ids = []
    for i, s in enumerate(shapes):
        r = await db.user_subscriptions.insert_one({"customer_id": f"pl8-{i}-{next(_seq)}", **s})
        ids.append(r.inserted_id)
    cleanup.append(("user_subscriptions", {"_id": {"$in": ids}}))
    rows = await db.user_subscriptions.aggregate([
        {"$match": {"_id": {"$in": ids}}}, {"$project": {"paid": PLAN_PRICE_PAID_EXPR}},
    ]).to_list(length=10)
    by_id = {r["_id"]: r["paid"] for r in rows}
    for _id, shape in zip(ids, shapes):
        py = plan_price_paid(shape)
        assert by_id[_id] == (py if py is not None else 0), shape
