"""A small circuit breaker for outbound calls to third parties.

Without one, a provider outage turns into a pile-up: every request (or every
queued send) waits out the full timeout, holds a pooled connection, and the
backlog floods the provider the moment it recovers. The breaker watches
failures and, once a dependency is clearly down, answers instantly with the
caller's own fallback for a short time:

  closed    -> normal. `failure_threshold` failures within `window_seconds` open it.
  open      -> allow() is False for `open_seconds`; the caller uses its fallback
               (haversine distance, "retry later" in the delivery queue...).
  half-open -> after `open_seconds` exactly ONE probe call is let through; its
               success closes the breaker, its failure re-opens it.

Only OUTAGE-type failures should be recorded (timeouts, connection errors,
5xx / throttling) — never a refusal of one particular request (4xx).
Single event loop, so plain attributes are safe.
"""
import logging
import time
from collections import deque
from typing import Callable

logger = logging.getLogger(__name__)

_REGISTRY: dict[str, "CircuitBreaker"] = {}


class CircuitBreaker:
    def __init__(
        self,
        name: str,
        *,
        failure_threshold: int = 5,
        window_seconds: float = 30.0,
        open_seconds: float = 30.0,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = name
        self.failure_threshold = failure_threshold
        self.window_seconds = window_seconds
        self.open_seconds = open_seconds
        self._now = now
        self._failures: deque[float] = deque()
        self._opened_at: float | None = None
        self._probing = False
        self.state = "closed"
        self.opened_count = 0
        self.short_circuited = 0
        _REGISTRY[name] = self

    def allow(self) -> bool:
        if self.state == "closed":
            return True
        if self.state == "open":
            if self._now() - (self._opened_at or 0.0) >= self.open_seconds:
                self.state = "half_open"
                self._probing = True
                logger.warning("Circuit '%s' half-open — probing the dependency.", self.name)
                return True
            self.short_circuited += 1
            return False
        # half_open: one probe at a time
        if self._probing:
            self.short_circuited += 1
            return False
        self._probing = True
        return True

    def record_success(self) -> None:
        if self.state != "closed":
            logger.warning("Circuit '%s' closed — the dependency recovered.", self.name)
        self.state = "closed"
        self._probing = False
        self._opened_at = None
        self._failures.clear()

    def record_failure(self) -> None:
        now = self._now()
        if self.state == "half_open":
            self._open(now)
            return
        self._failures.append(now)
        while self._failures and now - self._failures[0] > self.window_seconds:
            self._failures.popleft()
        if self.state == "closed" and len(self._failures) >= self.failure_threshold:
            self._open(now)

    def _open(self, now: float) -> None:
        self.state = "open"
        self._opened_at = now
        self._probing = False
        self.opened_count += 1
        logger.error("Circuit '%s' OPEN — failing fast for %.0fs (fallback in use).", self.name, self.open_seconds)

    def snapshot(self) -> dict:
        return {"state": self.state, "opened_count": self.opened_count, "short_circuited": self.short_circuited}


def snapshots() -> dict[str, dict]:
    return {name: b.snapshot() for name, b in _REGISTRY.items()}
