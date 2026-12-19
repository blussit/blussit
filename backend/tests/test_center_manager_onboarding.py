"""A new service center and its manager in one step (2026-12-18).

Creating a center used to only LINK a manager account that already existed in
Admin → Users, so a brand-new center had no way to sign in. Now the create form
can carry the manager (name, mobile, optional email): the server generates the
temporary password, returns it once, tries WhatsApp, and the manager must
replace it at the first login. A manager that can't be created never hides the
saved center."""
import random

import pytest
from bson import ObjectId

from app.services.whatsapp_service import SendOutcome, WhatsAppService
from tests.factories import make_manager
from tests.test_supervisor_rbac import _admin, _supervisor
from tests.test_whatsapp_campaigns import _auth, _client

pytestmark = pytest.mark.asyncio

LOCATION = {"address": "9 Onboarding Rd", "city": "Zzonboard", "state": "MP", "pincode": "452991"}


def _phone(n: int) -> str:
    return f"9{random.randrange(10 ** 6):06d}{n:03d}"


@pytest.fixture
def sent(monkeypatch):
    calls: list[tuple[str, str]] = []

    async def fake(self, phone, temp_password):
        calls.append((phone, temp_password))
        return SendOutcome(ok=True)

    monkeypatch.setattr(WhatsAppService, "send_temp_password_outcome", fake)
    return calls


async def _make(c, h, name: str, manager: dict | None = None):
    body = {"name": name, "location": LOCATION}
    if manager is not None:
        body["manager"] = manager
    return await c.post("/api/v1/service-centers", json=body, headers=h)


def _track(cleanup, center_id: str, user_id: str | None = None):
    cleanup.append(("service_centers", {"_id": ObjectId(center_id)}))
    cleanup.append(("slot_capacity", {"service_center_id": center_id}))
    cleanup.append(("daily_capacity", {"service_center_id": center_id}))
    if user_id:
        cleanup.append(("users", {"_id": ObjectId(user_id)}))


async def test_center_with_manager_creates_both_and_the_password_works_once(db, cleanup, sent):
    _, h = await _admin(db)
    phone = _phone(1)
    async with _client() as c:
        r = await _make(c, h, "Onboard One", {"full_name": "Mona Manager", "phone": phone, "email": "Mona.M@Example.com"})
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        setup = data["manager_setup"]
        _track(cleanup, data["id"], (setup.get("manager") or {}).get("id"))
        assert setup["ok"] is True
        temp = setup["temp_password"]
        assert len(temp) >= 8 and setup["login_id"] == phone and setup["whatsapp_sent"] is True
        assert sent == [(phone, temp)]

        user = await db.users.find_one({"_id": ObjectId(setup["manager"]["id"])})
        assert user["role"] == "manager" and user["service_center_id"] == data["id"]
        assert user["must_change_password"] is True and user["email"] == "mona.m@example.com"
        assert "password" not in user and user["password_hash"] != temp
        center = await db.service_centers.find_one({"_id": ObjectId(data["id"])})
        assert str(center["manager_id"]) == setup["manager"]["id"]

        # The manager signs in with the phone and the temporary password …
        login = await c.post("/api/v1/auth/login", json={"identifier": phone, "password": temp})
        assert login.status_code == 200, login.text
        # … or the e-mail.
        assert (await c.post("/api/v1/auth/login", json={"identifier": "mona.m@example.com", "password": temp})).status_code == 200
        assert login.json()["data"]["user"]["must_change_password"] is True

        # The password is never repeated: a later read of the center has no trace of it.
        again = await c.get(f"/api/v1/service-centers/{data['id']}", headers=h)
        assert temp not in again.text
        assert again.json()["data"]["manager"]["full_name"] == "Mona Manager"


async def test_password_is_not_in_the_audit_log(db, cleanup, sent):
    _, h = await _admin(db)
    async with _client() as c:
        r = await _make(c, h, "Onboard Audit", {"full_name": "Audit Manager", "phone": _phone(2)})
        setup = r.json()["data"]["manager_setup"]
        _track(cleanup, r.json()["data"]["id"], setup["manager"]["id"])
    rows = await db.audit_logs.find({"target_id": setup["manager"]["id"]}).to_list(None)
    assert rows and all(setup["temp_password"] not in str(row) for row in rows)


async def test_duplicate_phone_refuses_the_manager_but_the_center_is_saved(db, cleanup, sent):
    _, h = await _admin(db)
    taken = _phone(3)
    other = await make_manager(db, None)
    cleanup.append(("users", {"_id": ObjectId(other)}))
    await db.users.update_one({"_id": ObjectId(other)}, {"$set": {"phone": taken}})
    async with _client() as c:
        r = await _make(c, h, "Onboard Dup", {"full_name": "Dup Manager", "phone": taken})
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        _track(cleanup, data["id"])
        assert data["manager_setup"]["ok"] is False
        assert "phone number already exists" in data["manager_setup"]["error"]
        assert "wasn't" in r.json()["message"]
    assert await db.service_centers.find_one({"_id": ObjectId(data["id"])}) is not None
    assert sent == []


async def test_duplicate_email_is_refused_in_plain_words(db, cleanup, sent):
    _, h = await _admin(db)
    other = await make_manager(db, None)
    cleanup.append(("users", {"_id": ObjectId(other)}))
    email = (await db.users.find_one({"_id": ObjectId(other)}))["email"]
    async with _client() as c:
        r = await _make(c, h, "Onboard Dup Mail", {"full_name": "Mail Manager", "phone": _phone(4), "email": email})
        data = r.json()["data"]
        _track(cleanup, data["id"])
        assert data["manager_setup"]["ok"] is False and "email already exists" in data["manager_setup"]["error"]


async def test_the_business_whatsapp_number_is_refused(db, cleanup, sent, monkeypatch):
    from app.core.config import settings

    business = _phone(5)
    monkeypatch.setattr(settings, "WHATSAPP_BUSINESS_NUMBER", f"91{business}")
    _, h = await _admin(db)
    async with _client() as c:
        r = await _make(c, h, "Onboard Business", {"full_name": "Biz Manager", "phone": business})
        data = r.json()["data"]
        _track(cleanup, data["id"])
        assert data["manager_setup"]["ok"] is False
        assert await db.users.find_one({"phone": business}) is None


async def test_a_bad_mobile_is_a_validation_error_before_anything_is_saved(db, cleanup, sent):
    _, h = await _admin(db)
    async with _client() as c:
        r = await _make(c, h, "Onboard Invalid", {"full_name": "Short Phone", "phone": "12345"})
        assert r.status_code == 422
    assert await db.service_centers.find_one({"name": "Onboard Invalid"}) is None


async def test_whatsapp_not_delivered_is_reported_but_the_account_exists(db, cleanup, monkeypatch):
    async def refused(self, phone, temp_password):
        return SendOutcome(ok=False)

    monkeypatch.setattr(WhatsAppService, "send_temp_password_outcome", refused)
    _, h = await _admin(db)
    async with _client() as c:
        r = await _make(c, h, "Onboard NoWA", {"full_name": "NoWA Manager", "phone": _phone(6)})
        setup = r.json()["data"]["manager_setup"]
        _track(cleanup, r.json()["data"]["id"], setup["manager"]["id"])
        assert setup["ok"] is True and setup["whatsapp_sent"] is False and setup["temp_password"]


async def test_create_without_a_manager_is_unchanged(db, cleanup, sent):
    _, h = await _admin(db)
    async with _client() as c:
        r = await _make(c, h, "Onboard Plain")
        assert r.status_code == 200
        data = r.json()["data"]
        _track(cleanup, data["id"])
        assert "manager_setup" not in data and data["manager"] is None
    assert sent == []


async def test_add_manager_to_an_existing_center_and_only_once(db, cleanup, sent):
    _, h = await _admin(db)
    async with _client() as c:
        made = await _make(c, h, "Onboard Later")
        center_id = made.json()["data"]["id"]
        _track(cleanup, center_id)
        assert made.json()["data"]["manager"] is None

        r = await c.post(f"/api/v1/service-centers/{center_id}/manager", json={"full_name": "Late Manager", "phone": _phone(7)}, headers=h)
        assert r.status_code == 200, r.text
        got = r.json()["data"]
        cleanup.append(("users", {"_id": ObjectId(got["manager"]["id"])}))
        assert got["temp_password"] and got["whatsapp_sent"] is True
        listed = (await c.get(f"/api/v1/service-centers/{center_id}", headers=h)).json()["data"]
        assert listed["manager"]["id"] == got["manager"]["id"]

        # A second one is refused — the center already has a manager.
        again = await c.post(f"/api/v1/service-centers/{center_id}/manager", json={"full_name": "Second One", "phone": _phone(8)}, headers=h)
        assert again.status_code == 400 and "already has a manager" in again.json()["message"]


async def test_reset_password_shows_a_new_one_once_and_the_old_stops_working(db, cleanup, sent):
    _, h = await _admin(db)
    phone = _phone(9)
    async with _client() as c:
        made = await _make(c, h, "Onboard Reset", {"full_name": "Reset Manager", "phone": phone})
        data = made.json()["data"]
        _track(cleanup, data["id"], data["manager_setup"]["manager"]["id"])
        old = data["manager_setup"]["temp_password"]

        r = await c.post(f"/api/v1/service-centers/{data['id']}/manager/reset-password", headers=h)
        assert r.status_code == 200, r.text
        new = r.json()["data"]["temp_password"]
        assert new != old and r.json()["data"]["login_id"] == phone
        assert (await c.post("/api/v1/auth/login", json={"identifier": phone, "password": old})).status_code == 401
        assert (await c.post("/api/v1/auth/login", json={"identifier": phone, "password": new})).status_code == 200
        # A reset is not WhatsApped to the phone on file (the staff-reset rule) — only the first handover is.
        assert len(sent) == 1

    plain = await _make_center_without_manager(db, cleanup)
    async with _client() as c:
        r = await c.post(f"/api/v1/service-centers/{plain}/manager/reset-password", headers=h)
        assert r.status_code == 404 and "no manager" in r.json()["message"].lower()


async def _make_center_without_manager(db, cleanup) -> str:
    from tests.factories import make_service_center

    cid = await make_service_center(db)
    cleanup.append(("service_centers", {"_id": ObjectId(cid)}))
    return cid


async def test_only_an_admin_can_create_a_manager(db, cleanup, sent):
    cid = await _make_center_without_manager(db, cleanup)
    mgr = await make_manager(db, cid)
    cleanup.append(("users", {"_id": ObjectId(mgr)}))
    manager_headers = _auth(mgr, "manager", cid, 0)
    _, supervisor_headers = await _supervisor(db, cleanup, {"service_centers": {"view": True, "edit": True}})
    body = {"full_name": "Sneaky Manager", "phone": _phone(10)}
    async with _client() as c:
        for headers in (manager_headers, supervisor_headers):
            assert (await c.post(f"/api/v1/service-centers/{cid}/manager", json=body, headers=headers)).status_code == 403
            assert (await c.post(f"/api/v1/service-centers/{cid}/manager/reset-password", headers=headers)).status_code == 403
        # An unauthenticated call is refused too.
        assert (await c.post(f"/api/v1/service-centers/{cid}/manager", json=body)).status_code in (401, 403)
    assert await db.users.find_one({"phone": body["phone"]}) is None
