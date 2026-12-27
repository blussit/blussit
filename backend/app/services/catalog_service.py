from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from datetime import datetime, timezone

from app.services.addon_rules import clean_addon_rules
from app.services.city_pricing import LIST_FIELDS, PRICE_FIELDS, city_key, clean_city_pricing, for_city, offered_in, primary_listed, require_city, resolve_city
from app.core.cache_namespaces import bump_catalogue
from app.core.exceptions import BadRequestException, ConflictException, NotFoundException
from app.models.enums import BookingStatus
from app.repositories.catalog_repository import CategoryRepository, ComboOfferRepository, ServiceRepository
from app.schemas.catalog_schema import (
    CategoryCreateRequest,
    CategoryUpdateRequest,
    ComboOfferCreateRequest,
    ComboOfferUpdateRequest,
    ServiceCreateRequest,
    ServiceUpdateRequest,
)
from app.utils.serializers import serialize_doc, serialize_list
from app.utils.text import slugify


# Every booking state still owed work or money — reference data such a
# booking points at must not disappear under it (ADM-06).
LIVE_BOOKING_STATUSES = [s.value for s in BookingStatus if s not in (BookingStatus.COMPLETED, BookingStatus.CANCELLED)]
# A scheduled pass (a custom-plan renewal waiting for its start) is live too.
_LIVE_PASS_STATUSES = ["active", "paused", "scheduled"]


def _names(rows: list[dict], key: str = "name", limit: int = 6) -> str:
    shown = [str(r.get(key) or r["_id"]) for r in rows[:limit]]
    more = len(rows) - limit
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


async def _live_bookings(db, match: dict) -> list[dict]:
    return await db.bookings.find(
        {**match, "status": {"$in": LIVE_BOOKING_STATUSES}, "is_deleted": {"$ne": True}}, {"booking_number": 1},
    ).to_list(length=50)


def in_use_refusal(what: str, uses: list[str]) -> BadRequestException:
    return BadRequestException(
        f"This {what} is still in use — {'; '.join(uses)}. Switch it off instead (untick Active): it leaves the "
        "site and new bookings, and everything already booked or sold keeps working."
    )


async def service_uses(db, service_id: str) -> list[str]:
    """What still points at this service: live bookings, plans that include
    it (and passes sold on them), passes bought for it, combos, the
    homepage hero. Deleting under any of these broke them (ADM-06)."""
    uses: list[str] = []
    live = await _live_bookings(db, {"service_ids": service_id})
    if live:
        uses.append(f"{len(live)} live booking(s) ({_names(live, 'booking_number')})")
    plans = await db.subscription_plans.find(
        {"included_service_ids": service_id, "is_deleted": {"$ne": True}}, {"name": 1},
    ).to_list(length=50)
    if plans:
        uses.append(f"plan(s) {_names(plans)}")
    passes = await db.user_subscriptions.count_documents({
        "status": {"$in": _LIVE_PASS_STATUSES}, "is_deleted": {"$ne": True},
        "$or": [{"service_id": service_id}, {"plan_id": {"$in": [str(p["_id"]) for p in plans]}}],
    })
    if passes:
        uses.append(f"{passes} active pass(es)")
    combos = await db.combo_offers.find({"service_ids": service_id, "is_deleted": {"$ne": True}}, {"name": 1}).to_list(length=50)
    if combos:
        uses.append(f"combo(s) {_names(combos)}")
    home = await db.settings.find_one({"key": "homepage_config", "value.featured_service_id": service_id}, {"_id": 1})
    if home:
        uses.append("the homepage's featured service")
    # Add-ons that are sold with this wash and nothing else would silently vanish with it.
    addons = await db.services.find({"addon_rules.service_id": service_id, "is_deleted": {"$ne": True}}, {"name": 1, "addon_rules": 1}).to_list(length=50)
    only_here = [a for a in addons if all(r.get("service_id") == service_id for r in a.get("addon_rules") or [])]
    if only_here:
        uses.append(f"add-on(s) offered only with it: {_names(only_here)}")
    return uses


def _clean_sheets(data: dict, listed: bool, creating: bool = False) -> None:
    data["city_pricing"] = clean_city_pricing(data.get("city_pricing"), listed)
    if creating and not listed and not any(s.get("available", True) for s in data["city_pricing"].values()):
        raise BadRequestException("Choose the city that sells this.")


async def _prepare_lists(db, primary: dict, row: dict) -> dict:
    """A city sheet's own included / not-included lists, checked against the library and the item's primary lists,
    plus `description` (the included names as text — what the cards and the bot read). No lists = nothing to add."""
    row = dict(row)
    items = _items(db)
    inc, exc = await items.clean_city_lists(row.get("include_item_ids"), row.get("exclude_item_ids"), primary.get("include_item_ids"), primary.get("exclude_item_ids"))
    row["include_item_ids"], row["exclude_item_ids"] = inc, exc
    if inc is None:
        row.pop("description", None)
    else:
        row["description"] = "\n".join(await items.names_of(inc))
    return row


async def _set_city_sheet(db, repo, item_id: str, city: str, sheet, lists: bool = False) -> dict:
    """One city's price and availability, written on its own — two admins editing two cities can't undo each other.
    `lists` (services only): the sheet may also carry the city's own included / not-included lists. A list that is not
    in the request stays as stored; sent as null it goes back to following the primary list."""
    item = await repo.find_by_id(item_id)
    if not item:
        raise NotFoundException("Not found")
    # A sheet is always filed under the center's OWN (management) city. A customer-facing name a center covers
    # ("Delhi" under a Noida center) means that center's sheet, so no stray list is ever started under it.
    found = await resolve_city(db, city)
    key = city_key(found["pricing_city"]) if found else city_key(city)
    if not found and key not in (item.get("city_pricing") or {}):
        key = city_key(await require_city(db, city))
    data = sheet.model_dump()
    prior = (item.get("city_pricing") or {}).get(key) or {}
    if lists:
        sent = sheet.model_fields_set
        for f in LIST_FIELDS:
            if f not in sent:
                data[f] = prior.get(f)
        if sent & set(LIST_FIELDS) and not sent & set(PRICE_FIELDS):
            # A request that only changes the lists leaves this city's price, availability and cash setting as they are.
            for f in (*PRICE_FIELDS, "prepaid_only"):
                if f not in sent and prior.get(f) is not None:
                    data[f] = prior[f]
            if "available" not in sent:
                data["available"] = prior.get("available", True)
        data = await _prepare_lists(db, item, data)
    else:
        for f in LIST_FIELDS:
            data[f] = None
    stored = clean_city_pricing({key: data}, primary_listed(item)).get(key)
    change = {"$set": {f"city_pricing.{key}": stored}} if stored is not None else {"$unset": {f"city_pricing.{key}": ""}}
    change.setdefault("$set", {})["updated_at"] = datetime.now(timezone.utc)
    await repo.collection.update_one({"_id": item["_id"]}, change)
    await bump_catalogue()
    return await repo.find_by_id(item_id)


class CategoryService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.repo = CategoryRepository(db)

    async def list_all(self, active_only: bool = False) -> list[dict]:
        filters = {"is_active": True} if active_only else None
        items = await self.repo.find_all_no_paginate(filters, sort_by="display_order", sort_order=1)
        return serialize_list(items)

    async def create(self, payload: CategoryCreateRequest) -> dict:
        slug = slugify(payload.name)
        if await self.repo.find_one({"slug": slug}):
            raise ConflictException("A category with this name already exists")
        doc = payload.model_dump()
        doc["slug"] = slug
        created = await self.repo.create(doc)
        return serialize_doc(created)

    async def update(self, category_id: str, payload: CategoryUpdateRequest) -> dict:
        data = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None}
        if "name" in data:
            data["slug"] = slugify(data["name"])
        updated = await self.repo.update_by_id(category_id, data)
        if not updated:
            raise NotFoundException("Category not found")
        return serialize_doc(updated)

    async def delete(self, category_id: str) -> None:
        if not await self.repo.find_by_id(category_id):
            raise NotFoundException("Category not found")
        services = await self.repo.db.services.find({"category_id": category_id, "is_deleted": {"$ne": True}}, {"name": 1}).to_list(length=50)
        if services:
            raise in_use_refusal("category", [f"service(s) {_names(services)} — move or delete them first"])
        deleted = await self.repo.soft_delete(category_id)
        if not deleted:
            raise NotFoundException("Category not found")


# Services saved before these fields existed read back with the defaults.
_SERVICE_DEFAULTS = {"primary_listed": True, "addon_rules": [], "prepaid_only": False, "charges_travel": False, "offer_tag": None, "include_item_ids": None, "exclude_item_ids": None}
# Fields where "no value" is a real setting: sent explicitly as null (or a
# blank offer tag) on edit, they are cleared rather than skipped — a stale
# first-time price would otherwise keep undercutting an offer price.
_CLEARABLE_SERVICE_FIELDS = ("offer_tag", "discounted_price", "original_price", "variant_group", "variant_label", "captain_fee")


def _addon_has_no_terms(doc: dict) -> None:
    """An add-on never carries Prepaid-Only or a distance charge (the visit's
    WASH decides both) — dropped at write so no screen or old value can set
    them, in the item itself or in any city sheet."""
    doc["prepaid_only"] = False
    doc["charges_travel"] = False
    for sheet in (doc.get("city_pricing") or {}).values():
        if isinstance(sheet, dict):
            sheet.pop("prepaid_only", None)


def _items(db):
    from app.services.service_include_service import ServiceIncludeItemService

    return ServiceIncludeItemService(db)


def serialize_service(doc: dict | None) -> dict | None:
    if doc is None:
        return None
    return serialize_doc({**_SERVICE_DEFAULTS, **doc})


# What a captain is paid per job — internal pay, shown only to the
# catalogue's editors (admin/manager), never on the public catalogue.
_INTERNAL_SERVICE_FIELDS = ("captain_fee",)
# Editors see every city's prices; the public sees one city's (or the primary ones).
_EDITOR_ONLY = ("city_pricing",)


def public_for_city(items: list[dict], city: str | None) -> list[dict]:
    """The public catalogue as one city sells it (the primary list when no city is given)."""
    return [public_service(i) for i in for_city(items, city)]


def public_service(service: dict) -> dict:
    return {k: v for k, v in service.items() if k not in _INTERNAL_SERVICE_FIELDS and k not in _EDITOR_ONLY}


class ServiceCatalogService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.repo = ServiceRepository(db)
        self.category_repo = CategoryRepository(db)

    async def list_services(self, page: int, page_size: int, search: str | None, category_id: str | None, vehicle_type: str | None, active_only: bool = True):
        items, total = await self.repo.search_services(search, category_id, vehicle_type, page, page_size, active_only)
        return [serialize_service(i) for i in items], total

    async def get(self, service_id: str) -> dict:
        service = await self.repo.find_by_id(service_id)
        if not service:
            raise NotFoundException("Service not found")
        return serialize_service(service)

    async def create(self, payload: ServiceCreateRequest) -> dict:
        category = await self.category_repo.find_by_id(payload.category_id)
        if not category:
            raise NotFoundException("Category not found")
        slug = slugify(payload.name)
        doc = payload.model_dump()
        doc["slug"] = slug
        doc["city_pricing"] = {k: await _prepare_lists(self.repo.db, doc, v) for k, v in (doc.get("city_pricing") or {}).items()}
        _clean_sheets(doc, doc["primary_listed"], creating=True)
        doc["addon_rules"] = await clean_addon_rules(self.repo.db, doc.get("addon_rules")) if doc["is_addon"] else []
        if doc["is_addon"]:
            _addon_has_no_terms(doc)
        if doc.get("include_item_ids") is not None or doc.get("exclude_item_ids") is not None:
            doc["include_item_ids"], doc["exclude_item_ids"] = await _items(self.repo.db).clean_ids(doc.get("include_item_ids"), doc.get("exclude_item_ids"))
        created = await self.repo.create(doc)
        return serialize_service(created)

    async def update(self, service_id: str, payload: ServiceUpdateRequest) -> dict:
        sent = payload.model_dump(exclude_unset=True)
        data = {k: v for k, v in sent.items() if v is not None or k in _CLEARABLE_SERVICE_FIELDS}
        if "name" in data:
            data["slug"] = slugify(data["name"])
        if {"city_pricing", "primary_listed", "addon_rules", "is_addon", "prepaid_only", "charges_travel"} & data.keys():
            current = await self.repo.find_by_id(service_id) or {}
            listed = data.get("primary_listed", primary_listed(current))
            if "city_pricing" in data or "primary_listed" in data:
                data.setdefault("city_pricing", current.get("city_pricing"))
                if "city_pricing" in sent:
                    # Sheets sent with the form carry their lists too: check them against the lists the service ends up with.
                    primary = {k: data.get(k, current.get(k)) for k in LIST_FIELDS}
                    data["city_pricing"] = {k: await _prepare_lists(self.repo.db, primary, dict(v)) for k, v in (data["city_pricing"] or {}).items()}
                _clean_sheets(data, listed)
            if not data.get("is_addon", current.get("is_addon")):
                data["addon_rules"] = []
            else:
                if "addon_rules" in data:
                    data["addon_rules"] = await clean_addon_rules(self.repo.db, data["addon_rules"], service_id)
                if current.get("city_pricing") and "city_pricing" not in data:
                    data["city_pricing"] = current["city_pricing"]
                _addon_has_no_terms(data)
        if "include_item_ids" in data or "exclude_item_ids" in data:
            # Each list is checked against what the service ends up with, so moving an item from one list
            # to the other in one save works.
            current = await self.repo.find_by_id(service_id) or {}
            inc = data.get("include_item_ids", current.get("include_item_ids"))
            exc = data.get("exclude_item_ids", current.get("exclude_item_ids"))
            inc, exc = await _items(self.repo.db).clean_ids(inc, exc)
            if "include_item_ids" in data:
                data["include_item_ids"] = inc
            if "exclude_item_ids" in data:
                data["exclude_item_ids"] = exc
        updated = await self.repo.update_by_id(service_id, data)
        if not updated:
            raise NotFoundException("Service not found")
        return serialize_service(updated)

    async def reorder(self, ids: list[str]) -> list[str]:
        """Put the given services in this order (1, 2, 3…). Washes and add-ons are ordered
        separately, so one call is all washes or all add-ons; send the whole group."""
        if len(set(ids)) != len(ids):
            raise BadRequestException("A service is listed twice.")
        if any(not ObjectId.is_valid(i) for i in ids):
            raise NotFoundException("Service not found")
        rows = await self.repo.find_all_no_paginate({"_id": {"$in": [ObjectId(i) for i in ids]}})
        if len(rows) != len(ids):
            raise NotFoundException("Service not found")
        if len({bool(r.get("is_addon")) for r in rows}) > 1:
            raise BadRequestException("Order washes and add-ons separately.")
        await self.repo.set_order(ids)
        return ids

    async def set_city(self, service_id: str, city: str, sheet) -> dict:
        current = await self.repo.find_by_id(service_id) or {}
        if current.get("is_addon") and getattr(sheet, "prepaid_only", None) is not None:
            sheet = sheet.model_copy(update={"prepaid_only": None})  # an add-on has no Cash On Service of its own
        return serialize_service(await _set_city_sheet(self.repo.db, self.repo, service_id, city, sheet, lists=True))

    async def delete(self, service_id: str) -> None:
        if not ObjectId.is_valid(service_id) or not await self.repo.find_by_id(service_id):
            raise NotFoundException("Service not found")
        uses = await service_uses(self.repo.db, service_id)
        if uses:
            raise in_use_refusal("service", uses)
        deleted = await self.repo.soft_delete(service_id)
        if not deleted:
            raise NotFoundException("Service not found")


class ComboOfferService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.repo = ComboOfferRepository(db)
        self.service_repo = ServiceRepository(db)

    async def list_all(self, active_only: bool = False):
        items = await (self.repo.list_active() if active_only else self.repo.find_all_no_paginate(None, sort_by="display_order", sort_order=1))
        return serialize_list(items)

    async def get(self, combo_id: str) -> dict:
        combo = await self.repo.find_by_id(combo_id)
        if not combo:
            raise NotFoundException("Combo offer not found")
        return serialize_doc(combo)

    async def create(self, payload: ComboOfferCreateRequest) -> dict:
        for service_id in payload.service_ids:
            if not await self.service_repo.find_by_id(service_id):
                raise NotFoundException(f"Service not found: {service_id}")
        doc = payload.model_dump()
        doc["slug"] = slugify(payload.name)
        _clean_sheets(doc, doc["primary_listed"], creating=True)
        created = await self.repo.create(doc)
        return serialize_doc(created)

    async def update(self, combo_id: str, payload: ComboOfferUpdateRequest) -> dict:
        # discounted_price / description sent as null = cleared (a removed
        # first-time price used to stay live).
        data = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None or k in ("discounted_price", "description", "captain_fee")}
        if "name" in data:
            data["slug"] = slugify(data["name"])
        if "city_pricing" in data or "primary_listed" in data:
            current = await self.repo.find_by_id(combo_id) or {}
            data.setdefault("city_pricing", current.get("city_pricing"))
            _clean_sheets(data, data.get("primary_listed", primary_listed(current)))
        updated = await self.repo.update_by_id(combo_id, data)
        if not updated:
            raise NotFoundException("Combo offer not found")
        return serialize_doc(updated)

    async def set_city(self, combo_id: str, city: str, sheet) -> dict:
        return serialize_doc(await _set_city_sheet(self.repo.db, self.repo, combo_id, city, sheet))

    async def delete(self, combo_id: str) -> None:
        deleted = await self.repo.soft_delete(combo_id)
        if not deleted:
            raise NotFoundException("Combo offer not found")
