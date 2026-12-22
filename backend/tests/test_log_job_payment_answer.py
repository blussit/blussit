"""Log A Done Job takes the same 'How Was It Paid?' answer as Mark As Done (12-22): Cash / Online / Not Paid Yet.
Not Paid Yet logs the job with the whole (discounted) bill DUE and a stamp the Payment Due highlight quotes."""
import pytest
from pydantic import ValidationError

from app.services.booking_service import BookingService
from tests.conftest import cleanup, db  # noqa: F401 — fixtures
from tests.test_manager_done_jobs import _log, _track, rig  # noqa: F401 — fixtures/helpers


@pytest.mark.asyncio
async def test_not_paid_yet_logs_the_job_with_the_whole_bill_due(rig, cleanup):
    phone = "9666600031"
    _track(cleanup, phone)
    out = await BookingService(rig["db"]).create_manager_logged_visit(
        _log(rig, phone, payment_outcome="not_paid", unpaid_reason="Customer Will Pay Tomorrow"),
        manager_id=rig["manager_id"], manager_center_id=rig["center_id"],
    )
    b = out["bookings"][0]
    assert b["status"] == "completed" and b["payment_status"] == "pending"
    assert b["amount_paid"] == 0 and b["amount_due"] == b["total_amount"] > 0
    assert (b.get("paid_cash") or 0) == 0 and (b.get("paid_online") or 0) == 0
    raw = await rig["db"].bookings.find_one({"booking_number": b["booking_number"]})
    assert raw["completed_unpaid"]["reason"] == "Customer Will Pay Tomorrow" and not raw.get("cash_collected_by")


@pytest.mark.asyncio
async def test_not_paid_yet_with_a_discount_owes_the_discounted_bill(rig, cleanup):
    phone = "9666600032"
    _track(cleanup, phone)
    base = await BookingService(rig["db"]).create_manager_logged_visit(
        _log(rig, "9666600033"), manager_id=rig["manager_id"], manager_center_id=rig["center_id"])
    _track(cleanup, "9666600033")
    bill = base["bookings"][0]["total_amount"]
    out = await BookingService(rig["db"]).create_manager_logged_visit(
        _log(rig, phone, payment_outcome="not_paid", unpaid_reason="Pays Later", discount_amount=20),
        manager_id=rig["manager_id"], manager_center_id=rig["center_id"],
    )
    b = out["bookings"][0]
    assert b["total_amount"] == pytest.approx(bill - 20) and b["amount_due"] == pytest.approx(bill - 20) and b["amount_paid"] == 0
    assert b["payment_status"] == "pending"


@pytest.mark.asyncio
async def test_paid_outcomes_set_the_method_like_before(rig, cleanup):
    for phone, outcome, method in (("9666600034", "paid_cash", "cash"), ("9666600035", "paid_online", "online")):
        _track(cleanup, phone)
        out = await BookingService(rig["db"]).create_manager_logged_visit(
            _log(rig, phone, payment_outcome=outcome), manager_id=rig["manager_id"], manager_center_id=rig["center_id"])
        b = out["bookings"][0]
        assert b["payment_method"] == method and b["payment_status"] == "paid" and b["amount_due"] == 0


def test_not_paid_needs_a_reason_and_cannot_carry_a_tip(rig):
    with pytest.raises(ValidationError):
        _log(rig, "9666600036", payment_outcome="not_paid")
    with pytest.raises(ValidationError):
        _log(rig, "9666600036", payment_outcome="not_paid", unpaid_reason="Pays Later", tip_amount=10)
