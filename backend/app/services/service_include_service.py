"""The library of "what's included" tiles (a small picture + a tag) the admin picks from when
adding a service, plus the defaults it ships with."""
from datetime import datetime, timezone

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.exceptions import BadRequestException, ConflictException, NotFoundException
from app.repositories.catalog_repository import ServiceIncludeItemRepository
from app.schemas.catalog_schema import IncludeItemCreateRequest, IncludeItemUpdateRequest
from app.services.catalog_service import in_use_refusal
from app.utils.serializers import serialize_doc, serialize_list
from app.utils.text import slugify

# name, picture (shipped under frontend/public/img/includes), order
DEFAULT_ITEMS: list[tuple[str, str]] = [
    ("Exterior Foam Wash", "/img/includes/foam-wash.svg"),
    ("Exterior Pressure Wash", "/img/includes/pressure-wash.svg"),
    ("Tyre Polish", "/img/includes/tyre-polish.svg"),
    ("Dashboard Polish", "/img/includes/dashboard-polish.svg"),
    ("Interior Vacuum", "/img/includes/interior-vacuum.svg"),
    ("Interior Dusting", "/img/includes/interior-dusting.svg"),
    ("Seat Cleaning", "/img/includes/seat-cleaning.svg"),
    ("Floor & Mats Cleaning", "/img/includes/floor-mats.svg"),
    ("Pedal & Door Cleaning", "/img/includes/pedal-door.svg"),
    ("Waterless Exterior Clean", "/img/includes/waterless-clean.svg"),
    ("Bike Foam Wash", "/img/includes/bike-wash.svg"),
    ("Body Polish", "/img/includes/polish-wax.svg"),
    # 2026-12-17: rubbing & polishing + a deeper interior-detailing pass —
    # added so admin isn't stuck picking the nearest existing tile once
    # those services are built out (founder's reference screenshots).
    ("Door Polish", "/img/includes/door-polish.svg"),
    ("Boot Space Cleaning", "/img/includes/boot-space-cleaning.svg"),
    ("Body Rubbing", "/img/includes/body-rubbing.svg"),
    ("Body Waxing", "/img/includes/body-waxing.svg"),
    ("Roof Rubbing", "/img/includes/roof-rubbing.svg"),
    ("Grit Paper Rubbing", "/img/includes/grit-paper-rubbing.svg"),
    ("Bonnet Rubbing", "/img/includes/bonnet-rubbing.svg"),
    ("Door Panel Rubbing", "/img/includes/door-panel-rubbing.svg"),
    ("Headlight Polishing", "/img/includes/headlight-polishing.svg"),
    ("Full Exterior Treatment", "/img/includes/full-exterior-treatment.svg"),
    ("Logo Detailing", "/img/includes/logo-detailing.svg"),
    ("Tyre Cleaning", "/img/includes/tyre-cleaning.svg"),
    ("Seat Deep Cleaning", "/img/includes/seat-deep-cleaning.svg"),
    ("Roof Cleaning", "/img/includes/roof-cleaning.svg"),
    ("Door & Panel Cleaning", "/img/includes/door-panel-cleaning.svg"),
    ("Seat Belt Cleaning", "/img/includes/seat-belt-cleaning.svg"),
    ("Dashboard Cleaning", "/img/includes/dashboard-cleaning.svg"),
    ("AC Vent Cleaning", "/img/includes/ac-vent-cleaning.svg"),
    ("Steering Detailing", "/img/includes/steering-detailing.svg"),
    ("Gearbox & Multimedia Cleaning", "/img/includes/gearbox-multimedia-cleaning.svg"),
    ("Underbody Wash", "/img/includes/underbody-wash.svg"),
    ("Engine Wash", "/img/includes/engine-wash.svg"),
    ("Mud On Tire Cleaning", "/img/includes/mud-tyre-cleaning.svg"),
]
MAX_ITEMS_PER_SERVICE = 24


class ServiceIncludeItemService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.repo = ServiceIncludeItemRepository(db)

    async def list_all(self, active_only: bool = True) -> list[dict]:
        filters = {"is_active": True} if active_only else None
        return serialize_list(await self.repo.find_all_no_paginate(filters, sort_by="display_order", sort_order=1))

    async def create(self, payload: IncludeItemCreateRequest) -> dict:
        slug = slugify(payload.name)
        if not slug:
            raise BadRequestException("Give the item a name")
        if await self.repo.find_one({"slug": slug}):
            raise ConflictException("An item with this name already exists")
        doc = payload.model_dump()
        doc["name"] = payload.name.strip()
        doc["slug"] = slug
        doc["is_system"] = False
        doc["is_active"] = True
        if not payload.display_order:
            # A new tile goes to the end of the list, after the defaults and earlier additions.
            last = await self.db.service_include_items.find_one({"is_deleted": {"$ne": True}}, {"display_order": 1}, sort=[("display_order", -1)])
            doc["display_order"] = int((last or {}).get("display_order") or 0) + 1
        return serialize_doc(await self.repo.create(doc))

    async def update(self, item_id: str, payload: IncludeItemUpdateRequest) -> dict:
        data = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None}
        if "name" in data:
            data["name"] = data["name"].strip()
            slug = slugify(data["name"])
            clash = await self.repo.find_one({"slug": slug})
            if clash and str(clash["_id"]) != item_id:
                raise ConflictException("An item with this name already exists")
            data["slug"] = slug
        updated = await self.repo.update_by_id(item_id, data)
        if not updated:
            raise NotFoundException("Item not found")
        return serialize_doc(updated)

    async def delete(self, item_id: str) -> None:
        if not ObjectId.is_valid(item_id) or not await self.repo.find_by_id(item_id):
            raise NotFoundException("Item not found")
        used = await self.db.services.find(
            {"is_deleted": {"$ne": True}, "$or": [{"include_item_ids": item_id}, {"exclude_item_ids": item_id}]}, {"name": 1}
        ).to_list(length=20)
        # A city's own lists count too (they live inside that city's price sheet).
        with_cities = await self.db.services.find(
            {"is_deleted": {"$ne": True}, "city_pricing": {"$exists": True, "$nin": [None, {}]}}, {"name": 1, "city_pricing": 1}
        ).to_list(length=1000)
        known = {str(u["_id"]) for u in used}
        for svc in with_cities:
            sheets = (svc.get("city_pricing") or {}).values()
            if str(svc["_id"]) not in known and any(item_id in (sh.get("include_item_ids") or []) or item_id in (sh.get("exclude_item_ids") or []) for sh in sheets if isinstance(sh, dict)):
                used.append(svc)
        if used:
            raise in_use_refusal("item", [f"service(s) {', '.join(str(s.get('name')) for s in used[:6])} - take it off them first"])
        if not await self.repo.soft_delete(item_id):
            raise NotFoundException("Item not found")

    async def clean_ids(self, include: list[str] | None, exclude: list[str] | None) -> tuple[list[str] | None, list[str] | None]:
        """A service's two lists: de-duplicated (order kept), real library items, never in both."""
        def dedupe(ids: list[str] | None) -> list[str] | None:
            if ids is None:
                return None
            seen: set[str] = set()
            return [i for i in ids if not (i in seen or seen.add(i))]

        inc, exc = dedupe(include), dedupe(exclude)
        every = [*(inc or []), *(exc or [])]
        if len(every) > MAX_ITEMS_PER_SERVICE * 2:
            raise BadRequestException("Too many items on one service")
        if any(not ObjectId.is_valid(i) for i in every):
            raise BadRequestException("Unknown 'included' item")
        if every:
            found = await self.db.service_include_items.count_documents(
                {"_id": {"$in": [ObjectId(i) for i in set(every)]}, "is_deleted": {"$ne": True}}
            )
            if found != len(set(every)):
                raise BadRequestException("One of the chosen 'included' items no longer exists - refresh and pick again")
        if inc and exc and set(inc) & set(exc):
            raise BadRequestException("An item can be either included or not included, not both")
        return inc, exc


    async def clean_city_lists(
        self, include: list[str] | None, exclude: list[str] | None, primary_include: list[str] | None = None, primary_exclude: list[str] | None = None,
    ) -> tuple[list[str] | None, list[str] | None]:
        """A city's own lists: de-duplicated (order kept), capped, and only real library items — an unknown id (a tile
        deleted since the screen loaded) is dropped, not an error. None stays None (= follows the primary list). An
        item may not end up on both lists, counting the primary list for whichever list the city doesn't override."""
        def tidy(ids: list[str] | None) -> list[str] | None:
            if ids is None:
                return None
            seen: set[str] = set()
            out: list[str] = []
            for raw in ids:
                i = str(raw)
                if i in seen or not ObjectId.is_valid(i):
                    continue
                seen.add(i)
                out.append(i)
            return out[:MAX_ITEMS_PER_SERVICE]

        inc, exc = tidy(include), tidy(exclude)
        every = {*(inc or []), *(exc or [])}
        if every:
            rows = await self.db.service_include_items.find(
                {"_id": {"$in": [ObjectId(i) for i in every]}, "is_deleted": {"$ne": True}}, {"_id": 1}
            ).to_list(length=len(every))
            real = {str(r["_id"]) for r in rows}
            inc = None if inc is None else [i for i in inc if i in real]
            exc = None if exc is None else [i for i in exc if i in real]
        now_inc = inc if inc is not None else list(primary_include or [])
        now_exc = exc if exc is not None else list(primary_exclude or [])
        if set(now_inc) & set(now_exc):
            raise BadRequestException("An item can be either included or not included, not both")
        return inc, exc

    async def names_of(self, ids: list[str]) -> list[str]:
        """The tile names for these ids, in the order given (the included list as text for the cards)."""
        if not ids:
            return []
        rows = await self.db.service_include_items.find({"_id": {"$in": [ObjectId(i) for i in ids if ObjectId.is_valid(i)]}}, {"name": 1}).to_list(length=len(ids))
        by_id = {str(r["_id"]): str(r.get("name") or "") for r in rows}
        return [by_id[i] for i in ids if by_id.get(i)]


# One done-marker (db.migrations) lists every default tile slug a deploy has already offered to this database. A
# default is created ONCE, ever: an admin who renames it (its slug changes), switches it off or deletes it never sees it
# come back with the next deploy.
_INCLUDE_SEED_MARKER = "include_items_seeded_v1"


async def seed_default_include_items(db: AsyncIOMotorDatabase) -> int:
    """Boot task: offer each shipped default tile to this database ONCE (insert-only). Never touches a tile that exists
    and never recreates one an admin renamed, hid or deleted: the slugs already offered are remembered in
    db.migrations, and a database that already holds system tiles from an earlier build (no marker yet) counts every
    current default as already offered. A default added in a later release is the only thing that can appear."""
    repo = ServiceIncludeItemRepository(db)
    marker = await db.migrations.find_one({"_id": _INCLUDE_SEED_MARKER})
    offered: set[str] = set(marker.get("slugs") or []) if marker else set()
    if marker is None and await db.service_include_items.find_one({"is_system": True}, {"_id": 1}):
        offered = {slugify(name) for name, _image in DEFAULT_ITEMS}
    added = 0
    for order, (name, image) in enumerate(DEFAULT_ITEMS):
        slug = slugify(name)
        if slug in offered:
            continue
        offered.add(slug)
        if await repo.find_one({"slug": slug}, include_deleted=True):
            continue
        await repo.create({"name": name, "slug": slug, "image": image, "display_order": order, "is_active": True, "is_system": True})
        added += 1
    await db.migrations.update_one(
        {"_id": _INCLUDE_SEED_MARKER}, {"$set": {"slugs": sorted(offered), "done_at": datetime.now(timezone.utc)}}, upsert=True,
    )
    return added
