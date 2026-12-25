#!/usr/bin/env bash
# Black-box smoke test of a DEPLOYED API over real HTTPS — read-only, creates nothing.
#
#   scripts/smoke-deployed.sh                       # https://api-new.blussit.com
#   scripts/smoke-deployed.sh https://api.blussit.com
#   ORIGIN=https://test.blussit.com scripts/smoke-deployed.sh   # also checks CORS for that site
#
# Checks: readiness (database + critical indexes), public catalogue reads, a slot read, that internal endpoints
# are NOT public, security headers, compression, and that an unknown origin is refused by CORS.
# Exit code 1 = at least one check failed. For the booking/payment flows use the app itself (they need OTP + money).
set -uo pipefail
BASE="${1:-https://api-new.blussit.com}"
ORIGIN="${ORIGIN:-https://blussit.com}"
fails=0
check() {  # name, expected, actual
  if [[ "$3" == "$2" ]]; then printf '  ok    %s\n' "$1"; else printf '  FAIL  %s (wanted %s, got %s)\n' "$1" "$2" "$3"; fails=$((fails + 1)); fi
}
code() { curl -s -o /dev/null -w '%{http_code}' --max-time 15 "$@" || echo 000; }

echo "Smoke test: $BASE (origin $ORIGIN)"
check "readiness"                 200 "$(code "$BASE/api/ready")"
check "health"                    200 "$(code "$BASE/api/health")"
check "services list"             200 "$(code -H "Origin: $ORIGIN" "$BASE/api/v1/services?page_size=1")"
check "vehicle types"             200 "$(code "$BASE/api/v1/vehicle-types?active_only=true")"
check "booking policy"            200 "$(code "$BASE/api/v1/booking-policy")"
check "features"                  200 "$(code "$BASE/api/v1/features")"
check "metrics NOT public"        404 "$(code "$BASE/api/metrics")"
check "docs NOT public"           404 "$(code "$BASE/api/docs")"
check "me requires login"         401 "$(code "$BASE/api/v1/auth/me")"
check "bookings require login"    401 "$(code "$BASE/api/v1/bookings/my")"
check "admin users require login" 401 "$(code "$BASE/api/v1/users")"


hdrs="$(curl -s -D - -o /dev/null --max-time 15 -H 'Accept-Encoding: gzip, zstd' "$BASE/api/v1/services?page_size=100")"
grep -qi '^strict-transport-security:' <<<"$hdrs" && check "HSTS header" yes yes || check "HSTS header" yes no
grep -qi '^x-content-type-options: nosniff' <<<"$hdrs" && check "nosniff header" yes yes || check "nosniff header" yes no
grep -qiE '^content-encoding: (zstd|gzip|br)' <<<"$hdrs" && check "response compressed" yes yes || check "response compressed" yes no

allowed="$(curl -s -D - -o /dev/null --max-time 15 -X OPTIONS "$BASE/api/v1/auth/login" -H "Origin: $ORIGIN" -H 'Access-Control-Request-Method: POST' | tr -d '\r' | grep -i '^access-control-allow-origin:' | awk '{print $2}')"
check "CORS allows $ORIGIN"       "$ORIGIN" "${allowed:-none}"
evil="$(code -X OPTIONS "$BASE/api/v1/auth/login" -H 'Origin: https://evil.example' -H 'Access-Control-Request-Method: POST')"
check "CORS refuses unknown site" 400 "$evil"

if [[ $fails -eq 0 ]]; then echo "All checks passed."; else echo "$fails check(s) FAILED." >&2; exit 1; fi
