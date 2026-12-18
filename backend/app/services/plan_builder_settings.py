"""Admin-editable settings of the plan builder (founder 2026-12-18).

Stored as ONE admin setting, key `plan_builder`, written through
SettingRepository so `settings_history` records who changed what:

  plan_discount_tiers  [{min_washes, percent}] — the more washes a customer
                       puts in their plan, the bigger the discount. The
                       highest tier whose min_washes is reached applies.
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


async def get_tiers(db: AsyncIOMotorDatabase) -> list[dict]:
    value = await _value(db)
    stored = value.get("plan_discount_tiers")
    return [dict(t) for t in DEFAULT_TIERS] if stored is None else clean_tiers(stored)


async def fixed_plans_open(db: AsyncIOMotorDatabase) -> bool:
    try:
        return (await _value(db)).get("fixed_plans_open") is True
    except Exception:  # noqa: BLE001 — fail closed: a blip must not reopen the old plans
        logger.warning("Could not read the fixed-plans switch — treating it as closed", exc_info=True)
        return False


async def require_fixed_plans_open(db: AsyncIOMotorDatabase) -> None:
    if not await fixed_plans_open(db):
        raise BadRequestException(FIXED_PLANS_CLOSED_MESSAGE)


async def save(db: AsyncIOMotorDatabase, *, tiers=None, fixed_open: bool | None = None, actor_id: str | None = None) -> dict:
    """Change one or both settings; the other stays as it was."""
    value = dict((await db["settings"].find_one({"key": SETTING_KEY}, {"value": 1}) or {}).get("value") or {})
    if tiers is not None:
        value["plan_discount_tiers"] = clean_tiers(tiers)
    if fixed_open is not None:
        value["fixed_plans_open"] = bool(fixed_open)
    await SettingRepository(db).upsert(SETTING_KEY, value, "Plan builder: discount tiers and fixed-plan sales switch", updated_by=actor_id)
    reset_cache()
    return {"plan_discount_tiers": await get_tiers(db), "fixed_plans_open": await fixed_plans_open(db)}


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
