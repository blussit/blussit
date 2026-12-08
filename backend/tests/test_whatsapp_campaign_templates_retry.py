"""Campaign templates the admin writes (nothing pre-filled), picking one for a campaign,
drafts that can be resumed / deleted, and the two retries for people Meta held back."""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.core.config import settings
from app.core.exceptions import BadRequestException, ConflictException
from app.services import whatsapp_campaign_service as svc
from app.services.whatsapp_campaign_template import (
    list_campaign_templates,
    submit_campaign_template,
    validate_template_text,
)
from tests.test_whatsapp_campaigns import Actor, IMG, _auth, _client, make_people, sel_all, run_all  # noqa: F401 (fixtures)
from tests.test_whatsapp_campaigns import _clean, _city_cleanup, _loose, city  # noqa: F401

pytestmark = pytest.mark.asyncio

BODY = "Happy Diwali from all of us at Blussit! This week every wash comes with a free tyre shine."


@pytest.fixture(autouse=True)
async def _tpl_clean(db):
    async def wipe():
        await db.whatsapp_templates.delete_many({"name": {"$regex": "^blussit_cmp_"}})

    await wipe()
    yield
    await wipe()


# ---------------------------------------------------------------- the text rules

def test_text_is_exactly_what_was_typed_and_validated():
    ok = validate_template_text("Diwali 2026", BODY + "\n\n\n\nVisit us today", "Reply STOP to opt out", [])
    assert ok["body"] == BODY + "\n\nVisit us today"  # blank lines tidied, nothing added
    assert ok["param_count"] == 0 and ok["footer"] == "Reply STOP to opt out"
    assert validate_template_text("Plain", "Hello there friends", "", [])["footer"] is None


@pytest.mark.parametrize("body,examples,msg", [
    ("", [], "Write the message"),
    ("{{1}} is here, come now", ["Diwali"], "first or last"),
    ("Come now for {{1}}", ["Diwali"], "first or last"),
    ("Hi {{2}} and {{1}} friends", ["a", "b"], "in order"),
    ("Hi {{1} friends", ["a"], "double brackets"),
    ("Hi {{1}} friends", [], "sample for every value"),
    ("Hi " + "x" * 1100, [], "1024"),
])
def test_text_rules_say_why(body, examples, msg):
    with pytest.raises(BadRequestException) as e:
        validate_template_text("Name", body, None, examples)
    assert msg in e.value.message


def test_footer_rules():
    with pytest.raises(BadRequestException):
        validate_template_text("Name", "Hello friends", "x" * 61, [])
    with pytest.raises(BadRequestException):
        validate_template_text("Name", "Hello friends", "Hi {{1}}", ["a"])


# ------------------------------------------------------------ submit + pick

async def test_log_mode_saves_template_ready(db):
    view = await submit_campaign_template(db, "adm", "Diwali 2026", BODY, "Reply STOP to opt out", [])
    assert view["name"].startswith("blussit_cmp_diwali_2026_") and view["status"] == "APPROVED" and view["ready"]
    assert [t["name"] for t in await list_campaign_templates(db)][0] == view["name"]


async def test_meta_payload_has_exact_body_image_header_and_no_extra_text(db, monkeypatch):
    sent = {}

    class P:
        async def mint_header_handle(self, *a):
            return "4::H"

        async def create_template(self, payload):
            sent.update(payload)
            return {"id": "1", "status": "PENDING", "category": "MARKETING"}

    monkeypatch.setattr(settings, "WHATSAPP_PROVIDER", "meta_cloud")
    monkeypatch.setattr(settings, "WHATSAPP_FESTIVAL_HEADER_HANDLE", "")
    monkeypatch.setattr("app.services.whatsapp_service.get_whatsapp_provider", lambda db: P())
    view = await submit_campaign_template(db, "adm", "Offer", "Hello {{1}} friends, wash day offers", None, ["Rahul"])
    comps = {c["type"]: c for c in sent["components"]}
    assert sent["category"] == "MARKETING" and comps["HEADER"]["format"] == "IMAGE"
    assert comps["BODY"]["text"] == "Hello {{1}} friends, wash day offers"  # no "Greetings from Blussit" wrapper
    assert comps["BODY"]["example"] == {"body_text": [["Rahul"]]} and "FOOTER" not in comps
    assert view["status"] == "PENDING" and not view["ready"] and view["param_count"] == 1


async def test_meta_refusal_is_reported_and_nothing_saved(db, monkeypatch):
    class P:
        async def mint_header_handle(self, *a):
            return "4::H"

        async def create_template(self, payload):
            return {"error": "Invalid parameter"}

    monkeypatch.setattr(settings, "WHATSAPP_PROVIDER", "meta_cloud")
    monkeypatch.setattr("app.services.whatsapp_service.get_whatsapp_provider", lambda db: P())
    with pytest.raises(BadRequestException) as e:
        await submit_campaign_template(db, "adm", "Offer", "Hello friends today", None, [])
    assert "Invalid parameter" in e.value.message
    assert await db.whatsapp_templates.count_documents({"name": {"$regex": "^blussit_cmp_"}}) == 0


async def test_campaign_uses_chosen_template_and_sends_its_text(db, city):
    tpl = await submit_campaign_template(db, "adm", "Diwali", "Happy Diwali {{1}} family, enjoy our offer", None, ["Sharma"])
    await make_people(db, 3, city)
    # the right number of values is required
    with pytest.raises(BadRequestException):
        await svc.create_draft(db, Actor(str(ObjectId())), "Diwali", None, IMG, tpl["name"], [])
    c = await svc.create_draft(db, Actor(str(ObjectId())), "Diwali", None, IMG, tpl["name"], ["Sharma"])
    assert c["template_name"] == tpl["name"] and c["params"] == ["Sharma"]
    assert svc._public(c)["rendered_message"] == "Happy Diwali Sharma family, enjoy our offer"
    n = await svc.count_selection(db, sel_all(city))
    await svc.send_campaign(db, Actor(str(ObjectId())), str(c["_id"]), sel_all(city), n)
    await run_all(db)
    row = await db.whatsapp_outbox.find_one({"kind": "campaign", "campaign_id": str(c["_id"])})
    assert row["template_name"] == tpl["name"] and "Sharma" in row["message"]


async def test_template_without_values_sends_no_params(db, city):
    tpl = await submit_campaign_template(db, "adm", "Fixed", BODY, None, [])
    await make_people(db, 2, city)
    c = await svc.create_draft(db, Actor(str(ObjectId())), "Fixed", None, IMG, tpl["name"], None)
    assert c["params"] == [] and svc._public(c)["rendered_message"] == BODY
    n = await svc.count_selection(db, sel_all(city))
    await svc.send_campaign(db, Actor(str(ObjectId())), str(c["_id"]), sel_all(city), n)
    await run_all(db)
    row = await db.whatsapp_outbox.find_one({"kind": "campaign", "campaign_id": str(c["_id"])})
    assert row["template_name"] == tpl["name"] and "[header_image=" in row["message"] and "template:" in row["message"] and row["message"].strip().endswith("]")  # image, no body values
    assert (await svc.get_campaign(db, str(c["_id"])))["status"] == "done"


async def test_unknown_template_refused_and_draft_can_switch_template(db):
    a = await submit_campaign_template(db, "adm", "Tpl A", "Hello friends one", None, [])
    b = await submit_campaign_template(db, "adm", "Tpl B", "Hello {{1}} friends two", None, ["x"])
    with pytest.raises(BadRequestException):
        await svc.create_draft(db, Actor("x"), "Nope", None, IMG, "blussit_cmp_missing_0000", [])
    c = await svc.create_draft(db, Actor("x"), "Draft", None, IMG, a["name"], [])
    c = await svc.update_draft(db, str(c["_id"]), {"template_name": b["name"], "params": ["Ravi"], "name": "Draft 2"})
    assert c["template_name"] == b["name"] and c["params"] == ["Ravi"] and c["name"] == "Draft 2"
    with pytest.raises(BadRequestException):  # switching without the values it needs
        await svc.update_draft(db, str(c["_id"]), {"template_name": b["name"]})


async def test_pending_template_blocks_send_not_drafting(db, city, monkeypatch):
    tpl = await submit_campaign_template(db, "adm", "Wait", "Hello friends waiting", None, [])
    await db.whatsapp_templates.update_one({"name": tpl["name"]}, {"$set": {"status": "PENDING"}})
    monkeypatch.setattr(settings, "WHATSAPP_PROVIDER", "meta_cloud")
    await make_people(db, 2, city)
    c = await svc.create_draft(db, Actor("x"), "Wait", None, IMG, tpl["name"], [])
    q = await svc.quote(db, c, sel_all(city))
    assert not q["can_send"] and any("not ready" in p for p in q["problems"]) and q["template"]["status"] == "PENDING"


async def test_header_image_templates_never_offered_to_inbox_agents(db):
    from app.services.whatsapp_crm_service import WhatsAppCrmService

    tpl = await submit_campaign_template(db, "adm", "Inbox", "Hello friends inbox", None, [])
    names = [t["name"] for t in await WhatsAppCrmService(db).agent_sendable_templates()]
    assert tpl["name"] not in names


# -------------------------------------------------------------- drafts (HTTP)

async def test_draft_edit_and_delete_over_http(db):
    admin = await db.users.find_one({"role": "admin"})
    h = _auth(str(admin["_id"]), "admin", None, admin.get("token_version", 0))
    tpl = await submit_campaign_template(db, "adm", "HTTP", "Hello friends over http", None, [])
    async with _client() as client:
        lst = await client.get("/api/v1/whatsapp/campaigns/templates", headers=h)
        assert lst.status_code == 200 and tpl["name"] in [t["name"] for t in lst.json()["data"]["items"]]
        made = await client.post("/api/v1/whatsapp/campaigns/templates", json={"title": "Made", "body": "A written message here", "footer": "", "examples": []}, headers=h)
        assert made.status_code == 200, made.text
        bad = await client.post("/api/v1/whatsapp/campaigns/templates", json={"title": "Bad", "body": "{{1}} start", "examples": ["x"]}, headers=h)
        assert bad.status_code == 400
        made_name = made.json()["data"]["name"]
        created = await client.post("/api/v1/whatsapp/campaigns", json={"name": "Dr", "image_url": IMG, "template_name": tpl["name"], "params": []}, headers=h)
        assert created.status_code == 200, created.text
        cid = created.json()["data"]["id"]
        edit = await client.put(f"/api/v1/whatsapp/campaigns/{cid}", json={"template_name": made_name, "params": [], "name": "Dr2"}, headers=h)
        assert edit.status_code == 200 and edit.json()["data"]["template_name"] == made_name
        gone = await client.delete(f"/api/v1/whatsapp/campaigns/{cid}", headers=h)
        assert gone.status_code == 200
        assert (await client.get(f"/api/v1/whatsapp/campaigns/{cid}", headers=h)).status_code == 404
        hid = await client.post(f"/api/v1/whatsapp/campaigns/templates/{made_name}/hide", headers=h)
        assert hid.status_code == 200
        names = [t["name"] for t in (await client.get("/api/v1/whatsapp/campaigns/templates", headers=h)).json()["data"]["items"]]
        assert made_name not in names
        # nobody but an admin
        from tests.factories import make_customer

        ch = _auth(await make_customer(db), "customer")
        assert (await client.get("/api/v1/whatsapp/campaigns/templates", headers=ch)).status_code in (401, 403)
        assert (await client.post("/api/v1/whatsapp/campaigns/templates", json={"title": "Zz", "body": "Hello friends"}, headers=ch)).status_code in (401, 403)
    await db.audit_logs.delete_many({"target_id": {"$in": [cid, made_name, tpl["name"]]}})


# ------------------------------------------------------------------ retries

async def _finished_with_held_back(db, city, *, hours_ago=25, reason="not_delivered_by_meta", n=3):
    await make_people(db, n, city)
    sel = sel_all(city)
    c = await svc.create_draft(db, Actor("x"), "R", "Hello", IMG)
    await svc.send_campaign(db, Actor("x"), str(c["_id"]), sel, n)
    await run_all(db)
    when = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    await db[svc.RECIPIENTS].update_many(
        {"campaign_id": c["_id"]},
        {"$set": {"status": "failed", "reason": reason, "failed_at": when, "error": "131049 held back", "delivery_status": "failed"}},
    )
    await db[svc.CAMPAIGNS].update_one({"_id": c["_id"]}, {"$set": {"finished_at": when}})
    return c


async def test_retry_only_after_a_day_and_only_held_back_people(db, city):
    c = await _finished_with_held_back(db, city, hours_ago=3)
    rid = str(c["_id"])
    st = await svc.retry_state(db, await svc.get_campaign(db, rid))
    assert st["waiting"] == 3 and st["due"] == 0 and st["next_at"] and not st["can_retry"]
    with pytest.raises(BadRequestException):
        await svc.retry_failed(db, rid)
    # a number that is not on WhatsApp is never retried
    await db[svc.RECIPIENTS].update_many({"campaign_id": c["_id"]}, {"$set": {"failed_at": datetime.now(timezone.utc) - timedelta(hours=30)}})
    one = await db[svc.RECIPIENTS].find_one({"campaign_id": c["_id"]})
    await db[svc.RECIPIENTS].update_one({"_id": one["_id"]}, {"$set": {"reason": "not_on_whatsapp"}})
    out = await svc.retry_failed(db, rid)
    assert out["requeued"] == 2
    assert (await db[svc.RECIPIENTS].find_one({"_id": one["_id"]}))["status"] == "failed"


async def test_retry_sends_again_and_gives_up_after_two_rounds(db, city, monkeypatch):
    c = await _finished_with_held_back(db, city)
    rid = str(c["_id"])
    sent_before = await db.whatsapp_outbox.count_documents({"kind": "campaign", "campaign_id": rid})
    for round_no in (1, 2):
        out = await svc.retry_failed(db, rid)
        assert out["requeued"] == 3 and out["status"] == "sending"
        await run_all(db)
        rows = await db[svc.RECIPIENTS].find({"campaign_id": c["_id"]}).to_list(10)
        assert all(r["status"] == "sent" and r["retry_round"] == round_no for r in rows), rows
        assert all(r.get("last_reason") == "not_delivered_by_meta" for r in rows)
        # Meta holds them back again (webhook says failed)
        await db[svc.RECIPIENTS].update_many(
            {"campaign_id": c["_id"]},
            {"$set": {"status": "failed", "reason": "not_delivered_by_meta", "failed_at": datetime.now(timezone.utc) - timedelta(hours=25)}},
        )
    assert await db.whatsapp_outbox.count_documents({"kind": "campaign", "campaign_id": rid}) == sent_before + 6
    st = await svc.retry_state(db, await svc.get_campaign(db, rid))
    assert st["given_up"] == 3 and st["waiting"] == 0 and not st["can_retry"]
    with pytest.raises(BadRequestException):
        await svc.retry_failed(db, rid)
    assert (await svc.get_campaign(db, rid))["status"] == "done"


async def test_retry_needs_a_finished_campaign_and_a_ready_template(db, city, monkeypatch):
    c = await _finished_with_held_back(db, city)
    await db[svc.CAMPAIGNS].update_one({"_id": c["_id"]}, {"$set": {"status": "sending"}})
    with pytest.raises(ConflictException):
        await svc.retry_failed(db, str(c["_id"]))


async def test_auto_sweep_respects_hours_and_runs_once(db, city, monkeypatch):
    c = await _finished_with_held_back(db, city)
    monkeypatch.setattr(svc, "_inside_retry_window", lambda now: False)
    assert await svc.auto_retry_sweep(db) == 0
    monkeypatch.setattr(svc, "_inside_retry_window", lambda now: True)
    assert await svc.auto_retry_sweep(db) == 3
    assert await svc.auto_retry_sweep(db) == 0, "the campaign is sending now - nothing is queued twice"
    await run_all(db)
    assert (await svc.get_campaign(db, str(c["_id"])))["status"] == "done"


async def test_retry_endpoint_and_progress_report(db, city):
    admin = await db.users.find_one({"role": "admin"})
    h = _auth(str(admin["_id"]), "admin", None, admin.get("token_version", 0))
    c = await _finished_with_held_back(db, city)
    cid = str(c["_id"])
    async with _client() as client:
        prog = (await client.get(f"/api/v1/whatsapp/campaigns/{cid}", headers=h)).json()["data"]
        assert prog["retry"]["due"] == 3 and prog["retry"]["max_rounds"] == 2 and prog["failure_reasons"] == {"not_delivered_by_meta": 3}
        r = await client.post(f"/api/v1/whatsapp/campaigns/{cid}/retry", headers=h)
        assert r.status_code == 200 and r.json()["data"]["requeued"] == 3
        again = await client.post(f"/api/v1/whatsapp/campaigns/{cid}/retry", headers=h)
        assert again.status_code in (400, 409)
    await db.audit_logs.delete_many({"target_id": cid})
