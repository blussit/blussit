"""Data retention (12-22, docs/MONEY_SINGLE_SOURCE.md §8.4, docs/audits/2026-12-22-collections-audit.md).

Short-lived rows — alerts, delivery queues, dedupe keys, logs, abandoned checkouts and carts, GPS pings, past seat counters, old
photos — are removed after a fixed number of days so the database only holds what is still useful. MONEY AND TAX RECORDS ARE NEVER
TOUCHED: bookings, ledgers, wallets, payroll, finance, plans, shop orders, receipts and the audit trail of money are not in this
table, and `assert_rules_are_safe()` (run at import and by a test) refuses a table that names one of them or a rule without an
age bound.

How it runs: only inside the single-leader reminder sweep (`app/main.py`, after a 10-minute warm-up), at most once an hour per rule,
in batches of 500 with a pause, a bounded number of batches per pass (a big backlog is cut over several passes). Boot / deploy never
delete anything. The admin can pause everything with the setting `data_retention_enabled` (default ON for these ephemeral rules).
The preview (admin route, `python -m app.scripts.retention_report`) only counts.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from pymongo.errors import DuplicateKeyError

from app.utils.timezone import now_ist

logger = logging.getLogger(__name__)

SETTING_KEY = "data_retention_enabled"
BATCH = 500
PAUSE_SECONDS = 0.2
MAX_BATCHES_PER_PASS = 20          # 10,000 rows per rule per pass at most
WARMUP_SECONDS = 10 * 60           # after a process starts, retention waits (a restart storm must never start a purge)
RULE_INTERVAL = timedelta(hours=1)
PREVIEW_CAP = 100_000              # counts above this show as "100,000+"
_STARTED = time.monotonic()


@dataclass(frozen=True)
class Rule:
    key: str
    label: str
    collection: str
    field: str                      # the age field
    days: int
    mode: str = "datetime"          # "datetime": field is a stored datetime · "date": field is a 'YYYY-MM-DD' IST string
    extra: dict = field(default_factory=dict)   # extra guards ANDed with the age bound (status, purpose, module…)
    photos: bool = False            # delete the stored FILE first, then the record
    why: str = ""


# Only logs, queues, dedupe keys, abandoned drafts and old media. Order = the order they run.
RULES: tuple[Rule, ...] = (
    Rule("notifications_unread", "Unread Alerts", "notifications", "created_at", 30,
         extra={"is_read": {"$ne": True}}, why="Alerts stop mattering after a month (read ones already go after a day)"),
    Rule("notification_claims", "Alert Send Keys", "notification_claims", "created_at", 60, why="Keeps the pre-existing 60-day window: nothing proves no repeat check reads beyond two weeks"),
    Rule("whatsapp_queue", "WhatsApp Retry Queue", "whatsapp_queue", "created_at", 14, why="Delivery / retry queue; sent messages live in the outbox"),
    Rule("whatsapp_dedup", "WhatsApp Duplicate Keys", "whatsapp_message_dedup", "created_at", 7, why="Meta retries within a day"),
    Rule("whatsapp_outbox", "WhatsApp Sent Messages", "whatsapp_outbox", "created_at", 180, why="Chat history older than six months is rarely opened"),
    Rule("whatsapp_inbox", "WhatsApp Received Messages", "whatsapp_inbox", "created_at", 180, why="Chat history older than six months is rarely opened"),
    Rule("campaign_recipients", "Campaign Recipient Rows", "wa_campaign_recipients", "created_at", 120, why="Campaign totals stay on the campaign"),
    Rule("sms_log", "SMS Log", "sms_outbox", "created_at", 30, why="A delivery log nobody reads after a month"),
    Rule("captain_gps", "Captain GPS Points", "captain_locations", "at", 30, why="Location is personal data; keeps the pre-existing 30-day window (dispute / integrity look-back); job evidence is kept separately"),
    Rule("slot_counters", "Past Seat Counters", "slot_capacity", "date", 120, mode="date", why="Counters only matter for future seats"),
    Rule("daily_counters", "Past Daily Counters", "daily_capacity", "date", 120, mode="date", why="Counters only matter for future days"),
    Rule("abandoned_payment_orders", "Abandoned Checkouts", "payment_orders", "created_at", 90,
         extra={
             # Never a paid / refunded / attention order — only a checkout that was started and never paid.
             "status": {"$in": ["created", "failed", "expired", "voided"]},
             "razorpay_payment_id": {"$exists": False}, "paid_at": {"$exists": False},
             "refunded_amount_paise": {"$exists": False}, "auto_pay_active": {"$ne": True},
         }, why="A checkout nobody paid for"),
    Rule("shop_carts", "Untouched Shop Carts", "shop_carts", "updated_at", 60, why="Abandoned carts"),
    Rule("site_visits", "Website Visit Pings", "site_visits", "date", 760, mode="date", why="This year and the previous one are all the comparisons need"),
    # ONLY photos a captain's job step claimed (`used_by` = {booking_id, step, at}). The shared upload route also stores captain
    # profile photos, testimonial photos and WhatsApp campaign headers — unclaimed records that something still points at — so an
    # unclaimed record is never deleted here, and neither is a catalogue picture (`purpose`).
    Rule("uploaded_photos", "Old Job Photos", "uploaded_photos", "created_at", 400, photos=True,
         extra={"purpose": {"$exists": False}, "used_by": {"$ne": None}},
         why="Storage cost and personal data; only photos claimed by a booking job step — avatars, testimonials, campaign images and catalogue pictures are never touched"),
    Rule("audit_non_money", "Old Non-Money Audit Entries", "audit_logs", "created_at", 730,
         extra={"module": {"$in": ["whatsapp", "reviews", "categories", "faqs", "addresses", "vehicle_types", "vehicles", "holidays",
                                   "leave_requests", "inventory", "zones", "society_leads", "service_include_items"]}},
         why="Two years for edits that never touched money (money / payroll / refund entries are never auto-deleted)"),
)

# Collections this module must NEVER delete from (money, tax and the business record). `payment_orders` is allowed only for the
# unpaid-checkout rule above, whose filter is checked separately.
NEVER_DELETE: frozenset[str] = frozenset({
    "bookings", "booking_adjustments", "customer_wallets", "customer_wallet_ledger", "customer_charges", "customer_paybacks",
    "captain_wallets", "wallet_transactions", "captain_cash_receipts", "withdrawal_requests", "finance_entries",
    "payroll_ledger", "payroll_invoices", "payroll_settlements", "franchise_ledger", "user_subscriptions", "custom_plans",
    "society_enrollments", "society_payments", "society_visits", "shop_orders", "shop_stock_moves", "coupon_usages",
    "razorpay_refunds", "razorpay_webhook_events", "users", "services", "combo_offers", "service_centers", "settings",
    "business_settings", "kyc_versions", "kyc_retained", "complaints", "reviews", "booking_status_history",
})
_UNPAID_STATUSES = {"created", "failed", "expired", "voided"}


def assert_rules_are_safe(rules: tuple[Rule, ...] = RULES) -> None:
    """Raised at import (and by tests) if a rule could touch money / a record, or has no age bound."""
    seen: set[str] = set()
    for r in rules:
        if r.key in seen:
            raise AssertionError(f"retention rule {r.key} is listed twice")
        seen.add(r.key)
        if r.collection in NEVER_DELETE:
            raise AssertionError(f"retention rule {r.key} names a protected collection: {r.collection}")
        if not r.field or r.days <= 0:
            raise AssertionError(f"retention rule {r.key} has no age bound")
        if r.collection == "payment_orders":
            status = (r.extra.get("status") or {}).get("$in") or []
            if not status or not set(status) <= _UNPAID_STATUSES or "razorpay_payment_id" not in r.extra or "paid_at" not in r.extra:
                raise AssertionError("the payment_orders rule must only ever match unpaid checkouts")
        if r.collection == "audit_logs" and not (r.extra.get("module") or {}).get("$in"):
            raise AssertionError("the audit rule must list the non-money modules it may remove")


assert_rules_are_safe()


def _cutoff(rule: Rule, now: datetime):
    if rule.mode == "date":
        return (now_ist() - timedelta(days=rule.days)).strftime("%Y-%m-%d")
    return now - timedelta(days=rule.days)


def rule_filter(rule: Rule, now: datetime | None = None) -> dict:
    """The exact query a rule deletes by: the age bound ANDed with its guards."""
    now = now or datetime.now(timezone.utc)
    return {rule.field: {"$lt": _cutoff(rule, now)}, **rule.extra}


async def enabled(db) -> bool:
    """The admin-owned switch `data_retention_enabled` — default ON for the ephemeral rules in this table."""
    try:
        doc = await db.settings.find_one({"key": SETTING_KEY, "is_deleted": {"$ne": True}})
        if doc is None:
            return True
        return bool((doc.get("value") or {}).get("enabled", True))
    except Exception:  # noqa: BLE001 — a settings read must never start a purge by accident: off on an error
        logger.warning("Could not read the %s setting — retention skipped this pass", SETTING_KEY, exc_info=True)
        return False


async def set_enabled(db, on: bool, admin_id: str | None = None) -> dict:
    from app.repositories.content_repository import SettingRepository

    await SettingRepository(db).upsert(
        SETTING_KEY, {"enabled": bool(on)}, "Remove short-lived records (alerts, queues, logs, abandoned checkouts) after their retention time",
        updated_by=admin_id,
    )
    return {"enabled": bool(on)}


class RetentionService:
    def __init__(self, db):
        self.db = db

    # -- preview (counts only) ------------------------------------------------------------------------------------------
    async def preview(self) -> dict:
        now = datetime.now(timezone.utc)
        rows = []
        for rule in RULES:
            flt = rule_filter(rule, now)
            coll = self.db[rule.collection]
            try:
                n = await coll.count_documents(flt, limit=PREVIEW_CAP + 1)
                oldest = None
                if n:
                    row = await coll.find(flt, {rule.field: 1}).sort(rule.field, 1).limit(1).to_list(1)
                    oldest = (row[0].get(rule.field) if row else None)
            except Exception:  # noqa: BLE001 — a missing collection / index must not break the screen
                logger.warning("Retention preview failed for %s", rule.key, exc_info=True)
                n, oldest = 0, None
            rows.append({
                "key": rule.key, "label": rule.label, "collection": rule.collection, "days": rule.days, "why": rule.why,
                "would_remove": min(n, PREVIEW_CAP), "capped": n > PREVIEW_CAP,
                "oldest": oldest.isoformat() if hasattr(oldest, "isoformat") else (str(oldest) if oldest else None),
            })
        return {"enabled": await enabled(self.db), "rules": rows}

    # -- the sweep ------------------------------------------------------------------------------------------------------
    async def _due(self, rule: Rule, now: datetime) -> bool:
        """At most once an hour per rule, across however many workers run: one atomic claim on a lock row."""
        lock_id = f"retention:{rule.key}"
        claimed = await self.db.locks.find_one_and_update({"_id": lock_id, "next_at": {"$lte": now}}, {"$set": {"next_at": now + RULE_INTERVAL, "last_at": now}})
        if claimed:
            return True
        try:
            await self.db.locks.insert_one({"_id": lock_id, "next_at": now + RULE_INTERVAL, "last_at": now})
            return True
        except DuplicateKeyError:
            return False  # the row exists and it is not time yet

    async def run_pass(self, *, now: datetime | None = None, ignore_schedule: bool = False, checkpoint=None) -> dict:
        """One sweep pass: every due rule removes up to MAX_BATCHES_PER_PASS batches. Returns {rule key: rows removed}."""
        if not ignore_schedule and time.monotonic() - _STARTED < WARMUP_SECONDS:
            return {}
        if not await enabled(self.db):
            return {}
        now = now or datetime.now(timezone.utc)
        out: dict[str, int] = {}
        for rule in RULES:
            if checkpoint is not None:
                await checkpoint()  # lets the sweep stop / renew its lease between rules
            if not ignore_schedule and not await self._due(rule, now):
                continue
            try:
                removed = await self._run_rule(rule, now, checkpoint)
            except (asyncio.CancelledError, KeyboardInterrupt):
                raise
            except Exception as exc:  # noqa: BLE001 — one rule failing must not stop the others
                if type(exc).__name__ in ("_StopPass", "_StopSweep"):
                    raise  # the sweep's own stop signals end this rule and the pass, as they do everywhere else
                logger.exception("Retention rule %s failed", rule.key)
                continue
            if removed:
                out[rule.key] = removed
        if out:
            logger.info("Retention removed %s", out)  # counts only — never a row's content
        return out

    async def _run_rule(self, rule: Rule, now: datetime, checkpoint=None) -> int:
        coll = self.db[rule.collection]
        flt = rule_filter(rule, now)
        removed = 0
        for batch_no in range(MAX_BATCHES_PER_PASS):
            projection = {"_id": 1} if not rule.photos else {"_id": 1, "url": 1}
            if checkpoint is not None:
                await checkpoint()
            rows = await coll.find(flt, projection).limit(BATCH).to_list(BATCH)
            if not rows:
                break
            ids = [r["_id"] for r in rows]
            if rule.photos:
                ids = await self._remove_files(rows)
                if not ids:
                    break  # storage is down or refused every file: try again next pass, keep the records
            # the age bound + guards are ANDed again at delete time: a row touched since it was selected is never removed
            res = await coll.delete_many({"_id": {"$in": ids}, **flt})
            removed += res.deleted_count
            if len(rows) < BATCH:
                break
            if batch_no + 1 < MAX_BATCHES_PER_PASS:
                await asyncio.sleep(PAUSE_SECONDS)
        return removed

    async def _remove_files(self, rows: list[dict]) -> list:
        """Delete each photo's FILE first; only records whose file is gone are returned for deletion. A storage outage keeps them."""
        from app.core.exceptions import StorageUnavailableException
        from app.core.storage import delete_stored_photo

        done: list = []
        for r in rows:
            try:
                gone = await delete_stored_photo(str(r["_id"]))
            except StorageUnavailableException:
                logger.warning("Retention: photo storage unavailable — the rest of this batch waits for the next pass")
                break
            except Exception:  # noqa: BLE001
                logger.warning("Retention: a photo file could not be removed — its record is kept", exc_info=True)
                continue
            if gone or gone is False and not _is_photo_key(str(r["_id"])):
                done.append(r["_id"])
        return done


def _is_photo_key(key: str) -> bool:
    """A record whose `_id` is not a deletable photo key (e.g. an odd legacy id) has no file we may remove — the record alone can go."""
    key = (key or "").strip("/")
    return bool(key) and ".." not in key.split("/") and not key.startswith("documents/")
