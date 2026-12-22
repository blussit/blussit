"""
Tax-ready money (12-22, docs/MONEY_SINGLE_SOURCE.md §8): the company's tax settings, the ONE rule that splits a tax-inclusive
amount, and the immutable rate SNAPSHOT stamped on a sale. Tax AMOUNTS are never stored: they are derived at report time from
the final billed figures (so a later discount, edit or refund can never leave a stale tax copy) and the snapshot's rate.

DEFAULT (founder, 12-22): tax-READY, rate 0 until a GSTIN is saved; prices are tax-INCLUSIVE (customers see one price);
SAC 998714 for the services. The shop keeps its own per-product rate / HSN.

  tax_settings (admin-owned, `settings` key — NEVER written by boot or seed; code defaults only):
      gstin, legal_name, state_code, default_service_rate_percent, sac, price_inclusive, effective_from,
      history: [{effective_from, gstin, legal_name, state_code, default_service_rate_percent, sac}]  (append-only: the version
      replaced by each save), so "the rate in force on 2026-11-03" can always be answered, whatever is saved later.

  split_inclusive(amount_paise, rate)  -> (taxable_paise, tax_paise); taxable + tax == amount EXACTLY; taxable rounded half-up
                                          (the shared `payroll_base.round_half_up`), tax is the remainder.
  snapshot_for(settings, day)          -> {rate_percent, sac, gstin, registered, as_of} in force on an IST day.
  stamp_booking(db, booking, session)  -> sets `tax_snapshot` once, when a booking is COMPLETED (time of supply); called from the
                                          universal after-money-change hook; never overwrites; self-heals (see `effective_snapshot`).
  effective_snapshot(doc, settings, day) the snapshot a report uses: the stamp when it is for that day, else the rate in force.

PERIOD STABILITY (12-22, review fix): the stamp also freezes `billed_paise` (the taxable-relevant bill at the moment of supply:
total after discounts, WITHOUT the tip) and `billed_at`. A month's report is Σ `billed_paise` of the sales supplied in that month
PLUS the credit / debit notes issued in that month (a discount or price change after completion = the booking's ledger events after
`billed_at`, dated by the event's IST day; a refund by the day it was refunded). A month already filed therefore never changes when
something is edited later — the change lands in the month it happened. A booking stamped before this existed (no `billed_paise`)
is reported at its current bill and flagged 'Estimated'.
"""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal
from typing import Any

SETTINGS_KEY = "tax_settings"
DEFAULT_SAC = "998714"
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d]$")
_RATE_FIELDS = ("gstin", "legal_name", "state_code", "default_service_rate_percent", "sac")

DEFAULTS: dict[str, Any] = {
    "gstin": None, "legal_name": None, "state_code": None, "default_service_rate_percent": 0.0, "sac": DEFAULT_SAC,
    "price_inclusive": True, "effective_from": None, "history": [],
}


# ---------------------------------------------------------------------------------------------------------------- pure maths


def split_inclusive(amount_paise: int, rate_percent: float) -> tuple[int, int]:
    """(taxable, tax) of a tax-INCLUSIVE amount, whole paise, taxable + tax == amount exactly. Rate 0 → (amount, 0).
    taxable = amount ÷ (1 + rate/100), rounded half-up once; the tax is what is left — the way the shop invoice has always split."""
    from app.services.payroll_base import round_half_up

    amount = int(amount_paise)
    rate = Decimal(str(rate_percent or 0))
    if amount <= 0 or rate <= 0:
        return max(amount, 0), 0
    taxable = round_half_up(Decimal(amount) * Decimal(100) / (Decimal(100) + rate))
    return taxable, amount - taxable


def split_halves(tax_paise: int) -> tuple[int, int]:
    """CGST / SGST halves of an intra-state tax; an odd paisa goes to SGST so the halves always add back to the tax."""
    cgst = int(tax_paise) // 2
    return cgst, int(tax_paise) - cgst


# ---------------------------------------------------------------------------------------------------------------- settings


def normalise(row_value: dict | None) -> dict:
    """The stored value laid over the code defaults (read-only; nothing is written)."""
    value = dict(DEFAULTS)
    value["history"] = []
    for key, val in (row_value or {}).items():
        value[key] = val
    value["history"] = list(value.get("history") or [])
    return value


async def get_settings(db, session=None) -> dict:
    row = await db.settings.find_one({"key": SETTINGS_KEY, "is_deleted": {"$ne": True}}, session=session)
    return normalise((row or {}).get("value"))


def _version(value: dict) -> dict:
    return {k: value.get(k) for k in ("effective_from", *_RATE_FIELDS)}


def snapshot_for(settings: dict, day: str | None) -> dict:
    """What was in force on IST `day` ("YYYY-MM-DD"): the newest version (history + current) whose `effective_from` is on or before
    the day; a day before every version — or no GSTIN saved — is "not registered": rate 0."""
    versions = [_version(h) for h in settings.get("history") or []] + [_version(settings)]
    chosen = None
    for v in versions:
        eff = (v.get("effective_from") or "") or "0000-00-00"
        if day is None or eff <= day:
            if chosen is None or eff >= ((chosen.get("effective_from") or "") or "0000-00-00"):
                chosen = v
    gstin = (chosen or {}).get("gstin") if chosen else None
    registered = bool(gstin)
    rate = float((chosen or {}).get("default_service_rate_percent") or 0) if registered else 0.0
    return {
        "rate_percent": rate, "sac": (chosen or {}).get("sac") or DEFAULT_SAC if chosen else DEFAULT_SAC,
        "gstin": gstin if registered else None, "registered": registered, "as_of": day,
        "state_code": ((chosen or {}).get("state_code") if registered else None),
    }


async def snapshot(db, day: str | None, session=None) -> dict:
    return snapshot_for(await get_settings(db, session), day)


def validate_settings(payload: dict) -> dict:
    """Clean an admin's save: GSTIN format + state code consistency, a rate 0–28 with at most 2 decimals, SAC digits."""
    from app.core.exceptions import BadRequestException

    gstin = (payload.get("gstin") or "").strip().upper() or None
    if gstin and not GSTIN_RE.match(gstin):
        raise BadRequestException("That does not look like a valid GSTIN.")
    state = (payload.get("state_code") or "").strip() or (gstin[:2] if gstin else None)
    if gstin and state and gstin[:2] != state:
        raise BadRequestException("The state code must match the first two digits of the GSTIN.")
    try:
        rate = float(payload.get("default_service_rate_percent") or 0)
    except (TypeError, ValueError):
        raise BadRequestException("The tax rate must be a number.")
    if rate < 0 or rate > 28 or round(rate, 2) != rate:
        raise BadRequestException("The tax rate must be between 0 and 28 (up to 2 decimals).")
    if rate > 0 and not gstin:
        raise BadRequestException("Save the GSTIN before setting a tax rate above 0.")
    sac = (payload.get("sac") or DEFAULT_SAC).strip()
    if not re.fullmatch(r"\d{4,8}", sac):
        raise BadRequestException("The SAC must be 4 to 8 digits.")
    eff = (payload.get("effective_from") or "").strip() or None
    if eff and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", eff):
        raise BadRequestException("The effective date must look like 2026-12-22.")
    return {
        "gstin": gstin, "legal_name": (payload.get("legal_name") or "").strip()[:120] or None, "state_code": state,
        "default_service_rate_percent": rate, "sac": sac, "price_inclusive": True, "effective_from": eff,
    }


async def save_settings(db, payload: dict, updated_by: str | None) -> dict:
    """Validate and store. The version being replaced is appended to `history` first (append-only), so reports for older days
    keep the rate that was in force then. Written through SettingRepository (a settings_history row records who and what)."""
    from app.repositories.content_repository import SettingRepository
    from app.utils.timezone import now_ist

    clean = validate_settings(payload)
    current = await get_settings(db)
    history = list(current.get("history") or [])
    had_version = bool(current.get("gstin") or current.get("effective_from") or float(current.get("default_service_rate_percent") or 0))
    if had_version and _version(current) != _version({**current, **clean}):
        prior = _version(current)
        prior["effective_from"] = prior.get("effective_from") or "0000-00-00"
        history.append(prior)
    clean["effective_from"] = clean.get("effective_from") or (now_ist().date().isoformat() if clean.get("gstin") else None)
    value = {**clean, "history": history}
    await SettingRepository(db).upsert(SETTINGS_KEY, value, "Company tax settings (admin-owned)", updated_by=updated_by)
    return await get_settings(db)


def view(settings: dict) -> dict:
    """The admin screen's shape."""
    return {
        "gstin": settings.get("gstin"), "legal_name": settings.get("legal_name"), "state_code": settings.get("state_code"),
        "default_service_rate_percent": float(settings.get("default_service_rate_percent") or 0), "sac": settings.get("sac") or DEFAULT_SAC,
        "price_inclusive": True, "effective_from": settings.get("effective_from"), "registered": bool(settings.get("gstin")),
        "versions": len(settings.get("history") or []) + 1,
    }


# ---------------------------------------------------------------------------------------------------------------- stamps


def _ist_day(dt: datetime | None) -> str | None:
    from app.services.payroll_base import ist_day

    return ist_day(dt)


def effective_snapshot(doc: dict, settings: dict, day: str | None) -> dict:
    """The snapshot a report uses for a sale whose supply day is `day`: its stamp when the stamp is for that same day, else the
    version in force on that day (history is append-only, so the answer never changes). A stamp from a day the sale has since
    moved away from (an admin changed the completion date) is ignored — self-healing."""
    stamp = (doc or {}).get("tax_snapshot")
    if isinstance(stamp, dict) and stamp.get("rate_percent") is not None and stamp.get("as_of") == day:
        return {"rate_percent": float(stamp["rate_percent"]), "sac": stamp.get("sac") or DEFAULT_SAC, "gstin": stamp.get("gstin"),
                "registered": bool(stamp.get("gstin")), "as_of": day, "state_code": stamp.get("state_code"),
                "billed_paise": stamp.get("billed_paise"), "billed_at": stamp.get("billed_at"), "stamped": True}
    return {**snapshot_for(settings, day), "billed_paise": None, "billed_at": None, "stamped": False}


async def stamp_booking(db, booking: dict, session=None) -> bool:
    """Stamp `tax_snapshot` on a COMPLETED booking that has none (time of supply = completion day). Guarded in the write (never
    overwrites), idempotent, no extra read (the caller already holds the booking). Returns True when it wrote."""
    if not booking or booking.get("status") != "completed" or booking.get("tax_snapshot"):
        return False
    day = _ist_day(booking.get("closed_at") or booking.get("completed_at") or booking.get("created_at"))
    if not day:
        return False
    stamp = await snapshot(db, day, session)
    # The bill at the moment of supply, frozen: total after every discount, without the tip (outside the taxable value).
    from datetime import timezone

    from app.services import booking_money as bm

    tip = bm.r2(booking.get("tip_amount"))
    stamp["billed_paise"] = max(0, bm.paise(bm.total_of(booking) - tip))
    stamp["billed_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
    res = await db.bookings.update_one({"_id": booking["_id"], "tax_snapshot": None}, {"$set": {"tax_snapshot": stamp}}, session=session)
    return bool(res.modified_count)


async def stamp_order(db, collection: str, filter_: dict, day: str | None, session=None, billed_paise: int | None = None) -> bool:
    """Stamp a plan / society sale (`payment_orders`, `society_payments`) with the snapshot of its PAID day, once. `billed_paise`
    (the amount billed, tax included) is frozen with it when the caller knows it."""
    stamp = await snapshot(db, day, session)
    if billed_paise is not None:
        stamp["billed_paise"] = max(0, int(billed_paise))
    res = await db[collection].update_one({**filter_, "tax_snapshot": None}, {"$set": {"tax_snapshot": stamp}}, session=session)
    return bool(res.modified_count)
