"""
Money load scenarios (docs/MONEY_SINGLE_SOURCE.md §5.5 "Load test").

Four scenarios that must hold before any screen switches to the shared money reader:

    a  list     50 concurrent admin booking-list pages — every row carries `money_chip` / `money_flags`
    b  cash     20 distinct bookings completed with cash collected at once + 5 simultaneous discounts on ONE booking
                (same `expected_version`, so exactly one wins and the other four answer 409)
    c  poll     30 admin tabs polling Finance summary + Analytics every second — reports the cache hit ratio
                (a poll that comes back within the cache window should be far faster than the first)
    d  webhook  a Razorpay webhook replay storm — the same signed event delivered many times, concurrently;
                every reply must be 2xx and (when the fixture names an order) the money must move once

Plain asyncio + httpx (no locust needed) so each scenario can ASSERT its invariant, not just time requests.

    backend/.venv/bin/python scripts/loadtest/money_scenarios.py --fixture /tmp/money-fixture.json \
        --host http://127.0.0.1:8765 [--only a,b,c,d] [--seconds 20]

The fixture is a JSON file (never committed) written by you after seeding a throwaway local database
(scripts/loadtest/seed_local.py + a few bookings):

    {
      "db_name": "loadtest_local",                   # must start with loadtest_ / feat_scale_ / blussit_dev
      "admin_token": "<jwt>", "center_id": "<24 hex>",
      "cash_booking_ids": ["<24 hex> x 20"],         # arrived/working jobs with a cash amount due (scenario b)
      "discount_booking_id": "<24 hex>",             # one open booking with something still due (scenario b)
      "webhook_secret": "<the backend's RAZORPAY_WEBHOOK_SECRET>",   # scenario d (optional)
      "webhook_order_id": "<an unpaid local order id>"               # scenario d (optional; omit = unknown order, no money moves)
    }

SAFETY (all three must hold or the script exits before sending a single request):
  1. the host is this machine (localhost / 127.0.0.1 / ::1) — production (blussit.com) is refused whatever else is set;
  2. the fixture names a throwaway LOCAL database (prefix loadtest_ / feat_scale_ / blussit_dev);
  3. if MONGO_URI is set in this shell it must point at this machine too (an unescaped `&` in a sourced env file can
     silently fall through to production — never `source` one; pass settings on the command line).
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import statistics
import sys
import time
import uuid
from urllib.parse import urlparse

import httpx

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_PRODUCTION = ("blussit.com",)
_DB_PREFIXES = ("loadtest_", "feat_scale_", "blussit_dev")


def refuse_unless_local(host_url: str, fixture: dict, environ: dict | None = None) -> None:
    """Exit (SystemExit) unless every safety rule holds. Pure + importable so a test can pin it."""
    env = os.environ if environ is None else environ
    host = (urlparse(host_url).hostname or "").lower()
    if any(host == p or host.endswith("." + p) for p in _PRODUCTION):
        raise SystemExit(f"Refusing to load-test production ({host}).")
    if host not in _LOCAL_HOSTS:
        raise SystemExit(f"Refusing host {host!r}: money scenarios run against this machine only.")
    db = str(fixture.get("db_name") or "")
    if not db.startswith(_DB_PREFIXES):
        raise SystemExit(f"Refusing: fixture db_name {db!r} must start with one of {_DB_PREFIXES} (a throwaway local database).")
    uri = env.get("MONGO_URI", "")
    if uri:
        hosts = urlparse(uri).netloc.rsplit("@", 1)[-1]
        names = [h.strip().rsplit(":", 1)[0].strip("[]") for h in hosts.split(",") if h.strip()]
        if not names or any(n not in _LOCAL_HOSTS for n in names):
            raise SystemExit("Refusing: MONGO_URI in this shell does not point at this machine.")


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(p / 100 * (len(ordered) - 1))))]


def _summary(name: str, lat: list[float]) -> str:
    return f"{name}: n={len(lat)} p50={_pct(lat, 50) * 1000:.0f}ms p95={_pct(lat, 95) * 1000:.0f}ms max={max(lat or [0]) * 1000:.0f}ms"


class Run:
    def __init__(self, client: httpx.AsyncClient, fx: dict):
        self.c = client
        self.fx = fx
        self.auth = {"Authorization": f"Bearer {fx['admin_token']}"}
        self.failures: list[str] = []

    async def timed(self, method: str, url: str, **kw) -> tuple[httpx.Response, float]:
        t0 = time.perf_counter()
        r = await self.c.request(method, url, headers={**self.auth, **kw.pop("headers", {})}, **kw)
        return r, time.perf_counter() - t0

    def check(self, ok: bool, message: str) -> None:
        if not ok:
            self.failures.append(message)

    # a ---------------------------------------------------------------------------------------------------------
    async def scenario_a(self, pages: int = 50) -> None:
        cid = self.fx["center_id"]
        results = await asyncio.gather(*[self.timed("GET", f"/api/v1/bookings/center/{cid}", params={"period": "30d"}) for _ in range(pages)])
        lat = [t for _, t in results]
        bad = [r.status_code for r, _ in results if r.status_code != 200]
        self.check(not bad, f"a: {len(bad)} of {pages} list pages were not 200 ({sorted(set(bad))})")
        rows = []
        for r, _ in results[:1]:
            body = r.json() if r.status_code == 200 else {}
            rows = body.get("items") or body.get("bookings") or (body if isinstance(body, list) else [])
        if rows:
            self.check(all("money_chip" in x and "money_flags" in x for x in rows), "a: a booking row is missing money_chip / money_flags")
        print(_summary("a  booking list x%d" % pages, lat), f"rows/page={len(rows)}")

    # b ---------------------------------------------------------------------------------------------------------
    async def scenario_b(self) -> None:
        ids = self.fx.get("cash_booking_ids") or []
        did = self.fx.get("discount_booking_id")
        tasks = [self.timed("POST", f"/api/v1/bookings/{b}/complete-for-captain", json={"payment": "cash", "reason": "loadtest cash"}) for b in ids[:20]]
        # five different discount targets, all against the SAME version of the same booking: one wins, four are stale
        version = None
        if did:
            dry, _ = await self.timed("POST", f"/api/v1/bookings/{did}/discount", json={"amount": 1, "reason": "loadtest dry run", "dry_run": True})
            version = dry.json().get("version") if dry.status_code == 200 else None
            self.check(version is not None, f"b: could not read the discount booking's version ({dry.status_code})")
            for n in range(5):
                tasks.append(self.timed("POST", f"/api/v1/bookings/{did}/discount", json={
                    "amount": 10 + n, "reason": f"loadtest race {n}", "expected_version": version, "idempotency_key": f"lt-{uuid.uuid4().hex}"}))
        results = await asyncio.gather(*tasks)
        cash, disc = results[: len(ids[:20])], results[len(ids[:20]):]
        bad_cash = [r.status_code for r, _ in cash if r.status_code >= 400]
        self.check(not bad_cash, f"b: {len(bad_cash)} cash completions failed ({sorted(set(bad_cash))})")
        if did and version is not None:
            ok = [r for r, _ in disc if r.status_code == 200]
            stale = [r for r, _ in disc if r.status_code == 409]
            self.check(len(ok) == 1 and len(stale) == 4, f"b: expected exactly one discount to win and four 409s; got {len(ok)} x 200, {len(stale)} x 409, others {[r.status_code for r, _ in disc]}")
        print(_summary("b  cash completions", [t for _, t in cash]), "|", _summary("discount race", [t for _, t in disc]))

    # c ---------------------------------------------------------------------------------------------------------
    async def scenario_c(self, tabs: int = 30, seconds: int = 20) -> None:
        cid = self.fx["center_id"]
        first: list[float] = []
        later: list[float] = []

        async def tab(i: int) -> None:
            end = time.perf_counter() + seconds
            n = 0
            while time.perf_counter() < end:
                for url, params in (("/api/v1/admin/finance/summary", None), (f"/api/v1/analytics/manager-dashboard/{cid}", None)):
                    r, t = await self.timed("GET", url, params=params)
                    if r.status_code not in (200, 404):
                        self.check(False, f"c: {url} answered {r.status_code}")
                    (first if n == 0 else later).append(t)
                n += 1
                await asyncio.sleep(1.0)

        await asyncio.gather(*[tab(i) for i in range(tabs)])
        # "Hit" = a poll served at least 3x faster than the median of the first (cold) polls; the 3 s in-process
        # cache in FinanceService._bookings_earning makes repeat polls within the window cheap.
        cold = statistics.median(first) if first else 0.0
        hits = sum(1 for t in later if cold and t <= cold / 3)
        ratio = hits / len(later) if later else 0.0
        print(_summary("c  finance+analytics polls", first + later), f"cold_median={cold * 1000:.0f}ms fast_ratio={ratio:.0%} (target >= 90% of repeat polls)")

    # d ---------------------------------------------------------------------------------------------------------
    async def scenario_d(self, deliveries: int = 100) -> None:
        secret = self.fx.get("webhook_secret")
        if not secret:
            print("d  webhook replay storm: skipped (fixture has no webhook_secret)")
            return
        order = self.fx.get("webhook_order_id") or f"order_lt_{uuid.uuid4().hex[:10]}"
        event_id = f"evt_lt_{uuid.uuid4().hex[:14]}"
        raw = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": {
            "id": f"pay_lt_{event_id[-10:]}", "order_id": order, "status": "captured"}}}}).encode()
        sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        headers = {"Content-Type": "application/json", "X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": event_id}

        async def deliver():
            t0 = time.perf_counter()
            r = await self.c.post("/api/v1/payments/webhook", content=raw, headers=headers)
            return r, time.perf_counter() - t0

        results = await asyncio.gather(*[deliver() for _ in range(deliveries)])
        bad = [r.status_code for r, _ in results if r.status_code >= 300]
        self.check(not bad, f"d: {len(bad)} of {deliveries} replays were rejected ({sorted(set(bad))}) — a replay must be a quiet 2xx")
        print(_summary("d  webhook replays x%d" % deliveries, [t for _, t in results]),
              "(check by hand: the order is paid ONCE — one payment row, one wallet/ledger entry)")


async def main_async(args) -> int:
    fixture = json.load(open(args.fixture))
    refuse_unless_local(args.host, fixture)
    only = {s.strip() for s in args.only.split(",") if s.strip()}
    limits = httpx.Limits(max_connections=200, max_keepalive_connections=100)
    async with httpx.AsyncClient(base_url=args.host, timeout=60, limits=limits) as client:
        run = Run(client, fixture)
        if "a" in only:
            await run.scenario_a()
        if "b" in only:
            await run.scenario_b()
        if "c" in only:
            await run.scenario_c(seconds=args.seconds)
        if "d" in only:
            await run.scenario_d()
    for f in run.failures:
        print("FAIL", f)
    print("RESULT:", "FAIL" if run.failures else "PASS")
    return 1 if run.failures else 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Money load scenarios (local only).")
    ap.add_argument("--fixture", required=True, help="JSON fixture, see the module docstring")
    ap.add_argument("--host", default="http://127.0.0.1:8765")
    ap.add_argument("--only", default="a,b,c,d")
    ap.add_argument("--seconds", type=int, default=20, help="scenario c duration")
    sys.exit(asyncio.run(main_async(ap.parse_args())))


if __name__ == "__main__":
    main()
