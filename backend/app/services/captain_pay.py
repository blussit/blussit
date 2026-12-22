"""CaptainPay — what a captain earns for the washes a customer did NOT pay for in cash: plan washes, society washes and combos.

docs/MONEY_SINGLE_SOURCE.md §8 / docs/audits/2026-12-22-money-audit-modules.md (findings 1, 2, 8).

Before this module a plan wash billed ₹0 and its captain pay was invisible until a payout: a commission captain's wash showed
"Commission Not Set" until a manager typed an amount; a legacy wallet captain got the flat service fee at completion (so the
booking's platform earning went negative with nothing in Finance naming the cost); a society wash paid nobody in any ledger; and
a combo paid ONE flat fee (the first service's). Now:

  * the admin owns the rates (`settings` key `captain_pay_rates`, edited in Admin → Pricing → Captain Pay Rates, never written by
    boot or seed — code only reads it; no rate = nothing changes from today);
  * a plan wash accrues its pay the SAME day the booking completes: a commission captain through the existing commission sync
    (`PayrollCommissionService._sync_in` asks `plan_wash_default_paise`; a manager's typed amount still wins), a legacy wallet
    captain through the booking's `captain_earning` (priced at creation by `fee_service_doc`, credited by the existing wallet
    settlement), a salary captain ₹0 (his salary already pays him);
  * a society wash accrues per wash when the captain marks the car washed (`on_wash_marked`), reversed when it is un-marked
    (`on_wash_unmarked`) — a payroll `bonus` row (`adjustment_kind: society_wash`) or a keyed captain-wallet credit;
  * a combo pays its own `captain_fee`, else the sum of its services' fees capped at the combo price.

Every posting goes through the EXISTING posting functions (one path), is keyed (a replay is a no-op), is center-attributed and
dated by the day of the wash; payroll that was already paid is never rewritten (the commission sync's freeze turns a later change
into a Payroll Difference). One keyed `captain_pay` entity event per accrual is the history (written only when Money History is on).
Finance reads it all through `finance_picture.plan_wash_cost` / `captain_pay` — no screen has its own formula.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId

from app.core.exceptions import BadRequestException
from app.services.city_pricing import city_key
from app.services.payroll_base import ist_day

logger = logging.getLogger(__name__)

RATES_KEY = "captain_pay_rates"
MAX_RATE_PAISE = 500_000  # ₹5,000 — a sane ceiling for one wash; the admin can never type a typo into the millions
MAX_PLAN_WASH_PAY_RUPEES = 5_000


# --------------------------------------------------------------------------------------------- rates (admin-owned data)


def _empty_rates() -> dict:
    return {"services": {}, "society_per_wash_paise": None}


async def get_rates(db, session=None) -> dict:
    """The admin's captain-pay rates, or an empty set (no rates = no change from today). Read-only: nothing here ever writes."""
    row = await db.settings.find_one({"key": RATES_KEY, "is_deleted": {"$ne": True}}, session=session)
    value = dict((row or {}).get("value") or {})
    out = _empty_rates()
    out["services"] = {str(k): dict(v or {}) for k, v in (value.get("services") or {}).items()}
    out["society_per_wash_paise"] = value.get("society_per_wash_paise")
    out["updated_at"] = (row or {}).get("updated_at")
    out["updated_by"] = (row or {}).get("updated_by")
    return out


def _whole_rupees_to_paise(value: Any, what: str) -> int | None:
    if value is None or value == "":
        return None
    try:
        rupees = float(value)
    except (TypeError, ValueError):
        raise BadRequestException(f"{what} must be a number of rupees.")
    if rupees < 0 or rupees != int(rupees):
        raise BadRequestException(f"{what} must be a whole number of rupees, zero or more.")
    paise = int(rupees) * 100
    if paise > MAX_RATE_PAISE:
        raise BadRequestException(f"{what} can't be more than ₹{MAX_RATE_PAISE // 100:,}.")
    return paise


async def set_rates(db, payload: dict, updated_by: str | None) -> dict:
    """Validate and store the admin's rates. `payload` = {"services": {service_id: {"default_rupees": n|None, "by_city": {city: n}}},
    "society_per_wash_rupees": n|None}. Whole rupees, ≥ 0, ≤ ₹5,000; unknown service ids are refused. Writes the settings row AND a
    `settings_history` row (before/after, who) through the existing SettingRepository — the caller adds the audit entry."""
    from app.repositories.content_repository import SettingRepository

    services_in = payload.get("services") or {}
    clean: dict[str, dict] = {}
    for sid, row in services_in.items():
        if not ObjectId.is_valid(str(sid)) or not await db.services.find_one({"_id": ObjectId(str(sid))}, {"_id": 1}):
            raise BadRequestException("One of those services does not exist.")
        default = _whole_rupees_to_paise((row or {}).get("default_rupees"), "The default pay")
        by_city: dict[str, int] = {}
        for city, rupees in ((row or {}).get("by_city") or {}).items():
            key = city_key(city)
            paise = _whole_rupees_to_paise(rupees, f"The pay for {city}")
            if key and paise is not None:
                by_city[key] = paise
        if default is not None or by_city:
            clean[str(sid)] = {"default_paise": default, "by_city": by_city}
    value = {"services": clean, "society_per_wash_paise": _whole_rupees_to_paise(payload.get("society_per_wash_rupees"), "The society wash pay")}
    await SettingRepository(db).upsert(RATES_KEY, value, "Captain pay for plan washes, society washes (admin-owned)", updated_by=updated_by)
    return await get_rates(db)


def view_rates(rates: dict) -> dict:
    """The admin screen's shape — rupees."""
    return {
        "services": {
            sid: {"default_rupees": (r.get("default_paise") // 100) if r.get("default_paise") is not None else None,
                  "by_city": {c: p // 100 for c, p in (r.get("by_city") or {}).items()}}
            for sid, r in (rates.get("services") or {}).items()
        },
        "society_per_wash_rupees": (rates["society_per_wash_paise"] // 100) if rates.get("society_per_wash_paise") is not None else None,
        "updated_at": rates.get("updated_at").isoformat() if hasattr(rates.get("updated_at"), "isoformat") else None,
    }


def service_rate_paise(rates: dict, service_id: str, city: str | None) -> int | None:
    """One service's pay for a plan wash: the city's own rate, else the default, else None (not set)."""
    row = (rates.get("services") or {}).get(str(service_id))
    if not row:
        return None
    by_city = row.get("by_city") or {}
    key = city_key(city)
    if key and key in by_city:
        return int(by_city[key])
    return int(row["default_paise"]) if row.get("default_paise") is not None else None


# -------------------------------------------------------------------------------------------------------- plan washes


def _covered(booking: dict) -> tuple[list[str], dict]:
    consumption = booking.get("subscription_consumption") or {}
    ids = [str(x) for x in (consumption.get("covered_service_ids") or [])]
    quantities = booking.get("service_quantities") or {}
    return ids, quantities


def booking_city(booking: dict) -> str | None:
    return booking.get("service_city") or booking.get("display_city")


def plan_wash_default_paise(rates: dict, booking: dict) -> int | None:
    """What the rates say a plan-covered booking's captain earns, in paise: Σ over the services the plan covered of
    rate × quantity. None when there is nothing to say (not a plan wash, or no rate for any covered service) — the manager then
    sets it by hand, exactly as before."""
    if not booking.get("subscription_id"):
        return None
    ids, quantities = _covered(booking)
    total, found = 0, False
    for sid in ids:
        paise = service_rate_paise(rates, sid, booking_city(booking))
        if paise is None:
            continue
        found = True
        total += paise * max(1, int(quantities.get(sid) or 1))
    return total if found else None


async def default_plan_wash_paise(db, booking: dict, session=None) -> int | None:
    """`plan_wash_default_paise` with the rates read from the database (one indexed settings read)."""
    if not booking.get("subscription_id"):
        return None
    return plan_wash_default_paise(await get_rates(db, session), booking)


def validate_plan_wash_pay(amount_rupees: float, plan_value_rupees: float) -> int:
    """A manager's / admin's typed pay for a plan wash: whole rupees, ≥ 0 and never above the wash's plan value (or the ₹5,000 ceiling).
    Returns paise."""
    if amount_rupees is None or amount_rupees < 0 or amount_rupees != int(amount_rupees):
        raise BadRequestException("The pay for a plan wash must be a whole number of rupees, zero or more.")
    cap = min(MAX_PLAN_WASH_PAY_RUPEES, max(0, int(plan_value_rupees)))
    if amount_rupees > cap:
        raise BadRequestException(f"The pay for this plan wash can't be more than ₹{cap:,} (the wash's value).")
    return int(amount_rupees) * 100


# ------------------------------------------------------------------------------------------ the fee a captain is priced at


async def fee_service_doc(
    db, *, services: list[dict], quantities: dict | None = None, combo: dict | None = None, price: float = 0.0,
    consumption: dict | None = None, city: str | None = None, default_fee: float | None = None,
) -> dict | None:
    """The `captain_fee` the booking's pricing split should use, as a service-like doc — or None = keep today's behaviour
    (services[0]'s own fee). Used at creation (booking_service) and on an admin edit; never changes a normal single-service job.

    * a PLAN wash with a configured rate: Σ rate × quantity over the covered services (a covered service with no rate keeps its own
      fee), plus the normal fee of anything else on the booking — this is what a legacy wallet captain is credited at completion;
    * a COMBO: its own `captain_fee`, else the sum of its services' fees (their `captain_fee`, else the admin default), capped at the
      combo's price — instead of the first service's fee alone."""
    quantities = quantities or {}

    async def _default() -> float:
        if default_fee is not None:
            return float(default_fee)
        from app.services.pricing_service import PricingService

        return float((await PricingService(db).get_pricing_config()).get("default_captain_service_fee") or 0)

    def _fee(service: dict, default: float) -> float:
        fee = service.get("captain_fee")
        return float(default if fee is None else fee)

    covered = [str(x) for x in ((consumption or {}).get("covered_service_ids") or [])]
    if covered:
        rates = await get_rates(db)
        if any(service_rate_paise(rates, sid, city) is not None for sid in covered):
            default = await _default()
            total = 0.0
            for s in services:
                sid = str(s.get("_id"))
                qty = max(1, int(quantities.get(sid) or 1))
                rate = service_rate_paise(rates, sid, city) if sid in covered else None
                total += (rate / 100.0 if rate is not None else _fee(s, default)) * (qty if rate is not None else 1)
            return {"captain_fee": round(total, 2)}
        return None
    if combo and len(services) > 1:
        explicit = combo.get("captain_fee")
        if explicit is not None:
            fee = float(explicit)
        else:
            default = await _default()
            fee = sum(_fee(s, default) for s in services)
        cap = float(price or combo.get("discounted_price") or combo.get("price") or 0)
        return {"captain_fee": round(min(fee, cap) if cap > 0 else fee, 2)}
    return None


# ------------------------------------------------------------------------------------------------------ society washes


def _ref(wash: dict) -> str:
    return f"{wash['society_id']}:{wash['date']}:{wash['vehicle_id']}"


async def _society_pay_mode(db, captain: dict | None) -> str:
    from app.services import payroll_terms as pt

    basis = pt.basis_of(captain) if captain else "legacy"
    return {"commission": "payroll", "salary": "none"}.get(basis, "wallet")


async def _net_of(db, ref: str, mode: str, session) -> tuple[int, int]:
    """(net paise already accrued for this wash, number of accrual rows) — decides mark / unmark / re-mark."""
    if mode == "payroll":
        rows = await db.payroll_ledger.find({"wash_ref": ref, "adjustment_kind": "society_wash"}, {"amount_paise": 1}, session=session).to_list(length=50)
        return sum(int(r["amount_paise"]) for r in rows), sum(1 for r in rows if int(r["amount_paise"]) > 0)
    rows = await db.wallet_transactions.find({"key": {"$regex": f"^cp:soc:{ref}:"}}, {"amount": 1, "type": 1}, session=session).to_list(length=50)
    net = sum(round((r["amount"] if r["type"] == "credit" else -r["amount"]) * 100) for r in rows)
    return int(net), sum(1 for r in rows if r["type"] == "credit")


async def on_wash_marked(db, session, wash: dict) -> dict | None:
    """A captain marked a society car washed. `wash` = the dict `SocietyMoney.mark_washed` builds: {society_id, vehicle_id, captain_id,
    date (YYYY-MM-DD), center_id (or service_center_id), visit_id, …}. Accrues the admin's per-wash pay: commission captain → payroll `bonus` row; legacy wallet captain → keyed
    wallet credit; salary captain → ₹0. Called by SocietyMoney in the wash's own transaction. Replay / already accrued = no-op."""
    rates = await get_rates(db, session)
    paise = rates.get("society_per_wash_paise")
    if not paise:
        return None
    captain_id = str(wash["captain_id"])
    captain = await db.users.find_one({"_id": ObjectId(captain_id), "role": "captain"}, {"pay": 1, "service_center_id": 1, "full_name": 1}, session=session) if ObjectId.is_valid(captain_id) else None
    mode = await _society_pay_mode(db, captain)
    if mode == "none":
        return None
    ref = _ref(wash)
    net, accruals = await _net_of(db, ref, mode, session)
    if net > 0:
        return None  # already accrued and not reversed
    key = f"cp:soc:{ref}:a{accruals + 1}"
    center = wash.get("center_id") or wash.get("service_center_id") or (captain or {}).get("service_center_id")
    label = f"Society wash — {wash.get('society_name') or 'society'}, {wash['date']}"
    if mode == "payroll":
        from app.services.payroll_service import PayrollService

        await PayrollService(db).post({
            "captain_id": captain_id, "service_center_id": center, "kind": "bonus", "amount_paise": int(paise), "adjustment_kind": "society_wash",
            "wash_ref": ref, "rule": "society_wash", "event_day": wash["date"], "corr": f"soc:{ref}", "note": label, "key": key,
            "actor_id": None, "actor_name": "System", "actor_role": "system",
        }, session=session)
    else:
        from app.services.wallet_service import WalletService

        await WalletService(db).post_delta(captain_id, paise / 100.0, None, label, session=session, key=key)
        # the wash's own day, like the payroll rows' `event_day`, so every report reads one day basis
        await db.wallet_transactions.update_one({"key": key}, {"$set": {"event_day": wash["date"]}}, session=session)
    await _event(db, session, ref, "accrual", int(paise), key, center, captain_id, {"kind": "society_wash", "mode": mode, "date": wash["date"]})
    return {"ref": ref, "paise": int(paise), "mode": mode}


async def on_wash_unmarked(db, session, wash: dict) -> dict | None:
    """The car was un-marked: reverse what accrued (once)."""
    captain_id = str(wash["captain_id"])
    captain = await db.users.find_one({"_id": ObjectId(captain_id), "role": "captain"}, {"pay": 1, "service_center_id": 1}, session=session) if ObjectId.is_valid(captain_id) else None
    mode = await _society_pay_mode(db, captain)
    if mode == "none":
        return None
    ref = _ref(wash)
    net, accruals = await _net_of(db, ref, mode, session)
    if net <= 0:
        return None
    key = f"cp:soc:{ref}:r{accruals}"
    center = wash.get("center_id") or wash.get("service_center_id") or (captain or {}).get("service_center_id")
    note = f"Society wash reversed — {wash.get('society_name') or 'society'}, {wash['date']}"
    if mode == "payroll":
        from app.services.payroll_service import PayrollService

        await PayrollService(db).post({
            "captain_id": captain_id, "service_center_id": center, "kind": "deduction", "amount_paise": -int(net), "adjustment_kind": "society_wash",
            "wash_ref": ref, "rule": "reversal", "event_day": wash["date"], "corr": f"soc:{ref}", "note": note, "key": key,
            "actor_id": None, "actor_name": "System", "actor_role": "system",
        }, session=session)
    else:
        from app.services.wallet_service import WalletService

        await WalletService(db).post_delta(captain_id, -net / 100.0, None, note, session=session, key=key)
        await db.wallet_transactions.update_one({"key": key}, {"$set": {"event_day": wash["date"]}}, session=session)
    await _event(db, session, ref, "reversal", -int(net), key, center, captain_id, {"kind": "society_wash", "mode": mode, "date": wash["date"]})
    return {"ref": ref, "paise": -int(net), "mode": mode}


# ---------------------------------------------------------------------------------------------------- history (entity events)


async def _event(db, session, ref: str, kind: str, amount_paise: int, key: str, center_id, captain_id, detail: dict) -> None:
    """ONE keyed `captain_pay` entity event per posting — history for the accountant; the figures are read from the ledgers."""
    try:
        from app.services import money_events

        await money_events.record_entity_event(
            db, session, "captain_pay", ref, kind, amount_paise, key=f"ev:{key}", center_id=center_id, captain_id=captain_id, detail=detail,
        )
    except Exception:  # noqa: BLE001
        if session is not None:
            # Inside a Mongo transaction a failed insert has ALREADY aborted it: carrying on would hide the cause behind a
            # confusing commit error and let later writes look successful. Let it propagate so the whole posting rolls back.
            raise
        logger.exception("Could not record the captain_pay event %s", key)  # outside a transaction history never fails the money write


async def note_plan_wash_rows(db, session, booking: dict, rows: list[dict]) -> None:
    """Called by the commission sync after it posts rows for a plan wash: one `captain_pay` event per row."""
    for row in rows:
        if row and row.get("rule") == "plan_wash":
            await _event(db, session, str(booking["_id"]), "accrual", int(row["amount_paise"]), f"cp:plan:{row['key']}", row.get("service_center_id"),
                         row.get("captain_id"), {"kind": "plan_wash", "booking_number": booking.get("booking_number"), "event_day": ist_day(booking.get("completed_at"))})


class CaptainPay:
    """The one intent API. Thin: each kind delegates to the posting path that already owned it, so there is exactly one way each
    amount reaches a ledger."""

    def __init__(self, db):
        self.db = db

    async def accrue(self, kind: str, subject: dict, session=None) -> dict | None:
        """kind 'plan_wash' → `subject` is the completed plan-covered booking: re-run the commission sync for it (it asks the rates);
        'society_wash' → `subject` is the wash dict of `on_wash_marked`."""
        if kind == "society_wash":
            return await on_wash_marked(self.db, session, subject)
        if kind == "plan_wash":
            from app.services.payroll_service import PayrollService

            return await PayrollService(self.db).sync_commission(str(subject["_id"]), session=session)
        raise ValueError(f"unknown captain pay kind {kind!r}")

    async def reverse(self, kind: str, subject: dict, session=None) -> dict | None:
        if kind == "society_wash":
            return await on_wash_unmarked(self.db, session, subject)
        raise ValueError(f"unknown captain pay kind {kind!r}")

    @staticmethod
    def now() -> datetime:
        return datetime.now(timezone.utc)
