"""One place to see — and clear — everything that is holding a captain back
(§7.10, founder 2026-11-27: "whenever any captain is blocked, manager or admin
both can unblock him").

Blocks, and what Unblock does for each:

  account       status "suspended"               -> reactivate (sessions restart). A
                                                    suspension made by an ADMIN (fraud,
                                                    moonlighting) can only be lifted by
                                                    an admin — the one deliberate limit.
  login         too many wrong passwords          -> clears the escalating lock
  arrival_lock  5 wrong service codes on a job    -> the same unlock as "Unlock Arrival Check"
  issue         an open issue flag on his job     -> resolves it (captain not reached /
                (delay, overrun, idle, left site,    delay risk / missed window ...). A missed
                missed start window ...)             window also lifts the start lockout
  Location never blocks a captain (§7.10), so nothing about GPS appears here.

A manager reaches his OWN center's captains, an admin any. Every unblock is
audited, the captain's app is pinged, and he gets an in-app note.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.authz import ensure_own_center
from app.core.exceptions import BadRequestException, ForbiddenException, NotFoundException
from app.core.ws_manager import ADMIN_CHANNEL, manager as ws_manager
from app.models.enums import BookingStatus, NotificationType
from app.services import auth_guard as guard

logger = logging.getLogger(__name__)

LIVE = [BookingStatus.ASSIGNED.value, BookingStatus.CAPTAIN_ON_THE_WAY.value, BookingStatus.SERVICE_STARTED.value]
ISSUE_LABELS = {
    "captain_not_started": "Captain Hasn't Headed Out",
    "captain_not_reached": "Captain Hasn't Reached",
    "captain_delay": "Captain Running Late",
    "captain_reported_risk": "Captain Reported A Delay Risk",
    "captain_missed_window": "Start Window Missed",
    "service_overrun": "Service Running Long",
    "idle_after_arrival": "Idle After Arriving",
    "left_site_during_service": "Left The Site During Service",
}


def _title(flag: str) -> str:
    return ISSUE_LABELS.get(flag) or flag.replace("_", " ").title()


class CaptainUnblockService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db

    async def _captain(self, captain_id: str, actor) -> dict:
        user = await self.db.users.find_one({"_id": ObjectId(captain_id), "role": "captain", "is_deleted": {"$ne": True}}) if ObjectId.is_valid(captain_id or "") else None
        if not user:
            raise NotFoundException("Captain not found")
        ensure_own_center(actor.role, actor.service_center_id, user.get("service_center_id"))
        return user

    async def _login_locked(self, captain_id: str) -> bool:
        now = datetime.now(timezone.utc)
        return bool(await self.db[guard.COUNTERS].find_one({"acct": guard.key_hash(captain_id), "locked_until": {"$gt": now.replace(tzinfo=None)}}) or
                    await self.db[guard.COUNTERS].find_one({"acct": guard.key_hash(captain_id), "locked_until": {"$gt": now}}))

    async def blocks(self, captain_id: str, actor) -> dict:
        captain = await self._captain(captain_id, actor)
        items: list[dict] = []
        if captain.get("status") == "suspended":
            by_admin = captain.get("suspended_by_role") == "admin"
            items.append({
                "id": "account", "kind": "account", "label": "Account Suspended",
                "detail": "Signed out everywhere and can't log in." + (" Suspended by an admin." if by_admin else ""),
                "can_unblock": not by_admin or actor.role == "admin",
                "note": None if (not by_admin or actor.role == "admin") else "Only an admin can lift this one.",
            })
        if await self._login_locked(captain_id):
            items.append({"id": "login", "kind": "login", "label": "Login Locked", "detail": "Too many wrong passwords — he is made to wait.", "can_unblock": True, "note": None})
        async for b in self.db.bookings.find(
            {"captain_id": captain_id, "is_deleted": {"$ne": True}, "status": {"$in": LIVE}},
            {"booking_number": 1, "status": 1, "arrival_code_locked": 1, "issue_flag": 1, "issue_resolved": 1},
        ).limit(100):
            bid, number = str(b["_id"]), b.get("booking_number")
            if b.get("arrival_code_locked"):
                items.append({
                    "id": f"booking:{bid}:lock", "kind": "arrival_lock", "label": "Arrival Check Locked", "booking_id": bid, "booking_number": number,
                    "detail": f"{number}: too many wrong service codes.", "can_unblock": True, "note": None,
                })
            flag = b.get("issue_flag")
            if flag and not b.get("issue_resolved") and flag != "arrival_code_locked":
                items.append({
                    "id": f"booking:{bid}:issue", "kind": "issue", "label": _title(flag), "booking_id": bid, "booking_number": number,
                    "detail": f"{number}: flagged — he can't move this job on until it is resolved.", "can_unblock": True, "note": None,
                })
        return {
            "captain_id": captain_id, "captain_name": captain.get("full_name"), "service_center_id": captain.get("service_center_id"),
            "blocks": items, "blocked": bool(items),
        }

    async def unblock(self, captain_id: str, block_ids: list[str] | None, reason: str | None, actor) -> dict:
        from app.services.audit_service import AuditService
        from app.services.booking_service import BookingService
        from app.services.user_service import UserService

        captain = await self._captain(captain_id, actor)
        current = (await self.blocks(captain_id, actor))["blocks"]
        wanted = [b for b in current if not block_ids or b["id"] in set(block_ids)]
        unknown = set(block_ids or []) - {b["id"] for b in current}
        who = actor.id
        note = (reason or "").strip() or "Unblocked by staff"
        done: list[dict] = []
        refused: list[dict] = []
        bookings = BookingService(self.db)
        for b in wanted:
            if not b["can_unblock"]:
                refused.append(b)
                continue
            kind = b["kind"]
            if kind == "account":
                if captain.get("suspended_by_role") == "admin" and actor.role != "admin":
                    refused.append(b)
                    continue
                await UserService(self.db).set_captain_status(captain, "active", actor.role)
            elif kind == "login":
                await self.db[guard.COUNTERS].update_many({"acct": guard.key_hash(captain_id)}, {"$unset": {"locked_until": ""}, "$set": {"fails": 0}})
            elif kind == "arrival_lock":
                await bookings.unlock_arrival_code(b["booking_id"], actor.id, actor.role, actor.service_center_id)
            elif kind == "issue":
                booking = await bookings.repo.find_by_id(b["booking_id"])
                if booking and booking.get("issue_flag") == "captain_missed_window":
                    await bookings.repo.collection.update_one({"_id": booking["_id"]}, {"$set": {"start_lockout_lifted": True}})
                await bookings.resolve_issue(b["booking_id"], actor.id, f"Cleared by {actor.role} — {note}", actor.role, actor.service_center_id)
            done.append({"id": b["id"], "kind": kind, "label": b["label"], "booking_number": b.get("booking_number")})
        if done:
            await AuditService(self.db).log_action(
                who, actor.role, "UNBLOCK_CAPTAIN", "users", captain_id,
                {"unblocked": [d["id"] for d in done], "labels": [d["label"] for d in done], "reason": note},
            )
            if not any(d["kind"] == "account" for d in done):
                try:
                    from app.services.notification_service import NotificationService

                    await NotificationService(self.db).notify(
                        captain_id, "You're cleared to carry on",
                        "Your manager cleared: " + ", ".join(d["label"] for d in done) + ".", NotificationType.SYSTEM, None, send_whatsapp=False, background=True,
                    )
                except Exception:  # noqa: BLE001 — the unblock already stands
                    logger.exception("Could not tell captain %s about the unblock", captain_id)
            await ws_manager.broadcast(f"user:{captain_id}", {"type": "changed", "channel": f"user:{captain_id}"})
            await ws_manager.broadcast(ADMIN_CHANNEL, {"type": "changed", "channel": ADMIN_CHANNEL})
        if unknown and not done and not refused:
            raise BadRequestException("That block is already cleared — refresh and look again.")
        if refused and not done:
            raise ForbiddenException(refused[0].get("note") or "You can't unblock this one.")
        remaining = (await self.blocks(captain_id, actor))["blocks"]
        return {
            "unblocked": done, "remaining": remaining, "captain_name": captain.get("full_name"),
            "message": (f"{len(done)} {'block' if len(done) == 1 else 'blocks'} cleared." if done else f"{captain.get('full_name') or 'This captain'} has nothing blocked."),
        }
