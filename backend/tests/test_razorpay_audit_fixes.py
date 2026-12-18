"""
Razorpay audit fixes (2026-12-18):

  - refund.failed and payment.dispute.* webhooks never sit silently;
  - a webhook event row stuck "processing" is reprocessed, once;
  - the checkout-order sweep reaches 7 days (twice a day after 48 h);
  - the Shop's verify checks amount + currency BEFORE capturing.

Stubbed gateway only: nothing reaches Razorpay.
"""
import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
from bson import ObjectId

from app.schemas.payment_schema import CreateOrderRequest
from app.services.payment_service import PaymentService
from app.utils.timezone import from_stored, now_ist

from tests.test_payment_reconciliation import (  # noqa: F401 — fixtures
    _age, _booking, _parked_booking, _seq, _signed, rig, rzp, webhook_secret,
)
from tests.test_shop_catalog import _admin, _customer_headers, _product
from tests.test_shop_orders import MP, _clean, _items, _set, _sig, gw  # noqa: F401 — fixtures
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio


async def _event(svc, cleanup, name: str, payload: dict, event_id: str | None = None) -> dict:
    event_id = event_id or f"evt_af_{next(_seq)}"
    cleanup.append(("razorpay_webhook_events", {"_id": event_id}))
    raw, sig = _signed({"event": name, "payload": payload})
    return await svc.handle_webhook(raw, sig, event_id)


def _refund_payload(refund_id: str, payment_id: str, amount: int = 50000) -> dict:
    return {"refund": {"entity": {"id": refund_id, "payment_id": payment_id, "amount": amount, "status": "failed"}}}


def _dispute_payload(dispute_id: str, payment_id: str, status: str, amount: int = 50000) -> dict:
    return {"dispute": {"entity": {
        "id": dispute_id, "payment_id": payment_id, "amount": amount, "currency": "INR", "status": status,
        "reason_code": "goods_or_services_not_provided", "respond_by": 1893456000,
    }}}


async def _refund_due_row(db, cleanup, payment_id: str) -> str:
    row_id = f"refund_af_{payment_id}"
    cleanup.append(("payment_orders", {"_id": row_id}))
    await db.payment_orders.insert_one({
        "_id": row_id, "kind": "refund_due", "purpose": "booking", "booking_id": str(ObjectId()), "booking_number": "BK-AF",
        "razorpay_payment_id": payment_id, "amount_paise": 50000, "currency": "INR", "status": "paid_attention",
        "refund_status": "due", "resolved_at": None, "attention_reason": "paid online, then cancelled — refund it",
        "created_at": now_ist(), "flagged_at": now_ist(),
    })
    return row_id


async def _alerts(db, title: str) -> int:
    return await db.notifications.count_documents({"title": title})


# -- refund.failed ----------------------------------------------------------------


async def test_refund_failed_flags_the_refund_row_and_tells_admins_once(db, rzp, webhook_secret, cleanup):
    cleanup.append(("notifications", {"title": "Refund failed"}))
    svc = PaymentService(db)
    payment_id = f"pay_af_{next(_seq)}"
    row_id = await _refund_due_row(db, cleanup, payment_id)
    before = await _alerts(db, "Refund failed")

    out = await _event(svc, cleanup, "refund.failed", _refund_payload("rfnd_af_1", payment_id))
    assert out["outcome"] == "refund_failed"
    row = await db.payment_orders.find_one({"_id": row_id})
    assert row["refund_status"] == "failed" and row["refund_failed_id"] == "rfnd_af_1"
    assert row["status"] == "paid_attention" and row.get("resolved_at") is None  # still in the attention queue
    assert "rfnd_af_1" in row["attention_reason"]
    after = await _alerts(db, "Refund failed")
    assert after > before

    # Razorpay re-delivers under a new event id: nothing changes, nobody is told twice.
    again = await _event(svc, cleanup, "refund.failed", _refund_payload("rfnd_af_1", payment_id))
    assert again["outcome"] == "duplicate_refund_failure"
    assert await _alerts(db, "Refund failed") == after

    # A later successful refund of the same payment still closes the row.
    done = await _event(svc, cleanup, "refund.processed", {"refund": {"entity": {
        "id": "rfnd_af_2", "payment_id": payment_id, "amount": 50000, "status": "processed"}}})
    assert done["outcome"] == "refunded"
    assert (await db.payment_orders.find_one({"_id": row_id}))["refund_status"] == "refunded"


async def test_refund_failed_with_no_row_still_lands_on_the_queue(db, rzp, webhook_secret, cleanup):
    cleanup.append(("notifications", {"title": "Refund failed"}))
    svc = PaymentService(db)
    payment_id = f"pay_af_{next(_seq)}"
    cleanup.append(("payment_orders", {"_id": "refundfail_rfnd_af_9"}))
    out = await _event(svc, cleanup, "refund.failed", _refund_payload("rfnd_af_9", payment_id, 12300))
    assert out["outcome"] == "refund_failed"
    row = await db.payment_orders.find_one({"_id": "refundfail_rfnd_af_9"})
    assert row["kind"] == "refund_failed" and row["status"] == "paid_attention" and row.get("resolved_at") is None
    assert row["refund_status"] == "failed" and row["amount_paise"] == 12300


async def test_failed_refund_still_counts_as_owed_money(db, cleanup):
    """The collections "refunds due" tile counts a failed refund as still owed."""
    cleanup.append(("payment_orders", {"_id": {"$in": ["refundfail_tile_1"]}}))
    await db.payment_orders.insert_one({
        "_id": "refundfail_tile_1", "kind": "refund_failed", "status": "paid_attention", "refund_status": "failed",
        "resolved_at": None, "amount_paise": 77700, "razorpay_payment_id": "pay_tile", "created_at": now_ist(), "flagged_at": now_ist(),
    })
    today = now_ist().date().isoformat()
    report = await PaymentService(db).admin_collections(today, today)
    assert report["refunds"]["due_amount"] >= 777
    assert any(a["id"] == "refundfail_tile_1" and a["kind"] == "refund_failed" for a in report["attention"])


# -- disputes ---------------------------------------------------------------------


async def test_dispute_is_recorded_updated_and_closed(db, rzp, webhook_secret, cleanup):
    cleanup.append(("notifications", {"title": "Payment dispute"}))
    svc = PaymentService(db)
    payment_id = f"pay_af_{next(_seq)}"
    cleanup.append(("payment_orders", {"_id": {"$in": ["dispute_dis_af_1", "dis_af_paid"]}}))
    await db.payment_orders.insert_one({
        "_id": "dis_af_paid", "purpose": "booking", "customer_id": str(ObjectId()), "booking_id": str(ObjectId()),
        "razorpay_order_id": "order_dis_af", "razorpay_payment_id": payment_id, "amount_paise": 50000, "status": "paid",
        "paid_at": now_ist(), "created_at": now_ist(),
    })
    before = await _alerts(db, "Payment dispute")

    assert (await _event(svc, cleanup, "payment.dispute.created", _dispute_payload("dis_af_1", payment_id, "open")))["outcome"] == "dispute_open"
    row = await db.payment_orders.find_one({"_id": "dispute_dis_af_1"})
    assert row["kind"] == "dispute" and row["status"] == "paid_attention" and row.get("resolved_at") is None
    assert row["dispute_status"] == "open" and row["amount_paise"] == 50000 and row["razorpay_payment_id"] == payment_id
    assert "goods_or_services_not_provided" in row["attention_reason"] and row["booking_id"]
    paid = await db.payment_orders.find_one({"_id": "dis_af_paid"})
    assert paid["dispute_id"] == "dis_af_1" and paid["dispute_status"] == "open" and paid["status"] == "paid"  # nothing automatic
    opened = await _alerts(db, "Payment dispute")
    assert opened > before

    # The same status again: still one row, no second alert.
    await _event(svc, cleanup, "payment.dispute.created", _dispute_payload("dis_af_1", payment_id, "open"))
    assert await db.payment_orders.count_documents({"_id": "dispute_dis_af_1"}) == 1
    assert await _alerts(db, "Payment dispute") == opened

    # Moves along: under review (told), then won leaves the queue by itself.
    await _event(svc, cleanup, "payment.dispute.under_review", _dispute_payload("dis_af_1", payment_id, "under_review"))
    assert (await db.payment_orders.find_one({"_id": "dispute_dis_af_1"}))["dispute_status"] == "under_review"
    await _event(svc, cleanup, "payment.dispute.won", _dispute_payload("dis_af_1", payment_id, "won"))
    won = await db.payment_orders.find_one({"_id": "dispute_dis_af_1"})
    assert won["resolved_at"] is not None and won["resolution"] == "dispute_won"


async def test_lost_dispute_stays_open_and_unknown_payment_is_still_recorded(db, rzp, webhook_secret, cleanup):
    cleanup.append(("notifications", {"title": "Payment dispute"}))
    cleanup.append(("payment_orders", {"_id": "dispute_dis_af_2"}))
    svc = PaymentService(db)
    out = await _event(svc, cleanup, "payment.dispute.lost", _dispute_payload("dis_af_2", "pay_not_ours", "lost"))
    assert out["outcome"] == "dispute_lost"
    row = await db.payment_orders.find_one({"_id": "dispute_dis_af_2"})
    assert row.get("resolved_at") is None and row["dispute_status"] == "lost"


async def test_other_events_are_still_ignored(db, rzp, webhook_secret, cleanup):
    svc = PaymentService(db)
    assert (await _event(svc, cleanup, "payout.processed", {}))["outcome"] == "ignored"
    assert (await _event(svc, cleanup, "refund.failed", {"refund": {"entity": {}}}))["outcome"] == "ignored"
    assert (await _event(svc, cleanup, "payment.dispute.created", {}))["outcome"] == "ignored"


# -- a webhook event stuck "processing" ----------------------------------------


async def test_stuck_processing_event_is_reprocessed_once(db, rzp, webhook_secret, cleanup):
    cleanup.append(("notifications", {"title": "Refund failed"}))
    svc = PaymentService(db)
    payment_id = f"pay_af_{next(_seq)}"
    await _refund_due_row(db, cleanup, payment_id)
    raw, sig = _signed({"event": "refund.failed", "payload": _refund_payload("rfnd_af_5", payment_id)})

    # A fresh "processing" row (another instance is on it right now) is a duplicate.
    fresh_id = f"evt_af_{next(_seq)}"
    cleanup.append(("razorpay_webhook_events", {"_id": fresh_id}))
    await db.razorpay_webhook_events.insert_one({"_id": fresh_id, "event": "refund.failed", "status": "processing", "received_at": now_ist()})
    assert (await svc.handle_webhook(raw, sig, fresh_id))["status"] == "duplicate"

    # One abandoned 10 minutes ago is taken over — by exactly one of two simultaneous retries.
    stuck_id = f"evt_af_{next(_seq)}"
    cleanup.append(("razorpay_webhook_events", {"_id": stuck_id}))
    await db.razorpay_webhook_events.insert_one(
        {"_id": stuck_id, "event": "refund.failed", "status": "processing", "received_at": now_ist() - timedelta(minutes=10)}
    )
    results = await asyncio.gather(svc.handle_webhook(raw, sig, stuck_id), svc.handle_webhook(raw, sig, stuck_id))
    assert sorted(r["status"] for r in results) == ["duplicate", "ok"]
    stored = await db.razorpay_webhook_events.find_one({"_id": stuck_id})
    assert stored["status"] == "processed" and stored["reclaims"] == 1

    # A finished event is never reprocessed, however old.
    await db.razorpay_webhook_events.update_one({"_id": stuck_id}, {"$set": {"received_at": now_ist() - timedelta(days=1)}})
    assert (await svc.handle_webhook(raw, sig, stuck_id))["status"] == "duplicate"


# -- the order sweep reaches 7 days --------------------------------------------------


async def test_sweep_settles_a_payment_confirmed_days_late_and_backs_off_twice_a_day(rig, db, rzp):
    booking = await _parked_booking(rig)
    svc = PaymentService(db)
    order = await svc.create_order(rig["customer_id"], CreateOrderRequest(purpose="booking", booking_id=booking["id"]))
    await _age(db, order["order_id"], 3 * 24 * 60)  # three days old

    assert await svc.sync_pending_orders() == 0  # nothing paid: looked at, backed off
    assert order["order_id"] in rzp.order.lookups
    stored = await db.payment_orders.find_one({"razorpay_order_id": order["order_id"]})
    wait = from_stored(stored["next_check_at"]) - now_ist()
    assert timedelta(hours=11) < wait <= timedelta(hours=12, minutes=1)

    rzp.order.lookups.clear()
    await svc.sync_pending_orders()
    assert order["order_id"] not in rzp.order.lookups  # not due again for 12 h

    # The bank confirms it late: the next due pass settles it.
    rzp.order.pay(order["order_id"])
    await db.payment_orders.update_one({"razorpay_order_id": order["order_id"]}, {"$set": {"next_check_at": now_ist() - timedelta(minutes=1)}})
    assert await svc.sync_pending_orders() == 1
    assert (await _booking(db, booking["id"]))["payment_status"] == "paid"


async def test_sweep_stops_looking_after_seven_days(rig, db, rzp):
    booking = await _parked_booking(rig)
    svc = PaymentService(db)
    order = await svc.create_order(rig["customer_id"], CreateOrderRequest(purpose="booking", booking_id=booking["id"]))
    await _age(db, order["order_id"], 8 * 24 * 60)
    await svc.sync_pending_orders()
    assert order["order_id"] not in rzp.order.lookups


# -- Shop verify: amount and currency before capture ---------------------------------


async def _online_shop_order(c, db, h, ch, price=300):
    a = await _product(c, h, name="ZT RZ", price=price, stock_qty=5)
    await _set(c, h, shipping_fee=0)
    r = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP}, headers=ch)).json()["data"]
    return r["order"], r["checkout"]["order_id"]


def _watch_capture(gw):
    captured: list[str] = []

    def capture(pid, amount, data):
        captured.append(pid)
        gw.payments[pid]["status"] = "captured"
        return gw.payments[pid]

    gw.payment = SimpleNamespace(fetch=lambda pid: gw.payments[pid], capture=capture, refund=gw.payment.refund)
    return captured


async def _verify(c, ch, order, rid, pid="pay_T1"):
    return await c.post(
        f"/api/v1/shop/orders/{order['id']}/verify-payment",
        json={"razorpay_order_id": rid, "razorpay_payment_id": pid, "razorpay_signature": _sig(rid, pid)}, headers=ch,
    )


async def test_shop_never_captures_an_authorised_payment_of_the_wrong_amount(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    captured = _watch_capture(gw)
    async with _client() as c:
        order, rid = await _online_shop_order(c, db, h, ch)
        gw.capture_for(rid, 10, status="authorized")  # authorised for far less than the order
        resp = await _verify(c, ch, order, rid)
        assert resp.status_code == 409
        assert captured == []  # never turned into real money
        row = await db.shop_orders.find_one({"order_no": order["order_no"]})
        assert row["status"] == "pending_payment" and "not captured" in row["needs_attention"]


async def test_shop_refuses_a_payment_in_another_currency(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    captured = _watch_capture(gw)
    async with _client() as c:
        order, rid = await _online_shop_order(c, db, h, ch)
        gw.capture_for(rid, 300, status="authorized")
        gw.payments["pay_T1"]["currency"] = "USD"
        assert (await _verify(c, ch, order, rid)).status_code == 409
        assert captured == []


async def test_shop_captures_a_matching_authorised_payment(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    captured = _watch_capture(gw)
    async with _client() as c:
        order, rid = await _online_shop_order(c, db, h, ch)
        gw.capture_for(rid, 300, status="authorized")
        resp = await _verify(c, ch, order, rid)
        assert resp.status_code == 200, resp.text
        assert captured == ["pay_T1"] and resp.json()["data"]["status"] == "confirmed"


async def test_shop_accepts_a_customer_borne_convenience_fee(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        order, rid = await _online_shop_order(c, db, h, ch)
        pay = gw.capture_for(rid, 300)
        pay.update({"amount": 30000 + 700, "fee": 700, "fee_bearer": "customer"})  # Razorpay adds the fee on top
        resp = await _verify(c, ch, order, rid)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["payment"]["status"] == "paid"


async def test_shop_webhook_uses_the_same_amount_check(db, gw):
    from app.services.shop_order_service import ShopOrderService

    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        order, rid = await _online_shop_order(c, db, h, ch)
    doc = await db.shop_orders.find_one({"order_no": order["order_no"]})
    svc = ShopOrderService(db)
    bad = {"id": "pay_W1", "status": "captured", "amount": 30000, "currency": "USD"}
    assert await svc.settle_from_webhook(doc, bad) == "amount_mismatch"
    fee = {"id": "pay_W2", "status": "captured", "amount": 30700, "fee": 700, "fee_bearer": "customer", "currency": "INR"}
    assert await svc.settle_from_webhook(doc, fee) == "confirmed"
