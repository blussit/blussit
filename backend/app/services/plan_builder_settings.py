"""Admin-editable settings of the plan builder (founder 2026-12-18).

Stored as ONE admin setting, key `plan_builder`, written through
SettingRepository so `settings_history` records who changed what:

  plan_discount_tiers  [{min_washes, percent}] — the more washes a customer
                       puts in their plan, the bigger the discount. The
                       highest tier whose min_washes is reached applies.
  plan_discount_tiers_by_city  {city_key: [tiers]} — a city's OWN tiers
                       (founder 2026-12-18: the discount is set per city); a
                       city with no entry follows plan_discount_tiers.
  fixed_plans_open     False (default) = the old fixed plans are not sold any
                       more: the public list is empty and new fixed-plan
                       purchases / manager offers are refused. Renewals,
                       auto-pay, upgrades, redemption and the admin screens
                       of existing passes are untouched.

Reads are cached per process for CACHE_SECONDS; the setters reset the cache.
"""
import logging
import time

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.exceptions import BadRequestException
from app.repositories.content_repository import SettingRepository
from app.services.city_pricing import city_key

logger = logging.getLogger(__name__)

SETTING_KEY = "plan_builder"
CACHE_SECONDS = 30.0
MAX_PER_SERVICE = 30
MAX_TIERS = 10
MAX_PERCENT = 90
DEFAULT_TIERS: list[dict] = [
    {"min_washes": 4, "percent": 5},
    {"min_washes": 8, "percent": 10},
    {"min_washes": 12, "percent": 15},
]
FIXED_PLANS_CLOSED_MESSAGE = "Fixed plans aren't sold any more — build your own plan instead."

_cache: dict[str, tuple[float, dict]] = {}


def reset_cache() -> None:
    _cache.clear()


def clean_tiers(raw) -> list[dict]:
    """Whole numbers only; min_washes strictly increasing from 1..MAX, percent
    0..90 and never lower than the tier before it (more washes never earn a
    smaller discount). An empty list means no discount at all."""
    if raw is None or not isinstance(raw, (list, tuple)):
        raise BadRequestException("Send the discount tiers as a list.")
    if len(raw) > MAX_TIERS:
        raise BadRequestException(f"At most {MAX_TIERS} discount tiers.")
    out: list[dict] = []
    for row in raw:
        row = row if isinstance(row, dict) else getattr(row, "model_dump", lambda: {})()
        try:
            washes, percent = int(row.get("min_washes")), int(row.get("percent"))
        except (TypeError, ValueError):
            raise BadRequestException("Each tier needs a number of washes and a percent.") from None
        if washes < 1 or washes > MAX_PER_SERVICE * 8:
            raise BadRequestException("Washes in a tier must be 1 or more.")
        if percent < 0 or percent > MAX_PERCENT:
            raise BadRequestException(f"A discount can be 0 to {MAX_PERCENT}%.")
        out.append({"min_washes": washes, "percent": percent})
    for before, after in zip(out, out[1:]):
        if after["min_washes"] <= before["min_washes"]:
            raise BadRequestException("Tiers must go up in washes — each one needs more washes than the one before.")
        if after["percent"] < before["percent"]:
            raise BadRequestException("A bigger plan can't get a smaller discount.")
    return out


async def _value(db: AsyncIOMotorDatabase) -> dict:
    hit = _cache.get(db.name)
    now = time.monotonic()
    if hit and hit[0] > now:
        return hit[1]
    doc = await db["settings"].find_one({"key": SETTING_KEY}, {"value": 1})
    value = dict((doc or {}).get("value") or {})
    _cache[db.name] = (now + CACHE_SECONDS, value)
    return value


async def get_default_tiers(db: AsyncIOMotorDatabase) -> list[dict]:
    stored = (await _value(db)).get("plan_discount_tiers")
    return [dict(t) for t in DEFAULT_TIERS] if stored is None else clean_tiers(stored)


async def get_tiers_by_city(db: AsyncIOMotorDatabase) -> dict[str, list[dict]]:
    """Only the cities that have their own tiers, keyed by city_key."""
    stored = (await _value(db)).get("plan_discount_tiers_by_city") or {}
    return {key: clean_tiers(rows) for key, rows in stored.items() if isinstance(rows, list)}


async def get_tiers(db: AsyncIOMotorDatabase, city: str | None = None) -> list[dict]:
    """The tiers that apply in `city`: its own when it has them, else the default."""
    key = city_key(city)
    if key:
        own = (await get_tiers_by_city(db)).get(key)
        if own is not None:
            return own
    return await get_default_tiers(db)


async def fixed_plans_open(db: AsyncIOMotorDatabase) -> bool:
    try:
        return (await _value(db)).get("fixed_plans_open") is True
    except Exception:  # noqa: BLE001 — fail closed: a blip must not reopen the old plans
        logger.warning("Could not read the fixed-plans switch — treating it as closed", exc_info=True)
        return False


async def require_fixed_plans_open(db: AsyncIOMotorDatabase) -> None:
    if not await fixed_plans_open(db):
        raise BadRequestException(FIXED_PLANS_CLOSED_MESSAGE)


async def read_all(db: AsyncIOMotorDatabase) -> dict:
    return {
        "plan_discount_tiers": await get_default_tiers(db),
        "plan_discount_tiers_by_city": await get_tiers_by_city(db),
        "fixed_plans_open": await fixed_plans_open(db),
    }


async def save(
    db: AsyncIOMotorDatabase, *, tiers=None, tiers_by_city: dict | None = None, fixed_open: bool | None = None,
    actor_id: str | None = None,
) -> dict:
    """Change any of the settings; the others stay as they were.
    `tiers_by_city`: {city: tiers} sets that city's own tiers, {city: None}
    puts it back on the default. Cities not named are left alone."""
    value = dict((await db["settings"].find_one({"key": SETTING_KEY}, {"value": 1}) or {}).get("value") or {})
    if tiers is not None:
        value["plan_discount_tiers"] = clean_tiers(tiers)
    if tiers_by_city is not None:
        by_city = {k: v for k, v in dict(value.get("plan_discount_tiers_by_city") or {}).items() if isinstance(v, list)}
        for name, rows in tiers_by_city.items():
            key = city_key(name).replace("$", "")
            if not key:
                raise BadRequestException("Name the city these tiers are for.")
            if rows is None:
                by_city.pop(key, None)
            else:
                by_city[key] = clean_tiers(rows)
        value["plan_discount_tiers_by_city"] = by_city
    if fixed_open is not None:
        value["fixed_plans_open"] = bool(fixed_open)
    await SettingRepository(db).upsert(SETTING_KEY, value, "Plan builder: discount tiers (default and per city) and fixed-plan sales switch", updated_by=actor_id)
    reset_cache()
    return await read_all(db)


def discount_for(tiers: list[dict], washes: int) -> tuple[int, dict | None]:
    """(percent that applies, the next tier up or None) for this many washes."""
    percent = 0
    nxt: dict | None = None
    for tier in sorted(tiers, key=lambda t: t["min_washes"]):
        if washes >= tier["min_washes"]:
            percent = tier["percent"]
        elif nxt is None:
            nxt = tier
    return percent, nxt
