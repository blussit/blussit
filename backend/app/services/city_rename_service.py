"""Renaming a service center's city must never move its prices (founder incident 2026-12-20).

A center's `location.city` is the NAME its price lists are filed under (`city_pricing.<city_key>` on services and
combo offers, `plan_discount_tiers_by_city`, `service_city` on bookings and plans). Customers never see that name once a
center lists covered cities, so renaming it looks cosmetic — but it used to switch the center onto whatever list
happened to exist under the new name (or none = primary prices), orphaning the list it had actually been using.

So a change of the city key now carries everything keyed by the old name to the new one, in the same save:

  * services + combo offers: the center's own list is copied to the new name (it WINS over a list already there; the
    displaced list is kept under `city_pricing_backup.<new>` — never destroyed). A stale list under the new name for an
    item the center had no list for is backed up and cleared too, so the center sells at exactly the prices it sold at
    before the rename.
  * the city's own discount tiers (`plan_discount_tiers_by_city`), the same way.
  * after the save commits: the center's bookings, and plans (`user_subscriptions`, `custom_plans`) bought for the old
    name, are re-labelled so redemption and receipts keep working; then the old lists are removed (a "move") — unless
    another center still files under the old name ("copy": theirs stay) or another center already uses the NEW name
    ("join": the center simply starts using that shared list and nothing of its own is moved).
  * `location.previous_cities` remembers the old spelling so a saved city / old link still resolves to the center.

Order is crash-safe: the lists are copied and the center written in ONE transaction; the re-labelling and the removal
of the old lists come after and are idempotent (a crash leaves both names filed = harmless, shown as an "unused list").
A spelling-only change (case, spaces) moves nothing.
"""
import logging
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.cache_namespaces import bump_centers
from app.core.exceptions import BadRequestException
from app.services.city_pricing import BACKUP_KEEP, center_city, city_key

logger = logging.getLogger(__name__)

BACKUP = "city_pricing_backup"
TIERS_BACKUP = "plan_discount_tiers_by_city_backup"
SHEET_COLLECTIONS = (("services", "services"), ("combo_offers", "combos"))
PLAN_COLLECTIONS = ("user_subscriptions", "custom_plans")
_OPEN = ("awaiting_payment", "pending", "assigned", "captain_on_the_way", "service_started", "rescheduled")
_SAMPLE = 8


def _field(key: str) -> str:
    """The key as a Mongo field name (city_key already drops dots; `$` is never allowed in one)."""
    return key.replace("$", "")


def _spelling(name: Any) -> str:
    return " ".join(str(name or "").split())


class CityRenameService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db

    # -- what a rename would do (no writes) -----------------------------------------------------------------------

    async def _other_centers(self, center: dict) -> list[dict]:
        return await self.db.service_centers.find(
            {"_id": {"$ne": center["_id"]}, "is_deleted": {"$ne": True}}, {"location.city": 1, "name": 1},
        ).to_list(1000)

    async def _spellings(self, collection: str, key: str, extra: dict | None = None) -> list[str]:
        """Every spelling of `service_city` in this collection whose city key is `key` (spellings differ by case)."""
        found = await self.db[collection].distinct("service_city", {"service_city": {"$type": "string"}, **(extra or {})})
        return [s for s in found if city_key(s) == key]

    async def plan(self, center: dict, new_city: Any) -> dict:
        """The rename plan for this center. `changes` False = nothing is filed differently (same city, or only the
        spelling changed)."""
        old, new = _spelling(center_city(center)), _spelling(new_city)
        old_key, new_key = city_key(old), city_key(new)
        if not new_key:
            raise BadRequestException("Give the city a name.")
        empty = {
            "changes": False, "mode": None, "old_city": old, "new_city": new, "old_key": old_key, "new_key": new_key,
            "services_moved": 0, "combos_moved": 0, "conflicts": 0, "conflict_names": [], "tiers": "none",
            "plans_relabelled": 0, "bookings_relabelled": 0, "target_in_use": False, "other_centers_on_old_name": 0,
        }
        if not old_key or old_key == new_key:
            return empty
        others = await self._other_centers(center)
        on_old = sum(1 for c in others if city_key(center_city(c)) == old_key)
        on_new = sum(1 for c in others if city_key(center_city(c)) == new_key)
        mode = "join" if on_new else ("copy" if on_old else "move")
        plan = {**empty, "changes": True, "mode": mode, "target_in_use": bool(on_new), "other_centers_on_old_name": on_old}
        of, nf = _field(old_key), _field(new_key)
        if mode != "join":
            names: list[str] = []
            for collection, label in SHEET_COLLECTIONS:
                live = {"is_deleted": {"$ne": True}}
                plan[f"{label}_moved"] = await self.db[collection].count_documents({**live, f"city_pricing.{of}": {"$exists": True}})
                clash = {**live, "$or": [
                    {f"city_pricing.{of}": {"$exists": True}, f"city_pricing.{nf}": {"$exists": True}},
                    {f"city_pricing.{of}": {"$exists": False}, f"city_pricing.{nf}": {"$exists": True}},
                ]}
                plan["conflicts"] += await self.db[collection].count_documents(clash)
                if len(names) < _SAMPLE:
                    names += [d.get("name") async for d in self.db[collection].find(clash, {"name": 1}).limit(_SAMPLE)]
            plan["conflict_names"] = [n for n in names if n][:_SAMPLE]
            tiers = await self._tiers()
            plan["tiers"] = "moves" if of in tiers else ("cleared" if nf in tiers else "none")
        # Plans bought for the old name and the bookings that carry it.
        cid = str(center["_id"])
        plan_scope = {} if mode == "move" else {"service_center_id": cid}
        for collection in PLAN_COLLECTIONS:
            spellings = await self._spellings(collection, old_key)
            if spellings:
                plan["plans_relabelled"] += await self.db[collection].count_documents({"service_city": {"$in": spellings}, **plan_scope})
        spellings = await self._spellings("bookings", old_key, {"service_center_id": cid})
        if spellings:
            open_only = {"status": {"$in": list(_OPEN)}} if mode == "join" else {}
            plan["bookings_relabelled"] = await self.db.bookings.count_documents({"service_center_id": cid, "service_city": {"$in": spellings}, **open_only})
        return plan

    async def _tiers(self) -> dict:
        from app.services.plan_builder_settings import SETTING_KEY

        value = (await self.db["settings"].find_one({"key": SETTING_KEY}, {"value": 1}) or {}).get("value") or {}
        return {k: v for k, v in (value.get("plan_discount_tiers_by_city") or {}).items() if isinstance(v, list)}

    # -- the save ------------------------------------------------------------------------------------------------

    async def copy_phase(self, center: dict, plan: dict, session) -> None:
        """Inside the center's own write transaction: file the center's lists under the new name and remember the old
        spelling. Additive and idempotent — nothing is deleted here."""
        if not plan.get("changes"):
            return
        await self.db.service_centers.update_one(
            {"_id": center["_id"]}, {"$addToSet": {"location.previous_cities": plan["old_city"]}}, session=session,
        )
        if plan["mode"] == "join":
            return
        of, nf = _field(plan["old_key"]), _field(plan["new_key"])
        now = datetime.now(timezone.utc)
        for collection, _label in SHEET_COLLECTIONS:
            cursor = self.db[collection].find({"$or": [{f"city_pricing.{of}": {"$exists": True}}, {f"city_pricing.{nf}": {"$exists": True}}]}, {"city_pricing": 1}, session=session)
            async for item in cursor:
                sheets = item.get("city_pricing") or {}
                own, existing = sheets.get(of), sheets.get(nf)
                if own is None:
                    # The center had no list for this item (it sold at the primary offer). A stale list under the new
                    # name would silently start applying: keep it in the backup and clear it.
                    if existing is None:
                        continue
                    update = {"$unset": {f"city_pricing.{nf}": ""}, "$set": {"updated_at": now},
                              "$push": {f"{BACKUP}.{nf}": {"$each": [{"at": now, "replaced_by_rename_of": plan["old_city"], "sheet": existing}], "$slice": -BACKUP_KEEP}}}
                elif existing == own:
                    continue
                else:
                    update = {"$set": {f"city_pricing.{nf}": own, "updated_at": now}}
                    if existing is not None:
                        update["$push"] = {f"{BACKUP}.{nf}": {"$each": [{"at": now, "replaced_by_rename_of": plan["old_city"], "sheet": existing}], "$slice": -BACKUP_KEEP}}
                await self.db[collection].update_one({"_id": item["_id"]}, update, session=session)
        await self._tiers_phase(of, nf, plan, now, session)

    async def _tiers_phase(self, of: str, nf: str, plan: dict, now: datetime, session) -> None:
        from app.services.plan_builder_settings import SETTING_KEY, reset_cache

        doc = await self.db["settings"].find_one({"key": SETTING_KEY}, {"value": 1}, session=session)
        by_city = {k: v for k, v in ((doc or {}).get("value") or {}).get("plan_discount_tiers_by_city", {}).items() if isinstance(v, list)}
        own, existing = by_city.get(of), by_city.get(nf)
        if own is None and existing is None:
            return
        if own is not None and existing == own:
            return
        update: dict = {"$set": {}}
        if own is not None:
            update["$set"][f"value.plan_discount_tiers_by_city.{nf}"] = own
        else:
            update["$unset"] = {f"value.plan_discount_tiers_by_city.{nf}": ""}
        if existing is not None:
            update["$push"] = {f"value.{TIERS_BACKUP}.{nf}": {"$each": [{"at": now, "replaced_by_rename_of": plan["old_city"], "tiers": existing}], "$slice": -BACKUP_KEEP}}
        if not update["$set"]:
            update.pop("$set")
        await self.db["settings"].update_one({"key": SETTING_KEY}, update, session=session)
        reset_cache()

    async def finish(self, center: dict, plan: dict, new_city: str) -> dict:
        """After the save committed: re-label the bookings and plans that carry the old name, then (a "move") remove the
        old lists. Idempotent; a failure leaves both names filed, which is harmless — it is logged and reported."""
        done = {"plans_relabelled": 0, "bookings_relabelled": 0, "lists_removed": False}
        if not plan.get("changes"):
            return done
        old_key, mode, cid, new = plan["old_key"], plan["mode"], str(center["_id"]), _spelling(new_city)
        try:
            for collection in PLAN_COLLECTIONS:
                spellings = await self._spellings(collection, old_key)
                if spellings:
                    scope = {} if mode == "move" else {"service_center_id": cid}
                    res = await self.db[collection].update_many({"service_city": {"$in": spellings}, **scope}, {"$set": {"service_city": new}})
                    done["plans_relabelled"] += res.modified_count
            spellings = await self._spellings("bookings", old_key, {"service_center_id": cid})
            if spellings:
                open_only = {"status": {"$in": list(_OPEN)}} if mode == "join" else {}
                res = await self.db.bookings.update_many(
                    {"service_center_id": cid, "service_city": {"$in": spellings}, **open_only}, {"$set": {"service_city": new}},
                )
                done["bookings_relabelled"] = res.modified_count
            if mode == "move":
                await self._remove_old_lists(old_key)
                done["lists_removed"] = True
        except Exception:  # noqa: BLE001 — the rename itself is committed; the leftovers are only tidying
            logger.exception("City rename %r -> %r: re-labelling did not finish (both names stay filed — harmless)", plan["old_city"], new)
        finally:
            # The center's lists (copy_phase, mid-transaction) and the raw writes above are both
            # already durable by now (committed, or logged-and-swallowed) — bump once here, on
            # every path, so a half-done rename never leaves a stale cached price list.
            await bump_centers()
        return done

    async def _remove_old_lists(self, old_key: str) -> None:
        from app.services.plan_builder_settings import SETTING_KEY, reset_cache

        of = _field(old_key)
        for collection, _label in SHEET_COLLECTIONS:
            await self.db[collection].update_many({f"city_pricing.{of}": {"$exists": True}}, {"$unset": {f"city_pricing.{of}": ""}})
        await self.db["settings"].update_one({"key": SETTING_KEY}, {"$unset": {f"value.plan_discount_tiers_by_city.{of}": ""}})
        reset_cache()


async def unused_lists(db: AsyncIOMotorDatabase) -> list[dict]:
    """City price lists on services / combos that no working-or-paused center files under any more (a renamed or
    removed city): [{key, city, services, total}] — `services` counts the items that list still sells, `city` is the
    spelling a center remembers for it (else the key, title-cased). Recovery: copy one onto a center's city."""
    centers = await db.service_centers.find({"is_deleted": {"$ne": True}}, {"location": 1}).to_list(1000)
    in_use = {city_key(center_city(c)) for c in centers}
    spelt: dict[str, str] = {}
    for c in centers:
        for name in (c.get("location") or {}).get("previous_cities") or []:
            spelt.setdefault(city_key(name), _spelling(name))
    found: dict[str, dict] = {}
    for collection, _label in SHEET_COLLECTIONS:
        async for item in db[collection].find({"is_deleted": {"$ne": True}, "city_pricing": {"$exists": True, "$nin": [None, {}]}}, {"city_pricing": 1}):
            for key, sheet in (item.get("city_pricing") or {}).items():
                if key in in_use or not isinstance(sheet, dict):
                    continue
                row = found.setdefault(key, {"key": key, "city": spelt.get(key) or key.title(), "services": 0, "total": 0})
                row["total"] += 1
                if sheet.get("available", True) is not False:
                    row["services"] += 1
    return sorted(found.values(), key=lambda r: (-r["services"], r["key"]))
