"""Prints the running API's latency/error summary (from /api/metrics/summary, inside the container).

  python -m app.scripts.metrics_summary                      # human table
  python -m app.scripts.metrics_summary --json
  python -m app.scripts.metrics_summary --max-p95-ms 1500 --max-error-rate 0.02 --min-requests 20
      exit 1 if the overall p95 or the 5xx rate is above the limit (with at least --min-requests seen)

Used by scripts/check-latency.sh (cron/alerts) and by scripts/deploy-lightsail.sh's post-deploy watch.
"""
import argparse
import json
import os
import sys
import urllib.request


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--max-p95-ms", type=float)
    ap.add_argument("--max-error-rate", type=float)
    ap.add_argument("--min-requests", type=int, default=1)
    ap.add_argument("--top", type=int, default=8)
    args = ap.parse_args()
    port = os.environ.get("PORT", "8080")
    try:
        data = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/metrics/summary", timeout=5).read())
    except Exception as exc:  # noqa: BLE001
        print(f"metrics unavailable: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(data))
    else:
        db = data.get("db", {})
        print(f"requests {data['requests']}  p50 {data['p50_ms']} ms  p95 {data['p95_ms']} ms  p99 {data['p99_ms']} ms  5xx {data['server_errors']} ({data['error_rate']:.2%})")
        print(f"database ops/s: {db.get('ops_per_second_10s')} (10 s) / {db.get('ops_per_second_60s')} (60 s)   breakers: {data.get('circuit_breakers')}")
        for r in data["routes"][: args.top]:
            print(f"  {r['method']:6} {r['route'][:58]:58} {r['status']} n={r['count']:<5} p95={r['p95_ms']} ms")
    bad = []
    if data["requests"] >= args.min_requests:
        if args.max_p95_ms is not None and data["p95_ms"] > args.max_p95_ms:
            bad.append(f"p95 {data['p95_ms']} ms > {args.max_p95_ms}")
        if args.max_error_rate is not None and data["error_rate"] > args.max_error_rate:
            bad.append(f"5xx rate {data['error_rate']:.2%} > {args.max_error_rate:.2%}")
    if bad:
        print("THRESHOLD EXCEEDED: " + "; ".join(bad), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
