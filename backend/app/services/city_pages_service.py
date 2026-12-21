"""City landing pages (SEO) — what each served city's page says, owned by the admin.

One page per customer-facing city (`city_pricing.public_cities`): `/car-wash-in-<slug>`. The page is the SAME for crawlers
and visitors; it is simply not linked from the site's navigation (only from the footer's "Service Areas" page).

The words on a page live in the database (settings key `city_pages`): `{"cities": {<slug>: {enabled, intro,
extra_faqs, areas}}}`. A deploy never writes it. Everything a city has not been given is computed on READ from live data
(the intro from a sentence template, the hours from the city's center, the areas from the zones of a center that serves
only that city) — nothing is ever seeded. A switched-off city drops out of the public list, so the frontend build emits
no page for it and the sitemap omits it.
"""
from __future__ import annotations

import re
from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.exceptions import NotFoundException
from app.repositories.content_repository import SettingRepository
from app.services import city_pricing
from app.utils.slots import format_time_12h

SETTING_KEY = "city_pages"
PATH_PREFIX = "/car-wash-in-"
MAX_AREAS = 30


def slugify(name: Any) -> str:
    """"Greater Noida" -> "greater-noida". Mirrored by frontend/src/lib/cityPages.ts — keep the two identical."""
    text = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower())
    return text.strip("-")


def default_intro(name: str, hours: str | None) -> str:
    when = f" We are open {hours}." if hours else ""
    return (
        f"Pick a wash and a time, and a trained Blussit captain comes to your home or office in {name} "
        f"to wash your car or bike.{when} The prices below are for {name}."
    )


def _clean_text(value: Any, limit: int) -> str:
    text = re.sub(r"[<>]", "", str(value or ""))
    return " ".join(text.split())[:limit]


def clean_entry(patch: dict) -> dict:
    """What is stored for one city: only the fields the admin sent, trimmed and bounded."""
    out: dict[str, Any] = {}
    if patch.get("enabled") is not None:
        out["enabled"] = bool(patch["enabled"])
    if patch.get("intro") is not None:
        out["intro"] = _clean_text(patch["intro"], 800)
    if patch.get("extra_faqs") is not None:
        faqs = []
        for item in patch["extra_faqs"]:
            q, a = _clean_text(item.get("q"), 140), _clean_text(item.get("a"), 500)
            if q and a:
                faqs.append({"q": q, "a": a})
        out["extra_faqs"] = faqs[:6]
    if patch.get("areas") is not None:
        seen: set[str] = set()
        areas = []
        for raw in patch["areas"]:
            name = _clean_text(raw, 60)
            if name and name.lower() not in seen:
                seen.add(name.lower())
                areas.append(name)
        out["areas"] = areas[:MAX_AREAS]
    return out


class CityPagesService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.settings = SettingRepository(db)

    async def _stored(self) -> dict:
        setting = await self.settings.get_by_key(SETTING_KEY)
        cities = ((setting or {}).get("value") or {}).get("cities")
        return cities if isinstance(cities, dict) else {}

    async def _hours(self, center_ids: list[str]) -> str | None:
        from bson import ObjectId

        ids = [ObjectId(c) for c in center_ids if ObjectId.is_valid(c)]
        if not ids:
            return None
        center = await self.db.service_centers.find_one(
            {"_id": {"$in": ids}, "is_deleted": {"$ne": True}, "is_active": {"$ne": False}},
            {"working_hours_start": 1, "working_hours_end": 1},
        )
        start, end = (center or {}).get("working_hours_start"), (center or {}).get("working_hours_end")
        return f"{format_time_12h(start)} – {format_time_12h(end)}" if start and end else None

    async def _zone_names(self, center_ids: list[str]) -> list[str]:
        """Zone names only when the city has a center of its own (one center that covers just this city): a center
        that covers six cities has zones for all six, and none of them can be pinned on one city's page."""
        if len(center_ids) != 1:
            return []
        from bson import ObjectId

        if not ObjectId.is_valid(center_ids[0]):
            return []
        center = await self.db.service_centers.find_one({"_id": ObjectId(center_ids[0])}, {"location": 1})
        if len(city_pricing.display_cities(center)) > 1:
            return []
        rows = await self.db.service_zones.find(
            {"service_center_id": center_ids[0], "is_active": True, "is_deleted": {"$ne": True}}, {"name": 1},
        ).sort("name", 1).to_list(MAX_AREAS)
        return [str(r["name"]) for r in rows if r.get("name")]

    async def _rows(self) -> list[dict]:
        """Every served customer city with the page it has right now (disabled ones included)."""
        stored = await self._stored()
        rows = []
        for name in await city_pricing.public_cities(self.db):
            slug = slugify(name)
            if not slug:
                continue
            found = await city_pricing.resolve_city(self.db, name)
            center_ids = (found or {}).get("center_ids") or []
            mine = stored.get(slug) if isinstance(stored.get(slug), dict) else {}
            hours = await self._hours(center_ids)
            custom_intro = bool((mine.get("intro") or "").strip())
            areas = mine["areas"] if isinstance(mine.get("areas"), list) else await self._zone_names(center_ids)
            rows.append({
                "slug": slug,
                "name": name,
                "path": f"{PATH_PREFIX}{slug}",
                "enabled": mine.get("enabled") is not False,
                "intro": mine["intro"].strip() if custom_intro else default_intro(name, hours),
                "custom_intro": custom_intro,
                "extra_faqs": mine.get("extra_faqs") if isinstance(mine.get("extra_faqs"), list) else [],
                "areas": areas,
                "hours": hours,
            })
        return rows

    async def public_pages(self) -> list[dict]:
        """Public: the pages that exist (switched-on cities only)."""
        return [row for row in await self._rows() if row["enabled"]]

    async def admin_pages(self) -> list[dict]:
        return await self._rows()

    async def save(self, slug: str, patch: dict, updated_by: str | None = None) -> dict:
        """Admin: change one city's page. Only a currently served city has a page to edit."""
        if slug not in {row["slug"] for row in await self._rows()}:
            raise NotFoundException("That city doesn't have a page. Add it under Cities Covered on its service center first.")
        stored = dict(await self._stored())
        mine = dict(stored.get(slug) or {})
        mine.update(clean_entry(patch))
        stored[slug] = mine
        await self.settings.upsert(SETTING_KEY, {"cities": stored}, "City landing pages (SEO)", updated_by=updated_by)
        return next(row for row in await self._rows() if row["slug"] == slug)
