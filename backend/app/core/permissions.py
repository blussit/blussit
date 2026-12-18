"""Supervisor RBAC (2026-12-17, widened same day): a 5th staff role,
admin-configurable per account. Unlike manager/captain, a supervisor's
access isn't implied by the role itself — it's whichever of these sections
admin switched on for them, each with its own view/edit (edit implies
view), optionally narrowed to specific service centers (see center_scope
below). Admin always has every section, unscoped; manager/captain/customer
never go through this module at all — their existing require_roles checks
are unchanged and untouched by it.

Covers every admin area the founder asked for EXCEPT staff/user-account
management (creating or editing other admin/manager/supervisor/captain
accounts, suspending, deleting) and the audit log — both stay strictly
admin-only by deliberate design: granting either would let a supervisor
escalate their own role/permissions, lock out other staff, or tamper with
the one trail that would catch it. Add a new key here plus the matching
route changes if a further section is ever asked for.
"""
from fastapi import Depends

from app.core.dependencies import CurrentUser, get_current_user
from app.core.exceptions import ForbiddenException, NotFoundException
from app.models.enums import UserRole

SUPERVISOR_SECTIONS: dict[str, str] = {
    "bookings": "Bookings",
    "shop_orders": "Shop Orders",
    "shop_inventory": "Shop Catalogue & Stock",
    "whatsapp": "WhatsApp",
    "service_centers": "Service Centers",
    "service_zones": "Service Zones",
    "services": "Services",
    "plans_societies": "Plans & Societies",
    "finance": "Finance",
    "customer_care": "Customer Care",
    "website": "Website",
    "reports": "Reports",
}

# Sections whose underlying data is tied to one service_center_id — a
# supervisor's center_scope (below) narrows these to only the centers
# they're allowed; every other section is center-agnostic (platform-wide
# the moment it's switched on at all) and ignores center_scope entirely.
CENTER_SCOPED_SECTIONS: frozenset[str] = frozenset({"bookings", "service_centers", "service_zones"})

MAX_CENTER_SCOPE = 50


def clean_center_scope(raw) -> list[str] | None:
    """None/absent/empty = every service center (same breadth an admin
    gets). A non-empty list narrows CENTER_SCOPED_SECTIONS to exactly those
    ids. Never trust shape straight from a client: dedupe, drop blanks,
    cap length, coerce to str — existence is checked by the caller (it
    already has a db handle; this module deliberately stays db-free)."""
    if not raw:
        return None
    seen: list[str] = []
    for item in raw:
        s = str(item).strip()
        if s and s not in seen:
            seen.append(s)
    if not seen:
        return None
    return seen[:MAX_CENTER_SCOPE]


def allowed_center_ids(current_user: CurrentUser) -> list[str] | None:
    """None = unrestricted (admin, or a supervisor never narrowed to
    specific centers). A list = exactly the centers this supervisor may
    see/act on for a CENTER_SCOPED_SECTIONS resource. Managers keep their
    own, separate, single-center mechanism (core/authz.py) — untouched."""
    if current_user.role != UserRole.SUPERVISOR.value:
        return None
    return current_user.center_scope


def ensure_center_in_scope(current_user: CurrentUser, service_center_id: str | None) -> None:
    """Gate for a single-object read/write in a CENTER_SCOPED_SECTIONS
    route (one booking, one service center, one zone): 404, never 403 — a
    center outside a restricted supervisor's scope must not even confirm
    the object exists, same reasoning as ensure_customer_in_scope."""
    allowed = allowed_center_ids(current_user)
    if allowed is not None and service_center_id not in allowed:
        raise NotFoundException("Not found")


def clean_permissions(raw: dict | None) -> dict[str, dict[str, bool]]:
    """Only known sections, only booleans, edit implies view — a client
    payload is never trusted straight into the database."""
    raw = raw or {}
    out: dict[str, dict[str, bool]] = {}
    for key in SUPERVISOR_SECTIONS:
        sheet = raw.get(key) or {}
        edit = bool(sheet.get("edit"))
        out[key] = {"view": bool(sheet.get("view")) or edit, "edit": edit}
    return out


def allow_section(section: str, action: str = "view"):
    """Dependency factory: admin always passes; a supervisor passes only
    with that section+action switched on for their account; every other
    role is refused. Use this ONLY on routes that admin should also reach —
    never in place of a manager/captain check, and never on a route that
    does something outside the named section (e.g. a combined endpoint)."""
    assert section in SUPERVISOR_SECTIONS, f"unknown permission section {section!r}"
    assert action in ("view", "edit")

    async def _checker(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if current_user.role == UserRole.ADMIN.value:
            return current_user
        if current_user.role == UserRole.SUPERVISOR.value and (current_user.permissions or {}).get(section, {}).get(action):
            return current_user
        raise ForbiddenException(
            f"You don't have {action} access to {SUPERVISOR_SECTIONS[section]}.",
            {"section": section, "action": action},
        )

    return _checker
