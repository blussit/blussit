"""MongoDB command monitor: slow-query log + an operations counter.

Atlas Flex throttles at ~500 operations/second, so "how many ops per second is
the app really doing" is a capacity number. This listener counts every command
the driver sends (except handshakes/heartbeats) and logs any single command
that takes longer than SLOW_MS, with the collection name, so a slow query is
visible in the logs instead of only as a slow request.
"""
import logging
import time
from collections import Counter, deque

from pymongo import monitoring

logger = logging.getLogger("app.db")

SLOW_MS = 300.0
_IGNORED = frozenset({"hello", "isMaster", "ismaster", "ping", "saslStart", "saslContinue", "endSessions", "buildInfo", "getnonce"})
_NO_SLOW_LOG = frozenset({"getMore"})  # change streams long-poll on purpose

_totals: Counter = Counter()
_recent: deque = deque(maxlen=60_000)  # monotonic timestamps of the last ops (for ops/s)
_pending: dict[int, str] = {}


def ops_snapshot() -> dict:
    now = time.monotonic()
    while _recent and now - _recent[0] > 60:
        _recent.popleft()
    last_10 = sum(1 for t in _recent if now - t <= 10)
    return {
        "ops_total": sum(_totals.values()),
        "ops_per_second_10s": round(last_10 / 10, 1),
        "ops_per_second_60s": round(len(_recent) / 60, 1),
        "by_command": dict(_totals.most_common(12)),
    }


def reset() -> None:
    _totals.clear()
    _recent.clear()
    _pending.clear()


class CommandMonitor(monitoring.CommandListener):
    def started(self, event) -> None:
        if event.command_name in _IGNORED:
            return
        try:
            _pending[event.request_id] = str(event.command.get(event.command_name))
        except Exception:  # noqa: BLE001 - monitoring must never break a query
            pass
        if len(_pending) > 5000:  # never grow without bound if finish events are lost
            _pending.clear()

    def _finish(self, event, failed: bool) -> None:
        name = event.command_name
        if name in _IGNORED:
            return
        target = _pending.pop(event.request_id, "")
        _totals[name] += 1
        _recent.append(time.monotonic())
        ms = event.duration_micros / 1000.0
        if ms >= SLOW_MS and name not in _NO_SLOW_LOG:
            logger.warning("Slow MongoDB command: %s on %s took %.0f ms%s", name, target or "?", ms, " (failed)" if failed else "")

    def succeeded(self, event) -> None:
        self._finish(event, False)

    def failed(self, event) -> None:
        self._finish(event, True)
