"""
Shared pytest fixtures for the backend test suite.

Runs against a DISTINCT MongoDB database on the SAME Atlas cluster the app
already uses in dev (MONGO_URI is untouched — only MONGO_DB_NAME is
overridden to a "_test" database below) — no separate test infra to stand
up, and dev data is never read or written. The override MUST happen before
any `app.*` module is imported anywhere (app.core.config.Settings() is
constructed once, at first import, and @lru_cache'd) — that's why this is
the very first thing this file does, ahead of every other import, and why
every test file must import fixtures from `tests.conftest` (or rely on
pytest's automatic conftest discovery) rather than importing `app.*`
directly at module load time before conftest has run. pytest itself
guarantees conftest.py is imported before it imports any test module in
the same directory, so this ordering is safe.
"""
import os

os.environ["MONGO_DB_NAME"] = os.environ.get("TEST_MONGO_DB_NAME", "doorstep_vehicle_care_test")
os.environ["RATE_LIMIT_ENABLED"] = "false"
# Many tests place the same order/booking twice in a row on purpose; the double-click guard has its own
# tests (tests/test_idempotency.py) that switch it on.
os.environ["IDEMPOTENCY_IMPLICIT_SECONDS"] = "0"
# Legacy job-flow tests complete a wash seconds after starting it; the
# minimum-wash-time floor has its own tests (tests/test_gps_integrity.py).
os.environ["GEOFENCE_MIN_SERVICE_SECONDS"] = "0"
# The local dev shortcuts (fixed OTP) would mask the real OTP rules the
# suite tests — always off here, whatever backend/.env.development says.
os.environ["DEV_TOOLS_ENABLED"] = "false"
# Tests must never call Google (Routes/Geocoding) or reveal OAuth config.
os.environ["GOOGLE_MAPS_SERVER_KEY"] = ""
os.environ["GOOGLE_MAPS_BROWSER_KEY"] = ""
os.environ["GOOGLE_OAUTH_CLIENT_ID"] = ""
# Tests never talk to the courier, even when the local env file has the live token.
os.environ["DELHIVERY_API_TOKEN"] = ""

# CRITICAL: force the safe log-only WhatsApp provider for the entire test
# run, regardless of what's in the real .env. Settings() reads the same
# .env this dev server uses — once real WHATSAPP_ACCESS_TOKEN/PROVIDER
# credentials are configured there (as they now are), an unguarded test
# suite would send REAL WhatsApp messages to real phone numbers on every
# run (test_manager_password_reset.py, test_phone_verification.py, etc.
# all trigger sends). Must happen before any app.* import, same as
# MONGO_DB_NAME above.
os.environ["WHATSAPP_PROVIDER"] = "log"
os.environ["WHATSAPP_ACCESS_TOKEN"] = ""
os.environ["WHATSAPP_OTP_TEMPLATE_NAME"] = ""
os.environ["SMS_PROVIDER"] = ""
os.environ["OTP_CHANNEL"] = "whatsapp"
# Staff/unknown identifiers get a pretend send; no pause needed in tests.
os.environ["OTP_FAKE_SEND_DELAY_MS"] = "0"
# Same reason for Razorpay: .env holds the LIVE pair. Tests stub the client,
# but a missed stub must fail against fake keys, never move real money.
os.environ["RAZORPAY_KEY_ID"] = "rzp_test_fakekey"
os.environ["RAZORPAY_KEY_SECRET"] = "fake_secret"
os.environ["RAZORPAY_LIVE_KEY_ID"] = ""
os.environ["RAZORPAY_LIVE_KEY_SECRET"] = ""

import pytest
import pytest_asyncio
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import settings
from app.core.database import close_mongo_connection, connect_to_mongo, mongodb
from app.seed import seed


@pytest_asyncio.fixture(scope="session")
async def db():
    """One connection for the whole test session, pointed at the isolated
    test database.

    The database is dropped before seeding on every run — this is what
    actually makes the suite "run again and again" without hand-cleanup:
    a prior run that crashed mid-test (so its own `cleanup` fixture never
    got to fire) would otherwise leave orphaned users/bookings with
    colliding unique emails/plates that fail the *next* run for an
    unrelated reason. Safe specifically because this is the dedicated
    "_test" database on the same cluster — MONGO_URI's dev database is
    never touched here.

    `seed()` is the same idempotent function `python -m app.seed` runs for
    local dev — reused here (rather than reinvented) so the reference data
    (vehicle types, services, categories, subscription plans, one service
    center with a manager+captain, pricing config) is the exact real shape
    the app expects. It opens its own connection AND closes it again when
    done (it's written to double as a standalone script) — so a second,
    real connect_to_mongo() is made here afterward for the actual test
    session to use, rather than reusing the one seed() already tore down.
    """
    throwaway = AsyncIOMotorClient(settings.MONGO_URI)
    await throwaway.drop_database(settings.MONGO_DB_NAME)
    throwaway.close()

    await seed()
    await connect_to_mongo()
    # Society Features are OFF on a real platform (§7.17); the society suites
    # test the society product, so the suite runs with the switch ON. The
    # switch's own tests (test_society_switch.py) flip it explicitly.
    from app.services.society_switch import SETTING_KEY, reset_cache

    await mongodb.db["settings"].update_one({"key": SETTING_KEY}, {"$set": {"key": SETTING_KEY, "value": {"society_enabled": True}}}, upsert=True)
    reset_cache()
    # Same for the Shop: it starts OFFLINE on a real platform (shop_switch.py);
    # the shop suites test the live shop. tests/test_shop_live_switch.py flips it.
    from app.services import shop_switch

    await mongodb.db["settings"].update_one({"key": shop_switch.SETTING_KEY}, {"$set": {"key": shop_switch.SETTING_KEY, "value": {"shop_live": True}}}, upsert=True)
    shop_switch.reset_cache()
    # The old fixed plans are NOT sold on a real platform (plan_builder_settings);
    # the subscription suites test them, so the suite runs with them open.
    # tests/test_plan_builder.py flips it explicitly.
    from app.services import plan_builder_settings

    await mongodb.db["settings"].update_one(
        {"key": plan_builder_settings.SETTING_KEY}, {"$set": {"key": plan_builder_settings.SETTING_KEY, "value": {"fixed_plans_open": True}}}, upsert=True,
    )
    plan_builder_settings.reset_cache()
    yield mongodb.db
    await close_mongo_connection()


@pytest_asyncio.fixture
async def cleanup(db):
    """Per-test cleanup registry. A test appends (collection_name, filter)
    tuples as it creates data; everything is deleted at teardown regardless
    of whether the test passed or failed, so a failing assertion never
    leaves orphaned documents for the next test run to trip over. Deletes
    run in registration order, which tests use to delete children (bookings,
    vehicles, addresses) before parents (users, service centers) where a
    unique index would otherwise make a re-run's insert collide."""
    registry: list[tuple[str, dict]] = []

    yield registry

    for collection_name, flt in registry:
        await db[collection_name].delete_many(flt)


def oid(value: str) -> ObjectId:
    return ObjectId(value)
