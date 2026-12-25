"""Container health check that also HEALS (used by deploy/lightsail/docker-compose.yml).

Docker marks a container "unhealthy" but never restarts it. This check runs
every 30 s: it asks the app's own endpoint, and when the answer has been bad
for KILL_AFTER_FAILURES checks in a row (default 10 = ~5 minutes) it kills the
app process so `restart: unless-stopped` brings up a clean one. That covers a
hung event loop or any other wedge the in-app watchdog (app/core/db_watchdog.py)
cannot see. A real database outage is the one case where a restart cannot
help, so the threshold is long enough to ride out short Atlas maintenance.

usage: python -m app.scripts.docker_healthcheck <ready|health>
exit 0 = healthy, 1 = unhealthy.
"""
import os
import signal
import sys
import urllib.request

COUNTER = "/tmp/blussit-health-failures"
KILL_AFTER_FAILURES = int(os.environ.get("HEALTH_KILL_AFTER_FAILURES", "10"))


def _read_count() -> int:
    try:
        with open(COUNTER) as fh:
            return int(fh.read().strip() or 0)
    except Exception:
        return 0


def _write_count(n: int) -> None:
    try:
        with open(COUNTER, "w") as fh:
            fh.write(str(n))
    except Exception:
        pass


def _app_pids() -> list[int]:
    """The server process(es): everything that is not PID 1 (the init), not us."""
    me = os.getpid()
    pids = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        if pid in (1, me):
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                cmd = fh.read().decode(errors="ignore")
        except Exception:
            continue
        if "uvicorn" in cmd:
            pids.append(pid)
    return pids


def main() -> int:
    kind = sys.argv[1] if len(sys.argv) > 1 else "ready"
    port = os.environ.get("PORT", "8080")
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/api/{kind}", timeout=4).read()
    except Exception:
        failures = _read_count() + 1
        _write_count(failures)
        if failures >= KILL_AFTER_FAILURES:
            _write_count(0)
            for pid in _app_pids():
                try:
                    os.kill(pid, signal.SIGKILL)
                except Exception:
                    pass
        return 1
    _write_count(0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
