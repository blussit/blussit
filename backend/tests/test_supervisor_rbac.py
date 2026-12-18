"""Supervisor RBAC (2026-12-17, widened same day) — a 5th staff role whose
reach is whichever SUPERVISOR_SECTIONS admin switched on for that one
account, each with its own view/edit, optionally narrowed to specific
service centers (center_scope). 12 sections total: bookings, shop_orders,
shop_inventory, whatsapp, service_centers, service_zones, services,
plans_societies, finance, customer_care, website, reports. Admin always
passes every check, unscoped; manager/captain are refused the same as
before (allow_section only ever recognises admin and supervisor)."""
import pytest
from bson import ObjectId

from app.core.permissions import SUPERVISOR_SECTIONS, clean_center_scope, clean_permissions
from app.models.enums import UserRole
from tests.factories import make_captain, make_manager, make_service_center
from tests.test_whatsapp_campaigns import _auth, _client

pytestmark = pytest.mark.asyncio


async def _admin(db):
    admin = await db.users.find_one({"role": "admin"})
    return admin, _auth(str(admin["_id"]), "admin", None, admin.get("token_version", 0))


async def _supervisor(db, cleanup, permissions: dict, center_scope: list | None = None) -> tuple[str, dict]:
    """Inserted directly (not through the API) — this file's own tests
    cover the creation endpoint separately."""
    doc = {
        # The tail of the hex string (not the head — ObjectId's first 8 hex
        # chars are a timestamp, identical for calls within the same
        # second, which collided once tests started calling this twice
        # per test).
        "full_name": "Sam Supervisor", "phone": f"9{str(ObjectId())[-9:]}", "role": "supervisor",
        "status": "active", "is_deleted": False, "permissions": clean_permissions(permissions),
        "center_scope": center_scope, "token_version": 0,
    }
    res = await db.users.insert_one(doc)
    cleanup.append(("users", {"_id": res.inserted_id}))
    uid = str(res.inserted_id)
    return uid, _auth(uid, "supervisor", None, 0)


async def test_admin_can_create_a_supervisor_and_a_manager_cannot(db, cleanup):
    _, admin_h = await _admin(db)
    async with _client() as c:
        r = await c.post(
            "/api/v1/auth/staff",
            json={
                "full_name": "New Supervisor", "phone": "9123450001", "password": "a-strong-password-1",
                "role": "supervisor", "permissions": {"bookings": {"view": True, "edit": True}, "bogus_section": {"view": True}},
            },
            headers=admin_h,
        )
        assert r.status_code == 200, r.text
        body = r.json()["data"]
        assert body["role"] == "supervisor"
        assert body["permissions"] == {
            **{k: {"view": False, "edit": False} for k in SUPERVISOR_SECTIONS},
            "bookings": {"view": True, "edit": True},
        }
        cleanup.append(("users", {"_id": ObjectId(body["id"])}))

        center_id = await make_service_center(db)
        cleanup.append(("service_centers", {"_id": ObjectId(center_id)}))
        manager_id = await make_manager(db, center_id)
        cleanup.append(("users", {"_id": ObjectId(manager_id)}))
        manager_doc = await db.users.find_one({"_id": ObjectId(manager_id)})
        manager_h = _auth(manager_id, "manager", center_id, manager_doc.get("token_version", 0))
        refused = await c.post(
            "/api/v1/auth/staff",
            json={"full_name": "Sneaky", "phone": "9123450002", "password": "a-strong-password-1", "role": "supervisor"},
            headers=manager_h,
        )
        assert refused.status_code == 400 and "only create captain" in refused.json()["message"].lower()


async def test_supervisor_only_reaches_switched_on_sections(db, cleanup):
    uid, h = await _supervisor(db, cleanup, {"bookings": {"view": True}})
    async with _client() as c:
        assert (await c.get("/api/v1/bookings", headers=h)).status_code == 200
        assert (await c.get("/api/v1/bookings/recycle-bin", headers=h)).status_code == 200
        # No edit permission for bookings — a mutating action is refused.
        fake_id = str(ObjectId())
        edit_refused = await c.post(f"/api/v1/bookings/{fake_id}/delete", headers=h)
        assert edit_refused.status_code == 403
        # A totally different, never-switched-on section is refused outright.
        assert (await c.get("/api/v1/admin/shop/orders", headers=h)).status_code == 403
        assert (await c.get("/api/v1/whatsapp/crm/conversations", headers=h)).status_code == 403
        assert (await c.get("/api/v1/service-centers", headers=h)).status_code == 403


async def test_edit_implies_view_but_not_other_sections(db, cleanup):
    uid, h = await _supervisor(db, cleanup, {"shop_orders": {"edit": True}})
    async with _client() as c:
        assert (await c.get("/api/v1/admin/shop/orders", headers=h)).status_code == 200  # view implied by edit
        assert (await c.get("/api/v1/admin/shop/sales", headers=h)).status_code == 200
        # shop_inventory is a different section — untouched by shop_orders.
        assert (await c.get("/api/v1/admin/shop/products", headers=h)).status_code == 403
        assert (await c.get("/api/v1/admin/shop/categories", headers=h)).status_code == 403


async def test_whatsapp_section_covers_conversations_never_templates_or_settings(db, cleanup):
    uid, h = await _supervisor(db, cleanup, {"whatsapp": {"view": True, "edit": True}})
    async with _client() as c:
        assert (await c.get("/api/v1/whatsapp/crm/conversations", headers=h)).status_code == 200
        assert (await c.post("/api/v1/whatsapp/crm/conversations/919999999999/read", headers=h)).status_code in (200, 404)
        # Templates and settings stay admin-only regardless of whatsapp edit access.
        assert (await c.get("/api/v1/whatsapp/crm/templates", headers=h)).status_code == 403
        assert (await c.get("/api/v1/whatsapp/crm/settings", headers=h)).status_code == 403
        assert (await c.post("/api/v1/whatsapp/crm/templates/bootstrap", headers=h)).status_code == 403


async def test_service_centers_and_services_sections(db, cleanup):
    uid, h = await _supervisor(db, cleanup, {"service_centers": {"view": True}, "services": {"edit": True}})
    async with _client() as c:
        assert (await c.get("/api/v1/service-centers", headers=h)).status_code == 200
        # service_centers has no edit here — a mutating action needs no
        # body to reach the auth check first (DELETE on a made-up id).
        assert (await c.delete(f"/api/v1/service-centers/{ObjectId()}", headers=h)).status_code == 403
        # services: edit granted (implies view).
        assert (await c.get("/api/v1/services?active_only=false", headers=h)).status_code == 200
        assert (await c.delete(f"/api/v1/services/{ObjectId()}", headers=h)).status_code != 403


def test_is_catalogue_editor_unit():
    from app.core.dependencies import CurrentUser, is_catalogue_editor

    admin = CurrentUser(id="x", role="admin")
    bare_supervisor = CurrentUser(id="x", role="supervisor", permissions={})
    services_supervisor = CurrentUser(id="x", role="supervisor", permissions={"services": {"view": True, "edit": False}})
    assert is_catalogue_editor(admin) is True
    assert is_catalogue_editor(bare_supervisor) is False
    assert is_catalogue_editor(services_supervisor) is True
    assert is_catalogue_editor(None) is False


async def test_manager_and_captain_still_refused_on_admin_only_routes(db, cleanup):
    """No regression: allow_section only ever recognises admin/supervisor —
    a manager or captain hitting a route that was already admin-only stays
    refused exactly as before this feature existed."""
    center_id = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center_id)}))
    manager_id = await make_manager(db, center_id)
    cleanup.append(("users", {"_id": ObjectId(manager_id)}))
    captain_id = await make_captain(db, center_id)
    cleanup.append(("users", {"_id": ObjectId(captain_id)}))
    manager_doc = await db.users.find_one({"_id": ObjectId(manager_id)})
    captain_doc = await db.users.find_one({"_id": ObjectId(captain_id)})
    manager_h = _auth(manager_id, "manager", center_id, manager_doc.get("token_version", 0))
    captain_h = _auth(captain_id, "captain", center_id, captain_doc.get("token_version", 0))
    async with _client() as c:
        assert (await c.get("/api/v1/bookings", headers=manager_h)).status_code == 403
        assert (await c.get("/api/v1/admin/shop/orders", headers=manager_h)).status_code == 403
        assert (await c.get("/api/v1/whatsapp/crm/conversations", headers=captain_h)).status_code == 403
        assert (await c.post("/api/v1/service-centers", json={}, headers=captain_h)).status_code in (403, 422)


async def test_admin_edits_a_supervisors_permissions_and_it_takes_effect_immediately(db, cleanup):
    uid, h = await _supervisor(db, cleanup, {"bookings": {"view": True}})
    _, admin_h = await _admin(db)
    async with _client() as c:
        assert (await c.get("/api/v1/admin/shop/orders", headers=h)).status_code == 403
        upd = await c.put(f"/api/v1/users/{uid}", json={"permissions": {"shop_orders": {"view": True}}}, headers=admin_h)
        assert upd.status_code == 200, upd.text
        assert upd.json()["data"]["permissions"]["shop_orders"] == {"view": True, "edit": False}
        assert upd.json()["data"]["permissions"]["bookings"] == {"view": False, "edit": False}  # replaced, not merged
        # No re-login needed — the very next request already sees it (fresh DB read, not a token claim).
        assert (await c.get("/api/v1/admin/shop/orders", headers=h)).status_code == 200
        assert (await c.get("/api/v1/bookings", headers=h)).status_code == 403


# ---------------------------------------------------------------------
# Widened same day: 6 more sections (service_zones, plans_societies,
# finance, customer_care, website, reports) + center_scope.
# ---------------------------------------------------------------------

async def test_new_sections_reachable_one_spot_check_each(db, cleanup):
    """Not exhaustive over every one of the ~60 newly-retrofitted routes —
    one representative view-only GET per new section, enough to catch a
    wrong section key or a missed route entirely."""
    uid, h = await _supervisor(db, cleanup, {
        "service_zones": {"view": True}, "plans_societies": {"view": True}, "finance": {"view": True},
        "customer_care": {"view": True}, "website": {"view": True}, "reports": {"view": True},
    })
    async with _client() as c:
        assert (await c.get("/api/v1/service-zones", headers=h)).status_code == 200
        assert (await c.get("/api/v1/subscriptions/enquiries", headers=h)).status_code in (200, 404, 422)
        assert (await c.get("/api/v1/admin/finance/entries", headers=h)).status_code == 200
        assert (await c.get("/api/v1/coverage-leads/summary", headers=h)).status_code in (200, 404, 422)
        assert (await c.get("/api/v1/analytics/visitors", headers=h)).status_code in (200, 404, 422)
        # Nothing switched on elsewhere — still refused.
        assert (await c.get("/api/v1/bookings", headers=h)).status_code == 403
        assert (await c.get("/api/v1/vehicle-types", headers=h)).status_code == 200  # public GET, unaffected either way


async def test_whatsapp_campaigns_folded_into_whatsapp_section(db, cleanup):
    uid, h = await _supervisor(db, cleanup, {"whatsapp": {"view": True}})
    async with _client() as c:
        assert (await c.get("/api/v1/whatsapp/campaigns", headers=h)).status_code in (200, 422)
    uid2, h2 = await _supervisor(db, cleanup, {})
    async with _client() as c:
        assert (await c.get("/api/v1/whatsapp/campaigns", headers=h2)).status_code == 403


async def test_website_edit_vs_no_access(db, cleanup):
    """A body-less mutating route (delete by id) avoids the ambiguity of a
    POST with a body — FastAPI doesn't guarantee auth-dependency vs
    body-validation ordering, so a 422-or-403 assertion there would prove
    nothing (see test_service_centers_and_services_sections's history)."""
    no_access_uid, no_access_h = await _supervisor(db, cleanup, {})
    async with _client() as c:
        assert (await c.delete(f"/api/v1/faqs/{ObjectId()}", headers=no_access_h)).status_code == 403
    edit_uid, edit_h = await _supervisor(db, cleanup, {"website": {"edit": True}})
    async with _client() as c:
        # Reaches the handler (404 on a made-up id) rather than being
        # refused at the auth boundary.
        assert (await c.delete(f"/api/v1/faqs/{ObjectId()}", headers=edit_h)).status_code == 404


async def test_booking_policy_and_user_management_stay_admin_only_regardless(db, cleanup):
    """Non-negotiable exclusions, reaffirmed after the widening: no section
    grants booking-policy edits or staff/user-account management."""
    uid, h = await _supervisor(db, cleanup, {sec: {"view": True, "edit": True} for sec in SUPERVISOR_SECTIONS})
    async with _client() as c:
        policy = await c.put("/api/v1/booking-policy", json={}, headers=h)
        assert policy.status_code != 200
        assert (await c.get("/api/v1/users", headers=h)).status_code == 403
        assert (await c.put(f"/api/v1/users/{uid}", json={"full_name": "X"}, headers=h)).status_code == 403
        assert (await c.delete(f"/api/v1/bookings/{ObjectId()}/permanent", headers=h)).status_code == 403


def test_clean_center_scope_normalizes():
    assert clean_center_scope(None) is None
    assert clean_center_scope([]) is None  # empty list = unrestricted, same as absent
    assert clean_center_scope(["a", "a", " ", "b"]) == ["a", "b"]  # dedupe, drop blanks
    assert clean_center_scope([str(i) for i in range(100)]) == [str(i) for i in range(50)]  # capped


async def test_center_scoped_supervisor_only_sees_their_centers(db, cleanup):
    center_a = await make_service_center(db)
    center_b = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center_a)}))
    cleanup.append(("service_centers", {"_id": ObjectId(center_b)}))
    uid, h = await _supervisor(db, cleanup, {"service_centers": {"view": True, "edit": True}}, center_scope=[center_a])
    async with _client() as c:
        listed = await c.get("/api/v1/service-centers", headers=h)
        assert listed.status_code == 200
        ids = {row["id"] for row in listed.json()["data"]}
        assert center_a in ids and center_b not in ids

        # In scope: reachable.
        ok = await c.put(f"/api/v1/service-centers/{center_a}", json={"name": "Center A Renamed"}, headers=h)
        assert ok.status_code == 200, ok.text

        # Out of scope: 404, never a 403 that would confirm it exists.
        blocked = await c.put(f"/api/v1/service-centers/{center_b}", json={"name": "Nope"}, headers=h)
        assert blocked.status_code == 404

        # Creating a brand-new center is outside any fixed scope by
        # definition — a fully VALID payload, so a broken scope-block would
        # actually succeed (200) and this test would catch it.
        created = await c.post(
            "/api/v1/service-centers",
            json={"name": "New One", "location": {"address": "1 Main Rd", "city": "Indore", "state": "MP", "pincode": "452001"}},
            headers=h,
        )
        assert created.status_code == 404


async def test_unrestricted_supervisor_is_not_center_scoped(db, cleanup):
    """center_scope=None (the default — never narrowed) behaves exactly
    like admin's own breadth for a center-scoped section."""
    center_a = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center_a)}))
    uid, h = await _supervisor(db, cleanup, {"service_centers": {"view": True, "edit": True}}, center_scope=None)
    code = (await db.service_centers.find_one({"_id": ObjectId(center_a)}))["code"]
    async with _client() as c:
        # Unrestricted = sees every center, so the new one is found by its unique code — asking for page 1 of
        # the whole list is order-dependent once other tests have left centers behind.
        listed = await c.get("/api/v1/service-centers", params={"search": code, "page_size": 100}, headers=h)
        assert listed.status_code == 200
        ids = {row["id"] for row in listed.json()["data"]}
        assert center_a in ids
        ok = await c.put(f"/api/v1/service-centers/{center_a}", json={"name": "Still Fine"}, headers=h)
        assert ok.status_code == 200, ok.text


async def test_bookings_list_center_scope_filter_never_leaks_outside_scope(db, cleanup):
    center_a = await make_service_center(db)
    center_b = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(center_a)}))
    cleanup.append(("service_centers", {"_id": ObjectId(center_b)}))
    uid, h = await _supervisor(db, cleanup, {"bookings": {"view": True}}, center_scope=[center_a])
    async with _client() as c:
        # Asking for a center outside scope answers empty, not an error and
        # not another center's bookings.
        out_of_scope = await c.get(f"/api/v1/bookings?service_center_id={center_b}", headers=h)
        assert out_of_scope.status_code == 200
        assert out_of_scope.json()["data"] == []
        # The caller's own allowed center still works.
        in_scope = await c.get(f"/api/v1/bookings?service_center_id={center_a}", headers=h)
        assert in_scope.status_code == 200
