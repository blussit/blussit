"""Shared plumbing for the payroll services: business settings, captain
lookup with center scoping, actor snapshots, the ledger writer and the
finance / notification helpers. See PayrollService (ARCHITECTURE.md §7.13)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from app.core.authz import ensure_own_center
from app.core.exceptions import BadRequestException, NotFoundException
from app.models.enums import NotificationType
from app.repositories.payroll_repository import PayrollRepository
from app.services import payroll_terms as pt
from app.utils.timezone import from_stored, now_ist

logger = logging.getLogger(__name__)

MONTH_RE = r"^\d{4}-(0[1-9]|1[0-2])$"


def today_ist() -> str:
    return now_ist().date().isoformat()


def rupees_text(paise: int) -> str:
    """₹12,345 — whole rupees, Indian grouping, paise only when there are some."""
    paise = int(paise or 0)
    sign = "-" if paise < 0 else ""
    rupees, rest = divmod(abs(paise), 100)
    digits = str(rupees)
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        digits = ",".join(parts + [tail])
    return f"{sign}₹{digits}" + (f".{rest:02d}" if rest else "")


def iso(dt) -> str | None:
    if not dt:
        return None
    if isinstance(dt, datetime):
        return (dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt).isoformat()
    return str(dt)


def ist_day(dt) -> str | None:
    """The IST day of a stored instant (completed_at …)."""
    if not isinstance(dt, datetime):
        return None
    return from_stored(dt).date().isoformat()


def share_of_paise(base_paise: int, percent: float) -> int:
    """`percent` of `base_paise`, half-up to a whole paisa — the ONE rounding rule for the captain's
    commission and the franchise partner's share, so the same booking never differs by a paisa between
    the two (exact decimal arithmetic: the percent is read as typed, e.g. 12.35, never as a binary float)."""
    if base_paise <= 0 or percent <= 0:
        return 0
    return round_half_up(Decimal(int(base_paise)) * Decimal(str(percent)) / Decimal(100))


def round_half_up(value: Decimal) -> int:
    """A Decimal amount of paise → a whole paisa, half-up. THE rounding of every money split (commission, franchise share, tax)."""
    return int(Decimal(value).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def split_by_weight(total: int, weights: list[int], caps: list[int] | None = None) -> list[int]:
    """Split whole paise in proportion to `weights`, adding up to exactly
    `total` (largest remainder), each share ≤ its cap when given. A share that
    would pass its cap is held at the cap and the excess is handed to the
    shares that still have room (by weight, again largest remainder), so the
    typed amount is never silently lost while the caps can hold it."""
    n = len(weights)
    if n == 0:
        return []

    def spread(amount: int, wts: list[int], room: list[int] | None) -> list[int]:
        count = len(wts)
        wsum = sum(wts)
        if wsum <= 0:
            out = [amount // count] * count
            for i in range(amount - sum(out)):
                out[i] += 1
        else:
            raw = [amount * w / wsum for w in wts]
            out = [int(x) for x in raw]
            for i in sorted(range(count), key=lambda i: raw[i] - out[i], reverse=True)[: amount - sum(out)]:
                out[i] += 1
        return out

    shares = spread(total, list(weights), None)
    if not caps:
        return shares
    shares = [min(s, c) for s, c in zip(shares, caps)]
    # Hand the excess to the shares that still have room until it is placed (or there is no room left).
    for _ in range(n + 1):
        excess = total - sum(shares)
        room = [max(0, c - s) for s, c in zip(shares, caps)]
        open_idx = [i for i in range(n) if room[i] > 0]
        if excess <= 0 or not open_idx:
            break
        extra = spread(excess, [weights[i] if weights[i] > 0 else 1 for i in open_idx], None)
        for i, add in zip(open_idx, extra):
            shares[i] += min(add, room[i])
    return shares


class PayrollBase:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.repo = PayrollRepository(db)
        self.ledger = self.repo.collection
        self.users = db.users
        self.bookings = db.bookings

    # ---------- settings ----------

    async def settings(self, session=None) -> dict:
        doc = await self.db.business_settings.find_one({"_id": "singleton"}, session=session) or {}

        def num(key, default):
            value = doc.get(key)
            return value if isinstance(value, (int, float)) and not isinstance(value, bool) else default

        return {
            "max_commission_percent": float(num("max_commission_percent", pt.DEFAULT_MAX_COMMISSION_PERCENT)),
            "payroll_alert_paise": int(num("payroll_alert_paise", pt.DEFAULT_PAYROLL_ALERT_PAISE)),
            "commission_alert_percent": float(num("commission_alert_percent", pt.DEFAULT_COMMISSION_ALERT_PERCENT)),
        }

    # ---------- captains ----------

    async def captain_or_404(self, captain_id: str, actor_role: str | None, actor_center_id: str | None, session=None) -> dict:
        """The captain, with the actor's center check: a manager reaches only
        their own center's captains (403 otherwise), an admin any. A manager
        or other non-captain id is a 400 — pay terms belong to captains."""
        user = None
        if ObjectId.is_valid(captain_id or ""):
            user = await self.users.find_one({"_id": ObjectId(captain_id), "is_deleted": {"$ne": True}}, session=session)
        if not user:
            raise NotFoundException("Captain not found")
        if user.get("role") != "captain":
            raise BadRequestException("Pay is only set for captains — a manager's own pay can't be edited here.")
        if actor_role is not None:
            ensure_own_center(actor_role, actor_center_id, user.get("service_center_id"))
        return user

    async def center_of(self, center_id: str | None, session=None) -> dict | None:
        if not center_id or not ObjectId.is_valid(center_id):
            return None
        return await self.db.service_centers.find_one({"_id": ObjectId(center_id)}, session=session)

    @staticmethod
    def operation_of(center: dict | None) -> dict:
        return ((center or {}).get("operation")) or {}

    async def finance_impact_for(self, center_id: str | None, session=None) -> bool:
        """False when the center's captains are paid by a franchise partner —
        nothing from this payment reaches Blussit Finance (D12)."""
        from app.services.franchise_service import captain_pay_finance_impact

        # One rule, shared with FranchiseService: effective-dated (a future-dated
        # switch does not apply yet) and only for a franchise-type center.
        return captain_pay_finance_impact(await self.center_of(center_id, session))

    async def actor_info(self, actor) -> dict:
        """{id, name, role} of the CurrentUser acting."""
        name = None
        if actor is not None and ObjectId.is_valid(actor.id or ""):
            row = await self.users.find_one({"_id": ObjectId(actor.id)}, {"full_name": 1})
            name = (row or {}).get("full_name")
        return {"id": getattr(actor, "id", None), "name": name or "System", "role": getattr(actor, "role", None) or "system"}

    # ---------- ledger ----------

    async def post(self, doc: dict, session=None) -> dict | None:
        """Insert one ledger row. None when its key already exists (the same
        post twice lands once)."""
        row = {"is_deleted": False, "created_at": datetime.now(timezone.utc), **doc}
        row.setdefault("finance_impact", False)
        row.setdefault("entry_date", today_ist())
        row["updated_at"] = row["created_at"]
        try:
            await self.ledger.insert_one(row, session=session)
        except DuplicateKeyError:
            if session is not None:
                raise  # inside a transaction the duplicate poisons it — the caller decides
            return None
        return row

    async def by_key(self, key: str, session=None) -> dict | None:
        return await self.ledger.find_one({"key": key}, session=session)

    # ---------- notifications / audit ----------

    async def admin_ids(self) -> list[str]:
        rows = await self.users.find(
            {"role": "admin", "status": {"$nin": ["suspended", "inactive"]}, "is_deleted": {"$ne": True}}, {"_id": 1},
        ).to_list(length=20)
        return [str(r["_id"]) for r in rows]

    async def notify(self, user_id: str | None, title: str, message: str, reference_id: str | None = None, whatsapp: bool = True) -> None:
        """In-app (and, for a captain, the generic WhatsApp update) — never
        allowed to fail the money write that triggered it."""
        if not user_id:
            return
        try:
            from app.services.notification_service import NotificationService

            await NotificationService(self.db).notify(
                user_id, title, message, NotificationType.SYSTEM, reference_id, send_whatsapp=whatsapp,
            )
        except Exception:  # noqa: BLE001
            logger.exception("Could not send the payroll notice %r to %s", title, user_id)

    async def notify_admins(self, title: str, message: str, reference_id: str | None = None) -> None:
        for admin_id in await self.admin_ids():
            await self.notify(admin_id, title, message, reference_id, whatsapp=False)

    async def audit(self, actor: dict, action: str, target_id: str | None, details: dict, service_center_id: str | None, session=None) -> None:
        """Audit-log one payroll action. Without a session it never fails the action (best effort, after the
        money commit). WITH a session it is part of the money transaction: a failure aborts it, so money can
        never move without its audit row."""
        from app.services.audit_service import AuditService

        try:
            await AuditService(self.db).log_action(
                actor.get("id") or "system", actor.get("role") or "system", action, "payroll", target_id, details,
                service_center_id=service_center_id, session=session,
            )
        except Exception:  # noqa: BLE001
            if session is not None:
                raise
            logger.exception("Could not audit %s", action)
