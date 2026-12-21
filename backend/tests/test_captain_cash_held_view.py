"""D3 (docs/MONEY_SINGLE_SOURCE.md §5.7): the captain's own job view carries the cash he still holds — the SAME
figure as the manager's Take Cash (collected − handed in), so the Earnings tile can never show another number."""
from __future__ import annotations

from app.services.booking_service import _redact_financials
from app.services.payroll_cash import CashMixin


def _job(**extra):
    base = {"captain_id": "cap1", "status": "completed", "total_amount": 1800.0, "payment_method": "cash", "payment_status": "paid",
            "amount_paid": 1800.0, "paid_cash": 1800.0, "captain_cash_collected": 1800.0, "completed_by_role": "captain"}
    return {**base, **extra}


def test_captain_view_holds_what_the_manager_takes():
    for job in (_job(), _job(captain_cash_returned=500.0), _job(captain_cash_collected=1809.0, amount_paid=1800.0),
                _job(completed_by_role="manager"), _job(payment_method="online", captain_cash_collected=0.0)):
        manager_take = CashMixin.booking_cash(dict(job))["held_paise"] / 100
        assert _redact_financials(dict(job), "captain")["captain_cash_held"] == manager_take


def test_held_is_collected_minus_handed_in_and_never_for_a_managers_own_job():
    assert _redact_financials(_job(captain_cash_returned=500.0), "captain")["captain_cash_held"] == 1300.0
    assert _redact_financials(_job(completed_by_role="manager"), "captain")["captain_cash_held"] == 0.0


def test_customer_and_staff_views_do_not_gain_the_field():
    assert "captain_cash_held" not in _redact_financials(_job(), "customer")
    assert "captain_cash_held" not in _redact_financials(_job(), "manager")
