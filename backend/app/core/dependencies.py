"""
Reusable FastAPI dependencies: database access, current-user resolution
from JWT, role-based access guards, and common pagination/query params.
"""
import re
from typing import Optional

from fastapi import Depends, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from motor.motor_asyncio import AsyncIOMotorDatabase
from bson import ObjectId
from bson.errors import InvalidId

from app.core.authz import account_switched_off
from app.core.config import settings
from app.core.database import get_database
from app.core.exceptions import ForbiddenException, UnauthorizedException, ValidationException
from app.core.metrics import note_actor
from app.core.security import decode_token
from app.models.enums import UserRole

bearer_scheme = HTTPBearer(auto_error=False)


def get_db() -> AsyncIOMotorDatabase:
    return get_database()


class CurrentUser:
    def __init__(
        self,
        id: str,
        role: str,
        email: Optional[str] = None,
        phone: Optional[str] = None,
        service_center_id: Optional[str] = None,
        permissions: Optional[dict] = None,
        center_scope: Optional[list] = None,
    ):
        self.id = id
        self.role = role
        self.email = email
        self.phone = phone
        self.service_center_id = service_center_id
        # Only meaningful for role == "supervisor" (app.core.permissions) —
        # always the live DB value, never a token claim, same as role/center.
        self.permissions = permissions
        # None = every service center; a list narrows CENTER_SCOPED_SECTIONS
        # (app.core.permissions.allowed_center_ids). Supervisor-only, same
        # freshness rule as permissions.
        self.center_scope = center_scope


_AUTH_PROJECTION = {
    "role": 1, "email": 1, "phone": 1, "status": 1, "is_deleted": 1, "token_version": 1,
    "service_center_id": 1, "permissions": 1, "center_scope": 1,
}


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> CurrentUser:
    if credentials is None:
        raise UnauthorizedException("Missing authentication token")
    return await resolve_access_token(credentials.credentials)


async def resolve_access_token(token: str) -> CurrentUser:
    """Access token -> the CURRENT user record. Shared by every REST route
    (get_current_user) and the WebSocket endpoint, so both enforce the same
    revocation rules: deleted / suspended / inactive accounts
    (authz.account_switched_off), token_version (logout,
    password change/reset), and any change of role or center since the
    token was minted. Role and center always come from the DB row, never
    from the token's claims."""
    try:
        payload = decode_token(token)
    except ValueError as exc:
        raise UnauthorizedException(str(exc)) from exc

    if payload.get("type") != "access":
        raise UnauthorizedException("Invalid token type")

    user_id = payload.get("sub")
    if not isinstance(user_id, str):
        raise UnauthorizedException("Invalid token subject")
    try:
        # Only the fields this function and CurrentUser use — the full user row carries
        # KYC, location and wallet-adjacent fields that are dead weight on EVERY request.
        user = await get_database().users.find_one({"_id": ObjectId(user_id)}, _AUTH_PROJECTION)
    except (InvalidId, TypeError):
        raise UnauthorizedException("Invalid token subject") from None
    if not user or user.get("is_deleted") or account_switched_off(user):
        raise UnauthorizedException("Your account is no longer active")
    if payload.get("tv", 0) != user.get("token_version", 0):
        raise UnauthorizedException("Session expired — please log in again.")
    if payload.get("role") != user.get("role"):
        raise UnauthorizedException("Session permissions changed — please log in again.")
    if payload.get("service_center_id") != user.get("service_center_id"):
        raise UnauthorizedException("Session scope changed — please log in again.")

    note_actor(user_id, user["role"])
    return CurrentUser(
        id=user_id,
        role=user["role"],
        email=user.get("email"),
        phone=user.get("phone"),
        service_center_id=user.get("service_center_id"),
        permissions=user.get("permissions"),
        center_scope=user.get("center_scope"),
    )


async def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> CurrentUser | None:
    """Who's calling, IF anyone — for routes that are genuinely public but
    can attach context when the caller happens to be signed in (e.g. a
    plan enquiry from a logged-in customer). A bad or expired token is
    treated as "not signed in" rather than an error: the route works either
    way, so failing it would only break the public case."""
    if credentials is None:
        return None
    try:
        return await get_current_user(credentials)
    except Exception:
        return None


async def get_catalogue_viewer(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> CurrentUser | None:
    """Who is reading a public catalogue endpoint, IF anyone. A stale token
    reads as anonymous — the landing page must never bounce a visitor with
    an old session to /login — EXCEPT when the caller explicitly asked for
    the switched-off rows (only admin screens do): then the 401 makes the
    app refresh its session and retry, instead of quietly getting the
    public view (no captain_fee) that the admin's next save would write
    back as "cleared"."""
    if credentials is None:
        return None
    try:
        return await resolve_access_token(credentials.credentials)
    except UnauthorizedException:
        if any(request.query_params.get(k, "").lower() in ("false", "0", "no", "off") for k in ("active_only", "featured_only")):
            raise
        return None


def is_catalogue_editor(user: CurrentUser | None) -> bool:
    """Admin/manager — the only callers a public catalogue endpoint shows
    switched-off rows (active_only=false) or internal fields (a service's
    captain_fee) to. Everyone else, signed in or not, gets the public view.
    A supervisor counts only with "services" view switched on for their
    account — not merely for holding the role (app.core.permissions)."""
    if not user:
        return False
    if user.role in (UserRole.ADMIN.value, UserRole.MANAGER.value):
        return True
    if user.role == UserRole.SUPERVISOR.value:
        return bool((user.permissions or {}).get("services", {}).get("view"))
    return False


def _a(role: str) -> str:
    return f"{'an' if role[:1] in 'aeiou' else 'a'} {role}"


def _who(roles: tuple[UserRole, ...]) -> str:
    names = [r.value for r in roles]
    if len(names) == 1:
        return _a(names[0])
    return f"{', '.join(_a(n) for n in names[:-1])} or {_a(names[-1])}"


def require_roles(*roles: UserRole):
    """Dependency factory enforcing RBAC on a route."""

    async def _checker(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        allowed = {r.value for r in roles}
        if current_user.role not in allowed:
            raise ForbiddenException(
                f"This action is only for {_who(roles)} account — you are signed in as {_a(current_user.role)}.",
                {"required_roles": sorted(allowed), "your_role": current_user.role},
            )
        return current_user

    return _checker


require_customer = require_roles(UserRole.CUSTOMER)
require_captain = require_roles(UserRole.CAPTAIN)
require_manager = require_roles(UserRole.MANAGER)
require_admin = require_roles(UserRole.ADMIN)
require_manager_or_admin = require_roles(UserRole.MANAGER, UserRole.ADMIN)
require_staff = require_roles(UserRole.CAPTAIN, UserRole.MANAGER, UserRole.ADMIN)
require_any = require_roles(UserRole.CUSTOMER, UserRole.CAPTAIN, UserRole.MANAGER, UserRole.ADMIN)


MAX_SKIP_ROWS = 200_000  # a 100,000-code coupon bundle is paged to its last page; a 1,000,000-row skip is refused
_SORT_FIELD = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,63}$")


class PaginationParams:
    def __init__(
        self,
        # Bounded: an absurd page made skip = (page-1)*page_size overflow
        # Mongo's 64-bit skip and answered 500. No list here is browsed
        # anywhere near 10,000 pages deep.
        page: int = Query(1, ge=1, le=10_000),
        page_size: int = Query(settings.DEFAULT_PAGE_SIZE, ge=1, le=settings.MAX_PAGE_SIZE),
        search: Optional[str] = Query(None),
        sort_by: str = Query("created_at"),
        sort_order: int = Query(-1, description="1 for ascending, -1 for descending"),
    ):
        # A deep skip is a collection scan: no screen is browsed 200,000 rows down — narrow the filters instead.
        if isinstance(page, int) and isinstance(page_size, int) and page * page_size > MAX_SKIP_ROWS:
            raise ValidationException("That page is too far down the list — narrow the filters or search instead.")
        # A field NAME, never an operator/expression ("$where", "a.$[x]"): it ends up as a Mongo sort key.
        if isinstance(sort_by, str) and not _SORT_FIELD.match(sort_by):
            raise ValidationException("Invalid sort field.")
        self.page = page
        self.page_size = page_size
        self.search = search
        self.sort_by = sort_by
        self.sort_order = 1 if sort_order == 1 else -1
