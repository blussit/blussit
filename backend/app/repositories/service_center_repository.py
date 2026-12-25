import random
import re
import string

from app.repositories.base_repository import BaseRepository, build_search_filter
from app.services.city_pricing import city_key
from app.utils.geo import haversine_km


def _city_pattern(city: str) -> str:
    """Anchored regex matching a stored city spelt with any case, spacing or dots ("St. Louis" = "st louis")."""
    words = city_key(city).split()
    return "^[\\s.]*" + "[\\s.]+".join(re.escape(w) for w in words) + "[\\s.]*$"


# A center is active unless switched off on purpose: centers created before
# `is_active` was stored on create (QA 2026-10-07) have no field at all.
ACTIVE_CENTER = {"is_active": {"$ne": False}}


def center_status(center: dict | None) -> str:
    """Where a center stands, for labels: "archived" (deleted — every record
    stays), "paused" (switched off — takes no new work), else "active"."""
    if not center:
        return "active"
    if center.get("is_deleted"):
        return "archived"
    return "active" if center.get("is_active", True) is not False else "paused"


STATUS_LABEL = {"active": "Active", "paused": "Paused", "archived": "Archived"}
STATUS_SUFFIX = {"active": "", "paused": " (Paused)", "archived": " (Archived)"}


def center_label(center: dict | None) -> str:
    """"Name (Paused)" / "Name (Archived)" — for places that show history."""
    name = (center or {}).get("name") or "Unknown Center"
    return f"{name}{STATUS_SUFFIX[center_status(center)]}"


class ServiceCenterRepository(BaseRepository):
    collection_name = "service_centers"

    async def search(
        self, search: str | None, page: int, page_size: int, active_only: bool = False, include_archived: bool = False,
        center_ids: list[str] | None = None, city: str | None = None,
    ):
        from bson import ObjectId

        filters: dict = dict(ACTIVE_CENTER) if active_only else {}
        if search:
            filters.update(build_search_filter(search, ["name", "code", "location.city", "location.pincode"]))
        if center_ids is not None:
            # A center-scoped supervisor (app.core.permissions) — restrict
            # to exactly their allowed centers, never a client-supplied list.
            filters["_id"] = {"$in": [ObjectId(c) for c in center_ids if ObjectId.is_valid(c)]}
        if city and city_key(city):
            # "Indore", " indore " and "St. Louis"/"St Louis" are one city (city_key); a
            # whitespace/case/dot-tolerant match on the stored spelling.
            filters["location.city"] = {"$regex": _city_pattern(city), "$options": "i"}
        return await self.find_many(filters, page=page, page_size=page_size, include_deleted=include_archived)

    async def find_by_ids(self, ids: list[str]) -> list[dict]:
        """Names for records that point at a center. An archived (soft-deleted)
        center still resolves — a record must never show "unknown" because
        its center was archived or paused."""
        from bson import ObjectId

        valid = [ObjectId(i) for i in set(ids) if i and ObjectId.is_valid(i)]
        if not valid:
            return []
        return await self.collection.find({"_id": {"$in": valid}}).to_list(length=None)

    async def find_by_pincode(self, pincode: str) -> list[dict]:
        # Sorted by _id, not the default created_at: _id is never missing and is
        # monotonic with creation order, while created_at can be absent (centers
        # created before that field was stamped on insert, or by a raw/legacy
        # insert) — ties on a missing created_at make "most recently created
        # wins" (booking_service._resolve_service_center picks centers[0])
        # undefined instead of correct whenever two active centers share a pincode.
        return await self.find_all_no_paginate({"location.service_pincodes": pincode, **ACTIVE_CENTER}, sort_by="_id")

    async def find_nearest(self, latitude: float, longitude: float) -> tuple[dict, float] | None:
        """
        Returns the nearest active service center that actually covers this
        point (distance <= that center's configured radius_km), plus the
        distance in km. Pure haversine math — no external geocoding API
        required. At current expected scale (tens to low hundreds of
        centers) an in-memory scan is simpler and fast enough; this can be
        swapped for a MongoDB $geoNear query later without touching callers.
        """
        centers = await self.find_all_no_paginate(dict(ACTIVE_CENTER))
        candidates: list[tuple[dict, float]] = []
        for center in centers:
            loc = center.get("location", {})
            lat, lng = loc.get("latitude"), loc.get("longitude")
            if lat is None or lng is None:
                continue
            distance = haversine_km(latitude, longitude, lat, lng)
            radius = loc.get("radius_km", 6.0)
            if distance <= radius:
                candidates.append((center, distance))

        if not candidates:
            return None
        candidates.sort(key=lambda c: c[1])
        return candidates[0]

    @staticmethod
    def generate_code(city: str) -> str:
        prefix = "".join(ch for ch in city.upper() if ch.isalpha())[:3] or "SVC"
        suffix = "".join(random.choices(string.digits, k=4))
        return f"{prefix}-{suffix}"
