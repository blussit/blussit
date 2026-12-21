"""
Server CPU per request — the number docs/SCALING.md §2 plans with.

A light closed-loop client keeps C requests in flight against ONE local API
process (pinned to one core with `taskset`) and reads that process's CPU
time from /proc/<pid>/stat before and after N requests:

    cpu_ms = (utime + stime delta) / N        1-core ceiling ≈ 1000 / cpu_ms rps

Unlike locust's latency on a shared laptop, this barely depends on the
client, so it compares two builds fairly. Run each scenario a few times and
take the median; alternate the builds you compare (A, B, A, B).

    taskset -c 4,5 backend/.venv/bin/python scripts/loadtest/cpu_per_request.py \\
        http://127.0.0.1:8765 "$(cat /tmp/loadtest-api.pid)" health,me,quote,scan,offer,dial

Env: LOADTEST_FIXTURE (from seed_local.py), N (2000), C (4), R (3 repeats),
LOADTEST_EXOTEL_TOKEN (dial). LOCAL ONLY: refuses any host but this machine.
"""
import asyncio
import json
import os
import statistics
import sys
import time
import uuid
from urllib.parse import urlparse

import httpx

TICK = os.sysconf("SC_CLK_TCK")
_LOCAL = {"localhost", "127.0.0.1", "::1"}


def cpu_seconds(pid: int) -> float:
    fields = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / TICK  # utime + stime


def scenarios(fx: dict) -> dict:
    auth = {"Authorization": f"Bearer {fx.get('token', '')}"}
    one = [{"vehicle_type": fx.get("vehicle_type"), "quantity": 1, "service_ids": [fx.get("service_id")]}]
    live = (fx.get("active_card_ids") or fx.get("card_ids") or ["X"])[0]
    new = (fx.get("card_ids") or ["X"])[-1]
    code = (fx.get("dial_codes") or ["1"])[0]
    token = os.environ.get("LOADTEST_EXOTEL_TOKEN", "")
    return {
        "health": ("GET", lambda: "/api/health", {}, None),
        "me": ("GET", lambda: "/api/v1/auth/me", auth, None),
        "quote": ("POST", lambda: "/api/v1/bookings/quote", auth, {"lines": one, "address_id": fx.get("address_id")}),
        "scan": ("GET", lambda: f"/api/v1/public/cards/{live}", {}, None),
        "scan_new": ("GET", lambda: f"/api/v1/public/cards/{new}", {}, None),
        "offer": ("GET", lambda: "/api/v1/public/contact-card/offer", {}, None),
        "dial": ("GET", lambda: (
            f"/api/v1/telephony/exotel/dial-target?CallSid={uuid.uuid4().hex}&CallFrom=09123456789"
            f"&CallTo=08000000000&digits=%22{code}%22&token={token}"
        ), {}, None),
        "vehicle_types": ("GET", lambda: "/api/v1/vehicle-types", {}, None),
    }


async def measure(base: str, pid: int, name: str, method: str, path, headers: dict, body, n: int, conc: int, reps: int) -> dict:
    limits = httpx.Limits(max_connections=conc, max_keepalive_connections=conc)
    async with httpx.AsyncClient(base_url=base, timeout=30, limits=limits) as client:
        async def once() -> int:
            kwargs = {"headers": headers}
            if body is not None:
                kwargs["json"] = body
            return (await client.request(method, path(), **kwargs)).status_code

        for _ in range(60):  # warm-up
            await once()
        runs = []
        for _ in range(reps):
            latencies: list[float] = []
            codes: dict[int, int] = {}
            left = [n]

            async def worker() -> None:
                while left[0] > 0:
                    left[0] -= 1
                    started = time.perf_counter()
                    status = await once()
                    latencies.append(time.perf_counter() - started)
                    codes[status] = codes.get(status, 0) + 1

            c0, t0 = cpu_seconds(pid), time.perf_counter()
            await asyncio.gather(*(worker() for _ in range(conc)))
            c1, t1 = cpu_seconds(pid), time.perf_counter()
            latencies.sort()
            runs.append({"cpu_ms": (c1 - c0) * 1000 / n, "rps": n / (t1 - t0), "codes": codes,
                         "p50": latencies[len(latencies) // 2] * 1000, "p95": latencies[int(len(latencies) * 0.95)] * 1000})
    return {
        "name": name,
        "cpu_ms_median": round(statistics.median(r["cpu_ms"] for r in runs), 2),
        "cpu_ms_runs": [round(r["cpu_ms"], 2) for r in runs],
        "p50_ms": round(statistics.median(r["p50"] for r in runs), 1),
        "p95_ms": round(statistics.median(r["p95"] for r in runs), 1),
        "rps": round(statistics.median(r["rps"] for r in runs)),
        "codes": runs[-1]["codes"],
    }


def main() -> None:
    if len(sys.argv) != 4:
        sys.exit("usage: cpu_per_request.py <base-url> <api-pid> <scenario,scenario,...>")
    base, pid, names = sys.argv[1], int(sys.argv[2]), sys.argv[3].split(",")
    if (urlparse(base).hostname or "") not in _LOCAL:
        sys.exit("Refusing: CPU-per-request runs only against an API process on this machine.")
    fixture_path = os.environ.get("LOADTEST_FIXTURE", "")
    fx = json.load(open(fixture_path)) if fixture_path else {}
    table = scenarios(fx)
    n, conc, reps = int(os.environ.get("N", "2000")), int(os.environ.get("C", "4")), int(os.environ.get("R", "3"))
    for name in names:
        method, path, headers, body = table[name]
        print(json.dumps(asyncio.run(measure(base, pid, name, method, path, headers, body, n, conc, reps))), flush=True)


if __name__ == "__main__":
    main()
