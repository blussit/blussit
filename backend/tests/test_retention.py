"""Data retention (12-22): short-lived rows go after their time; money and tax records are never touched.

Each rule removes ONLY old rows of its own collection that satisfy its guards; a paid / refunded checkout, a read alert, a catalogue
photo and a money audit entry survive; the pause switch stops everything; boot never deletes; the admin routes are admin only.
Rows are tagged `_ret_test` so the shared test database is left as it was found.
"""
import ast
import inspect
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from bson import ObjectId

from app.core.exceptions import StorageUnavailableException
from app.services import retention_service as rs
from app.utils.timezone import now_ist
from tests import test_fix_core_helpers as h
from tests.conftest import cleanup, db  # noqa: F401 — fixtures

pytestmark = pytest.mark.asyncio

TAG = {"_ret_test": True}
NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
async def _clean_state(db):
    await db.locks.delete_many({"_id": {"$regex": "^retention:"}})
    yield
    for rule in rs.RULES:
        await db[rule.collection].delete_many(TAG)
    await db.locks.delete_many({"_id": {"$regex": "^retention:"}})
    await rs.set_enabled(db, True)


def _old(rule: rs.Rule, extra_days: int = 5):
    if rule.mode == "date":
        return (now_ist() - timedelta(days=rule.days + extra_days)).strftime("%Y-%m-%d")
    return NOW - timedelta(days=rule.days + extra_days)


def _fresh(rule: rs.Rule):
    if rule.mode == "date":
        return now_ist().strftime("%Y-%m-%d")
    return NOW - timedelta(hours=1)


_UNIQUE_KEYS = {"wa_campaign_recipients": ("campaign_id", "user_id"), "whatsapp_message_dedup": ("wamid",)}


def _matching_doc(rule: rs.Rule, age) -> dict:
    """A document the rule's guards accept, with the given age."""
    doc = {rule.field: age, **TAG}
    for key in _UNIQUE_KEYS.get(rule.collection, ()):  # collections with a unique index need distinct values per row
        doc[key] = f"zzret-{ObjectId()}"
    for key, cond in rule.extra.items():
        if isinstance(cond, dict) and "$in" in cond:
            doc[key] = cond["$in"][0]
        elif isinstance(cond, dict) and "$ne" in cond:
            doc[key] = not cond["$ne"] if isinstance(cond["$ne"], bool) else "x"
        elif isinstance(cond, dict) and cond.get("$exists") is False:
            continue  # the guard wants the field absent
        else:
            doc[key] = cond
    return doc


# ------------------------------------------------------------------------------------------------ the rule table itself


def test_the_rule_table_is_safe():
    rs.assert_rules_are_safe()
    for rule in rs.RULES:
        assert rule.collection not in rs.NEVER_DELETE, rule.key
        flt = rs.rule_filter(rule, NOW)
        assert "$lt" in flt[rule.field], f"{rule.key}: every rule needs an age bound"
        assert rule.days > 0


def test_a_rule_naming_a_money_collection_is_refused():
    for bad in ("bookings", "finance_entries", "customer_wallet_ledger", "payroll_ledger", "shop_orders", "razorpay_refunds"):
        with pytest.raises(AssertionError):
            rs.assert_rules_are_safe((rs.Rule("x", "X", bad, "created_at", 30),))


def test_the_payment_orders_rule_can_only_match_unpaid_checkouts():
    rule = next(r for r in rs.RULES if r.collection == "payment_orders")
    with pytest.raises(AssertionError):
        rs.assert_rules_are_safe((rs.Rule("x", "X", "payment_orders", "created_at", 90, extra={"status": {"$in": ["paid"]}}),))
    with pytest.raises(AssertionError):
        rs.assert_rules_are_safe((rs.Rule("x", "X", "payment_orders", "created_at", 90, extra={}),))
    assert set(rule.extra["status"]["$in"]) <= {"created", "failed", "expired", "voided"}


def test_the_audit_rule_lists_no_money_module():
    rule = next(r for r in rs.RULES if r.collection == "audit_logs")
    modules = set(rule.extra["module"]["$in"])
    assert not modules & {"finance", "payroll", "wallet", "payment_orders", "bookings", "user_subscriptions", "custom_plans", "coupons", "settings", "kyc"}


# ------------------------------------------------------------------------------------------------ each rule deletes only what it should


@pytest.mark.parametrize("rule", [r for r in rs.RULES if not r.photos], ids=lambda r: r.key)
async def test_each_rule_removes_only_old_rows_of_its_collection(db, rule):
    coll = db[rule.collection]
    await coll.insert_many([_matching_doc(rule, _old(rule)), _matching_doc(rule, _old(rule, 40)), _matching_doc(rule, _fresh(rule))])
    removed = await rs.RetentionService(db)._run_rule(rule, NOW)
    left = await coll.count_documents(TAG)
    assert removed >= 2 and left == 1, (rule.key, removed, left)
    kept = (await coll.find_one(TAG))[rule.field]
    if rule.mode == "date":
        assert kept == _fresh(rule)
    else:  # Mongo hands back a naive UTC datetime: the survivor is the fresh row (younger than the rule's age bound)
        assert kept > NOW.replace(tzinfo=None) - timedelta(days=rule.days)


async def test_rows_that_break_a_guard_stay_even_when_old(db):
    by = {r.key: r for r in rs.RULES}
    notif, orders, audit = by["notifications_unread"], by["abandoned_payment_orders"], by["audit_non_money"]
    await db.notifications.insert_many([{**_matching_doc(notif, _old(notif)), "is_read": True}])
    await db.payment_orders.insert_many([
        {**_matching_doc(orders, _old(orders)), "status": "paid", "razorpay_payment_id": "pay_x", "paid_at": NOW},
        {**_matching_doc(orders, _old(orders)), "status": "created", "razorpay_payment_id": "pay_y"},
        {**_matching_doc(orders, _old(orders)), "status": "paid_attention"},
        {**_matching_doc(orders, _old(orders)), "status": "refunded", "refunded_amount_paise": 100},
        {**_matching_doc(orders, _old(orders)), "status": "created", "auto_pay_active": True},
    ])
    await db.audit_logs.insert_many([{**_matching_doc(audit, _old(audit)), "module": m} for m in ("finance", "payroll", "bookings", "user_subscriptions")])
    svc = rs.RetentionService(db)
    for r in (notif, orders, audit):
        assert await svc._run_rule(r, NOW) == 0, r.key
    assert await db.notifications.count_documents(TAG) == 1
    assert await db.payment_orders.count_documents(TAG) == 5
    assert await db.audit_logs.count_documents(TAG) == 4


async def test_an_abandoned_checkout_goes_but_a_paid_one_never_does(db):
    rule = next(r for r in rs.RULES if r.key == "abandoned_payment_orders")
    await db.payment_orders.insert_many([_matching_doc(rule, _old(rule)), {**_matching_doc(rule, _old(rule)), "status": "paid", "razorpay_payment_id": "p", "paid_at": NOW}])
    assert await rs.RetentionService(db)._run_rule(rule, NOW) == 1
    left = await db.payment_orders.find(TAG).to_list(5)
    assert len(left) == 1 and left[0]["status"] == "paid"


async def test_money_and_record_collections_are_untouched_by_a_full_pass(db):
    ancient = NOW - timedelta(days=3000)
    ancient_day = "2019-01-01"
    protected = ["bookings", "booking_adjustments", "customer_wallet_ledger", "customer_wallets", "captain_wallets", "wallet_transactions",
                 "finance_entries", "payroll_ledger", "payroll_invoices", "franchise_ledger", "user_subscriptions", "custom_plans",
                 "society_payments", "shop_orders", "captain_cash_receipts", "coupon_usages", "razorpay_refunds", "customer_charges"]
    for name in protected:
        await db[name].insert_one({**TAG, "created_at": ancient, "updated_at": ancient, "at": ancient, "date": ancient_day, "status": "created"})
    paid = await db.payment_orders.insert_one({**TAG, "created_at": ancient, "status": "paid", "razorpay_payment_id": "p_old", "paid_at": ancient})
    await rs.RetentionService(db).run_pass(ignore_schedule=True)
    for name in protected:
        assert await db[name].count_documents(TAG) == 1, f"{name} was touched"
    assert await db.payment_orders.count_documents({"_id": paid.inserted_id}) == 1
    for name in protected + ["payment_orders"]:
        await db[name].delete_many(TAG)


# ------------------------------------------------------------------------------------------------ batching, schedule, switch


async def test_a_pass_removes_at_most_the_batch_limit_and_the_rest_waits(db, monkeypatch):
    rule = next(r for r in rs.RULES if r.key == "captain_gps")
    monkeypatch.setattr(rs, "BATCH", 100)
    monkeypatch.setattr(rs, "MAX_BATCHES_PER_PASS", 3)
    monkeypatch.setattr(rs, "PAUSE_SECONDS", 0)
    await db.captain_locations.insert_many([_matching_doc(rule, _old(rule)) for _ in range(450)])
    svc = rs.RetentionService(db)
    assert await svc._run_rule(rule, NOW) == 300
    assert await db.captain_locations.count_documents(TAG) == 150
    assert await svc._run_rule(rule, NOW) == 150  # the next pass finishes the backlog


async def test_each_rule_runs_at_most_once_an_hour(db):
    rule = rs.RULES[0]
    svc = rs.RetentionService(db)
    assert await svc._due(rule, NOW) is True
    assert await svc._due(rule, NOW) is False
    assert await svc._due(rule, NOW + timedelta(minutes=59)) is False
    assert await svc._due(rule, NOW + timedelta(minutes=61)) is True


async def test_a_pass_waits_out_the_warm_up(db, monkeypatch):
    rule = next(r for r in rs.RULES if r.key == "captain_gps")
    await db.captain_locations.insert_one(_matching_doc(rule, _old(rule)))
    import time

    monkeypatch.setattr(rs, "_STARTED", time.monotonic())  # the process just started
    assert await rs.RetentionService(db).run_pass() == {}
    assert await db.captain_locations.count_documents(TAG) == 1
    monkeypatch.setattr(rs, "_STARTED", time.monotonic() - rs.WARMUP_SECONDS - 5)
    out = await rs.RetentionService(db).run_pass()
    assert out.get("captain_gps", 0) >= 1
    assert await db.captain_locations.count_documents(TAG) == 0


async def test_paused_means_nothing_is_removed(db):
    rule = next(r for r in rs.RULES if r.key == "captain_gps")
    await db.captain_locations.insert_one(_matching_doc(rule, _old(rule)))
    await rs.set_enabled(db, False)
    assert await rs.enabled(db) is False
    assert await rs.RetentionService(db).run_pass(ignore_schedule=True) == {}
    assert await db.captain_locations.count_documents(TAG) == 1
    await rs.set_enabled(db, True)
    assert (await rs.RetentionService(db).run_pass(ignore_schedule=True)).get("captain_gps", 0) >= 1


async def test_the_switch_defaults_to_on_when_the_admin_never_set_it():
    class _Coll:
        async def find_one(self, *_a, **_k):
            return None

    class _Db:
        settings = _Coll()

    assert await rs.enabled(_Db()) is True


async def test_an_unreadable_setting_keeps_retention_off():
    class _Coll:
        async def find_one(self, *_a, **_k):
            raise RuntimeError("db down")

    class _Db:
        settings = _Coll()

    assert await rs.enabled(_Db()) is False


# ------------------------------------------------------------------------------------------------ photos: the file goes first


async def test_a_photo_file_is_removed_before_its_record(db, monkeypatch, tmp_path):
    from app.core import storage

    monkeypatch.setattr(storage.settings, "STORAGE_PROVIDER", "local")
    monkeypatch.setattr(storage.settings, "UPLOAD_DIR", str(tmp_path))
    rule = next(r for r in rs.RULES if r.photos)
    (tmp_path / "photos").mkdir()
    gone, kept, catalogue = "photos/zzret-old.jpg", "photos/zzret-new.jpg", "photos/zzret-catalogue.jpg"
    for key in (gone, kept, catalogue):
        (tmp_path / key).write_bytes(b"x")
    await db.uploaded_photos.insert_many([
        {"_id": gone, "url": "u", "created_at": _old(rule), "used_by": {"booking_id": "b1", "step": "before"}, **TAG},
        {"_id": kept, "url": "u", "created_at": _fresh(rule), "used_by": {"booking_id": "b2", "step": "after"}, **TAG},
        {"_id": catalogue, "url": "u", "created_at": _old(rule), "purpose": "catalogue", **TAG},
    ])
    order: list[str] = []
    real = storage.delete_stored_photo

    async def spy(key):
        order.append(("file", key, await db.uploaded_photos.count_documents({"_id": key})))  # the record still exists at that moment
        return await real(key)

    monkeypatch.setattr(storage, "delete_stored_photo", spy)
    assert await rs.RetentionService(db)._run_rule(rule, NOW) == 1
    assert order == [("file", gone, 1)]
    assert not (tmp_path / gone).exists() and (tmp_path / kept).exists() and (tmp_path / catalogue).exists()
    assert await db.uploaded_photos.count_documents({"_id": gone}) == 0
    assert await db.uploaded_photos.count_documents({"_id": {"$in": [kept, catalogue]}}) == 2


async def test_a_storage_outage_keeps_the_record_for_the_next_pass(db, monkeypatch):
    from app.core import storage

    rule = next(r for r in rs.RULES if r.photos)
    await db.uploaded_photos.insert_one({"_id": "photos/zzret-outage.jpg", "url": "u", "created_at": _old(rule), "used_by": {"booking_id": "b3", "step": "before"}, **TAG})

    async def down(_key):
        raise StorageUnavailableException()

    monkeypatch.setattr(storage, "delete_stored_photo", down)
    assert await rs.RetentionService(db)._run_rule(rule, NOW) == 0
    assert await db.uploaded_photos.count_documents(TAG) == 1


async def test_delete_stored_photo_never_leaves_the_photo_area(monkeypatch, tmp_path):
    from app.core import storage

    monkeypatch.setattr(storage.settings, "STORAGE_PROVIDER", "local")
    monkeypatch.setattr(storage.settings, "UPLOAD_DIR", str(tmp_path / "up"))
    (tmp_path / "up").mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("keep")
    assert await storage.delete_stored_photo("../secret.txt") is False
    assert await storage.delete_stored_photo("documents/abc.pdf") is False
    assert await storage.delete_stored_photo("") is False
    assert secret.exists()


# ------------------------------------------------------------------------------------------------ preview and the admin routes


async def test_preview_counts_what_a_pass_would_remove(db):
    rule = next(r for r in rs.RULES if r.key == "captain_gps")
    await db.captain_locations.insert_many([_matching_doc(rule, _old(rule)) for _ in range(7)] + [_matching_doc(rule, _fresh(rule))])
    before = next(r for r in (await rs.RetentionService(db).preview())["rules"] if r["key"] == "captain_gps")
    assert before["would_remove"] >= 7 and before["oldest"]
    removed = await rs.RetentionService(db)._run_rule(rule, NOW)
    after = next(r for r in (await rs.RetentionService(db).preview())["rules"] if r["key"] == "captain_gps")
    assert removed == before["would_remove"] and after["would_remove"] == 0


async def test_retention_routes_are_admin_only(db):
    admin = await h.admin(db)
    cid, pin = await h.center(db)
    mgr = await h.manager(db, cid)
    cust = await h.customer(db, pin)
    async with h.client() as c:
        assert (await c.get("/api/v1/admin/retention/preview")).status_code == 401
        for who in (mgr, cust):
            assert (await c.get("/api/v1/admin/retention/preview", headers=who["h"])).status_code == 403
            assert (await c.put("/api/v1/admin/retention/settings", json={"enabled": False}, headers=who["h"])).status_code == 403
        r = await c.get("/api/v1/admin/retention/preview", headers=admin["h"])
        assert r.status_code == 200
        data = r.json()["data"]
        assert data["enabled"] is True and len(data["rules"]) == len(rs.RULES) and "never deleted" in data["never_deleted"]
        assert {x["key"] for x in data["rules"]} == {x.key for x in rs.RULES}
        bad = await c.put("/api/v1/admin/retention/settings", json={"enabled": False, "extra": 1}, headers=admin["h"])
        assert bad.status_code == 422
        off = await c.put("/api/v1/admin/retention/settings", json={"enabled": False}, headers=admin["h"])
        assert off.status_code == 200 and off.json()["data"] == {"enabled": False}
        assert (await c.get("/api/v1/admin/retention/preview", headers=admin["h"])).json()["data"]["enabled"] is False
        assert await db.audit_logs.count_documents({"action": "RETENTION_OFF", "actor_id": admin["id"]}) >= 1
        await c.put("/api/v1/admin/retention/settings", json={"enabled": True}, headers=admin["h"])


# ------------------------------------------------------------------------------------------------ boot never deletes


def test_only_the_sweep_runs_retention_never_boot():
    src = (Path(__file__).resolve().parents[1] / "app" / "main.py").read_text()
    tree = ast.parse(src)
    users = []
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.AsyncFunctionDef, ast.FunctionDef)) and "RetentionService" in (ast.get_source_segment(src, fn) or ""):
            users.append(fn.name)
    outer = [name for name in users if name in ("_sweep_once",)]
    assert outer and set(users) <= {"_sweep_once", "include_business_routers"} | set(outer), users
    assert "retention" not in inspect.getsource(__import__("app.main", fromlist=["x"])._run_boot_backfills).lower()


# ------------------------------------------------------------------------------------------------ housekeeping


async def test_a_city_price_backup_keeps_only_the_latest_five(db, cleanup):
    from app.services import city_pricing as cp
    from tests.test_multi_city_center import _center, _service

    await _center(db, cleanup, "Zzret Src", None, 24.31, 82.91)
    await _center(db, cleanup, "Zzret Dst", None, 24.32, 82.92)
    sheet = lambda price: {"available": True, "price": price, "discounted_price": None, "original_price": None,  # noqa: E731
                           "vehicle_type_prices": {}, "vehicle_type_discounted_prices": {}, "vehicle_type_original_prices": {}}
    sid = await _service(db, cleanup, 100.0, {"zzret src": sheet(100.0), "zzret dst": sheet(1.0)})
    for n in range(8):
        await db.services.update_one({"_id": ObjectId(sid)}, {"$set": {"city_pricing.zzret src.price": 200.0 + n}})
        await cp.copy_city(db, "Zzret Src", "Zzret Dst")
    doc = await db.services.find_one({"_id": ObjectId(sid)})
    backups = doc["city_pricing_backup"]["zzret dst"]
    assert len(backups) == cp.BACKUP_KEEP == 5
    assert backups == sorted(backups, key=lambda b: b["at"])  # oldest first: the most recent five were kept
    assert doc["city_pricing"]["zzret dst"]["price"] == 207.0
