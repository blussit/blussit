"""Changing a center's opening hours / slot length (or the platform Slot Length) WITHOUT dead-ending on live bookings.

A slot key ("09:00-12:00") is the identity of the capacity bookkeeping: bookings, seat ownership (`seat_key`), the
`slot_capacity` counters, per-date overrides/closures, slot holds and scheduled capacity changes are all filed under
it. A new slot length or new hours mint new keys, so everything filed under a key that no longer exists has to move
with the change. That used to be refused ("move, finish or cancel them first"). It is now a guided move:

  preview  (no writes)  -> the plan: every upcoming booking with old slot -> new slot, over-capacity warnings,
                           overrides / closures / holds / scheduled capacity changes that move with it, a token.
  apply    (one call)   -> writes the center (or platform setting) AND remaps everything in ONE Mongo transaction, then
                           recounts the counters, writes history + audit, tells customers / captains / managers.

THE MAPPING RULE (map_slot): a booking's old slot start decides its new slot — the new slot that CONTAINS that start;
when none does (the new hours start later / end earlier) the new slot whose start is NEAREST (ties -> the earlier
one), which snaps to the first / last slot. Visits (several cars, one trip) always move together because every car
of a visit sits in the same slot and so lands in the same new one.

What moves: bookings that are still to be done (awaiting payment, pending, assigned, rescheduled) get the new
`scheduled_slot` / `slot_start` / `slot_end` (their captain and status stay; an exact `estimated_start_at` stays when it
still fits the new slot, else it becomes the new slot's start + the car's visit offset; reminder markers are reset so
the reminders use the new time). Jobs underway or done today (on the way, started, completed) only have their SEAT
re-filed under the new key — their own record of when they happened is history and is not rewritten, and nobody is
messaged about them.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Optional

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from app.core.exceptions import BadRequestException
from app.models.enums import BookingStatus, NotificationType
from app.utils.slots import format_slot_12h
from app.utils.timezone import from_stored, now_ist, to_ist

logger = logging.getLogger(__name__)

# Still to be done: the time moves and the people concerned are told.
MOVABLE_STATUSES = (
    BookingStatus.AWAITING_PAYMENT.value, BookingStatus.PENDING.value, BookingStatus.ASSIGNED.value, BookingStatus.RESCHEDULED.value,
)
# Underway or done today: only the seat bookkeeping follows the new key.
QUIET_STATUSES = (BookingStatus.CAPTAIN_ON_THE_WAY.value, BookingStatus.SERVICE_STARTED.value, BookingStatus.COMPLETED.value)
_MAX_ROWS = 5000

CONFIRM_MESSAGE = (
    "This change moves {visits} upcoming booking{s} (the first on {first}) to the new timings. "
    "Review them and confirm the move to save the change."
)


def _minutes(hhmm: str) -> int:
    hour, minute = str(hhmm).strip().split(":")[:2]
    return int(hour) * 60 + int(minute)


def map_slot(old_key: str, new_slots: list[dict]) -> Optional[str]:
    """The new slot an old slot's bookings move to (see the module docstring)."""
    if not new_slots:
        return None
    try:
        start = _minutes(str(old_key).split("-")[0])
    except (ValueError, IndexError):
        return new_slots[0]["key"]
    for slot in new_slots:
        if _minutes(slot["start"]) <= start < _minutes(slot["end"]):
            return slot["key"]
    return min(new_slots, key=lambda s: (abs(_minutes(s["start"]) - start), _minutes(s["start"])))["key"]


def remap_distribution(distribution: dict, new_slots: list[dict]) -> dict[str, int]:
    """A capacity split over old slot keys re-filed under the new ones: a key that survives stays, the rest follow
    map_slot, and two old slots landing in one new slot add up. Every new slot is named (0 when nothing landed)."""
    keys = {s["key"] for s in new_slots}
    out = {s["key"]: 0 for s in new_slots}
    for key, value in (distribution or {}).items():
        target = key if key in keys else map_slot(key, new_slots)
        if target:
            out[target] += int(value or 0)
    return out


def _label(slot_key: Optional[str]) -> str:
    return format_slot_12h(slot_key) if slot_key else ""


class SlotChangeService:
    def __init__(self, db: AsyncIOMotorDatabase):
        from app.services.booking_service import BookingService

        self.db = db
        self.bookings = BookingService(db)

    # ------------------------------------------------------------------ plan

    async def plan_center(self, center: dict, data: Optional[dict] = None, *, new_platform_minutes: Optional[int] = None) -> Optional[dict]:
        """What changing this center's slot shape would do. None when its slot keys stay exactly as they are.
        `data`: the center's stored fields after the edit (working_hours_*, slot_duration_minutes).
        `new_platform_minutes`: the platform Slot Length after the edit (centers without a length of their own)."""
        from app.services.booking_service import center_slots

        policy = await self.bookings.policy_service.get_policy()
        new_policy = dict(policy)
        if new_platform_minutes:
            new_policy["slot_duration_minutes"] = int(new_platform_minutes)
        changed = {**center, **(data or {})}
        old_slots = center_slots(center, policy)
        new_slots = center_slots(changed, new_policy)
        old_keys, new_keys = [s["key"] for s in old_slots], [s["key"] for s in new_slots]
        if old_keys == new_keys:
            return None
        if not new_slots:
            raise BadRequestException("These opening hours leave no time slots — check the hours and the slot length.")

        center_id = str(center["_id"])
        today = now_ist().strftime("%Y-%m-%d")
        today_start = self.bookings._sweep_day(0) - timedelta(hours=6)  # tolerates legacy rows stored shifted (BOOK-01)
        rows = await self.bookings.repo.collection.find({
            "service_center_id": center_id, "is_deleted": {"$ne": True}, "scheduled_date": {"$gte": today_start},
            "status": {"$in": [*MOVABLE_STATUSES, *QUIET_STATUSES]},
        }).to_list(length=_MAX_ROWS)

        new_set = set(new_keys)
        moving: list[dict] = []
        quiet: list[dict] = []
        for row in rows:
            day = self.bookings._seat_key_of(row)["date"]
            if day < today:
                continue
            if row["status"] in MOVABLE_STATUSES:
                if row.get("scheduled_slot") not in new_set:
                    moving.append(row)
            elif row.get("holds_seat") is True and (row.get("seat_key") or {}).get("slot_key") not in new_set:
                quiet.append(row)

        visits = self._group_visits(moving, new_slots)
        names = await self._names(moving)
        now = now_ist()
        visit_view = []
        seats_in: dict[tuple, int] = {}
        for visit in visits:
            lead = visit["cars"][0]
            day = self.bookings._seat_key_of(lead)["date"]
            seats = sum(1 for c in visit["cars"] if c.get("holds_seat") is True) or (1 if any("holds_seat" not in c for c in visit["cars"]) else 0)
            seats_in[(day, visit["new_slot"])] = seats_in.get((day, visit["new_slot"]), 0) + seats
            started = False
            if day == today:
                new_start = next(s for s in new_slots if s["key"] == visit["new_slot"])["start"]
                started = _minutes(new_start) < now.hour * 60 + now.minute
            visit["date"] = day
            visit_view.append({
                "visit_id": visit["id"],
                "booking_ids": [str(c["_id"]) for c in visit["cars"]],
                "booking_numbers": [c.get("booking_number") for c in visit["cars"]],
                "customer": names["customers"].get(lead.get("customer_id"), ""),
                "vehicles": ", ".join(str(c.get("vehicle_label") or c.get("vehicle_type") or "Car") for c in visit["cars"]),
                "services": await self.bookings._visit_label(visit["cars"]),
                "date": day,
                "status": lead.get("status"),
                "old_slot": visit["old_slot"], "new_slot": visit["new_slot"],
                "old_label": _label(visit["old_slot"]), "new_label": _label(visit["new_slot"]),
                "captain": names["captains"].get(lead.get("captain_id")) if lead.get("captain_id") else None,
                "captain_id": lead.get("captain_id"),
                "already_started": started,
            })
        for car in quiet:
            key = self.bookings._seat_key_of(car)
            target = map_slot(key["slot_key"], new_slots)
            seats_in[(key["date"], target)] = seats_in.get((key["date"], target), 0) + 1

        # Same customer + same car + same day landing in one slot would be refused by the database.
        conflicts = []
        seen: dict[tuple, dict] = {}
        for visit in visits:
            for car in visit["cars"]:
                k = (car.get("customer_id"), car.get("visit_line_key"), visit.get("date"), visit["new_slot"])
                if k in seen and seen[k]["_id"] != car["_id"]:
                    conflicts.append(f"{seen[k].get('booking_number')} and {car.get('booking_number')} would land in the same slot for the same customer and car — move or cancel one first")
                seen[k] = car

        overrides, holds_released, gone_docs = await self._plan_overrides(center_id, today, new_set, new_slots)
        scheduled = await self._plan_scheduled(center_id, today, new_slots)
        over = await self._plan_over_capacity(center, changed, new_policy, new_slots, seats_in, today)

        view = {
            "changes": True,
            "center_id": center_id, "center_name": center.get("name"),
            "slots": {"old": old_keys, "new": new_keys, "old_labels": [_label(k) for k in old_keys], "new_labels": [_label(k) for k in new_keys]},
            "visits": sorted(visit_view, key=lambda v: (v["date"], v["new_slot"], v["booking_numbers"][0] or "")),
            "visits_count": len(visit_view),
            "bookings_count": sum(len(v["booking_ids"]) for v in visit_view),
            "quiet_seats": len(quiet),
            "over_capacity": over,
            "overrides": overrides,
            "holds_released": holds_released,
            "scheduled_changes": scheduled["view"],
            "conflicts": conflicts,
            "notify": {
                "customers": len({v["visit_id"] for v in visit_view}),
                "captains": len({v["captain_id"] for v in visit_view if v["captain_id"]}),
            },
        }
        view["needs_confirmation"] = bool(visit_view or quiet or overrides or holds_released or scheduled["view"] or conflicts)
        view["token"] = self._token(center_id, visits, quiet, data, new_platform_minutes)
        view["first_date"] = view["visits"][0]["date"] if view["visits"] else None
        # Everything apply() needs and a client never sees.
        view["_work"] = {
            "center": center, "changed": changed, "policy": policy, "new_policy": new_policy, "new_slots": new_slots,
            "visits": visits, "quiet": quiet, "gone_docs": gone_docs, "scheduled": scheduled["docs"], "today": today,
        }
        return view

    def _group_visits(self, moving: list[dict], new_slots: list[dict]) -> list[dict]:
        grouped: dict[str, list[dict]] = {}
        for row in moving:
            grouped.setdefault(row.get("booking_group_id") or str(row["_id"]), []).append(row)
        out = []
        for key, cars in grouped.items():
            cars.sort(key=lambda c: (int(c.get("group_offset_minutes") or 0), str(c["_id"])))
            old = cars[0].get("scheduled_slot")
            out.append({"id": key, "cars": cars, "old_slot": old, "new_slot": map_slot(old, new_slots)})
        return out

    async def _names(self, rows: list[dict]) -> dict:
        def _oids(values):
            return [ObjectId(v) for v in {str(v) for v in values if v} if ObjectId.is_valid(v)]

        out: dict[str, dict] = {"customers": {}, "captains": {}}
        for bucket, field in (("customers", "customer_id"), ("captains", "captain_id")):
            ids = _oids(r.get(field) for r in rows)
            if ids:
                async for user in self.db.users.find({"_id": {"$in": ids}}, {"full_name": 1}):
                    out[bucket][str(user["_id"])] = user.get("full_name") or ""
        return out

    async def _plan_overrides(self, center_id: str, today: str, new_set: set, new_slots: list[dict]):
        """The capacity rows filed under slot keys that no longer exist. Overrides and closures are re-filed under
        the mapped new key (merged: closed wins; a capacity override survives only when ONE old slot maps to the
        new one); plain counters are rebuilt from the seats. Returns (rows for the screen, holds released, docs)."""
        gone_docs = await self.bookings.slot_capacity_repo.collection.find(
            {"service_center_id": center_id, "date": {"$gte": today}, "slot_key": {"$nin": list(new_set)}}
        ).to_list(length=_MAX_ROWS)
        groups: dict[tuple, list[dict]] = {}
        for doc in gone_docs:
            groups.setdefault((doc["date"], map_slot(doc["slot_key"], new_slots)), []).append(doc)
        view = []
        for (day, target), docs in sorted(groups.items()):
            special = [d for d in docs if d.get("is_override") or d.get("is_closed")]
            if not special:
                continue
            closed = any(d.get("is_closed") for d in docs)
            cap_overrides = [d for d in docs if d.get("is_override")]
            kept_capacity = len(docs) == 1 and bool(cap_overrides)
            view.append({
                "date": day, "old_slots": [_label(d["slot_key"]) for d in special], "new_slot": _label(target),
                "closed": closed, "capacity": int(cap_overrides[0].get("capacity") or 0) if kept_capacity else None,
                "action": "moved" if (len(docs) == 1 or not cap_overrides) else ("merged" if closed else "dropped"),
            })
        holds = await self.db.slot_holds.count_documents(
            {"service_center_id": center_id, "date": {"$gte": today}, "slot_key": {"$nin": list(new_set)}}
        )
        return view, holds, gone_docs

    async def _plan_scheduled(self, center_id: str, today: str, new_slots: list[dict]) -> dict:
        new_keys = {s["key"] for s in new_slots}
        docs = await self.bookings.capacity_policy_service.repo.collection.find(
            {"service_center_id": center_id, "effective_date": {"$gt": today}, "is_deleted": {"$ne": True}}
        ).sort("effective_date", 1).to_list(length=50)
        stale = [d for d in docs if set((d.get("slot_distribution") or {}).keys()) - new_keys]
        return {
            "docs": stale,
            "view": [{"effective_date": d["effective_date"], "after": remap_distribution(d.get("slot_distribution") or {}, new_slots)} for d in stale],
        }

    async def _plan_over_capacity(self, center: dict, changed: dict, new_policy: dict, new_slots: list[dict], seats_in: dict, today: str) -> list[dict]:
        """Warnings, never blockers: the bookings already made stand even where the new slot is smaller. `will_have`
        counts what the new slot already holds plus what moves in."""
        if not seats_in:
            return []
        cps = self.bookings.capacity_policy_service
        center_id = str(center["_id"])
        new_keys = [s["key"] for s in new_slots]
        out = []
        for day in sorted({d for d, _ in seats_in}):
            cap_policy = await cps.get_effective_policy(center_id, day)
            latest = await cps.repo.find_latest_effective(center_id, day)
            dist = cap_policy.get("slot_distribution") or {}
            if latest and latest.get("effective_date", "") > today and set(dist) - set(new_keys):
                cap_policy = {**cap_policy, "slot_distribution": remap_distribution(dist, new_slots)}
            defaults = await self.bookings._slot_capacity_defaults(changed, day, new_keys, policy=new_policy, cap_policy=cap_policy)
            for (d, key), incoming in sorted(seats_in.items()):
                if d != day:
                    continue
                doc = await self.bookings.slot_capacity_repo.collection.find_one({"service_center_id": center_id, "date": day, "slot_key": key})
                capacity = int(doc["capacity"]) if doc and doc.get("is_override") and doc.get("capacity") is not None else defaults.get(key)
                if capacity is None:
                    continue
                have = int((doc or {}).get("booked_count") or 0) if (doc and doc.get("slot_key") in new_keys) else 0
                if have + incoming > capacity:
                    out.append({"date": day, "slot": _label(key), "capacity": capacity, "will_have": have + incoming, "over_by": have + incoming - capacity})
        return out

    @staticmethod
    def _token(center_id: str, visits: list[dict], quiet: list[dict], data: Optional[dict], platform: Optional[int]) -> str:
        parts = [center_id, json.dumps(data or {}, sort_keys=True, default=str), str(platform or "")]
        for visit in visits:
            for car in visit["cars"]:
                parts.append(f"{car['_id']}|{car.get('updated_at')}|{car.get('scheduled_slot')}")
        for car in quiet:
            parts.append(f"{car['_id']}|{(car.get('seat_key') or {}).get('slot_key')}")
        return hashlib.sha1("\n".join(sorted(parts)).encode()).hexdigest()

    @staticmethod
    def public(plan: Optional[dict]) -> dict:
        """The plan without the server-only working set."""
        if plan is None:
            return {"changes": False, "needs_confirmation": False, "visits": [], "visits_count": 0, "bookings_count": 0}
        return {k: v for k, v in plan.items() if k != "_work"}

    # ----------------------------------------------------------------- apply

    @staticmethod
    def confirm_message(plan: dict) -> str:
        n = plan["visits_count"]
        if n:
            first = datetime.strptime(plan["first_date"], "%Y-%m-%d").strftime("%d %b %Y")
            return CONFIRM_MESSAGE.format(visits=n, s="" if n == 1 else "s", first=first)
        return ("This change moves slot settings that are in use (capacity overrides, closures or scheduled capacity changes) "
                "to the new timings. Review them and confirm the move to save the change.")

    def ensure_confirmed(self, plans: list[dict], *, move_bookings: bool, token: Optional[str]) -> None:
        """The gate every save goes through: nothing live is touched without the admin's explicit go-ahead on the plan
        they saw. Conflicts are the one thing a confirmation cannot fix."""
        live = [p for p in plans if p and p.get("needs_confirmation")]
        if not live:
            return
        blocking = [c for p in live for c in p.get("conflicts") or []]
        if blocking:
            raise BadRequestException("Can't move the bookings yet: " + "; ".join(blocking) + ".")
        if not move_bookings:
            first = live[0]
            raise BadRequestException(self.confirm_message({**first, "visits_count": sum(p["visits_count"] for p in live)}))
        if token is not None and token != self.combined_token(live):
            raise BadRequestException("The bookings changed while you were reviewing — review the move again.")

    @staticmethod
    def combined_token(plans: list[dict]) -> str:
        if len(plans) == 1:
            return plans[0]["token"]
        return hashlib.sha1("|".join(sorted(p["token"] for p in plans)).encode()).hexdigest()

    async def apply(
        self, plans: list[dict], *, write: Optional[Callable[[Any], Awaitable[Any]]] = None, actor: Any = None, notify: bool = True,
    ) -> dict:
        """One transaction: `write(session)` (the center / platform-policy write) + every plan's remap. Anything that
        raced or is refused aborts it all — the center keeps its old timings and no booking has moved. After the commit:
        capacity re-split, counter recount, history, audit, notices."""
        live = [p for p in plans if p and p.get("needs_confirmation")]
        result: dict = {}

        async def _txn(session):
            written = await write(session) if write else None
            moved = []
            for plan in live:
                moved.append(await self._apply_work(plan, session))
            return written, moved

        try:
            async with await self.db.client.start_session() as session:
                written, moved = await session.with_transaction(_txn)
        except DuplicateKeyError:
            raise BadRequestException("A customer would end up with two bookings for the same car in one slot — move or cancel one of them first.")
        result["written"] = written
        result["moved_visits"] = sum(m["visits"] for m in moved)
        result["moved_bookings"] = sum(m["bookings"] for m in moved)
        result["moved"] = moved

        # --- after the commit: everything below is repairable bookkeeping, never a reason to undo the move ---------
        actor_id = getattr(actor, "id", None) or "system"
        actor_role = getattr(actor, "role", None) or "system"
        for plan, done in zip(live, moved):
            center_id = plan["center_id"]
            try:
                from app.services.capacity_policy_service import CapacityPolicyService

                await CapacityPolicyService(self.db).rekey_for_current_slots(center_id)
                await self.bookings.reconcile_slot_counters(repair=True, actor_id=actor_id, actor_role=actor_role, center_id=center_id)
            except Exception:  # noqa: BLE001
                logger.exception("Slot change: counters could not be re-split/recounted for center %s (the nightly check repairs them)", center_id)
            await self._after(plan, done, actor_id, actor_role, notify)
        return result

    async def _apply_work(self, plan: dict, session) -> dict:
        from app.services.booking_service import _resolve_slot_window

        work = plan["_work"]
        coll = self.bookings.repo.collection
        now = datetime.now(timezone.utc)
        center_id, today = plan["center_id"], work["today"]
        changed, new_policy, new_slots = work["changed"], work["new_policy"], work["new_slots"]
        done = {"visits": 0, "bookings": 0, "quiet": 0, "details": []}

        for visit in work["visits"]:
            for car in visit["cars"]:
                start, end = _resolve_slot_window(changed, car["scheduled_date"], visit["new_slot"], new_policy)
                fields: dict = {
                    "scheduled_slot": visit["new_slot"], "slot_start": start, "slot_end": end, "updated_at": now,
                    # The new time gets its own reminders.
                    "reminder_sent": False, "customer_reminder_sent_at": None, "late_start_reminder_sent_at": None,
                }
                if car.get("seat_key"):
                    fields["seat_key.slot_key"] = visit["new_slot"]
                if car.get("estimated_start_at"):
                    estimate = from_stored(car["estimated_start_at"])
                    if not (start <= estimate <= end):
                        fields["estimated_start_at"] = start + timedelta(minutes=int(car.get("group_offset_minutes") or 0))
                res = await coll.update_one(
                    {"_id": car["_id"], "scheduled_slot": visit["old_slot"], "status": {"$in": list(MOVABLE_STATUSES)},
                     "is_deleted": {"$ne": True}, "updated_at": car.get("updated_at")},
                    {"$set": fields}, session=session,
                )
                if not res.modified_count:
                    raise BadRequestException("A booking changed while the move was being made — review the move again.")
                done["bookings"] += 1
            done["visits"] += 1
        for car in work["quiet"]:
            target = map_slot((car.get("seat_key") or {}).get("slot_key"), new_slots)
            res = await coll.update_one(
                {"_id": car["_id"], "holds_seat": True, "seat_key.slot_key": car["seat_key"]["slot_key"]},
                {"$set": {"seat_key.slot_key": target, "updated_at": now}}, session=session,
            )
            done["quiet"] += int(res.modified_count)

        # Overrides / closures follow their slot; every counter row filed under a vanished key is dropped (the seats
        # are recounted from the bookings after the commit).
        caps = self.bookings.slot_capacity_repo.collection
        groups: dict[tuple, list[dict]] = {}
        for doc in work["gone_docs"]:
            groups.setdefault((doc["date"], map_slot(doc["slot_key"], new_slots)), []).append(doc)
        cap_cache: dict[str, dict] = {}
        for (day, target), docs in groups.items():
            closed = any(d.get("is_closed") for d in docs)
            overrides = [d for d in docs if d.get("is_override")]
            keep_capacity = len(docs) == 1 and bool(overrides)
            if not closed and not keep_capacity:
                continue
            if day not in cap_cache:
                cap_cache[day] = await self.bookings._slot_capacity_defaults(
                    changed, day, [s["key"] for s in new_slots], policy=new_policy,
                )
            on_insert: dict = {"booked_count": 0, "held_count": 0}
            to_set: dict = {"updated_at": now}
            if closed:
                to_set["is_closed"] = True
            else:
                on_insert["is_closed"] = False
            if keep_capacity:
                to_set["capacity"], to_set["is_override"] = int(overrides[0].get("capacity") or 0), True
            else:
                on_insert["capacity"] = int(cap_cache[day].get(target) or 0)
            await caps.update_one(
                {"service_center_id": center_id, "date": day, "slot_key": target},
                {"$set": to_set, "$setOnInsert": on_insert}, upsert=True, session=session,
            )
        gone_keys = sorted({d["slot_key"] for d in work["gone_docs"]})
        if gone_keys:
            await caps.delete_many({"service_center_id": center_id, "date": {"$gte": today}, "slot_key": {"$in": gone_keys}}, session=session)
        await self.db.slot_holds.delete_many(
            {"service_center_id": center_id, "date": {"$gte": today}, "slot_key": {"$nin": [s["key"] for s in new_slots]}}, session=session,
        )
        for doc in work["scheduled"]:
            await self.bookings.capacity_policy_service.repo.collection.update_one(
                {"_id": doc["_id"]},
                {"$set": {"slot_distribution": remap_distribution(doc.get("slot_distribution") or {}, new_slots), "updated_at": now}},
                session=session,
            )
        return done

    async def _after(self, plan: dict, done: dict, actor_id: str, actor_role: str, notify: bool) -> None:
        """History rows, audit, broadcasts and notices for what just moved. Best effort per step."""
        bs = self.bookings
        work = plan["_work"]
        center_id = plan["center_id"]
        touched_days: set[str] = set()
        for visit in work["visits"]:
            note = (
                f"Time moved from {_label(visit['old_slot'])} to {_label(visit['new_slot'])} — the center changed its slot timings"
            )
            for car in visit["cars"]:
                touched_days.add(visit["date"])
                await bs._post_commit("slot change history", car, bs._record_history(
                    str(car["_id"]), BookingStatus(car["status"]), actor_id, note,
                    changes=[{"field": "scheduled_slot", "from": visit["old_slot"], "to": visit["new_slot"]}],
                ))
        from app.services.audit_service import AuditService

        await bs._post_commit("slot change audit", {}, AuditService(self.db).log_action(
            actor_id, actor_role, "MOVE_BOOKINGS_FOR_SLOT_CHANGE", "service_centers", center_id,
            {"visits": done["visits"], "bookings": done["bookings"], "quiet_seats": done["quiet"],
             "old_slots": plan["slots"]["old"], "new_slots": plan["slots"]["new"], "notified": bool(notify)},
            service_center_id=center_id,
        ))
        for day in touched_days:
            await bs._post_commit("slot change broadcast", {}, bs._broadcast_slots_changed(center_id, day))
        for visit in work["visits"]:
            lead_id = visit["cars"][0]["_id"]
            fresh = await bs.repo.find_by_id(str(lead_id))
            if not fresh:
                continue
            await bs._post_commit("slot change booking broadcast", fresh, bs._broadcast_booking_changed(fresh))
            if notify:
                await self._tell_visit(fresh, visit)
        if done["visits"]:
            await bs._post_commit("slot change manager notice", {}, self._tell_managers(center_id, plan, done))

    async def _tell_visit(self, lead: dict, visit: dict) -> None:
        bs = self.bookings
        cars = await bs._visit_cars(lead)
        wa_services, wa_reference, wa_date, wa_slot, wa_vehicle, wa_code = await bs._wa_details(lead, cars)
        message = f"{wa_reference} now runs on {wa_date}, {wa_slot}. The center updated its slot timings."
        await bs._post_commit("slot change customer notice", lead, bs.notifications.notify(
            lead["customer_id"], "Booking Time Changed", message, NotificationType.BOOKING, str(lead["_id"]),
            wa_event="reschedule_confirmation", wa_params=[wa_services, wa_reference, wa_date, wa_slot, wa_vehicle, wa_code],
            background=True,
        ))
        if lead.get("captain_id"):
            await bs._post_commit("slot change captain notice", lead, bs.notifications.notify(
                lead["captain_id"], "Booking Time Changed", f"{wa_reference} moved to {wa_date}, {wa_slot} — the center updated its slot timings.",
                NotificationType.BOOKING, str(lead["_id"]),
                wa_event="captain_job_changed", wa_params=await bs._captain_job_params(lead, cars), background=True,
            ))

    async def _tell_managers(self, center_id: str, plan: dict, done: dict) -> None:
        bs = self.bookings
        center = await bs.center_repo.find_by_id(center_id)
        for manager_id in await bs._manager_recipients(center_id, (center or {}).get("manager_id")):
            await bs.notifications.notify(
                manager_id, "Bookings Moved To New Timings",
                f"{done['bookings']} booking{'s' if done['bookings'] != 1 else ''} moved to the new slot timings.",
                NotificationType.BOOKING, None, send_whatsapp=False, background=True,
            )
