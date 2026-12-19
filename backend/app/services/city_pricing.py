"""City prices for services and combos.

The prices on a service are its PRIMARY prices. `city_pricing[<city>]` may give a city its own price sheet, or say the
city doesn't offer it. `localized()` returns a copy of the service as that city sells it, so every pricing rule in the
platform (per-vehicle-type price, first-wash price, coupons, passes) keeps working on it unchanged. A service with no
`city_pricing` is the same everywhere. The city of a booking is the city of the service center doing the job.

A sheet may also say `prepaid_only` (True = no Cash On Service for this item in that city); left out, the item's own
value applies.

A service's sheet may also carry the city's own "What's Included" / "Not Included" lists (`include_item_ids`,
`exclude_item_ids`, plus `description` — the included names as text, written by the server). A list that is missing
follows the primary one; an empty list is a real, empty list for that city. They are independent of the price.

`primary_listed` False = sold ONLY in the cities whose sheet says available (a service a city added for itself): it is
not part of the primary list, so visitors with no city and every other city never see it.
"""
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.exceptions import BadRequestException

PRICE_FIELDS = ("price", "discounted_price", "original_price", "vehicle_type_prices", "vehicle_type_discounted_prices", "vehicle_type_original_prices")
_EMPTY = {"vehicle_type_prices": {}, "vehicle_type_discounted_prices": {}, "vehicle_type_original_prices": {}}
LIST_FIELDS = ("include_item_ids", "exclude_item_ids")


def city_key(name: Any) -> str:
    """"  Indore " and "indore" are one city. Dots are dropped: the key is a field name in the database."""
    return " ".join(str(name or "").replace(".", " ").split()).lower()


def clean_city_pricing(sheets: Optional[dict], primary_listed: bool = True) -> dict:
    """What gets stored: keys normalised; a sheet that changes nothing is dropped (offered with no price of its own,
    unless the item is sold only in chosen cities, where that sheet is what puts it on sale). A city switched off
    keeps its own prices, so switching it on again brings them back."""
    out: dict[str, dict] = {}
    for name, sheet in (sheets or {}).items():
        key = city_key(name).replace("$", "")
        if not key or not isinstance(sheet, dict):
            continue
        offered = sheet.get("available", True) is not False
        own = sheet.get("price") is not None
        cash = sheet.get("prepaid_only")
        lists = {f: list(sheet[f]) for f in LIST_FIELDS if isinstance(sheet.get(f), (list, tuple))}
        if offered and not own and cash is None and not lists and primary_listed:
            continue
        row: dict[str, Any] = {"available": offered}
        if own:
            row.update({f: sheet.get(f) if sheet.get(f) is not None else _EMPTY.get(f) for f in PRICE_FIELDS})
        if cash is not None:
            row["prepaid_only"] = bool(cash)
        row.update(lists)
        if "include_item_ids" in lists and isinstance(sheet.get("description"), str):
            row["description"] = sheet["description"]  # the included names as text, written by the server
        out[key] = row
    return out


def primary_listed(item: dict) -> bool:
    return item.get("primary_listed", True) is not False


def offered_in(item: dict, city: Any) -> bool:
    """Is it on sale in this city? No city (or a city with no sheet) = the primary list."""
    sheet = (item.get("city_pricing") or {}).get(city_key(city)) if city_key(city) else None
    if sheet is None:
        return primary_listed(item)
    return sheet.get("available", True) is not False


def localized(item: dict, city: Any) -> dict:
    """The service or combo as this city sells it: its prices, its Cash On Service setting and its own included /
    not-included lists. A city's own prices replace ALL the price fields, so the primary offer price never leaks into
    a city that has its own. No city, or nothing of its own there: unchanged."""
    sheet = (item.get("city_pricing") or {}).get(city_key(city)) if city_key(city) else None
    if not sheet:
        return item
    own: dict[str, Any] = {}
    if sheet.get("price") is not None:
        own = {f: sheet.get(f) if sheet.get(f) is not None else _EMPTY.get(f) for f in PRICE_FIELDS}
    if sheet.get("prepaid_only") is not None:
        own["prepaid_only"] = bool(sheet["prepaid_only"])
    # The city's own lists, where it has them (the included names also replace the description line the cards show).
    if isinstance(sheet.get("include_item_ids"), list):
        own["include_item_ids"] = list(sheet["include_item_ids"])
        own["description"] = sheet.get("description") or ""
    if isinstance(sheet.get("exclude_item_ids"), list):
        own["exclude_item_ids"] = list(sheet["exclude_item_ids"])
    return {**item, **own} if own else item


def for_city(items: Iterable[dict], city: Any) -> list[dict]:
    """The items a city sells, at its prices."""
    return [localized(i, city) for i in items if offered_in(i, city)]


def center_city(center: Optional[dict]) -> str:
    return str(((center or {}).get("location") or {}).get("city") or "")


async def served_cities(db: AsyncIOMotorDatabase) -> list[str]:
    """The cities with a working service center, spelt as the first center spells them."""
    rows = await db.service_centers.find({"is_deleted": {"$ne": True}, "is_active": {"$ne": False}}, {"location.city": 1}).to_list(500)
    names: dict[str, str] = {}
    for row in rows:
        name = " ".join(center_city(row).split())
        if name:
            names.setdefault(city_key(name), name)
    return sorted(names.values())


async def require_city(db: AsyncIOMotorDatabase, name: str) -> str:
    """The served city this names, spelt as its center spells it."""
    match = next((c for c in await served_cities(db) if city_key(c) == city_key(name)), None)
    if not match:
        raise BadRequestException("Pick a city with a working service center.")
    return match


async def copy_city(db: AsyncIOMotorDatabase, source: str, target: str) -> dict:
    """Give `target` its own copy of what `source` sells ("" = the primary list): availability, prices per car type and
    Cash On Service, written out in full, so a later change to the source never moves the target. Done once for a new
    city, then edited by hand.

    A service sold only in chosen cities that the source doesn't sell is left as the target has it: copying must
    never delete something the target city added for itself."""
    target_name = await require_city(db, target)
    source_name = await require_city(db, source) if city_key(source) else ""
    to = city_key(target_name)
    if to == city_key(source_name):
        raise BadRequestException("Pick a different city to copy from.")
    changed = 0
    for collection in ("services", "combo_offers"):
        async for item in db[collection].find({"is_deleted": {"$ne": True}}):
            offered = offered_in(item, source_name)
            if not offered and not primary_listed(item):
                continue
            seen = localized(item, source_name)
            row = {
                "available": offered,
                **{f: seen.get(f) if seen.get(f) is not None else _EMPTY.get(f) for f in PRICE_FIELDS},
                "prepaid_only": bool(seen.get("prepaid_only")),
            }
            # The source city's OWN lists come along (a source that follows primary has none to give, and a list the
            # target already keeps for itself is not wiped by a price copy).
            existing = (item.get("city_pricing") or {}).get(to) or {}
            mine = (item.get("city_pricing") or {}).get(city_key(source_name)) or {} if city_key(source_name) else {}
            for f in LIST_FIELDS:
                value = mine.get(f) if isinstance(mine.get(f), list) else existing.get(f)
                if isinstance(value, list):
                    row[f] = list(value)
            if isinstance(row.get("include_item_ids"), list):
                row["description"] = (mine.get("description") if isinstance(mine.get("include_item_ids"), list) else existing.get("description")) or ""
            if row == (item.get("city_pricing") or {}).get(to):
                continue
            await db[collection].update_one(
                {"_id": item["_id"]}, {"$set": {f"city_pricing.{to}": row, "updated_at": datetime.now(timezone.utc)}},
            )
            changed += 1
    return {"city": target_name, "source": source_name, "changed": changed}


class CityCatalogue:
    """The service repository as one city sells it: reads come back with that city's prices and without the services it
    doesn't offer. `city` is set by the caller ("" = primary prices); everything else passes straight through."""

    def __init__(self, repo):
        self._repo = repo
        self.city = ""

    async def find_by_id(self, *args, **kwargs):
        item = await self._repo.find_by_id(*args, **kwargs)
        return localized(item, self.city) if item and offered_in(item, self.city) else None

    async def find_all_no_paginate(self, *args, **kwargs):
        return for_city(await self._repo.find_all_no_paginate(*args, **kwargs), self.city)

    def __getattr__(self, name):
        return getattr(self._repo, name)
