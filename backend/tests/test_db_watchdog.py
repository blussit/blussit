"""The database watchdog restarts a process ONLY when its own client is wedged
(its ping keeps failing while a fresh connection works) — never for a real
database outage, never during start-up, never on a short blip."""
import asyncio

import pytest

from app.core.db_watchdog import DbWatchdog


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(main_ok, fresh_ok, clock, exits, **kw):
    async def ping_main():
        return main_ok["v"]

    async def ping_fresh():
        return fresh_ok["v"]

    return DbWatchdog(ping_main=ping_main, ping_fresh=ping_fresh, exit_process=lambda: exits.append(1), now=clock, **kw)


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_healthy_never_exits():
    clock, exits = Clock(), []
    w = make({"v": True}, {"v": True}, clock, exits)
    clock.t += 500
    assert run(w.tick()) == "ok"
    assert exits == []


def test_short_blip_is_ignored_and_recovers():
    clock, exits = Clock(), []
    main = {"v": False}
    w = make(main, {"v": True}, clock, exits)
    clock.t += 200
    assert run(w.tick()) == "failing"
    clock.t += 20  # still under the wedge threshold
    assert run(w.tick()) == "failing"
    main["v"] = True
    assert run(w.tick()) == "ok"
    assert exits == []


def test_wedged_client_with_working_fresh_connection_restarts():
    clock, exits = Clock(), []
    w = make({"v": False}, {"v": True}, clock, exits)
    clock.t += 200
    assert run(w.tick()) == "failing"
    clock.t += 50
    assert run(w.tick()) == "exit"
    assert exits == [1]


def test_real_database_outage_does_not_restart():
    clock, exits = Clock(), []
    w = make({"v": False}, {"v": False}, clock, exits)
    clock.t += 200
    run(w.tick())
    clock.t += 600
    assert run(w.tick()) == "db_down"
    assert exits == []


def test_never_exits_during_startup_window():
    clock, exits = Clock(), []
    w = make({"v": False}, {"v": True}, clock, exits, min_uptime=300)
    run(w.tick())
    clock.t += 100  # wedged long enough, but the process is only 100 s old
    assert run(w.tick()) == "wedged_waiting"
    assert exits == []
    clock.t += 250
    assert run(w.tick()) == "exit"
