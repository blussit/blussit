"""Self-healing for a wedged MongoDB client.

Incident 2026-12-25: after the Atlas tier was changed, every API / worker
process that was already running kept failing (`/api/ready` -> database
timeout, TLS handshake errors) while a BRAND-NEW connection from the same
host worked. Nothing recovered until the processes were restarted by hand.

This loop catches exactly that shape:

  * the app's own client fails its ping continuously for WEDGED_AFTER seconds, AND
  * a freshly built client (same URI and options) answers its ping,

-> the long-lived client is stuck, so the process exits (SIGTERM, hard exit
after a short grace) and Docker (`restart: unless-stopped`) / Cloud Run /
uvicorn start a clean one.

If the fresh client fails too, the database itself is unreachable (Atlas
maintenance, network): restarting would not help and could only add churn,
so the process stays up and keeps waiting.
"""
import asyncio
import logging
import os
import signal
import time
from typing import Awaitable, Callable

from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import settings
from app.core.database import _client_options, mongodb

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 15.0
PING_TIMEOUT_SECONDS = 6.0
WEDGED_AFTER_SECONDS = 45.0  # the app's client has failed this long in a row
MIN_UPTIME_SECONDS = 60.0  # never exit during start-up (no boot loops)
EXIT_GRACE_SECONDS = 15.0  # SIGTERM first; hard exit if shutdown hangs


class DbWatchdog:
    """The decision logic, with every side effect injected so it is testable."""

    def __init__(
        self,
        *,
        ping_main: Callable[[], Awaitable[bool]],
        ping_fresh: Callable[[], Awaitable[bool]],
        exit_process: Callable[[], None],
        now: Callable[[], float] = time.monotonic,
        wedged_after: float = WEDGED_AFTER_SECONDS,
        min_uptime: float = MIN_UPTIME_SECONDS,
    ) -> None:
        self._ping_main = ping_main
        self._ping_fresh = ping_fresh
        self._exit_process = exit_process
        self._now = now
        self._wedged_after = wedged_after
        self._min_uptime = min_uptime
        self._started = now()
        self._first_failure: float | None = None
        self._last_down_log = 0.0

    async def tick(self) -> str:
        """One check. Returns: ok | failing | db_down | wedged_waiting | exit."""
        if await self._ping_main():
            if self._first_failure is not None:
                logger.warning("Database ping recovered after %.0fs.", self._now() - self._first_failure)
            self._first_failure = None
            return "ok"
        now = self._now()
        if self._first_failure is None:
            self._first_failure = now
            logger.warning("Database ping failed — watching.")
        if now - self._first_failure < self._wedged_after:
            return "failing"
        if not await self._ping_fresh():
            # The database itself is unreachable: a restart cannot fix that.
            if now - self._last_down_log > 60:
                self._last_down_log = now
                logger.error("Database unreachable for %.0fs (a fresh connection fails too) — not restarting.", now - self._first_failure)
            return "db_down"
        if now - self._started < self._min_uptime:
            return "wedged_waiting"
        logger.critical(
            "MongoDB client is wedged: its own ping has failed for %.0fs but a fresh connection works — restarting this process.",
            now - self._first_failure,
        )
        self._exit_process()
        return "exit"


async def _ping_main() -> bool:
    client = mongodb.client
    if client is None:
        return False
    try:
        await asyncio.wait_for(client.admin.command("ping"), PING_TIMEOUT_SECONDS)
        return True
    except Exception:
        return False


async def _ping_fresh() -> bool:
    options = {**_client_options(settings.MONGO_URI), "maxPoolSize": 1, "serverSelectionTimeoutMS": 5000}
    fresh = AsyncIOMotorClient(settings.MONGO_URI, **options)
    try:
        await asyncio.wait_for(fresh.admin.command("ping"), PING_TIMEOUT_SECONDS)
        return True
    except Exception:
        return False
    finally:
        fresh.close()


def _exit_process() -> None:
    loop = asyncio.get_running_loop()
    # Graceful first (uvicorn drains and closes), then a hard exit so a hung
    # shutdown can never keep a wedged process alive.
    loop.call_later(EXIT_GRACE_SECONDS, os._exit, 1)
    os.kill(os.getpid(), signal.SIGTERM)


async def run_db_watchdog(stop: asyncio.Event) -> None:
    watchdog = DbWatchdog(ping_main=_ping_main, ping_fresh=_ping_fresh, exit_process=_exit_process)
    logger.info("Database watchdog running (every %.0fs).", INTERVAL_SECONDS)
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), INTERVAL_SECONDS)
            return
        except asyncio.TimeoutError:
            pass
        try:
            await watchdog.tick()
        except Exception:  # the watchdog must never be the thing that breaks
            logger.exception("Database watchdog tick failed")
