"""The platform's "Society Features" switch (founder 2026-11-27).

Default OFF. While it is off every society background job is skipped before it
touches the database, every society route answers 403 `SOCIETY_OFF`, and the
apps hide the society screens. Nothing is deleted or migrated — switching it
back on restores everything exactly as it was. What always works: the public
"bring Blussit to our society" request (society_leads), the admin's request
inbox, and this switch.

Stored as the admin setting `platform_features` {society_enabled}, written
through SettingRepository (so `settings_history` records who switched it and
when). Reads are cached per process for `CACHE_SECONDS` and fail CLOSED (off)
on any error, so a database blip can never wake the society jobs.
"""
import logging
import time

from fastapi import Depends
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import get_db
from app.core.exceptions import ForbiddenException

logger = logging.getLogger(__name__)

SETTING_KEY = "platform_features"
CACHE_SECONDS = 30.0
OFF_MESSAGE = "Society features are switched off. Ask the admin to turn them on."

_cache: dict[str, tuple[float, bool]] = {}


class SocietyOffException(ForbiddenException):
    error_code = "SOCIETY_OFF"

    def __init__(self, message: str = OFF_MESSAGE, details: dict | None = None):
        super().__init__(message, details)


def reset_cache() -> None:
    _cache.clear()


async def society_enabled(db: AsyncIOMotorDatabase) -> bool:
    key = db.name
    hit = _cache.get(key)
    now = time.monotonic()
    if hit and hit[0] > now:
        return hit[1]
    try:
        doc = await db["settings"].find_one({"key": SETTING_KEY}, {"value": 1})
        value = bool(((doc or {}).get("value") or {}).get("society_enabled") is True)
    except Exception:  # noqa: BLE001 - fail closed: a blip must not wake the society jobs
        logger.warning("Could not read the society switch — treating it as off", exc_info=True)
        return False
    _cache[key] = (now + CACHE_SECONDS, value)
    return value


async def set_society_enabled(db: AsyncIOMotorDatabase, enabled: bool, actor_id: str | None) -> bool:
    from app.repositories.content_repository import SettingRepository

    await SettingRepository(db).upsert(
        SETTING_KEY, {"society_enabled": bool(enabled)}, "Platform feature switches (society features on/off)", updated_by=actor_id,
    )
    reset_cache()
    if enabled:
        # Indexes are built once at boot; make sure they exist for a platform that booted while it was off.
        try:
            from app.repositories.society_repository import ensure_society_indexes

            await ensure_society_indexes(db)
        except Exception:  # noqa: BLE001 - the switch stands; the next boot builds them
            logger.warning("Society indexes could not be built on switch-on", exc_info=True)
    return bool(enabled)


async def require_society_on(db: AsyncIOMotorDatabase) -> None:
    if not await society_enabled(db):
        raise SocietyOffException()


async def society_must_be_on(db: AsyncIOMotorDatabase = Depends(get_db)) -> None:
    """Router-level dependency for every society route (see app/routes/v1/society_*)."""
    await require_society_on(db)
