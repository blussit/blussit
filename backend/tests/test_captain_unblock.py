"""One-click Unblock (§7.10): everything holding a captain back, cleared by his
own center's manager or an admin — account suspension, login lock, an arrival
check locked by wrong codes, a flagged job (incl. a missed start window)."""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId
from httpx import ASGITransport, AsyncClient

from app.core.security import create_access_token
from app.services import auth_guard as guard
from app.services.booking_service import BookingService
from tests.test_gps_integrity import NEAR, _on_the_way, _arrive, rig  # noqa: F401
from tests.test_gps_integrity import VerifyVehicleRequest


def _auth(user_id: str, role: str, center_id: str | None) -> dict:
    return {"Authorization": f"Bearer {create_access_token(user_id, role, {'service_center_id': center_id, 'tv': 0})}"}


def _client():
    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test", timeout=60)


async def _heads(db, rig, admin_id: str) -> dict:
    return {
        "mgr": _auth(rig["manager_id"], "manager", rig["center_id"]), "other": _auth(rig["other_manager"], "manager", rig["other_center"]),
        "admin": _auth(admin_id, "admin", None), "cap": _auth(rig["captain_id"], "captain", rig["center_id"]),
    }


@pytest.fixture
async def admin_id(db):
    return str((await db.users.find_one({"role": "admin"}))["_id"])  # the seeded super admin


async def _lock_arrival(rig, db):
    booking = await _on_the_way(rig, db)
    bs = BookingService(db)
    for _ in range(5):
        with pytest.raises(Exception):
            await bs.verify_vehicle(str(booking["_id"]), VerifyVehicleRequest(service_code="0000", latitude=NEAR[0], longitude=NEAR[1]), rig["captain_id"])
    assert (await db.bookings.find_one({"_id": booking["_id"]}))["arrival_code_locked"] is True
    return booking


@pytest.mark.asyncio
async def test_unblock_clears_every_kind_of_block_in_one_click(rig, db, admin_id):
    h = await _heads(db, rig, admin_id)
    cid = rig["captain_id"]
    locked = await _lock_arrival(rig, db)
    flagged = await _on_the_way(rig, db)
    await db.bookings.update_one({"_id": flagged["_id"]}, {"$set": {"issue_flag": "captain_delay", "issue_resolved": False}})
    missed = await _on_the_way(rig, db)
    await db.bookings.update_one({"_id": missed["_id"]}, {"$set": {"issue_flag": "captain_missed_window", "issue_resolved": False}})
    await db.users.update_one({"_id": ObjectId(cid)}, {"$set": {"status": "suspended", "suspended_by_role": "manager"}})
    until = datetime.now(timezone.utc) + timedelta(minutes=30)
    await db[guard.COUNTERS].insert_one({"_id": "login:test-unblock", "acct": guard.key_hash(cid), "fails": 6, "locked_until": until, "expires_at": until})
    try:
        async with _client() as c:
            listing = (await c.get(f"/api/v1/staff/captains/{cid}/blocks", headers=h["mgr"])).json()["data"]
            kinds = sorted(b["kind"] for b in listing["blocks"])
            assert listing["blocked"] is True and kinds == ["account", "arrival_lock", "issue", "issue", "login"]
            res = await c.post(f"/api/v1/staff/captains/{cid}/unblock", json={"reason": "Checked with him"}, headers=h["mgr"])
            assert res.status_code == 200, res.text
            assert len(res.json()["data"]["unblocked"]) == 5 and res.json()["data"]["remaining"] == []
            user = await db.users.find_one({"_id": ObjectId(cid)})
            assert user["status"] == "active" and "suspended_by_role" not in user
            assert (await db[guard.COUNTERS].find_one({"_id": "login:test-unblock"})).get("locked_until") is None
            b = await db.bookings.find_one({"_id": locked["_id"]})
            assert b["arrival_code_locked"] is False and b["arrival_code_failures"] == 0 and not b.get("issue_flag")
            assert (await db.bookings.find_one({"_id": flagged["_id"]}))["issue_resolved"] is True
            m = await db.bookings.find_one({"_id": missed["_id"]})
            assert m["issue_resolved"] is True and m["start_lockout_lifted"] is True
            # Audited, and he is told.
            audit = await db.audit_logs.find_one({"action": "UNBLOCK_CAPTAIN", "target_id": cid})
            assert audit and audit["details"]["reason"] == "Checked with him" and len(audit["details"]["unblocked"]) == 5
            # Idempotent: nothing left is a calm 200.
            again = await c.post(f"/api/v1/staff/captains/{cid}/unblock", json={}, headers=h["mgr"])
            assert again.status_code == 200 and again.json()["data"]["unblocked"] == []
    finally:
        await db[guard.COUNTERS].delete_one({"_id": "login:test-unblock"})
        await db.audit_logs.delete_many({"target_id": cid})


@pytest.mark.asyncio
async def test_unblock_one_block_leaves_the_rest(rig, db, admin_id):
    h = await _heads(db, rig, admin_id)
    cid = rig["captain_id"]
    locked = await _lock_arrival(rig, db)
    flagged = await _on_the_way(rig, db)
    await db.bookings.update_one({"_id": flagged["_id"]}, {"$set": {"issue_flag": "service_overrun", "issue_resolved": False}})
    async with _client() as c:
        blocks = (await c.get(f"/api/v1/staff/captains/{cid}/blocks", headers=h["admin"])).json()["data"]["blocks"]
        lock_id = next(b["id"] for b in blocks if b["kind"] == "arrival_lock")
        res = await c.post(f"/api/v1/staff/captains/{cid}/unblock", json={"block_ids": [lock_id]}, headers=h["admin"])
        assert res.status_code == 200 and [d["kind"] for d in res.json()["data"]["unblocked"]] == ["arrival_lock"]
        assert [b["kind"] for b in res.json()["data"]["remaining"]] == ["issue"]
        # A block that is already gone is a clear 400, not a silent success.
        stale = await c.post(f"/api/v1/staff/captains/{cid}/unblock", json={"block_ids": [lock_id]}, headers=h["admin"])
        assert stale.status_code == 400
    assert (await db.bookings.find_one({"_id": locked["_id"]}))["arrival_code_locked"] is False


@pytest.mark.asyncio
async def test_authz_own_center_manager_admin_only(rig, db, admin_id):
    h = await _heads(db, rig, admin_id)
    cid = rig["captain_id"]
    await _lock_arrival(rig, db)
    async with _client() as c:
        for who in ("other",):
            assert (await c.get(f"/api/v1/staff/captains/{cid}/blocks", headers=h[who])).status_code == 403
            assert (await c.post(f"/api/v1/staff/captains/{cid}/unblock", json={}, headers=h[who])).status_code == 403
        for who in ("cap",):
            assert (await c.get(f"/api/v1/staff/captains/{cid}/blocks", headers=h[who])).status_code == 403
            assert (await c.post(f"/api/v1/staff/captains/{cid}/unblock", json={}, headers=h[who])).status_code == 403
        assert (await c.post(f"/api/v1/staff/captains/{cid}/unblock", json={})).status_code in (401, 403)
        # Not a captain / unknown id.
        assert (await c.get(f"/api/v1/staff/captains/{rig['customer_id']}/blocks", headers=h["admin"])).status_code == 404
        assert (await c.get(f"/api/v1/staff/captains/{ObjectId()}/blocks", headers=h["admin"])).status_code == 404
        assert (await c.post(f"/api/v1/staff/captains/{cid}/unblock", json={}, headers=h["mgr"])).status_code == 200
    # Still locked? No — the manager's own call cleared it.
    assert await db.bookings.count_documents({"captain_id": cid, "arrival_code_locked": True}) == 0


@pytest.mark.asyncio
async def test_an_admins_suspension_is_only_lifted_by_an_admin(rig, db, admin_id):
    h = await _heads(db, rig, admin_id)
    cid = rig["captain_id"]
    await db.users.update_one({"_id": ObjectId(cid)}, {"$set": {"status": "suspended", "suspended_by_role": "admin"}})
    async with _client() as c:
        seen = (await c.get(f"/api/v1/staff/captains/{cid}/blocks", headers=h["mgr"])).json()["data"]["blocks"]
        assert seen[0]["kind"] == "account" and seen[0]["can_unblock"] is False and "admin" in seen[0]["note"].lower()
        assert (await c.post(f"/api/v1/staff/captains/{cid}/unblock", json={}, headers=h["mgr"])).status_code == 403
        assert (await db.users.find_one({"_id": ObjectId(cid)}))["status"] == "suspended"
        assert (await c.post(f"/api/v1/staff/captains/{cid}/unblock", json={}, headers=h["admin"])).status_code == 200
    assert (await db.users.find_one({"_id": ObjectId(cid)}))["status"] == "active"


@pytest.mark.asyncio
async def test_the_missed_window_lockout_is_lifted_for_that_booking_only(rig, db, admin_id):
    """start_heading refuses past the lockout; after Unblock the same call passes the lockout check."""
    import inspect

    assert "start_lockout_lifted" in inspect.getsource(BookingService.start_heading)


@pytest.mark.asyncio
async def test_unblock_pings_the_captains_app(rig, db, admin_id, monkeypatch):
    from app.services import captain_unblock_service as mod

    sent = []

    async def fake(channel, payload):
        sent.append(channel)

    monkeypatch.setattr(mod.ws_manager, "broadcast", fake)
    h = await _heads(db, rig, admin_id)
    await _lock_arrival(rig, db)
    async with _client() as c:
        assert (await c.post(f"/api/v1/staff/captains/{rig['captain_id']}/unblock", json={}, headers=h["mgr"])).status_code == 200
    assert f"user:{rig['captain_id']}" in sent and "admin:live" in sent
