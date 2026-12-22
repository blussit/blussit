"""Which centers a report / price edit may cover for THIS caller (12-22, KPI audit K3).

One rule for every KPI, finance and pricing route, so a supervisor limited to one center can never read or change another
center's numbers just by passing its id (or by passing nothing and getting the whole company):

  admin / unrestricted supervisor   everything, optionally narrowed by the Center / City selector
  restricted supervisor             only their `center_scope`; asking for a center outside it is a 404 (it must not even
                                    confirm the center exists); asking for nothing means "all MY centers"
  manager                           always exactly their own center, whatever was passed

`None` means "no restriction" (every center); a list — even an empty one — means exactly those centers.
"""
from __future__ import annotations

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser
from app.core.exceptions import BadRequestException, ForbiddenException, NotFoundException
from app.models.enums import UserRole
from app.services.city_pricing import city_key


def scope_ids(user: CurrentUser) -> list[str] | None:
    """The centers this caller may see money / KPIs for: None = all."""
    if user.role == UserRole.ADMIN.value:
        return None
    if user.role == UserRole.SUPERVISOR.value:
        scope = user.center_scope
        return None if scope is None else [str(c) for c in scope]
    if user.role == UserRole.MANAGER.value:
        return [user.service_center_id] if user.service_center_id else []
    return []


def is_restricted(user: CurrentUser) -> bool:
    return scope_ids(user) is not None


async def centers_of_city(db: AsyncIOMotorDatabase, city: str, *, management_only: bool = False) -> list[str]:
    """Ids of the working centers whose management city, or (unless `management_only`) one of whose covered
    (customer-facing) cities, is `city`. A price sheet is keyed by the MANAGEMENT city, a report's City selector may use either."""
    key = city_key(city)
    if not key:
        return []
    out: list[str] = []
    async for c in db.service_centers.find({"is_deleted": {"$ne": True}}, {"location": 1}):
        loc = c.get("location") or {}
        names = [loc.get("city"), *([] if management_only else (loc.get("covered_cities") or []))]
        if any(city_key(n) == key for n in names if n):
            out.append(str(c["_id"]))
    return out


async def resolve_selection(
    db: AsyncIOMotorDatabase, user: CurrentUser, center_id: str | None = None, city: str | None = None, *, allow_multi: bool = True,
) -> list[str] | None:
    """The center ids a report should cover for this caller and this Center / City selection.

    `allow_multi=False` is for reports that can only take ONE center (explorer, reconciliation, discounts…): a restricted
    caller who named none must pick one (400) instead of getting every center, and a city must resolve to one center.
    """
    scope = scope_ids(user)
    requested: list[str] | None = None
    if center_id:
        requested = [str(center_id)]
    elif city:
        requested = await centers_of_city(db, city)
        if not requested:
            raise NotFoundException("Not found")
    if user.role == UserRole.MANAGER.value:
        own = scope or []
        if requested is not None and any(r not in own for r in requested):
            raise ForbiddenException("You don't have access to this service center")
        return own
    if scope is None:  # admin / unrestricted supervisor
        chosen = requested
    elif requested is None:
        chosen = scope
    else:
        chosen = [r for r in requested if r in scope]
        if center_id and not chosen:
            raise NotFoundException("Not found")
        if city and not chosen:
            raise NotFoundException("Not found")
    if not allow_multi and chosen is not None and len(chosen) != 1:
        if scope is not None and requested is None:
            raise BadRequestException("Pick one of your service centers for this report.")
        if chosen:
            raise BadRequestException("This report covers one service center at a time — pick a center.")
    return chosen


async def ensure_city_in_scope(db: AsyncIOMotorDatabase, user: CurrentUser, city: str) -> None:
    """A price sheet belongs to a CITY, the city of the centers that serve it. A restricted supervisor may edit it only when
    at least one center of that city is in their scope (404 otherwise — no confirmation that the city exists)."""
    scope = scope_ids(user)
    if scope is None:
        return
    owning = await centers_of_city(db, city, management_only=True)
    if not owning or not any(c in scope for c in owning):
        raise NotFoundException("Not found")
