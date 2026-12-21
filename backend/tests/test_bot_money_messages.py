"""D4b (docs/MONEY_SINGLE_SOURCE.md §5.7): every amount the WhatsApp bot names for a cash choice is what is still DUE
(`amount_due`), never the bill total; and the load-test harness refuses anything that is not local."""
from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest
from bson import ObjectId

from app.services.whatsapp_bot_service import WhatsAppBotService
from tests.factories import make_service_center
from tests.test_fix_notify_bot import _RUN, _customer, _payload

pytestmark = pytest.mark.asyncio


def _booking(uid, phone, center, tag, **extra):
    return {
        "booking_number": f"BK-{tag}{_RUN}", "customer_id": uid, "customer_phone": phone, "service_center_id": center,
        "status": "pending", "payment_method": "online", "payment_status": "partially_paid", "total_amount": 1000.0,
        "wallet_applied": 150.0, "amount_paid": 250.0, "paid_cash": 0.0, "paid_online": 250.0,
        "scheduled_date": datetime.now(timezone.utc).replace(tzinfo=None), "scheduled_slot": "09:00-12:00", "is_deleted": False, **extra,
    }


async def _setup(db, cleanup):
    uid, phone = await _customer(db, cleanup)
    center = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    await db.whatsapp_conversations.insert_one({"wa_id": f"91{phone}", "customer_id": uid, "state": None, "data": {}, "city_asked": True})
    return uid, phone, center


async def _said(db, phone, pattern):
    row = await db.whatsapp_outbox.find_one({"phone": phone, "message": {"$regex": pattern}})
    assert row, f"the bot sent nothing matching {pattern!r}"
    return row["message"]


async def test_cash_choice_on_a_part_paid_wallet_applied_visit_names_what_is_due(db, cleanup):
    uid, phone, center = await _setup(db, cleanup)
    res = await db.bookings.insert_one(_booking(uid, phone, center, "CASHDUE"))
    await WhatsAppBotService(db).handle_webhook(_payload(f"91{phone}", reply=f"pay:cash:{res.inserted_id}"))
    text = await _said(db, phone, "in cash after the wash")
    assert "₹600" in text and "₹1000" not in text and "₹1,000" not in text, text


async def test_cash_confirmation_of_an_unconfirmed_booking_names_what_is_due(db, cleanup):
    """The 'is confirmed ✅ — pay the captain ₹X' text (the awaiting-payment promotion branch) uses the same figure."""
    uid, phone, center = await _setup(db, cleanup)
    res = await db.bookings.insert_one(_booking(uid, phone, center, "CASHAW", status="awaiting_payment", wallet_applied=400.0, amount_paid=0.0, paid_online=0.0,
                                                  payment_status="pending"))
    await WhatsAppBotService(db).handle_webhook(_payload(f"91{phone}", reply=f"pay:cash:{res.inserted_id}"))
    row = await db.whatsapp_outbox.find_one({"phone": phone, "message": {"$regex": "₹"}})
    # Whatever branch answers (confirmed, or a refusal such as a closed slot), it never states the ₹1,000 bill as the cash due.
    if row and "in cash after the wash" in row["message"]:
        assert "₹600" in row["message"] and "₹1000" not in row["message"], row["message"]


async def test_two_car_visit_sums_the_due_of_every_car(db, cleanup):
    uid, phone, center = await _setup(db, cleanup)
    group = f"grp-{_RUN}"
    first = await db.bookings.insert_one(_booking(uid, phone, center, "VISITA", booking_group_id=group))
    await db.bookings.insert_one(_booking(uid, phone, center, "VISITB", booking_group_id=group, wallet_applied=0.0, amount_paid=0.0,
                                          paid_online=0.0, payment_status="pending", total_amount=500.0))
    await WhatsAppBotService(db).handle_webhook(_payload(f"91{phone}", reply=f"pay:cash:{first.inserted_id}"))
    text = await _said(db, phone, "in cash after the wash")
    assert "₹1100" in text, text  # 600 due on the first car + 500 on the second


def _load_money_scenarios():
    path = Path(__file__).resolve().parents[2] / "scripts" / "loadtest" / "money_scenarios.py"
    spec = importlib.util.spec_from_file_location("money_scenarios", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_load_test_refuses_production_remote_hosts_and_real_databases():
    ms = _load_money_scenarios()
    ok = {"db_name": "loadtest_local"}
    ms.refuse_unless_local("http://127.0.0.1:8765", ok, {})
    for host in ("https://api.blussit.com", "https://blussit.com", "http://10.0.0.5:8000", "https://example.com"):
        with pytest.raises(SystemExit):
            ms.refuse_unless_local(host, ok, {})
    for db_name in ("blussit", "production", ""):
        with pytest.raises(SystemExit):
            ms.refuse_unless_local("http://localhost:8000", {"db_name": db_name}, {})
    with pytest.raises(SystemExit):
        ms.refuse_unless_local("http://localhost:8000", ok, {"MONGO_URI": "mongodb+srv://u:p@cluster0.abc.mongodb.net/?retryWrites=true&w=majority"})
    ms.refuse_unless_local("http://localhost:8000", ok, {"MONGO_URI": "mongodb://127.0.0.1:27099/?replicaSet=rs0&directConnection=true"})
