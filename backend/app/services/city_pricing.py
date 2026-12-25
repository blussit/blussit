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

from app.core import cache
from app.core.cache_namespaces import NS_CENTERS, bump_catalogue
from app.core.config import settings
from app.core.exceptions import BadRequestException

PRICE_FIELDS = ("price", "discounted_price", "original_price", "vehicle_type_prices", "vehicle_type_discounted_prices", "vehicle_type_original_prices")
_EMPTY = {"vehicle_type_prices": {}, "vehicle_type_discounted_prices": {}, "vehicle_type_original_prices": {}}
# Retention: a price copy / rename keeps the sheets it replaced for recovery — only the most recent few per city.
BACKUP_KEEP = 5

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


# ---------------------------------------------------------------------------
# One center, many customer-facing cities
#
# A center may cover several cities that customers know by different names ("Delhi/NCR" is ONE center that serves
# Delhi, Noida, Gurugram ...). `location.city` stays the MANAGEMENT city: the key of the center's price sheets, of the
# city discount tiers and of the admin city views. `location.covered_cities` are the names CUSTOMERS pick and see; a
# center with none shows its own city (nothing changes until an admin lists some). The management name is never shown
# to customers once covered cities exist.
# ---------------------------------------------------------------------------

def clean_city_names(names: Any) -> list[str]:
    """A list of city names as stored: trimmed, single-spaced, no duplicates (by city_key), order kept."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in names or []:
        name = " ".join(str(raw or "").split())
        key = city_key(name)
        if key and key not in seen:
            seen.add(key)
            out.append(name)
    return out


def covered_cities(center: Optional[dict]) -> list[str]:
    """The cities an admin listed as covered by this center (may be empty)."""
    return clean_city_names(((center or {}).get("location") or {}).get("covered_cities"))


def display_cities(center: Optional[dict]) -> list[str]:
    """The city names customers see for this center: its covered cities, else its own city."""
    own = " ".join(center_city(center).split())
    return covered_cities(center) or ([own] if own else [])


def display_city_for(center: Optional[dict], selected_city: Any = None, address: Optional[dict] = None) -> str:
    """The city a customer is told the booking is in (confirmation messages, the booking page). Two cases:

    (i)  the customer picked a city this center covers -> exactly that city, whatever city the pin is physically in
         (picked Noida, pin in Gurugram, one Delhi/NCR center: still "Noida");
    (ii) no pick, or a pick this center does not cover (the location belongs to ANOTHER center) -> the right city for
         the location: the center's covered city that matches the address's own city, else the center's only covered
         city, else the address's own city text, else the center's first covered city, else its own city.

    Never the management name of a center that lists covered cities."""
    shown = display_cities(center)
    pick = city_key(selected_city)
    if pick:
        for name in shown:
            if city_key(name) == pick:
                return name
    where = city_key((address or {}).get("city"))
    if where:
        for name in shown:
            if city_key(name) == where:
                return name
    # An old combined tag ("Noida/Greater Noida") names the cities itself: the first one this center shows.
    for part in city_tag_parts(selected_city) if len(city_tag_parts(selected_city)) > 1 else []:
        for name in shown:
            if city_key(name) == city_key(part):
                return name
    covered = covered_cities(center)
    if len(covered) == 1:
        return covered[0]
    own_text = " ".join(str((address or {}).get("city") or "").split())
    if covered and own_text and own_text != "—":
        return own_text
    return shown[0] if shown else ""


def booking_display_city(booking: dict, center: Optional[dict] = None) -> str:
    """The city a booking is shown under to the CUSTOMER at read time: what it was told at booking time, else worked
    out from its serving center and address (so an old booking filed under a combined management name never shows
    that name). Nothing is written."""
    stored = " ".join(str((booking or {}).get("display_city") or "").split())
    if stored:
        return stored
    return display_city_for(center, (booking or {}).get("service_city"), (booking or {}).get("address_snapshot"))


async def _active_centers(db: AsyncIOMotorDatabase) -> list[dict]:
    return await db.service_centers.find(
        {"is_deleted": {"$ne": True}, "is_active": {"$ne": False}}, {"location": 1, "name": 1},
    ).to_list(500)


async def public_cities(db: AsyncIOMotorDatabase) -> list[str]:
    """The cities customers can pick: every working center's display cities (its covered cities, else its own city),
    each spelt as the first center spells it, sorted."""
    async def compute():
        names: dict[str, str] = {}
        for center in await _active_centers(db):
            for name in display_cities(center):
                names.setdefault(city_key(name), name)
        return sorted(names.values())

    return await cache.cached(NS_CENTERS, "public_cities", settings.CACHE_TTL_CENTERS_SECONDS, compute)


# ---------------------------------------------------------------------------
# Legacy combined city tags ("Noida/Greater Noida")
#
# Before a center listed its covered cities, one center was tagged with ONE management name that joined several city
# names. Customers, leads, chats, addresses and bookings still carry that text. It is read as ALL of its parts: such a
# record shows under "Noida" AND under "Greater Noida" (when those are cities customers can pick). Matching happens
# when data is read — stored tags are never rewritten (a deploy never touches admin data).
# ---------------------------------------------------------------------------

import re as _re

_TAG_SPLIT = _re.compile(r"\s*(?:/|,|&|\+|\band\b)\s*", _re.IGNORECASE)


def city_tag_parts(tag: Any) -> list[str]:
    """The city names joined in a tag, trimmed and de-duplicated ("Noida/Greater Noida" -> [Noida, Greater Noida]).
    A plain one-city tag is its own single part."""
    text = " ".join(str(tag or "").split())
    if not text:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for part in _TAG_SPLIT.split(text):
        name = part.strip()
        key = city_key(name)
        if key and key not in seen:
            seen.add(key)
            out.append(name)
    return out


def legacy_city_parts(tag: Any, public_names: Iterable[str]) -> list[str]:
    """The parts of a combined tag that are cities customers can pick now, spelt as the public list spells them
    (order of the tag). A tag that already IS a public city gives just that city; a part nobody serves is ignored;
    [] = nothing in it is a pickable city."""
    public = {city_key(n): n for n in public_names if city_key(n)}
    whole = public.get(city_key(tag))
    if whole:
        return [whole]
    return [public[city_key(p)] for p in city_tag_parts(tag) if city_key(p) in public]


def city_tag_matches(tag: Any, city: Any) -> bool:
    """Does a stored city tag count under this city? Exactly, or as one part of a combined legacy tag."""
    want = city_key(city)
    if not want:
        return False
    if city_key(tag) == want:
        return True
    return any(city_key(p) == want for p in city_tag_parts(tag))


async def matching_city_tags(db: AsyncIOMotorDatabase, collection: str, field: str, city: Any, query: Optional[dict] = None) -> list[str]:
    """Every stored value of `collection.field` that counts under `city`: the city itself plus each combined legacy tag
    that lists it. A list of exact values (`{field: {"$in": [...]}}`) so the field's index still serves the filter;
    `distinct` reads the index, and combined tags are a handful."""
    base = " ".join(str(city or "").split())
    if not base:
        return []
    found = [base]
    try:
        values = await db[collection].distinct(field, {field: {"$regex": r"[/,&+]|\band\b", "$options": "i"}, **(query or {})})
    except Exception:  # noqa: BLE001 — a filter must never fail because the tag scan did
        return found
    for value in values:
        if isinstance(value, str) and value not in found and city_tag_matches(value, base):
            found.append(value)
    return found


def city_tag_regex(city: Any) -> str:
    """A case-insensitive regex matching the city itself or a combined tag that lists it (for filters that already use
    regexes, such as campaign audiences)."""
    name = " ".join(str(city or "").split())
    if not name:
        return ""
    escaped = _re.escape(name)
    return rf"^\s*(?:.*[/,&+]\s*)?{escaped}\s*(?:[/,&+].*)?$"


async def resolve_city(db: AsyncIOMotorDatabase, name: Any, *, fuzzy: bool = False) -> Optional[dict]:
    """What a city name a customer gave (or a management city an old client still sends) means:
    {"display": the customer-facing spelling, "pricing_city": the center's own city (its price-sheet key),
     "center_ids": every working center that covers it}. None = not served. A name that is the management city of a
    center with covered cities still resolves (old profiles and links); `display` is then that city as given.
    `fuzzy`: tolerate a typo ("Gurgaon"-style slips) — for chat input only. When two centers cover one name the one
    whose own city IS that name wins `pricing_city`, else the first."""
    key = city_key(name)
    if not key:
        return None
    centers = await _active_centers(db)

    def hits(wanted: str) -> list[tuple[dict, str]]:
        found = []
        for center in centers:
            own = center_city(center)
            spelt = next((n for n in display_cities(center) if city_key(n) == wanted), None)
            if spelt is None and city_key(own) == wanted:
                spelt = " ".join(own.split())
            if spelt is not None:
                found.append((center, spelt))
        return found

    matched = hits(key)
    if not matched:
        # An old name of a renamed center (a saved city, an old link, an old browser): it still means that center.
        # Only when nobody lists the name today — a name another center now uses always wins.
        for center in centers:
            for old in ((center.get("location") or {}).get("previous_cities") or []):
                if city_key(old) == key:
                    matched.append((center, " ".join(str(old).split())))
                    break
    if not matched and fuzzy:
        import difflib

        pool = {city_key(n): n for c in centers for n in [*display_cities(c), center_city(c)] if city_key(n)}
        close = difflib.get_close_matches(key, list(pool), n=1, cutoff=0.8)
        matched = hits(close[0]) if close else []
    if not matched:
        return None
    own_first = next((c for c, _ in matched if city_key(center_city(c)) == city_key(matched[0][1])), matched[0][0])
    return {
        "display": matched[0][1],
        "pricing_city": " ".join(center_city(own_first).split()),
        "center_ids": [str(c["_id"]) for c, _ in matched],
    }


async def pricing_city(db: AsyncIOMotorDatabase, name: Any) -> str:
    """The city whose price sheet a customer's city name means ("Noida" -> "Delhi/NCR"); "" = not a served city
    (primary prices). Accepts a display city or a management city."""
    found = await resolve_city(db, name)
    return found["pricing_city"] if found else ""


async def price_city_of(db: AsyncIOMotorDatabase, name: Any) -> str:
    """The city to read price sheets for when a CLIENT names a city: a customer-facing name ("Noida") becomes its
    center's pricing city ("Delhi/NCR"); anything we don't recognise is passed through untouched (a sheet may
    still exist for it, and an unknown name simply means primary prices)."""
    if not city_key(name):
        return ""
    return await pricing_city(db, name) or str(name)


async def city_phrase(db: AsyncIOMotorDatabase, pricing_city_name: str) -> str:
    """How a refusal names a city to a CUSTOMER: the city itself, or "your city" when that is the management name of a
    center that covers named cities (Delhi/NCR is never said out loud)."""
    key = city_key(pricing_city_name)
    if not key:
        return str(pricing_city_name or "")
    for center in await _active_centers(db):
        if city_key(center_city(center)) == key and covered_cities(center):
            return "your city"
    return str(pricing_city_name)


async def require_city(db: AsyncIOMotorDatabase, name: str) -> str:
    """The served city this names, spelt as its center spells it."""
    match = next((c for c in await served_cities(db) if city_key(c) == city_key(name)), None)
    if not match:
        raise BadRequestException("Pick a city with a working service center.")
    return match


async def _source_city(db: AsyncIOMotorDatabase, name: str) -> str:
    """The city a copy reads from: a served city, or an UNUSED list (a price list no center files under any more — a
    renamed or removed city), spelt as stored. Anything else has no list to copy."""
    key = city_key(name)
    served = next((c for c in await served_cities(db) if city_key(c) == key), None)
    if served:
        return served
    from app.services.city_rename_service import unused_lists

    unused = next((u for u in await unused_lists(db) if u["key"] == key), None)
    if unused:
        return unused["city"]
    raise BadRequestException("Pick a city that has a price list.")


async def copy_city(db: AsyncIOMotorDatabase, source: str, target: str) -> dict:
    """Give `target` its own copy of what `source` sells ("" = the primary list): availability, prices per car type and
    Cash On Service, written out in full, so a later change to the source never moves the target. Done once for a new
    city, then edited by hand.

    A service sold only in chosen cities that the source doesn't sell is left as the target has it: copying must
    never delete something the target city added for itself."""
    target_name = await require_city(db, target)
    source_name = await _source_city(db, source) if city_key(source) else ""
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
            update: dict[str, Any] = {"$set": {f"city_pricing.{to}": row, "updated_at": datetime.now(timezone.utc)}}
            if existing:
                # The list this copy replaces is kept (recovery tool: a copy never destroys what was there).
                update["$push"] = {f"city_pricing_backup.{to}": {"$each": [{"at": datetime.now(timezone.utc), "replaced_by_copy_of": source_name or "primary", "sheet": existing}], "$slice": -BACKUP_KEEP}}
            await db[collection].update_one({"_id": item["_id"]}, update)
            changed += 1
    if changed:
        await bump_catalogue()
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
