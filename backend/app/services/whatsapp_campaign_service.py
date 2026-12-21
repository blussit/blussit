"""
Festival / broadcast campaigns (Admin -> WhatsApp -> Campaigns).

One image + one message to a chosen part of the customer base through the
MARKETING template `blussit_festival_greeting` (whatsapp_campaign_template).

Shape of the machinery:
  * `wa_campaigns` - one row per campaign: details, status
    (draft -> queued -> sending -> done | cancelled | stopped), the frozen
    audience `selection`, the confirmed recipient count, drain lease.
  * `wa_campaign_recipients` - one row per person, unique on
    (campaign_id, user_id) so enqueueing twice can never double a person.
    queued -> sending (120 s lease) -> sent | failed | skipped; Meta's status
    webhook later moves a sent row to delivered / read / failed.
  * The API never loops over the audience: "Send" validates, freezes the
    selection and returns. The WORKER (`run_pass`, from main.py's campaign
    loop) turns the selection into recipient rows in batches of 1 000
    (resumable by _id cursor), then drains them at the token-bucket rate. A
    crash or redeploy loses nothing: leases expire, a row that was already
    handed to Meta is detected through its outbox row instead of re-sent.
  * Selection = {mode all|none|ids, filter, excluded_ids, included_ids};
    eligibility (customer, active, valid 10-digit mobile, not opted out, not
    a staff / business number) is part of EVERY resolution and re-checked
    when the message is actually sent.

Consent: the only marketing consent the app tracks is the opt-OUT flag
`users.marketing_opt_out` (set by "STOP", Meta's 131050 and the profile
switch). There is no explicit opt-in, so "eligible" means "not opted out".
"""
import asyncio
import logging
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ASCENDING, DESCENDING, ReturnDocument, UpdateOne
from pymongo.errors import BulkWriteError

from app.core.config import settings
from app.core.exceptions import BadRequestException, ConflictException, NotFoundException
from app.schemas.whatsapp_campaign_schema import AudienceFilter, Selection
from app.services.whatsapp_campaign_template import (
    FESTIVAL_BODY,
    FESTIVAL_TEMPLATE_LANGUAGE,
    FOOTER_TEXT,
    festival_template_name,
    resolve_festival_template,
    render_body,
    render_message,
    sanitize_message,
)
from app.services.whatsapp_service import SendOutcome, get_whatsapp_provider, mask_phone
from app.utils.phone import is_business_whatsapp_number, validate_indian_mobile

logger = logging.getLogger(__name__)

CAMPAIGNS = "wa_campaigns"
RECIPIENTS = "wa_campaign_recipients"
STATE = "wa_campaign_state"
SETTINGS_KEY = "whatsapp_campaign_settings"
IST = ZoneInfo("Asia/Kolkata")

ACTIVE_STATUSES = ("queued", "sending")
LEASE_SECONDS = 120
DRAIN_LEASE_SECONDS = 45
MATERIALIZE_BATCH = 1000
SEND_BATCH = 20
MAX_ATTEMPTS = 3
QUERY_MS = 20000

# Retrying people Meta held back. Only for numbers that ARE on WhatsApp (so never
# "not on WhatsApp", invalid, opted-out), at most twice, a day apart - Meta
# advises waiting a day, so an immediate retry would just burn the two tries.
RETRYABLE_REASONS = ("not_delivered_by_meta", "experiment_holdout")
MAX_RETRY_ROUNDS = 2
RETRY_GAP = timedelta(hours=24)
RETRY_WINDOW_IST = (10, 19)  # automatic retries go out between 10:00 and 19:00 IST only

# Meta error codes (Cloud API error reference).
# This person can't be messaged - the campaign carries on without them.
PERSON_ERRORS = {
    131026: "not_on_whatsapp",   # undeliverable: not a WhatsApp number / can't receive
    131021: "invalid_number",    # recipient is the sender
    131030: "invalid_number",    # not in the allowed list (test numbers)
    100: "invalid_number",       # invalid parameter (bad phone shape)
    131050: "opted_out",         # user stopped marketing messages
    131049: "not_delivered_by_meta",  # Meta withheld it to keep the ecosystem healthy
    131047: "window_closed",
    130472: "experiment_holdout",
}
# Everything after this would fail the same way - stop the whole campaign.
STOP_ERRORS = {
    132000: "Meta rejected the template parameters (count mismatch)",
    132001: "The template does not exist in this language",
    132005: "Meta could not translate the template text",
    132007: "The template content breaks WhatsApp policy",
    132012: "Template parameter format mismatch",
    132015: "The template is paused by Meta (quality)",
    132016: "The template is disabled by Meta",
    131048: "Meta's spam rate limit was hit - the sender quality is at risk",
    131042: "A business payment problem blocks sending (check Meta billing)",
    131031: "The WhatsApp account is locked or restricted",
    368: "The WhatsApp account is temporarily blocked for policy violations",
    131056: None,  # per-pair rate limit: handled as retry below
}
RETRY_ERRORS = {130429: "throughput", 131056: "pair_rate_limit", 80007: "rate_limit"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


async def ensure_campaign_indexes(db: AsyncIOMotorDatabase) -> None:
    await db[CAMPAIGNS].create_index([("created_at", DESCENDING)])
    await db[CAMPAIGNS].create_index([("status", ASCENDING), ("created_at", ASCENDING)])
    r = db[RECIPIENTS]
    await r.create_index([("campaign_id", 1), ("user_id", 1)], unique=True, name="uniq_campaign_recipient")
    await r.create_index([("campaign_id", 1), ("status", 1), ("next_at", 1), ("_id", 1)], name="campaign_claim")
    await r.create_index([("campaign_id", 1), ("status", 1), ("lease_until", 1)], name="campaign_lease")
    await r.create_index("wamid", sparse=True)
    await r.create_index("sent_at", sparse=True)
    await r.create_index("created_at", expireAfterSeconds=400 * 24 * 3600)
    await db.whatsapp_outbox.create_index("campaign_recipient_id", sparse=True)


# ----------------------------------------------------------------------
# Limits (env defaults; a cost override already stored in `settings` is honoured)
# ----------------------------------------------------------------------

async def get_limits(db: AsyncIOMotorDatabase) -> dict:
    doc = await db.settings.find_one({"key": SETTINGS_KEY}, {"value": 1})
    value = (doc or {}).get("value") or {}
    cost = value.get("whatsapp_marketing_cost_paise")
    return {
        "whatsapp_marketing_cost_paise": int(cost) if isinstance(cost, int) and cost >= 0 else int(settings.WHATSAPP_MARKETING_COST_PAISE),
        "rate_per_second": max(1, int(settings.WHATSAPP_CAMPAIGN_RATE_PER_SECOND)),
        "max_recipients": max(1, int(settings.WHATSAPP_CAMPAIGN_MAX_RECIPIENTS)),
        "daily_cap": max(1, int(settings.WHATSAPP_CAMPAIGN_DAILY_CAP)),
    }


# ----------------------------------------------------------------------
# Audience
# ----------------------------------------------------------------------

def _oids(values: list[str]) -> list[ObjectId]:
    out = []
    for v in values or []:
        if isinstance(v, str) and ObjectId.is_valid(v):
            out.append(ObjectId(v))
    return out


def _day_start_utc(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=IST).astimezone(timezone.utc)


async def _staff_phone_exclusions(db: AsyncIOMotorDatabase) -> list[str]:
    phones = await db.users.distinct("phone", {"role": {"$ne": "customer"}, "phone": {"$type": "string"}})
    out = set()
    for p in phones:
        local = validate_indian_mobile(p)
        if local:
            out.update({local, f"91{local}"})
    business = validate_indian_mobile(settings.WHATSAPP_BUSINESS_NUMBER or "")
    if business:
        out.update({business, f"91{business}"})
    return sorted(out)


async def eligible_match(db: AsyncIOMotorDatabase) -> dict:
    """The people a marketing broadcast may ever reach."""
    staff = await _staff_phone_exclusions(db)
    phone_cond: dict = {"$regex": r"^[6-9][0-9]{9}$"}
    if staff:
        phone_cond["$nin"] = staff
    return {
        "role": "customer",
        "status": "active",
        "is_deleted": {"$ne": True},
        "marketing_opt_out": {"$ne": True},
        "phone": phone_cond,
    }


async def filter_conditions(db: AsyncIOMotorDatabase, f: AudienceFilter) -> list[dict]:
    conds: list[dict] = []
    search = (f.search or "").strip()
    if search:
        digits = re.sub(r"\D", "", search)
        if digits and len(digits) >= 3 and re.fullmatch(r"[\d\s+\-]+", search):
            conds.append({"phone": {"$regex": f"{re.escape(digits[-10:] if len(digits) > 10 else digits)}"}})
        else:
            conds.append({"full_name": {"$regex": re.escape(search), "$options": "i"}})
    if f.center_id:
        conds.append({"home_center_id": f.center_id})
    if f.city:
        from app.services.city_pricing import city_tag_regex

        # the city itself, or an old combined name that lists it ("Noida/Greater Noida")
        conds.append({"home_city": {"$regex": city_tag_regex(f.city), "$options": "i"}})
    if f.no_booking:
        conds.append({"$or": [{"last_booking_at": None}, {"last_booking_at": {"$exists": False}}]})
    else:
        rng: dict = {}
        if f.last_booking_from:
            rng["$gte"] = _day_start_utc(f.last_booking_from)
        if f.last_booking_to:
            rng["$lt"] = _day_start_utc(f.last_booking_to + timedelta(days=1))
        if rng:
            conds.append({"last_booking_at": rng})
    if f.bookings_min:
        conds.append({"bookings_count": {"$gte": f.bookings_min}})
    if f.bookings_max is not None:
        conds.append({"$or": [{"bookings_count": {"$lte": f.bookings_max}}, {"bookings_count": {"$exists": False}}]})
    if f.has_active_plan is not None:
        ids = await db.user_subscriptions.distinct(
            "customer_id", {"status": "active", "is_deleted": {"$ne": True}}
        )
        oids = _oids([str(i) for i in ids])
        conds.append({"_id": {"$in": oids} if f.has_active_plan else {"$nin": oids}})
    return conds


async def selection_match(db: AsyncIOMotorDatabase, sel: Selection, *, after_id: ObjectId | None = None) -> dict | None:
    """The Mongo filter for a selection; None = provably nobody."""
    base = await eligible_match(db)
    conds: list[dict] = [base]
    if sel.mode == "all":
        conds += await filter_conditions(db, sel.filter)
        excluded = _oids(sel.excluded_ids)
        if excluded:
            conds.append({"_id": {"$nin": excluded}})
    else:
        included = _oids(sel.included_ids)
        if not included:
            return None
        conds.append({"_id": {"$in": included}})
    if after_id is not None:
        conds.append({"_id": {"$gt": after_id}})
    return {"$and": conds}


async def count_selection(db: AsyncIOMotorDatabase, sel: Selection) -> int:
    match = await selection_match(db, sel)
    if match is None:
        return 0
    return await db.users.count_documents(match, maxTimeMS=QUERY_MS)


async def list_audience(
    db: AsyncIOMotorDatabase, f: AudienceFilter, sel: Selection | None, page: int, page_size: int, after: str | None = None,
) -> dict:
    base = await eligible_match(db)
    conds = [base, *await filter_conditions(db, f)]
    match = {"$and": conds}
    total = await db.users.count_documents(match, maxTimeMS=QUERY_MS)
    page_size = max(1, min(int(page_size), 100))
    page = max(1, int(page))
    query = dict(match)
    skip = 0
    if after and ObjectId.is_valid(after):
        query = {"$and": [*conds, {"_id": {"$gt": ObjectId(after)}}]}
    else:
        skip = (page - 1) * page_size
    cursor = db.users.find(
        query, {"full_name": 1, "phone": 1, "home_city": 1, "home_center_id": 1, "last_booking_at": 1, "bookings_count": 1},
        max_time_ms=QUERY_MS,
    ).sort("_id", 1).skip(skip).limit(page_size)
    rows = await cursor.to_list(page_size)
    ids = [str(r["_id"]) for r in rows]
    plan_holders = set()
    if ids:
        plan_holders = set(await db.user_subscriptions.distinct(
            "customer_id", {"customer_id": {"$in": ids}, "status": "active", "is_deleted": {"$ne": True}}
        ))
    centers = {str(c["_id"]): c.get("name") for c in await db.service_centers.find({}, {"name": 1}).to_list(500)}
    excluded = set(sel.excluded_ids) if sel else set()
    included = set(sel.included_ids) if sel else set()
    out = []
    for r in rows:
        uid = str(r["_id"])
        selected = (uid not in excluded) if (sel and sel.mode == "all") else (uid in included)
        out.append({
            "id": uid, "name": r.get("full_name") or "", "phone": r.get("phone"), "city": r.get("home_city"),
            "center": centers.get(r.get("home_center_id") or ""), "center_id": r.get("home_center_id"),
            "last_booking_at": _aware(r.get("last_booking_at")).isoformat() if r.get("last_booking_at") else None,
            "bookings_count": int(r.get("bookings_count") or 0), "has_active_plan": uid in plan_holders, "selected": selected,
        })
    return {
        "items": out, "total": total, "page": page, "page_size": page_size,
        "next_after": ids[-1] if len(ids) == page_size else None,
    }


# ----------------------------------------------------------------------
# Campaign documents
# ----------------------------------------------------------------------

def _public(c: dict) -> dict:
    def iso(v):
        return _aware(v).isoformat() if v else None

    return {
        "id": str(c["_id"]), "name": c.get("name"), "template_name": c.get("template_name"), "image_url": c.get("image_url"),
        "message": c.get("message"), "rendered_message": render_campaign(c), "footer": _footer_of(c), "params": c.get("params"),
        "template_title": c.get("template_title"), "status": c.get("status"),
        "created_by": c.get("created_by"), "created_by_name": c.get("created_by_name"), "created_at": iso(c.get("created_at")),
        "started_at": iso(c.get("started_at")), "finished_at": iso(c.get("finished_at")), "cancelled_at": iso(c.get("cancelled_at")),
        "stop_reason": c.get("stop_reason"), "waiting_reason": c.get("waiting_reason"),
        "total_recipients": int(c.get("total_recipients") or 0), "cost_estimate_paise": int(c.get("cost_estimate_paise") or 0),
        "counts": c.get("counts") or _empty_counts(), "selection_summary": c.get("selection_summary"),
    }


def render_campaign(c: dict) -> str:
    """What the customer reads under the picture: the chosen template with its values filled in
    (a campaign made before templates were selectable used the fixed festival wrapper)."""
    if c.get("template_body"):
        return render_body(c["template_body"], c.get("params") or [])
    return render_message(c.get("message") or "")


def _footer_of(c: dict) -> str | None:
    return c.get("template_footer") if c.get("template_body") else FOOTER_TEXT


def _empty_counts() -> dict:
    return {"queued": 0, "sent": 0, "delivered": 0, "read": 0, "failed": 0, "skipped": 0}


async def validate_image_url(db: AsyncIOMotorDatabase, url: str) -> str:
    """Only a picture uploaded through the campaign upload (recorded in
    `uploaded_photos`); Meta fetches it, so with the real provider it must
    be a public https URL."""
    from app.core.storage import PHOTO_RECORDS, photo_key_for_url

    key = photo_key_for_url(url)
    if not key or not await db[PHOTO_RECORDS].find_one({"_id": key}, {"_id": 1}):
        raise BadRequestException("Upload the festival image first - use the image upload")
    if settings.WHATSAPP_PROVIDER == "meta_cloud":
        host = re.sub(r"^https?://", "", url).split("/")[0].split(":")[0].lower()
        if not url.startswith("https://") or host in ("localhost", "127.0.0.1", "0.0.0.0") or host.startswith(("10.", "192.168.")):
            raise BadRequestException("WhatsApp can only fetch a public https image - set up public image storage (R2) first")
    return url


async def _resolve_template(db: AsyncIOMotorDatabase, template_name: str | None) -> dict:
    """The template a campaign will use: {name, language, title, body, footer, param_count}.
    No name = the original fixed-wrapper festival template (older campaigns / API callers)."""
    from app.services.whatsapp_campaign_template import get_campaign_template
    from app.services.whatsapp_crm_service import split_version

    base = festival_template_name()
    if not template_name or split_version(template_name)[0] == split_version(base)[0]:
        return {"name": base, "language": FESTIVAL_TEMPLATE_LANGUAGE, "title": "Festival Greeting", "body": FESTIVAL_BODY,
                "footer": FOOTER_TEXT, "param_count": 1}
    row = await get_campaign_template(db, template_name)
    if not row:
        raise BadRequestException("That template does not exist - pick one from the list")
    return {"name": row["name"], "language": row["language"], "title": row["title"], "body": row["body"], "footer": row["footer"],
            "param_count": row["param_count"]}


def _clean_params(tpl: dict, params: list[str] | None, message: str | None = None) -> list[str]:
    values = list(params) if params is not None else ([message] if message is not None and tpl["param_count"] == 1 else [])
    if len(values) != tpl["param_count"]:
        n = tpl["param_count"]
        raise BadRequestException("This template needs no values" if n == 0 else f"This template needs {n} value{'s' if n > 1 else ''} filled in")
    out = []
    for i, v in enumerate(values, 1):
        try:
            out.append(sanitize_message(v))
        except BadRequestException as exc:
            raise BadRequestException(f"Fill in value {i}" if tpl["param_count"] > 1 else exc.message) from exc
    return out


def _template_fields(tpl: dict, params: list[str]) -> dict:
    return {"template_name": tpl["name"], "template_language": tpl["language"], "template_title": tpl["title"],
            "template_body": tpl["body"], "template_footer": tpl["footer"], "params": params, "message": params[0] if params else ""}


async def create_draft(
    db: AsyncIOMotorDatabase, actor, name: str, message: str | None, image_url: str,
    template_name: str | None = None, params: list[str] | None = None,
) -> dict:
    tpl = await _resolve_template(db, template_name)
    values = _clean_params(tpl, params, message)
    doc = {
        "name": name.strip(), **_template_fields(tpl, values),
        "image_url": await validate_image_url(db, image_url), "status": "draft",
        "created_by": actor.id, "created_by_name": getattr(actor, "full_name", None) or getattr(actor, "name", None),
        "created_at": _utcnow(), "counts": _empty_counts(), "total_recipients": 0,
    }
    doc["_id"] = (await db[CAMPAIGNS].insert_one(doc)).inserted_id
    return doc


async def get_campaign(db: AsyncIOMotorDatabase, campaign_id: str) -> dict:
    if not ObjectId.is_valid(campaign_id):
        raise NotFoundException("Campaign not found")
    c = await db[CAMPAIGNS].find_one({"_id": ObjectId(campaign_id)})
    if not c:
        raise NotFoundException("Campaign not found")
    return c


async def update_draft(db: AsyncIOMotorDatabase, campaign_id: str, changes: dict) -> dict:
    c = await get_campaign(db, campaign_id)
    if c["status"] != "draft":
        raise ConflictException("Only a draft can be edited")
    sets: dict = {}
    if changes.get("name") is not None:
        sets["name"] = changes["name"].strip()
    if any(changes.get(k) is not None for k in ("template_name", "params", "message")):
        tpl = await _resolve_template(db, changes.get("template_name") or c.get("template_name"))
        values = _clean_params(tpl, changes.get("params") if changes.get("params") is not None else (
            None if changes.get("message") is not None or changes.get("template_name") else c.get("params")), changes.get("message"))
        sets.update(_template_fields(tpl, values))
    if changes.get("image_url") is not None:
        sets["image_url"] = await validate_image_url(db, changes["image_url"])
    if sets:
        await db[CAMPAIGNS].update_one({"_id": c["_id"], "status": "draft"}, {"$set": sets})
    return await get_campaign(db, campaign_id)


async def delete_draft(db: AsyncIOMotorDatabase, campaign_id: str) -> None:
    c = await get_campaign(db, campaign_id)
    if c["status"] != "draft":
        raise ConflictException("Only a draft can be deleted")
    await db[CAMPAIGNS].delete_one({"_id": c["_id"], "status": "draft"})


async def list_campaigns(db: AsyncIOMotorDatabase, page: int = 1, page_size: int = 20) -> dict:
    page_size = max(1, min(page_size, 100))
    total = await db[CAMPAIGNS].count_documents({})
    rows = await db[CAMPAIGNS].find({}).sort("created_at", -1).skip((max(1, page) - 1) * page_size).limit(page_size).to_list(page_size)
    items = []
    for c in rows:
        if c["status"] in ACTIVE_STATUSES:
            c["counts"] = await recount(db, c["_id"], persist=False)
        items.append(_public(c))
    return {"items": items, "total": total, "page": page, "page_size": page_size}


async def recount(db: AsyncIOMotorDatabase, campaign_oid: ObjectId, persist: bool = True) -> dict:
    """Counts straight from the recipient rows (the source of truth)."""
    counts = _empty_counts()
    async for g in db[RECIPIENTS].aggregate([
        {"$match": {"campaign_id": campaign_oid}},
        {"$group": {"_id": {"s": "$status", "r": {"$ifNull": ["$delivery_rank", 0]}}, "n": {"$sum": 1}}},
    ], maxTimeMS=QUERY_MS):
        status, rank, n = g["_id"]["s"], g["_id"]["r"], g["n"]
        if status in ("queued", "sending"):
            counts["queued"] += n
        elif status == "sent":
            counts["sent"] += n
            if rank >= 1:
                counts["delivered"] += n
            if rank >= 2:
                counts["read"] += n
        elif status == "failed":
            counts["failed"] += n
        elif status == "skipped":
            counts["skipped"] += n
    if persist:
        await db[CAMPAIGNS].update_one({"_id": campaign_oid}, {"$set": {"counts": counts}})
    return counts


async def progress(db: AsyncIOMotorDatabase, campaign_id: str) -> dict:
    c = await get_campaign(db, campaign_id)
    c["counts"] = await recount(db, c["_id"], persist=c["status"] not in ACTIVE_STATUSES and c["status"] != "draft")
    out = _public(c)
    out["materialized_count"] = int(c.get("materialized_count") or 0)
    out["retry"] = await retry_state(db, c)
    out["failure_reasons"] = {
        g["_id"] or "unknown": g["n"]
        async for g in db[RECIPIENTS].aggregate([
            {"$match": {"campaign_id": c["_id"], "status": {"$in": ["failed", "skipped"]}}},
            {"$group": {"_id": "$reason", "n": {"$sum": 1}}},
        ], maxTimeMS=QUERY_MS)
    }
    return out


async def list_recipients(db: AsyncIOMotorDatabase, campaign_id: str, status: str | None, page: int, page_size: int) -> dict:
    c = await get_campaign(db, campaign_id)
    q: dict = {"campaign_id": c["_id"]}
    if status in ("queued", "sending", "sent", "failed", "skipped"):
        q["status"] = status
    page_size = max(1, min(page_size, 100))
    total = await db[RECIPIENTS].count_documents(q, maxTimeMS=QUERY_MS)
    rows = await db[RECIPIENTS].find(q).sort("_id", 1).skip((max(1, page) - 1) * page_size).limit(page_size).to_list(page_size)
    return {
        "items": [{
            "id": str(r["_id"]), "user_id": r.get("user_id"), "phone": mask_phone(r.get("phone")), "status": r.get("status"),
            "delivery_status": r.get("delivery_status"), "reason": r.get("reason"), "error": r.get("error"),
            "attempts": r.get("attempts", 0), "retry_round": int(r.get("retry_round") or 0),
        } for r in rows],
        "total": total, "page": page, "page_size": page_size,
    }


# ----------------------------------------------------------------------
# Template readiness, quote, test, send, cancel
# ----------------------------------------------------------------------

async def template_state(db: AsyncIOMotorDatabase, name: str | None = None) -> dict:
    """Is the campaign's template usable now? The log provider needs no approval; with
    Meta the template must be APPROVED and not switched off. `name` is the template the
    campaign chose; none (or the original festival template) follows its newest
    resubmitted version (`resolve_festival_template`). `name` / `language` are what a
    send uses."""
    from app.services.whatsapp_crm_service import split_version

    base = festival_template_name()
    legacy = not name or split_version(name)[0] == split_version(base)[0]
    shown = base if legacy else name
    if settings.WHATSAPP_PROVIDER != "meta_cloud":
        return {"name": shown, "ready": True, "status": "LOG_PROVIDER", "language": FESTIVAL_TEMPLATE_LANGUAGE,
                "note": "Dev mode - messages are only logged", "can_submit": False}
    row = await resolve_festival_template(db) if legacy else await db.whatsapp_templates.find_one({"name": name})
    if not row:
        return {"name": shown, "ready": False, "status": "NOT_SUBMITTED", "language": None, "can_submit": legacy,
                "note": "Submit the template to Meta first" if legacy else "This template no longer exists"}
    status = row.get("status") or "UNKNOWN"
    ready = status == "APPROVED" and not row.get("disabled")
    note = "" if ready else (
        (f"Meta rejected it: {row.get('rejected_reason')}" if row.get("rejected_reason") and status == "REJECTED" else None)
        or ("Switched off by an admin" if row.get("disabled") else None)
        or ("Waiting for Meta's review - usually minutes to a few hours" if status in ("PENDING", "IN_APPEAL") else f"Template is {status}")
    )
    return {"name": row["name"], "ready": ready, "status": status, "language": row.get("language") or FESTIVAL_TEMPLATE_LANGUAGE,
            "note": note, "can_submit": legacy and status not in ("APPROVED", "PENDING", "IN_APPEAL", "PAUSED")}


async def refresh_template_state(db: AsyncIOMotorDatabase) -> dict:
    """Template state after asking Meta for the latest review result (at most about once every
    20 seconds across all instances, so a button can't hammer Meta)."""
    if settings.WHATSAPP_PROVIDER == "meta_cloud":
        from app.services.whatsapp_crm_service import WhatsAppCrmService

        await WhatsAppCrmService(db).sync_templates_if_due(max_age_minutes=0.33)
    return await template_state(db)


async def submit_template(db: AsyncIOMotorDatabase) -> dict:
    """Admin pressed "Submit Template To Meta". Returns the state plus a plain-words note."""
    from app.services.whatsapp_campaign_template import submit_festival_template

    if settings.WHATSAPP_PROVIDER != "meta_cloud":
        raise BadRequestException("WhatsApp is in log-only mode here - templates can only be submitted with the Meta Cloud provider")
    result = await submit_festival_template(db)
    if result.get("status") == "ERROR":
        raise BadRequestException(result.get("note") or "Meta did not accept the template")
    state = await template_state(db)
    note = (
        "Already submitted - press Check Status for Meta's answer" if result.get("note") == "already exists"
        else "Submitted - Meta usually answers within minutes to a few hours. Press Check Status to refresh."
    )
    return {**state, "submitted": result.get("note") != "already exists", "message": note}


async def _sent_last_24h(db: AsyncIOMotorDatabase) -> int:
    return await db[RECIPIENTS].count_documents({"sent_at": {"$gte": _utcnow() - timedelta(hours=24)}}, maxTimeMS=QUERY_MS)


async def quote(db: AsyncIOMotorDatabase, campaign: dict, sel: Selection) -> dict:
    limits = await get_limits(db)
    count = await count_selection(db, sel)
    sent_24h = await _sent_last_24h(db)
    tpl = await template_state(db, campaign.get("template_name"))
    problems = []
    if count == 0:
        problems.append("Nobody is selected")
    if count > limits["max_recipients"]:
        problems.append(f"{count} people is above the per-campaign limit of {limits['max_recipients']}")
    if count + sent_24h > limits["daily_cap"]:
        problems.append(f"The daily limit is {limits['daily_cap']} messages and {sent_24h} already went out in the last 24 hours")
    if not tpl["ready"]:
        problems.append(f"The template is not ready ({tpl['status']})")
    running = await _other_running(db, campaign["_id"])
    if running:
        problems.append(f"Another campaign is running ({running.get('name')})")
    return {
        "recipient_count": count, "cost_paise": count * limits["whatsapp_marketing_cost_paise"],
        "cost_per_message_paise": limits["whatsapp_marketing_cost_paise"],
        "eta_seconds": int(count / limits["rate_per_second"]) + (1 if count else 0), "rate_per_second": limits["rate_per_second"],
        "max_recipients": limits["max_recipients"], "daily_cap": limits["daily_cap"], "sent_last_24h": sent_24h,
        "template": tpl, "problems": problems, "can_send": not problems,
        "image_url": campaign["image_url"], "message": campaign.get("message"), "rendered_message": render_campaign(campaign),
        "footer": _footer_of(campaign),
        "consent_note": "Marketing goes to customers who have not opted out (STOP). Staff, invalid and inactive numbers are always left out.",
    }


async def _other_running(db: AsyncIOMotorDatabase, campaign_oid: ObjectId) -> dict | None:
    return await db[CAMPAIGNS].find_one(
        {"status": {"$in": [*ACTIVE_STATUSES, "enqueuing"]}, "_id": {"$ne": campaign_oid}}, {"name": 1}
    )


async def send_test(db: AsyncIOMotorDatabase, actor, campaign_id: str) -> dict:
    """One real send of this campaign to the admin's OWN number."""
    c = await get_campaign(db, campaign_id)
    me = await db.users.find_one({"_id": ObjectId(actor.id)}, {"phone": 1}) if ObjectId.is_valid(actor.id) else None
    phone = validate_indian_mobile((me or {}).get("phone") or "")
    if not phone:
        raise BadRequestException("Add your own mobile number to your profile first")
    tpl = await template_state(db, c.get("template_name"))
    if not tpl["ready"]:
        raise BadRequestException(f"The template is not ready ({tpl['status']}) - Meta must approve it first")
    recent = await db.whatsapp_outbox.count_documents(
        {"kind": "campaign_test", "created_at": {"$gte": _utcnow() - timedelta(hours=1)}, "tester_id": actor.id}
    )
    if recent >= 10:
        raise BadRequestException("Too many test messages this hour - try again later")
    outcome = await get_whatsapp_provider(db).send_header_image_template_outcome(
        phone, tpl["name"], tpl.get("language") or FESTIVAL_TEMPLATE_LANGUAGE, c["image_url"], _params_of(c),
        extra={"kind": "campaign_test", "campaign_id": str(c["_id"]), "tester_id": actor.id},
    )
    if not outcome.ok:
        raise BadRequestException(f"WhatsApp did not accept the test message ({outcome.error or outcome.reason or 'unknown error'})")
    return {"sent_to": mask_phone(phone)}


async def _claim_running_slot(db: AsyncIOMotorDatabase, campaign_oid: ObjectId) -> bool:
    """One running campaign at a time: an atomic claim on a single state row
    (self-healing if its holder is gone or no longer active)."""
    state = db[STATE]
    await state.update_one({"_id": "running"}, {"$setOnInsert": {"campaign_id": None}}, upsert=True)
    got = await state.update_one({"_id": "running", "campaign_id": None}, {"$set": {"campaign_id": campaign_oid, "at": _utcnow()}})
    if got.modified_count:
        return True
    holder = (await state.find_one({"_id": "running"})) or {}
    if holder.get("campaign_id") == campaign_oid:
        return True
    live = await db[CAMPAIGNS].find_one(
        {"_id": holder.get("campaign_id"), "status": {"$in": [*ACTIVE_STATUSES, "enqueuing"]}}, {"_id": 1}
    )
    if live:
        return False
    swap = await state.update_one(
        {"_id": "running", "campaign_id": holder.get("campaign_id")}, {"$set": {"campaign_id": campaign_oid, "at": _utcnow()}}
    )
    return bool(swap.modified_count)


async def _release_running_slot(db: AsyncIOMotorDatabase, campaign_oid: ObjectId) -> None:
    await db[STATE].update_one({"_id": "running", "campaign_id": campaign_oid}, {"$set": {"campaign_id": None}})


async def send_campaign(db: AsyncIOMotorDatabase, actor, campaign_id: str, sel: Selection, confirm_count: int) -> dict:
    """The single fire. Validates, freezes the selection, flips the campaign
    to `queued` and returns - the worker does the rest. Calling it again for
    a campaign that is already past draft changes nothing (retry-safe)."""
    c = await get_campaign(db, campaign_id)
    if c["status"] != "draft":
        if c["status"] in (*ACTIVE_STATUSES, "done"):
            return {**_public(c), "already_started": True}
        raise ConflictException(f"This campaign is {c['status']} and cannot be sent")
    q = await quote(db, c, sel)
    if not q["can_send"]:
        raise BadRequestException("; ".join(q["problems"]))
    if confirm_count != q["recipient_count"]:
        raise ConflictException(f"The audience is now {q['recipient_count']} people, not {confirm_count} - review and confirm again")
    if not await _claim_running_slot(db, c["_id"]):
        raise ConflictException("Another campaign is running - wait for it to finish or cancel it")
    now = _utcnow()
    limits = await get_limits(db)
    snapshot = sel.model_dump(mode="json")
    doc = await db[CAMPAIGNS].find_one_and_update(
        {"_id": c["_id"], "status": "draft"},
        {"$set": {
            "status": "queued", "queued_at": now, "queued_by": actor.id, "selection": snapshot,
            "selection_summary": {
                "mode": sel.mode, "excluded": len(sel.excluded_ids), "included": len(sel.included_ids),
                "filter": sel.filter.model_dump(mode="json", exclude_none=True, exclude_defaults=True),
            },
            "total_recipients": q["recipient_count"], "cost_estimate_paise": q["cost_paise"], "rate_per_second": limits["rate_per_second"],
            "materialized": False, "materialized_through": None, "materialized_count": 0, "counts": {**_empty_counts(), "queued": q["recipient_count"]},
        }},
        return_document=ReturnDocument.AFTER,
    )
    if doc is None:  # a concurrent send won the draft
        again = await get_campaign(db, campaign_id)
        return {**_public(again), "already_started": True}
    return _public(doc)


async def cancel_campaign(db: AsyncIOMotorDatabase, actor, campaign_id: str) -> dict:
    c = await get_campaign(db, campaign_id)
    if c["status"] == "draft":
        raise ConflictException("A draft has nothing to cancel - delete it instead")
    if c["status"] not in ACTIVE_STATUSES:
        return {**_public(c), "already_finished": True}
    now = _utcnow()
    await db[CAMPAIGNS].update_one(
        {"_id": c["_id"], "status": {"$in": list(ACTIVE_STATUSES)}},
        {"$set": {"status": "cancelled", "cancelled_at": now, "cancelled_by": actor.id, "finished_at": now}},
    )
    await db[RECIPIENTS].update_many(
        {"campaign_id": c["_id"], "status": "queued"}, {"$set": {"status": "skipped", "reason": "cancelled", "updated_at": now}}
    )
    await _release_running_slot(db, c["_id"])
    await recount(db, c["_id"])
    return _public(await get_campaign(db, campaign_id))


# ----------------------------------------------------------------------
# Retrying the people Meta held back
# ----------------------------------------------------------------------

def _retryable_query(campaign_oid: ObjectId, due_before: datetime | None = None) -> dict:
    q: dict = {"campaign_id": campaign_oid, "status": "failed", "reason": {"$in": list(RETRYABLE_REASONS)},
               "retry_round": {"$not": {"$gte": MAX_RETRY_ROUNDS}}}
    if due_before is not None:
        q["failed_at"] = {"$lte": due_before}
    return q


async def retry_state(db: AsyncIOMotorDatabase, c: dict) -> dict:
    """What a retry would do for this campaign: how many held-back people are still within their
    two retries, how many are due now, when the next ones become due, how many used both."""
    now = _utcnow()
    base = {"max_rounds": MAX_RETRY_ROUNDS, "gap_hours": int(RETRY_GAP.total_seconds() // 3600)}
    if c.get("status") != "done":
        return {**base, "waiting": 0, "due": 0, "next_at": None, "given_up": 0, "retried": 0, "can_retry": False}
    col = db[RECIPIENTS]
    waiting = await col.count_documents(_retryable_query(c["_id"]), maxTimeMS=QUERY_MS)
    due = await col.count_documents(_retryable_query(c["_id"], now - RETRY_GAP), maxTimeMS=QUERY_MS)
    given_up = await col.count_documents(
        {"campaign_id": c["_id"], "status": "failed", "reason": {"$in": list(RETRYABLE_REASONS)}, "retry_round": {"$gte": MAX_RETRY_ROUNDS}}, maxTimeMS=QUERY_MS)
    retried = await col.count_documents({"campaign_id": c["_id"], "retry_round": {"$gte": 1}}, maxTimeMS=QUERY_MS)
    next_at = None
    if waiting and not due:
        first = await col.find(_retryable_query(c["_id"]), {"failed_at": 1}).sort("failed_at", 1).limit(1).to_list(1)
        if first and first[0].get("failed_at"):
            next_at = (_aware(first[0]["failed_at"]) + RETRY_GAP).isoformat()
    return {**base, "waiting": waiting, "due": due, "next_at": next_at, "given_up": given_up, "retried": retried, "can_retry": due > 0}


async def retry_failed(db: AsyncIOMotorDatabase, campaign_id: str, actor=None) -> dict:
    """Put the due held-back people back in the queue (the worker sends them). Each person gets at
    most MAX_RETRY_ROUNDS retries; only people Meta held back are retried - never numbers that are
    not on WhatsApp. Safe to call twice: rows that already moved are not matched again."""
    c = await get_campaign(db, campaign_id)
    if c["status"] != "done":
        raise ConflictException("Only a finished campaign can be retried")
    tpl = await template_state(db, c.get("template_name"))
    if not tpl["ready"]:
        raise BadRequestException(f"The template is not ready ({tpl['status']}) - Meta must approve it first")
    now = _utcnow()
    if not await db[RECIPIENTS].count_documents(_retryable_query(c["_id"], now - RETRY_GAP), limit=1):
        state = await retry_state(db, c)
        if state["waiting"]:
            raise BadRequestException("Meta asks for about a day between tries - the next retry opens later")
        raise BadRequestException("Nobody is left to retry")
    if not await _claim_running_slot(db, c["_id"]):
        raise ConflictException("Another campaign is running - try again when it finishes")
    res = await db[RECIPIENTS].update_many(
        _retryable_query(c["_id"], now - RETRY_GAP),
        [{"$set": {
            "status": "queued", "next_at": now, "attempts": 0, "updated_at": now, "retry_at": now,
            "retry_round": {"$add": [{"$ifNull": ["$retry_round", 0]}, 1]},
            "last_reason": "$reason", "last_error": "$error",
        }}, {"$unset": ["reason", "error", "error_code", "wamid", "delivery_status", "delivery_rank", "failed_at", "lease_until", "lease_owner"]}],
    )
    if not res.modified_count:
        await _release_running_slot(db, c["_id"])
        raise BadRequestException("Nobody is left to retry")
    await db[CAMPAIGNS].update_one(
        {"_id": c["_id"], "status": "done"},
        {"$set": {"status": "sending", "last_retry_at": now, "last_retry_by": getattr(actor, "id", None) or "auto", "waiting_reason": None},
         "$unset": {"finished_at": ""}, "$inc": {"retry_runs": 1}},
    )
    await recount(db, c["_id"])
    return {"requeued": res.modified_count, **_public(await get_campaign(db, campaign_id))}


def _inside_retry_window(now: datetime) -> bool:
    hour = now.astimezone(IST).hour
    return RETRY_WINDOW_IST[0] <= hour < RETRY_WINDOW_IST[1]


async def auto_retry_sweep(db: AsyncIOMotorDatabase) -> int:
    """Worker: a day after a campaign finished, retry the held-back people on its own - at most
    twice per person, only between 10:00 and 19:00 IST, only while nothing else is running.
    Returns how many people were put back in the queue."""
    now = _utcnow()
    if not _inside_retry_window(now):
        return 0
    if await db[CAMPAIGNS].find_one({"status": {"$in": [*ACTIVE_STATUSES, "enqueuing"]}}, {"_id": 1}):
        return 0
    queued = 0
    recent = db[CAMPAIGNS].find({"status": "done", "finished_at": {"$gte": now - timedelta(days=6)}}, {"_id": 1}).sort("finished_at", 1)
    async for c in recent:
        if await db[RECIPIENTS].count_documents(_retryable_query(c["_id"], now - RETRY_GAP), limit=1):
            try:
                queued += int((await retry_failed(db, str(c["_id"])))["requeued"])
            except (BadRequestException, ConflictException):
                continue  # template not ready / another campaign took the slot: look again next sweep
            break  # one campaign at a time
    return queued


# ----------------------------------------------------------------------
# Worker: materialise recipients, drain at the token-bucket rate
# ----------------------------------------------------------------------

class TokenBucket:
    """Classic token bucket: `rate` tokens/second, burst of one second."""

    def __init__(self, rate: float):
        self.rate = max(0.1, float(rate))
        self.capacity = max(1.0, self.rate)
        self.tokens = self.capacity
        self.stamp = time.monotonic()

    async def acquire(self, n: int) -> None:
        n = min(n, self.capacity)
        while True:
            now = time.monotonic()
            self.tokens = min(self.capacity, self.tokens + (now - self.stamp) * self.rate)
            self.stamp = now
            if self.tokens >= n:
                self.tokens -= n
                return
            await asyncio.sleep((n - self.tokens) / self.rate)


async def materialize_batch(db: AsyncIOMotorDatabase, c: dict, limit: int = MATERIALIZE_BATCH) -> int:
    """Turns the next `limit` selected people into recipient rows (never more
    than the count the admin confirmed). Resumable: the cursor is the last
    user _id handled. Returns how many rows were added; sets `materialized`
    when the audience is exhausted."""
    if c.get("materialized"):
        return 0
    remaining = int(c.get("total_recipients") or 0) - int(c.get("materialized_count") or 0)
    if remaining <= 0:
        await db[CAMPAIGNS].update_one({"_id": c["_id"]}, {"$set": {"materialized": True}})
        c["materialized"] = True
        return 0
    sel = Selection(**c["selection"])
    after = ObjectId(c["materialized_through"]) if c.get("materialized_through") else None
    match = await selection_match(db, sel, after_id=after)
    users = [] if match is None else await db.users.find(match, {"phone": 1}).sort("_id", 1).limit(min(limit, remaining)).to_list(limit)
    if not users:
        await db[CAMPAIGNS].update_one({"_id": c["_id"]}, {"$set": {"materialized": True}})
        c["materialized"] = True
        return 0
    now = _utcnow()
    docs = [{
        "campaign_id": c["_id"], "user_id": str(u["_id"]), "phone": u["phone"], "status": "queued", "attempts": 0,
        "next_at": now, "created_at": now,
    } for u in users]
    inserted = 0
    try:
        inserted = len((await db[RECIPIENTS].insert_many(docs, ordered=False)).inserted_ids)
    except BulkWriteError as exc:  # duplicates = already enqueued by an earlier (crashed) pass
        inserted = int(exc.details.get("nInserted", 0))
        if any(e.get("code") != 11000 for e in exc.details.get("writeErrors", [])):
            raise
    last = str(users[-1]["_id"])
    already = await db[RECIPIENTS].count_documents({"campaign_id": c["_id"]}) if inserted < len(docs) else None
    update = {"$set": {"materialized_through": last}}
    if already is not None:
        update["$set"]["materialized_count"] = already
    else:
        update["$inc"] = {"materialized_count": inserted}
    updated = await db[CAMPAIGNS].find_one_and_update({"_id": c["_id"]}, update, return_document=ReturnDocument.AFTER)
    c.update({k: updated.get(k) for k in ("materialized_through", "materialized_count")})
    if len(users) < min(limit, remaining) or int(updated.get("materialized_count") or 0) >= int(c.get("total_recipients") or 0):
        await db[CAMPAIGNS].update_one({"_id": c["_id"]}, {"$set": {"materialized": True}})
        c["materialized"] = True
    return inserted


async def _claim_batch(db: AsyncIOMotorDatabase, campaign_oid: ObjectId, owner: str, n: int) -> list[dict]:
    now = _utcnow()
    col = db[RECIPIENTS]
    ids = [d["_id"] async for d in col.find(
        {"campaign_id": campaign_oid, "status": "sending", "lease_until": {"$lt": now}}, {"_id": 1}
    ).limit(n)]
    expired = set(ids)
    if len(ids) < n:
        ids += [d["_id"] async for d in col.find(
            {"campaign_id": campaign_oid, "status": "queued", "next_at": {"$lte": now}}, {"_id": 1}
        ).sort([("next_at", 1), ("_id", 1)]).limit(n - len(ids))]
    if not ids:
        return []
    await col.update_many(
        {"_id": {"$in": ids}, "$or": [{"status": "queued"}, {"status": "sending", "lease_until": {"$lt": now}}]},
        {"$set": {"status": "sending", "lease_owner": owner, "lease_until": now + timedelta(seconds=LEASE_SECONDS), "updated_at": now},
         "$inc": {"attempts": 1}},
    )
    rows = await col.find({"_id": {"$in": ids}, "lease_owner": owner, "status": "sending"}).to_list(len(ids))
    for r in rows:
        r["_recovered"] = r["_id"] in expired
    return rows


def _params_of(c: dict) -> list[str]:
    """The values for the template's {{n}} (campaigns from before templates were selectable have the one `message`)."""
    return list(c["params"]) if c.get("params") is not None else [c["message"]]


def classify(outcome: SendOutcome) -> tuple[str, str | None]:
    """(kind, reason): ok | retry | failed | skip | stop."""
    if outcome.ok:
        return "ok", None
    code = outcome.error_code
    if outcome.reason == "auth":
        return "stop", "Meta refused the access token - fix the WhatsApp credentials"
    if outcome.reason == "business_number":
        return "skip", "business_number"
    if code in RETRY_ERRORS or outcome.transport_failure:
        return "retry", RETRY_ERRORS.get(code, "transport")
    if code in STOP_ERRORS and STOP_ERRORS[code]:
        return "stop", STOP_ERRORS[code]
    if code in PERSON_ERRORS:
        return "failed", PERSON_ERRORS[code]
    return "failed", "rejected"


async def _send_one(provider, c: dict, rec: dict, phone: str) -> tuple[SendOutcome, dict]:
    extra = {"kind": "campaign", "campaign_id": str(c["_id"]), "campaign_recipient_id": str(rec["_id"])}
    try:
        outcome = await provider.send_header_image_template_outcome(
            phone, c["template_name"], c.get("template_language") or FESTIVAL_TEMPLATE_LANGUAGE, c["image_url"], _params_of(c), extra=extra,
        )
    except Exception as exc:  # noqa: BLE001 - one bad send never kills the pass
        logger.exception("Campaign send raised for %s", mask_phone(phone))
        outcome = SendOutcome(False, transport_failure=True, error=str(exc)[:200])
    return outcome, extra


async def _drain_batch(db: AsyncIOMotorDatabase, provider, c: dict, rows: list[dict], owner: str) -> dict:
    """Sends one claimed batch and records the verdicts. Returns
    {"stop": reason|None, "retries": n, "sent": n}."""
    now = _utcnow()
    users = {
        str(u["_id"]): u async for u in db.users.find(
            {"_id": {"$in": _oids([r["user_id"] for r in rows])}}, {"phone": 1, "status": 1, "marketing_opt_out": 1, "is_deleted": 1, "role": 1}
        )
    }
    staff = set(await _staff_phone_exclusions(db))
    ops: list[UpdateOne] = []
    tasks, task_rows = [], []
    sent = retries = 0
    stop: str | None = None

    def finish(rec, sets):
        ops.append(UpdateOne({"_id": rec["_id"], "status": "sending", "lease_owner": owner}, {"$set": {**sets, "updated_at": now}, "$unset": {"lease_until": "", "lease_owner": ""}}))

    for rec in rows:
        u = users.get(rec["user_id"])
        phone = validate_indian_mobile((u or {}).get("phone") or "")
        if not u or u.get("is_deleted") or u.get("status") != "active" or u.get("role") != "customer":
            finish(rec, {"status": "skipped", "reason": "inactive"})
        elif u.get("marketing_opt_out"):
            finish(rec, {"status": "skipped", "reason": "opted_out"})
        elif not phone:
            finish(rec, {"status": "skipped", "reason": "invalid_number"})
        elif phone in staff or f"91{phone}" in staff or is_business_whatsapp_number(phone):
            finish(rec, {"status": "skipped", "reason": "staff_number"})
        elif rec.get("_recovered") and (prev := await db.whatsapp_outbox.find_one(
                {"campaign_recipient_id": str(rec["_id"]), "ok": {"$ne": False},
                 **({"created_at": {"$gte": rec["retry_at"]}} if rec.get("retry_at") else {})}, {"wamid": 1})):
            # The previous owner died after Meta took the message: never send twice.
            finish(rec, {"status": "sent", "sent_at": now, "wamid": prev.get("wamid"), "recovered": True})
            sent += 1
        else:
            tasks.append(_send_one(provider, c, rec, phone))
            task_rows.append(rec)
    results = await asyncio.gather(*tasks) if tasks else []
    for rec, (outcome, _extra) in zip(task_rows, results):
        kind, reason = classify(outcome)
        if kind == "ok":
            finish(rec, {"status": "sent", "sent_at": now, "wamid": outcome.wamid})
            sent += 1
        elif kind == "retry":
            if rec.get("attempts", 1) >= MAX_ATTEMPTS:
                finish(rec, {"status": "failed", "reason": reason, "error": outcome.error, "failed_at": now})
            else:
                retries += 1
                ops.append(UpdateOne(
                    {"_id": rec["_id"], "status": "sending", "lease_owner": owner},
                    {"$set": {"status": "queued", "next_at": now + timedelta(seconds=30 * rec.get("attempts", 1)), "reason": reason, "updated_at": now},
                     "$unset": {"lease_until": "", "lease_owner": ""}},
                ))
        elif kind == "skip":
            finish(rec, {"status": "skipped", "reason": reason})
        elif kind == "stop":
            stop = stop or reason
            ops.append(UpdateOne(
                {"_id": rec["_id"], "status": "sending", "lease_owner": owner},
                {"$set": {"status": "queued", "next_at": now, "updated_at": now}, "$unset": {"lease_until": "", "lease_owner": ""}},
            ))
        else:
            finish(rec, {"status": "failed", "reason": reason, "error": outcome.error, "failed_at": now, "error_code": outcome.error_code})
    if ops:
        await db[RECIPIENTS].bulk_write(ops, ordered=False)
    return {"stop": stop, "retries": retries, "sent": sent}


async def stop_campaign(db: AsyncIOMotorDatabase, campaign_oid: ObjectId, reason: str) -> None:
    now = _utcnow()
    logger.error("WhatsApp campaign %s stopped: %s", campaign_oid, reason)
    res = await db[CAMPAIGNS].update_one(
        {"_id": campaign_oid, "status": {"$in": list(ACTIVE_STATUSES)}},
        {"$set": {"status": "stopped", "stop_reason": reason, "finished_at": now}},
    )
    if res.modified_count:
        await db[RECIPIENTS].update_many(
            {"campaign_id": campaign_oid, "status": {"$in": ["queued", "sending"]}},
            {"$set": {"status": "skipped", "reason": "campaign_stopped", "updated_at": now}, "$unset": {"lease_until": "", "lease_owner": ""}},
        )
        await _release_running_slot(db, campaign_oid)
        await recount(db, campaign_oid)


async def _finish_if_drained(db: AsyncIOMotorDatabase, c: dict) -> bool:
    if not c.get("materialized"):
        return False
    open_rows = await db[RECIPIENTS].count_documents({"campaign_id": c["_id"], "status": {"$in": ["queued", "sending"]}})
    if open_rows:
        return False
    res = await db[CAMPAIGNS].update_one(
        {"_id": c["_id"], "status": {"$in": list(ACTIVE_STATUSES)}}, {"$set": {"status": "done", "finished_at": _utcnow(), "waiting_reason": None}}
    )
    if res.modified_count:
        await _release_running_slot(db, c["_id"])
        await recount(db, c["_id"])
    return True


async def run_pass(db: AsyncIOMotorDatabase, budget_seconds: float = 20.0, bucket: TokenBucket | None = None, owner: str | None = None) -> dict:
    """One worker slice: advance the running campaign for up to
    `budget_seconds`. Safe on any number of instances (drain lease) and
    after any crash (resumable). Returns what happened."""
    owner = owner or uuid.uuid4().hex
    stats = {"campaign": None, "materialized": 0, "sent": 0, "status": None}
    now = _utcnow()
    c = await db[CAMPAIGNS].find_one_and_update(
        {"status": {"$in": list(ACTIVE_STATUSES)}, "$or": [{"drain_lease_until": None}, {"drain_lease_until": {"$lt": now}}, {"drain_owner": owner}]},
        {"$set": {"drain_owner": owner, "drain_lease_until": now + timedelta(seconds=DRAIN_LEASE_SECONDS)}},
        sort=[("created_at", 1)], return_document=ReturnDocument.AFTER,
    )
    if c is None:
        return stats
    stats["campaign"] = str(c["_id"])
    limits = await get_limits(db)
    bucket = bucket or TokenBucket(limits["rate_per_second"])
    provider = get_whatsapp_provider(db)
    deadline = time.monotonic() + budget_seconds
    if c["status"] == "queued":
        await db[CAMPAIGNS].update_one({"_id": c["_id"], "status": "queued"}, {"$set": {"status": "sending", "started_at": c.get("started_at") or now}})
        c["status"] = "sending"
    while time.monotonic() < deadline:
        c = await db[CAMPAIGNS].find_one({"_id": c["_id"]})
        if not c or c["status"] not in ACTIVE_STATUSES:
            break
        await db[CAMPAIGNS].update_one(
            {"_id": c["_id"]}, {"$set": {"drain_lease_until": _utcnow() + timedelta(seconds=DRAIN_LEASE_SECONDS)}}
        )
        tpl = await template_state(db, c.get("template_name"))
        if not tpl["ready"]:
            await stop_campaign(db, c["_id"], f"The template stopped being usable ({tpl['status']})")
            break
        # The draft was written before any resubmitted version existed: send with the live one.
        c["template_name"], c["template_language"] = tpl["name"], tpl.get("language") or FESTIVAL_TEMPLATE_LANGUAGE
        if not c.get("materialized"):
            stats["materialized"] += await materialize_batch(db, c)
        n = SEND_BATCH
        cap_left = limits["daily_cap"] - await _sent_last_24h(db)
        if cap_left <= 0:
            await db[CAMPAIGNS].update_one({"_id": c["_id"]}, {"$set": {"waiting_reason": "daily_cap"}})
            stats["status"] = "waiting_daily_cap"
            break
        n = min(n, cap_left)
        rows = await _claim_batch(db, c["_id"], owner, n)
        if not rows:
            if await _finish_if_drained(db, c):
                stats["status"] = "done"
                break
            if c.get("materialized"):
                await asyncio.sleep(0.2)  # rows waiting out a retry delay or another owner's lease
                if time.monotonic() + 1 > deadline:
                    break
            continue
        await bucket.acquire(len(rows))
        result = await _drain_batch(db, provider, c, rows, owner)
        stats["sent"] += result["sent"]
        if result["stop"]:
            await stop_campaign(db, c["_id"], result["stop"])
            stats["status"] = "stopped"
            break
        if result["retries"] == len(rows):
            await asyncio.sleep(min(5.0, max(0.0, deadline - time.monotonic())))  # Meta is pushing back
        await db[CAMPAIGNS].update_one({"_id": c["_id"]}, {"$unset": {"waiting_reason": ""}})
    await db[CAMPAIGNS].update_one({"_id": c["_id"], "drain_owner": owner}, {"$set": {"drain_lease_until": None}})
    if stats["status"] is None:
        cur = await db[CAMPAIGNS].find_one({"_id": c["_id"]}, {"status": 1})
        stats["status"] = (cur or {}).get("status")
        if cur and cur["status"] in ACTIVE_STATUSES:
            await recount(db, c["_id"])
    return stats


# ----------------------------------------------------------------------
# Meta status webhook -> recipient
# ----------------------------------------------------------------------

async def apply_status(db: AsyncIOMotorDatabase, wamid: str | None, status: str | None, errors: list[dict] | None = None) -> bool:
    """delivered / read / failed for a campaign message. Cheap for every other
    message (one indexed miss). Never raises (webhook path)."""
    if not wamid or status not in ("delivered", "read", "failed"):
        return False
    try:
        now = _utcnow()
        col = db[RECIPIENTS]
        if status == "failed":
            first = (errors or [{}])[0] or {}
            code = first.get("code")
            reason = PERSON_ERRORS.get(code, "undelivered")
            error = " ".join(str(x) for x in (code, first.get("title") or first.get("message")) if x)[:300]
            res = await col.update_one(
                {"wamid": wamid, "status": "sent", "delivery_rank": {"$not": {"$gte": 1}}},
                {"$set": {"status": "failed", "reason": reason, "error": error or "Delivery failed", "delivery_status": "failed", "failed_at": now}},
            )
            return bool(res.modified_count)
        rank = 1 if status == "delivered" else 2
        res = await col.update_one(
            {"wamid": wamid, "status": "sent", "delivery_rank": {"$not": {"$gte": rank}}},
            {"$set": {"delivery_status": status, "delivery_rank": rank, f"{status}_at": now}},
        )
        return bool(res.modified_count)
    except Exception:  # noqa: BLE001
        logger.exception("Could not apply campaign delivery status %s", status)
        return False
