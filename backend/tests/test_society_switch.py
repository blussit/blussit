"""§7.17 — the platform's Society Features switch: default OFF, everything
society sleeps (routes refuse, worker jobs skip), the request path and the
admin switch keep working, nothing is deleted, and turning it on restores it.

The suite as a whole runs with the switch ON (tests/conftest.py); every test
here sets what it needs and puts the switch back ON afterwards."""
import random

import pytest

from app import main
from app.services import report_cache
from app.services.society_service import SocietyService
from app.services.society_switch import SETTING_KEY, reset_cache, set_society_enabled, society_enabled

from tests.society_factories import auth, client, make_admin, make_center, make_resident, make_society, make_template, staff
from tests.test_reminder_loop import _stub_sweeps

pytestmark = pytest.mark.asyncio

API = "/api/v1"


@pytest.fixture
async def off(db):
    """The platform as it ships: no switch document at all."""
    await db.settings.delete_many({"key": SETTING_KEY})
    reset_cache()
    yield
    await set_society_enabled(db, True, None)


@pytest.fixture
async def rig(db, cleanup):
    center = await make_center(db, cleanup, spot=3)
    manager, captain = await staff(db, cleanup, center["id"])
    society = await make_society(db, cleanup, center, name=f"Switch Heights {random.randint(1, 10**6)}")
    plan = await make_template(db, cleanup)
    admin = await make_admin(db, cleanup)
    resident = await make_resident(db, cleanup)
    cleanup.append(("society_leads", {"contact_name": "Switch Test"}))
    return {
        "center": center, "society": society, "plan": plan, "admin": auth(admin, "admin"), "mgr": auth(manager, "manager", center["id"]),
        "cap": auth(captain, "captain", center["id"]), "cust": auth(str(resident["_id"]), "customer"),
    }


def _phone() -> str:
    return "9" + f"{random.randint(0, 10**9 - 1):09d}"


# ------------------------------------------------------------------ the flag itself


async def test_default_is_off_and_a_read_error_fails_closed(db, off, monkeypatch):
    assert await society_enabled(db) is False
    await set_society_enabled(db, True, None)
    assert await society_enabled(db) is True
    reset_cache()

    class Boom:
        name = db.name

        def __getitem__(self, _k):
            raise RuntimeError("database down")

    assert await society_enabled(Boom()) is False  # never wakes society jobs on a blip


async def test_the_public_features_endpoint_reports_it(db, off):
    async with client() as c:
        assert (await c.get(f"{API}/features")).json()["data"] == {"society_enabled": False}
        await set_society_enabled(db, True, None)
        assert (await c.get(f"{API}/features")).json()["data"] == {"society_enabled": True}


# ------------------------------------------------------------------ routes sleep


async def test_every_society_surface_refuses_while_off_and_works_again_when_on(db, off, rig):
    sid = rig["society"]["id"]
    token = rig["society"].get("form_token") or "sometoken"
    reads = [
        ("get", f"{API}/societies", "mgr"), ("get", f"{API}/societies", "admin"), ("get", f"{API}/societies/{sid}", "mgr"),
        ("get", f"{API}/societies/captain/today", "cap"), ("get", f"{API}/society-plans", "admin"), ("get", f"{API}/society-plans/rate-card", "admin"),
        ("get", f"{API}/society-issues/my", "cust"), ("get", f"{API}/society-schedule/settings", "admin"),
        ("get", f"{API}/society-forms/{token}", None),
    ]
    async with client() as c:
        for method, url, who in reads:
            r = await getattr(c, method)(url, headers=rig[who] if who else None)
            assert r.status_code == 403 and r.json()["error_code"] == "SOCIETY_OFF", (url, r.status_code, r.text)
        for url, who in [(f"{API}/society-enrollments/{sid}/cancel", "mgr"), (f"{API}/societies", "admin"), (f"{API}/society-issues", "cust")]:
            r = await c.post(url, json={}, headers=rig[who])
            assert r.status_code == 403 and r.json()["error_code"] == "SOCIETY_OFF", url
        # On again: the same calls reach the real handlers (and no longer say SOCIETY_OFF).
        await set_society_enabled(db, True, None)
        assert (await c.get(f"{API}/societies", headers=rig["admin"])).status_code == 200
        assert (await c.get(f"{API}/society-plans", headers=rig["admin"])).status_code == 200
        r = await c.get(f"{API}/societies/captain/today", headers=rig["cap"])
        assert r.status_code == 200, r.text


async def test_nothing_is_deleted_while_off(db, off, rig):
    sid = rig["society"]["id"]
    from bson import ObjectId

    before = (await db.societies.count_documents({}), await db.subscription_plans.count_documents({"plan_type": "society"}))
    async with client() as c:
        await c.get(f"{API}/societies", headers=rig["admin"])
    assert await db.societies.find_one({"_id": ObjectId(sid)}) is not None
    assert (await db.societies.count_documents({}), await db.subscription_plans.count_documents({"plan_type": "society"})) == before


# ------------------------------------------------------------------ the request path stays open


async def test_a_society_request_works_while_off_validates_dedupes_and_lights_the_red_dot(db, off, rig, monkeypatch):
    from app.core.ws_manager import manager as ws

    pings: list[tuple] = []

    async def fake(kind, **kw):
        pings.append((kind, kw.get("section")))

    monkeypatch.setattr(ws, "notify_changed", fake)
    phone = _phone()
    body = {"society_name": "Switch Test Heights", "area": "Vijay Nagar", "pincode": rig["center"]["pincode"], "contact_name": "Switch Test", "phone": phone, "approx_cars": 60, "note": "Please call after 6"}
    report_cache.invalidate("admin_nav")
    async with client() as c:
        before = (await c.get(f"{API}/admin/nav-badges", headers=rig["admin"])).json()["data"]["society_requests"]
        assert (await c.get(f"{API}/society-leads/info")).status_code == 200
        r = await c.post(f"{API}/society-leads", json=body)
        assert r.status_code == 200, r.text
        report_cache.invalidate("admin_nav")
        after = (await c.get(f"{API}/admin/nav-badges", headers=rig["admin"])).json()["data"]["society_requests"]
        assert after == before + 1 and ("inbox", "society_requests") in pings
        # The admin inbox lists it as unseen and marking it seen clears the dot.
        rows = (await c.get(f"{API}/society-leads", headers=rig["admin"])).json()["data"]["rows"]
        mine = next(x for x in rows if x["phone"] == phone)
        assert mine["seen_at"] is None and mine["status"] == "new"
        assert (await c.post(f"{API}/admin/inbox/society_requests/seen", json={"ids": [mine["id"]]}, headers=rig["admin"])).status_code == 200
        report_cache.invalidate("admin_nav")
        assert (await c.get(f"{API}/admin/nav-badges", headers=rig["admin"])).json()["data"]["society_requests"] == before
        # "Mark contacted" is the existing status update.
        assert (await c.put(f"{API}/society-leads/{mine['id']}", json={"status": "contacted"}, headers=rig["admin"])).status_code == 200
        # The same phone + society again is a repeat: one row, the dot lights again.
        assert (await c.post(f"{API}/society-leads", json=body)).status_code == 200
        assert await db.society_leads.count_documents({"phone": phone}) == 1
        report_cache.invalidate("admin_nav")
        assert (await c.get(f"{API}/admin/nav-badges", headers=rig["admin"])).json()["data"]["society_requests"] == before + 1
        # Junk is refused.
        for bad in ({**body, "phone": "123"}, {**body, "pincode": "12"}, {**body, "approx_cars": 0}, {**body, "society_name": ""}):
            assert (await c.post(f"{API}/society-leads", json=bad)).status_code == 422
    await db.society_leads.delete_many({"phone": phone})


async def test_the_request_endpoint_is_rate_limited_like_other_public_forms():
    from app.core.rate_limit import RULES

    assert ("/api/v1/society-leads", 6, 60, "POST") in RULES


# ------------------------------------------------------------------ the admin switch


async def test_only_an_admin_can_flip_it_and_it_is_audited(db, off, rig):
    async with client() as c:
        url = f"{API}/admin/features/society"
        assert (await c.put(url, json={"enabled": True})).status_code == 401
        for who in ("mgr", "cap", "cust"):
            assert (await c.put(url, json={"enabled": True}, headers=rig[who])).status_code == 403
        assert (await c.put(url, json={"enabled": True, "x": 1}, headers=rig["admin"])).status_code == 422
        r = await c.put(url, json={"enabled": True}, headers=rig["admin"])
        assert r.status_code == 200 and r.json()["data"] == {"society_enabled": True}
        assert (await c.get(f"{API}/features")).json()["data"]["society_enabled"] is True
        assert (await c.get(f"{API}/societies", headers=rig["admin"])).status_code == 200
        r = await c.put(url, json={"enabled": False}, headers=rig["admin"])
        assert r.json()["data"] == {"society_enabled": False}
        assert (await c.get(f"{API}/societies", headers=rig["admin"])).status_code == 403
    actions = [a["action"] async for a in db.audit_logs.find({"module": "settings", "target_id": "platform_features"}).sort("created_at", -1).limit(2)]
    assert actions[:2] == ["SOCIETY_FEATURES_OFF", "SOCIETY_FEATURES_ON"], actions
    assert await db.settings_history.count_documents({"key": SETTING_KEY}) >= 2


# ------------------------------------------------------------------ the worker sleeps


async def test_worker_society_jobs_are_skipped_while_off_and_run_when_on(db, off, monkeypatch):
    await db.locks.delete_many({"_id": main._LEASE_ID})
    assert await main._claim_lease(db, "holder-society-switch")
    seen: list[str] = []

    async def attendance(self):
        seen.append("attendance")

    async def schedule(_db, _p):
        seen.append("schedule")

    monkeypatch.setattr(SocietyService, "alert_missing_attendance", attendance)
    monkeypatch.setattr(main, "_society_schedule_sweep", schedule)
    _stub_sweeps(monkeypatch, [])
    try:
        await main._sweep_once(db, "holder-society-switch")
        assert seen == []
        await set_society_enabled(db, True, None)
        await main._sweep_once(db, "holder-society-switch")
        assert seen == ["attendance", "schedule"]
    finally:
        await db.locks.delete_many({"_id": main._LEASE_ID})
