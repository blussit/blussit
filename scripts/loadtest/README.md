# Load tests (locust)

Hot-path load tests for the API. Results and the capacity model are in
[docs/SCALING.md](../../docs/SCALING.md).

**Never run these against production** (`blussit.com`, `api.blussit.com`).
The locustfile refuses those hosts, and any host that is not this machine
unless it is exactly `LOADTEST_ALLOWED_HOST`. The seed script refuses any
database that is not on this machine or whose name doesn't start with
`loadtest_` or `feat_scale_`.

## Scenarios (`locustfile.py`, one class each)

| Class | Request | Notes |
|---|---|---|
| `ScanPage` | `GET /api/v1/public/cards/{card_id}` | 8 in 10 hit a live card (seeded active: settings read + buffered activity), the rest a new card; after the first call 1 in 10 is an unknown card |
| `CardOffer` | `GET /api/v1/public/contact-card/offer` (3) + `POST …/quote` (1) | a 4xx business refusal counts as served |
| `BookingQuote` | `POST /api/v1/bookings/quote` | as the seeded customer |
| `AuthMe` | `GET /api/v1/auth/me` | |
| `PaymentWebhook` | `POST /api/v1/payments/webhook` | signed with `LOADTEST_WEBHOOK_SECRET`; unknown orders (no money moves); 1 in 5 is a replay |
| `DialTarget` | `GET /api/v1/telephony/exotel/dial-target` | `LOADTEST_EXOTEL_TOKEN` |
| `CatalogueGets` | `/services`, `/vehicle-types`, `/booking-policy`, `/homepage-config`, `/subscription-plans` | |

If a route isn't built yet (its first call returns 404), that scenario's
users stop quietly. Each user sends `LOADTEST_RPS_PER_USER` requests per
second (default 1), so `-u 100` is about 100 requests/second.

## Local run (one API process = one Cloud Run instance)

Install locust in a **scratch** venv (not the backend's):

```bash
python3 -m venv /tmp/locust-venv && /tmp/locust-venv/bin/pip install locust
```

1. A throwaway database on the local replica set (`scripts/dev.sh up`
   starts it on :27099). Pass every setting on the command line — never
   `source` an env file (an unescaped `&` in a URI silently falls back to
   whatever the shell has):

   ```bash
   export LT_JWT="$(openssl rand -hex 24)"     # any 32+ char secret, used by both steps
   ENV_FILE=/dev/null PYTHONPATH=backend \
   MONGO_URI="mongodb://127.0.0.1:27099/?replicaSet=rs0&directConnection=true" \
   MONGO_DB_NAME=loadtest_local JWT_SECRET_KEY="$LT_JWT" APP_ENV=development \
   WHATSAPP_PROVIDER=log RAZORPAY_KEY_ID=rzp_test_fake RAZORPAY_KEY_SECRET=fake \
   backend/.venv/bin/python scripts/loadtest/seed_local.py /tmp/loadtest-fixture.json
   ```

2. The API as Cloud Run runs it (`RUN_MODE=api`, one uvicorn process; pin
   it to one core with `taskset` to mimic one vCPU). Providers stay `log`:

   ```bash
   cd backend && env -i PATH="$PATH" HOME="$HOME" ENV_FILE=/dev/null \
     MONGO_URI="mongodb://127.0.0.1:27099/?replicaSet=rs0&directConnection=true" \
     MONGO_DB_NAME=loadtest_local JWT_SECRET_KEY="$LT_JWT" APP_ENV=development RUN_MODE=api \
     DEBUG=false WHATSAPP_PROVIDER=log RAZORPAY_KEY_ID=rzp_test_fake RAZORPAY_KEY_SECRET=fake \
     RAZORPAY_WEBHOOK_SECRET=loadtest-webhook-secret EXOTEL_WEBHOOK_TOKEN=loadtest-exotel-token \
     RATE_LIMIT_ENABLED=false CORS_ORIGINS=http://localhost:5173 \
     taskset -c 2 .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8765 --no-access-log &
   echo $! > /tmp/loadtest-api.pid
   ```

   To measure the rate limiter too, start it with `RATE_LIMIT_ENABLED=true
   RATE_LIMIT_SHARED=on TRUST_PROXY_HEADERS=true` and run locust with
   `LOADTEST_ROTATE_XFF=1` (each request looks like a different client).

3. One scenario at a time, 60 s each:

   ```bash
   LOADTEST_FIXTURE=/tmp/loadtest-fixture.json \
   LOADTEST_WEBHOOK_SECRET=loadtest-webhook-secret LOADTEST_EXOTEL_TOKEN=loadtest-exotel-token \
   taskset -c 4,5 /tmp/locust-venv/bin/locust -f scripts/loadtest/locustfile.py \
     --host http://127.0.0.1:8765 --headless -u 100 -r 100 -t 60s --csv /tmp/lt/quote --only-summary BookingQuote
   ```

   `/tmp/lt/quote_stats.csv` has p50/p95/p99 and requests/s. To find one
   instance's ceiling, raise `-u` (or `LOADTEST_RPS_PER_USER`) until p95
   passes the budget in docs/SCALING.md or failures appear.

   **CPU per request** (the number SCALING.md §2 plans with —
   locust's latency on a shared laptop mostly measures locust):
   `cpu_per_request.py` keeps 4 requests in flight against the pinned
   process and reads its CPU time from `/proc/<pid>/stat`:

   ```bash
   LOADTEST_FIXTURE=/tmp/loadtest-fixture.json LOADTEST_EXOTEL_TOKEN=loadtest-exotel-token \
   taskset -c 4,5 backend/.venv/bin/python scripts/loadtest/cpu_per_request.py \
     http://127.0.0.1:8765 "$(cat /tmp/loadtest-api.pid)" health,me,quote,scan,scan_new,offer,dial
   ```

   One JSON line per scenario (`cpu_ms_median`, p50/p95, rps). To compare
   two builds, alternate them (A, B, A, B) and compare medians — the
   laptop's own noise is ±30 %.

4. Clean up: `kill "$(cat /tmp/loadtest-api.pid)"` (only that PID — never
   `pkill -f`), then drop the database:

   ```bash
   backend/.venv/bin/python -c "import pymongo; pymongo.MongoClient('mongodb://127.0.0.1:27099/?replicaSet=rs0&directConnection=true').drop_database('loadtest_local')"
   ```

## Staging

1. A separate Cloud Run service (or project) with its **own** Atlas cluster
   or database — never the live cluster — `APP_ENV=staging`, providers
   `log` (`WHATSAPP_PROVIDER=log`, `SHIPPING_PROVIDER=log`,
   `TELEPHONY_PROVIDER=log`, Razorpay **test** keys,
   `RAZORPAY_WEBHOOK_SECRET` = a staging-only value).
2. Seed it with the seed script from a machine that can reach the staging
   database only through its own URI (the script refuses non-local hosts:
   for staging, seed with `python -m app.seed` and create the fixture
   customer / token by hand, or temporarily run the script against a local
   copy and restore it).
3. Run locust from a machine in or near `asia-south1` (a laptop on home
   Wi-Fi measures the Wi-Fi):

   ```bash
   LOADTEST_ALLOWED_HOST=blussit-api-staging-xxxx.a.run.app LOADTEST_FIXTURE=staging-fixture.json \
   locust -f scripts/loadtest/locustfile.py --host https://blussit-api-staging-xxxx.a.run.app \
     --headless -u 500 -r 50 -t 5m --csv out/staging-quote BookingQuote
   ```

   For thousands of requests/second use locust's distributed mode
   (`--master` + several `--worker` processes / machines).
4. Watch Cloud Run (instance count, p95, 5xx), Atlas (connections, CPU,
   opcounters, queue) and the `mongo_pool_saturated` /
   `shared_rate_limit_unavailable` log lines while it runs.

## Money scenarios (`money_scenarios.py`)

Four checks for the shared money code (docs/MONEY_SINGLE_SOURCE.md §5.5) — they ASSERT, not just time:
`a` 50 concurrent admin booking-list pages (every row carries `money_chip` / `money_flags`) ·
`b` 20 distinct cash completions + 5 simultaneous discounts on one booking (exactly one wins, four answer 409) ·
`c` 30 admin tabs polling Finance + Analytics each second (reports the fast-repeat-poll ratio, target ≥ 90 %) ·
`d` a Razorpay webhook replay storm (every replay a quiet 2xx; check by hand that the order is paid once).

```bash
backend/.venv/bin/python scripts/loadtest/money_scenarios.py --fixture /tmp/money-fixture.json \
    --host http://127.0.0.1:8765 --only a,b,c,d --seconds 20
```

The fixture (JSON, never committed) is described at the top of the script: admin token, center id, 20 cash booking ids,
one discount booking id, and optionally the webhook secret / an unpaid order. It refuses to run unless the host is this
machine, the fixture's `db_name` is a throwaway local database (`loadtest_` / `feat_scale_` / `blussit_dev`) and any
`MONGO_URI` in the shell is local. Run it only on the local docker Mongo (`scripts/dev.sh up`).
