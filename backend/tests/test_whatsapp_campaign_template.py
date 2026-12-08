"""The festival template made usable from the admin UI (mocked Meta, no network): the
Resumable-Upload handle, submit / resubmit-after-rejection, the state following the live
version, admin-only routes, and a full campaign send with the exact Meta payload."""
import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from bson import ObjectId

from app.core.config import settings
from app.core.exceptions import BadRequestException
from app.services import whatsapp_campaign_service as svc
from app.services import whatsapp_service as ws
from app.services.whatsapp_campaign_template import (
    FESTIVAL_BODY,
    resolve_festival_template,
    sample_header_png,
    submit_festival_template,
)
from tests.test_whatsapp_campaigns import Actor, _auth, _client, make_people, sel_all, fire, city, run_all  # noqa: F401 (fixtures)
from tests.test_whatsapp_campaigns import _clean, _city_cleanup, _loose  # noqa: F401

pytestmark = pytest.mark.asyncio

NAME = "blussit_festival_greeting"


class Meta:
    """A scripted Meta Graph API: records every request, answers by route."""

    def __init__(self, **over):
        self.calls: list[httpx.Request] = []
        self.over = over
        self.template_status = over.get("template_status", "PENDING")

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = urlparse(str(request.url)).path
        if path.endswith("/debug_token"):
            return self.over.get("debug") or httpx.Response(200, json={"data": {"app_id": "APP42"}})
        if path.endswith("/APP42/uploads") or path.endswith("/uploads"):
            return self.over.get("uploads") or httpx.Response(200, json={"id": "upload:SESSION"})
        if "/upload:" in path:
            return self.over.get("upload") or httpx.Response(200, json={"h": "4::HANDLE"})
        if path.endswith("/message_templates"):
            return self.over.get("create") or httpx.Response(200, json={"id": "9", "status": self.template_status, "category": "MARKETING"})
        if path.endswith("/messages"):
            n = len([c for c in self.calls if c.url.path.endswith("/messages")])
            return httpx.Response(200, json={"messages": [{"id": f"wamid.{n}"}]})
        return httpx.Response(404, json={"error": {"message": f"unscripted {path}"}})

    def by(self, suffix):
        return [c for c in self.calls if urlparse(str(c.url)).path.endswith(suffix)]


@pytest.fixture
def meta(monkeypatch):
    m = Meta()
    client = httpx.AsyncClient(transport=httpx.MockTransport(m))
    monkeypatch.setattr(ws, "_meta_http", lambda: client)
    monkeypatch.setattr(settings, "WHATSAPP_PROVIDER", "meta_cloud")
    monkeypatch.setattr(settings, "WHATSAPP_BUSINESS_ACCOUNT_ID", "WABA1")
    monkeypatch.setattr(settings, "WHATSAPP_FESTIVAL_HEADER_HANDLE", "")
    monkeypatch.setattr(settings, "WHATSAPP_APP_ID", "")
    return m


def provider(db):
    return ws.MetaCloudWhatsAppProvider(db, "TOKEN", "PHONEID", "v21.0")


@pytest.fixture(autouse=True)
async def _templates(db):
    async def wipe():
        await db.whatsapp_templates.delete_many({"name": {"$regex": f"^{NAME}"}})
        # A (mocked) complete sync marks every template not in Meta's list unusable — never leak that.
        await db.settings.delete_many({"key": ws.TEMPLATE_SYNC_STATE_KEY})
        await db.locks.delete_many({"_id": "whatsapp_template_sync"})

    await wipe()
    yield
    await wipe()


async def row(db, name, status, **extra):
    await db.whatsapp_templates.update_one(
        {"name": name}, {"$set": {"name": name, "status": status, "language": "en", "disabled": False, **extra}, "$setOnInsert": {"created_at": datetime.now(timezone.utc)}}, upsert=True,
    )


# ------------------------------------------------------------------ the sample picture and the handle


async def test_the_sample_picture_is_a_real_png():
    png = sample_header_png()
    assert png.startswith(b"\x89PNG\r\n\x1a\n") and png.endswith(b"IEND\xaeB`\x82") and len(png) < 20_000
    import struct

    assert struct.unpack(">II", png[16:24]) == (800, 418)


async def test_mint_header_handle_runs_meta_resumable_upload(db, meta):
    handle = await provider(db).mint_header_handle(b"PNGDATA", "image/png", "s.png")
    assert handle == "4::HANDLE"
    dbg, start, send = meta.by("/debug_token")[0], meta.by("/uploads")[0], meta.calls[-1]
    assert parse_qs(dbg.url.query.decode())["input_token"] == ["TOKEN"]
    q = parse_qs(start.url.query.decode())
    assert start.url.path.endswith("/APP42/uploads") and q == {"file_length": ["7"], "file_type": ["image/png"], "file_name": ["s.png"]}
    assert start.headers["authorization"] == "Bearer TOKEN"
    assert send.url.path.endswith("/upload:SESSION") and send.headers["authorization"] == "OAuth TOKEN" and send.headers["file_offset"] == "0" and send.content == b"PNGDATA"


async def test_a_configured_app_id_skips_the_token_lookup(db, meta, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_APP_ID", "APP42")
    assert await provider(db).mint_header_handle(b"x", "image/png", "s.png") == "4::HANDLE"
    assert meta.by("/debug_token") == []


@pytest.mark.parametrize("over,words", [
    ({"debug": httpx.Response(400, json={"error": {"message": "Invalid OAuth access token"}})}, "Invalid OAuth access token"),
    ({"debug": httpx.Response(200, json={"data": {}})}, "app id"),
    ({"uploads": httpx.Response(403, json={"error": {"message": "App not permitted to upload"}})}, "App not permitted to upload"),
    ({"uploads": httpx.Response(200, json={})}, "would not open an upload"),
    ({"upload": httpx.Response(400, json={"error": {"error_user_msg": "File too big"}})}, "File too big"),
    ({"upload": httpx.Response(200, json={"nope": 1})}, "did not accept"),
    ({"upload": httpx.Response(200, text="<html>")}, "Could not reach Meta"),
])
async def test_mint_header_handle_failures_say_what_meta_said(db, monkeypatch, over, words):
    m = Meta(**over)
    monkeypatch.setattr(ws, "_meta_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(m)))
    monkeypatch.setattr(settings, "WHATSAPP_APP_ID", "")
    with pytest.raises(BadRequestException) as e:
        await provider(db).mint_header_handle(b"x", "image/png", "s.png")
    assert words in e.value.message


async def test_a_network_error_never_escapes(db, monkeypatch):
    def boom(request):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(ws, "_meta_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    with pytest.raises(BadRequestException) as e:
        await provider(db).mint_header_handle(b"x", "image/png", "s.png")
    assert "no route" in e.value.message


# ------------------------------------------------------------------ submit, resubmit, follow the live version


async def test_submit_mints_its_own_handle_and_sends_the_template(db, meta, monkeypatch):
    monkeypatch.setattr(ws, "get_whatsapp_provider", lambda _db: provider(db))
    res = await submit_festival_template(db)
    assert res["status"] == "PENDING" and res["name"] == NAME
    payload = json.loads(meta.by("/message_templates")[0].content)
    assert payload["name"] == NAME and payload["category"] == "MARKETING" and payload["language"] == "en"
    assert payload["components"][0] == {"type": "HEADER", "format": "IMAGE", "example": {"header_handle": ["4::HANDLE"]}}
    assert payload["components"][1]["text"] == FESTIVAL_BODY
    assert (await db.whatsapp_templates.find_one({"name": NAME}))["status"] == "PENDING"
    # Pressing it again while Meta reviews changes nothing and sends nothing more.
    again = await submit_festival_template(db)
    assert again["note"] == "already exists" and len(meta.by("/message_templates")) == 1


async def test_a_meta_refusal_or_failed_upload_is_reported_not_raised(db, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_PROVIDER", "meta_cloud")
    monkeypatch.setattr(settings, "WHATSAPP_BUSINESS_ACCOUNT_ID", "WABA1")
    monkeypatch.setattr(settings, "WHATSAPP_FESTIVAL_HEADER_HANDLE", "")
    m = Meta(upload=httpx.Response(400, json={"error": {"message": "bad file"}}))
    monkeypatch.setattr(ws, "_meta_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(m)))
    monkeypatch.setattr(ws, "get_whatsapp_provider", lambda _db: provider(db))
    res = await submit_festival_template(db)
    assert res["status"] == "ERROR" and "bad file" in res["note"] and m.by("/message_templates") == []
    m2 = Meta(create=httpx.Response(400, json={"error": {"error_user_msg": "Header sample is invalid"}}))
    monkeypatch.setattr(ws, "_meta_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(m2)))
    res = await submit_festival_template(db)
    assert res["status"] == "ERROR" and "Header sample is invalid" in res["note"]
    assert await db.whatsapp_templates.find_one({"name": NAME}) is None


async def test_a_rejected_template_is_resubmitted_under_the_next_version_and_campaigns_follow_it(db, meta, monkeypatch):
    monkeypatch.setattr(ws, "get_whatsapp_provider", lambda _db: provider(db))
    await row(db, NAME, "REJECTED", rejected_reason="INCORRECT_CATEGORY")
    st = await svc.template_state(db)
    assert st["status"] == "REJECTED" and st["can_submit"] is True and "INCORRECT_CATEGORY" in st["note"] and st["ready"] is False
    res = await submit_festival_template(db)
    assert res["name"] == f"{NAME}_v2" and json.loads(meta.by("/message_templates")[0].content)["name"] == f"{NAME}_v2"
    assert (await svc.template_state(db))["name"] == f"{NAME}_v2" and (await svc.template_state(db))["status"] == "PENDING"
    # Rejected again -> v3; once v3 is approved the state, and every send, use v3.
    await row(db, f"{NAME}_v2", "REJECTED")
    assert (await submit_festival_template(db))["name"] == f"{NAME}_v3"
    await row(db, f"{NAME}_v3", "APPROVED")
    st = await svc.template_state(db)
    assert st["ready"] is True and st["name"] == f"{NAME}_v3" and st["can_submit"] is False and st["language"] == "en"
    assert (await resolve_festival_template(db))["name"] == f"{NAME}_v3"


async def test_state_prefers_the_approved_version_and_honours_the_off_switch(db, meta):
    assert (await svc.template_state(db))["status"] == "NOT_SUBMITTED"
    await row(db, NAME, "APPROVED")
    await row(db, f"{NAME}_v2", "PENDING")
    assert (await svc.template_state(db))["name"] == NAME and (await svc.template_state(db))["ready"] is True
    await db.whatsapp_templates.update_one({"name": NAME}, {"$set": {"disabled": True}})
    st = await svc.template_state(db)
    assert st["ready"] is False and st["name"] == f"{NAME}_v2" and st["status"] == "PENDING" and "review" in st["note"]


# ------------------------------------------------------------------ routes


async def test_template_routes_are_admin_only_and_work(db, meta, monkeypatch):
    monkeypatch.setattr(ws, "get_whatsapp_provider", lambda _db: provider(db))
    admin = await db.users.find_one({"role": "admin"})
    from tests.factories import make_customer, make_manager, make_service_center

    cid = await make_service_center(db) if True else None
    center = cid[0] if isinstance(cid, tuple) else cid
    mgr = await make_manager(db, center)
    cust = await make_customer(db)
    cust_id = cust[0] if isinstance(cust, tuple) else cust
    headers = {"admin": _auth(str(admin["_id"]), "admin"), "manager": _auth(mgr, "manager", center), "customer": _auth(cust_id, "customer")}
    async with _client() as c:
        for who in ("manager", "customer"):
            assert (await c.get("/api/v1/whatsapp/campaigns/template", headers=headers[who])).status_code == 403
            assert (await c.post("/api/v1/whatsapp/campaigns/template/submit", headers=headers[who])).status_code == 403
        assert (await c.get("/api/v1/whatsapp/campaigns/template")).status_code in (401, 403)
        r = await c.get("/api/v1/whatsapp/campaigns/template", headers=headers["admin"])
        assert r.status_code == 200 and r.json()["data"]["status"] == "NOT_SUBMITTED" and r.json()["data"]["can_submit"] is True
        r = await c.post("/api/v1/whatsapp/campaigns/template/submit", headers=headers["admin"])
        assert r.status_code == 200, r.text
        d = r.json()["data"]
        assert d["status"] == "PENDING" and d["submitted"] is True and "Check Status" in r.json()["message"]
        r2 = await c.post("/api/v1/whatsapp/campaigns/template/submit", headers=headers["admin"])
        assert r2.status_code == 200 and r2.json()["data"]["submitted"] is False and len([x for x in meta.by("/message_templates") if x.method == "POST"]) == 1
    assert await db.audit_logs.count_documents({"action": "SUBMIT_CAMPAIGN_TEMPLATE", "target_id": NAME}) >= 1


async def test_submit_route_in_log_mode_says_so(db, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_PROVIDER", "log")
    admin = await db.users.find_one({"role": "admin"})
    async with _client() as c:
        r = await c.post("/api/v1/whatsapp/campaigns/template/submit", headers=_auth(str(admin["_id"]), "admin"))
    assert r.status_code == 400 and "log-only" in r.json()["message"]


# ------------------------------------------------------------------ a real send, exact payload


async def test_a_campaign_sends_the_image_header_and_one_body_parameter_with_the_approved_version(db, city, meta, monkeypatch):
    await row(db, NAME, "REJECTED")
    await row(db, f"{NAME}_v2", "APPROVED")
    await make_people(db, 3, city)
    monkeypatch.setattr(svc, "get_whatsapp_provider", lambda _db: provider(db))
    c = await fire(db, sel_all(city))  # drafted against the base name, sent with the approved v2
    final = await run_all(db)
    assert final["status"] == "done", final
    sends = [json.loads(x.content) for x in meta.by("/messages")]
    assert len(sends) == 3
    for body in sends:
        assert body["messaging_product"] == "whatsapp" and body["type"] == "template"
        t = body["template"]
        assert t["name"] == f"{NAME}_v2" and t["language"] == {"code": "en"}
        assert t["components"] == [
            {"type": "header", "parameters": [{"type": "image", "image": {"link": "https://cdn.example.com/festival.png"}}]},
            {"type": "body", "parameters": [{"type": "text", "text": "Happy Diwali!"}]},
        ]
    assert (await svc.progress(db, c["id"]))["counts"]["sent"] == 3
