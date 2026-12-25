#!/usr/bin/env bash
# Latency / error check for the Lightsail API: prints overall + per-route p50/p95/p99, the 5xx rate and the
# database operations per second, and exits 1 when a limit is broken — run it by hand, from cron, or from an
# uptime tool that can call a script.
#
#   scripts/check-latency.sh                       # defaults: p95 <= 1500 ms, 5xx <= 2% (needs >= 20 requests)
#   scripts/check-latency.sh 800 0.01              # stricter limits
#
# Numbers are since the API process started (a deploy/restart resets them) and per process.
set -euo pipefail
HOST="${LIGHTSAIL_HOST:-ubuntu@13.203.100.96}"
KEY="${LIGHTSAIL_KEY:-$HOME/.ssh/blussit_lightsail}"
P95="${1:-1500}"
ERR="${2:-0.02}"
exec ssh -i "$KEY" -o IdentitiesOnly=yes -o ConnectTimeout=15 "$HOST" \
  "docker exec blussit-api-1 python -m app.scripts.metrics_summary --max-p95-ms $P95 --max-error-rate $ERR --min-requests 20"
