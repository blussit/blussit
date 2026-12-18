"""The Shop's "Live" switch (founder 2026-12-18).

Default OFF — a fresh platform starts with the shop offline so the admin can
fill in products, prices, banners and offers first, then go live in one click.
While it is off, customers and guests get a Coming Soon page and the public
storefront API answers empty lists / 403 `SHOP_OFFLINE`. The admin (and a
supervisor holding a shop section) sees and does everything as if it were
live. Nothing is deleted or hidden in the data — going live changes only who
may see it.

Never gated, live or not: a customer reading or cancelling an order they
already placed, its invoice, payment webhooks and refunds, and the admin's own
routes.

Stored as the admin setting `shop_switch` {shop_live} through SettingRepository
(so `settings_history` records who flipped it and when). Reads are cached per
process for `CACHE_SECONDS` and fail CLOSED (offline) on any error.
"""
import logging
import time
from typing import Optional

from fastapi import Depends
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, get_db, get_optional_user
from app.core.exceptions import ForbiddenException

logger = logging.getLogger(__name__)

SETTING_KEY = "shop_switch"
CACHE_SECONDS = 15.0
OFF_MESSAGE = "The shop is opening soon."

_cache: dict[str, tuple[float, bool]] = {}


class ShopOfflineException(ForbiddenException):
    error_code = "SHOP_OFFLINE"

    def __init__(self, message: str = OFF_MESSAGE, details: dict | None = None):
        super().__init__(message, details)


def reset_cache() -> None:
    _cache.clear()


async def shop_live(db: AsyncIOMotorDatabase) -> bool:
    key = db.name
    hit = _cache.get(key)
    now = time.monotonic()
    if hit and hit[0] > now:
        return hit[1]
    try:
        doc = await db["settings"].find_one({"key": SETTING_KEY}, {"value": 1})
        value = bool(((doc or {}).get("value") or {}).get("shop_live") is True)
    except Exception:  # noqa: BLE001 - fail closed: a blip must not open an unfinished shop
        logger.warning("Could not read the shop switch — treating it as offline", exc_info=True)
        return False
    _cache[key] = (now + CACHE_SECONDS, value)
    return value


async def set_shop_live(db: AsyncIOMotorDatabase, live: bool, actor_id: str | None) -> bool:
    from app.repositories.content_repository import SettingRepository

    await SettingRepository(db).upsert(
        SETTING_KEY, {"shop_live": bool(live)}, "Shop live switch (customers see the shop only while on)", updated_by=actor_id,
    )
    reset_cache()
    return bool(live)


def sees_offline_shop(user: Optional[CurrentUser]) -> bool:
    """Who may use the shop while it is offline: the admin, and a supervisor
    holding any shop section (same sections that gate the Shop admin routes)."""
    if not user:
        return False
    if user.role == "admin":
        return True
    if user.role == "supervisor":
        perms = user.permissions or {}
        return any((perms.get(s) or {}).get("view") for s in ("shop_orders", "shop_inventory"))
    return False


async def shop_open_for(db: AsyncIOMotorDatabase, user: Optional[CurrentUser]) -> bool:
    return sees_offline_shop(user) or await shop_live(db)


async def require_shop_open(
    db: AsyncIOMotorDatabase = Depends(get_db), current_user: Optional[CurrentUser] = Depends(get_optional_user),
) -> None:
    """Dependency for shop routes that must refuse while the shop is offline."""
    if not await shop_open_for(db, current_user):
        raise ShopOfflineException()


async def shop_open_flag(
    db: AsyncIOMotorDatabase = Depends(get_db), current_user: Optional[CurrentUser] = Depends(get_optional_user),
) -> bool:
    """Dependency for public list reads: True = serve normally, False = answer empty."""
    return await shop_open_for(db, current_user)
