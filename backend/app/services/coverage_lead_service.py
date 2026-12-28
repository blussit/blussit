"""
Coverage leads — people who tried to book from an area no service center
covers yet. The landing page captures their details instead of dead-ending
them, and admin gets a dedicated read-only view ("where is demand coming
from that we're not serving?") to guide expansion.

Deliberately NOT a per-request log: repeated interest from the same
phone+pincode upserts one document and bumps requests_count, so the admin
list reads as "N people in pincode X, this one asked 4 times" rather than
page after page of duplicates.
"""
import asyncio
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.services import delhivery_service
from app.services.admin_inbox_service import announce
from app.utils.serializers import serialize_list

# The city a request is about: the one stored on it, else — when no pincode was given — the city the visitor typed.
# (With a pincode, `city_area` is a locality, not a city.) Used by the filter and the per-city counts.
_CITY_LABEL = {
    "$let": {
        "vars": {
            "c": {"$trim": {"input": {"$toString": {"$ifNull": ["$city", ""]}}}},
            "a": {"$trim": {"input": {"$toString": {"$ifNull": ["$city_area", ""]}}}},
        },
        "in": {
            "$cond": [
                {"$ne": ["$$c", ""]},
                "$$c",
                {"$cond": [{"$and": [{"$eq": [{"$ifNull": ["$pincode", ""]}, ""]}, {"$ne": ["$$a", ""]}]}, "$$a", ""]},
            ]
        },
    }
}


def city_label(lead: dict) -> str:
    """Python twin of _CITY_LABEL — "" when the request names no city."""
    city = " ".join(str(lead.get("city") or "").split())
    if not city and not lead.get("pincode"):
        city = " ".join(str(lead.get("city_area") or "").split())
    return city.title()


class CoverageLeadService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.collection = db["coverage_leads"]

    async def capture(self, name: str, phone: str, pincode: str, city_area: str | None = None, service_interest: str | None = None,
                      latitude: float | None = None, longitude: float | None = None) -> None:
        now = datetime.now(timezone.utc)
        update: dict = {
            # seen_at null = NEW (admin sidebar dot); a repeat request is new again.
            "$set": {"name": name.strip(), "last_requested_at": now, "updated_at": now, "seen_at": None},
            "$setOnInsert": {"phone": phone, "pincode": pincode, "created_at": now, "is_deleted": False},
            "$inc": {"requests_count": 1},
        }
        # Optional context only overwrites when actually provided — a later
        # bare re-submit shouldn't blank out earlier detail.
        if city_area:
            update["$set"]["city_area"] = city_area.strip()
        if service_interest:
            update["$set"]["service_interest"] = service_interest.strip()
        if latitude is not None and longitude is not None:
            update["$set"]["latitude"] = latitude
            update["$set"]["longitude"] = longitude
        # Which city is it? A pincode names one (the courier's pincode directory); never let that lookup cost the visitor
        # their request — a slow or failed answer just leaves the city to be filled in later (backfill_cities).
        if pincode:
            city = await self._city_of_pincode(pincode)
            if city:
                update["$set"]["city"] = city
                update["$set"]["city_checked_at"] = now
        # A request that names only a city has no pincode: one record per person, showing the latest city they asked for.
        await self.collection.update_one({"phone": phone, "pincode": pincode}, update, upsert=True)
        await announce(self.collection.database, "coverage_requests")

    @staticmethod
    async def _city_of_pincode(pincode: str) -> str:
        try:
            info = await asyncio.wait_for(delhivery_service.check_pincode(pincode), timeout=2.5)
        except Exception:  # noqa: BLE001 — a missing city is fine; a failed request is not
            return ""
        return " ".join(str((info or {}).get("city") or "").split()).title()

    async def backfill_cities(self, limit: int = 20) -> None:
        """Older requests with a pincode have no city. Fill a bounded few per call (the admin page calls this), one lookup
        per distinct pincode; a pincode the courier couldn't answer for is left to be tried again."""
        rows = await self.collection.find(
            {"is_deleted": {"$ne": True}, "pincode": {"$nin": ["", None]}, "city_checked_at": None, "$or": [{"city": None}, {"city": ""}]},
            {"pincode": 1},
        ).limit(limit * 3).to_list(length=limit * 3)
        done = 0
        for pincode in dict.fromkeys(r["pincode"] for r in rows):
            if done >= limit:
                break
            try:
                info = await asyncio.wait_for(delhivery_service.check_pincode(pincode), timeout=2.5)
            except Exception:  # noqa: BLE001
                info = None
            done += 1
            if info is None:
                continue  # can't be known right now — leave it to a later visit
            city = " ".join(str(info.get("city") or "").split()).title()
            await self.collection.update_many(
                {"pincode": pincode, "city_checked_at": None, "$or": [{"city": None}, {"city": ""}]},
                {"$set": {"city_checked_at": datetime.now(timezone.utc), **({"city": city} if city else {})}},
            )

    async def list_for_admin(self, page: int, page_size: int, city: str | None = None) -> tuple[list[dict], int]:
        query: dict = {"is_deleted": {"$ne": True}}
        wanted = " ".join((city or "").split()).lower()
        if wanted:
            query["$expr"] = {"$eq": [{"$toLower": _CITY_LABEL}, wanted]}
        total = await self.collection.count_documents(query)
        cursor = self.collection.find(query).sort("last_requested_at", -1).skip(max(page - 1, 0) * page_size).limit(page_size)
        rows = serialize_list(await cursor.to_list(length=page_size))
        for row in rows:
            row["city"] = city_label(row) or None
        return rows, total

    async def summary_for_admin(self) -> dict:
        """Headline numbers for the admin page: how many distinct people, which CITIES have the most demand (every city,
        most people first — "Not Given" is the requests that name no city), and which pincodes."""
        await self.backfill_cities()
        match = {"$match": {"is_deleted": {"$ne": True}}}
        total_people = await self.collection.count_documents({"is_deleted": {"$ne": True}})
        top = await self.collection.aggregate([
            match,
            {"$group": {"_id": {"$cond": [{"$eq": ["$pincode", ""]}, "$city_area", "$pincode"]}, "people": {"$sum": 1}, "requests": {"$sum": "$requests_count"}}},
            {"$sort": {"people": -1}},
            {"$limit": 5},
        ]).to_list(length=5)
        by_city = await self.collection.aggregate([
            match,
            {"$addFields": {"_city": _CITY_LABEL}},
            {"$group": {"_id": {"$toLower": "$_city"}, "label": {"$first": "$_city"}, "people": {"$sum": 1}, "requests": {"$sum": "$requests_count"}}},
            {"$sort": {"people": -1, "requests": -1}},
            {"$limit": 200},
        ]).to_list(length=200)
        cities = [
            {"city": " ".join(str(c["label"] or "").split()).title() or None, "people": c["people"], "requests": c["requests"]}
            for c in by_city
        ]
        return {
            "total_people": total_people,
            "top_pincodes": [{"pincode": t["_id"], "people": t["people"], "requests": t["requests"]} for t in top],
            "cities": cities,
        }
