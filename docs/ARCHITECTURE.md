# BLUSSIT — System Architecture

The one document that explains the whole system — what it does, how it is
built, where everything runs, how the data is shaped and how the main flows
work — so a new developer can understand the complete project from here.

**Status:** written 2026-10-07 (branch `blussit-v2`). The 2026-10-07 round
(customer wallet, booking edits, on-site add-ons, custom multi-car plans, new
WhatsApp templates, manager WhatsApp toggle) has landed in the backend; its
screens are being built. Anything still unfinished is marked **in progress**. See "Keeping this
document current" at the end — the founder's standing rule is that every
change updates this file.

Related documents (more depth on one topic each):
[DEPLOYMENT.md](../DEPLOYMENT.md) (operator runbook) ·
[docs/FEATURE_PLAN_WALLET_EDITS_PLANS_2026-10-07.md](FEATURE_PLAN_WALLET_EDITS_PLANS_2026-10-07.md) (current build spec) ·
[docs/SOCIETY_PLANS.md](SOCIETY_PLANS.md) (society plans in detail) ·
[docs/CONTACT_CARD_ARCHITECTURE.md](CONTACT_CARD_ARCHITECTURE.md) (Blussit Contact Card — design, not built) ·
[docs/SEO_AUDIT_2026-10-06.md](SEO_AUDIT_2026-10-06.md), [docs/SEO_KEYWORDS.md](SEO_KEYWORDS.md) (SEO) ·
[docs/PRE_PRODUCTION_AUDIT_2026-10-07.md](PRE_PRODUCTION_AUDIT_2026-10-07.md) and
[docs/PRODUCTION_REMEDIATION_REPORT_2026-10-07.md](PRODUCTION_REMEDIATION_REPORT_2026-10-07.md) (audit + fixes, IDs like PAY-02 used in code comments) ·
[docs/SECURITY_REPO_CLEANUP.md](SECURITY_REPO_CLEANUP.md) ·
`backend/tests/README.md`. `CONTEXT.md` at the repo root is an older
(2026-08) hand-off note; where it disagrees with this file, this file wins.

Contents: 1 What BLUSSIT is · 2 Big picture · 3 Repository layout ·
4 Backend (request path, RUN_MODE, health, background jobs, configuration) ·
5 Roles and auth · 6 Data model · 7 Core flows · 8 Frontend · 9 External
services · 10 Deployment · 11 Scalability · 12 Observability · 13 Security ·
14 Testing · 15 Limitations and roadmap · 16 Keeping this document current

---

## 1. What BLUSSIT is

A **doorstep car (and bike) wash** business in **Indore** (blussit.com).

- **Customers** book a wash at their address (website, customer app at
  `/app`, or WhatsApp chat), pick a date and a 3-hour slot, pay online
  (Razorpay) or in cash/QR at the door, and track the job live. They can buy
  **monthly passes** (a number of washes for one car or car type, optionally
  on auto-pay), and residents of housing **societies** buy per-car society
  plans (a daily bucket wash + premium washes).
- **Captains** (field washers) get assigned jobs, travel, prove arrival with
  the customer's 4-digit code and GPS, take before/after photos, and collect
  cash or a QR payment when due. They earn per job into a **captain wallet**.
- **Managers** run one **service center**: the booking queue, assigning
  captains, captain KYC and attendance, complaints, selling plans, societies,
  late-cancellation charges, inventory, the center's KPIs.
- **Admins** run the platform: catalogue and prices, plans, coupons,
  centers/zones/capacity, booking policy, users and staff, WhatsApp
  (templates, CRM inbox), reports and audit logs.

All money is in Indian rupees; all business time is **IST** (people-facing
times are 12-hour, e.g. "9:00 AM – 12:00 PM"; slot keys stay 24-hour
`"09:00-12:00"`). Opening hours are 7 AM – 7 PM.

---

## 2. The big picture

```mermaid
flowchart LR
  subgraph Clients
    B[Browser / phone<br/>customer, captain,<br/>manager, admin]
    WA[Customer's WhatsApp]
  end
  subgraph Vercel
    V[blussit.com<br/>prerendered public pages<br/>+ React SPA]
  end
  subgraph "Google Cloud Run (asia-south1) — one image"
    API[blussit-api<br/>RUN_MODE=api<br/>public, 1..10 instances]
    WK[blussit-worker<br/>RUN_MODE=worker<br/>internal, exactly 1]
  end
  DB[(MongoDB Atlas<br/>replica set)]
  RZ[Razorpay<br/>orders · links · subscriptions · refunds]
  META[Meta WhatsApp Cloud API<br/>messages · templates]
  MSG[MSG91<br/>OTP widget / SMS]
  G[Google<br/>Maps · Routes · OAuth]
  R2[Cloudflare R2<br/>public photos bucket<br/>private KYC bucket]
  AN[GA4 · Meta Pixel]

  B -->|HTML/JS| V
  B -->|HTTPS JSON + WebSocket<br/>api.blussit.com| API
  B --> RZ
  B --> MSG
  B --> G
  B --> AN
  WA <--> META
  META -->|webhook| API
  RZ -->|webhook + link callback| API
  API --> DB
  WK --> DB
  API --> RZ & META & MSG & G & R2
  WK --> RZ & META
```

ASCII version:

```
 browser/phone ──HTML──> Vercel (blussit.com: prerendered public pages + SPA)
      │
      ├──HTTPS + WSS──> api.blussit.com = Cloud Run "blussit-api" (RUN_MODE=api, 1..N)
      │                     │  routes, webhooks, websockets (+ relay via ws_events)
      │                     ▼
      │               MongoDB Atlas (replica set: transactions + change streams)
      │                     ▲
      │                     │  sweeps, retries, template sync, index builds, migrations
      │               Cloud Run "blussit-worker" (RUN_MODE=worker, exactly 1, internal)
      │
      ├──> Razorpay checkout modal, MSG91 OTP widget, Google Maps/OAuth, GA4, Meta Pixel
 WhatsApp <──> Meta Cloud API ──webhook──> blussit-api
 Razorpay ──webhook / payment-link callback──> blussit-api
 blussit-api ──> Razorpay, Meta, MSG91, Google Routes, R2 (photos, KYC docs)
 blussit-worker ──> Razorpay (reconciliation), Meta (sends, retries, template sync)
```

Key properties:

- **Stateless API.** Logins are JWTs; nothing about a user lives in an API
  instance's memory. Websocket fan-out across instances goes through the
  `ws_events` collection (each instance tails it with a change stream).
- **Database as the source of truth for everything time-based.** Sweeps
  work from database state, so a restarted or replaced worker simply picks up
  where things are.
- **No Redis, no queue broker.** Background work is asyncio loops in the
  worker; single-flight is a Mongo lease; the WhatsApp queue is a Mongo
  collection with leases and backoff.
- **Fail closed on money and capacity.** Unique indexes + guarded atomic
  updates + transactions; readiness refuses traffic while a critical unique
  index is missing.

---

## 3. Repository layout

```
backend/                      FastAPI service (Python 3.12, Motor/MongoDB)
  Dockerfile                  the ONE image (uvicorn app.main:app); RUN_MODE picks the role
  requirements-runtime.txt    pinned runtime deps (requirements.txt adds dev/test)
  .gcloudignore/.dockerignore keep env files, venvs, tests out of uploads/images
  app/
    main.py                   app wiring: middleware, routers, RUN_MODE, background loops,
                              lease, health/readiness, start-up/shut-down
    core/                     config (settings + production validator), database (client,
                              indexes, critical-index check), security (JWT, hashing),
                              dependencies + authz (role guards, center scoping),
                              rate_limit, storage (local/R2), ws_manager (websocket relay),
                              http_client (pooled outbound HTTP), logging_setup (JSON logs,
                              masking, request ids), exceptions, responses
    routes/v1/                HTTP layer, one router per domain, all under /api/v1
    controllers/              thin glue for some domains (response shaping, audit)
    services/                 business rules (booking_service.py is the heart, ~8.7k lines)
    repositories/             data access (BaseRepository subclasses, index builders)
    models/                   Pydantic document shapes + enums.py
    schemas/                  request/response DTOs
    utils/                    timezone (IST), slots, money rounding, phone + plate
                              normalisation, geo, serializers
    scripts/                  one-off backfills/migrations, seed_dev, smoke test
    seed.py                   reference data + (local only) demo accounts; passwords from SEED_*_PASSWORD / git-ignored backend/.seed-credentials.local / generated (mode 600), none hardcoded
  tests/                      pytest suite (~160 files) on a local replica-set Mongo
frontend/                     React 19 + TypeScript + Vite SPA (Vercel)
  src/App.tsx                 every route, grouped by role
  src/pages/{public,auth,customer,captain,manager,admin,society,shared}/
  src/components/             ui/ (design system), booking/, customer/, captain/, manager/,
                              admin/, public/, shared/, society/, layout/
  src/api/                    one module per backend domain, all via lib/api-client.ts
  src/lib/                    api-client (axios, token refresh), socket, razorpay,
                              googleMaps, otpWidget, metaPixel, date/price helpers
  src/context/                AuthContext, Toast, Confirm, captain i18n (en/hi)
  src/routes/                 ProtectedRoute / GuestOnlyRoute, prefetch
  src/seo/pages.json          titles/descriptions/canonicals + sitemap source
  src/prerender/entry.tsx     SSR entry used at build time
  scripts/prerender.mjs       build-time prerender of the public pages
  vercel.json                 rewrites, security headers, CSP (report-only), caching
scripts/
  deploy-gcp.sh               build one image, deploy blussit-worker then blussit-api
  dev.sh                      local stack: Mongo (docker, :27099) + backend + website
docs/                         this file and the topic documents listed above
DEPLOYMENT.md                 operator runbook
```

**Adding a backend feature** follows the layers: model → schema →
repository → service → (controller) → route → mount the router in
`include_business_routers()` in `backend/app/main.py` → frontend type in
`src/types/index.ts` → `src/api/<domain>.ts` → page/component → route in
`App.tsx` → nav item in the area's layout. New collections get their indexes
in `create_indexes()` (and in `_CRITICAL_INDEXES` if a business rule depends
on a unique index).

---

## 4. Backend

### 4.1 Request path

```
uvicorn → RequestIdMiddleware (X-Request-ID, log context)
        → WorkerRouteGuard (RUN_MODE=worker: 404 except /api/health, /api/ready)
        → GZip → CORS → LimitRequestBody (413; 2 MB JSON, upload caps)
        → CatchUnhandledErrors (JSON 500 inside CORS)
        → security headers (nosniff, DENY framing, noindex, HSTS, uploads CSP,
          short public cache on anonymous catalogue GETs)
        → rate limit (per IP, per instance)
        → router → dependency guards (auth, role, center scope) → controller/service
```

Every response is JSON `{success, data | error_code, message, details}`.
Domain errors are `AppException` subclasses (400/401/403/404/409); a unique
index refusing a write becomes 409 `CONFLICT`; validation errors are 422.
API docs (`/api/docs`) exist only with `DEBUG=true` (never in production).

### 4.2 RUN_MODE — one image, two services

| | `api` | `worker` | `all` (default) |
|---|---|---|---|
| Business routers, webhooks, websockets, `/uploads` | yes | **no** (not mounted; guard 404s) | yes |
| `/api/health`, `/api/ready` | yes | yes | yes |
| Reminder/sweep loop (lease) | no | yes | yes |
| WhatsApp retry loop, template sync loop | no | yes | yes |
| Index creation, boot backfills/migrations, boot template sync | no | yes | yes |
| Websocket relay (`ws_events` change stream) | yes (delivers) | yes (publishes worker events) | yes |

Production must set `RUN_MODE` explicitly (the validator refuses the
default). Code: `_run_mode()`, `_runs_background_jobs()`,
`_serves_public_routes()`, `WorkerRouteGuard`, `include_business_routers()`,
`on_startup()` in `backend/app/main.py`.

**Boot order.** The worker builds indexes in the background after it starts
answering probes (`_deferred_init`: indexes → employee ids → launch offer →
`last_completed_at` → seat ownership → booking money fields → open
late-cancel charges moved to the customer wallet → booking address
snapshots → template sync; the last three come from the 2026-10-07 round
and are looked up by name in `_OPTIONAL_BOOT_TASKS` — idempotent, skipped
if absent, a failure is logged and retried next boot). The API never
builds indexes; its `/api/ready` only checks that the critical unique indexes
exist. So on a brand-new database the API is not ready until the worker's
first build finishes, and every deploy rolls out the worker first.

**Shutdown.** SIGTERM → uvicorn stops taking requests (4 s) → `on_shutdown`
sets the stop event; loops end at their next checkpoint (never mid-send),
start-up work and background WhatsApp sends get the rest of a 5 s grace, then
the HTTP clients and the database are closed. The lease is released so
another worker can take over at once.

### 4.3 Health and readiness

- `GET /api/health` — liveness. No dependency is touched. 503 `LOOP_DEAD` only
  if a background loop this process started has ended while not shutting
  down (the worker's liveness probe then restarts it). Reports `mode`.
- `GET /api/ready` — readiness. 200 only when Mongo answers a ping within 2 s
  and every index in `_CRITICAL_INDEXES` exists (cached 60 s after success);
  otherwise 503 `NOT_READY` with `checks` (and `missing_indexes`). Used by both
  services' startup probes and the deploy script.

### 4.4 Background jobs (worker)

The **reminder loop** (`_reminder_loop` → `_sweep_once`) runs every 60 s on
the instance holding the lease `locks._id="reminder_loop"` (90 s, renewed
between sweeps and every 10 s inside long ones; a lost renewal stops the pass
at once). Each pass has a 70 s budget; each sweep 15 s of its own and a hard
60 s timeout (below the lease); one failing sweep is logged and skipped.
Paced sweeps stamp their last run on the lease document (`*_at` fields), so a
fresh worker doesn't re-run them. In order:

| Sweep | What | Cadence |
|---|---|---|
| slot holds | release expired seat holds (`_sweep_holds`) | every pass |
| pending orders | ask Razorpay about checkouts whose browser never verified; settle via the shared claim | every pass |
| unpaid expiry | cancel "pay online" bookings past `payment_window_minutes` (only if still unpaid, PAY-02) after asking Razorpay | every pass |
| payment reminders | one nudge before the window closes (+ WhatsApp buttons) | every pass |
| payment links | settle paid Razorpay payment links | every pass |
| autopay renewals / pending mandates | refresh auto-pay passes from Razorpay | every pass |
| captain start reminders | ping the captain ~30 min before the slot | every pass |
| **customer pre-slot reminders** | `booking_reminder` WhatsApp ~2 h before the slot, 7 AM–7 PM, claim-first (BOOKING, 2026-10-07) | every pass |
| unassigned nudges | manager: booking still has no captain (first WhatsApp, repeats in-app) | every pass |
| late to start / not reached / stuck on the way / overrun / idle after arrival / left site | flag the booking + notify (anti-moonlighting checks) | every pass |
| pass expiring / pass expired | notices + flip to expired (10 AM–7 PM only) | every pass |
| society attendance alerts, society schedule | missed daily wash alert; materialise premium-wash visits | every pass |
| recycle-bin purge | hard-delete bookings soft-deleted > 30 days (refused rows parked) | every pass |
| seat counter check | `reconcile_slot_counters(repair=False)`; drift logged as ERROR | daily |
| **review requests** | `NotificationService.send_review_requests()` — Google review ask ~2 h after a completed + fully paid visit, 10 AM–7 PM, only when the admin set `google_review_url` and the `review_request_google` template is approved; atomic claims (NOTIFY, 2026-10-07 — **in progress** until the template is approved) | every 10 min |
| pass wash reminder | "N washes left" (marketing template, opt-out respected) | hourly |
| repeat-booking nudge | "time for a wash?" to lapsed customers | hourly |

Other worker loops (lease-free; the work claims its own rows):

- **WhatsApp retry** (`_whatsapp_retry_loop`): every 30 s, drains
  `whatsapp_queue` in slices (≤ 20 rows / 4 s each, ≤ 100 rows / 25 s per
  pass); backoff 60 s → 30 min; dead-lettered after 7 attempts or 3 h.
- **Template sync** (`_template_sync_loop`): every 5 min asks for a sync;
  `sync_templates_if_due` runs it at most hourly across instances.
- **Websocket relay**: publishes the worker's events to `ws_events`.

### 4.5 Configuration

All settings are in `backend/app/core/config.py` (`Settings`, read from real
environment variables, else an env file: `ENV_FILE`, else
`backend/.env.development`, else `backend/.env` — never `.env.production`).
`validate_settings()` is the one rule list: the app refuses to start on any
problem (all listed at once) and `scripts/deploy-gcp.sh` runs the same check
on the exact values it ships (`python -m app.core.config --check
--require-production`). Names only below — see DEPLOYMENT.md for which are
secrets.

| Group | Settings | Production rule |
|---|---|---|
| App | `APP_NAME`, `APP_ENV` (development/test/staging/production), `RUN_MODE` (api/worker/all), `API_V1_PREFIX`, `DEBUG`, `LOG_FORMAT`, `SENTRY_DSN`, `SENTRY_TRACES_SAMPLE_RATE` | `APP_ENV=production`, `RUN_MODE` explicit, `DEBUG=false` |
| HTTP edge | `CORS_ORIGINS`, `PUBLIC_BASE_URL`, `RATE_LIMIT_ENABLED`, `TRUST_PROXY_HEADERS`, `TRUSTED_PROXY_COUNT` | https site origins only; `https://api.blussit.com`; limits on; trust proxy (Cloud Run) |
| Database | `MONGO_URI`, `MONGO_DB_NAME` | remote cluster (never localhost) |
| Auth | `JWT_SECRET_KEY`, `JWT_ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES` (15), `REFRESH_TOKEN_EXPIRE_DAYS` (7) | secret ≥ 32 chars, not the default |
| Storage | `STORAGE_PROVIDER` (local/r2), `UPLOAD_DIR`, `R2_ENDPOINT_URL`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET_NAME`, `R2_PRIVATE_BUCKET_NAME`, `R2_PUBLIC_BASE_URL`, `R2_UPLOAD_PREFIX` | r2 with both buckets; public URL is r2.dev/custom domain |
| WhatsApp | `WHATSAPP_PROVIDER` (log/meta_cloud), `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_BUSINESS_ACCOUNT_ID`, `WHATSAPP_BUSINESS_NUMBER`, `WHATSAPP_API_VERSION`, `WHATSAPP_OTP_TEMPLATE_NAME`/`_LANGUAGE`, `WHATSAPP_UPDATE_TEMPLATE_NAME`, `WHATSAPP_TEMP_PASSWORD_TEMPLATE_NAME`, `WHATSAPP_TEMPLATE_LANGUAGE`, `WHATSAPP_WEBHOOK_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET` | meta_cloud; all credentials, templates and the business number required |
| SMS / OTP | `SMS_PROVIDER` (""/log/msg91), `MSG91_AUTH_KEY`, `MSG91_OTP_TEMPLATE_ID`, `MSG91_WIDGET_ID`, `MSG91_TOKEN_AUTH`, `OTP_CHANNEL` (whatsapp/sms) | an SMS fallback (msg91 or the widget trio); never `log` |
| Payments | `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`, `RAZORPAY_LIVE_KEY_ID`/`_SECRET` (parking only) | `rzp_live_` key + secret + webhook secret |
| Google | `GOOGLE_MAPS_BROWSER_KEY`, `GOOGLE_MAPS_SERVER_KEY`, `GOOGLE_OAUTH_CLIENT_ID` | optional |
| Other | `META_PIXEL_ID`, `DEFAULT_PAGE_SIZE`, `MAX_PAGE_SIZE`, `DEV_TOOLS_ENABLED`, `DEV_OTP_CODE` | dev tools refused in production |
| Coupon bundles | `COUPON_BUNDLE_MAX_BYTES` (2 MB), `COUPON_BUNDLE_MAX_ROWS` (100,000), `COUPON_BUNDLE_BATCH_SIZE` (5,000), `COUPON_MISS_LIMIT` (10 per user/device per window; 0 = off), `COUPON_MISS_IP_LIMIT` (40 per IP), `COUPON_MISS_WINDOW_SECONDS` (600) | defaults are fine; see §7.11 |
| Location check | `GEOFENCE_ENFORCE` (true), `GEOFENCE_MIN_SERVICE_SECONDS` (120) | on; `false` is the emergency kill switch (see §7.10) |

Dev tools (fixed OTP `123456`, "log in as") work only with
`DEV_TOOLS_ENABLED=true` **and** `APP_ENV=development` **and** a local
database. Business rules that admins change at runtime are **not** env vars:
they live in the database (booking policy, pricing/commission, capacity,
homepage config, `settings`, `business_settings`, society rate card).

---

## 5. Roles, authentication and authorisation

**Roles** (`UserRole`): `customer`, `captain`, `manager`, `supervisor`,
`admin`. Captains and managers belong to one `service_center_id`. A
**supervisor** has no fixed scope of its own — it's an admin-configured
view/edit grant over 12 sections (bookings, shop orders, shop catalogue &
stock, WhatsApp, service centers, service zones, services, plans &
societies, finance, customer care, website, reports), optionally narrowed
to specific service centers (`center_scope`, for the 3 sections whose data
is tied to one center — bookings, service centers, service zones); see
`core/permissions.py` and the Change log (2026-12-17, both entries) for
the full design.
Account `status`: `active`,
`pending` (captain onboarding) — allowed; `inactive`, `suspended` — refused at
login, on every token use and on refresh (`core/authz.py:account_switched_off`;
customers get 400 `ACCOUNT_INACTIVE`).

**Tokens** (`core/security.py`, `services/auth_service.py`).
- Access JWT (HS256, 15 min): `sub`, `role`, `email`, `phone`,
  `service_center_id`, `tv` (= the user's `token_version`).
- Refresh JWT (7 days): `tv`, a single-use `jti` and a family id `fam`.
  `POST /auth/refresh` rotates: the old `jti` is written to
  `spent_refresh_tokens`; presenting it again within 30 s is treated as a
  multi-tab race, later as **reuse** → the whole family is revoked
  (`refresh_token_families`) and audited (`REFRESH_TOKEN_REUSE`).
- Revocation = bump `token_version` (logout, password change/reset, staff
  resets, first phone proof of a customer which also clears an unproven
  password). Every request reloads the user (`get_current_user` →
  `resolve_access_token`) and rejects a token whose `tv`, role or center no
  longer match the database — **role and center always come from the
  database, never from the token.**
- Passwords: bcrypt (on a worker thread); login checks always cost one bcrypt
  (no account-enumeration timing); wrong passwords are throttled per (account
  + device + source IP), never account-wide — see **Login throttle** below.
- The browser keeps both tokens in `localStorage`; `lib/api-client.ts`
  refreshes ahead of expiry and once on a 401, one refresh at a time across
  calls (rotation-safe across tabs); network errors and 5xx never log out.

**Ways to sign in.**
- Staff (and customers with a password): email/phone + password.
- Customers: phone **OTP** (`/auth/otp/request` + `/auth/otp-login`) or the
  **MSG91 OTP widget** (token verified with MSG91, bound to the phone, and
  single-use via `used_widget_tokens`), or **Google** (ID token checked
  against `GOOGLE_OAUTH_CLIENT_ID`; links only to password-less customer
  accounts; phone collected later).
- Anonymous web booking ends with an OTP (purpose `booking_confirmation`)
  that creates/proves the customer (`ensure_customer_by_phone`,
  `mark_phone_proven`).

**OTP rules.** Purposes `verification`, `booking_confirmation`,
`password_reset` are stored as a `purposes` list on the ONE live code per
phone (`otp_requests`, `_id=otp:<phone>`); each consumer accepts only its own
(`OTP_ACCEPTS`). 10-minute codes; a requester (IP) gets 5 wrong guesses, the
code 15 in all (a stranger can't burn the owner's guesses). Requests
(`AuthService._issue_otp`, in order): (1) a source on **hold** → 429; (2) no
channel can reach the number → refused; (3) **one request per phone per 60 s**
→ 429 `OTP_COOLDOWN` `{details.retry_after}`; (4) per-source count (below);
(5) per-phone allowances; (6) **a resend inside the validity window re-sends the
SAME code** (a stranger asking for a victim's number can never replace or
invalidate the victim's code — only the resend clock and `purposes` move; a new
code is made only when none is live); (7) delivery. Every number is a Settings
value (`OTP_*`, `backend/.env.example`):

| Limit | Default | On breach |
|---|---|---|
| Resend cooldown per phone | 60 s | 429 `OTP_COOLDOWN`, `retry_after` |
| Requests/hour per device (no `X-Device-Id`: per IP) | 5 (the 6th starts a hold) | 429 `OTP_HELD` |
| Requests/hour per IP | 30 | 429 `OTP_HELD` |
| Hold per repeated violation of one source | 5 min → 30 min → 2 h → 24 h (remembered 24 h) | `abuse_holds` (TTL) |
| Codes/hour for one phone from one requester | 5 | 429 `OTP_PHONE_LIMIT` |
| Codes/hour for one phone, all requesters | 15; past it only requesters that have not sent for that phone yet (and devices that signed in to that account) still get a message, up to 40 | beyond: answered as sent when a code is live (no message), else 429 |
| Platform budget WhatsApp+SMS | 500/h, 3000/day | ERROR log + one bell alert to admins and managers; new codes then allowed once per 300 s per source (`OTP_BUSY`); live codes and verifies untouched |

Counters live in `rate_counters` / `abuse_holds` (shared by every instance,
TTL-indexed; keys are hashed, never raw IPs or device ids). The source limits
and the budget are active when `RATE_LIMIT_ENABLED` (always true in
production); per-phone allowances and the cooldown always apply. The browser
sends `X-Device-Id` (random id from `lib/device.ts`); the server only checks its
shape (16–64 of `[A-Za-z0-9_-]`) and always combines it with the IP.

**Channels: WhatsApp first, SMS second — the same code.** The primary channel
stays the Blussit WhatsApp *authentication* template. Meta's Cloud API **cannot
pre-check whether a number is on WhatsApp**, so this is detect-and-fall-back:
(a) a WhatsApp send that the API refuses falls through to SMS in the same
request (`_deliver_otp`); (b) a send Meta accepts and later reports `failed`
with a definite-undeliverable code (131026, 131047, 131030, 133010, 131049,
131021, 130472 — `UNDELIVERABLE_ERROR_CODES`) in the status webhook triggers
`AuthService.otp_whatsapp_failed`: the SAME live code goes out by SMS (MSG91),
once (`sms_fallback` claim, latest send only, counted in the platform budget).
(c) Every OTP popup (login, booking, society enrol, verify/change phone,
forgot password) has a permanent **Send Code By SMS Instead** button
(`OtpSmsButton`; disabled with a countdown during the cooldown) that calls the
same request endpoint with `channel: "sms"` — the same live code by SMS, same
input, same limits/budget; the popup shows "Code Sent On WhatsApp" / "Code
Sent By SMS". `channel` is validated to `{whatsapp, sms}`; SMS with no provider
is a 400. Responses are `{otp_sent, channel, cooldown_seconds}`.

**Login throttle (`services/auth_guard.py`).** Wrong passwords count in a bucket
keyed by (account, device, IP): 5 failures → locked 1 min, 10 → 5 min, 20 → 30
min (for THAT device/IP only; `LOGIN_THROTTLE_STEPS`); a success clears it. A
stranger therefore never locks the owner out (the account itself is never
locked; the old `login_locked_until` fields are ignored). A device that signed
in to the account before (`users.trusted_devices`: HMAC-hashed ids, last 10) is
never blocked. Account-wide failures (30/h) only add a 2 s delay for unknown
devices; one IP with > 60 failures in 10 min across accounts is blocked 10 min
(credential stuffing) — trusted devices excepted. 429 `LOGIN_THROTTLED` with
`details.retry_after`; unknown identifiers throttle identically.

**No enumeration.** `otp/request`, `forgot-password` and `bookings/verify-phone/request`
answer identically for a known customer, an unknown
identifier and a staff (admin/manager/captain) number: same status, shape
(`new_account` is gone), message,
cooldown/caps/holds and — via a pretend send of the same duration
(`OTP_FAKE_SEND_DELAY_MS`) — about the same time. For staff numbers (and unknown
emails / unproven-staff password resets) nothing is sent: an unmatchable
placeholder code (`fake: true`) keeps every counter identical, and verifying
returns the generic "Invalid or expired code." (`otp-login`, `reset-password`,
the widget reset); a suspended customer gets a real code and is told the
standing only after proving the phone. A new phone gets a real code; `otp-login`
answers `{needs_name: true}` after the code checks out and the name is asked
then. `register` checks the phone proof before it says anything is taken.
Staff sign in with email/password; the signed-in verify-phone / add-phone paths
still send to the staff member's own phone. `crm/customers/search`, `booking-access`
and staff-created customers (`auth/customers`) were removed on 2026-10-29;
`crm/customers/typeahead` is the only staff customer lookup.

**Staff phone proof.** An admin/manager types a staff member's phone, so it
is not proof of anything: self-service password reset by code works for staff
only after they verified that exact number themselves
(`self_verified_phone`); otherwise an admin/manager resets it
(`POST /auth/staff/{id}/reset-password`). The WhatsApp bot never adopts or
"proves" a staff account.

**Guards** (`core/dependencies.py`): `require_customer`, `require_captain`,
`require_manager`, `require_admin`, `require_manager_or_admin`,
`require_staff`, `require_any`, `get_optional_user`. `allow_section(section,
action)` (`core/permissions.py`) is the supervisor-aware guard: admin always
passes, a supervisor passes only with that section/action ticked in their own
`permissions`, everyone else is refused — used only on routes that were
already admin-only, never as a substitute for a manager/captain check.

**Center scoping** (`core/authz.py`): `ensure_own_center` (admins bypass;
otherwise both sides must have the same center), `manager_center_or_raise`,
`customers_known_to_center` (a customer is "known" to a center through a
booking there, a plan from it, or a society enrollment in one of its
societies), `ensure_customer_in_scope` (404, not 403, outside it),
`resolve_grant_center_id` (which center a plan sale is credited to). Every
captain step re-checks the booking's center against the captain's current
center.

**Websockets** authenticate the same access token (`?token=`, because
browsers can't send headers on the handshake; it is masked in logs) and
authorise each channel subscription (see 8.3).


---

## 6. Data model (MongoDB)

One database (`MONGO_DB_NAME`) on an Atlas **replica set** — multi-document
transactions (seat reservation, settlement, wallet posts) and change streams
(websocket relay) both need it; the local dev/test Mongo is a one-node
replica set for the same reason. All indexes are declared in
`backend/app/core/database.py:create_indexes()` (plus
`ensure_queue_indexes` in notification_service, `ensure_society_indexes` /
`ensure_society_schedule_indexes` in the society repositories and
`ensure_custom_plan_indexes`). A failed index build only logs; replacing a
unique index builds the new one before dropping the old (`_ensure_replacing_index`).

**Critical unique indexes** (`_CRITICAL_INDEXES`, checked by `/api/ready`):
bookings `uniq_active_customer_slot_v3`, `booking_number`, `uniq_visit_seat_v1`;
payment_orders `uniq_rzp_order`, `uniq_rzp_link`, `uniq_rzp_mandate`; users
`phone`, `email`; `whatsapp_message_dedup.wamid`; slot_capacity (center, date,
slot); daily_capacity (center, date); slot_holds (center, date, slot, holder);
capacity_policy_changes (center, effective_date); customer_charges
(visit_key, kind); customer_wallets `customer_id`; customer_wallet_ledger `key`.

Recurring patterns (look for them before inventing new ones):

- **Insert-first claims** — a document whose `_id` is the thing being claimed
  (`pass_claims`, `payment_order_claims`, `booking_locks`,
  `razorpay_webhook_events`, `used_widget_tokens`, `whatsapp_message_dedup`,
  `society_generation_locks`): the unique `_id` makes "only one wins" a
  database fact; stale claims are taken over atomically.
- **Guarded atomic updates** — `find_one_and_update` with the expected state
  in the filter (status, `holds_seat: true`, `booked_count < capacity`,
  `customer_reminder_sent_at: null`, …): settle once, release once, send once.
- **Idempotency keys on ledgers** — unique `key` on wallet rows
  (`customer_wallet_ledger`, captain `wallet_transactions` `cw:{booking}:{rev}`).
- **Soft delete + recycle bin** — `is_deleted` / `deleted_at` on bookings
  (30-day auto purge); hard deletes refused when money references a row.
- **Audit** — `audit_logs` (kept forever) for every staff/admin change, with
  before/after where relevant.

### 6.1 Identity and access

| Collection | Purpose | Key fields / invariants |
|---|---|---|
| `users` | every account | `role` (customer/captain/manager/admin), `status` (active/inactive/suspended/pending), `phone` (10-digit, unique sparse), `email` (unique sparse), `employee_id` (CAP-NNN, unique sparse), `service_center_id` (staff), `token_version`, `phone_verified`, `self_verified_phone` (staff), embedded `kyc` (captain KYC; numbers masked for managers), `trusted_devices` (hashed ids of devices that signed in; legacy lockout fields are ignored), notification toggles (`whatsapp_new_booking_alerts`, default on; `last_review_request_at`) |
| `users` (customer location) | where each customer is — staff-only, flat | `home_center_id`, `home_city`, `home_state`, `home_pincode`, `home_lat`/`home_lng` (nullable, admin-only in responses), `location_source` (`address`/`booking`/`manual`), `location_updated_at`, `first_booking_center_id`, `last_booking_center_id`, `last_booking_at`, `bookings_count` (booking rows ever created). **Precedence**: default saved address (else newest) with a covering center (zones → nearest within radius → pincode) → latest booking's center (+ its address snapshot) → none; `manual` (admin `PUT /users/{id}/home-center`) is never overwritten. Maintained by `AddressService` create/update/delete (`refresh_customer_location`) and one hook in `create_booking` (`note_booking_created`); boot task `customer locations` backfills unstamped customers (500/batch, 20 s budget, resumes by itself; script `app/scripts/backfill_customer_location.py [--all]`). Indexes `(role, home_center_id)`, `(role, home_city)`, `(role, home_pincode)`. Admin `GET /users?center_id=&city=&pincode=&sort_by=` and `GET /crm/customers` (manager: only customers their center has dealt with — filters never widen it; centre/city/pincode but no coordinates). Never in customer/WhatsApp text. |
| `counters` | atomic sequences | `booking_number` (BK10000+), `captain_employee_id` |
| `otp_requests` | OTP codes | hashed code, `purpose`, attempts (5 guesses), 10-min TTL; send caps per (phone, requester) and per phone |
| `used_widget_tokens` | MSG91 widget tokens are single-use | `_id` = sha256(token), TTL |
| `spent_refresh_tokens`, `refresh_token_families` | refresh-token rotation + reuse detection | TTL |
| `uploaded_documents` | who uploaded each KYC/identity document (download authorisation) | |
| `uploaded_photos`, `upload_counters` | job-photo audit trail (each fresh upload usable once); daily upload caps | |
| `audit_logs` | who did what | actor, module, action, target, center, before/after |

### 6.2 Customers, catalogue and places

| Collection | Purpose | Notes |
|---|---|---|
| `vehicles` | customer cars/bikes | `registration_number_normalized` (same plate allowed on ≤ 2 accounts), `vehicle_type_id` |
| `addresses` | saved addresses | lat/lng; editing one never moves a live booking (bookings keep `address_snapshot`, written at create and on edit, backfilled at boot by `backfill_address_snapshots`) |
| `vehicle_types` | hatchback/sedan/SUV/…/bike | admin-managed, `slug` unique. Delete is a **soft delete** (doc kept with `is_deleted`, `deleted_at`, `deleted_by`; slug freed) so the doc is the tombstone for historical records. `VehicleTypeNames` (`vehicle_type_names.py`, 60 s cache) resolves every id to its original name — never a raw id; unknown → `Removed Car Type`. `GET /vehicle-types/lookup` lists all types with `removed`. Boot task `vehicle type tombstones` rebuilds soft-deleted stubs (`tombstone: true`) for ids that bookings/vehicles/passes/orders/services still reference but whose doc is gone (name from stored `vehicle_label`s). Admin/staff screens add a "Removed" tag; customers don't. New bookings can't use a deleted type (`find_by_id` hides it). |
| `categories`, `services`, `combo_offers` | catalogue | per-vehicle-type prices; `original_price` = display-only MRP; `is_addon`; `variant_group` (bike counts); 4-digit service codes for quick booking |
| `service_include_items` | the library of "what's included" tiles (a small picture + a tag): `name`, `slug` (unique), `image` (a URL; the 12 defaults ship as `/img/includes/*.svg`), `display_order`, `is_active`, `is_system` | seeded at boot by `service include tiles` (insert-only: an admin's edit is never overwritten); a service points at tiles with `include_item_ids` / `exclude_item_ids` (null = never set, the site then falls back to the description lines) |
| `service_centers` | hubs | `code`, location + radius, `service_pincodes`, working hours, per-slot and per-day capacity; `is_active` (stored `true` on create; every lookup treats a missing field as active — `ACTIVE_CENTER = {"is_active": {"$ne": False}}` in `service_center_repository.py`) |
| `service_zones` | coverage polygons | 2dsphere; address → center: zones → nearest center → pincode |
| `capacity_policy_changes` | effective-dated capacity per center | unique (center, effective_date) |
| `coupons`, `coupon_usages`, `coupon_user_usage` | discount codes | per-user use counted atomically (`{coupon}:{user}` counter) |
| `coupon_bundles`, `coupon_codes` | single-use / N-use codes imported in bulk (§7.11) | bundle = benefit + one expiry + uses per code; code = unique normalised `code`, `used_count`, `is_active`, `last_use`; usage rows live in `coupon_usages` (`_id` = `{code}:{booking}`) |
| `faqs`, `testimonials`, `contact_messages`, `settings` (+ `settings_history`), `business_settings` | content and admin settings | `PUT /settings` refuses keys that have dedicated endpoints |
| `coverage_leads`, `site_visits`, `plan_enquiries`, `road_distance_cache` | marketing/ops data, distance cache | |

### 6.3 Bookings and capacity

| Collection | Purpose | Key fields / invariants |
|---|---|---|
| `bookings` | one document per **car** on a visit | `booking_number`; `booking_group_id` (all cars of one visit share it); `customer_id`, `vehicle_id`/`vehicle_type`, services, `address_id` (+ `address_snapshot`); `service_center_id`, `captain_id`; `scheduled_date` (IST calendar date), `scheduled_slot` ("09:00-12:00"); `status`; money: `subtotal`, `discount_amount`, `travel_charge`, `total_amount`, `payment_method`, `payment_status`, `captain_earning`, `platform_earning`, `wallet_settled`/`captain_wallet_posted`; plan: `subscription_id`, covered services; `issue_flag`; arrival code + attempt lock; photos + GPS per step; `is_deleted` |
| `booking_status_history` | every status change | |
| `slot_capacity` | seats per (center, date, slot) | unique; `capacity`, `booked_count`, `held_count`, `is_closed`; reserve only while `booked_count < capacity` |
| `daily_capacity` | seats per (center, date) | unique; same guard |
| `slot_holds` | a customer's temporary hold while checking out | unique (center, date, slot, holder); released by the sweep (not a TTL, so `held_count` drops with it) |
| `booking_locks` | short insert-first lock around a booking's multi-step change | TTL |
| `captain_locations` | GPS breadcrumbs | TTL 30 days |
| `migrations` | one-time boot migration markers | |
| `holidays` | admin-declared breaks when nobody can book (see §7.8) | `scope` all / centers + `service_center_ids`; `start_at` / `end_at` / `notice_from` UTC instants (typed IST `start_date`/`start_time`/`end_date`/`end_time` kept beside them); `message`, `title`; `active`; `cancelled_at` / `cancelled_by`, `ended_early` + `original_end_at` (End Now); indexes (active, end_at), (service_center_ids, end_at) via `ensure_holiday_indexes` |

**Seat ownership (BOOK-02/03).** A visit holds exactly one seat. The booking
records `holds_seat` + `seat_key {service_center_id, date, slot_key}` in the
same transaction that increments the counters; every release is a guarded
flip `holds_seat: true → false` in the same transaction as the decrement, so
a seat is returned exactly once (cancel vs delete vs reschedule races are
safe). `uniq_visit_seat_v1` stops two seats for one visit;
`uniq_active_customer_slot_v3` stops duplicate active bookings for the same
customer, car line and slot. A nightly report (`reconcile_slot_counters`)
compares counters with owned seats; an admin can repair.

**Status machine** (`_ALLOWED_TRANSITIONS` in `booking_service.py`):

```
awaiting_payment ─> pending | cancelled
pending          ─> assigned | cancelled | rescheduled | completed (manager mark-done) | awaiting_payment
assigned         ─> assigned (reassign) | captain_on_the_way | pending | cancelled | rescheduled | completed
captain_on_the_way ─> service_started | pending | cancelled
service_started  ─> completed | cancelled
rescheduled      ─> assigned | rescheduled | cancelled | completed
```

Active statuses (count against capacity/duplicates): awaiting_payment,
pending, assigned, captain_on_the_way, service_started, rescheduled.

### 6.4 Payments and money

| Collection | Purpose | Key fields / invariants |
|---|---|---|
| `payment_orders` | every checkout attempt: one-time **order**, payment **link**, or auto-pay **mandate** | partial-unique `razorpay_order_id` / `razorpay_link_id` / `razorpay_subscription_id`; `open_key` (one open checkout per booking/visit/pass); purpose (booking, subscription, society, custom plan); frozen amount + priced vehicle type; `status`; `settling`; refund fields |
| `payment_order_claims` | insert-first lock serialising order creation per key | |
| `razorpay_webhook_events` | webhook de-dup (`_id` = event id; removed again if processing fails so Razorpay's retry works) | TTL 30 d |
| `razorpay_refunds` | each refund recorded once | |
| `razorpay_plans` | Razorpay plan per (plan, vehicle type, amount) for auto-pay | unique |
| `customer_charges` | late-cancellation charge records (tier, amount, reduce/waive history) | unique (visit_key, kind); status open/applied/waived/settled; settlement moves to the wallet (2026-10-07) |
| `customer_wallets` | one balance per customer — **can be negative**; `carried_due` reserves debt riding on an unpaid booking | unique `customer_id`; posted only by `CustomerWalletService.post` (one transaction: guarded `$inc` + ledger row) |
| `customer_wallet_ledger` | immutable rows: signed amount, kind, balance after, actor, booking, note, `meta` | unique idempotency `key`; kinds (`CustomerWalletEntryKind`) include cancellation, cancellation charge, overpayment, booking spend, payout, adjustment and `refund` ("Plan Refund": one custom-plan car, `meta.custom_plan_id`, key `cp-refund:{cart}:{vehicle}`) |
| `customer_paybacks` | one row per manager payback (MONEY-2): customer, booking + number, center, amount split into `wallet_amount` / `goodwill_amount`, method, reference, reason, note, signals, paid by (id/name/role), `created_at` | unique idempotency `key`; (center, created_at); booking_id; (customer, created_at). Mirrored on the booking as `manager_paybacks[]` + `paid_back_total` (≤ what the customer paid for it) |
| `booking_adjustments` | immutable history of post-booking money changes (2026-10-29): one row per manager / admin discount change or admin edit | `booking_id`, `seq` (per booking, unique), `key` (unique idempotency), `kind` (`discount` / `admin_edit`), actor, `reason`, `before` / `after` money snapshots (discount, total, paid, due, platform earning, tip), `changes[]` (field-level before / after), `payment_adjustments`, `wallet_credit`; no route updates or deletes a row |
| `captain_wallets` | captain balance + `minimum_balance` (₹50; below it no new jobs) | unique `captain_id` |
| `wallet_transactions` | captain ledger | unique `key` (`cw:{booking}:{rev}`): delta-based posting |
| `withdrawal_requests` | captain payouts: pending → approved/rejected, approved → paid/rejected | one pending per captain |

**Settle once (payments).** Browser verify, the Razorpay webhook and the
reconciliation sweep all settle through one guarded claim
(`_apply_order_paid`: open → paid with `settling: true`); whichever is first
wins, the others are no-ops. A payment that can't be applied (target
cancelled, car retyped, amount mismatch) is parked as `paid_attention` for an
admin; refunds go `refund_due` → `refunded` (admin, or a verified
`refund.processed` webhook). Verify fetches the payment from Razorpay and
captures an authorised one before settling (PAY-09).

**Booking money (2026-10-07, spec 1.5).** `total_amount`,
`wallet_applied`, `amount_paid`, `amount_due = max(0, total − wallet_applied −
amount_paid)`, `payment_status` pending / partially_paid / paid / refund_due /
refunded (`services/booking_money.py`, `services/money_service.py`). Every
collection path charges `amount_due`; overpayment goes to the customer
wallet; the captain wallet is posted as deltas against
`captain_wallet_posted`, so completion, later cash collection and add-ons
never double count.

**Tips (MONEY-2, 2026-10-07).** A tip on a manager-done job carries its own
`tip_method` (cash | online, default cash), independent of `payment_method`:
it is added to `total_amount` / `platform_earning` / `amount_paid` and to the
`paid_cash` or `paid_online` bucket of ITS method. A tip saved before the
field existed is cash (`migrate_legacy_tip_method`, run by the boot
`backfill_booking_money`, moves it out of `paid_online`). Collections count
`tips_cash` / `tips_online`.

**Discounts and admin edits (founder 2026-10-28, built 2026-10-29).** The
customer has no discount button; once a booking exists, `POST
/bookings/{id}/discount` (the booking's center manager before completion; an
admin in any state) sets the booking's **manager discount** — a target in whole
rupees or a percent of the bill, with a required reason (`BookingAdjustService`,
`services/booking_adjust_service.py`). Per car, in one transaction serialised
with every other change to the customer's visit: `total_amount −Δ`,
`discount_amount +Δ` (coupon / offer / plan lines untouched), `platform_earning
−Δ` (the captain's earning is a share of the price, never of a discount, so the
platform bears it and it can go negative), then `MoneyService.on_price_change`
recomputes `amount_due` / `amount_paid` / `wallet_applied` / `payment_status`.
The discountable bill excludes the tip and a carried previous balance, so a total
never goes below ₹0. Surplus rule: a discount first lowers what is due; only
money the customer **already paid** for this booking beyond the new total goes
back — to their wallet (ledger kind `price_reduced`, booking-linked, notified),
capped at `paid_by_customer − paid_back_total`; it never mints wallet money. **Discount Only (2026-11-23):** the request's `payback` is `wallet` (default) or `none`; with `none` nothing is credited (`credit_cap=0`) — the bill drops, the extra paid stops counting as received, `not_credited` is returned and audited, and the manager settles it with the customer directly. The dialog shows the choice only when the customer already paid more than the new bill. This
reuses the booking-linked payback rules (cap = what the customer actually paid)
but writes no `customer_paybacks` row, because that table is the center's cash
paid out and feeds `net_collected` (a wallet credit moves no cash). Cash already
taken by the captain stays on his wallet bookkeeping; only the platform side
changes. A plan-covered wash has nothing to discount (`NOTHING_TO_DISCOUNT`).
Idempotent on `idempotency_key`; `expected_version` (a hash of money, status,
schedule, captain — `version` on staff booking reads) and guarded writes give 409
`STALE_BOOKING`; a late payment of the old amount lands as an overpayment in the
wallet (existing rule). KPI revenue / finance read `total_amount` and received
money, so a discount after payment lowers revenue and creates a wallet liability,
never phantom revenue. History: `GET /bookings/{id}/adjustments` (manager of that
center, admin) and an "Edited By Admin" / discount timeline in the booking drawer.
At most 60 money changes per staff account per 5 minutes.

**Admin full edit** (`PATCH /admin/bookings/{id}`, admin only,
`services/booking_admin_edit_service.py`): customer (existing customers; not for a
booking tied to the customer's wallet or plan), address + map pin (lat/lng
validated; optionally re-resolve the center and recompute the distance charge),
services / car type / quantities (re-priced by the same pricing code), coupon
removal, on-site add-on lines, date and slot (open bookings move the visit's one
seat with the normal capacity / holiday / pass rules; completed or cancelled ones
just change), captain (clears or sets; the captain wallet moves by delta rows),
discount, tip (completed jobs), payment corrections and status (with
`force_status` to skip the legal-transition table; cancel runs the normal cancel
flow; a cancelled booking is never re-opened). Every edit needs a `reason`, is
planned first and applied in one transaction, recomputes the money once and
incrementally from the changed components (so history in a stored total is never
rewritten by a formula), supports `dry_run` (the real transaction, aborted —
what the customer owes, what returns to the wallet, the captain's wallet change),
`expected_version`, `idempotency_key`, and writes a `booking_adjustments` row +
audit entry (`ADMIN_EDIT_BOOKING`). Payment rows (`payments[]`, `payment_keys[]`)
are append-only: a correction is a signed `payment_adjustments[]` entry linked to
the payment it corrects. Money edits are refused on a cancelled booking (its money
already went back to the wallet; use the wallet adjustment) and nothing is edited
in the recycle bin. The center's manager gets a bell notice.

### 6.5 Plans, passes and societies

| Collection | Purpose | Key fields / invariants |
|---|---|---|
| `subscription_plans` | plan definitions | `plan_type` (standard / society / hidden custom template), per-type prices, `category_quotas` / `included_service_ids`, `total_service_count`, `billing_cycle`; society plans never public |
| `user_subscriptions` | **passes** — one per car (or car type) per plan period | `customer_id`, `plan_id`, `vehicle_id` (car-bound) or `vehicle_type`, `remaining_service_count` / `remaining_by_category` (custom: `remaining_by_service`), `start_date`/`end_date` (30-day period; washes usable only inside it), `status` (`SubscriptionStatus`: active / expired / cancelled / paused / **scheduled** — a renewal paid ahead, live for the one-live-pass rule, not bookable before its start), payment fields, `extensions[]`, `society_id`/`enrollment_id`, `custom_plan_id`; PLANS-2: `renewal_of_subscription_id` (new pass → the one it renews), `renewed_by_custom_plan_id` / `renewed_by_subscription_id` (old pass → its successor; no more extensions), `promoted_at` (scheduled → active), `refund` (a refunded car: {amount, max_amount, washes, reason, by, by_role, at, subscription_id, key}) | partial index `scheduled_pass_start` (`start_date` where status = scheduled) for the promotion sweep |
| `pass_claims` | one live pass per identity (`vehicle:`, `type:`, `plan:`, `society-plate:` keys), inserted **before** the pass | all keys or none; stale claims taken over |
| `custom_plans` | manager-built multi-car cart (per car: per-service counts; frozen price; link or cash) | status draft → awaiting_payment → activating → active / needs_review / cancelled / **refunded** (every car refunded); `revision` guard (paying an old revision parks); PLANS-2: `renewal_of` (the cart it renews), `renewal_cart_id` (old cart → its one open renewal), per car `renews_subscription_id` and `refund` (+ car status `refunded`); indexes (center, created_at), (customer, created_at), `car_refund_at` (`cars.refund.at`, sparse — plan refunds per KPI window) built by `ensure_custom_plan_indexes`; hidden template plan `_id 0000000000000000000c0571` |
| `societies`, `society_enrollments`, `society_attendance`, `society_payments`, `society_schedule_rules`, `society_visits`, `society_schedule_requests`, `society_settings` (`rate_card`, `schedule`), `society_generation_locks`, `society_leads` | society plans — see [SOCIETY_PLANS.md](SOCIETY_PLANS.md) | one open request per resident; one attendance row per society per day; idempotent visit materialisation (`uniq_occurrence_key`) |

**Pass consumption.** A covered wash is reserved at booking create
(`plan_consumption` → `commit_consumption`, a guarded decrement) and given
back on cancel (`restore_consumption`) — under the 1-hour rule from
2026-10-07 (cancel within 1 h of the slot uses the wash up). Add-ons on a
covered visit are always paid.

### 6.6 Messaging, CRM and realtime

| Collection | Purpose | Notes |
|---|---|---|
| `notifications` | in-app notifications (bell) | TTL 90 d from `created_at`, and **24 h from `read_at`** (set wherever one is marked read — open, Mark All Read, manager auto-clear; rows read before the field existed are back-filled at boot) |
| `whatsapp_queue` | durable send queue | statuses sending (120 s lease) / sent / pending (retry at `next_at`, 60 s → 30 min) / failed / dead (7 attempts or 3 h); 10-min de-dup key; TTL 30 d |
| `whatsapp_outbox` | log of every send (provider `log` writes only here) | `wamid`, template, status from Meta's status webhook; TTL 365 d |
| `whatsapp_inbox` | inbound messages | TTL 365 d |
| `whatsapp_conversations` | one per WhatsApp user: bot state, CRM inbox, `bot_paused`, unread, opt-out | unique `wa_id` |
| `whatsapp_message_dedup` | inbound `wamid` de-dup (a re-delivered "Confirm" can't book twice) | TTL 14 d |
| `whatsapp_templates` | synced from Meta (status, category, language) + local definitions | unique `name` |
| `wa_campaigns` / `wa_campaign_recipients` / `wa_campaign_state` | festival broadcast campaigns, one row per person (status queued/sending/sent/failed/skipped + delivery rank), single-running-campaign claim | unique `(campaign_id, user_id)`; recipients TTL 400 d |
| `sms_outbox` | SMS log | TTL 365 d |
| `ws_events` | websocket relay bus | TTL 300 s |
| `locks` | worker lease `reminder_loop` (+ paced-sweep stamps), template-sync lock | |

### 6.7 Operations

`complaints` (center/booking/society), `reviews` (one live review per
booking), `inventory` (per center, quantities > 0), `attendance` (one per
captain per day, with location), `leave_requests`, `purchase_confirmations`
(tokenised confirmation pages, TTL).


---

## 7. Core flows

### 7.1 Booking: quote → create → pay → assign → wash → collect → complete

1. **Quote.** `POST /bookings/quote` → `BookingService.quote_visit` — the one
   bill used by the website, the app and the WhatsApp bot (services per car
   type, first-wash price, coupon, travel charge for distance via Google
   Routes `travel_charge_km`, pass coverage, wallet / previous balance).
   Anonymous callers get a neutral quote (no first-time or pass lookup).
2. **Hold a slot** (optional, website): `hold_slot` reserves a seat for 5
   minutes in `slot_holds` (≤ 5 holds per IP /64, one per holder, at most half
   a slot) so it can't be sold while the customer types the OTP.
3. **Create.** `POST /bookings/quick` (website/app; anonymous → OTP first,
   checked by `precheck_quick_booking` before the code is spent), the
   logged-in app (`POST /bookings`, `/bookings/group`), staff on a customer's
   behalf (`/bookings/manager-create`, `/bookings/manager-quick`; a manager
   can also log a finished job, `/bookings/manager-log-completed`), or the bot. One car →
   `create_booking`; several cars → `create_booking_group` (one seat, one
   trip, travel paid once, all-or-nothing). Inside one Mongo transaction:
   serialise the customer, refuse overlaps, reserve slot + day capacity with
   guarded counters (unknown slot = fail closed), stamp `holds_seat` /
   `seat_key`, apply the customer wallet (`MoneyService.apply_wallet_at_create`:
   positive balance spent, negative balance carried on the first paying car
   as "Previous Balance Due"). After commit: pass wash committed (`commit_consumption`; losing the
   race rolls the booking back), history, notifications, websocket pings —
   side effects never fail the booking. A price higher than the customer saw
   returns 409 `PRICE_CHANGED`.
4. **Status at birth.** `awaiting_payment` when the customer chose online (or
   a `prepaid_only` service) — the seat is held for
   `payment_window_minutes` (30); otherwise `pending` (confirmed; cash / QR at
   the door). Staff and bot bookings are confirmed at once.
5. **Pay online.** `POST /payments/create-order` (purposes: booking,
   booking group, subscription, society, custom plan) → Razorpay modal →
   `POST /payments/verify` (signature + fetch + capture-if-authorised) →
   `_apply_order_paid` (settle once) → booking money updated →
   `confirm_awaiting_payment_booking` (→ `pending`) → receipt template.
   Missed verify? The webhook or `sync_pending_orders` settles it through the
   same claim. Never paid? The expiry sweep re-asks Razorpay, then cancels
   only if still unpaid and releases the seat. The customer can switch to
   cash. WhatsApp bookings pay by **payment link** (`/payments/link-callback`
   page, webhook `payment_link.paid`, `sync_pending_links`).
6. **Assign.** Manager: `assign_captain` / `assign_captain_to_group` (one
   captain per visit; captain re-read inside the transaction: right center,
   active, wallet ≥ minimum, no overlapping job incl. travel buffer)
   or `self_assign`; managers get a WhatsApp for each new booking (their only
   WhatsApp), everything else in-app.
7. **Captain steps** (captain app, all geo-stamped):
   `start_heading` (`captain_on_the_way`, inside the start window; late starts
   flagged) → `verify_vehicle` with the customer's **4-digit service code**
   (5 wrong codes lock it + alert; manager unlocks) → `capture_before_photo`
   (`service_started`) → `capture_after_photo_and_complete` (`completed`).
   Photos must be this captain's own fresh upload (≤ 6 h), each used once;
   From 2026-10-28 the location check **refuses** (not just flags) arrived /
   start / complete outside the geofence, on a stale, weak or replayed fix, or
   a faked-looking trail; a manager approves exceptions — see §7.10.
   Too-fast jobs (< 5 min) are still flagged, < 2 min refused.
8. **Collect.** If money is due the captain collects **cash**
   (`/payments/collect/cash`, quotes the expected amount — 409
   `AMOUNT_DUE_CHANGED` if it moved; `expected_amount` stays optional so an
   old cached app works through a deploy, but a call without it logs a
   warning) or shows a Razorpay **QR link**
   (`/payments/collect/link`, polled via `/collect/status`). From 2026-10-07
   the app asks "Collect Cash or Online?" for exactly `amount_due` and the
   customer can pay what's due online any time; if both land, the extra
   becomes customer wallet credit. Completion no longer marks cash paid.
   Captain app (`components/captain/CollectPayment.tsx`, calls in
   `api/captainOnsite.ts`): "Collect ₹X" → Cash ("I Collected ₹X Cash",
   quoting X) or Online (QR); `/collect/status` is polled (4 s with the QR,
   15 s otherwise) so a customer paying from their phone clears the screen;
   the job card shows Total / Paid / Wallet Credit Used / Due
   (`components/captain/JobMoney.tsx`).
9. **Complete + captain wallet.** Completion settles the captain wallet once:
   cash kept by the captain → the platform's share is debited; paid online /
   by plan → the captain's earning is credited. From 2026-10-07 this is
   delta-based (`MoneyService.settle_captain_wallet`). Then the customer can
   review; a Google-review WhatsApp follows ~2 h later (once the template is approved
   and `google_review_url` is set).

Sweeps watch every step (section 4.4): unassigned, late to start, not
reached, stuck on the way, idle after arrival, left site, overrun.

### 7.2 Cancel, reschedule, edit, add-ons, recycle bin

- **Cancel** (`cancel_booking` / `cancel_booking_group`, one transaction):
  customers may cancel until the captain heads out; staff any time (charge
  only "at the customer's request", reducible). Tier from
  `late_cancellation_quote`: > 4 h before the slot free · 1–4 h ₹50 · < 1 h
  or after the start ₹80 · captain already left ₹100 (staff only) — amounts in
  the booking policy. Business/expiry/society cancels are never charged.
  Money (2026-10-07): paid − charge is credited to the customer wallet, an
  unpaid late cancel debits the charge (balance may go negative); the charge
  record stays in `customer_charges`. Plan cars: wash returned if cancelled
  ≥ 1 h before, used up inside 1 h (`consumption_forfeited`; staff may
  return it with `return_plan_wash`). The seat is released exactly once.
  Customer cancel serialises against `start_heading` by writing every car of
  the visit in its transaction.
- **Reschedule** (`reschedule_booking`): the whole visit and its seat move in
  one transaction; an assigned captain is released and told.
- **Customer edit** — date/slot, address (same center only), services,
  car, notes; > 1 h before the slot; re-priced; difference credited or due;
  manager flagged in-app (`customer_edited_at` / `customer_edited_fields`);
  history + audit (`PATCH /bookings/{id}`, `PATCH /bookings/group/{gid}`);
  unchanged cars keep their booked price; first-wash eligibility kept as at
  create; seat moves via `_seat_move_begin` / `_seat_move_finish`.
  `dry_run: true` runs the real edit transaction and aborts it, returning
  the exact new total / amount due / wallet credit / `travel_charge` (the
  visit's distance charge after the edit, also per car in `cars[]`) — the
  customer app's "before saving" preview.
- **On-site add-ons** — captain (after arrival) or manager adds services
  (`POST /bookings/{id}/add-services`); recorded in `added_services[]` +
  `added_services_total`; captain earning unchanged; the new total is due
  via `MoneyService.on_price_change`. **Paid or not (manager/admin):** the request's
  `payment` (`cash` / `online` / `unpaid`) says whether the added amount was paid then —
  paid is applied in the same transaction (`apply_payment`, only the added amount), so
  a done job doesn't flip to Part Paid; left out, a completed, fully cash-paid, non-plan
  job takes it as cash, everything else becomes due. The dialog asks (Paid In Cash / Paid
  Online / Not Paid Yet); a captain's add is always due (he collects at the door).
  **Offered services only** (QA
  2026-10-07): on-site adds and edits take only what the booking page
  offers that vehicle type — services listed for the type; the add-a-bike
  line (Extra Bike Wash) only on a BIKE booking, where it is the bike
  counter (smallest variant + Extra Bike Wash × the rest, like the booking
  page's 3+ bikes), never as a pick on a car; an edit may keep what the car already carries
  (`BookingService._ensure_offered_for_type`). Every add-on picker in the
  app (booking page, Book A Plan Wash, Edit Booking, captain and manager
  Add Service) uses the one filter `offeredAddons` in `lib/serviceMix.ts`. Captain app: "Add Service" sheet
  (`components/captain/AddServicesSheet.tsx`) — services for the car's type
  at that type's price, a "New Total ₹X" confirm, added lines shown on the
  job ("By You"). Concurrent identical adds (a double tap / retry) are
  refused, not added twice: the transaction re-checks the car's service
  mix fingerprint it validated against. The response carries the enriched booking and
  `next_job_conflict` — if the longer job runs into the captain's next
  assigned job, managers get an in-app warning (never blocked).
- **Manager discount / reschedule / admin edit (2026-10-29).** In the booking
  drawer a manager (own center) or admin sees **Give Discount** (before/after
  preview, confirm showing total and amount due, one idempotency key per dialog)
  and **Reschedule** (the existing `POST /bookings/{id}/reschedule` — the same
  slot capacity, holiday, working-hours, booking-window and pass-last-day rules,
  money unchanged, captain released and told, customer told; a still-unpaid
  booking keeps `awaiting_payment`; at most 8 moves per booking per hour); an
  admin also sees **Edit Booking (Admin)** with Customer & Location, Services &
  Prices, Schedule & Captain, Money and Status groups (under **Admin Corrections** in
  the booking drawer; no discount, cancel or captain-money controls since 2026-12-14) and a live money-impact
  preview. See §6.4 for the money rules. A customer's own edit keeps a manager's
  discount (re-priced down only as far as the new price can bear it).
- **Recycle bin** (admin): soft delete returns seat, pass wash and coupon
  use; restore re-takes them or is refused; hard delete is refused when
  captain-wallet money references the booking; auto-purge after 30 days.

### 7.3 Plans and passes

- **Buy (customer):** online only. `create-order` purpose `subscription`
  (`validate_purchase` first; vehicle type frozen on the order) → settle →
  `_create_subscription` behind `pass_claims` (one live pass per car / car
  type). **Auto-pay:** a Razorpay subscription (mandate); renewals arrive via
  `sync_autopay_renewals` (quota refilled for the new cycle);
  turning auto-pay off ends it at the cycle end.
- **Sell (manager):** preview → offer as a payment link, cash, or auto-pay
  mandate; voidable; credited to the manager's center. Admin can grant.
- **Redeem:** a booking for a covered service and car type is ₹0 for the
  covered services; add-ons are paid. Washes are usable only inside the
  pass's 30-day period. Auto-apply on a type-only line (website, bot,
  manager-quick): standard passes, including car-bound ones — the line then
  becomes that pass's car (`vehicle_id` stamped); choice order: no-car
  passes, most washes left, earliest end, oldest. Society and custom passes
  are explicit only (line carries `vehicle_id` + `subscription_id`; the
  customer app's "Book A Plan Wash" sheet). A line naming a car only takes
  that car's pass.
- **Extend:** manager of the pass's center or admin, in the
  last 3 days or after the end while washes remain, ≤ 10 days per period,
  audited. Applies to every pass kind (`POST /subscriptions/{id}/extend`,
  `UserSubscriptionService.extend_pass`); reviving an ended pass re-checks
  the car has no other live pass. Success message (both extend routes,
  `extension_message`): "Extended by 4 days — Last Booking Day: 19 Oct
  2026" — the human form of `last_bookable_day`, the same day every pass
  screen shows; "already has an active plan" refusals show that day too
  (`usable_until_label` / `last_booking_day_text`, extension included).
- **Custom multi-car plan** (manager cart: per car, per-service counts;
  catalogue price minus ≤ 50 % discount; link or cash; one car-bound pass per
  car with per-service quotas `total_by_service` / `remaining_by_service`)
  (`custom_plan_service.py`, `/subscriptions/custom-plans`; activation from
  `payment_service` → `CustomPlanService.activate_from_payment`, idempotent).
  Preview and create share `_customer_for`: the customer by id or by phone
  + name (preview never creates the account or saves a car); a saved
  `vehicle_id` only for a customer known to the actor's center; a car on a
  live pass (named by id or by plate) is refused by both with the same
  words.
- **Renew a custom plan (PLANS-2):** staff renew a paid cart → a NEW cart
  (`renewal_of`) with the old cars and per-service counts by default (or an
  edited list), priced at **today's** catalogue, paid by link or cash like
  any cart. On activation, a car whose old pass is still live gets a
  `scheduled` pass starting 00:00 IST the day after the old pass's Last
  Booking Day (`next_period_start`), for 30 days; the car's one-live-pass
  claim moves to the new pass at once (the car stays held through both
  periods); the old pass keeps its washes until its end and is stamped
  `renewed_by_custom_plan_id` / `renewed_by_subscription_id`, so it can no
  longer be extended. A car without a live old pass (or added in the
  renewal) starts today. A scheduled pass is promoted to `active` by the
  ended-pass sweep (`promote_scheduled_passes`) or lazily on first use —
  both guarded and idempotent; views read it as active from its start.
  Subscription overviews (manager + admin) show passes waiting for their
  start as their own group: KPI `scheduled`, filter `status=scheduled`, row
  status `scheduled` (never inside `active`). **Renewal preview:**
  `POST /custom-plans/preview` with `renewal_of` (the paid cart being
  renewed, or a draft renewal being revised; the actor must reach that
  cart) prices for the cart's customer and applies exactly renew / revise's
  live-pass rule (`_refuse_cars_on_live_pass`: a car's own renewed pass lets
  it through, any other live pass refuses it) — so preview = renew price.
  Admin can renew and refund from `/admin/custom-plans` too (same builder
  and dialog as managers).
- **Refund one car (PLANS-2, `refund_car`):** unused washes × the per-wash
  price the car paid after the cart discount (a skipped car: its whole
  share); staff may refund less. ONE transaction: the pass cancelled with
  its washes zeroed and its claim released (a scheduled renewal hands the
  car back to the pass it renewed), the car marked `refunded`, the wallet
  credited (kind `refund`, key `cp-refund:{cart}:{vehicle}` — a double tap
  credits once). Refused while the pass has live bookings.
- **Customer app (custom plans, `CustomPlanCard` + `arrangeCustomPlans`):**
  an upcoming renewal (unpaid, or paid with every pass `scheduled`) sits
  inside the plan it renews — unpaid: "Renew Your Plan — New Period Starts
  …" + the cart's `pay_label` (https link only); paid: "Next Period Starts …"
  with per-service counts. A scheduled pass shows "Starts …" and is never
  bookable; a refunded car shows "Refunded ₹X To Your Wallet"; a fully
  refunded cart is Past. Customers never renew themselves: within 3 days
  of the plan's last booking day, with no renewal, the card offers "Ask Us
  To Renew" (WhatsApp, prefilled).
- **Overlapping plans (PLANS-AUDIT 2026-10-28).** One car carries ONE live
  car-bound pass (standard, custom or society — the `vehicle:` claim). A
  type pass (`type:`, no car) and a car-bound pass never pay for the same
  service twice: a car-bound pass / custom cart whose service a live type
  pass of the car's type already covers is refused **unless another car of
  that type is free for the type pass to serve** (`refuse_overlapping_type_pass`,
  also checked at custom-plan activation). A different service never
  overlaps. Buying a type pass is never refused for a car pass (SOC-4).
- **Plan picker data.** Every pass view (`/subscriptions/my`,
  `/subscriptions/customer/{id}`, extend) carries `covers[]` (service, total,
  remaining), `usable`, `unusable_reason` ("All washes used", "Ended — Last
  Booking Day was …", "Starts …", "Its car was removed", "Its car type
  changed", "Renewing on auto-pay"), `explicit_only` (society / custom) and
  `auto_applies` (`pass_usability`). `/bookings/quote` lines carry
  `subscription_ids` (which pass paid). The type-only paths still auto-apply
  standard passes only (`_usable_passes`, now counting `extended_until` — an
  extended pass was silently dropped before); `QuickBookFlow` lists every
  usable pass per car (`Plan For This Wash`, plate, covers, Last Booking Day)
  and sends the chosen one as `vehicle_id` + `subscription_id`; Log A Done
  Job stays explicit (default "No Plan"), with unusable plans listed under
  "Other Plans — Not For This Wash".
- **Last Booking Day:** every pass screen and message names the last day a
  booking can use the pass as "Last Booking Day: 18 Oct 2026"
  (`last_booking_day_text`; extension included). Pass dates have no
  leading zero ("6 Nov 2026"): one helper, `app.utils.timezone.day_label`,
  makes `last_booking_day_label`, `starts_on_label`,
  `renewal_starts_on_label`, the society `last_booking_day_label`, the
  extension / "continues on" / "starts on" messages and custom-plan
  notices (older booking / payment messages keep their own format).
- **Expiry:** notices 2 days before and at the end (daytime only), then
  flipped to `expired`. A pass whose renewal is already paid (custom-plan
  renewal, `renewal_lined_up`) is told "Your plan continues on 18 Oct 2026 —
  next period already paid" instead of "renew to keep going" / "Renew any
  time" (generic utility template, never the renew templates); a renewal
  refunded since no longer counts.
- **Plan revenue — gross, refunds, net:** plan revenue (`plan_revenue`,
  `combined_revenue`, a plan-purchase row's `amount`, the manager
  dashboard's plan `revenue`) stays GROSS — paid plan `payment_orders` in
  the window. Custom-plan car refunds made in the window
  (`custom_plan_refunds`, dated by `cars[].refund.at`) are shown beside it:
  admin + manager KPI overviews and the explorer (totals, previous, each
  series bucket) carry `plan_refunds` and `plan_revenue_net`; the manager
  dashboard's plan sales `refunds` / `revenue_net` (also on the custom
  plan's row); plan-purchase rows `refunded_amount` / `net_amount` (every
  refund on that cart); `UserSubscriptionService.center_plan_refunds` sits
  beside `center_plan_revenue`. Under an explorer service / car-type slice
  custom carts (no type on the order) are out of both gross and refunds.

**Itemised bill + queue cards (2026-11-03).** Every booking response carries `bill` (`BookingService._bill_view`, hidden from captains): service lines at the price charged (first-wash price with the regular price struck, add-ons flagged), the coupon / plan / manager discount (the manager's share is taken out of `discount_amount`, never counted twice), on-site extras, distance charge, previous balance / cancellation charge, the tip, and a single `adjustment`/`other` row so the rows always sum to `total_amount` (tests: `test_booking_bill_view.py`). One shared renderer, `components/shared/PriceBreakup.tsx`, is used by the booking drawer (admin + manager) and the customer booking page (old rows remain only as a fallback when `bill` is absent). Admin Bookings centre cards show "Pending Today" (`pending_today` on `/analytics/service-centers`: pending/rescheduled bookings scheduled today IST) instead of Delayed. Manager queue cards (`BookingCardHead`): customer name + phone, date/time (bold), booking number, then car type + service highlighted.

**Use My Plan correctness and plan add-ons (2026-10-29).** "Use My Plan" is offered and accepted only for the exact car type (cars and bikes never cross) and the plan's own wash; an explicit pass bought for a bigger type may still wash a smaller one (tier rule). A retyped car's old pass is refused, a guest booking never uses a plan and is quoted the normal price, and every refusal names what the plan covers (`plan_fit_note` / `pass_fits_line` is the one rule for the quote note and the bot). The plan covers only its wash: add-ons are always paid extra. `/bookings/quote` lines carry `plan_covers`, `plan_extras`, `plan_extras_total`, `plan_note`; the top level carries `plan_covered_total` and `plan_extras_total`; bookings carry `plan_split` (covered amount and services, extras booked, extras added on site). Website: Use My Plan / Pay For This Wash, Add Extras chips update the server quote, only the add-on amount is charged (online-only on the website, as before). WhatsApp: after Use My Plan the bot asks "Want To Add Extras?" (states `q_extras_ask`, `q_extras`, `ext:` ids; live-catalogue add-ons for the car type), then day, address, summary ("Covered by plan" + "Add-ons (paid)"), Pay Online Now / Cash After Wash. Captain/manager "Add Service" on a plan booking prices from the catalogue, messages the customer in-app and on WhatsApp ("Add-On Added To Your Booking", generic update template), the amount is due by cash or QR, captain earning is unchanged. KPI: "Subscription-Covered" is the plan waiver (`discount_amount`, else `subtotal`); paid add-ons on plan bookings are `revenue_quality.plan_addon_revenue` ("Plan Add-Ons (Paid)"), counted in total revenue. Customer approval of an on-site add-on is inform-only.

### 7.4 Societies

Lead (landing form / staff) → manager registers the society (its center is
resolved from the pin) → shareable form link `/society/{token}` → resident
enrols cars (phone OTP) → pays online (`create-order` purpose `society`) or
manager marks cash → one pass per car (daily bucket wash + premium-wash
quota). Captain checklist: arrive (GPS) and tick washed cars daily; missed
attendance alerts the manager. Premium washes are normal bookings (a day
ahead) or materialised by the schedule planner sweep. Renew per enrollment,
extend ≤ 10 days. Full design: [SOCIETY_PLANS.md](SOCIETY_PLANS.md).

### 7.5 WhatsApp: bot, CRM and notifications

- **Inbound:** Meta → `POST /api/v1/whatsapp/webhook` (signature
  `X-Hub-Signature-256` with `WHATSAPP_APP_SECRET`; always 200). Delivery
  statuses update the outbox (and opt-outs); duplicates are dropped
  (`whatsapp_message_dedup`); every message lands in the CRM inbox first.
  Unless the conversation is paused (an agent took over, or a 12 h hand-off),
  the **bot** walks car type → service → address/location → time → hold →
  confirm → `create_quick_booking(source="whatsapp")` → cash or payment link.
  Staff numbers are routed to the CRM only. Alignment rules (2026-10-28): the
  sender's number is the identity (a chat linked to an account with another
  phone is dropped); holiday days are never offered and answered with
  `holiday_service.friendly_message` + the next open days; after the service
  pick, `q_plan` offers the customer's own usable plans (`pass_usability`,
  Last Booking Day, society/custom/extended) as "Use My Plan" / chooser /
  "Pay Normal Price" and names the pick on the quote line; the cancel prompt
  shows `cancellation_charge_preview`. No OTP step, no plan sales in the bot.
- **CRM inbox** (admin, `/whatsapp/crm`): conversations, replies, media,
  pause/resume bot, templates (submit to Meta, sync status), delivery health
  (`GET /whatsapp/crm/delivery-health`, cached 15 s per instance, `?fresh=1`
  recomputes — the card's Refresh; cards: Sent, Sending, Retrying =
  `pending`, Failed = `failed`, Undelivered, Dead, Refused).
- **Festival / broadcast campaigns** (admin only, Admin → WhatsApp →
  Campaigns; `routes/v1/whatsapp_campaign_routes.py`,
  `services/whatsapp_campaign_service.py`, template in
  `whatsapp_campaign_template.py`): one JPG/PNG (≤ 5 MB, public image storage)
  + one message through the MARKETING template `blussit_festival_greeting`
  (en; IMAGE header, BODY `Greetings from Blussit!\n\n{{1}}\n\nWarm wishes,
  Team Blussit`, footer "Reply STOP to opt out", no buttons — a free-text STOP
  is the opt-out). The message is sanitised to one line (whitespace runs → one
  space, control chars dropped, ≤ 600 chars, emoji kept). Template JSON:
  `python -m app.scripts.print_festival_template [--header-handle H]` (no
  network). **Submitting it (2026-12-08):** Campaigns opens with a *Message
  Template* card (Not Submitted / Pending / Approved / Rejected + Meta's
  reason) with **Submit Template To Meta** and **Check Status**
  (`POST /whatsapp/campaigns/template/submit`, `GET /whatsapp/campaigns/template`
  — admin only; the GET asks Meta for the review result at most every ~20 s).
  Meta needs a sample-image handle for an IMAGE header; with
  `WHATSAPP_FESTIVAL_HEADER_HANDLE` empty the server mints one itself through
  Meta's Resumable Upload API (`MetaCloudWhatsAppProvider.mint_header_handle`:
  app id from `GET /debug_token` or the optional `WHATSAPP_APP_ID`, a generated
  800x418 PNG, `POST /{app}/uploads` then `POST /{upload id}` with `OAuth`
  token + `file_offset: 0`) and then creates the template. A live version
  (approved / pending) is never resubmitted; a rejected one is resubmitted as
  `<name>_v2`, `_v3` ... and `template_state` / every send follow the newest
  APPROVED version (a draft made earlier is sent with it). Providers gained
  `send_header_image_template_outcome` and `SendOutcome` now carries
  `wamid`/`error_code`/`error`.
  *Audience* = customers who are `active`, not deleted, have a valid
  10-digit mobile, `marketing_opt_out != true` and are not a staff or the
  business number — re-checked when each message is sent. The only consent
  tracked is that opt-out flag (no explicit opt-in exists). Selection =
  `{mode all|none|ids, filter, excluded_ids, included_ids}` resolved on the
  server, so "Select All" of 100 000 is a filter plus exclusions; filters:
  search, home center, city, last-booking range / never booked, active plan,
  bookings count. *Send* (`POST /whatsapp/campaigns/{id}/send`, typed
  `confirm_count`) validates caps/template/one-running-campaign (atomic claim
  on `wa_campaign_state`), freezes the selection and returns; the WORKER
  (`_campaign_loop` → `run_pass`) writes `wa_campaign_recipients` in batches
  of 1 000 (unique `(campaign_id, user_id)`, resumable `_id` cursor), claims
  20 at a time with a 120 s lease and sends through a token bucket
  (`WHATSAPP_CAMPAIGN_RATE_PER_SECOND`, default 40; one drainer per campaign
  via a 45 s lease). A row left `sending` by a dead worker is first matched
  against its outbox row so Meta never gets it twice. Person-level Meta errors
  (131026, 131050, 131049…) fail that recipient; template/account errors
  (132015/132016/131048/auth…) or the template leaving APPROVED stop the
  campaign (status `stopped`, rest skipped); 429/5xx retry with backoff (3
  tries). Caps: `WHATSAPP_CAMPAIGN_MAX_RECIPIENTS` (10 000) per campaign and
  `WHATSAPP_CAMPAIGN_DAILY_CAP` (10 000) per rolling 24 h (the worker waits).
  Meta's status webhook → `apply_status` (delivered/read/failed per wamid).
  Cancel skips unsent rows. "Send Test To My Number" (admin's own phone, ≤ 10 /
  h). Cost estimate = count × `WHATSAPP_MARKETING_COST_PAISE` (78; editable via
  `PUT /whatsapp/campaigns/limits`, stored in `settings`). Audit actions
  CREATE/UPDATE/DELETE/TEST/SEND/CANCEL_CAMPAIGN, UPDATE_CAMPAIGN_SETTINGS.
  Collections: `wa_campaigns`, `wa_campaign_recipients` (TTL 400 d),
  `wa_campaign_state`. Tests `test_whatsapp_campaigns.py`.
  **Templates the admin writes, picked per campaign (2026-12-08, round 2):** the
  fixed `Greetings from Blussit! … Warm wishes` wrapper is no longer the way in.
  Campaigns → *Message Templates* → **New Template**: the admin types the WHOLE
  body (≤ 1024, nothing added around it), an optional footer (pre-filled
  "Reply STOP to opt out", clearable) and optionally `{{1}}…{{5}}` blanks (a
  sample per blank is required — Meta reads them). `validate_template_text`
  mirrors Meta's rules (blanks numbered in order, never first/last, no
  malformed braces). `POST /whatsapp/campaigns/templates` submits it
  (MARKETING, en, IMAGE header with a minted/sample handle) as
  `blussit_cmp_<slug>_<4 hex>` and stores a `whatsapp_templates` row
  (`kind: campaign`, `title`, `footer`, `examples`, `header_format: IMAGE`);
  log mode saves it APPROVED. `GET /whatsapp/campaigns/templates?refresh=1`
  syncs Meta's review result first; `POST …/templates/{name}/hide` removes a
  rejected/old one from the list. The template sync now records `header_format`
  and `footer`, and `agent_sendable_templates` excludes any picture-header
  template (an inbox send can't add the image). A campaign stores
  `template_name/_language/_title/_body/_footer` + `params` (values for the
  blanks; `[]` for a fully written template) — `POST /whatsapp/campaigns` takes
  `template_name` + `params`; without a template the old festival one is used
  with `message` (older campaigns keep working through `_params_of`).
  `template_state(db, name)` checks the CHOSEN template (the old festival name
  still follows its newest approved version). **Drafts:** the list opens a draft
  back in the wizard (prefilled; saving `PUT`s the same draft) and a trash button
  `DELETE`s it. **Retries for held-back people:** recipients that failed with
  `not_delivered_by_meta` (131049) or `experiment_holdout` (130472) — numbers
  that ARE on WhatsApp — are retried at most `MAX_RETRY_ROUNDS` = 2 times,
  `RETRY_GAP` 24 h after their failure (Meta advises waiting a day), never
  `not_on_whatsapp` / invalid / opted-out. `retry_failed` (button *Retry Now*,
  `POST /whatsapp/campaigns/{id}/retry`) and the worker's `auto_retry_sweep`
  (every 10 min, 10:00–19:00 IST only, campaigns finished in the last 6 days,
  one at a time, only while nothing else runs) flip due rows back to `queued`
  (`retry_round` +1, `last_reason`/`last_error` kept, old wamid cleared) and the
  campaign `done → sending`; `progress.retry` reports waiting / due / next_at /
  given_up. The crash-recovery outbox lookup ignores sends from before the
  retry (`retry_at`). Tests `test_whatsapp_campaign_templates_retry.py`.
- **Outbound — `NotificationService.notify(user, title, body, type, ref,
  wa_event=…, wa_params=…)`:** always writes the in-app notification; then
  WhatsApp unless the user opted out of marketing (marketing templates),
  is a manager (only new-booking alerts, with a per-manager switch `whatsapp_new_booking_alerts`), or is muted. The send is enqueued in
  `whatsapp_queue` (de-duplicated) and attempted at once (request paths wait
  ≤ 1 s); failures are retried by the worker. Each event has its own approved
  template (`event_template_if_ready`), falling back to the generic update
  template; outside a customer's 24 h window free text is never sent.
  The staff **universal message** (`POST /notifications/universal-message`)
  is capped at `UNIVERSAL_MESSAGE_DAILY_CAP` (5) per customer per rolling
  24 h across all staff (429 `RATE_LIMITED`), counted from `whatsapp_queue`.
  New templates this round (review request, universal message, book now,
  payment failed, wallet credited/debited, booking cancelled v5, booking
  edited, plan expiring v2, manager new booking v2) are defined in code;
  they work once the founder submits them (Admin → WhatsApp → Templates)
  and Meta approves them — until then the generic update template is used
  (template-only events like review request and book now are skipped).
- **SMS:** OTP fallback only (MSG91).
- **Intent layer (`services/whatsapp_intent.py`):** deterministic (no AI call), English/Hindi/Hinglish. Runs after greeting/unsupported handling and before the state-machine fallback (not at the coupon-code step). Info intents (price, offer, plan_buy, plan_status, timing, address, help, thanks) are answered anywhere, then the current step is re-offered with the draft untouched; action intents (book, cancel, reschedule, status) open the bookings (mid-draft with a seat held, a hint is sent instead); `human` hands off immediately.
- **Price lookup (2026-10-30):** "price" / "offers" no longer dumps the catalogue. The bot asks the vehicle type (list, `pt:<type>[:o]`), then the service (list, `ps:<type>:<service|addons>[:o]`, each row already showing its price), then sends that price card with Book Now / Other Service / Other Vehicle (`pbook:<type>:<service>`). A type named in the text ("sedan price") skips the first question. Every id carries its own context, so the taps are **stateless** (handled before the account lookup in `handle_webhook`): they work mid-booking (never change state or the draft; Book Now mid-booking says "already booking"), at the menu, and for a number with no account yet (Book Now then asks the name). Prices still come from `BookingService.price_view` (equal to what a booking charges, first-wash price when it applies). Mid-booking, a typed price question gets one line ("The price is shown with each option below") and the same step again; a named type there still gets that one vehicle's short list (`_send_prices`).
- **Name capture for a number with no account (2026-10-30):** a question (price, plan, timing, help, area) from such a number is just answered — no name is asked and no `collect_name` state is opened, so the next free-text line is never mistaken for a name. The name is asked when they start booking (Book Now under a price, "hi"/menu, any other message), or again after an answer if they were already asked. While waiting for it, only something that looks like a name is saved (`_looks_like_name`: 1–4 words of letters in any script plus `.` `-` `'`; no digits, links, emoji or symbols — "Inter cleaning bhi krwana h" is refused); anything else gets the same "Please reply with your name" reply as before. The distance charge is never mentioned in a price answer — the booking summary shows it with the location ("Distance charge (12.8 km · first 5 km free): ₹19").
- **Plans are never sold in chat:** a plan/subscription/pass/renew message replies with `SITE_URL` + `/app/subscriptions` (login first, then plans). "Use My Plan" is offered only for a usable plan on that car and service (society and custom passes included), beside "Pay Normal Price".
- **Replies:** typed answers work at buttons/lists (yes/no, car type, service name, coupon, cancel/reschedule, booking number); reactions are ignored; media pings admins and re-offers the step; expired/timed-out drafts are explained; a bare "cancel" opens the booking to cancel; dates read "Fri 30 Oct", slots 12-hour; button/list labels Title Case within Meta limits; Cloud interactive bodies clipped at 1024.

### 7.6 Customer wallet

- One balance per customer (`customer_wallets`), may go negative; every
  change is an immutable `customer_wallet_ledger` row with a unique key, so a
  retried post is a no-op.
- **Credits:** prepaid cancel (paid − charge), price drop on a prepaid edit,
  overpayment / duplicate / late payments, a reduced or waived cancellation
  charge, admin adjust.
- **Debits:** unpaid late-cancel charge, credit spent at booking create,
  a manager payback (below), a Razorpay refund taken from wallet credit,
  admin adjust.
- **At create:** a positive balance is spent on the visit (`wallet_applied`);
  a negative balance rides on the first paying car (`wallet_due_carried`,
  reserved as `carried_due`) and clears when that car is paid. Reducing a
  charge whose debt is carried lowers that booking's total instead.
- **Payback (founder 2026-10-07, MONEY-2).** A manager never adds money to
  a wallet at will. He only pays money BACK for one booking of that customer
  that was cancelled, delayed or had an issue, from the center's side (cash /
  UPI / bank), and records it: `POST /customers/{id}/wallet/payout` with
  `booking_id` (his center's; admin any), `reason` (cancelled / delayed /
  complaint / service_issue / other + note ≥ 10), `method`, `reference`
  (unless cash), `amount`, `note`, optional `idempotency_key`.
  Eligibility (`CustomerWalletService.payback_signals`): status cancelled;
  delayed = `delay_minutes` > 0, a late-start penalty, or a late/overrun
  issue flag; any `issue_flag` / `resolved_issue_flag`; a complaint on the
  booking. Else 400 `PAYBACK_NOT_ALLOWED`. Wallet credit is debited first
  (kind `payout`, booking linked, "Paid By Manager <name>"); the rest is a
  goodwill payback on the booking only (no wallet movement), never on a
  cancelled booking (its money already went back to the wallet →
  `WALLET_BALANCE_TOO_LOW`). Per booking, `paid_back_total` ≤
  `booking_money.paid_by_customer` (`PAYBACK_TOO_MUCH`). One transaction
  (payback row, ledger row, booking `$push manager_paybacks` — each row with
  its `reason_label`, filled on read for older rows); idempotent on
  (booking, method, reference) / (booking, idempotency_key) / cash
  (booking, amount, minute). Audited `CUSTOMER_PAYBACK`.
- **The only free movement** is the admin's audited
  `POST /customers/{id}/wallet/adjust`. Manager paths that can still credit
  a wallet are each tied to real money or a charge: cancelling / deleting a
  paid booking (what was paid comes back), reducing or waiving a
  cancellation charge, and payments beyond what is due (overpayment).
- **Who sees what.** A booking's `manager_paybacks[]` / `paid_back_total`
  are in the customer's own booking views (their money) and staff views,
  never in a captain's (`_CAPTAIN_HIDDEN_FIELDS`: job list, booking and
  visit reads, every captain action answer incl. the priority flag).
  Customer `GET /wallet/me`: the whole ledger. Staff
  `GET /customers/{id}/wallet`: every entry carries `own_center`; an admin
  sees all; a manager sees amounts / kind / date / balance after for every
  entry, but an entry tied to another center's booking has `booking_label`
  "Other Center" and no booking id/number, note, reason, reference or actor.
- **Admin list + reports.** `GET /wallet/payouts?service_center_id=&date_from=&date_to=`:
  every payback (wallet and goodwill: booking number, reason, method, who
  paid, center) plus older wallet payouts (`source`). Collections:
  `paid_back_by_managers` (per center for a manager, per center + total for
  admin) and `net_collected` = cash + online − paid back.
- Code: `customer_wallet_service.py` (ledger), `money_service.py` (booking
  money: `apply_wallet_at_create`, `apply_payment`, `on_booking_cancelled`,
  `on_price_change` + `after_price_change`, `settle_captain_wallet`),
  `booking_money.py` (pure helpers).

### 7.7 Payments: webhooks, reconciliation, refunds

`POST /api/v1/payments/webhook` (HMAC with `RAZORPAY_WEBHOOK_SECRET`; 404
when unset; event ids de-duplicated): `payment.captured` / `order.paid` →
settle the order; `payment.failed` → record; `payment_link.paid` → settle the
link; `refund.processed` → mark refunded (once per refund id);
`subscription.*` → nudge the mandate sweep. Three independent paths reach the
same settle-once claim (browser, webhook, sweep), so a payment is never lost
and never applied twice. Duplicate or surplus payments go to the customer
wallet (2026-10-07; previously parked for refund). Refunds themselves are
issued by an admin in Razorpay; the app tracks `refund_due` → `refunded`.


### 7.8 Holidays (no bookings for a day or a period)

Admin → **Holidays** (`/admin/holidays`) declares a break for **all
centers** or **selected centers**, for a day or a period (IST start date +
optional start time, end date + optional end time; no end time = to the end
of that day). Rules (`HolidayService._validated`): message 1–300 chars, end
after start, at most 60 days long, start at most 365 days ahead, end not in
the past, centers must exist and be active. "Show Popup From" = days before
the start (default 2) → `notice_from`.

- **One check** (`services/holiday_service.py`): `HolidayService.ensure_bookable`
  / `blocking_holiday(center, slot_start, slot_end)` — a slot overlapping a
  live holiday (scope all, or the center listed) is refused with **400
  `error_code: HOLIDAY`** ("We're on a holiday break on 1 Oct – 2 Oct. You
  can book from 3 Oct 2026."; `details` carries `resume_date`). Hooked into
  `BookingService._reserve_slot_capacity` (every seat-taking path: create,
  quick, group, staff create / manager-quick, reschedule, customer edit incl.
  `dry_run`, the WhatsApp bot, society premium washes), `hold_slot` and
  `precheck_quick_booking` (refused before an OTP is spent).
  `available_slots` marks holiday slots `status: "full"` (old clients keep
  working) **plus** `holiday: true`, `holiday_message`, `resume_label` (only
  on those slots). The live holiday list is cached **30 s per process** and
  dropped on every write, so the hot path adds no database round trip; other
  API instances see a change within 30 s.
- **Not blocked:** a manager's Log A Done Job (never takes a seat), edits
  that don't move the date/slot. **The recycle-bin restore IS refused** when
  the booking's date became a holiday after the delete (400, "… is now a
  holiday. Book the customer again for another day." — RT-01, 2026-10-28;
  done/cancelled jobs take no seat so are unaffected). **Existing bookings inside a new holiday are
  NOT cancelled** — create / update / preview return `affected_bookings
  {count, sample[≤10]: booking_number, date, slot, center_name,
  customer_name}` so the admin can act. Society scheduled visits: rows already
  generated stay as they are; generating a visit for a holiday day fails per
  resident with the HOLIDAY message (recorded on the visit as
  `generation_error`, status failed/partial) — no special
  handling was added. Daily society washes (attendance) aren't bookings and
  are unaffected.
- **Reopening:** `resume_at` = 00:00 IST the next day when the holiday ran to
  day end, else its end time — skipping past any other live holiday that
  touches or overlaps it. Labels are 12-hour IST: `dates_label` ("1 Oct – 2
  Oct", "1 Oct", "1 Oct, 2:00 PM – 6:00 PM"), `resume_label` ("3 Oct 2026",
  "3 Oct 2026, 2:00 PM").
- **Routes:** admin (`require_admin`, audited `HOLIDAY_CREATE` / `_UPDATE` /
  `_END`): `GET /admin/holidays?status=upcoming|active|past|all` (paginated),
  `POST /admin/holidays`, `PATCH /admin/holidays/{id}`, `POST
  /admin/holidays/{id}/end` (a running holiday ends now; an upcoming one is
  cancelled), `POST /admin/holidays/preview[?holiday_id=]` (validation +
  labels + popup + affected bookings, nothing written). Public: `GET
  /public/holidays[?center_id=]` — holidays whose notice window is open
  (`notice_from ≤ now < end_at`); without a center only scope=all, with one
  also that center's; `Cache-Control: public, max-age=60`. Customer: `GET
  /holidays/mine` — same list for the center of their default address (else
  last booking). Items: `{id, scope, message, title, starts_at, ends_at,
  is_active_now, dates_label, resume_at, resume_label, resume_date,
  resume_day}`.
- **Website:** `components/public/HolidayGate.tsx` (mounted once in App.tsx;
  nothing during prerender) fetches the public list (or `/holidays/mine` in
  the customer app; never in staff consoles) and lazy-loads
  `HolidayPopup.tsx` (😊, the admin's message, "Thank You For Choosing
  Blussit!", "We're Not Able To Serve On …", "You Can Book From …", **Book For
  {day}** → `/book?date=YYYY-MM-DD`, which QuickBookFlow now honours). Once
  per holiday per browser session (`sessionStorage` `blussit:holidaySeen:{id}`);
  a holiday popup takes the visit — `LaunchOfferPopup` waits for the check
  (`lib/holidayGate.ts`, ≤ 2.5 s) and is skipped that session. The slot
  picker (`SlotBoard`) shows an inline notice for the center's holidays,
  "Holiday" chips and day pills, and the popup once the address resolves to
  the center. The WhatsApp bot (2026-10-28 alignment, see change log) skips holiday days,
  warns with `friendly_message`/`friendly_refusal` (🌴 dates + reopening day +
  the admin's note) and offers the next open days — on the day list, a stale
  tap, the real center at hold/confirm, and reschedule. Manager dashboard: a "Holiday: {dates}" banner for
  their center.


### 7.9 Finance ledger (expenses and other sales — admin only)

A simple credit/debit book for money that is **not** a booking: salary,
marketing, rent, product purchases, product sales. It is a separate module
(`finance_service.py`, `finance_repository.py`, `routes/v1/finance_routes.py`,
admin page `/admin/finance`, nav item "Finance"); it never writes to any
booking, payment or KPI collection.

- **Collection `finance_entries`** (flat, PostgreSQL-friendly): `title` (1–120),
  `type` credit|debit, `amount_paise` (int, > 0, ≤ ₹1 crore), `entry_date`
  (IST day `YYYY-MM-DD`; default today, at most 1 day ahead, at most 5 years
  back), `category` (optional free text ≤ 50 — a suggested list plus the ones
  already used), `description` (≤ 500), `done_by` (name, 1–100, required),
  `reference` (≤ 80), `created_by`, `created_at/updated_at` (UTC),
  `is_deleted/deleted_by/deleted_at/delete_reason`. Indexes (built in
  `create_indexes`): (is_deleted, entry_date↓), (type, entry_date),
  (category, entry_date).
- **Soft and audited.** Edit = `PATCH` with a before/after diff
  (`FINANCE_ENTRY_UPDATE`); remove = `POST …/void {reason}` (soft delete,
  `FINANCE_ENTRY_VOID`); create = `FINANCE_ENTRY_CREATE`; CSV export =
  `FINANCE_EXPORT`. A voided entry can't be edited again and is ignored by
  every total. Nothing is hard-deleted through the API.
- **Routes (admin only — managers/captains/customers get 403, no token 401):**
  `GET /admin/finance/entries` (type, category, from, to, q, done_by,
  include_voided, page, page_size ≤ 100; newest first), `POST …/entries`,
  `PATCH …/entries/{id}`, `POST …/entries/{id}/void`, `GET …/summary?from=&to=`,
  `GET …/entries.csv` (same filters; cells starting `= + - @ tab CR LF` get a
  leading `'` — `utils/csv_safe_finance.py`), `GET …/categories`.
- **Summary** (`from`/`to` default to this month, IST): `bookings_earning`,
  `credits`, `debits`, `net_other` (credits − debits), `net_period`
  (bookings earning + net_other), `total_balance` (all time = bookings earning
  + all credits − all debits), `by_category`, and a `series` (per day up to 62
  days, else per month). Every `*_paise` has a rupee mirror.
- **Bookings earning = money actually received, not billed value:** it calls
  `PaymentService.admin_collections` (read-only — the admin Collections page's
  own roll-up) and takes `totals.net_collected` = cash collected + paid online
  for non-cancelled bookings (window = the bookings' scheduled day), minus the
  paybacks managers made to customers. Customer-wallet spends are not
  earning. Plan, society and custom-plan sales (money
  received, refunds taken off; `plan_sales_*`) ARE added to the balance and the
  period net (changed 2026-11-05 — the balance is every rupee that moved: bookings
  + plans + credits − debits). The roll-up is held only 3 s in-process per window
  (`finance_service.clear_cache()` in tests), and the page polls every 10 s and on
  tab focus (`LIVE` in AdminFinancePage), so a payment shows within seconds.
  **Finance vs dashboard Revenue:** the dashboard's Revenue is the *billed* value of
  jobs completed (+ plan and society money); Bookings Earning is money *received* — a
  completed job with no payment recorded shows in one and not the other.
- **UI:** StatCards for the period (presets Today / 7 Days / This Month / Last
  Month / This Year / Custom): Bookings Earning, Plan Sales, Other Credits, Debits, Net
  For Period, plus a hero "Total In Blussit Account"; By Category breakdown;
  entries table (cards at phone width) with filters, Show Voided, Export CSV;
  Add/Edit dialog ("Done By" remembered per admin in `localStorage`) and a
  Void dialog with a reason. Tests: `tests/test_feat_finance_*.py`.

### 7.10 Captain GPS integrity (the location check)

**Rule since 2026-11-24 — location NEVER blocks the captain.** A captain
standing at the customer's door could not enter the 4-digit service code (the
app said he was away), so the job sat "on the way" and he was flagged. Now
arrival (service code), start (before photo) and complete (after photo) are
**always accepted** whatever the fix says — outside the boundary, weak, missing,
stale, replayed, a suspicious trail. The location only produces **evidence** and
a **red warning for the manager** (below). What still refuses is non-location:
the wrong service code itself (5 tries then the manager unlocks), the status
order and `too_quick` (a time rule). Everything below describes the *checks*
(unchanged) and what they now do with a failure.

**Goal and honest limit.** The founder asked that nobody can skip the
location check. A browser/PWA can never *prove* a real GPS: coordinates come
from the phone, and an Android mock-location app can feed any value that a web
page cannot detect. What the server can do is make a remote completion leave a
**flagged, evidenced** record a manager sees in red, and mark a fake-looking
trail `geo_suspect`. The only path to stronger guarantees is a
native captain app using Play Integrity and mock-location detection
(recommended if cheating shows up in the flags below).

Code: `services/geo_integrity_service.py` (evaluation + evidence; `gate` never
refuses a location reason — only `HARD_CODES = {too_quick}`), hooks in
`BookingService` (`start_heading`, `verify_vehicle`, `capture_before_photo`,
`capture_after_photo_and_complete`, `record_captain_ping`, `_build_location_warning`,
`ignore_location_warning`, `manager_mark_arrived`, `complete_for_captain`),
schemas `GpsFixMeta` / `ManagerStepRequest` / `CompleteForCaptainRequest`.
Tests: `tests/test_gps_integrity.py` (evidence matrix),
`tests/test_location_warning.py` (warning, Ignore, manager actions, broadcast
regression, 200 m, migration), `tests/test_captain_200m_rule.py` (every step at 199 m /
201 m, the 60 m incident), `tests/test_captain_unblock.py` (Unblock).

**THE 200 m RULE (founder 2026-11-27).** ONE boundary — `boundary_check` /
`boundary_m` in `geo_integrity_service`: `photo_geofence_radius_m` (**200 m**)
+ the phone's accuracy capped at **50 m** — judges every step the captain takes
at the customer's door: arrival / service code, start + before photo, complete +
after photo, **collect cash** and **add-ons** (`BookingService.captain_step_position`,
position optional in `/payments/collect/cash` and `/bookings/{id}/add-services`,
sent by the captain app via `quickPosition()` — 3 s at most, never makes him wait).
Heading out has no distance rule (he leaves from elsewhere). **Inside it nothing
is raised** — no red warning, no manager notification, no `geo_suspect`, no
`geo_refusals`, no `*_flagged`. Weak accuracy (`poor_accuracy`), stale / future /
repeated fixes (`replayed_fix` is a browser's cached fix, no longer a "suspect"
code), a thin trail (`trail_missing`), a faked-looking trail and no position on
a later step are **quiet**: only `geo_events` rows with `quiet: true` (and
`geo_checks.<step>.quiet`). **Beyond it** (or, on arrival only, no position at
all) the step still goes through and the manager gets the single red warning with
the distance (Ignore clears; a far cash / add-on step warns once until Ignored);
a fake-looking trail then also sets `geo_suspect` + the alert. Root cause of the
"flagged at 60 m" reports: `_build_location_warning` raised the red warning for
EVERY non-hard reason — `poor_accuracy` (> 100 m accuracy, common indoors),
`stale_fix` / `future_fix` (phone clock), `replayed_fix` (cached browser fix, also a
"Suspicious Location" alert), `trail_missing` (app not open while travelling) and
`no_fix` on start / complete — not only distance.

**Layers (all server-side).**

1. *The fix itself.* Heading / Arrived / Start / Complete send latitude,
   longitude and the device's metadata (`accuracy_m`, `fix_at` = the device's
   timestamp, `speed_mps`, `heading_deg`, `altitude_m`, `secure_context`,
   `permission_state`). Refused when: no fix (address pinned), `stale_fix`
   (older than `geo_max_fix_age_s`), `future_fix` (clock ahead by more than
   `geo_future_tolerance_s`), `replayed_fix` (not newer than the previous
   accepted step's fix — a fix is never reusable), `poor_accuracy` (> cap),
   `outside_geofence` (distance > `photo_geofence_radius_m` — **200 m**, was
   500 and before that 300 — + min(accuracy, 50 m)). Each of these is *recorded*;
   only `outside_geofence` (and no position on arrival) is shown to the manager —
   see "THE 200 m RULE" above. Nothing is a refusal. The server's own
   receive time is stored with each. An address without a real map pin (no
   coordinates, or the (0, 0) a bad client writes — `BookingService._pin_of`)
   cannot be geofenced: no distance, no warning; a 'reached' press with no
   position at all still warns ("without sharing a location").
2. *The server-held trail* (`captain_locations`, written by the 25 s on-job
   ping + every step): `trail_teleport` (implied speed > `geo_max_speed_kmh`
   between consecutive fixes; hops under 300 m / 10 s are noise),
   `trail_frozen` (identical 6-decimal coordinates on >= 5 consecutive pings
   while the device reports speed >= 0.5 m/s — a parked real phone reports ~0
   and is not flagged), `trail_accuracy_constant` (>= 8 identical accuracy
   values over a trail that moved > 300 m), and — for *Arrived* only —
   `trail_missing` (after the first `geo_trail_grace_s`, fewer than
   `geo_min_trail_pings` spaced points since heading out; the soft path for
   bad networks and short trips). Teleport / frozen / constant / replay mark
   the job `geo_suspect` with the reasons and alert the manager once.
3. *Ordering and duration.* Steps follow the status machine; a replayed fix is
   refused; `too_quick`: completion sooner than `geo_min_service_seconds`
   (default 120 s, env `GEOFENCE_MIN_SERVICE_SECONDS`) after the before-photo
   is refused; the older 5-minute `completed_too_fast` flag stays.
4. *Client signals* (extra evidence only; never claimed to detect mock apps):
   the captain panel (`components/captain/photo.ts:getJobPosition`) takes a
   fresh high-accuracy fix (`maximumAge: 0`, 15 s), and when it is weak (> 100 m)
   or missing listens for 8 s more and keeps the best; it reads
   accuracy/speed/heading/altitude/secure-context/permission and **never
   throws and never blocks** — a denied / timed-out / unavailable phone submits
   the step WITHOUT coordinates (the server flags it, the captain sees no
   error; the photo tile just says "Photo Ready" instead of "Location Saved").
   The only chip is a green "Location Verified"; there is no refusal screen and
   no "ask your manager" sheet any more. Pings queue through bad network (the server
   keeps their original time; older than `geo_ping_max_age_s` are dropped, from
   the future are rejected), pings immediately when the app returns to the
   foreground and holds a screen wake lock while a job is live.

**The red location warning (the manager's side).** When a step is accepted
from outside the boundary, without GPS, or with a weak / stale / suspicious
fix, `BookingService._build_location_warning` writes
`location_warning: {step, distance_m, allowed_m, reasons[], message, at,
captain_id, captain_name, resolved: false}` in the SAME write as the step (per
car — a code entered once warns every car of the visit), and every working
manager of the center gets an in-app note, e.g. "Captain Ravi entered the
service code 2.0 km away from the customer's address" (km, 1 decimal; "without
sharing a location" with no GPS; "with a weak GPS signal"). It is deliberately
**not an issue flag** (`_ensure_no_open_issue` / `flag_issue` can block steps;
this blocks nothing) and counts toward nothing financial. It shows RED in the
manager Booking Queue (a "Location Warnings" section + the red line in every
card / "What Happened" cell, `scope=location_warnings` and `attention`), in the
booking drawer (manager + admin) and as a red count on the manager's Booking
Queue sidebar item. **Ignore** (`POST /bookings/{id}/location-warning/ignore`,
manager of that center or admin; 403 otherwise; clears the whole visit;
idempotent; history row + `IGNORE_LOCATION_WARNING` audit; keeps the evidence,
adds `ignored_by/_at`) turns it back to normal. A later failing step raises a
new warning. The captain and the customer never receive the field (it is in
the hidden-field lists); the old `arrival_flagged` / `arrival_no_gps` /
`before_photo_flagged` / `after_photo_flagged` fields are still written (same
boundary incl. accuracy slack) for the captain flag counts and old data.

**Old approval endpoints.** `POST /bookings/{id}/geo-approval-request` and
`POST /bookings/{id}/geo-override` still exist so a cached app / old screen
answers cleanly: both return `{status: "not_needed"}` and write nothing (the
override keeps its role / own-center checks). `geo_overrides` rows from before
stay readable in `geo-status`. `geo_override_valid_minutes` is unused.

**Manager acts for a stuck captain** (drawer, own center / admin; reason >= 5
characters; each writes a history row, an `AuditService` row and pings
`booking:{id}`, `center-bookings:{center}`, `user:{customer}`, `user:{captain}`,
`admin:live`):
- *Unlock Arrival Check* (existing, `unlock-arrival-code`) — after 5 wrong codes.
- *Mark Arrived* (`POST /bookings/{id}/mark-arrived`) — verifies the car(s) on
  the way as after a correct code without one: `vehicle_verified`,
  `arrival_confirmed_*`, `geo_checks.arrival.status = "confirmed"`, clears the
  lock and an open `arrival_code_locked` / `captain_not_reached` flag, tells the
  captain (his app moves to the before photo) and the customer ("arrived", once
  per visit). The customer's booking page reads `vehicle_verified`: while the
  status is still `captain_on_the_way` it shows "Your Captain Has Arrived" and
  hides the service code (after a correct code or a Mark Arrived alike). The
  manager's live captain map swallows a Google Maps marker failure (blocked key,
  quota) instead of crashing the Captains page.
- *Complete For Captain* (`POST /bookings/{id}/complete-for-captain`, only
  `captain_on_the_way` / `service_started`) — `_complete_for_captain_money`
  is THE completion write also used by the after photo (claim + captain wallet
  delta + commission / franchise share in one transaction), so the **captain
  stays the earner**; `completed_by_role` is NOT set (that value means "the
  manager did it himself"), `completed_on_behalf_by/_name/_reason/_at` are.
  No photos. When the car still owes money the manager must say how:
  `cash` / `online` (recorded as collected by the manager in the same
  transaction — never the captain's cash) or `captain` (he collects from his
  app afterwards, the normal flow); a due amount with no answer is refused.
- Mark Done keeps refusing these two states, now pointing at the actions.

**Evidence.** Per step `geo_checks.<step>` on the booking (status
verified / unverified / unpinned / confirmed (manager Mark Arrived) / override
(old rows), distance, accuracy, reasons), `geo_suspect(+_reasons)`,
`geo_override` (old), `geo_refusals` (= failed location checks — none refused a
step), `geo_last_fix_at`; every failed check inserts a `geo_events` row (90-day
TTL, `enforced: false`). `GET /bookings/{id}/geo-status` (assigned captain /
center manager / admin) summarises it; the staff booking drawer shows
"Location Verdict" (read-only now); the captain flags view
(`flags_by_type`) gains `geo_suspect`, `geo_override`, `geo_refused`.
Customers never receive any `geo_*` field.

**Location-free paths** (kept on purpose, audited): the manager's "Log A Done
Job" (`/manager-log-completed`, manager only) and "Mark Done"
(`/{id}/mark-done`, manager/admin) have no captain and no GPS; both sit behind
`require_manager(_or_admin)`, a captain token is refused, and the captain
endpoints take the captain from the token (a captain cannot step another
captain's job: `_ensure_captain_job`).

**Unblock (2026-11-27).** `GET /staff/captains/{id}/blocks` and
`POST /staff/captains/{id}/unblock {block_ids?, reason?}` (`services/captain_unblock_service.py`;
manager = own center's captains, admin = any; captain / customer 403) list and clear
EVERYTHING that holds a captain back: **account suspended** (reactivate — a suspension
made by an *admin* can only be lifted by an admin, the one deliberate limit, as before),
**login locked** (wrong passwords; `rate_counters` buckets now carry `acct`), **arrival
check locked** (5 wrong codes — the same unlock as "Unlock Arrival Check") and a
**flagged job** (open `issue_flag`: delay, overrun, idle, left site, …; a missed start
window also sets `start_lockout_lifted` so `start_heading` stops refusing it). Audited
(`UNBLOCK_CAPTAIN`), the captain gets an in-app note and a `user:{id}` / `admin:live`
ping (the per-booking helpers broadcast the booking too). Location never blocks, so it
is not in the list. UI: an **Unblock** button on the manager's captain page and the
admin's Users page (`CaptainUnblockDialog`): one tap per block or **Unblock Everything**.

**Tunables** (Business Settings → Checks & Reminders; defaults in
`DEFAULT_BOOKING_POLICY`): `photo_geofence_radius_m` **200** (labelled "Location
Boundary"; boot task `migrate_geofence_radius_to_200` moves a stored 300 or 500 to 200
once, only when `settings_history` shows no person ever changed the radius —
saving any other policy field had written the old default next to it; the earlier
system 300→500 move doesn't count as an edit),
`geo_accuracy_cap_m` 100, `geo_max_fix_age_s` 120, `geo_future_tolerance_s` 60,
`geo_ping_max_age_s` 600, `geo_trail_grace_s` 120, `geo_min_trail_pings` 2,
`geo_max_speed_kmh` 150, `geo_min_service_seconds` 120. Env: `GEOFENCE_ENFORCE`
(default true; now it governs only the one remaining refusal, `too_quick`;
`false` = nothing is refused at all, everything is still evaluated and
recorded) and `GEOFENCE_MIN_SERVICE_SECONDS`. The "walked off mid-service"
sweep still uses 2 x the radius (now 1 km).

**Known gaps.** A mock-location app that produces a smooth, jittered, plausible
trail from the first minute defeats every software check (it also keeps the app
pinging as if present); photos' EXIF GPS/time are not compared (no image
library installed — a native app or `Pillow` would add it); a phone that sleeps
all trip produces a sparse trail, which is flagged (red warning) at *Arrived*.

### 7.11 Coupon bundles (bulk single-use codes — admin only)

An admin imports a CSV of codes as one **bundle**; every code in it gives the
same discount and can be used a set number of times in total (1 = one-time).

**Data.** `coupon_bundles` holds what the codes share: `name`, the benefit
(the same fields a regular coupon has — `offer_kind`, `coupon_type`, `value`,
`min_order_value`, `max_discount_amount`, keywords), `uses_per_coupon`,
`usage_limit_per_user` (default 1), ONE expiry `valid_until` (null = none; a
zone-less time is read as IST), `is_active`, soft-delete flags. `coupon_codes`
holds one document per code: `bundle_id`, `code` (stored upper-case, unique
across ALL codes and, checked on import and on creating a regular coupon,
across `coupons` too — pattern `[A-Z0-9_-]{4,32}`), `used_count`, `is_active`,
`last_use {user_id, booking_id, at}`, `last_used_at`, `added_at`. Editing a
bundle is **one write** to its document; codes only point at it. Indexes:
unique `code`; `(bundle_id, used_count, is_active)` (status counts and
filters), `(bundle_id, added_at, _id)`, `(bundle_id, last_used_at)`.

**CSV rule (shown to the admin).** *One column only. Put a header (for example
Code) in the first row, then one coupon code on every row below it. Codes use
letters, numbers, dash and underscore, 4 to 32 characters. Up to 2 MB or
100,000 codes per file.* UTF-8 with/without BOM, CRLF/LF, quotes and blank
lines are fine; a second column, a non-UTF-8 file, > 2 MB, > 100,000 rows or no
codes is refused with that text. Invisible/control characters are stripped,
codes trimmed and upper-cased (`utils/coupon_codes.py`).

**Import flow.** `POST /coupons/bundles/preview` (multipart) parses the file and
flags each row (Empty / Too Short / Too Long / Invalid Characters / Duplicate In
File / Already Exists — checked against `coupon_codes` and `coupons`); nothing is
written. The UI lists every row with a checkbox (usable rows ticked, problem rows
off and locked), select all/none, search. **Add Selected To Database** is
`POST /coupons/bundles` (bundle fields + the selected codes; the server
re-validates everything and the unique index is the last word, so a parallel
import can't slip a duplicate in). Codes go in with `insert_many` in batches of
`COUPON_BUNDLE_BATCH_SIZE`; the result is `added / skipped_duplicates / invalid`.
More codes later: `POST /coupons/bundles/{id}/codes`. The request-body ceiling
for `/coupons/bundles*` is raised in `main.py` (`_BODY_LIMITS`) to fit 100,000
codes.

**Redemption (the one-time guarantee).** Bundle codes go through the same
`CouponService` calls every booking / plan / society path already uses —
`find_by_code` falls back to `coupon_codes` and returns an *effective coupon*
(bundle benefit + the code's `used_count` as `total_used`), so no booking code
changed. Validation (quote, preview, `POST /coupons/validate`) only READS.
`record_usage` — called at the existing commit points (reserved before the
booking insert, released if the create fails; plan activation on payment) —
spends a use with three guarded writes: (1) insert the usage row with `_id =
"{code}:{booking}"` (a retry of the same booking is a no-op), (2) the customer's
own `coupon_user_usage` counter (`usage_limit_per_user`), (3) one `update_one`
with `used_count < uses_per_coupon` — of any number of parallel requests for the
last use exactly one matches. Each failure undoes the earlier steps.
`reverse_usage` (cancel, recycle-bin delete, unpaid-visit sweep, failed
create) deletes that usage row and only the call that actually deleted it hands
the use back, so a use is never restored twice; restoring a deleted booking
claims it again (and is refused if someone else took the single use). A booking
paid by a plan carries no coupon, so nothing is consumed. The bundle's expiry
instant itself is already expired; times compare in IST.

**Status of a code** (first match wins): Disabled (bundle or code off), Used
(`used_count ≥ uses`), Expired (bundle expiry passed, uses left), Partly Used,
Unused. Each is a plain indexed range in `status_filter`, so the table is
filtered/sorted/paginated on the server for a 100,000-code bundle.

**Coupon status (regular coupons, 2026-11-23).** The admin Coupons list shows a
status that is *derived* on the server, never stored: `GET /coupons` adds
`status` / `status_label` to every row (`coupon_status` in
`services/coupon_service.py`, the same instants `_valid_coupon` compares —
`valid_until` is the end of the stated last day, 23:59:59 IST, as the admin form
sends it). Priority: **Expired** (past `valid_until`, even if still switched on)
→ **Used Up** (`total_used ≥ total_usage_limit`) → **Inactive** (switched off)
→ **Scheduled** (`valid_from` in the future) → **Active**. `GET /coupons?status=`
filters on the same rules in Mongo (`coupon_status_filter`); the page has a
status select, a switched-on expired / used-up coupon says so in its toast, and
the power toggle stays usable. Bundles already show Active / Expired / Disabled
(`state`). The customer paths (quote, validate, public offer, bot) refuse an
expired / used-up / off / not-yet-live coupon exactly as before
(`tests/test_coupon_status.py` pins badge and refusal together).

**Errors.** Unknown / switched-off: "Invalid coupon code"; expired: "This Coupon
Has Expired"; used up by someone else: "This Coupon Has Already Been Used"; by
the same customer: "You have already used this coupon the maximum number of
times". Nothing about other customers is ever returned to a customer. The
anonymous `GET /coupons/public/{code}` never confirms a bundle code.

**Guessing guard.** A refused code (unknown / off / expired / used up — not a
minimum-order or own-reuse error) counts ONCE per distinct code against the
user, the `X-Device-Id` device and the IP in `rate_counters` (shared by every
instance). At `COUPON_MISS_LIMIT` (10) per user/device, or `COUPON_MISS_IP_LIMIT`
(40) per IP, inside `COUPON_MISS_WINDOW_SECONDS` (10 min), every coupon check
from that source answers 429 `COUPON_HELD` ("Too Many Coupon Attempts…") until
the window ends. Codes are logged by their first 3 characters only.

**Admin API** (all `require_admin`; mounted under `/coupons/bundles` by
`routes/v1/coupon_bundle_routes.py`): `GET sample.csv`, `POST preview`, `POST /`
(create), `GET /` (list: name search, counts per bundle from one aggregation),
`GET /{id}`, `PUT /{id}` (edit as one unit), `DELETE /{id}`, `POST /{id}/codes`,
`GET /{id}/codes` (status, code-prefix search, sort `added|used|code|uses`, date
added / date used ranges, pages ≤ 100), `GET /{id}/export.csv` (streamed 1,000
rows at a time; every cell neutralised with `csv_safe_cell`; audited),
`PUT /{id}/codes/{code}` (switch one code off/on), `GET /{id}/codes/{code}/uses`.

**Editing rules.** Name, description, benefit, expiry (null = none),
`usage_limit_per_user` and `is_active` change freely and apply to every code at
once (a booking already made keeps the discount it got). `uses_per_coupon` can
rise any time but **cannot drop below what any code has already used** — the
edit is refused (409) with how many codes are over and what the lowest allowed
value is; to stop further use, switch the bundle off. Delete: if no code was
ever used the bundle and its codes are deleted for good; otherwise the bundle
is only switched off and hidden (codes and history stay, and a booking holding
one can still give it back). Every import / edit / code switch / delete /
export writes an audit entry (`CREATE_COUPON_BUNDLE`, `ADD_COUPON_BUNDLE_CODES`,
`UPDATE_COUPON_BUNDLE` with before/after, `DISABLE_COUPON_CODE`,
`DISABLE_COUPON_BUNDLE`/`DELETE_COUPON_BUNDLE`, `EXPORT_COUPON_BUNDLE`) — never
with the codes themselves.

### 7.12 Coupon system — rules, flows and attack log

One coupon model for everything: a regular coupon (`coupons`, shared promo
code, usable by many, once per user by default) and a bundle code
(`coupon_codes`, unique single-use) carry the SAME benefit and rule fields.
**One function decides validity** — `CouponService._valid_coupon(code,
order_value, user, use=..., first_time_eligible=...)` (who / when / how often)
followed by `check_applicability` (what is being bought) — and every flow goes
through it; there is no second implementation to drift.

**Rules table** (`services/coupon_rules.py`; admin form `CouponRulesFields`,
shared by the coupon form and the bundle form with a live "This Coupon Applies
To: …" sentence; bundles store them once and every code inherits them):

| Field | Meaning | Default (new) | Old coupon |
|---|---|---|---|
| `coupon_type` / `value` / `max_discount_amount` | percent (optional ₹ cap) or fixed ₹ off; always whole rupees, never above the bill, never negative | — | same |
| `min_order_value` | bill before the coupon must reach this | 0 | same |
| `total_usage_limit` / `usage_limit_per_user` | overall uses (null = unlimited) / uses per customer (default 1) — "shared promo, once per user" | null / 1 | same |
| bundle `uses_per_coupon` | uses of ONE code in total (1 = single-use) | 1 | — |
| `valid_from` / `valid_until` (bundle: one expiry) | validity window (IST) | — | same |
| `applies_to` | `services` (bookings), `plans`, `society`, `custom` — refused with "This Coupon Is Not Valid For Plans" etc. in any flow not ticked | `["services"]` | explicit after migration: services, +plans/society if it was ever used there |
| `applicable_service_ids` | bookings: the cart must contain one | any | any |
| `applicable_vehicle_types` | bookings and plans: the car type must be listed | any | any |
| `applicable_center_ids` | bookings: the center must be listed (checked when the booking is created, the quote doesn't know the center) | any | any |
| `first_booking_only` | no earlier non-cancelled booking on the customer's phone OR plate, platform-wide | off | off |
| `new_customers_only` | stricter: no booking of ANY status, no plan, no society enrolment | off | off |
| `allowed_customer_phones` | only these 10-digit numbers | everyone | everyone |
| `allowed_weekdays` / `time_window_start`–`_end` | bookings: the service day / slot start (also re-checked on reschedule and edit-move) | any | any |
| `stackable_with_offers` | may sit on a first-wash / launch price (`offer_applied` = the bill is below the regular price) | **off** | on (as it behaved) |
| `combine_with_plan` | may be used on a visit where a plan pays for some (not all) cars; a fully plan-covered visit never carries or consumes a coupon | off | on |

A coupon written before these fields has no `applies_to` and keeps working
exactly as before until `CouponService.migrate_legacy_rules` (run at startup,
idempotent) gives it explicit values. Plan, society and custom sales also keep
a net price of at least ₹1 (`MIN_NET_PLAN_PRICE`). `custom` exists in the model
and the central check but admins can't tick it yet (`CUSTOM_COUPONS_ENABLED`):
custom plan carts take a manager discount, not a coupon, and their refund maths
splits that discount per car.

**Flow per path** (all end in the same quote → create):
- *Web, logged-in* (`/app/book`): the review step has "Have A Coupon Code?" —
  type, **Apply**, see "You Save ₹X" + the discount line and new total, or an
  inline reason; **Remove Coupon** drops it. The quote (`POST /bookings/quote`)
  previews it (never consumes); `POST /bookings[/group|/quick]` re-validates and
  reserves it atomically with `expected_total` as the guard.
- *Web, no login* (`/book`): same box; the anonymous quote applies the code
  without looking at the customer (nothing about an account is revealed); the
  verified phone/OTP booking re-runs every customer rule at create.
- *WhatsApp bot*: the final summary has **Confirm / Have A Coupon Code /
  Cancel**. The code is read in any case and spacing; valid → "Coupon applied"
  with the discount, new total and **Confirm / Remove Coupon / Cancel**; invalid
  → "Invalid Coupon Code" (+ the reason when it is a rule) with **Have A Coupon
  Code / Confirm / Cancel**. Same quote, same create. A code typed when not asked
  is a nudge; stale buttons after booking land on the menu; refused codes are
  counted against the WhatsApp number, never the shared Meta address.
- *Manager Sell Plan* (`use="plans"`), *society enrol / renew / mark paid*
  (`use="society"`), *custom plan cart* (refused, see above), *edit booking*
  (held coupon re-checked for service, car, minimum and cap; a reschedule or
  edit-move re-checks day/time), *admin edit / manager discount* (the manager
  discount is applied after the coupon and the total never goes below ₹0).
- Money: the coupon is part of the booking's discount → total, `amount_due`,
  partial payments, wallet, earnings and the Razorpay order (always rebuilt
  server-side from the stored booking) all use the net figure; cancel / delete
  returns the use and credits only what was paid.

**Attack log** (all pinned in `tests/test_coupon_attacks.py` unless noted;
attacks ran in-process over ASGI against a real MongoDB, not a live server):

| ID | Attack | Result | Severity | Status |
|---|---|---|---|---|
| AT-01 | services-only coupon on a plan / society / custom | refused by use-type | High | held |
| AT-02 | first-booking coupon on a 2nd booking, new account on the same car, phone written differently | refused (platform-wide phone+plate check; phone is normalised to one account) | High | held |
| AT-03 | change car / service after the quote | create re-prices and re-checks every rule | Med | held |
| AT-05 | parallel redemptions past the total / per-user limit | exactly the limit, nobody twice | High | held |
| AT-06 | cancel + delete + restore double-restore; stale reversal frees someone else's use | usage-row delete is the gate; never negative | High | held |
| AT-08/09 | edit to add services past the cap / drop a service below the minimum | re-capped; coupon dropped and released | Med | held |
| AT-10–13 | percent > 100, negative, huge fixed, paise | clamped; admin form refuses | Med | held (negative clamp added) |
| AT-14 | manager discount stacked on a coupon below zero | refused; total floors at ₹0; cancel returns coupon | Med | held |
| AT-15 | tamper the Razorpay amount; refund more than paid | order amount server-built from the net total; wallet credit = paid | High | held |
| AT-16 | restore from the recycle bin after the code expired | keeps its coupon (the price was granted while valid); new uses refused | Low | decision |
| AT-17 | bundle expires while a booking is pending payment | booking keeps the code (claimed at create) and can still return it | Low | decision |
| AT-18 | Cyrillic / dotless-i / full-width look-alikes, zero-width | never match (non-ASCII is never case-folded into a code); zero-width is dropped | Med | **FIXED** (`ı`.upper() == `I`) |
| AT-19/20 | `{"$ne": ""}`, arrays, 5,000-character codes | 422 at the door; schemas cap codes at 32 | Med | **FIXED** (quote/manager/group schemas had no cap) |
| AT-21 | brute force with rotating `X-Device-Id` | user and IP counters still hold | High | held |
| AT-22 | enumerate codes through the anonymous quote | IP/device guard answers a hold, even to the right code | High | held |
| AT-23 | customer / manager / anonymous on admin coupon endpoints; mass assignment of `total_used` | 401/403; counter ignored | High | held |
| AT-24 | client-sent discount / total | no such request fields; `expected_total` is only a guard | High | held |
| AT-25 | zip / binary renamed `.csv`, wrong content type | refused | Med | held |
| AT-26 | the "plan visit" refusal as a code oracle | now counted as a guess | Med | **FIXED** |
| AT-27 | edit that removes the qualifying service | coupon dropped | Med | held |
| AT-28 | switch on the not-yet-wired custom use-type | refused | Low | held |
| bundle suite | duplicate / parallel one-time code, reduce uses below used, delete with pending bookings, CSV formula / size / encoding, 100k rows | see `test_coupon_bundles_*` | — | held |
| — | timing differences between "unknown" and "used" codes | not measurable offline; the guard bounds the number of probes | Low | **reported** |
| — | webhook with a wrong amount / verify replay | not coupon-specific (payment suite, §7.7) | — | reported |
| — | a distributed botnet rotating IP *and* device against the anonymous quote | each source is capped; nothing stops unlimited sources | Low | **reported** |

---

### 7.13 Captain pay, deposits, kits and franchise centers (design 2026-11-23)

**Status:** designed here first (founder request 2026-11-23), then **built 2026-11-23** (backend: `payroll_*` and `franchise_service` modules; frontend: Salary, Franchise, center Operation form, captain My Pay). Below, D/H tables are the design; the "As built" notes at the end of this section list where the code differs. Money in
this module is **integer paise**, days are **IST `YYYY-MM-DD`**, ledgers are
**append-only** (a mistake is a reversing row, never an edit), every write is
audited (`AuditService`, module `payroll` / `franchise`, with `service_center_id`),
and balances are **sums of the ledger**, never a stored counter, so they cannot drift.

#### A. What the founder asked for (the scenarios)

1. **Two ways to pay a captain**, chosen when the captain is added and editable
   later by the center's manager (no admin approval) and by admin:
   - **Salary basis** — a monthly salary computed from attendance (working days,
     weekly off, leaves) plus petrol / other expenses when needed. The manager or
     admin can pay **any amount at any time**.
   - **Commission basis** — a cut of each completed booking: a **fixed percentage**
     (editable later, applies to future bookings) **or an amount set per booking**
     (varies each time), and on any booking the manager/admin can **add an extra
     amount or reduce it**. The percentage is auto-calculated into the captain's
     profile. On a manager-done job the manager is asked for the captain's commission
     on that booking — any rupee amount, no cap (a percent is 0 – 100 %).
2. **A "Salary" page** for managers (own center) and admin (all centers): active
   captains, what each earned, was paid, **dues**, totals; click through to the
   statement, attendance, commissions, payments, terms.
3. **Extra questions when adding a captain:** deposit amount (if any), kit provided
   (yes → what: vacuum, jet pressure washer, polisher …), payment basis. All editable later.
4. **Every payment reflects in Blussit Finance** (admin Finance page) and in the
   manager's view — except centers whose captains are paid by a franchise partner.
5. **Franchise centers.** When admin adds a service center: *franchise or
   self-operated?*
   - **Franchise:** the partner's revenue-share % (brochure: partner 70 %, Blussit
     30 %); franchise fee/cost (a **credit** in Blussit Finance); kits purchased;
     **are captains' salaries managed by the franchise (yes/no)**. Yes → the same
     salary/commission tools work for that center's manager but **nothing reaches
     Blussit Finance**; No → Blussit Finance pays captains, shown on both sides.
   - **Self-operated:** kits given; salary basis yes → a default salary (prefilled
     for new captains of that center), no → nothing.
6. Everything must **show correctly across the platform** (captain app, manager and
   admin dashboards, KPIs, finance, booking drawers, notifications).

#### B. Decisions (made so the build can proceed; each is revisable — see "Open questions")

| # | Decision |
|---|---|
| D1 | **`pay.basis`** on the captain: `salary` \| `commission` \| `legacy`. Existing captains stay `legacy` (today's per-job wallet earning: fee + km) until a manager/admin sets terms; a banner on the Salary page lists them. New captains must pick salary or commission. |
| D2 | **No double pay.** For `salary`/`commission` captains the per-job *earning credit* to the captain wallet is switched off (`captain_wallet_target` uses 0 earning); the **cash-held debit stays** (cash a captain collected is still owed to the business). Withdrawal requests are refused for non-legacy captains ("Your pay is managed from the Salary page"). |
| D3 | **One payroll ledger** (`payroll_ledger`) per captain; entries signed paise: `commission`, `commission_adjust`, `salary_accrual`, `allowance`, `bonus`, `deduction`, `advance`, `payout`, `payout_void`, `deposit_received`, `deposit_refund`, `deposit_forfeit`, `cash_offset`. **Dues = Σ(earn kinds) − Σ(payout kinds)** (deposit kinds are a separate "deposit held" balance). Dues can go negative (advance / recovery) and the page says so. |
| D4 | **Commission base** = the booking's *service value after real discounts*: `subtotal − coupon/manager discount`, counting a plan-covered wash at its list value (so a plan wash still earns commission), **excluding tip, carried previous balance and the customer distance charge**. One function `commission_base_paise(booking)`; franchise share uses the same base. |
| D5 | **Commission accrues at completion** (idempotent, delta-keyed by revision like the wallet: `cm:{booking}:{rev}`), recomputed when the booking changes after completion (discount, admin edit, refund/cancel, force status, recycle bin, restore, captain reassigned) — the difference is posted as a reversing/extra row. A reversal after the captain was already paid makes dues negative (recovered from the next payment). |
| D6 | **Rate snapshot.** The percentage in force at the first completion is frozen on the booking (`commission_rate_snapshot`); changing the captain's percentage affects **future** bookings only. A manager can still edit one booking's commission (override, reason required). |
| D7 | **Per-booking mode**: completion creates a "Commission Not Set" row (₹0 until set); the Commissions tab lists them; setting an amount posts the accrual. **Amended 2026-11-23 (§7.14): a plan/pass-covered wash is "Not Set" for percent captains too — the manager decides the wash amount; paid extras on that booking still follow the captain's rule.** |
| D8 | **No commission cap (2026-12-25, supersedes the 70 % cap).** A fixed percent is 0–100; a per-booking / override / extra amount is any whole-paise amount ≥ 0 (up to the ₹1 crore entry limit), even above the booking's value. `max_commission_percent` is a retired setting key — stored, never enforced. |
| D9 | **Salary maths** (month, IST): expected working days = calendar days − weekly-off days (**a set of weekdays, default Saturday + Sunday, per captain — amended 2026-11-23, §7.14; was a single Sunday**) ; day rate = salary ÷ expected working days; paid days = present + ½·half-day + paid leave (up to `paid_leaves_per_month`, **default 0 since 2026-11-23**, was 1) + admin-declared holidays; leave can't be taken on a weekly-off day; absent/unpaid leave = no pay; working a weekly off day = an extra paid day only if the captain's terms say so (default off). Petrol/other: optional `petrol_per_day` accrues per present day; any other expense is a manual `allowance` entry with a note. The manager can **override the month's payable amount** at finalize (reason). Finalizing posts `salary_accrual` (`sal:{captain}:{YYYY-MM}`), re-finalizing posts only the difference. |
| D10 | **Attendance is derived, then overridable.** Today only check-in writes a row. A day counts **present** if there is a `present` row *or* the captain completed/started a job that day; an approved leave covers the days; a past working day with neither is **absent** (shown as such, overridable). New manager/admin route to set a day's status with a note (audited). |
| D11 | **Effective dating.** Terms are stored as dated segments (`pay_history`); an edit takes effect from `effective_from` (default today). Salary for a month is computed per segment (pro-rated); commission uses the booking's snapshot. Basis switches mid-month work; nothing already accrued is rewritten. |
| D12 | **Finance integration.** A payment that counts for Blussit (`finance_impact = true`) writes a `finance_entries` debit (category `Salary` / `Commission` / `Petrol & Expenses` / `Advance`) **in the same transaction** as the ledger row, with `source=payroll`, `source_id`, `service_center_id`, `locked=true` (unique partial index on `(source, source_id)`); voiding the payment voids the entry; locked entries cannot be edited from the Finance page (void and re-record). A center with `captain_pay_managed_by = franchise` writes **no** finance entry (`finance_impact = false`, shown as "Paid By Franchise"). Deposits received/refunded and franchise fee/kit sales are finance credits/debits the same way. |
| D13 | **Cash offset.** A payout may include `cash_offset_paise` (≤ the cash the captain currently owes via the captain wallet); it credits the wallet (`adjustment`, keyed) and reduces the money actually handed over, so a captain owed ₹3,000 who holds ₹1,500 of cash is paid ₹1,500 net. |
| D14 | **Manager abuse controls (no admin approval, but visible):** managers cannot edit their own pay terms; every terms/commission/payment change is audited with before/after; a single payout above `payroll_alert_paise` (default ₹50,000) or any commission override > 40 % of base notifies the admin; payments are voided, never deleted; admin sees and can reverse everything. |
| D15 | **Deposit and kit.** `deposit_expected_paise` is a term; money actually received is a ledger row (`deposit_received`) with a finance credit "Captain Deposit" (a liability — the Finance page labels it); refund/forfeit on exit (forfeit for an unreturned kit). **Kit** = items `{name, qty, serial?, value_paise?}`, `issued_on`, `returned_on`; the center's `kits_given/purchased` counter is compared with kits assigned (warning only). Captain delete/suspend-for-exit is **blocked while dues ≠ 0, deposit held, or kit not returned** unless admin overrides with a reason. |
| D16 | **Society daily washes are not bookings** (`society_attendance`), so they earn no commission; a commission-basis captain on society duty earns nothing for them in v1 (salary-basis captains are covered by attendance). Premium society visits are bookings and earn normally. |
| D17 | **Manager-done jobs (founder-clarified 2026-11-23).** `manager-log-completed` and `mark-done` gain optional `captain_id` (who washed) and **`commission_amount_paise`** — the manager types a **rupee amount**, not a percent. On a ₹1,000 job ₹300–₹400 is fine; **There is no maximum (2026-12-25)** — ₹1,500 on a ₹1,000 job is accepted and posted in full, also on later per-booking edits. **Only at self-operated centers**: at a franchise center the field is hidden in the UI and the server refuses it ("Commission is managed by the franchise partner at this center."). With no captain nothing accrues; `mark-done` defaults to the previously assigned captain. |
| D18 | **Franchise center** (`operation.type = franchise`): `revenue_share_percent` is the **partner's** share (0–100, default 70). On each completed booking at that center the share is frozen (`franchise_share_percent`, `franchise_share_paise`) and accrued in `franchise_ledger` (`fr:{booking}:{rev}`, same delta/reversal rules as D5). Cash a partner's captains collected is held by the partner and online money by Blussit, so the **settlement view** shows *share accrued − cash the partner holds = net payable to (or receivable from) the partner*; recorded settlements post to Finance (payout debit / remittance credit). Finance's totals are unchanged (money received); a new "Owed To Franchise Partners" line shows the unsettled net so the account isn't over-read. Franchise fee = a `franchise_fee` credit when received, kit sales a `kit_sale` credit. A center can switch type: the new type applies to bookings completed from `effective_from`. |
| D19 | **Self-operated center**: `kits_given`; "salary basis yes → default salary" sets `default_captain_pay` (prefills the Add Captain form; never forces). |
| D20 | **Privacy:** a captain sees only their own pay (`/payroll/me`); a manager only their center; bank details masked; pay data never in public or booking-list responses. |

#### C. Holes found while designing (and where each is closed)

| # | Hole | Closed by |
|---|---|---|
| H1 | Per-job wallet earning **plus** commission/salary would pay a captain twice | D1, D2 |
| H2 | Changing a rate rewrites history | D6, D11 |
| H3 | Booking edited / refunded / cancelled / restored / deleted / reassigned **after** commission accrued | D5 (delta + reversal keyed by revision; hooks on every completion/edit path: captain complete, manager mark-done, log done job, admin edit, booking_adjust discount, cancel/restore/recycle) |
| H4 | Reversal after payout → negative dues | D3, D5 (shown as "Recovery Due") |
| H5 | Attendance exists only on check-in; forgetting to check in = unpaid; no absent/leave rows | D10 |
| H6 | Mid-month join/exit/suspend/basis switch | D11, D15 |
| H7 | Manager overpays or inflates commission with no review | D8, D14 |
| H8 | Plan-covered wash bills ₹0 → ₹0 commission | D4 |
| H9 | Manager-done jobs have no captain | D17 |
| H10 | Society daily washes are not bookings | D16 (documented gap) |
| H11 | Finance and payroll drifting apart (manual finance edit) | D12 (same transaction, locked entries, unique source key) |
| H12 | Money units: wallet is float ₹, finance paise | payroll/franchise in paise; converted only at the wallet boundary (`round(paise/100, 2)`) |
| H13 | Cash held by a commission/salary captain vs money owed to him | D2, D13 |
| H14 | A franchise center's cash vs online money, who owes whom | D18 |
| H15 | Franchise share % changed or center switches type | D18 snapshot + `effective_from` |
| H16 | `captain_pay_managed_by` switched mid-month | each payment stores its own `finance_impact` at creation |
| H17 | Kits > captains, captains > kits ("1 kit needs 1 captain") | D15 warning |
| H18 | Deposit refund/forfeit at exit, kit not returned | D15 |
| H19 | Concurrent payments by two staff / double-click | client `idempotency_key` (unique), single-document ledger inserts |
| H20 | Month finalized twice / backdated change to a finalized month | D9 (difference rows posted in the current period) |
| H21 | A captain deleted/suspended while owed money | D15 |
| H22 | KPIs and performance still read legacy `captain_earning` | readers use `commission` for commission captains; salary is a finance expense, not per-booking cost |
| H23 | Existing captains/centers have no pay or operation data | D1 defaults (`legacy`, `self_operated`), a one-time boot backfill that only fills missing fields |
| H24 | Tax (TDS/GST/PF/ESI) | out of scope; the doc and UI say "gross amounts" |

#### D. Data model (new)

- **`users.pay`** (embedded on the captain): `basis`, `salary_monthly_paise`, `weekly_off_days` (list of 0–6, default `[5, 6]`; the old int `weekly_off` is still read — §7.14), `paid_leaves_per_month` (default 0), `petrol_per_day_paise`, `extra_day_on_off`, `commission {mode: percent|per_booking, percent}`, `deposit_expected_paise`, `kit {provided, items[], issued_on, returned_on, notes}`, `start_date`, `end_date`, `pay_history[]` (dated segments with before/after + actor), `updated_by/at`.
- **`payroll_ledger`**: `captain_id`, `service_center_id`, `kind`, `amount_paise` (signed), `booking_id?`, `period?` (`YYYY-MM`), `method?`, `note`, `finance_impact`, `finance_entry_id?`, `voids?`, `key` (unique), `actor_id/name/role`, `created_at`. Indexes: (captain_id, created_at↓), (service_center_id, created_at↓), unique `key`.
- **`bookings`** new fields: `commission_captain_id`, `commission_paid_target_paise`, `commission_posted_paise`, `commission_rev`, `commission_rate_snapshot`, `commission_override_paise?`, `commission_base_paise`, `franchise_share_percent`, `franchise_share_paise`, `franchise_posted_paise`, `franchise_rev` (added to the staff projections).
- **`service_centers.operation`**: `type` (`self_operated`|`franchise`), `partner {name, phone, email}`, `revenue_share_percent`, `franchise_fee_paise`, `kits_purchased`, `kits_given`, `captain_pay_managed_by` (`blussit`|`franchise`), `default_captain_pay {basis, salary_monthly_paise, commission_percent}`, `effective_from`.
- **`franchise_ledger`**: `service_center_id`, `kind` (`share`, `share_adjust`, `settlement_pay`, `settlement_receive`, `franchise_fee`, `kit_sale`), `amount_paise`, `booking_id?`, `key` (unique), `note`, `actor`, `finance_entry_id?`.
- **`finance_entries`** new optional fields: `source`, `source_id`, `service_center_id`, `locked`.
- **`attendance`**: new fields `marked_by`, `marked_by_role`, `override_note`, `paid_leave` (status values unchanged).
- **Business settings:** `max_commission_percent` (70, retired — no longer enforced), `payroll_alert_paise` (5,000,000 = ₹50,000), `commission_alert_percent` (40).

#### E. API contract (prefix `/api/v1`)

Manager (own center, via `manager_center_or_raise`) and admin (any center):
`GET /payroll/captains?center_id&status&basis&month` · `GET /payroll/captains/{id}` · `PUT /payroll/captains/{id}/terms` · `GET /payroll/captains/{id}/statement?month` · `GET /payroll/captains/{id}/ledger` · `POST /payroll/captains/{id}/payments` · `POST /payroll/payments/{ledger_id}/void` · `POST /payroll/captains/{id}/adjustments` · `POST /payroll/captains/{id}/attendance` · `GET /payroll/captains/{id}/commissions?month` · `PUT /payroll/bookings/{booking_id}/commission` · `POST /payroll/captains/{id}/months/{YYYY-MM}/finalize` · `POST /payroll/captains/{id}/deposit` · `POST /payroll/captains/{id}/kit/return` · `GET /payroll/summary?center_id&month` · `GET /payroll/export.csv`.
Captain: `GET /payroll/me`, `GET /payroll/me/statement?month`.
Admin: `GET /franchise/centers`, `GET /franchise/centers/{id}/statement?month`, `POST /franchise/centers/{id}/settlements`; service-center create/update carry `operation`; finance entries accept `service_center_id` / `source` filters.
Existing routes extended: `POST /auth/staff` (captain pay terms, deposit, kit), `manager-log-completed` and `mark-done` (captain + commission), attendance routes (override).

#### F. UI

- **Salary** (manager nav "Salary", admin nav "Captain Salary"): StatCards (Active Captains, Earned This Month, Paid, Dues), filter by basis/center/month, table (cards on phone) with Basis, Terms, Earned, Paid, Dues, Deposit, Kit; row → drawer with tabs **Summary · Attendance · Commissions · Payments · Terms · Deposit & Kit**, actions **Record Payment**, **Add Adjustment**, **Finalize Month**. Legacy captains list under "Set Pay Terms".
- **Add Captain** (manager) and admin user form: Pay Basis, salary / commission fields, Deposit, Kit (Yes → items), prefilled from the center default.
- **Service Center form** (admin): Operation (Self-Operated / Franchise) with the questions in A.5; **Franchise** nav page (admin) with the settlement statement.
- **Manager Log Job / Mark Done:** "Captain" + "Commission %" (0–70) with the rupee amount shown.
- **Captain app:** "My Pay" replaces the earnings numbers for non-legacy captains (English/Hindi).
- **Finance page:** source badge, locked rows, center filter, "Owed To Franchise Partners" line, deposits labelled as liabilities.

#### F2. As built (2026-11-23)

- **Backend modules:** `services/payroll_service.py` (reads, backfill) composed from `payroll_base / payroll_commission / payroll_pay / payroll_months / payroll_salary (pure month maths) / payroll_terms`, `payroll_hooks.py` (the one transactional entry point `after_booking_money_change(db, id_or_doc, session)` → commission, then `FranchiseService.sync_share`), `franchise_service.py`, `schemas/payroll_schema.py`, `schemas/franchise_schema.py`, `routes/v1/payroll_routes.py` (prefix `/payroll`), `routes/v1/franchise_routes.py` (prefix `/franchise`, admin only).
- **Hooks wired** (all transactional, idempotent): captain completion, manager mark-done, logged jobs, admin edit (status away from / back to completed, captain change, price), manager/admin discount, on-site add-ons, soft delete and restore, and refund-due / refunded / refund-cleared in `PaymentService` (`_resync_pay`, best-effort).
- **D2 gate:** `settle_captain_wallet` freezes `captain_pay_mode` per (booking, captain) at completion; a payroll captain gets no per-job earning credit (`captain_wallet_target(booking, pays_earning=...)`), the cash-held debit is unchanged, and `POST /wallet/withdrawals` is refused with a Salary-page message. Readers (`captain_performance`, `kpi_service._captain_performance`) use `commission_posted_paise` for payroll-mode bookings and `captain_earning` for legacy ones.
- **Pay terms** `PUT /payroll/captains/{id}/terms`: effective-dated (back up to 2 months, forward 1 month); a payroll captain cannot return to legacy; a booking's commission mode is frozen at completion. `POST /auth/staff` accepts `pay` (basis required unless the center has `operation.default_captain_pay`; `deposit_received: true` posts the opening deposit). `DELETE /users/{id}` and admin suspend are blocked while dues ≠ 0, a deposit is held or a kit is unreturned unless `override_reason` (3–200 chars) is given (audited); a manager's own suspend is not blocked.
- **Ledger key formats:** `cm:{booking}:{rev}`, `cmadj:{booking}:{captain}:{rev}`, `pay:{captain}:{idem}`, `adj:…`, `dep:…`, `void:{ledger_id}`, `sal:{captain}:{YYYY-MM}[:n]`, `pet:…`. Rows carry `payment_kind`, `adjustment_kind`, `component`, `entry_date` (commission = completion day, accrual = period end capped at today, payment = `paid_on`), `net_paise`, `cash_offset_paise`. The cash offset is stored on the payout row (wallet credit keyed `cashoff:{key}`); Finance gets only the net handed over. Deposit forfeit writes no Finance entry (the credit was posted at receipt).
- **Routes (payroll):** `GET /me`, `/me/statement` (captain); `GET /captains`, `/captains/{id}`, `/summary`, `/export.csv`, `/captains/{id}/statement|ledger|commissions`; `PUT /captains/{id}/terms`, `/captains/{id}/kit`; `POST /captains/{id}/payments|adjustments|attendance|deposit|kit/return`, `/captains/{id}/months/{YYYY-MM}/finalize`, `/payments/{ledger_id}/void`; `PUT /bookings/{id}/commission`. Day statuses: present, half_day, absent, leave, weekly_off, holiday, upcoming, pending, not_joined, left.
- **Booking fields:** `commission_*` (state, mode_snapshot, rate_snapshot, posted_paise, rev, override_paise/percent/reason/by/at, base_paise, captain_id), `captain_pay_mode(_for)`, `franchise_*` (center_id, share_percent, share_paise, base_paise, posted_paise, rev). Hidden from customer and captain booking reads; returned to staff.
- **Finance (§7.9):** `FinanceService.create_system_entry` / `void_system_entry` (idempotent on `(source, source_id)`, unique partial index), entries carry `source`, `source_id`, `service_center_id`, `locked`; locked entries refuse Edit and Void from Finance with a source-aware message (`locked_message`: Salary / Franchise / deposit); `source` filter groups a family (`franchise` → every `franchise_*`, `payroll` → `payroll*`); filters `service_center_id` and `source` also feed the CSV (new Source and Service Center columns). New categories: Commission, Petrol & Expenses, Advance, Captain Deposit, Franchise Payout, Franchise Remittance, Franchise Fee, Kit Sale. The summary adds `franchise_payable_paise` / `franchise_receivable_paise` (totals and balance unchanged).
- **One franchise-pay rule:** `franchise_service.captain_pay_finance_impact(center, day)` — False only for a franchise-type center whose captains are paid by the partner, effective-dated; `PayrollBase.finance_impact_for` uses it.
- **Franchise (admin only):** `GET /franchise/centers`, `GET /franchise/centers/{id}/statement?month`, `POST /franchise/centers/{id}/settlements {kind: pay_partner|receive_from_partner|franchise_fee|kit_sale, amount_paise, method, paid_on, note, idempotency_key}`, `POST …/settlements/{sid}/void`. Settlements store a positive amount and a `voided` flag (void = status flip, Finance entry voided too). Cash held by the partner = cash collected inside franchise periods minus cash paid back to customers (windowed by scheduled day; the share is windowed by completion day). Service center `operation` (+ `operation_history[]`, `kits_assigned`, `captains_count`, `kits_warning`); a manager sees type, share %, pay manager, default pay, kits and the partner name only. `effective_from` is today or later (never backdated). Boot backfills: captains → `pay.basis = legacy`, centers → `operation.type = self_operated`. Business settings added: `max_commission_percent` 70, `payroll_alert_paise` 5,000,000, `commission_alert_percent` 40.
- **Frontend:** `/manager/salary` and `/admin/captain-salary` (shared `components/payroll/SalaryPage`, six-tab captain dialog, deep link `?captain=&tab=`), Add Captain "Pay" section (manager modal and admin Add Staff), Log Done Job / Mark As Done "Captain's Commission (₹)" with the live ₹ maximum (hidden at franchise centers), captain **My Pay** (replaces the earnings numbers for non-legacy captains, English + Hindi), `/admin/franchise`, the center **Operation** section, and the Finance page source badges / lock / filters / franchise lines. Money is paise end to end, converted only in `lib/paise.ts` and `components/franchise/money.ts`. `payroll-*` query keys are in the live-refresh set.
- **Pause / archive never hides records (2026-11-23).** *Pause* = `is_active: false` (no new bookings; everything else untouched). *Archive* = `DELETE /service-centers/{id}`: soft delete **plus** `is_active: false`, `archived_at/by`; still refused while live bookings, staff, active passes or societies depend on it; `POST /service-centers/{id}/restore` brings it back **paused**. Every row from `GET /service-centers` carries `status` (`active|paused|archived`) and `status_label`; `?active_only=true` = pickers for new work (paused and archived out), `?include_archived=true` = history views. Reads that must keep working for a paused / archived center: `ServiceCenterRepository.find_by_ids` (names on complaints, reviews, CRM) includes archived; `GET /service-centers/{id}`; the Franchise list / statement / settlements / voids (`FranchiseService._franchise_centers/_center` no longer filter `is_deleted`; heads carry `status`); the Bookings-by-center cards (`/analytics/service-centers` lists paused / archived centers that have bookings, with `status`); Finance's center filter, payroll names and audit names were already id-based. The admin screens print "Name (Paused)" / "Name (Archived)" (`lib/centerLabel.ts`) in history filters (Audit Logs, Finance, Complaints, Reviews, Users filter, Charges, Custom Plans) and the Service Centers page says Pause / Archive / Restore with a confirm that records stay (the Salary page's own center filter was not changed this round).
- **Switching type is a moment, not a day (2026-11-23).** A history row now stores `effective_at` (UTC instant) beside the `effective_from` day: no date or today = *now*, any other date = the start of that IST day (`effective_instant`). `operation_as_of(center, completed_at)` compares the booking's `completed_at` with that instant, so a job completed earlier on the switch day stays under the old terms and only jobs completed at/after the switch use the new ones (both directions); rows saved before this change fall back to the start of their day. The partner-held cash window (`franchise_windows` / `_cash_online`) applies the same instant on the switch day. Backdating is still refused by the schema (`max_past_days=0`), so the "start of a backdated day" branch is helper-level only.
- **E2E pass fixes (2026-11-23).** A center created as a franchise (no `operation_history`) earns the partner a share only for jobs completed on/after its `effective_from` day — a job back-dated before it earns none (the cash windows already worked that way); the center form's "franchise pays captains" hint now says the manager has no Salary page (admin Captain Salary records the pay and the invoice, nothing reaches Blussit Finance). `GET /payroll/captains/{id}/commissions` rows carry the vehicle name (`vehicle_label`), not the id. The commission invoice drafts and the captain's My Pay show exact paise and mark a cancelled invoice "Cancelled".
- **A completed booking never changes center (2026-11-23).** Admin edit (`recompute_center`) refuses a completed booking, and a visit that has a completed car, with "A completed booking stays with the center that did the job"; sibling cars that are completed are skipped when an open visit moves; captain reassign already only allows pending / assigned. The Edit panel hides the option for a completed booking.
- **Known gaps:** a booking that moves to another center after completion keeps its share on the first center; deleting a franchise center isn't blocked by an unsettled balance; hard delete of a booking relies on the earlier soft delete having reversed its commission; commissions rows' `vehicle_type` is null; society daily washes earn no commission (D16); captain wallet withdrawal history has no API for non-legacy captains.

#### G. Open questions for the founder (defaults above apply until answered)

1. Commission base for a plan-covered wash (D4: counted at list value) — or ₹0? (**Answered 2026-11-23: base stays at list value for the cap; the amount is decided by the manager, §7.14.**)
2. Does a franchise center's *manager* belong to the partner? (assumed: yes, so manager rights are the same, finance effect differs.)
3. Self-operated "salary basis → salary": read as the **center default captain salary** (D19), not the manager's own salary — confirm; manager pay is not built.
4. Society daily washes for commission-basis captains (D16).
5. Paid leaves per month (**answered 2026-11-23: default 0**), weekly off (**answered: Saturday + Sunday**), working on a weekly off (default unpaid extra day = off).
6. Whether partner-managed (franchise) centers should show the Salary page at all or only the franchise statement.
7. Tips: today a tip is platform money; should it go to the captain?
8. TDS/PF/ESI and salary slips (gross only for now).

#### H. Build plan

1. **Backend A — payroll:** models/indexes, `PayrollService`, commission hooks on every completion/edit path, attendance override, payments + finance integration + finance locking, deposits/kits, routes, notifications, boot backfill, tests. 2. **Backend B — franchise & center:** center `operation` fields + validation, `FranchiseService` (`sync_share(booking, session)` called from the same hook), settlements + finance, finance summary line, routes, tests. 3. **Frontend C — Salary pages, Add Captain / Center forms, Log Job / Mark Done fields, Franchise page, Captain My Pay, Finance changes.** 4. Integration pass: legacy earning gate (D2), KPI/performance readers (H22), docs, full suite.

### 7.14 Invoices and settlements for captain pay (design 2026-11-23)

**Current rules (2026-12-14) — these override anything below that differs.** A captain's Pay tab has exactly four actions:

| Action | What it does |
|---|---|
| Pay Salary / Pay Commission | The invoice flow. **Never hands over more than is owed overall**: money already paid ahead, an advance or a deduction comes off it (`_already_had` in `payroll_invoices.py`: `due = min(items, max(0, owed))`, `owed` includes the month's salary not yet posted). Stored as `recovered_paise` on the invoice; a salary month counts `paid + recovered` as settled; a commission booking is settled in full. |
| Take Cash | `cash-received`, as before. |
| Pay Allowance | `payments` with `kind: "allowance"`: the payout **and** an `allowance` earning (`source: allowance_payment`) in one transaction, so it changes nothing else owed; left out of the salary month; voiding it reverses both. |
| Deduct Amount | `adjustments` with `kind: "deduction"`; comes off the next payment. |

The UI no longer offers advance / petrol / other payments, bonuses, "Mark Paid" (except the banner when bookings read unpaid but nothing is owed) or "Already Paid"; the API still accepts them and old rows display as before.

**Status:** designed here first (founder request 2026-11-23), then built (backend `payroll_invoices.py`, `payroll_service` reads, routes under `/payroll`; frontend Pay wizard, Invoices tab/section, invoice document page, My Pay). Amounts are **gross** (no tax), integer **paise**, days IST. Extends §7.13; where the two disagree, this section wins.

#### A. Founder decisions built here

1. **Weekly off** = a *set* of weekdays (`weekly_off_days`, 0 = Monday), default **Saturday + Sunday**; editable per captain by manager/admin (effective-dated like every term). The old single `weekly_off` int is still read (a stored `weekly_off: 6` means just Sunday until edited) and is dropped on the next terms write. Default **paid leaves per month = 0** (editable). Leave on a weekly-off day is refused (leave request that starts/ends on one, attendance "leave" mark on one) for salary captains; a long leave that merely *spans* a weekend is accepted and the off days are not counted as leave. Salary maths: expected working days = days − weekly-off days (holidays stay paid).
2. **Plan/pass-covered wash commission is never auto-computed.** A booking with `subscription_id` whose plan waiver is > 0 (`plan_covered_base_paise = discount_amount − manager_discount`) shows **Commission Not Set** until the manager/admin enters the amount for the *wash* (`commission_plan_wash_paise`; Set Amount in the Commissions tab, same route `PUT /payroll/bookings/{id}/commission`). No cap applies (2026-12-25). Paid extras on the same booking (base − plan base) follow the captain's rule (percent → auto; per-booking → ₹0 until the manager sets an override). Total = wash amount + extras auto. A whole-booking override (manager-done job amount) still wins and counts as decided.
3. **An invoice on every payment**, in the same transaction as the ledger row and the Finance entry.

#### B. Data model

- **`payroll_invoices`**: `number` (`BLS-PAY-{IST year}-{seq:06d}`, atomic counter `counters._id = payroll_invoice:{year}` incremented *inside* the payment transaction → gap-free, unique index), `captain_id/name/employee_id`, `service_center_id/name`, `kind` (`salary|commission|petrol|advance|other`), `period_from/period_to`, `month` (salary), `lines[]`, `gross_paise` (what the lines come to; salary: the month's payable), `previously_paid_paise` (salary), `due_paise` (what was owed on the invoice: commission = gross, salary = gross − earlier paid), `paid_paise`, `adjustment_paise` (= paid − due) + `adjustment_reason`, `cash_offset_paise`, `net_paise` (handed over = Finance debit), `method`, `paid_on` (IST day) + `paid_at`, `note`, `status` (`paid|void`), `ledger_id` (the payout/advance row), `key` (unique; `{captain}:{idempotency_key}`), `finance_entry_id`, `finance_impact`, `actor_*`, `void {at, by, reason}`, `created_at`.
- **Lines.** Salary: one `salary` line (month, expected working days, present, half days, paid leave, unpaid days = absent + unpaid leave, holidays, paid days, amount), a `petrol` line, and one line per bonus / deduction / allowance row dated in the month. Commission: one line per booking `{booking_id, booking_number, date, vehicle_type, service_name, base_paise, kind: "new"|"revised", amount_paise}` (a *revised* line is the delta of a booking settled before; it can be negative = recovery). advance/petrol/other/free: one `payment` line.
- **`payroll_settlements`** (append-only): `{invoice_id, invoice_number, captain_id, booking_id, amount_paise (signed), kind: settle|unsettle, key}` — keys `st:{invoice}:{booking}` / `unst:{invoice}:{booking}`.
- **Booking**: `commission_settled_by.{captain_id}` (the concurrency guard: conditional update on the old value inside the transaction), `commission_settled_paise` (convenience mirror for the *current* commission captain), `commission_plan_wash_paise`. Hidden from customers/captains like the other `commission_*` fields.
- **Ledger rows** gain `invoice_id` / `invoice_number`; an invoice adjustment is its own row (`source: invoice_adjustment`, key `invadj:{invoice}`, kind `bonus` or `deduction`), reversed on void (`invadj-void:{invoice}`).

#### C. Rules

- **Salary invoice = one month.** Pay month M: the server computes the month (`salary_month`); if M isn't finalized yet it is finalized to the computed amount in the same transaction, so *dues = accrued − paid* holds. Balance = payable − Σ paid on non-void salary invoices of M; status `unpaid | part_paid | paid`. Any amount > 0 may be paid; paid ≠ balance needs a reason. Paying **less** = a part payment (the month stays `part_paid`; the second invoice can only be for the remaining balance — the UI defaults to it). Paying **more** posts the excess as a `bonus` row so dues stay 0. A month that is paid in full cannot be invoiced again (a later bonus/re-finalize makes a new balance).
- **Commission invoice = a period.** Lines = completed bookings of the captain in `[from, to]` (IST completion day) with `(ledger total − settled) ≠ 0`, plus *revised* bookings (settled earlier, total changed since) from any date. Total per booking = Σ ledger `commission` + `commission_adjust` rows of that captain for the booking. The manager may untick bookings (`booking_ids`). "Not Set" bookings are listed but cannot be selected. paid ≠ lines total needs a reason; the difference posts a `bonus` / `deduction` row (it is not a part payment — to pay less, untick bookings). Net lines must be > 0 (recoveries net against positive lines; a lone recovery waits).
- **A wash is never paid twice.** In the transaction each line's amount is recomputed from the ledger, compared with `commission_settled_by.{captain}` (conditional `update_one` on the old value), and the settled value moves to the new total. A concurrent invoice for the same booking hits a write conflict → retried → finds nothing left → refused. `expected_gross_paise` from the preview protects against a stale screen (409).
- **Void** (`POST /payroll/invoices/{id}/void` or the old `POST /payments/{ledger_id}/void`): payout reversed, Finance entry voided, cash offset reversed, invoice `void`, every line un-settled by its own amount (additive, so any void order works), the adjustment row reversed. A salary month's paid status is derived, so it follows.
- **Reconcile** `GET /payroll/reconcile` (admin; `center_id`, `limit`): per captain proves (1) dues = accrued − paid, (2) paid (ledger) = Σ non-void invoice paid for invoiced rows, (3) Σ commission line amounts on non-void invoices = Σ settlement rows = Σ `commission_settled_by` on bookings, and globally (4) Σ Finance payroll debits (not voided) = Σ non-void invoice `net_paise` at centers whose captains Blussit pays. Mismatches are returned (should be none).
- **Captain view**: `GET /payroll/me/invoices`, `GET /payroll/invoices/{id}` (own only); My Pay shows Paid history with invoice numbers and each commission row `Paid — invoice no.` / `Part Paid` / `Unpaid`. The WhatsApp/in-app notice carries the invoice number.
- **Franchise-managed centers**: invoices exist, `finance_impact` false, no Finance row (the reconcile excludes them).

#### D. API (all under `/api/v1/payroll`)

`GET /captains/{id}/pay-preview?kind=salary&month=` · `?kind=commission&from=&to=` · `GET /captains/{id}/salary-months` (last 6 months with status and the default unpaid month) · `POST /captains/{id}/pay-invoice {kind, month?, from_date?, to_date?, booking_ids?, amount_paise?, expected_gross_paise?, reason?, method, paid_on?, note?, idempotency_key, cash_offset_paise?}` → the invoice · `GET /invoices?center_id&captain_id&kind&status&from&to&page` (manager: own center) · `GET /invoices/{id}` (staff in scope, or the captain's own) · `POST /invoices/{id}/void {reason}` · `GET /me/invoices` · `GET /reconcile`. `POST /captains/{id}/payments` stays (advance/petrol/other/old API) and now also creates an invoice (single `payment` line).

#### E. Holes found and how each is closed

| # | Hole | Closed by |
|---|---|---|
| I1 | Same booking on two invoices (double click, two managers) | settled guard + transaction conflict retry + unique idempotency key |
| I2 | Booking edited / discounted after it was invoiced | the next invoice gets a *revised* delta line (can be negative) |
| I3 | Booking refunded / deleted after it was invoiced | commission reversal → negative delta line (recovery); dues go negative meanwhile (§7.13 H4) |
| I4 | Booking reassigned to another captain after settlement | settled is kept **per captain**; the old captain's reversal shows as a recovery line on his next invoice, the new captain starts at 0 |
| I5 | Void of an invoice whose bookings were edited since | un-settle is additive (by the invoice's own line amounts), so the delta is recomputed correctly |
| I6 | Month paid, then attendance edited | the invoice keeps its numbers; the month shows "Finalized amount differs from computed" until Finalize Month is run again, which posts the difference and makes a new month balance (or a recovery) |
| I7 | Salary invoiced mid-month | allowed (warning "month still running"); the accrual grows later and the month shows a new balance |
| I8 | Back-dated payment | number order is issue order, `paid_on` is the business date; ≤ 400 days back, never future |
| I9 | Captain deleted/suspended with unpaid money | exit blockers (§7.13 D15) still use dues; invoices are always paid documents so none can be "unpaid" |
| I10 | Free `POST /payments` of kind salary/commission settles no bookings | kept for compatibility; the Pay wizard never uses it; the reconcile still balances money, and the UI says to use Pay. Bookings paid that way are settled afterwards with **Mark As Paid** (§7.15 A) |
| I11 | Partial commission payment loses booking attribution | not offered: pay fewer bookings; the difference of a full selection must be a reasoned bonus/deduction |
| I12 | Cash offset on invoices | unchanged (§7.13 D13): wallet credit keyed per payment; Finance gets the net; the invoice shows both |
| I13 | Pay terms (weekly off) change mid-month | effective-dated segments, per-day |
| I14 | Plan-covered wash with no amount | stays "Not Set", counted in the pending list, cannot be put on an invoice |

### 7.15 Cash from captains, "mark as already paid", and one booking's captain money (2026-11-24)

Founder asks: a commission shown **Unpaid** though the captain was paid; no way to say "the captain handed in the cash"; and one place on a booking to add / take money from the captain. Kept simple — three small things, no new screens to learn.

**A. Mark commission paid / unpaid (no money moves).** A plain payment (Advance Or Other, or anything before invoices existed) lowers dues but settles no booking, so the Commissions tab said Unpaid and the Pay wizard could offer the same bookings again (I10). `POST /payroll/captains/{id}/commissions/mark-paid {booking_ids? | month?, reason?}` settles each booking's remaining commission exactly like an invoice line does (`commission_settled_by.{captain}` guarded on its old value, in one transaction) but writes **no ledger row, no invoice, no Finance entry** — only `payroll_settlements` rows of `kind: "mark"` (key `mk:`). `…/mark-unpaid {booking_ids, reason}` reverses **only the by-hand part** (`kind: "unmark"`); money settled by an invoice stays paid. Reconcile adds the mark/unmark sum to the invoice-line sum, so the books still agree. Commission rows carry `marked_paise`; the Commissions tab warns when dues ≤ 0 yet rows are Unpaid (one-click "Mark Them As Paid"), and the Pay wizard's commission preview warns the same way. Only positive remainders are marked (a recovery line is left for an invoice).

**B. Cash received from a captain.** The captain's wallet (negative = cash he owes) already tracked cash taken at the door per booking (`captain_cash_collected`). New: `captain_cash_returned` per booking (rupees), a `captain_cash_receipts` collection (unique `key`; `kind` `received` | `pay_offset`; `allocations` per booking; `status` active/void) and `PayrollService.return_cash_in` — inside one transaction it moves the captain's wallet by `+amount` (key `cashrx:`), marks the oldest bookings' cash as handed in (or only one `booking_id`), and writes the receipt. Held per booking = `collected − returned`; `captain_cash_collected` and `captain_wallet_posted` are never touched, so a later booking re-settle can't undo a hand-over. More than he holds is refused (400); the same idempotency key lands once. **Undo** (`POST /payroll/cash-receipts/{id}/void`) puts it back. The pay-time **cash offset** (§7.13 D13) now uses the same helper (`kind pay_offset`, non-strict: whatever the bookings don't cover only moves the wallet) and voiding that invoice undoes the receipt, so "cash with captain" and the wallet always agree. Routes: `GET /captains/{id}/cash` (held, per-booking rows, recent receipts), `POST /captains/{id}/cash-received {amount_paise, booking_id?, note?, idempotency_key}`. Manager = own center, admin = any; audit `CAPTAIN_CASH_RECEIVED` / `CAPTAIN_CASH_RECEIPT_UNDONE`; the captain gets an in-app note (no WhatsApp).

**C. Captain money on one booking.** `GET /payroll/bookings/{id}/captain-money` returns the captain, his basis, the booking's commission row (with paid state), its cash (collected / handed in / held, receipts) and the bonus / deduction entries tied to it. The booking drawer (manager + admin) has a **Captain Money** button, and the admin's *Edit Booking* dialog has a **Captain Money** section, both rendering `CaptainMoneyPanel`: Set / Change Commission, Mark As Paid / Unpaid, Cash Received From Captain, **Add Money To Captain** (`bonus`) and **Take Money From Captain** (`deduction`) — the last two are the existing `POST /captains/{id}/adjustments` with a `booking_id`. Every button saves at once with its own reason.

**D. Salary screen simplified.** The Captain Pay dialog is now five tabs — Summary, Commissions, Payments, Attendance, Terms & Kit (invoices show on each payment; deposit & kit sit under Terms; old `tab=deposit` / `tab=invoices` links map to them). Summary opens with one number — **To Pay The Captain Now** — and one **Pay ₹X** button, then *Add Or Take Money*, *Give Advance Or Other*, the **Cash With Captain** card, and the month. *Finalize Month* is now "Add / Change This Month's Salary" inside the attendance card (paying a month still finalizes it). The Commissions "Rate" reads *Set By Hand* instead of 0 % for hand-set amounts.

Tests: `backend/tests/test_payroll_cash_marks.py` (mark paid/unpaid incl. no-money-moves, reconcile, scoping; cash received FIFO / idempotency / over-receipt / undo / one booking / offset+void; the per-booking view).

**E. Fix an entry, and see what makes up the amount (2026-12-08).** The ledger stays append-only, but an admin can now **Edit** or **Delete** a hand-made entry (bonus, deduction, allowance, commission extra / cut): `PUT /payroll/entries/{id}` `{amount_paise?, note?, reason}` and `POST /payroll/entries/{id}/delete {reason}` write a reversing row (same kind, opposite amount, `voids`, key `rev:{id}`) and, for an edit, a new row (`replaces`, key `new:{id}`) in ONE transaction; dues move by exactly the difference, the captain is told, the audit row keeps before / after. Payments are deleted with *Delete Payment* (the existing void; it un-settles invoice lines); a booking's commission is changed with *Edit* on that booking (the commission editor), never by deleting its row (the sync would re-post it). Entries that came from an invoice adjustment, a reversal or a salary accrual can't be edited here. The Payments tab shows replaced / deleted rows struck through and hides the reversing half. `GET /payroll/captains/{id}/owed` explains the single dues number: the bookings whose commission is not settled, plus "everything else" (advances, bonuses, deductions, salary) — `unsettled + other = dues`, no second calculation; the Summary shows it as *What Makes Up This Amount*. Commission postings now say what they are (`40% of ₹2,200`, `set by hand`, and `Booking BK… was edited — commission ₹1,100 → ₹1,101` for a later change), so a ₹1 row is explained. A completed plan wash done by a captain on commission whose posting is missing still appears on his board (Commissions tab and My Pay) as *Commission Not Set* so it can be set. Tests: `test_payroll_cash_marks.py` (entries, owed, notes), `test_payroll_plan_wash_board.py`.

### 7.16 Manager's extra amount, and what the confirmation message says (2026-11-27)

**Extra amount.** A manager booking for a customer (`POST /bookings/manager-quick`, body `ManagerQuickBookingRequest`) may add `extra_charge` (₹0–1,00,000, paise-rounded) and `extra_charge_note` (what it is for, ≤ 120 chars; dropped when there is no amount) for a request that isn't on the price list: the bill is **services (− discounts) + distance charge + extra**. It rides on the visit's paying car like the distance charge (`create_booking(extra_charge=…)`, `create_booking_group` → paying car), is stored as `extra_charge` / `extra_charge_note` inside `total_amount`, counts in the platform earning and the commission base, and is shown in the price breakup (`bill.extra` → "Extra — Engine bay cleaning"). Later edits work on totals as deltas, and the address/distance re-price adds `extra_charge` back, so it persists. `POST /bookings/quote` honours `extra_charge` for staff only (ignored for customers / anonymous / log mode); the public `/bookings/quick` never reads it. The manager's wizard (QuickBookFlow, manager mode, not Log A Done Job) has an "Extra Amount (₹, Optional)" field (+ "What Is It For?") above the note, a bill row, and the audit row records both. Tests: `test_manager_extra_amount.py`.

**Confirmation message.** `booking_confirmed` now points at `blussit_booking_confirmed_v6` — the v5 text plus `🔑 Service code: {{6}}` and `💰 Total: ₹{{7}}` (`wa_params` = services, reference, date, slot, vehicle, code, total; visit total for a multi-car visit). **Meta must approve v6** (Admin → WhatsApp → Templates → Submit): the earlier `Code: {{n}}` wording was rejected as INCORRECT_CATEGORY, and if v6 is rejected too the system bumps to the next version and keeps sending v5 (no code / total) in the meantime (`EVENT_TEMPLATE_FALLBACKS`). The in-app text and the free-text fallback already say "Total ₹… Your service code is …". The manager's success toast shows the code.

**The service code always goes out (2026-12-14).** If the only approved confirmation template has no line for the code (v5), `NotificationService` sends the generic update template first, whose text carries the whole message including the code, and uses the short template only if that is refused (`MUST_CARRY` in `notification_service.py`). So until Meta approves v6/v7 the customer gets the plain update message (no View Booking button), with the code.

### 7.17 Society Features switch — society on permanent sleep until the admin wakes it (2026-11-27)

Founder: the society product is unused and its background jobs cost cloud money, so it is **off by default**; customers can only *ask* for a society plan, and the admin switches society on when one is agreed.

* **Switch.** Admin setting `platform_features.society_enabled` (collection `settings`, written through `SettingRepository` so `settings_history` shows who flipped it; audit `SOCIETY_FEATURES_ON` / `_OFF`). No document = **off**. `society_switch.society_enabled(db)` is cached per process for 30 s and **fails closed** (any read error = off). `PUT /admin/features/society {enabled}` (admin only; builds the society indexes on switch-on); public `GET /features` → `{society_enabled}` is what the apps read (`useSocietyEnabled`).
* **Asleep when off.** The worker's two society jobs (`society attendance alerts`, `society schedule`) are skipped before they run — the flag read (one cached query per 30 s) is the only society database work. Every society router (`/societies`, `/society-enrollments`, `/society-plans`, `/society-schedule`, `/society-forms`, `/society-issues`) carries the `society_must_be_on` dependency and answers **403 `SOCIETY_OFF`**. Nothing is deleted or migrated; switching on restores everything. Left running on purpose: paying an already-created society payment link / order (money in flight), redeeming an existing society pass for a booking, revenue figures in reports, boot index builds (one-off, idempotent).
* **The request path stays open.** The landing page's "bring Blussit to our society" request (`POST /society-leads`, rate-limited 6/min, deduped per phone + society for 24 h, routed by pincode) is the customer's way in. It now carries `seen_at` and is the fourth admin inbox section **`society_requests`** (red dot in the sidebar via `/admin/nav-badges`, live `inbox` ping, a repeat ask lights it again, `POST /admin/inbox/society_requests/seen`, boot backfill leaves untriaged `new` requests unseen). The admin's **Society Requests** page (Customer Care group, `/admin/society-requests`) holds the request list ("Mark Contacted" / status) **and the On / Off switch** with a one-line cost explanation.
* **UI while off.** Admin: the Societies / Planner / Schedule Settings / Society Plans menu items and routes disappear (routes show a "Society Features Are Off" note via `SocietyGate`); Manager: the same three; Customer: no My Society row on Profile, no "Open My Society" buttons (a society pass still books normally), no "Society Plan Issue"; Captain: no society blocks on Today. Switch on and they all return.
* Tests: `backend/tests/test_society_switch.py`. The test suite itself runs with the switch ON (`tests/conftest.py`), because the society suites test the society product.

## 8. Frontend (blussit.com)

### 8.1 Stack and build

React 19 + TypeScript + Vite (rolldown), React Router 7, TanStack Query 5
(server state; no Redux), axios, react-hook-form + zod, Tailwind 4,
framer-motion, Leaflet/OpenStreetMap + Google Maps, react-helmet-async.
`npm run build` = sitemap → `tsc -b` → `vite build` → **prerender**:
- **Every service page retired too (2026-12-15, same day, founder's explicit call after the above):** `/services`, `/services/jet-wash`, `/services/star-wash`, `/services/waterless-car-wash`, `/services/car-deep-cleaning`, `/services/bike-wash` and `/services/add-ons` are gone the same way `/doorstep-car-wash-indore` was — 301 redirected (this time to `/#services`, landing right on the home page's own Services section rather than its top) — on the explicit, confirmed decision that the home page should be the only page Google can ever show for a wash-related search, full stop, even at the cost of each service's own long-tail search traffic ("jet wash price Indore" and the like no longer have a dedicated page to rank with — a real, known trade-off, not an oversight). `ServicesPage.tsx`, `ServiceDetailPage.tsx`, `AddOnsPage.tsx` deleted, along with everything that only existed to feed them: `src/seo/content.ts`'s `ServiceContent`/`SERVICES`/`serviceBySlug`/`HOW_IT_WORKS`, all of `src/seo/useLiveServices.ts`, and `prerender/entry.tsx`'s `SERVICE_PATHS` export plus the build-time check in `scripts/prerender.mjs` that every service slug has a `pages.json` entry (nothing left to check). Every internal link that pointed at one of these — navbar (already anchor-based, untouched), footer (was seven links, one per service, specifically "so search engines... find and rank each service page" per its own old comment — now one "All Services" link to `/#services`), two body links in the pages that survive — now points at `/#services` instead. `PageSeo.tsx`'s `HOME_NAV`/`SiteNavigationElement` list shrinks to exactly two entries, Services and Products — the two pillars this business actually has, matching a Flipkart-style brand search result (one listing, "Services" and "Products" as its sitelinks) the founder asked for directly. `/products` picked up the sitemap priority (now 0.8, was 0.6) and title/description ("pan India" delivery, explicitly distinct from the Indore-only wash service) to match being the second pillar. The brand-misspellings line ("Blussit is spelled B-L-U-S-S-I-T...") that used to live only on the now-deleted Indore page moved to the footer, which renders on every page, so it isn't lost along with that page.
- **Search self-competition fixed (2026-12-15):** `/doorstep-car-wash-indore` (`IndoreCarWashPage.tsx`) was near-duplicate homepage content — same services list, how-it-works, FAQs, "why Blussit" — built as its own page specifically to rank for "doorstep car wash in Indore", which instead meant THREE pages (`/`, this one, and `/services/jet-wash`, whose own title also said "Doorstep Car Wash") all competing for the identical phrase, and Google choosing whichever of the three it judged best — not necessarily the homepage. Retired: 301 redirected to `/` (`vercel.json`'s `redirects`, checked before `rewrites`; a client-side `<Navigate>` is the local-dev/defence-in-depth fallback since `vercel.json` doesn't apply there), dropped from `pages.json`/the sitemap/the prerender route list, `IndoreCarWashPage.tsx` and its now-orphaned `INDORE_FAQS` deleted, its three internal links (two body links, one footer link) repointed straight at `/` — reinforcing the homepage for that exact phrase instead of a page about to disappear. `/services/jet-wash`'s title dropped its own "Doorstep Car Wash" wording (kept "Jet Wash", "Indore" — its own real, narrow intent) so it stops being the second page shadowing the homepage. The homepage also gained `Organization`/`WebSite`/`SiteNavigationElement` JSON-LD (`PageSeo.tsx`'s `HomeJsonLd`, home page only) listing Services, Deep Cleaning, Polish & Add-Ons, Car Care Products and Monthly Plans — the documented signal for which sitelinks (the extra links Google sometimes shows under a search result) to treat as the site's main sections; Google still chooses the page and the exact sitelinks itself from this plus real click data, so this maximises the odds rather than guaranteeing a specific result.
- **SEO additions (2026-10-30):** `/services/add-ons` (`pages/public/seo/AddOnsPage.tsx`, car/bike polish, windshield cleaner refill, engine wash, rat spray — live names/prices from the catalogue, copy map keyed by add-on slug; an add-on with no copy entry is not listed) is a normal pages.json route + footer link; `public/llms.txt` summarises the business and key pages for AI crawlers (no prices — they vary by car type); `<html lang="en-IN">`; "home car services" / interior-and-exterior wording added to the services hub and the Indore FAQ (`INDORE_FAQS`). Keyword map: docs/SEO_KEYWORDS.md.

- `scripts/prerender.mjs` + `src/prerender/entry.tsx` render every public
  route in `src/seo/pages.json` (`/`, `/plans`, `/book`, `/products`, the
  four policy pages, `/plans/monthly`, `/plans/society` — the individual
  `/services/*` pages this list once included were retired 2026-12-15) to
  static HTML with the live catalogue fetched at build time; the React
  Query cache is dehydrated into `window.__BLUSSIT_QUERIES__` so the browser
  starts from the same data. `/` → `dist/index.html`, others →
  `dist/_pages/<route>.html`; the plain app shell → `dist/spa.html`.
- `vercel.json`: rewrites public URLs to `/_pages/*.html` and
  `/app|admin|manager|captain/*`, `/login`, `/forgot-password`,
  `/thank-you`, `/society/:token` to `/spa.html`; `/about` → `/`; security
  headers (DENY framing, nosniff, HSTS, Permissions-Policy allowing camera and
  geolocation on our own origin), **CSP in Report-Only**, immutable
  `/assets/*`, 7-day images.
- The build refuses to run without `VITE_API_BASE_URL`, and a Vercel
  **preview** build refuses to point at `api.blussit.com` (unless
  `ALLOW_PREVIEW_PROD_API=1`).

SEO details: [SEO_AUDIT_2026-10-06.md](SEO_AUDIT_2026-10-06.md).

### 8.2 Structure and routing

`src/App.tsx` (QueryClient → Auth → Toast → Confirm providers) holds every
route; authenticated pages are lazy-loaded.

| Area | URLs | Guard |
|---|---|---|
| Public | `/` (includes the Services section), `/plans`, policy pages, `/book`, `/products`, `/thank-you`, `/society/:token` | none |
| Auth | `/login`, `/forgot-password` | guest only (logged-in users go to their home) |
| Customer app | `/app/*` (home, book, bookings + detail (Edit Booking sheet → PATCH /bookings/{id} or /group/{gid} with expected_total; cancel shows the cancellation-charge-preview wallet effect first; amount due + Pay Now), garage, addresses, subscriptions — incl. custom-plan carts; car-bound passes (custom-plan cars and monthly passes bought for one car) book through the "Book A Plan Wash" sheet with vehicle_id + subscription_id on the quick-booking line, since the server never auto-applies a car-bound pass to a by-type booking; the edit sheet previews with PATCH dry_run, `/app/wallet` (balance + ledger; WhatsApp wallet messages link here), offers, support, profile, settings, `/app/society/:token`) | customer |
| Captain | `/captain/*` (today, jobs, job, societies, attendance, earnings, profile; English/Hindi) | captain |
| Manager | `/manager/*` (dashboard, queue, new booking, log job, captains, sell plan, custom plans, subscribers, charges, societies + planner, complaints, reviews, inventory) | manager |
| Admin | `/admin/*` (dashboard, bookings, users, services, vehicle types, combos, plans, purchased plans, custom plans (view + Renew Plan / Refund Car, and finishing a renewal), society plans/societies/planner, coupons (+ `/admin/coupons/bundles`: bundle list, import, bundle detail), pricing, slot capacity, centers, zones, holidays, homepage, charges + wallet payouts, complaints, reviews, contact messages, coverage leads, plan enquiries, WhatsApp, audit logs) | admin |

**Admin sidebar (2026-11-23).** `components/layout/SidebarNav.tsx` renders a
list of `NavEntry` = plain `NavItem` (label, to, icon, `badge` count or `dot`)
or `NavGroup` (a collapsible dropdown of items). The admin shell
(`pages/admin/AdminLayout.tsx`) keeps **Dashboard, WhatsApp, Bookings** on top as
plain links and puts every other page — each exactly once — in a group:
Plans & Societies, Money, Operations, People, Customer Care, Website, System.
A group is a `button` with `aria-expanded` / `aria-controls`; open state is kept
per role in `localStorage` (`admin_nav_groups:{role}`, every access in
try/catch); the group holding the current route opens by itself; it works in the
mobile drawer (same `aside`); a group shows the summed count or a red dot while
any link in it has one, also when collapsed. The manager shell still passes a
flat `NavItem[]`. Red dots: `GET /admin/nav-badges` (admin only; counts of NEW =
`seen_at` null rows of `contact_messages`, `plan_enquiries`, `coverage_leads`, `society_leads` (§7.17),
cached 15 s per instance in the `admin_nav` report-cache namespace, which every
admin-feed ping expires on every instance; indexed on `seen_at`). A new public
contact message / custom-plan request / coverage request (a repeat request from
the same phone is new again) writes `seen_at: null`, then
`services/admin_inbox_service.announce` expires the cache and sends
`ws_manager.notify_changed("inbox", section=…)` on `admin:live`; the client's
new `inbox` kind refetches `admin-nav-badges` and the three lists
(`hooks/useLiveRefresh.ts`); the sidebar query also refetches on window focus and
every 30 s. Opening one of the three pages marks the rows it shows as seen
(`POST /admin/inbox/{contact_messages|plan_enquiries|coverage_requests|society_requests}/seen`
with `{ids}`, or no body = all), rows stay marked "New" (bold + pill) for that
visit (`hooks/useInboxSeen.ts`), "Mark All As Read" clears all pages; setting a
custom-plan request's status also marks it seen. A boot task
(`backfill_inbox_seen`) marks rows that predate `seen_at` as seen, except
untriaged (`status: new`) plan requests.

This round's staff/customer screens (2026-10-07/08): custom plan Renew Plan /
Refund Car (manager + admin, `components/manager/CustomPlanCard` +
`RefundCarDialog`; the renewal builder previews with `renewal_of`), card
headers count only cars still on the plan and show "₹X Paid · ₹Y Refunded"
(`lib/customPlanTotals.ts`, customer and staff alike), payback dialog
(`components/shared/PaybackDialog`; rows read the server's `reason_label`),
tip method (cash / online), wallet "Other Center" rows, and "Last Booking
Day: 6 Nov 2026" wording on every pass view — customer app, society hub
(`/app/society/:token`), staff society detail and the extend toast
(`components/customer/passDates.ts`).

`ProtectedRoute` sends anonymous users to `/login` and wrong roles to `/`.
`src/api/*` has one module per backend domain; `src/types/index.ts` mirrors
backend shapes. Request timeout 30 s (uploads 120 s).

**Admin content and society settings (2026-10-29):** `/admin/website-content` manages website Reviews (testimonials: name, 1–5 stars, comment, photo, show/hide, order) and FAQs (question/answer, show/hide, order, "Import Built-In FAQs"). Landing Reviews and FAQs are fetched live (public cache ≤ 30 s); prerender also fetches `public-faqs`/`public-testimonials` at build; the landing FAQ falls back to `data/faqs.ts` when none are showing (hiding every FAQ shows the built-in list). The Services page keeps its own 4 fixed answers. Limits live in `content_schema.py` (FAQ question 5–200, answer 5–1500; review name 2–80, comment 5–600; photo link http(s) or `/uploads/`); only admins write; edits are audited with before/after. `/admin/society-schedule-settings` (editable) and `/manager/society-schedule-settings` (read-only) show the global society schedule settings (`society_settings` doc `_id: "schedule"`: `generate_days_ahead` 1–5 capped at `max_advance_days - 1`, `default_washes_per_captain` 1–20); only admin PUTs, with an audited before/after.

### 8.3 Realtime

(Captain **Unblock** (§7.10) pings `user:{captain}` and `admin:live`, and each unlocked / resolved booking announces itself through `_broadcast_booking_changed` as usual; a far cash / add-on step that raises the red location warning broadcasts the booking too.)

`lib/socket.ts` opens one shared socket to `wss://api.blussit.com/api/v1/ws?token=…`
only while a screen subscribes (`useLiveChannel`), reconnects with backoff,
refreshes a near-expiry token, pauses in hidden tabs. Channels (authorised
server-side in `ws_routes.py:_authorize_channel`, ≤ 50 per socket, ≤ 20 open
sockets per account per instance → close code 4429, frames ≤ 64 KiB via
`uvicorn --ws-max-size 65536`):

| Channel | Used by | Who may subscribe |
|---|---|---|
| `user:{id}` | all four portals (customer, captain, manager, admin shells) via `hooks/useLiveRefresh` | that user only |
| `admin:live` | admin dashboards / lists | admin only — every booking, plan and payment change across all centers |
| `center-bookings:{center}` | manager queue | admin, that center's manager |
| `slots:{center}:{date}` | slot pickers | any logged-in user (only this exact shape: 24-hex center id + `YYYY-MM-DD`) |
| `booking:{id}` | customer booking detail | admin, its customer, its captain, that center's manager |
| `captain-location:{captain}` | live captain map | admin, the captain, that center's manager |

`user:{id}` pings carry a `kind` (booking, plan, wallet, payment, notification; no kind = booking) so a screen refreshes only what changed. One backend funnel, `ws_manager.notify_changed(kind, users, center_id)`, serves non-booking changes: plans (`UserSubscriptionRepository` create/update), wallet (`CustomerWalletService.post`), payments (`MoneyService.after_payment`, the settle functions), the bell (`NotificationService.notify`); a write inside a transaction is announced only after commit. `center-bookings:{center}` also carries plan, wallet and payment pings for that center's manager. Every `admin:live` event, on every instance (via the relay), expires the "analytics" and "kpi" report caches (at most once per 3 s, trailing) so a ping is never answered by a 60 s-old aggregate.

Frontend: `useLiveRefresh` is mounted once per shell, debounces 500 ms (max 3 s), waits while the tab is hidden, refreshes everything after 60 s away or after a socket re-ack, and throttles heavy aggregates (kpi, manager-dashboard, collections) to once per 10 s. Separately `onApiWrite` in `lib/api-client.ts` refreshes the live keys after every successful write (and after a 409/404/410 "changed under you"). Customers now hold one shared socket while the app is open — budget socket capacity for that (cap stays 20 per account). Known gaps: no optimistic UI (actor sees the change after ~0.5 s refetch), bulk status sweeps only ping if they go through `BookingService` or send a notification, the bot's payment-method change sends no ping.

**Every booking-changing step announces itself** (`BookingService._broadcast_booking_changed`
→ `booking:{id}`, `center-bookings:{center}`, `user:{customer}`, `user:{captain}`,
`admin:live`). The audit of 2026-11-24 found `verify_vehicle` (the arrival step)
was the only captain step that never pinged — a manager's queue and drawer
read "captain on the way" until some other ping or the 60 s poll; fixed, along
with a ping on every wrong-code try (the drawer shows the count), and
`tests/test_location_warning.py` parametrises over every captain / manager step
(`test_every_booking_step_pings_…`) and over the booking write routes
(`test_every_state_changing_booking_route_is_accounted_for` — a new POST/PATCH
route fails until someone decides it pings). Frontend: `captain-perf` /
`captain-live-position` joined the booking refresh set, and the booking drawer
re-reads a live (assigned / on the way / in service) booking every 20 s on top
of the pings.

Messages are "something changed — refetch" pings (captain location carries
coordinates). Everything authoritative comes from REST; screens also poll.

### 8.4 Browser integrations

Razorpay checkout (`lib/razorpay.ts`, orders and auto-pay mandates), Google
Maps Places/markers (browser key served by the API; falls back to manual
address entry), Leaflet + Nominatim (map picker, live captain map), Google
Sign-In (client id from `GET /auth/google-config`), MSG91 OTP widget
(`lib/otpWidget.ts`, falls back to backend OTP), GA4 (gtag, loaded 2.5 s after
page load), Meta Pixel (`lib/metaPixel.ts`, only on the blussit.com host;
Purchase counted once). No service worker / PWA manifest yet. Frontend env
vars: `VITE_API_BASE_URL`, `VITE_WHATSAPP_NUMBER`, `VITE_CALL_NUMBER`,
`VITE_DEV_OTP_HINT` (all public — never secrets).


---

## 9. External services

| Service | Used for | Where | Failure isolation |
|---|---|---|---|
| **MongoDB Atlas** (replica set) | all data; transactions; change streams | `core/database.py` (pool 30/instance, 5 s server selection, 60 s socket timeout) | readiness 503; requests fail fast |
| **Razorpay** | one-time orders (checkout modal), payment links (WhatsApp, captain QR), subscriptions/mandates (auto-pay), refunds tracking, webhooks | `services/payment_service.py` (sync SDK on a separate thread pool with its own timeouts, PERF-02) | three settle paths + reconciliation sweeps; gateway outages pause sweeps, never double-settle |
| **Meta WhatsApp Cloud API** | OTPs, booking/plan notifications (templates), bot conversations, CRM inbox, template submission + sync, delivery statuses | `services/whatsapp_service.py`, `whatsapp_bot_service.py`, `whatsapp_crm_service.py`, `notification_service.py` | durable queue + retries + dead letters; 401/403 classified as configuration errors (`failure: auth`) |
| **MSG91** | OTP widget (browser) + token verification; SMS OTP fallback | `msg91_widget_service.py`, `sms_service.py` | 503 `Msg91Unavailable`; WhatsApp is the first channel |
| **Google** | Routes API (road distance → travel charge, ETA; every answer cached in `road_distance_cache`, keys snapped to ~110 m: charge km + store→customer ETA are traffic-unaware and kept 30 days, the live captain→customer / dispatcher ETA is traffic-aware and kept 2 min so a polling drawer reuses one call; fallbacks 2–10 min), Maps JS in the browser (`reverseGeocode` caches per ~11 m cell for the tab session and de-dupes concurrent lookups), Sign-In (ID token check) | `route_service.py`, `google_auth_service.py`, frontend `lib/googleMaps.ts` | distance falls back; maps fall back to manual entry |
| **Cloudflare R2** | public bucket: job photos (public URLs); private bucket: KYC/identity documents (served only through `GET /api/v1/uploads/document/{key}` with authorisation) | `core/storage.py` (signed S3 requests, magic-byte checks, 8 MB) | 503 `STORAGE_UNAVAILABLE` (retryable) |
| **Vercel** | hosts the website (static + SPA) | `frontend/vercel.json` | independent of the API |
| **GA4, Meta Pixel** | analytics / ads attribution (browser only; Pixel also on the payment-link result page) | `index.html`, `lib/metaPixel.ts` | — |
| **Sentry** (optional) | error tracking hook | `core/logging_setup.py:init_error_tracking` | off unless `SENTRY_DSN` + `sentry-sdk` |

Outbound HTTP uses one pooled `httpx` client per integration
(`core/http_client.py`, 20 connections, ≤ 5 s connect, per-integration read
timeouts: Meta 10–30 s, Routes 6 s, MSG91 10 s, R2 60 s).


---

## 10. Deployment

Full runbook: [DEPLOYMENT.md](../DEPLOYMENT.md). In short:

- **Backend:** `scripts/deploy-gcp.sh` validates `backend/.env.production`
  with the app's own validator (once per RUN_MODE), stores secrets in Secret
  Manager, builds **one** image (`gcloud builds submit`, Artifact Registry
  `cloud-run-source-deploy/blussit-backend:<time>-<sha>`), deploys
  **`blussit-worker`** (`RUN_MODE=worker`, min = max = 1, CPU always on,
  internal ingress, no public invoke, startup probe `/api/ready`, liveness
  `/api/health`), waits for it to be ready, then deploys **`blussit-api`**
  (`RUN_MODE=api`, public, 1–10 instances, concurrency 250, 3600 s timeout
  for websockets, 1 GiB, CPU always on, startup probe `/api/ready`) and
  checks `https://…/api/ready`. `--dry-run` prints both commands; `--only
  api|worker` deploys one; `DEPLOY_IMAGE=` redeploys a known image.
- **Domain:** `api.blussit.com` → `blussit-api` (Cloud Run domain mapping,
  DNS-only — not proxied). The worker has no public URL.
- **Rollback:** per service (`gcloud run services update-traffic … --to-revisions=REV=100`)
  or redeploy a known image. Emergency: `RUN_MODE=all` on the API runs
  everything in one service.
- **Frontend:** Vercel builds `frontend/` on push (`VITE_API_BASE_URL` per
  environment; previews need a non-production API).
- **Local:** `scripts/dev.sh up` (Mongo replica set in docker on :27099,
  backend with `RUN_MODE=all`, website on :5173; OTP 123456).

**Failure independence.** Worker down → customers still book and pay (verify
+ webhook settle payments); reminders, expiries, reconciliation, retries and
template sync pause and catch up on return. API down → the worker keeps
sweeping. Two workers → the lease lets one sweep. A bad revision of either
never receives traffic (startup probe) and the deploy stops before the API if
the worker fails.

## 11. Scalability

| Concern | Today | Limit / recommendation |
|---|---|---|
| API instances | stateless; 1–10 (`CLOUD_RUN_MAX_INSTANCES`), 80 concurrent requests each (`CLOUD_RUN_CONCURRENCY`) | raise freely within the Mongo budget below |
| Mongo connections | 30 per instance (`maxPoolSize`, URI can override); timeouts set | `(API max + 1 worker) × 30 × 2` (deploy overlap) ≤ Atlas cap: 10 instances → 660; M10 allows 1,500, M0/M2/M5 500 |
| Websocket fan-out | `ws_events` + change stream on every instance (PERF-01 fixed) | one change-stream cursor per instance; TTL 300 s keeps it small |
| Rate limits | in memory **per API instance** (`core/rate_limit.py`) | N instances = up to N× a limit; OTP/login/coupon/money caps are database-backed (coupon-code guessing: §7.11). Add a shared store (Redis/Memorystore) if abuse appears |
| Background work | one worker, lease single-flight, per-pass (70 s) and per-sweep (15 s / 60 s hard) budgets | backlog spills to the next pass by design; split a heavy sweep out, or shard by center, if a sweep regularly hits its budget |
| Capacity correctness | guarded counters + seat ownership + unique indexes in transactions | verified with 100 concurrent buyers for 5 seats |
| Outbound APIs | pooled clients, timeouts, Razorpay on its own thread pool, WhatsApp via durable queue | Meta/Razorpay/R2 outages degrade one feature, not the API |
| Heavy reads | KPI/report caching (`report_cache.py`), bounded list queries, covered indexes | admin KPIs over very long ranges are the heaviest queries |

## 12. Observability

- **Logs:** JSON lines in production (`LOG_FORMAT`; severity, message,
  `request_id`, Cloud Trace link via `GOOGLE_CLOUD_PROJECT`), plain text
  locally. A logging filter masks phone numbers (last 4 digits), OTPs,
  passwords, tokens (incl. the websocket `?token=`), hashes and URI passwords
  on **every** record. Uvicorn access logs are off.
- **Request ids:** `X-Request-ID` accepted or generated, returned on every
  response (413/500/CORS included) and attached to every log line.
- **Health/readiness:** `/api/health` (liveness, loop health, `mode`),
  `/api/ready` (database + critical indexes, `mode`).
- **Business signals in logs:** seat-counter drift (ERROR, daily), sweep
  timeouts, lease errors, WhatsApp dead letters, `paid_attention` payments,
  `LOOP_DEAD`. Admin screens: WhatsApp delivery health, payments needing
  attention, charges, audit log.
- **Alerts / error tracking:** to set up in Cloud Monitoring on the JSON logs;
  Sentry hook ready (`SENTRY_DSN`).

## 13. Security model

- **Edge:** HTTPS only (HSTS), CORS limited to the site origins, body caps
  (413), per-IP rate limits (trusting only Cloud Run's appended
  `X-Forwarded-For` entry), `X-Robots-Tag: noindex` on the API, no API docs in
  production, uploads served inert (`default-src 'none'; sandbox`).
- **Identity:** short access tokens, rotating single-use refresh tokens with
  family revocation, `token_version` revocation, account status enforced on
  every request, role/center re-read from the database, OTP purpose binding
  and caps, single-use widget tokens, staff phone proof before self-reset,
  per-device login throttle (no account-wide lockout), constant-cost login,
  OTP holds + platform message budget, no account enumeration (§5).
- **Authorisation:** role guards on every route; center scoping for managers
  and captains (`core/authz.py`); customer scope (404 outside it); captain
  steps re-check center and assignment; customer booking reads (detail,
  list, edit result, own cancel) hide earnings and captain-wallet
  bookkeeping (`_CUSTOMER_HIDDEN_FIELDS`); captain reads hide
  `platform_earning` and the service code; KYC numbers masked for managers;
  private documents only through the authorised download route.
- **Money:** amounts always computed server-side (quote = create);
  `expected_total` / `PRICE_CHANGED`; Razorpay signature + fetch/capture;
  webhook HMAC + event de-dup; settle-once claims; unique Razorpay ids;
  idempotent ledgers; live keys enforced in production.
- **Webhooks:** Razorpay HMAC (`RAZORPAY_WEBHOOK_SECRET`), Meta
  `X-Hub-Signature-256` (`WHATSAPP_APP_SECRET`, fail closed).
- **Secrets:** only in Secret Manager / the local git-ignored env file; the
  deploy refuses tracked env files and any upload containing one
  (`.gcloudignore`); production refuses default/short JWT secrets, test keys,
  local databases and dev tools. The worker is not reachable from the
  internet.
- **Audit:** every staff/admin change in `audit_logs` (actor, before/after).
- Repository hygiene and the historic data exposure: see
  [SECURITY_REPO_CLEANUP.md](SECURITY_REPO_CLEANUP.md).
- **2026-10-28 red-team pass** (local dev stack only, see change log):
  confirmed-safe under live attack — role/center always re-read from the
  database (a JWT with an edited `role` or `alg: none` is rejected), OTP
  single-use under a parallel-verify race (atomic increment + delete),
  Razorpay/WhatsApp webhooks fail closed with no secret outside `development`,
  `/admin/finance/*` is admin-only with CSV formula-injection neutralised,
  `/crm/customers` and `/users` give a manager only customers their own
  center has served and never coordinates, mass-assignment fields
  (`role`, `total_amount`, `is_deleted`, …) are silently dropped by every
  write schema, uploads are sniffed by magic bytes (no SVG, 8 MB cap) and
  KYC downloads check an ownership record, plan/wallet double-spend races
  are closed by atomic ledger writes. One real gap (RT-01, the recycle-bin restore skipping the
  holiday check) was fixed in pass 2 below. Known, already-documented limitation unchanged: rate limits are
  per-instance (`core/rate_limit.py`), so N Cloud Run instances allow
  roughly N× one instance's limit.
- **2026-10-28 red-team pass 2** (live, local stack only; two centers, two
  managers/captains, three customers):
  - *Role x endpoint matrix* — all 412 route-methods of the router table
    called as anonymous, customer A, customer B, captain 1/2, manager 1/2 and
    admin (plus reverse-direction calls with center-2 ids): ~4,380 calls,
    **0 routes reachable by a role they should not be, 0 responses carrying
    another party's data, 0 private data without auth**; the only 500 was a
    dev-only artefact (`LogWhatsAppProvider` has no `create_template`).
    Targeted cross-party attacks with real bodies (edit / cancel / assign /
    photo / delete / restore / complaint reply / address / vehicle / center
    edit) from customer B, customer C, captain 2, manager 2 and an unassigned
    captain 1 changed nothing.
  - *Webhooks* — Razorpay: no / empty / wrong-secret / other-body signature
    -> 400 and nothing changes; a valid signature settles ONCE (12 parallel
    deliveries with distinct event ids -> one settlement; the amount comes
    from our own order row, never the payload); a second distinct payment on
    a paid order is credited to the wallet. Meta: no / bad / sha1 /
    unprefixed / empty signature -> 403; handshake with a wrong token or mode
    -> 403.
  - *WebSockets* — nobody can subscribe to another party's `booking:`,
    `user:`, `captain-location:` or `center-bookings:` channel; expired,
    tampered, role-edited and `alg: none` tokens close 4401. **Hardened:**
    `slots:*` accepts only the real shape, one account may hold 20 sockets
    (close 4429), uvicorn frame cap 64 KiB.
  - *Races* (parallel on the local API): last capacity seat (10 -> 1), coupon
    total limit (10 -> 1), per-user coupon (4 -> 1), wallet credit vs 8
    bookings (never overspent), same OTP twice (1 of 8), parallel register
    (1 of 8), `extend_pass` beyond the 10-day cap (1 of 6), finance void (1 of
    8), booking cancel (1 of 6): no double success.
  - *Rate limiting* — the limiter keys on the socket peer, or on the
    `X-Forwarded-For` entry at `-TRUSTED_PROXY_COUNT` when `TRUST_PROXY_HEADERS`
    is on; `Forwarded`, `X-Real-IP`, `CF-Connecting-IP`, `True-Client-IP` are
    never read, and client-supplied left-hand entries are ignored when a proxy
    appends the real IP. **Cloud Run setting:** `TRUST_PROXY_HEADERS=true`,
    `TRUSTED_PROXY_COUNT=1` (the Google front end appends one entry; `2` lets a
    client pick its own bucket and now needs `ALLOW_PROXY_COUNT_GT_1=true`; `0`
    with trust on is refused at boot (and trusts nothing at runtime) instead of
    behaving as `1`; never start uvicorn with `--forwarded-allow-ips=*`).
  - *Dependencies* — nothing exploitable in this deployment; `certifi` bumped
    to 2026.10.19 (revoked CA root). starlette/fastapi, motor+pymongo,
    axios/zod/follow-redirects bumps are recommended in a normal release.
  - *Open items closed 2026-10-28 (auth hardening, §5):* per-account login
    lockout → per (account + device + IP) throttle; anonymous enumeration
    (`new_account`, forgot-password 404/400, staff
    numbers) → identical answers; OTP flooding → 60 s per phone with the same
    code re-sent, escalating source holds, per-phone reserve and a platform
    budget. Still open: the git history of `main` still holds the 2026-10-06
    dev DB dump and dev logs (see
    [SECURITY_REPO_CLEANUP.md](SECURITY_REPO_CLEANUP.md), still to do).

- **2026-10-29 booking-money red-team** (live, local stack; two centers, two
  managers / captains, customers, admin; scripts kept with the build notes):
  *confirmed-safe* — every discount / admin-edit / adjustments route refuses a
  customer, captain, anonymous caller and another center's manager (404, no
  existence leak on the new routes); `extra="forbid"` bodies turn mass assignment
  (`total_amount`, `amount_paid`, `platform_earning`, `captain_earning`, `status`
  on a discount, `center_id`, `customer_id`) into 422 and the older PATCH/POST
  bodies ignore them (state diffed in the database); NaN / Infinity / negative /
  paise / string / boolean / overflow discounts and percents (>100, <0) are 422,
  a 100% percent never takes the total below ₹0; 40 parallel different discounts
  leave one consistent state (contiguous `seq`, chained before/after,
  `platform + captain = total`); discount, undo, raise, cancel returns exactly what
  was paid and no more (also racing a cancel); a completed booking cannot be
  edited, cancelled, moved, tipped or discounted by a manager, captain or customer;
  stale `expected_version` is 409; reschedule into a holiday, a full slot, the
  past, beyond the window or a fake slot is refused for managers and admins; JWTs
  with an edited role, `alg: none`, empty signature, suspended account or old
  `token_version` are 401 and the role is re-read from the database; no CORS
  reflection, no auth cookies (no CSRF surface), the payment link callback does not
  reflect input, no open redirects, no user-supplied URL is ever fetched (no SSRF),
  forged `/payments/verify` and unsigned webhooks fail, websocket channels of other
  parties refuse, SVG / HTML / spoofed / oversize uploads are refused, search
  strings are `re.escape`d, page sizes are capped (422), React renders every
  stored string as text (no `dangerouslySetInnerHTML` except static JSON-LD), and
  the only CSV export (finance) neutralises formulas. *Fixed:* (1) the admin edit
  created the customer's saved address inside its transaction and hung until the
  lock timed out (found live; regression test asserts it finishes at once); (2)
  `payments[]` / `payment_keys[]` (internal keys, who recorded each payment) were
  in the customer's and captain's booking reads; (3) string amounts such as
  "٣٠" or "1e3" were parsed by `float()` — only plain ASCII digits are accepted;
  (4) a booking could be rescheduled without limit — now 8 per booking per hour;
  (5) a staff account could change money on unlimited bookings — now 60 per 5
  minutes (120 for admin edits). *Reported:* a compromised admin session can still
  move free money (`PATCH /admin/bookings` payment corrections beyond the total
  and the existing `wallet/adjust`) — both are audited, throttled and notify the
  center; a second-person approval or a daily cap is a founder decision. The old
  403 (not 404) for another center's manager on the older booking routes still
  confirms an id exists (ObjectIds are not enumerable). Online payment settlement
  is recorded in `payment_orders`, not `audit_logs`.

## 14. Testing

- **Backend:** pytest + pytest-asyncio + httpx `ASGITransport`, against a
  **local replica-set Mongo** (never Atlas — `backend/.env` may point at
  production). One database per run, dropped and seeded at session start
  (`tests/conftest.py` pins WhatsApp to `log`, Razorpay to fake test keys, and
  turns Google off). Run from `backend/`:

  ```bash
  MONGO_URI="mongodb://127.0.0.1:27099/?replicaSet=rs0&directConnection=true" \
  TEST_MONGO_DB_NAME=my_test_db .venv/bin/python -m pytest -q -p no:warnings tests/<files>
  ```

  (or `scripts/dev.sh test`). Never `source` an env file to get `MONGO_URI`.
  Conventions: `test_fix_<area>_*.py` = regression tests for audit fixes
  (each failed on the old code), `test_feat_<area>_*.py` = new features
  (e.g. `test_feat_arch_run_mode.py`, `test_feat_arch_deploy.py`,
  `test_feat_arch_wiring.py`), shared builders in `tests/factories.py` /
  `society_factories.py`. Concurrency tests run real parallel requests on the
  replica set. `deploy-gcp.sh` is tested offline with stubbed `gcloud`/`curl`.
  Isolation rules: suites must clean up the service centers and payment
  links they create (other suites' sweeps and nearest-center lookups see
  them); WhatsApp-bot suites place their center on the bot's pin and switch
  off competing leftovers per test; `make_service_center(latitude=…,
  longitude=…)` places a center explicitly.
- **Frontend:** `npx tsc -b`, `npm run build` (includes the prerender),
  `npm run lint` (oxlint); no unit-test runner yet — UI is checked with
  Playwright/Chrome walkthroughs at phone and desktop widths.

## 15. Known limitations and roadmap

- **In progress (2026-10-07):** customer wallet + ledger + payouts, booking
  money (`amount_due`, partial payments), customer cancel any time before the
  captain leaves with the new money rules, customer booking edits (1-hour
  lock), on-site add-ons, custom multi-car plans, general pass extension,
  manager WhatsApp toggle and fixes, new WhatsApp templates (review request,
  universal message, book now, payment failed, wallet lines, edited,
  cancelled v5, plan expiring v2, manager new booking v2), review-request
  sweep. Spec: [FEATURE_PLAN_WALLET_EDITS_PLANS_2026-10-07.md](FEATURE_PLAN_WALLET_EDITS_PLANS_2026-10-07.md).
- **Planned (2026-10-13): Blussit Contact Card** — V1 Indore only: QR card
  delivered by our team (per-km delivery charge), activated by the customer's
  scan in the app; masked calls through Exotel, WhatsApp alerts, admin print
  designer. Pan-India + Shiprocket is V2. Build spec:
  [CONTACT_CARD_ARCHITECTURE.md](CONTACT_CARD_ARCHITECTURE.md). Nothing built yet.
- Rate limits are per instance (no shared store).
- CSP is Report-Only; switch to enforcing after reviewing reports.
- No push notifications / PWA; WhatsApp + in-app only.
- Refunds are issued manually in Razorpay (the app tracks them).
- Local-storage mode (development only) serves uploaded documents under
  `/uploads/documents/…` without authorisation; production enforces R2,
  where documents live in the private bucket behind the authorised route.
- Captain KYC is not required before assignment (CAP-08 — founder decision
  pending).
- Travel charge can change between quote and booking if Google Routes
  recovers mid-flow (caught by `PRICE_CHANGED` when it rises).
- Load beyond a few hundred concurrent requests hasn't been tested;
  multi-instance behaviour was simulated on one replica set.
- External actions outstanding before launch: see
  [PRODUCTION_REMEDIATION_REPORT_2026-10-07.md](PRODUCTION_REMEDIATION_REPORT_2026-10-07.md)
  §7 (Razorpay live + webhook, Meta templates + webhook fields, Atlas
  connections/backups, monitoring, repo history purge).

**Unused API surface (cleaned 2026-10-29):** the routes and frontend wrappers with no caller were removed (`PUT /users/{id}/home-center`, campaign `limits|sanitize|audience/count`, `GET /reviews`, `GET /crm/customers` and `/search`, `GET /inventory/my-center`, `GET /settings/{key}`, captain KYC `versions`, `POST /auth/otp/verify`, `/auth/booking-access`, `/auth/customers*`, `/subscriptions/assign` and `/admin/all`, `/charges/my`, `/wallet/my/transactions`, `/analytics/dashboard|booking-trends`, `/analytics/kpis/manager-overview`, society `captain/visits/{id}`). Kept on purpose: `GET /wallet/captain/{id}` + `POST /wallet/captain/{id}/adjust` (the only audited captain-wallet correction), `POST /bookings/group/{id}/assign-captain`, `POST /bookings/admin/reconcile-slot-counters`, `UserSubscriptionService.assign` (internal). Remaining orphans: `POST /bookings`, `/bookings/group`, `/bookings/manager-create`, `/subscribers` (tests use them; wrappers gone), `WhatsAppService.send_temp_password*`. Open suspicions: about 15 admin GETs return 200 with empty data for a nonexistent center id; `captains_performance_for_center` runs one query per captain (≤200); a manager's notes edit does not notify the captain; `to_list(None)` on two unbounded queries; `:g` money formatting would print exponents above ₹1,000,000. Captain wallet history has no API now (captains have no ledger view).

## 16. Keeping this document current

Founder rule (2026-10-07): **this file is the single description of the whole
system and is updated with every change.** When you change the project:

1. Update the affected section(s) here in the same change — new collection or
   index (§6), new route/flow (§7), new background job (§4.4), new setting
   (§4.5 and DEPLOYMENT.md), new external service (§9), deployment change
   (§10, DEPLOYMENT.md).
2. When an item marked **in progress (2026-10-07)** lands, remove the marker
   and describe what was actually built (names of collections, endpoints,
   sweeps).
3. Keep it factual and short; link to a topic document for depth instead of
   copying it.
4. Add a line to the change log below.

### KYC and identity documents (privacy model)

- **Storage:** identity documents (Aadhaar / PAN images) are never public. r2: the private bucket `R2_PRIVATE_BUCKET_NAME`; local provider: `KYC_PRIVATE_DIR` (default `private_uploads/`), outside the static `/uploads` mount (and `/uploads/documents/*` answers 404 even if a file is planted there). Keys are `documents/<uuid4 hex>.<ext>`; the extension is sniffed from the file's bytes and decides the served type (allowlist, never the client header or bucket metadata). Exception: the captain's **selfie/profile photo** (`photo_url`) sits in the public photos bucket by design (customers see it on the assigned-captain card); its URL is a random uuid.
- **Access:** only `GET /api/v1/uploads/document/{key}` for the uploader (captain), the manager of the uploader's *current* center, or an admin. Everyone else gets 403 (401 anonymous). Key shape is validated by regex (no traversal or foreign prefixes). Responses carry `Cache-Control: private, no-store`, `nosniff`, `Content-Security-Policy: default-src 'none'; sandbox`, `Content-Disposition: inline; filename="document.<ext>"`, `Accept-Ranges: none` (Range ignored, full body) and no CORS grant for unknown origins; HEAD/PUT/DELETE are 405. Per-account limit: 60 opens / 10 min (`document_download_counters`, TTL).
- **Audit (module `kyc`, admin-only read via `/audit-logs?module=kyc`):** `VIEW_KYC_DOCUMENT` (anyone but the owner: actor, role, owner, key, IP), `KYC_DOCUMENT_ACCESS_DENIED`, `VIEW_KYC_PACKET`, `REVIEW_KYC`, `SUBMIT_KYC`. Details never hold a document URL or ID number.
- **Numbers:** roster/list responses carry `kyc_status` only; the packet shows Aadhaar/PAN in full to the captain (own) and admin, last 4 to a manager; `kyc_versions` history is always masked.
- **Immutable once verified:** `PUT /staff/my-kyc` and `POST /uploads/document` by a captain whose packet is `verified` return 409 "Verified Documents Can't Be Changed - Contact Your Manager". No KYC delete route exists. Only the center's manager / an admin can reopen, via `POST /staff/captains/{id}/kyc/request-reverification` (reason required) or a reject; the verified packet (and any packet superseded by a resubmission) is archived to `kyc_versions` (numbered, never deleted). Files are never deleted by code.
- **Account delete:** `UserService.delete_user` copies `captain_kyc` into `kyc_retained` in the same transaction before the row goes; files and history stay; afterwards only an admin can open the files. **Retention:** indefinite; there is deliberately no purge endpoint (a purge would be a founder-approved manual operation with an audit entry).
- **Migration:** `app/core/kyc_migration.py` - boot task moves legacy local files and rewrites `/uploads/documents/` URLs (idempotent); `python -m app.scripts.migrate_kyc_documents [--apply]` copies public-bucket R2 documents into the private bucket (copy only). Reads of the private bucket fall back to the legacy bucket for a missing key, so production works with no env change.
- **Backups:** Atlas backups contain `captain_kyc`, `kyc_versions`, `kyc_retained` (numbers in clear); R2 backups hold the files; restrict who can read those consoles.

### Change log

| Date | Change |
|---|---|
| 2026-12-22 | **Release: every money module on the one writer / one reader (design §8 of `docs/MONEY_SINGLE_SOURCE.md`; audits in `docs/audits/`).** Tables stay separate; intents write them + ONE keyed event in one transaction. New modules: `plan_money.py` (sell/refund/cancel/upgrade/consume — plan wash spent INSIDE the booking transaction, per-wash value stamped from the net price, refund history append-only), `society_money.py` (sell/refund/mark_washed, wash records with captain/center/visit), `captain_pay.py` (plan-wash / society-wash / combo pay from admin-owned `captain_pay_rates`, Payable accrued − paid; replaces 'Commission Not Set'), `refund_money.py` (manual refund ⇒ locked center-tagged Finance debit + negative received), `finance_picture.py` (THE reader: earned, received, dues, payable, plan wash cost, shop, unused plan washes; Finance summary + reconcile call it), `center_profit.py` + `GET /analytics/center-profit` (Earned + Plan Wash Revenue − Captain Pay − Franchise Share − Center Costs − Refunds on earned; Head Office costs/captain pay kept 'unallocated'; admin + supervisor with Reports (scoped); managers 403), `tax_money.py` / `tax_report.py` (tax-ready, rate 0 until a GSTIN is saved; immutable `tax_snapshot` incl. `billed_paise`; monthly report = bill at supply + notes issued in the month; CSV; tie-out to finance_picture), entity-generic events (`record_entity_event`). Plan/society sales dated by `paid_at`; manual finance entries require a Center or Head Office; shop is its own Finance line. Combos pay `captain_fee` (else capped sum of component fees) and record `combo_components`. KPIs corrected (completion/cancellation on the scheduled cohort, New Customers = first-time bookers, Captain Pay column) and added (Outstanding Dues, Average Ticket, On-Time, 60-day Repeat, Slot Utilisation, Discount Rate, Refunds Due, Rating) with Period/City/Center filters; supervisors are center-scoped on KPIs/finance/franchise/pricing (`center_selection.py`), price edits audited with before/after. Retention (`retention_service.py`, admin pause switch `data_retention_enabled`, preview route): ephemeral rows only (notifications 30 d unread, WhatsApp queue 14 d / dedupe 7 d / messages 180 d, campaign recipients 120 d, SMS log 30 d, past slot counters 120 d, abandoned checkouts 90 d, untouched carts 60 d, visit pings 760 d, claimed job photos 400 d, non-money audit 2 y); money/tax records never touched. Tests: `test_plan_money`, `test_society_money`, `test_captain_pay`, `test_finance_picture`, `test_center_profit`, `test_tax_money`, `test_kpi_definitions`, `test_retention`, `test_review_fixes_2/3`, `test_completed_unpaid`, `test_log_job_payment_answer`. |
| 2026-12-22 | **UI release: one wording, one control, dashboards redesigned.** Labels audit applied (glossary: Discount Given, Amount Received, Amount Due, Refund To Customer, Payment Due, Cancel for reversals, Add Correction Entry): captain sheet asks only 'Discount Given (If Any)'; ONE shared 'How Was It Paid?' (Cash / Online / Not Paid Yet, Part Paid under More Options) on Mark As Done, Complete For Captain, admin Complete and Log A Done Job; admin edit 'Record A Payment' / 'Take Back A Payment'. Completed-but-unpaid is highlighted (check D12 after 30 min, drawer amber line, Needs Review, 'Completed, Payment Due' list filter) and `POST /bookings/{id}/staff-payment` (Record Payment). Admin dashboard: Period/City/Center filters, hero Earned / Money Received / Outstanding Dues / Profit, KPI rows, Action Required, 3 charts, Centers table (sortable; cards on phone, 'Head Office / Shared Costs' row), 'Why Earned And Money Received Differ' and 'How Profit Is Built' as closed remembered dropdowns; Finance page cards + Payable panel + Tax Report link; manager dashboard 6 tiles (no profit) + folded detail; `GET /admin/finance/picture`; Tax Settings card, Tax Report page, Captain Pay Rates card, Data Retention card; navy/gold replaces blue on redesigned screens. Security review fixes: `tax_snapshot` and other staff-only keys hidden from customer/captain responses, status history notes stripped for non-staff, Mark As Done validates payment before committing a discount, Record Payment race-safe, retention limited to claimed job photos. |
| 2026-12-22 | **A discount after completion is never money received — captain-side money follows the discounted price (founder correction).** After a discount lands, `paid_cash`, `captain_cash_collected`, the hand-in (`captain_cash_returned`) and its receipt allocation all come down to what was really paid; the captain wallet balance does not change (collection delta and receipt delta cancel); nobody is credited. `payroll_cash.hand_in_allocations/lower_hand_in` (receipt row kept, `corrections` entry added), `captain_cash_reconcile_service.correct_handed_in`, `money_service.on_price_change` (new bookings: hand-in follows the discount; staff-typed 'online' with no paid gateway order is lowered like cash; real gateway money stays a refund due; `_has_paid_gateway`). Old rows: admin-approved 'Correct Cash To ₹X' (BK0230 shape), 'Lower Online Amount' (BK0231 shape, only when no paid gateway order), 'Fix Received Money' (BK0221), 'Record Online Payment' (BK0052/BK0028: gateway order paid but `paid_online` never recorded). The 'Captain Is Owed' idea was removed. Commission base is on the discounted total (plan-covered wash add-back is intentional). Test: `test_discount_follows_price`. |
| 2026-12-22 | **One bridge on Finance and Analytics + one review list.** `RevenueLedger.reconcile` carries `plan_sales`, `earned_total`, `received_total`; shared `EarnedReceivedBridge` on Admin Finance and under Analytics 'Revenue Earned' (same days, same words: 'Earned' / 'Money Received'); Analytics gains 'This Year'. 'Recorded Above The Bill' and 'Check Cash Mismatches' open the same Needs Review list (`MoneyReview`). A wallet credit counts as 'still in the wallet' only up to the customer's current balance (stale 'already credited' text removed). Production check 12-21/22 (read-only): earned 32,393 vs received 32,519 differed only by BK0231 +67, BK0221 +50, BK0230 +9 (old bookings whose by-method fields kept the pre-discount amount); 'Completed, Not Collected' BK0213/0214/0215 were genuinely unpaid and were recorded by the admin. Money-check noise removed: X7 no longer compares payment fields or colours the chip. |
| 2026-12-22 | **Discount at the right moment, for every role.** `BookingAdjustService.add_discount` (one entry point, request-keyed so a retry never doubles) is used by Complete For Captain (discount + completion in one transaction, before the payment is recorded), Mark As Done (discount on the whole visit before any car closes; commission validated on the discounted bill), New Staff Booking (`ManagerQuickBookingRequest.discount_amount/discount_reason`, staff-only) and Log A Done Job (admin + manager). Frontend: shared `DiscountField` ('Discount (If Any)… It is not money received.'); captain collect sheet: 'Customer Is Giving (₹)' + 'Customer Giving Less? Add ₹X Discount' / 'Ask Your Manager To Add The Rest' (admin limit `captain_onspot_discount_limit`; never for gateway-paid visits). Test: `test_discount_entry_points`. |
| 2026-12-22 | **Staff screens trimmed + dashboard KPIs restored.** Staff (admin + manager) New Booking / Log A Done Job service cards show name + price only (no includes list, % badge or struck MRP) and no water/electricity notice (`QuickBookFlow`, `isManager`). Admin dashboard: removed On-Time Start, Slot Use, Rating, Unused Plan Washes, Refunds Due tiles (refunds still an Action Required line; quality lives on its own screens); restored Bookings, Avg Per Wash, New Customers, Website Visitors tiles; Earned and Washes by day are ONE chart (`ColumnChart` `overlay` line on a right axis) beside a new Bookings By Source card (explorer `by_source`: website/app, WhatsApp, staff). Manager dashboard: On-Time/Rating tiles (already in its Quality strip) replaced by Bookings and Avg Per Wash. Frontend only; `useDashboardData` no longer fetches the finance picture. |
| 2026-12-22 | **SEO + AI-search pass.** Live check: the site was already correct for Googlebot (title, description, canonical, 1 H1, no noindex, AI crawlers get 200) — Google's result simply had not been re-crawled, and the metadata still said Indore-only while 7 cities are served. Fixed: home + /book + /plans* + /offers titles/descriptions name Indore and Delhi NCR (home no longer implies Jet Wash/bike wash outside Indore); hero counters no longer read "0 K+ Liters / 0+ Happy Customers" to crawlers (real figure in an `sr-only` copy); new `AboutBlussit` home block (answer-first intro + direct links to every city page — they were only reachable via the footer's Service Areas); FAQ built-in defaults: "What Is Blussit?" + all-cities areas answer; `index.html` Organization `description`. AI: `llms.txt` was hand-written and listed 301'd URLs (/services/*, /doorstep-car-wash-indore) and Indore only → now generated every build by `scripts/generate-llms.mjs` (+ `llms-full.txt`, no prices); IndexNow key file + manual `scripts/indexnow.mjs`. Not done (needs the founder): the 4 live FAQs are admin data and one is stale ("monthly, quarterly, and yearly plans"); Search Console re-crawl requests; Vercel `www` → apex is one extra hop for http://www. Frontend/build only; no backend change. |
| 2026-12-22 | **Slots close 30 min before they START (founder rule; was 30 min before they END).** A customer at 5:30 PM could still book the 4-6 PM slot. `_slot_cutoff_passed(slot_start, policy)` in `booking_service.py` is the single gate (slot list `available_slots` → shows 'full'/not available, create booking, hold, reschedule, society visit move, admin edit); the website, the WhatsApp bot and staff screens all use it. `slot_booking_cutoff_minutes` stays the admin-owned setting (default 30; label now 'Min Before Slot Starts'); other slots stay normal. 'Log a done job' is exempt as before. Also: WhatsApp inbox no longer prefixes every number with '+91' — `lib/waPhone.ts` shows Indian numbers as +91 xxxxx xxxxx and overseas ones with their own code (e.g. Nepal +977). Test: `test_booking_cutoff.py::test_slot_closes_before_it_starts_not_before_it_ends`. |
| 2026-12-23 | **Service-done template v6 + new-booking alert also goes to the center's own number.** `blussit_service_completed_v6` (same words and 5 params as v5) — its Rate Now button is a FIXED link to the Google review page (`GOOGLE_REVIEW_PAGE`, no variable, so no button param is sent); `service_completed` maps to v6 and falls back to v5 (booking-link button) until Meta approves v6; v5 left the catalogue (superseded). Founder presses Submit on it in Admin → WhatsApp → Templates, then Sync after approval. New-booking alert: besides the center's manager(s) (`_manager_recipients`), `BookingService._alert_center_phone` sends the same `manager_new_booking` message to the service center's `contact_phone` through `NotificationService.notify_center_phone` (queue rows keyed `center:<center id>`, retried like any other, WhatsApp only, no bell) — skipped when that number is already one of the recipient managers' numbers (any spelling), is the business's own number, or isn't a valid mobile. Tests: `test_center_phone_alert.py`. |
| 2026-12-25 | **Pay Commission: why the dashboard's Owed and the wizard's To Pay Now differed (CAP-001: ₹5,148.20 vs ₹4,128.20).** Production read showed five bookings (BK0197/0198/0199/0202/0203, ₹1,020) marked 'Already Paid' by a manager with NO payment recorded — the ledger still owed them while invoices rightly leave settled bookings out. **Founder rule (2026-12-26): a booking marked paid is paid — it is NOT owed; it is owed again only when marked unpaid.** New `payroll_owed.py` is the one place that works it out (`marked_not_owed`: standing marks capped by what the ledger still owes beyond unsettled commission, so a recorded advance is never taken off twice) and every 'owed' reader subtracts it: Salary list/detail/statement, the captain's own page, Owed breakdown, pay preview, `_already_had`, payment results, exit checks, and Finance → Payable (`_captain_pay_accrued`). The ledger and its reconciliation keep the raw sum (marking moves no money). UI: the hero card and breakdown say 'Not counted: BK… marked Already Paid'; the wizard's step 1 lists the period's unpaid bookings (number, date, car · service, amount) and their total before Review. Tests: `test_payroll_cash_marks.py` (not-owed everywhere, unmark brings it back, an advance isn't double-counted). |
| 2026-12-26 | **Admin dashboard hero tiles: 'Kept After Captain Pay' and 'Owed To Captains'.** 'Money Received' became **Kept After Captain Pay** = Money Received − captain pay actually paid out in the period (payouts + advances), both from `GET /admin/finance/picture` (`received.total − captain_pay.paid`), so it ties to Finance. 'Outstanding Dues' (which was never captain pay — it was customers' unpaid bills on completed washes) became **Owed To Captains** = `captain_pay.payable_now` (captain pay earned, not yet paid, as of now; bookings marked Already Paid excluded, same as Finance → Payable). Customers' unpaid bills moved to the tile's hint ('Customers owe ₹X · N washes', clickable list) and stay in Action Required. Whole-city view shows '—' with 'Pick a center' (the picture takes one center or the company). Frontend only (`useDashboardData` `picture` query, `AdminDashboardPage`, `KEPT_DEFINITION`). |
| 2026-12-21 | **Money: one writer, one history, one reader — Stages 0–3 (design in `docs/MONEY_SINGLE_SOURCE.md` §6–§7).** (1) **Safety net:** `money_invariants.py` (pure checks D1–D11, X1–X9, I10–I12, `payroll_done`) + seeded cross-screen agreement test `test_money_agreement.py` (Analytics, Finance, Collections, Take Cash, Discounts Given, booking view, bot totals agree after every step of 12 seeds). (2) **Single writer:** `derive()`/`derived_fields()` in `booking_money.py`; `MoneyService.commit(intent)` = one Mongo transaction (guarded booking write + event + captain-wallet settle + payroll re-evaluation; broadcast after commit); intents `apply_payment, cancel, price_change, settle_captain_wallet, record_tip, logged_discount, restate_bill`; tip bucket rule once (`bm.move_tip_buckets`); one discount writer (`_discount_car`) for Give Discount / captain on-the-spot / admin edit; server sends `discountable` (TS copy deleted); logged-job create, restore-from-bin and refund-due flip are single transactions; pass-wash give-back is inside the cancel/delete transaction. Fixed: a discount no longer eats the cash tip (C1), a raised-then-removed discount never credits the wallet (C4), waived late-cancel fee on a part-paid carrier no longer drifts (D1), bot cash replies and pay link state the amount DUE (D4/D4b), captain Earnings 'cash held' = manager Take Cash (D3). (3) **Event log (Stage 2):** `money_events.py` appends `ledger_event` rows to `booking_adjustments` (delta of `derive()` before/after, paise ints, deterministic keys) in the same transaction, behind admin switch `money_ledger_write` (default OFF, never written by boot); lazy `opening` event for old bookings; `reduce(events)==derive` pinned by test; existing adjustment readers ignore events. (4) **Backfill + review (Stage 3):** `money_backfill_service.py` (admin-run slices, resumable, idempotent, retries failures 3x) and `money_review_service.py` (Needs Review list with a plain Suggested Fix, `bookings.money_review` cache marker, admin approves each fix; payroll-paid = Needs Your Decision). UI: Admin → Finance → Money Health (Money History switch, Backfill, Needs Review), chip + Money Check section in the booking drawer, 'Needs Money Review' filter. Files: `money_service.py`, `booking_money.py`, `money_events.py`, `money_invariants.py`, `money_check_service.py`, `money_review_service.py`, `money_backfill_service.py`, `report_buckets.py`, `revenue_ledger.py`, booking/adjust/admin-edit/charge services, `payroll_routes.py`, `booking_routes.py`, `core/database.py`, frontend `components/money/*`. Tests: `test_money_invariants/agreement/derive_parity/commit/events/check/review/backfill/discount_absorbed`, `test_booking_money_writers`, `test_discount_single_path`, `test_charge_waiver_money`, `test_review_fixes`, `test_no_direct_money_writes` (report-only until the last direct writers move). No number changes with the switch off except the named fixes. |
| 2026-12-21 | **Paid payroll is never rewritten (Payroll Difference).** New `payroll_difference.py`: `payroll_done_map` (≤3 queries), `payroll_difference_map` (target − ledger Σ, per captain), `add_dated_entry` (one plain `commission` row dated today, `adjustment_kind:dated_correction`, key `pcorr:{booking}:{captain}:{corr}`, audit inside the transaction, captain notified after commit), `ack_difference` (`money_ack.payroll = {by, at, posted, target, reason}` + amount-0 `ack` event; stale if the pair moves). The commission sync keeps syncing only what is ABOVE what was settled; discount/refund/reassign/commission-edit on a paid booking now shows 'Needs Your Decision: Payroll Already Paid — Add A New Dated Entry?' instead of posting a recovery. Guards: hand-entry edit/delete on a paid invoice refused ('Add A New Dated Entry Instead'); `finalize_month` never posts into a paid month; tip-share guard works for commission captains. New payroll rows carry `corr, base_paise, rate_percent, mode, rule, event_day`; one shared half-up helper for commission + franchise; `split_by_weight` redistributes capped excess (R1); `/payroll/reconcile` adds per-booking posted-vs-Σ and settled-vs-Σ. Hand-set commission keeps an override per captain (`commission_override_captain_id`). Franchise freeze NOT built (founder decision pending). Tests: `test_payroll_difference`, `test_payroll_paid_freeze` (+ 3 existing payroll files updated: the old behaviour posted silent recoveries). |
| 2026-12-21 | **No automatic wallet credit (founder rule).** `CustomerWalletService.post` refuses every credit except restorations of what the wallet itself gave/took and an explicit audited admin decision. Overpayment, price cut, removed paid service, cancelled prepaid booking, waived fee on a paid-money charge, duplicate payment, vanished-booking payment and custom-plan car refund now create a **refund due** (booking `refund_due_amount`, or a payment attention row). Admin chooses Add To Customer Wallet / Refund Manually / No Refund Needed (`/bookings/{id}/refund-due/resolve`, payment queue `outcome`), idempotent by key, admin only. A payment-queue decision settles only its own refund due. Customer copy says 'refund will be reviewed'. Existing wallet balances stay spendable; no data migrated. Tests: `test_no_auto_wallet_credit` (+ ~55 old tests updated). |
| 2026-12-21 | **Transaction hardening (ACID) of money edges.** Captain wallet balance + ledger row, withdrawal review + Finance 'Captain Wallet Payout' debit, coupon usage record/give-back are single transactions (`wallet_service`, `coupon_service`, new `wallet_health.py` drift checks). Cash plan sale, autopay renewal cycle, plan bought online, society activation/renewal commit pass + revenue row together; duplicate payment replays its keyed post; refund webhook claims with a lease/done flag; shop order placement, revive and refund are intent-first/transactional; coupon total limit counted at plan sale; one `plan_price_paid` rule. Tests: `test_acid_wallets_coupons`, `test_acid_plans_payments`, `test_acid_shop`, `test_acid_society`. |
| 2026-12-21 | **One report definition.** `report_buckets.py` is the single definition of earned / received / due / wallet / tip / discount / refunded and the plan readers (`plan_money`, `society_money`, `gateway_unapplied`) used by KPI, manager dashboard, Collections, Discounts Given, Finance and the Earned→Received reconciliation. Displayed numbers that change (they were wrong on one side): refunded plans now net out on KPI/dashboard (₹1,000 refunded plan = ₹0), custom-plan wallet refunds and society refunds reduce plan sales, refunded bookings leave Money Received, Finance 'Total Balance' renamed 'Recorded Money Total' (not a bank balance) + 'Received At Gateway, Not Yet Applied' card. KPI labels 'Plan Sales Received' / 'Plan Washes Used (Value)'. Test: `test_report_builders`. |
| 2026-12-21 | **WhatsApp city filters list every covered city.** The inbox city filter, the set-city dropdown and the campaign audience city now use `serviceCenterApi.publicCities` (all covered cities) instead of the management cities (which was only Indore/Noida); the backend already matched any covered city and counted legacy 'Noida/Greater Noida' tags under each part. Money tests hygiene: agreement/clarity tests clean up bookings, users, wallets and seat counters they create. Load test harness restored in `scripts/loadtest/` with `money_scenarios.py` (local-only guard). |
| 2026-12-21 | **Required 'Electricity & Water' tick on the website booking page.** `components/booking/UtilitiesAck.tsx`: 'I agree that I will provide Electricity & Water from my side.' (only 'Electricity' and 'Water' underlined + pale highlight, rest black, no blue) directly above Confirm Booking; the button stays inert until ticked ('Please Tick To Continue' after a failed attempt); waterless-only washes need no tick (`lib/waterNotice.ts`); the old amber notice on this page is merged into it. The tick is sent as optional `utilities_ack` and stored on each car of the booking (`QuickBookingRequest`/`BookingGroupCreateRequest`/`BookingCreateRequest.utilities_ack`, `bookings.utilities_ack`; None for staff/bot bookings; not enforced server-side). Booking-page type scale made compact and readable (12–22px). Under the tick: 'I accept Terms & Conditions. Read More' (link to /terms, no checkbox). `BookIntro.tsx` ('How Booking A Doorstep Wash Works') is now a collapsed native `<details>` dropdown with numbered steps (text stays in the HTML + prerender, same for users and crawlers). Test: `test_utilities_ack`. |
| 2026-12-21 | **Captain KYC submit names what is missing.** `CaptainProfilePage.tsx`: on Submit every empty/invalid field turns red at once (as before) and the page scrolls to + focuses the first one; the line under the form no longer says 'fill the red fields' but names ONE next step in form order — 'Upload your profile photo', 'Fill in your Aadhaar number', 'Fill in your PAN number', 'Upload your Aadhaar card photo', 'Upload your PAN card photo', 'Fill in your local address', 'Fill in your permanent address' — and moves to the next name by itself as each is filled. The profile photo now has its own red-bordered row with an Upload button inside the KYC panel (the avatar is far above the form). English + Hindi (`captain.kyc.next.*`). Server errors still show as before. |
| 2026-12-20 | **The captain's cash follows the bill; the captain can give a small on-the-spot discount.** Reported: "Take Cash ₹1,809" when the real bill was ₹1,800 — the job was completed and cash taken, then a ₹9 discount was added. Root cause: the cash a captain holds (`captain_cash_collected`, the figure behind the manager's Take Cash) is a stored copy pinned the first time any price change runs (`MoneyService.on_price_change` pins the legacy inferred value), and nothing recomputed it when the total dropped; the surplus went to the customer's wallet instead. (The captain's own collect screen was already safe: it quotes `expected_amount` and the server answers 409 `AMOUNT_DUE_CHANGED`; the live-refresh hook now also refreshes the payroll cash queries — `payroll-cash`, `payroll-owed`, `payroll-booking-money`, `payroll-pay-preview`.) Fix: `on_price_change(captain_cash_follows=True)` — the surplus comes off the cash the captain STILL HOLDS (`captain_cash_shift`: never more than held − returned, never more than the cash received; cash already handed in is never touched, what his hands don't cover still goes to the wallet), his wallet is re-settled in the same transaction, `paid_cash` / `captain_cash_collected` move together. Manager/admin Give Discount: `payback` is now `auto` (default: captain's cash if he holds it, else wallet) | `captain` | `wallet` | `none`; the dialog offers "Captain's Cash" when the preview says he holds cash. Admin edit uses it too unless the same edit carries manual payment corrections. Repair: `app/scripts/reconcile_captain_due.py` (dry run default, `--apply`, refuses a remote DB without `--allow-remote`, manual only — not a boot task) corrects completed, still-unreturned bookings where he holds more than the booking received; a booking where the customer WAS credited the difference is only listed. New: **Add Discount** on the captain's final payment screen (`POST /bookings/{id}/captain-discount`, captain of that job only; `CaptainDiscountRequest{amount, idempotency_key}`): completed visit that still owes cash (not prepaid / no-cash / plan-covered / paid), whole rupees ≥ 1, at most the admin setting `captain_onspot_discount_limit` per VISIT in total (pricing_config, default 20 read in code and never seed-written; 0 = off; edit in Admin → Pricing → Captain On-The-Spot Discount) and always leaving ≥ ₹1 to pay. Same money path as a manager discount (`manager_discount` / `discount_amount` / `total_amount` / amount due move together; the platform bears it — the captain's per-job earning is unchanged), plus `captain_discount` / `_by` / `_at` markers (hidden from customers) so Discounts Given counts the captain's part under the captain and the rest under whoever set the manager discount (nothing counted twice; an admin lowering the discount below it lowers the captain's part too). One immutable `booking_adjustments` row (`source: captain_onspot`), audit `CAPTAIN_GIVE_DISCOUNT`, history row, in-app notices to the customer (no WhatsApp) and the center's managers. Idempotent per key and guarded on the money it read, so a double tap or two devices can't pass the cap. `GET /payments/collect/status/{id}` now carries `discount {can_give, limit, given, remaining}`. Tests: `test_captain_due_refresh.py` (10), `test_captain_onspot_discount.py` (12). |
| 2026-12-20 | **Deploy safety: a deploy never changes what the business owns.** Audit of everything that writes at boot/deploy (worker `_deferred_init` → `_run_boot_backfills` + `_OPTIONAL_BOOT_TASKS`, `create_indexes`, the hourly Meta template sync, `app/seed.py`, `app/scripts/*`). Safe as they were (insert-if-missing or non-admin data): customer locations, vehicle-type tombstones (`$setOnInsert` stubs only), booking money / address snapshots / seat ownership / last-completed, open charges → wallet, password gates, center `operation` and captain `pay` (fill only when absent), inbox seen marks, lower-case emails, shop `cod_allowed` (fill only when absent), coupon `migrate_legacy_rules` (fills a coupon that has no `applies_to`; the launch offer is never recreated), `ensure_template_plan` (`$setOnInsert`), the template sync (mirrors Meta's fields; `disabled` is `$setOnInsert`). Defects fixed: (1) `seed_default_include_items` looked a default tile up by slug without deleted rows, so a tile an admin RENAMED (the slug changes) came back as a duplicate default and a DELETED one crashed the task on the unique slug index (which also stopped the later defaults) — it now remembers the slugs it has offered in `db.migrations` (`include_items_seeded_v1`), treats a database that already holds system tiles but has no marker as "all current defaults already offered", and only a default added in a later release can appear; (2) `booking_policy_service.migrate_geofence_radius_to_200` rewrote a stored policy number at every boot — retired from `_OPTIONAL_BOOT_TASKS` (function kept for a manual run); (3) `app/seed.py` `$set` the demo catalogue over existing services/coupon and re-retired services — it now refuses any non-local database that already has data (services, combos, coupons, plans, FAQs, centers, vehicle types, categories), local re-seeding is unchanged; nothing imports it at runtime and no deploy script calls it. `main._deferred_init` was split so the data steps are one function, `_run_boot_backfills(db)` (no network), which the tests call. Read side: prices, offers (`offer_tag`, MRP, per-city offer prices), includes, add-ons, plans, settings, coupons and `/offers` are read from the database on every request (public routes, bot, booking quote); only built-in fallbacks remain (a default is used only while the admin has never saved that setting; a stored value always wins). Code-owned business numbers that WERE copy: the FAQ cancellation answer, the `/book` intro, the booking page ("Free up to 4 hours…") and Terms all hard-coded "4 hours" / "₹50 to ₹100" while the Cancellation Policy page was already live — all now come from the booking policy (`frontend/src/lib/cancelCopy.ts`, launch wording only until the policy loads; the build pre-renders them from the API), and the `/cancellation-policy` meta description no longer states numbers. Still code, by design: `src/data/faqs.ts` FAQS (used only while no FAQ is stored in the database), video-review links, SEO titles; `src/data/products.ts`/`src/api/products.ts` are unused dead code (the shop reads the API). **Rule: boot tasks are insert-only for admin-owned data** (a docstring above `_OPTIONAL_BOOT_TASKS` says so); `tests/test_deploy_never_overwrites.py` customises every admin-owned collection (services/city sheets/offers/add-ons, include tiles, plans, coupons, settings incl. an "old default", FAQs, centers incl. covered cities and km rates, vehicle types, shop products, captain pay), runs the whole boot twice (and once more without the marker) and asserts nothing changed and nothing deleted/renamed returned; it walks `_OPTIONAL_BOOT_TASKS`, so a new task is covered automatically — add its collection to `ADMIN_OWNED`. |
| 2026-12-20 | **Renaming a center's city no longer moves its prices (incident).** A center's `location.city` is the NAME its price lists are filed under (`city_pricing.<city_key>`, `plan_discount_tiers_by_city`, `service_city` on bookings/plans); with covered cities the name is invisible to customers, so it was edited as if cosmetic — "Noida/Greater Noida" → "Noida" switched the center onto an older "noida" list and orphaned the one it had used (nothing was overwritten; both lists still existed). Now `app/services/city_rename_service.py` (CityRenameService) carries everything keyed by the old name to the new one in the SAME save: services + combos copied to the new key inside the center's write transaction (the center's own list wins; the displaced list goes to `city_pricing_backup.<new>` as {at, replaced_by_rename_of, sheet}; a stale list under the new name for an item the center had no list for is backed up and cleared so the center sells at exactly the same prices), the city's discount tiers likewise (`plan_discount_tiers_by_city_backup`), `location.previous_cities` remembers the old spelling (`resolve_city` falls back to it, never over a name a center uses today). After commit (idempotent, best-effort, logged): the center's bookings and plans (`user_subscriptions`, `custom_plans`) carrying the old name are re-labelled, then the old lists are removed (move). Modes: `move` (nobody else on the old name), `copy` (another center still files under it — its lists stay; plans/bookings re-labelled only for this center), `join` (another center already uses the new name — nothing of this center's is moved over it; only open bookings re-labelled). A case/space-only change moves nothing. Only an admin can change a city key (403 for supervisors/managers); audit action `CENTER_CITY_RENAMED`. New `POST /service-centers/{id}/city-rename/preview` (admin; no writes: services/combos moved, conflicts kept as backup, tiers, plans/bookings relabelled, mode) drives the "Rename City?" confirm dialog in Admin → Service Centers (helper under the City field: price lists are saved under this name). Recovery: `GET /service-centers/cities/unused-lists` (admin) lists price lists no center files under (renamed/removed city, with count of services still sold) and `copy_city` now accepts one as the source (shown in Admin → Services → city → More → Copy as "Unused List: … (N Services)"); every copy keeps the replaced target list in `city_pricing_backup`. Tests: `test_city_rename_keeps_prices.py` (13). |
| 2026-12-20 | **Water And Electricity Notice, before and after confirming.** One rule in `app/utils/water_notice.py` (`services_need_water_power` / `visit_needs_water_power`): the notice is shown unless the visit has a wash and EVERY wash is `is_waterless` (the admin-owned flag on the service; add-ons never decide it; unsure or an unseen service always shows it). Website: the customer Confirm & Book step shows an amber warning callout ("⚠️ Water 💧 And Electricity ⚡ Needed At Your Location" + one line, light tint + border) right under "Where Should We Come?" — `components/shared/ServicePrepNotice.tsx` (`WaterPowerNotice`, `ServicePrepNotice`) + `lib/waterNotice.ts`, replacing the grey footnote; ThankYouPage shows the same callout unless the ticket says `needs_water_power: false` (`BookingController._issue_ticket` adds it to the thank-you ticket payload; older tickets without it show the notice). WhatsApp bot: the pre-confirm summary ends with "⚠️ Water 💧 And Electricity ⚡ Needed At Your Location.", the last "🎉 Booking confirmed" message (and the prepaid payment message) ends with "⚠️ Please keep water 💧 and electricity ⚡ ready at your location."; waterless-only visits say nothing. The in-app / plain-text confirmation fallback (`BookingService._announce`) carries "⚠️ Keep water 💧 and electricity ⚡ ready." under the same rule. Template: `blussit_booking_confirmed_v8` stays live (footer "Please keep water and electricity ready.", plain text — Meta REFUSES emojis in a footer: "can't have any newlines or emojis"); a v9 with the emoji line in the BODY was rejected at once as INCORRECT_CATEGORY (same as v7), so `blussit_booking_confirmed_v9` is a burned name and is not wired — the template's footer is fixed text, so a waterless-only visit still gets v8's footer in WhatsApp. Tests: `test_water_notice.py` (6); three bot suites' "total is the last line" assertions now allow the notice. Needs: `is_waterless` set on the waterless services in production (`python -m app.scripts.backfill_waterless_services`) or they keep showing the notice. |
| 2026-12-20 | **Website slots follow the picked city's center.** Before an address existed the booking page showed the slots of a hard-coded central-Indore "preview center" and only switched once the address check answered, so a visitor who picked another city saw the wrong hours. New public `GET /service-centers/cities/center?city=` (`resolve_city`: one center → `center_id`; two+ → `ambiguous`, no id; unknown → none; only the customer-facing spelling is returned, never the management name). `QuickBookFlow` asks it for the picked city (`useCity`, or the only served city) and previews THAT center's slots (`lib/slotCenter.ts`: address-decided center always wins; only a preview follows the city; null = skeleton, never another city's slots; Indore preview only for a visitor with no/ambiguous city). `SlotBoard` clears a picked time that isn't in the new center's list (slot keys are per center) and tells the customer to pick again; the seat hold already re-keys on the center. Slot lists were already data-driven (`center_slots` → API `start/end`; query key includes the center id, 20 s stale + live `slots:` push). WhatsApp bot bug found and fixed: `_slot_center_id` offered the OLDEST active center's slots before location whatever city was picked; it now uses the picked city's center. Manager/admin QuickBook already use the picked/own center. Tests: `test_city_center_slots.py` (7). |
| 2026-12-20 | **One service center, many customer-facing cities; distance charge per center.** `location.covered_cities` (display names customers pick/see; empty = the center's own city, nothing changes until an admin lists some) next to the unchanged management `location.city` (key of price sheets, city discount tiers, admin city views). New in `city_pricing.py`: `clean_city_names`, `covered_cities`, `display_cities`, `display_city_for(center, selected_city, address)`, `public_cities(db)`, `resolve_city(db, name, fuzzy=False)` → `{display, pricing_city, center_ids}`, `pricing_city(db, name)`, `price_city_of(db, name)` (client city → price-sheet city, unknown passes through), `city_phrase`. Two city scenarios stored on every booking as `display_city`: (i) the pick is covered by the serving center → exactly the pick (picked Noida, pin in Gurugram, one Delhi/NCR center → "Noida"); (ii) the location belongs to ANOTHER center → that center's covered city matching the address's own city, else its only covered city, else the address's city text, else its first covered city; never the management name. Every client-city entry point canonicalises display → pricing city first (catalogue `?city=` for services/combos, quote, plan-builder config/quote/tiers, `_served_city`), so "Noida" gets the Delhi/NCR sheet. Routes: `GET /service-centers/cities/public` (customer pickers; `useCity`), `GET /service-centers/cities` unchanged (management, admin screens), `POST /service-zones/coverage-check` accepts `city` + `address_city` and answers `display_city` + `rerouted`; `QuickBookingRequest.city`; quote answers `display_city`; plan quote/custom-plan views answer `display_city` (customer screens no longer print the center name/city; refusals say "your city" for a center that covers named cities). Location: the map pin decides (zones/radius) as before; a pincode nobody lists never blocks — `_resolve_service_center(address, allow_pinless, city=)` falls back to the picked city only when no pin was given and exactly ONE center covers it; a pin outside every zone/radius is still refused. **Distance charge per center:** `travel_free_km`, `travel_per_km_rate` on the center (null = `pricing_config` default, each chosen independently; `center_travel_rates`), `PricingService.travel_quote(distance_km, center)` at every site (create, visit/group, quote, edit/reschedule, admin edit, coverage check); bookings store `travel_free_km`/`travel_per_km_rate` beside `travel_charge_km`; an edit recomputes with the serving center's CURRENT numbers; old bookings are untouched until edited. Center update now writes `location.*` field by field (an older admin screen cannot wipe `covered_cities`). Admin → Service Centers: "Cities Covered" chips, "Free Distance (Km)", "Charge Per Km (₹)" (placeholders = the platform default), list shows the chips and the center's distance charge; Pricing page says the numbers are the default. Tests: `test_multi_city_center.py`, `test_center_travel_rates.py`. |
| 2026-12-20 | **Captain WhatsApp alerts are two plain templates; confirmation/arrival code audit.** Captains now get ONE clear message for a new job and one for a changed job — `blussit_captain_new_job_v2` / `blussit_captain_job_changed_v2` (UTILITY, created on Meta 2026-12-20, status PENDING until reviewed; Meta refused the first bare-emoji wording as "parameters words ratio exceeds limit", so the fields carry labels). Body = Customer / Car / Service / Date / Time / Total ₹ + "Tap below to open the job."; params `[customer, car type, service, date, time, total (no ₹)]` (`BookingService._captain_job_params`; a multi-car visit = one alert, "Hatchback ×2", the visit total); button "Open Job" → `/captain/jobs/{booking id}`. Events `captain_new_job` / `captain_job_changed` in `EVENT_TEMPLATES`, no fallback to the retired v1 (different params): until v2 is approved the new-job alert rides the generic update exactly as before and `captain_job_changed` is `TEMPLATE_ONLY_EVENTS` (never plain text). Wired: `_announce_captain_assigned` (assign / group assign / reassign), the admin captain change (`BookingAdminEditService._tell` → new captain gets new_job; a captain who KEEPS the job gets job_changed when address / services / car type / total change), and the customer-edit captain notice (WhatsApp only when something other than notes changed). A time change is a reschedule — the captain is released, so no job_changed. All `background=True`. **Confirmation audit:** every way a booking becomes real (`create_booking`, `create_booking_group`, quick, manager-quick, online-paid via `confirm_awaiting_payment_booking`, restore) converges on `_announce_confirmed_booking` → `booking_confirmed` with 7 params incl. the 4-digit service code and total — no gap found (logged "done" jobs send the service-done message, by design). **Arrival / on-the-way:** both in-app texts (which are the plain-text WhatsApp fallback) now carry the service code, and `MUST_CARRY` covers `captain_arrived` / `captain_on_the_way` so an older template without the code slot is only the last resort. Arrival fires from the captain's code check and the manager's "Mark Arrived" (once per visit); an admin forcing the status forward sends nothing (a correction, not an arrival). Tests: `test_captain_templates_dec20.py`, `test_confirmation_all_paths.py`. Founder: press Sync in Admin → WhatsApp → Templates once v2 is approved. |
| 2026-12-20 | **WhatsApp bot: one center, many cities; the basic questions answered anywhere.** The bot now works in the names customers know. The city list (first contact, `Choose City`, `Change City`) is `city_pricing.public_cities`; a typed city (typos, `Greater Noida`, a served city inside a sentence) matches that list, then `price_city_of` gives the pricing city (the center's own sheet key). `data.city` / the CRM tag / `users.preferred_city` hold the customer's own city name, `data.price_city` and `self.services.city` hold the pricing city, so prices come from the covering center (`_pricing_for`, `_apply_city`). A saved tag that is only a center's management name (`Delhi/NCR` once the center lists covered cities) is not a public city: it is asked once, then replaced. Location (pin / live pin / saved address / typed address + pincode) still decides the center, MAP PIN first; `_resolve_service_center(..., city=)` lets a picked city route a pin-less address when exactly one center covers it, and a pincode nobody lists never blocks. Scenario (i): the serving center covers the picked city (even if the shared place name is another city it covers) → the pick stays everywhere. Scenario (ii): the pin belongs to ANOTHER center → routed there silently, city corrected with `display_city_for` (a city that center covers named in the shared place / address text, else its only/first covered city), prices switch to that center's sheet, chat + customer tags follow, saved address city is that name, and there is no `That location is in …` line. The summary and the `Booking confirmed` / prepaid messages show `🏙 City: <name>` (the `🏢 Center:` line is gone); `create_quick_booking` gets `city=` so `booking.display_city` is stored; the bot's quote still goes through `quote_visit`, so the distance charge uses the serving center's own free-km / per-km numbers and the summary total equals the booking. New intents in `whatsapp_intent.py` (CITIES, CHANGE_CITY, SERVICES, POLICY, PAYMENT, HOW; POLICY wins over HUMAN/CANCEL so `cancellation policy` is a question, not `cancel my booking`): `which cities` / `do you serve X` (live list, `Yes — we serve X`, an unserved city = one coverage lead + coming soon, a plain line mid-draft so the draft survives), `change my city please` (re-opens the list, keeps the vehicle, re-prices), `what services` / `what's included in <service>` (live catalogue as the city sells it, the service's own description), `cancellation policy` (fees and lock hours read from the admin booking policy), `payment options`, `how does it work`, `<city> price` (that city's list at its own sheet, chat city unchanged); timings/plans/agent already existed. All are answered at any step including before an account exists and at the first city question, then the current step is offered again. Tests: `test_bot_multi_city.py` (10), `test_bot_faq_intents.py` (12); `test_city_no_repeat.py` assertions moved from `Center:` to `City:`. |
| 2026-12-20 | **Changing a center's opening hours / slot length no longer dead-ends — bookings move with the change.** Before: a center edit (or the platform Slot Length) was refused while upcoming bookings, slot overrides/closures or scheduled capacity sat in the old slots (`BookingService.slot_change_blockers`, audit SLOT-01). Now `app/services/slot_change_service.py` (`SlotChangeService`) plans and applies the move. **Preview** (no writes): `POST /service-centers/{id}/slot-change/preview` (section `service_centers` edit + center scope) and `POST /booking-policy/slot-change/preview` (admin) return every upcoming booking old → new time (a multi-car visit is one row), over-capacity warnings (warn, never block), overrides/closures/holds/scheduled-capacity that follow, conflicts, who would be notified, and a `token`. **Mapping rule** (`map_slot`): the new slot that CONTAINS the old slot's start; none does (hours start later / end earlier) → the NEAREST start (ties → earlier), i.e. snap to the first/last slot. **Apply**: `PUT /service-centers/{id}` / `PUT /booking-policy` with `move_bookings: true` (+ `plan_token`, `notify_customers`) writes the center/setting AND remaps everything in ONE Mongo transaction (`SettingRepository.upsert` now takes a session): bookings still to be done (awaiting payment / pending / assigned / rescheduled) get new `scheduled_slot` / `slot_start` / `slot_end` / `seat_key.slot_key`, an exact `estimated_start_at` stays when it still fits else becomes new start + visit offset, reminder markers reset; jobs underway or done today only have their seat re-filed (nobody told); overrides/closures re-filed under the mapped slot (merge: closed wins, capacity override dropped), counter rows for vanished keys and their holds deleted, scheduled capacity changes remapped (sums). Each booking is guarded (`slot`, status, `updated_at`) — a race aborts the whole transaction (nothing half-done). Post-commit: capacity re-split (`rekey_for_current_slots`), `reconcile_slot_counters(repair=True, center_id=…)` (new optional scope) recount, a history row per booking, audit `MOVE_BOOKINGS_FOR_SLOT_CHANGE`, customer `reschedule_confirmation` (12-hour times, captain/status unchanged), captain `captain_job_changed`, in-app notice to managers. Without `move_bookings` a save that would move bookings answers 400 with an actionable message ("…moves N upcoming bookings… confirm the move to save"); a save that moves nothing is unchanged. Two cars of one customer landing in one slot are listed as `conflicts` and refused up front. Admin UI: `MoveBookingsDialog` ("Move Bookings To The New Timings", booking table grouped by date, warnings, Notify switch, "Move Bookings And Save") opens from Admin → Service Centers → Save Changes and Admin → Pricing → Booking Rules → Slot Length when the preview says something live is affected. Tests: `test_slot_change_move_bookings.py`. |
| 2026-12-20 | **WhatsApp city options + legacy combined city tags (Part J).** Every bot city picker (first contact, change city, booking-time, lead ask) is built by one `_city_rows`/`_send_city_list` from `public_cities`: up to 9 cities + "My City Isn't Listed"; more are paged 8 at a time behind a "More Cities ➡️" row (`city:more:<offset>`, max 10 rows, titles ≤24); "which cities" lists up to 40. A city TYPED by its center's own (management) name that isn't on the pick list (e.g. "Noida" when the center lists only its covered cities) is still served — never a coming-soon lead (`_typed_management_city`, via `resolve_city`). Old combined tags ("Noida/Greater Noida", also `,` `&` `+` `and`): `city_pricing.city_tag_parts / legacy_city_parts / city_tag_matches / matching_city_tags / city_tag_regex / booking_display_city` — read-time only, no rewrite, no boot task. Bot: a tag naming ONE pickable city is adopted silently, 2+ is asked ONCE between just those ("Which one are you in?"), none = today's behaviour. Filters: WhatsApp inbox city filter, admin customers list city filter and campaign audience city each count a combined-tag record under every city it names (one record, KPI totals unchanged). Customers' booking lists/detail get a read-time `display_city` when none is stored; `display_city_for` reads a legacy tag's parts. Admin → Service Centers: when a center lists covered cities but not its own name, "Cities Covered" offers a one-tap "Add “<city>” As A Customer City" chip with the line "Customers only see the cities listed here." Tests: `test_bot_city_options.py`, `test_legacy_city_tags.py`. |
| 2026-12-20 | **Admin "Check Cash Mismatches" — fix a captain's recorded cash from the app.** The reported case: the customer paid ₹1,800 on the spot (the captain gave ₹9 off), the job was completed at ₹1,809, an admin recorded the ₹9 as a discount on the service only (no wallet credit) — the booking received ₹1,800 but the captain stayed recorded as holding ₹1,809 (the manager's Take Cash). The rules and the one guarded write now live in `services/captain_cash_reconcile_service.py` (shared by the repair script `app/scripts/reconcile_captain_due.py`, which keeps its output). `GET /payroll/captain-cash/mismatches?captain_id=&center_id=` (reads only; Finance view) lists completed captain-done bookings where recorded cash is above `amount_paid`, split into fixable and needs-a-decision (the customer was credited the difference in wallet money; the manager already took all/part of that cash). `POST /payroll/captain-cash/reconcile {booking_ids}` (Finance edit, admin always) re-reads and re-classifies each ticked booking at the click, lowers `captain_cash_collected` and the cash bucket to what was received, lets the captain's own pay wallet follow (`settle_captain_wallet`), and writes a history row ("Captain cash corrected from ₹1,809 to ₹1,800 — on-the-spot discount of ₹9") plus a `CAPTAIN_CASH_RECONCILED` audit entry; idempotent, guarded per booking, never touches the customer wallet, totals, discounts or other bookings, never a boot task. Admin pay page → Summary → "Check Cash Mismatches" (tick, confirm line "Captain Cash Will Change From ₹1,809 To ₹1,800. No Wallet Change.", live refresh of the figure). 6 new tests in `test_captain_cash_reconcile_admin.py`. |
| 2026-12-20 | **SEO city landing pages (Part L): one page per served city, owned by the admin, not in the navigation.** `/car-wash-in-<slug>` (e.g. `/car-wash-in-greater-noida`) is generated for every customer-facing city (`GET /service-centers/cities/public`; the home city, Indore, has none — the home page is its page, a second one would compete). It is the SAME page for crawlers and visitors (no user-agent logic): H1 "Doorstep Car Wash In {City}", the city's own live prices by car type (`GET /services?city=`, via `groupServices`/`priceFor`), what each wash includes, How It Works, FAQ (cancellation answer from the live policy via `cancelAnswer`; water/electricity line; a Waterless line only when a waterless wash is on sale there), areas only when real, one flat gold CTA "Book A Wash In {City}" → `/book?city={City}` (`useCityFromLink` in `QuickBookFlow`: a served name is chosen before the flow asks; a signed-in customer's saved city and staff are never changed by a link), a row linking sibling cities. Not promoted: no navbar/hero link — only a small footer "Service Areas" link to `/service-areas` ("Where We Wash Cars", lists every city) and the sibling row. Words in the DATABASE (settings key `city_pages`, dedicated routes only — `PUT /settings` refuses it): public `GET /content/city-pages` (enabled cities, computed defaults on read, never seeded), admin `GET /content/city-pages/admin`, `PUT /content/city-pages/{slug}` (website section; intro ≤800, ≤6 extra questions, ≤30 areas, on/off; audited); Admin → Website → City Pages edits it. Default intro/hours/areas are computed on read (areas default to zone names only for a center that serves just that city). Build plumbing: `scripts/generate-cities.mjs` (first step of `npm run build`) writes `src/seo/cities.generated.json` (title ≤60, description 140–160 from that city's wash names, lowest price and the admin's first sentence if written); if the API is unreachable the last committed file is kept and the build never fails or loses pages. `PageSeo`, `generate-sitemap.mjs` (priority 0.8) and `prerender.mjs` all read it; `entry.tsx` renders each city page with its prices; `prerender.mjs` also writes every served city into the site's `areaServed` structured data (the same list /service-areas shows). `vercel.json`: `/car-wash-in-:slug` → `_pages/car-wash-in-:slug.html` and `service-areas` in the page rewrite list (verify with curl after the first deploy). A switched-off or removed city has no page (404) and no sitemap entry from the next build. Tests: `test_city_pages.py` (defaults, no write on read, edits, on/off, RBAC, strict input), `test_deploy_never_overwrites.py` covers `city_pages`. Honest limit: cities that share one price sheet and have no admin-written intro read alike apart from the name — the intro/areas/FAQs the founder writes per city are what make each page unique. |
| 2026-12-20 | **Money single-source-of-truth design written — `docs/MONEY_SINGLE_SOURCE.md` (design only, no code changed).** Read-only audit of every stored money field/collection, who writes and reads it, and where it drifts: one booking carries ~100 money keys, ~35 of them stored derivations updated by hand from 26 backend files (70 write-style lines; post-write hooks `settle_captain_wallet` ×7, `after_booking_money_change` ×12 must be remembered by each writer); Analytics (completion-day `total_amount`), Finance/Collections (scheduled-day `paid_cash+paid_online`), payroll cash (`captain_cash_collected−returned`) and the Discounts report (entry day) measure different things on different calendars — the ₹1,809/₹1,800 captain cash and ₹5,025/₹4,949 Finance gap are the same bug (a discount recorded after the money was recorded). Target: append-only per-booking money events (the existing `booking_adjustments` grown into `booking_money_events`: paise, `ist_day`, `corr`, unique `key`), one intent-based writer, one reader module `money_ledger.py` (balance / period earned|received / reconcile / captain position / discounts / payroll base) used by every screen, an embedded `bookings.money` cache; wallets, payroll, Razorpay and finance entries stay; 0 new collections. Staged: 0 invariants + cross-screen agreement test + read-only Money Health report, 1 single writer, 2 dual-write, 3 admin-run backfill + parity report, 4 readers switch under shadow flags, 5 retire fields; Stage 0–1 can ship first. |
| 2026-12-20 | **A discount never credits the customer's wallet (Part M).** Founder: a discount recorded after payment only means the customer gave less at the location — it must never put money in their wallet, whatever the booking's status. `MoneyService.settle_after_discount` is now the ONE money step of every discount path (manager/admin Give Discount, the captain's on-the-spot discount, an admin edit that adds a discount, a customer edit that re-prices a coupon); it wraps `on_price_change(discount_drop=…)`, which can no longer post a wallet credit for the discount part (`credit_cap` defaults to 0; a mixed admin edit passes the cap for its removed-service part only, so a removed service still refunds the wallet by its old rules). Where money already paid above the discounted bill goes: (1) the cash the captain still holds comes off his figure (`captain_cash_collected`, Take Cash, his wallet); (2) cash the customer simply gave less of leaves the recorded money RECEIVED with the discount — `amount_paid` and `paid_cash` drop so received == the new total and Finance counts no phantom money (also when the cash was already handed in, or on a manager's own job); (3) only money that arrived ONLINE (or wallet balance spent on the booking) becomes `refund_due_amount` (+ `refund_due_at`) on the booking — staff-only (hidden from customer/captain serialisers), capped at what the customer really paid less what a manager already paid back, an in-app notice "Refund ₹X Due To The Customer (Paid Online)" to every admin, a history row and the Discounts Given report's new `refund_due` block. Lowering/removing the discount uses the refund due up first (they already paid it); a tip or add-on never does. Admin `POST /bookings/{id}/refund-due/resolve {note}` marks it settled by hand (history + audit `SETTLE_REFUND_DUE`; no wallet). `payback: "wallet"` on `POST /bookings/{id}/discount` is refused with 400 "Discounts Never Go To The Customer's Wallet" (the "Add To Wallet" button is gone from the Give Discount dialog; "auto" = the captain's cash when he holds it, else discount-only; "none" = discount only). Audit of every other wallet writer: overpayment credits (a customer who paid MORE than was due, a duplicate online payment), cancellation refunds / late-cancel charges, manager paybacks and the cancellation-charge waiver/reduction (`charge_reduced`) are not discount paths and are unchanged — see the report for the founder decision on the last two. `captain_cash_reconcile_service.correct_booking` now cuts the by-method cash only by what is still above the received amount (a post-fix discount already did it). `app/scripts/discount_wallet_credits_report.py` (read-only, `--allow-remote` for a remote DB, never writes) lists the past discount-caused wallet credits so reversals can be decided by hand — nothing is reversed automatically and nothing runs at deploy. Tests: `tests/test_discounts_never_wallet.py` (25: every path × status incl. cash held / handed in / online / group / plan-covered, the reported ₹1,809 → ₹1,800 case, refund-due lifecycle, RBAC, static scan that discount paths reach money only through `settle_after_discount`). |
| 2026-12-20 | **Finance and Analytics reconcile, line by line (Part N).** Founder: Analytics showed ₹4,949 for the day, Finance ₹5,025 — "it should give the exact same amount on both sides". They are different measures by design: Analytics **Earned** = billed `total_amount` of bookings COMPLETED in the period (completion day, after discounts, tips in); Finance **Money Received** = `paid_cash + paid_online` of non-cancelled bookings SCHEDULED in the period, minus manager paybacks (Collections' `net_collected`). New `app/services/revenue_ledger.py` (`RevenueLedger`) is the single place that defines both and bridges them to the paisa: Earned is read through the very function Analytics uses (`KpiService._window_totals`), and per booking the difference `received − earned` goes to exactly one named line — `paid_ahead` (in Finance's window, not completed in the period), `completed_off_day`, `wallet` (paid from wallet credit), `not_collected` (completed, money still due) and `above_bill` (received recorded beyond the bill — a discount recorded after the money was; should be ₹0). `unexplained` is 0 by construction. Routes `GET /admin/finance/reconciliation` and `/reconciliation/lines/{line}` (finance section). The ₹76 of the founder's day is reproducible as ₹67 paid ahead + ₹9 recorded above the bill (the captain completed at ₹1,809, the customer paid ₹1,800, a ₹9 discount was recorded afterwards). Source: a discount after payment now cuts the by-method received money with the bill (MoneyService.on_price_change, Part M) so `received == bill`; the Part K repair (`CaptainCashReconcileService`) gained the wider "received above the bill" kind (any completed booking, manager-done too; wallet credit / refund flag / online surplus are left for a decision), reachable from Finance's `above_bill` line and from a captain's Check Cash Mismatches. UI: Finance card renamed **Money Received (Bookings)**, new "Earned Vs Money Received" panel under the cards (each line drills to its bookings); Analytics hero renamed **Earned Today** / **Revenue Earned**. Tests: `test_revenue_reconciliation.py` (screenshot case, every line kind, seeded random mixes × all centers/each center, source path for 4 cash/online cases, repair). Production data was never read — the ₹9 + ₹67 split is the code-and-test explanation of a gap of exactly this shape. |
| 2026-12-20 | **Money reuse inventory written (Part P) — `docs/MONEY_SINGLE_SOURCE.md` §5 "Reuse Inventory (12-20)", read-only, no code changed.** Counted how many times each money rule is written so the single-source plan reuses what exists: stored bill total written in 12 places in 4 files; received/due/paid-status in ~21 write sites in 8 files; captain cash in 9; captain/platform split hand-adjusted in 11; a discount on a booking applied 5 ways (two ~45-line copies); tips 2 ways; price-per-car-type in 8 backend functions + 14 screens; completed revenue summed in 9 places, received 3 formulas, due 3, discounts 3, plan revenue 6 readers over 2 ledgers; payroll hook at 10 call sites. Already right and to be copied: `apply_payment` (1 function, 5 callers), `CustomerWalletService.post` (1 poster, 13 call sites), `compute_travel_quote`, `settle_captain_wallet`, `split_whole_rupees`. Plans/society already hold base + discount + paid + refund in one row (`payment_orders`, `society_payments`) — one reader, no new table; shop money is outside Finance/Analytics. Storage mapping adds 0 collections (only an optional embedded `money_ack` marker). Admin Bookings "Money Check": 11 row-only checks (0 queries) + 9 batched cross-table checks on existing indexes, the booking's own received amount as the reference, per-check Fix (Legacy Correction), and a payroll-paid guard ("Needs Your Decision: Payroll Already Paid — Add A New Dated Entry?"; today `sync_commission` posts a delta even for paid bookings, payroll_commission.py:134–148). Stage 0–1 task list with owner groups, conflicts and protecting tests; 11 divergences logged (e.g. `_lower_carriers` leaves `paid_cash`, captain Earnings cash basis, bot pay-link amount, missing loadtest harness). |
| 2026-12-19 | **WhatsApp bot never re-asks a known city; the booking location beats the chosen city.** The booking draft now takes its city from the draft → first-contact city (`whatsapp_conversations.city`) → the customer's saved city and asks only when none is known (it used to start empty, ignoring the first-contact answer). The vehicle list reads "📍 Booking for {city}" with a "🔄 Change City" row; typing `city`/`change city` works any time before booking (a Change City button also on the menu when a slot is free); changing keeps the vehicle, clears the priced service (re-picked at the new city's prices), releases a held slot and persists the new city. A pin, saved address or pincode in a DIFFERENT served city routes the booking to that city's center, prices it from that city's sheet via the same quote path (re-quoted before confirmation, one line: "That location is in Indore — booking with our Indore team. Prices updated.") and auto-corrects `whatsapp_conversations.city`/`preferred_city` and the customer's saved city; a location outside every served city books nothing, saves a coverage lead and keeps the chosen city. Website quote already followed the address (verified + test, no change). Fixed a crash: a shared pin outside every service area raised on a missing pincode in the center lookup instead of asking for one. |
| 2026-12-18 | **"What's Included" / "Not Included" per city.** A service's city sheet (`city_pricing.<city>`) can carry its own `include_item_ids` and `exclude_item_ids` (missing = follows Primary; an empty list is a real empty override; unknown tile ids dropped; an item can't be on both lists; the server writes the text description from the included names). `localized(service, city)` overlays them on the public view, so the public catalogue with `?city=`, booking pickers' What's Included popup, the landing popup, cards and the WhatsApp bot pick the city's lists up with no further change; raw `city_pricing` stays admin-only. A request that only changes the lists leaves price/availability/cash setting alone and a price-only edit leaves the lists alone; `copy_city` carries a source city's own lists, a price copy from Primary never wipes a city's own lists; a tile used only by a city override can't be deleted. Admin → Services city view: the Edit dialog (button now reads "Edit") has a "Same As Primary" / "{City} List" section starting from the Primary lists with the existing tile picker, and the row shows a "Custom Includes" chip. One UI toggle covers both lists (the picker edits them together); the API allows either alone. Combos have no include lists; add-ons don't show the section in the dialog. |
| 2026-12-18 | **Admin can change the captain at any status; honest "done by" labels.** `BookingAdminEditService` (admin only — manager/supervisor refused) gains a Captain change at every status: assigned / on the way / started → same job continues with the new captain (photos and times kept, old captain's late-start penalty handed back, both captains told); completed → old captain's earning/commission reversed and the new one credited through the settle_captain_wallet/payroll helpers (captain + platform = total unchanged; cash the old captain collected stays recorded with him and is never counted twice); when the old captain's pay was already paid or invoiced it comes back through the existing payroll RECOVERY LINE (a deduction on his next pay; the new captain starts at 0 on that booking — same as the old `captain_id` edit), refused only while a tip is shared with the old captain; multi-car visits move together; same-center captains only; can't be cleared mid-job (send the booking back to Pending). Jobs the admin/manager did personally have no `captain_id` — the washer is the commission captain: the Captain tab now sets/changes/clears that washer and the commission (old reversed, new credited, hand-settled/paid refused, old amount carried unless a new one is entered). Display: drawer reads "Done By Admin · name" / "Done By Manager · name" plus "Washed By: captain" or "Done Personally" (new display fields; `completed_by_role: "manager"` stays the money-path marker; old rows fall back to the person's own role); collections report has separate "Done by admin" / "Done by manager" rows; customers/captains never see the new fields. Status tab: any status selectable, no override tick, skipped steps saved in history as forced; forward moves to on the way/started/completed require a captain and fill the timestamps the system reads; completing goes through the normal wallet/commission settlement once ("Completed By Admin" badge). |
| 2026-12-18 | **SEO technical fixes.** `/offers` rewrite + pages.json + prerender + sitemap (was a 404); cancellation FAQ forced to the policy wording via `withPolicyAnswers()` in `faqs.ts` (the stale DB FAQ and `backend/app/seed.py` text still need editing); `/products` left out of the sitemap while the shop is offline (`requiresShop` in pages.json; `SITEMAP_SHOP_LIVE=true` at build time flips sitemap, prerendered intro and noindex together at launch); `/book` has a real prerendered H1 + 147-word `BookIntro` (also shown on the live page) and `/products` an honest "Shop Coming Soon" head; one merged Organization/WebSite JSON-LD graph (square `blussit-mark.png` logo, alternateName = "Blussit Car Wash" only, misspellings removed), `Service` only on home, policy pages BreadcrumbList only, opening hours kept, `geo` omitted until real office coordinates are supplied, `areaServed` = Indore only; sitemap `lastmod` from each source file's git date (omitted in shallow clones); HSTS `includeSubDomains`. No city pages yet (decision pending: data-driven pages for live cities only, one quiet "Service Areas" link; no hidden city text/structured data ever). |
| 2026-12-18 | **WhatsApp templates re-audited on Meta and re-wired.** Account: 65 → 77 templates (65 approved), business verified, quality GREEN. `blussit_booking_confirmed_v7` was never a submit error — Meta rejected it at once as `INCORRECT_CATEGORY` (the "keep water and electricity ready" line in the body reads promotional); the name is burned. New approved versions wired in `whatsapp_crm_service.py`: booking confirmed **v8** (the water line moved to the footer; fallbacks v6, v5; v7 only in the burned/superseded list), captain assigned **v6** (+ service code), captain on the way **v8** (+ code), captain arrived **v3/v4** (service code as a sentence — a bare "Service code: ####" line is read as verification-code content and rejected), captain released **v6** (shorter). The mapper always uses the newest approved version of a name; older templates are sent only their first N params so nothing breaks if a newer one is unavailable. `BookingService._notify_captain_arrived` now sends the real service code (was discarded). Staff passwords: password/OTP wordings can only be AUTHENTICATION on Meta (7 old UTILITY ones were rejected); `blussit_staff_login_code_v1` (AUTHENTICATION, Copy Code button; ≤15 alphanumeric) is used, `.env.production` `WHATSAPP_TEMP_PASSWORD_TEMPLATE_NAME` points at it, longer/symbol passwords skip the template and the credentials panel says to share it manually. `blussit_team_update_v1` was filed MARKETING by Meta (higher cost, frequency caps, opt-outs) and is deliberately NOT used for ops alerts; manager new-booking alerts already have approved UTILITY `blussit_manager_new_booking_v2`; `blussit_captain_new_job_v1` / `blussit_captain_job_changed_v1` (UTILITY, Open Job button) were still in review — wire them when approved. |
| 2026-12-18 | **Tip can be shared with the captain.** Adding/editing a tip on a completed booking with a captain offers "Share With Captain" (off by default; Whole Tip or an Amount ≤ tip): `total_amount` still rises by the whole tip, `captain_earning += share` and `platform_earning += tip − share` in the same write (conservation kept), stored as `tip_captain_share`/`tip_shared_by` with a history entry. The captain's cash-in-hand never includes the tip (the business received it); his share is a plain wallet credit shown as a "Tip on booking …" line, payroll captains get a "Tip" ledger row ("Tip Reduced" for a reduction), commission base still excludes the tip, he gets an in-app (no WhatsApp) "You Received A Tip" notice and one on change/removal. A share already on a paid invoice can't be changed (use a bonus/deduction on the pay page). Admin edit and on-site add-ons re-add the share when they rebuild earnings. No option on jobs without a captain. |
| 2026-12-18 | **Staff discounts visible portal-wide + Discounts Given report.** Finance/collections/KPI/plan revenue already used what was charged (net of city + extra discount); refunds return what was paid. New `discount_report_service.py` + `GET /admin/finance/discounts` (admin / supervisor finance), `GET /analytics/discounts` (admin / supervisor reports), `GET /analytics/center-discounts/{center}` (manager's own center), filters period/center/staff; counts plan extras and booking discounts per staff, the automatic city discount on its own line. KPI overviews carry `plan_list_value`, `plan_discount_given`, `plan_extra_discount_given`; each pass is stamped with list price, city/extra shares, extra % and giver. UI: shared discount line ("₹1,600 → ₹1,268 · City Discount · Extra Discount (10% + ₹100) · By Name") on custom plan cards, Purchased Plans, manager Subscribers, customer drawer plans, KPI plans-sold; Discounts Given panel on admin Finance + Dashboard and manager Dashboard. Customers never receive who gave a discount (a leak of `discount_by` in the customer plan view was closed). |
| 2026-12-18 | **Plan checkout logs the visitor in, then pays in-page.** `PlanLoginModal` verifies the mobile with the normal OTP login (new number → account with the typed name; existing customer's typed name ignored; business/staff/inactive guards), then the authenticated `POST /plans/build` runs and the Razorpay modal (`payWithCreatedOrder`) opens on the same page; success → "Plan Active" → dashboard. A dismissed modal reuses the open order; PRICE_CHANGED re-quotes. The visitor payment-link code path is removed from the customer UI. |
| 2026-12-18 | **Shop cancellation rules.** Customer cancels only before packed (own cancel keeps the shop-setting fee on prepaid orders); packed/shipped → API 409 "Order Is Packed/Shipped — Contact Us To Cancel" and the order page shows that line with a prefilled WhatsApp link (Terms updated). Admin can cancel any status before delivered (packed/shipped need a reason; shipped = admin only; delivered/cancelled/returned never): for PREPAID orders the dialog has an optional "Cancellation Fee (₹)" (default 0, "Apply Standard ₹X"/"No Fee", live "Refund ₹X · Blussit Keeps ₹Y", 0 ≤ fee ≤ paid; fee = paid → no Razorpay call), COD/unpaid get no fee fields, managers (≤ packed) refund in full; fee/refund/decider saved on the order, history, audit. Shipped cancel: courier withdrawal best-effort (failure never blocks; already-out parcels show "Return To Origin Needed"), stock NOT returned until an admin presses Return Stock (once, atomic, audited); packed cancel returns stock immediately. Supervisors with shop edit can cancel packed (with reason) but not shipped/with fee. |
| 2026-12-18 | **New center + its manager in one step.** Center create (admin only) has a "Center Manager" block: New Manager (name, mobile, optional email; server-generated temp password sent best-effort via the existing temp-password WhatsApp template and returned ONCE in a copyable "Center And Manager Created" panel with login page + ID), Existing, or Add Later; duplicate phone/email/business number refuse the manager but still save the center (panel says so + Add Manager). Center list has a Manager column: "No Manager Yet" → Add Manager, or the manager's name with Reset Password. `center_manager_service.py`; create-manager/reset routes admin-only. The template carries only the password (no URL/ID), so the panel is the reliable handover; resets are not WhatsApped (existing in-person rule). |
| 2026-12-18 | **Extra discount on staff-sold plans.** Staff builder (`POST /plans/build/staff` + staff quote) and the custom-plan carts take `extra_discount_percent` and `extra_discount_amount` (both optional, together allowed; the old ₹ discount field is now the ₹ one). Maths in `CustomPlanService._price` (the single pricing function): city price × counts → city tier % → extra % on the remainder → minus extra ₹, whole rupees, floor ₹1; the manager's existing 50% plan-discount cap now applies to the extra against what the tier left (admin: only the ₹1 floor). The extra, who gave it and their role are stored on the cart/plan/pass and in the audit row (every step); revise keeps the tier recalculated for the new count and must resend the extra, renew starts with none unless given. Customer/visitor endpoints refuse the fields (403). UI: shared `ExtraDiscount.tsx` ("% Off" + "₹ Off", live Subtotal → City Discount → Extra Discount → Total). |
| 2026-12-18 | **City Offered toggle fixed for slash cities; City filter on Service Centers.** `PUT /services/{id}/cities/{city}`, the combo equivalent and `POST /service-centers/cities/{city}/copy` now take `{city:path}` — a city like "Delhi/NCR" was split into extra segments after Starlette decoded `%2F`, matched no route and answered the generic "That address does not exist." 404. `GET /service-centers?city=` (case/space/dot-insensitive via `city_key`, combined with search/archived/paused/active_only and a supervisor's `center_ids` scope) plus a "City" dropdown (All Cities) on Admin → Service Centers, options built from an unfiltered request, header "N Centers In City". Test hygiene: `test_center_queue_search_window_sort_and_stable_pages` collided with a real `BK0077` in full runs (unique `booking_number`) and now clears it first; `test_tip_on_manager_jobs…` no longer asserts that a captain job refuses a tip. |
| 2026-12-18 | **Monthly Plans flow reworked (visitor builder, per-city discounts, OTP checkout).** `/plans/monthly` and `/app/plans/build` open straight on Car Type → Washes (chips 2·4·8 + stepper, several wash types combinable) → live per-city price panel; no pincode and no login up front. The price city is the site's chosen city (`lib/city.ts`; a compact city select only when several cities are served and none is chosen). "Continue" opens checkout: Name, Mobile, Car Number, Location (resolves the serving center/city; a city change shows "Price Updated"), then the booking OTP popup and payment. Backend: `POST /plans/build/quote` accepts `city` and returns `tiers`; discount tiers are per city (`plan_discount_tiers_by_city`, falls back to `plan_discount_tiers`; `GET /plans/build/config?city=`, admin `GET/PUT /plans/build/settings`, `{city:null}` resets one); `POST /plans/build` accepts a visitor carrying the OTP proof (same code path as quick booking; business-number/staff-phone/inactive-account guards; a changed price is refused BEFORE the one-time code is spent) and returns a Razorpay `payment_link` — visitors pay through the link (full-page redirect + WhatsApp copy) because the in-page modal needs a signed-in customer; the link-callback page says "Plan active!" for plans; closing an abandoned plan voids its old payment link. Logged-in customers skip name/mobile/OTP. Admin: Plan Discounts card has a Default + per-city switcher ("Same As Default"). `/plans` now offers two choices (Build, Society); the old custom-plan cards are gone; society keeps its simple request form. |
| 2026-12-18 | **Add-ons never carry distance or prepaid; admin Services split and ordering; "What's Included" button.** Distance (travel) charge and prepaid/online-only are decided ONLY by a visit's wash lines (`is_addon` false), in quote, create, edit and staff on-site add-ons, in every city: an add-on can't trigger or waive either, stored flags on add-ons are ignored server-side and cleared on save, and the admin service form hides both controls for add-ons. The booking picker stays one list (add-ons still come through the "Add Extras" step and review); each row shows name + duration (+ Pay Online, Special Offer) on line 1 and a "What's Included" button on line 2 that opens a popup (include tiles with green ticks, red crosses for not-included, description bullets as fallback; doesn't select the row). Admin → Services: Washes | Add-Ons filter (counts; applies to Primary and each city view), add-on form shows only add-on fields, up/down reorder per group through `PUT /services/reorder` (admin or supervisor services.edit, audited) using the existing `display_order`; booking pages, API and landing follow it (landing keeps its old fixed order until the first reorder). |
| 2026-12-18 | **Tips on captain-completed jobs.** A manager (own center) or admin can add/change/remove a tip on any COMPLETED booking, not only manager-done ones (`BookingService.set_tip`/`_record_tip`; `bookingActions.ts` offers Add/Edit Tip on any completed car). The tip is business revenue and counts as RECEIVED money in the bucket of its own method (`amount_paid` + `paid_cash`/`paid_online`): `total_amount` and `platform_earning` rise together, nothing becomes due, the captain's earning/wallet/commission base/cash-in-hand don't change (`captain_cash_collected` is frozen at its pre-tip value). Admin edit stamps `tip_received` on captain jobs so a later edit treats the tip as received. Open founder question: does the captain get the tip? (not as built). |
| 2026-12-18 | **Lag fixes (frontend) and WebP images.** Measured cause of the lag was frontend, not backend (API ~40 ms typical, no 5xx over 6 h; the API process runs no sweeps). Fixes: route-level loading feedback (thin top bar + spinner, portal menus stay mounted while a page chunk loads), "Book A Wash" and footer links are router links (they were full page reloads), `routes/linkPrefetch.ts` warms Book/Login/customer-app chunks on hover/touch, a failed lazy chunk after a deploy reloads once (loop-guarded), `backdrop-filter` removed from navbar/tab bars/headers/buy bar (modal scrims are a darker solid), the hero wash animation starts after idle and pauses off-screen. On a throttled phone profile blocking time 3.2–4.6 s → ~1.0–1.2 s. Not done: the eager entry bundle still pulls shop + plan-builder code (~126 KB gz). Images: car-type pickers use WebP at 320 px (151 → 70 KB), logos 480 px WebP, one shared `components/ui/Img.tsx` (eager inside dropdowns, opacity fade, tinted placeholder, no layout shift); the four car-type images preload at idle and on Book hover/touch; booking catalogue queries have a 5-min stale time. Admin uploads (service/tile/product/banner routes) are re-encoded to WebP server-side (Pillow 13.0.0 pinned; ≤1600 px, q80, metadata stripped; small WebP, animated and captain/WhatsApp-campaign images untouched); `app/scripts/convert_images_to_webp.py` migrates existing stored images (dry run default, refuses remote DB without `--allow-remote`, never deletes originals). |
| 2026-12-18 | **WhatsApp city step can't be escaped by typing.** The chat stays on the city step (`await_lead_city`, booking-time `await_city`, plus a `city_pending` flag for idle timeouts) until a served city is chosen: a typed served city (typos, "in indore city", "Indore 452001", "indore mein", inside a short sentence) continues as if tapped; a plausible unlisted city (≤3 words) refreshes the single lead per phone and re-sends the coming-soon message + "Choose Another City"; anything else (greeting, "wash", question, digits, emoji, long text) re-sends the city list; cancel/stop/reset/restart and offers on/off still work; customers with a confirmed city are never re-asked. Root cause was the state being cleared after the coming-soon reply, so the next text fell into booking. |
| 2026-12-18 | **Admin revert releases the captain.** `BookingAdminEditService._apply`: sending an in-progress/assigned booking back to Pending/Rescheduled/Awaiting Payment releases the captain (to `previous_captain_ids`), reverses his money via the captain_cancel/reassign helpers, hands back the late-start penalty, returns stock taken at heading out, resets heading/arrival/geo/photo progress into a `progress_archive` (hidden from customers and captains), notifies the old captain ("Job Changed") and the center manager ("Needs A New Captain"); `admin_reopened_at` lets a past-slot booking be assigned again (the not-reached sweep skips it) and the booking drawer/queue offer Assign/Reassign to manager and admin. Revert to Assigned keeps the captain, resets progress, bells "Job Sent Back". Multi-car visits move together. Also fixed `_money` overwriting the restored platform earning. |
| 2026-12-18 | **Shop cancellation fee + Terms/Privacy rewrite.** A customer may cancel a shop order only until it is packed (admin/manager can still cancel through packed). A CUSTOMER cancelling a PREPAID order keeps `cancel_fee` (shop setting, default ₹100, whole rupees, admin-editable under Admin → Shop → Settings → Cancellation, exposed on `GET /shop/settings`): `ShopOrderService.cancel` computes `fee = min(cancel_fee, total)`, refunds `total − fee` through `_refund(order, why, amount)` (a refund of 0 never reaches Razorpay), and records `cancellation_fee` + `refund_amount` on the order, a timeline note, and the customer's bell/WhatsApp cancel text. COD, unpaid, admin/manager and system cancels refund in full. Customer order page shows "₹100 Cancellation Fee Applies — You'll Get ₹X Back" before confirming. Legal pages: `/terms` now has two top-level sections with an anchor nav — Washing Services and Shop Products (plus General and Contact); shop terms cover cancellation fee, no returns/replacements after delivery (only products whose page says returnable; defective products and empty bottles never), quality, safe use, pricing errors, refunds; washing terms add "Waterless Wash does not remove mud — up to 10 litres of water on request" (also on `/service-policy`). `/privacy-policy` rewritten to DPDP Act 2023 (what is collected, why, sharing incl. captain/center, Razorpay, Delhivery, Meta, SMS/OTP, Google; rights; safety; children; contact). `/cancellation-policy` points to the shop terms; checkout small print links `/terms#shop-products`; product pages say "No returns or replacements once delivered." unless the product allows them. `PolicyCard` takes `as="h3"`. |
| 2026-12-18 | **Build Your Plan replaces fixed plans; plans now follow city/center prices.** New `plan_builder_service.py` / `plan_builder_routes.py` (`/plans/build`): `GET /config` (public tiers), `POST /quote` (optional auth: vehicle type + `[{service_id,count}]` + center or address → per-wash city price via the ONE pricing function `BookingService._price_services`/`localized`, highest `plan_discount_tiers` percent whose `min_washes` ≤ total washes, whole rupees; a service not offered in that city is a 400), `POST ""` (customer; server reprices, `expected_total` mismatch → 409 `PRICE_CHANGED`; saves a custom-plan cart and returns the same order shape as `/payments/create-order`, settled through the existing `custom_plan` payment path), `POST /staff` (manager forced to own center / admin picks; link or cash, reusing the sell-plan code), `GET/PUT /settings` (admin or supervisor `plans_societies`; audited + settings history). Settings: `plan_discount_tiers` (default 4→5%, 8→10%, 12→15%; strictly increasing, ≤90) and `fixed_plans_open` (default **closed**: public plan list empty, new fixed-plan purchase/manager offer refused; renewals, autopay, upgrades and redemption of existing passes unchanged). The plan stores `service_center_id`, `service_city`, `discount_percent` and per-service locked `unit_prices`; `plan_consumption` now refuses redemption outside the plan's city (plans with no stored city = legacy, work anywhere). `CustomPlanService._price` is the single pricing function for staff-built carts too and prices at the cart center's city. Frontend: customer builder at `/plans/monthly` and `/app/plans/build` (pincode/saved address → car type → wash steppers → live quote → Pay; guests keep their cart through OTP), staff builder at `/manager/sell-plan` and `/admin/build-plan` (old fixed-plan manager page moved to `/manager/sell-fixed-plan`), "Plan Discounts" card + "Sell Fixed Plans" switch on Admin → Subscription Plans, fixed-plan entry points hidden while closed (landing, footer, dashboard, My Plans), SEO text for `/plans/monthly` rewritten. `payWithCreatedOrder` split out of `payWithRazorpay`. Society plans still use their own flat/rate-card prices (no city sheet) — founder decision pending. |
| 2026-12-18 | **Shop Live switch.** `shop_live` (generic `settings` collection, default **offline**, 15 s cache, offline if unreadable); `GET /features` exposes it, `GET/PUT /admin/shop/live` admin-only, each flip audited (`SHOP_LIVE`/`SHOP_OFFLINE`) + settings history. Offline, non-admin users get empty storefront reads and 403 `SHOP_OFFLINE` on detail pages, cart quote/sync, wishlist writes, reviews and order creation; admins and supervisors holding `shop_orders`/`shop_inventory` bypass everything. Existing orders stay viewable/cancellable/invoiceable, webhooks and refunds untouched, payment verify deliberately not gated (money may already be captured). Frontend: `ShopGate`/`useShopState` show one Coming Soon panel on `/products`, product detail, checkout, wishlist and the landing shelf (runtime `noindex`, prerendered head unchanged); admin sees an "offline — only you can see this" bar and a Live switch (confirm dialog) on every Admin Shop page. Test fixtures seed the shop live centrally (`tests/conftest.py`). |
| 2026-12-18 | **WhatsApp unlisted city captures a lead.** "My City Isn't Listed" now asks "Which city are you in?" (`await_lead_city`, added to `_DRAFT_STATES`); the typed city is cleaned, fuzzy-matched (difflib 0.8) against served cities (a match continues the normal flow), otherwise saved through `CoverageLeadService.capture` (`service_interest="Asked on WhatsApp"`, one lead per phone with the latest city, same city twice doesn't inflate the count), conversation tagged `lead_city`, and the sweet coming-soon reply carries a "Choose Another City" button (WhatsApp's 20-char button cap). Empty/emoji-only text is re-asked once, then the city list is shown. |
| 2026-12-18 | **Razorpay audit fixes.** `refund.failed` marks the open refund-due/duplicate/parked row `failed` (still counted as owed, admin alerted once per refund id; a dashboard-started refund gets its own `refund_failed` row); `payment.dispute.*` is recorded as one `dispute` row per dispute id with admin alerts, no automatic money/booking action; shop verify and shop webhook settle compare amount+currency with the fee-bearer-aware `_covers` BEFORE capture; a webhook event stuck `processing` > 5 min is reclaimed by an atomic claim; the order sweep horizon is 7 days (after 48 h re-checked twice a day, bounded). Booking refunds remain manual by design (only shop orders auto-refund). `reportlab` added to `requirements-runtime.txt` (shop invoice PDFs would otherwise fail on Cloud Run). |
| 2026-12-18 | **Supervisors can use the admin UI.** `ROLE_BASE_PATH`/`roleHome` map `supervisor` → `/admin`; `/admin/*` and `/admin/shop/*` admit `["admin","supervisor"]`; `lib/adminAccess.ts` (mirrors backend sections) filters the nav, `AdminAccessGate` shows "You Don't Have Access To This", badge/lookup calls are gated by permission, `SupervisorBookingsView` reads `GET /bookings` (the center-queue endpoint is manager-only), `useCanEdit` hides create/edit/delete on Services, Vehicle Types, Combo Offers, Holidays, Service Centers, Service Zones for view-only supervisors. Known backend gaps left on purpose: `GET /analytics/services`, `/admin/shop/courier`, center-filter dropdowns without `service_centers`, `/notifications/preferences`, KPI customer drill-down, New Booking / Log A Done Job (manager-or-admin endpoints). |
| 2026-12-18 | **"What's included" gets 3 icons and badges.** Underbody Wash, Engine Wash, Mud On Tire Cleaning added to `DEFAULT_ITEMS` (35 total, seeded at boot); shared `ui/IncludeBadge.tsx` (19 px green tick / red cross, half over the tile corner, never covers the picture) used by the landing "See What's Included" popup — included tiles get the tick, picture-bearing not-included items render as 70 %-opacity tiles with the cross. |
| 2026-12-17 | **Captain start-window hard lockout removed — founder: track punctuality, never hold up the job.** `start_heading`'s `captain_start_lockout_hours` (default 4h past the slot's end+grace) used to flatly refuse to let a captain start at all once missed by that much, needing a manager's Unblock (`start_lockout_lifted`) first; that raise is gone from `BookingService.start_heading` — a captain can always start, the late-start penalty and KPI stage still apply exactly as before. The inline `_ensure_no_open_issue` exemption in `start_heading` now also exempts `captain_missed_window` (previously only `captain_not_started`), so the sweep's own escalation flag can't itself block the action that resolves it. `captain_reported_risk`/`captain_not_reached` are deliberately untouched — those still need a manager's decision first, exactly as before; only pure lateness is no longer a dead end. The sweep (`flag_late_to_start`) still escalates to `captain_missed_window` at the same threshold purely for manager-queue visibility — nothing reads it as a gate anymore. Frontend mirror: the captain app's whole separate "needs manager" dead-end state (`needsManager()` in `components/captain/jobState.ts`, which used to hide the Start/Arrive buttons outright and sort/count these jobs as stuck) is retired — `CaptainJobPage.tsx`, `JobListItem.tsx`, `CaptainJobsPage.tsx`, `CaptainTodayPage.tsx` now treat a missed-window booking like any other (just no longer blocked); `captain_reported_risk`/`captain_not_reached` still get the ordinary disabled-button "flagged" treatment via `blockedByFlag`, unchanged. Test: rewrote `test_start_heading_blocked_once_window_missed_by_days` (now `..._not_blocked_...`) and added a direct regression for the flag exemption, both in `test_captain_start_window.py`. |
| 2026-12-17 | **Admin can log a done job for any service center.** `POST /bookings/manager-log-completed` was manager-only (`require_manager`); now `require_manager_or_admin`, with a new optional `service_center_id` on `ManagerLogBookingRequest` — a manager's own center still wins (`current_user.service_center_id`), an admin has none of his own so he must pick one (`BookingController.manager_log_completed` resolves `current_user.service_center_id or payload.service_center_id`, 400 if neither). Frontend: `QuickBookFlow`'s `isAdmin` flag (the gate for the "choose a service center" dropdown and its required-field check) now fires for `mode="manager-log"` too, not just `"manager"` (`isAdmin = isManager && user?.role === "admin"`); the log-job submit payload passes `service_center_id` through the same way the quick-booking payload already did. New route `/admin/log-job` → the existing `ManagerLogJobPage`, with a "Log A Done Job" nav entry added to `AdminLayout.tsx` next to "New Booking". The form itself — discount, tip, payment method, captain commission, and the address picker's Google-Maps-link/coordinate paste — was already complete for managers; nothing else needed widening. |
| 2026-12-17 | **Supervisor RBAC widened, same day — full admin coverage + multi-center scoping.** Founder asked for "everything... finance, operations... not just shop", plus a supervisor restricted to specific service centers. `SUPERVISOR_SECTIONS` grew from 6 to 12: added `service_zones`, `plans_societies`, `finance`, `customer_care`, `website`, `reports` (full list now: `bookings`, `shop_orders`, `shop_inventory`, `whatsapp`, `service_centers`, `service_zones`, `services`, `plans_societies`, `finance`, `customer_care`, `website`, `reports`). New **center_scope** dimension, orthogonal to the section grid: `User.center_scope: list[str] | None` (`None` = every center, same breadth as admin; a list narrows `CENTER_SCOPED_SECTIONS = {bookings, service_centers, service_zones}` — the only sections tied to one `service_center_id` — to exactly those centers). `clean_center_scope`/`allowed_center_ids`/`ensure_center_in_scope` in `app/core/permissions.py`; existence-validated against real centers in both `create_staff_account` and `admin_update_user` (same pattern as `service_center_id`). Enforced via `allowed_center_ids()` (list queries: `service_center_routes.list_centers`, `booking_routes.list_all`) and `ensure_center_in_scope()` (single-object routes: center/zone/booking update-or-404, zone create, booking soft-delete/restore) — 404, never 403, on an object outside scope. A center-scoped supervisor also can't `create_center` at all (a brand-new center is by definition outside any fixed list). Deliberately NOT center-scoped: `list_recycle_bin`, `reconcile_slot_counters`, holiday CRUD (noted v1 limits, same spirit as the already-documented single-booking-detail gap).

Route retrofits for the 6 new sections, all following the established pattern (per-route dependency swap where already per-route; a new no-blanket sibling router where the original had a router-level blanket `require_admin`): `zone_routes.py` (4→`service_zones`, now center-scoped), `vehicle_type_routes.py` (3→`services`), `whatsapp_campaign_routes.py` (19→`whatsapp`, folded in), `subscription_routes.py` (8→`plans_societies`) + `society_routes.py`'s new `plan_section_router` (5→`plans_societies`, the old `plan_router` removed — fully superseded), `coverage_lead_routes.py` (2) + `content_routes.py`'s `contact_router` (1) + `complaint_routes.py`'s unscoped list (1) + `review_routes.py`'s `/admin/all` (1) → `customer_care` (all view, read-only), `homepage_config_routes.py` (1) + `content_routes.py`'s `faq_router`/`testimonial_router` (6) → `website` (all edit; `content_routes.py`'s generic `settings_router` deliberately excluded — too loosely-typed a bucket to delegate), `payroll_routes.py`'s 3 admin-only routes + new sibling routers `finance_routes.finance_section_router` (7), `franchise_routes.franchise_section_router` (4), `pricing_routes.pricing_section_router` (2, travel/per-km pricing — NOT `booking_policy_routes.py`, which stays admin-only forever by deliberate decision), `settings_history_routes.settings_history_section_router` (1) → `finance`, `analytics_routes.py`'s 6 admin-only KPI/report routes → `reports` (the `PUT /business-settings` route's old manual `if role != "admin"` body check was removed in favor of the `allow_section` dependency — leaving both would have wrongly blocked a permitted supervisor), `admin_booking_routes.py`'s new `booking_history_section_router` carries only the read-only `GET .../history` → `bookings.view`; its `PATCH` (edit anything on any booking) stays strictly admin-only, same reasoning as `permanently_delete_booking`.

Deliberately EXCLUDED from supervisor delegation entirely, regardless of section (unchanged from the first pass, reaffirmed): staff/user-account management (`user_routes.py`, `PUT /users/{id}`, `POST /auth/staff`'s role field) — a supervisor could otherwise escalate their own role/permissions or lock out other staff; the audit log; `booking_policy_routes.py` (the founder's own locked hours/price/discount/cancellation-fee numbers); `admin_booking_routes.py`'s `PATCH`; `content_routes.py`'s generic settings bucket. `app/main.py` gained 6 new `include_router` lines for the new sibling routers; total route count unchanged at 605 (every retrofit either moved a route to a new router or swapped its dependency in place — nothing added or dropped). Frontend: `SUPERVISOR_SECTION_LABELS` grew to 12 (`SupervisorPermissionsEditor.tsx`), each center-scoped section flagged "(center-restricted)" in the table; new `CenterScopePicker` (All Service Centers vs a checked subset) rendered alongside it in `AdminUsersPage.tsx`'s create/edit forms, with a form-level guard against submitting "Specific" with zero centers checked (that would silently resolve to "All" server-side, the opposite of what was intended). |
| 2026-12-17 | **Supervisor role — a fourth, admin-configurable staff role.** New `UserRole.SUPERVISOR`; a supervisor has no access by default, only whatever the admin ticks per section in `app/core/permissions.py`'s `SUPERVISOR_SECTIONS` (`bookings`, `shop_orders`, `whatsapp`, `service_centers`, `services`, `shop_inventory`), each as independent `view`/`edit` booleans (edit implies view; unknown keys dropped — `clean_permissions`, the only path anything client-sent reaches the DB through). `allow_section(section, action)` is the new dependency: admin always passes, a supervisor passes only if their own `permissions.<section>.<action>` is true, everyone else (including manager/captain) is refused — used only on routes that were already admin-only, never in place of a manager/captain check, so no existing role gains or loses anything. `CurrentUser.permissions` loads fresh from the DB on every request (same pattern as `service_center_id`), so an admin's edit to a supervisor's access takes effect on their very next call, no re-login needed. Retrofitted onto the already-admin-only routes in `catalog_routes.py` (16, → `services`, includes categories/combos/include-items), `service_center_routes.py` (5, → `service_centers`), `booking_routes.py` (5 of 6 → `bookings`; `permanently_delete_booking` deliberately stays admin-only, judged too irreversible for a first pass), and two new no-blanket-dependency sibling routers — `shop_section_router` (23 routes split off `shop_routes.admin_router`, → `shop_orders`/`shop_inventory`) and `whatsapp_section_router` (20 routes split off `whatsapp_crm_routes.router`, → `whatsapp`; `/tags`, `/settings`, and every `/templates*` route deliberately stay admin-only) — needed because a FastAPI router-level `dependencies=` blanket can't be bypassed per-route. `is_catalogue_editor` (gates whether the public, unauthenticated catalogue GETs show inactive/internal data) now also accepts a supervisor specifically holding `services.view`. Created via the existing `POST /auth/staff` (already blocked manager-created-supervisor by the pre-existing "managers can only create captains" rule) or edited in afterwards via the existing admin-only `PUT /users/{id}`; both just gained a `permissions` field. Frontend: `AdminUsersPage.tsx`'s existing Add/Edit Staff modals gained a Supervisor role option and, when selected, a `SupervisorPermissionsEditor` view/edit checkbox table (`components/admin/SupervisorPermissionsEditor.tsx`) whose section keys/order must mirror the backend's exactly. Permissions are configured fresh per account, not via a reusable template. Tests: `tests/test_supervisor_rbac.py` (8). |
| 2026-12-17 | **Shop orders get their own WhatsApp confirmations.** Four new events in `EVENT_TEMPLATES` (`shop_order_confirmed/shipped/delivered/cancelled`) with four new catalogue defs (`blussit_shop_order_*_v1`, UTILITY, own wording, own "View/Track Order" button to `/app/shop/orders/{id}`) — deliberately a separate family from the booking templates, never touching `whatsapp_conversations.state`, so a Shop message can never interrupt a wash-booking chat in progress; the only overlap is the same WhatsApp thread, same as wallet/subscription/booking messages already share today. Wired into `ShopOrderService._tell_customer` (renamed in spirit from "bell only" — now bell + WhatsApp) at the four moments that actually changed for the customer: order confirmed (COD at creation, online once `_apply_paid` clears), shipped, delivered (both pre-existing, previously bell-only), and cancelled (new — nothing notified the customer of a cancellation before this). Never fires for "packed" (nothing new to tell them yet). Until these four are submitted and approved on Meta, they fall back to the existing generic `blussit_service_update` template automatically (`event_template_if_ready`) — same mechanism every other event already uses while its dedicated template is in review. Submission itself needs an authenticated admin session against production (Admin → WhatsApp → Templates → Submit, the existing one-click flow every other template already went through) — not something this session could do from local dev, which is deliberately sandboxed off from real WhatsApp sending. Customer-side order cancellation was already blocked from "packed" onward (stricter than "once shipped") and the admin-only return/deliver path through `set_status` was already unaffected — both confirmed via a new test, not changed. Tests: `tests/test_shop_order_whatsapp.py` (5). |
| 2026-12-17 | **20 more "what's included" tiles** (founder's reference screenshots of a rubbing-and-polishing and a deeper interior-detailing checklist): Door Polish, Boot Space Cleaning, Body Rubbing, Body Waxing, Roof Rubbing, Grit Paper Rubbing, Bonnet Rubbing, Door Panel Rubbing, Headlight Polishing, Full Exterior Treatment, Logo Detailing, Tyre Cleaning, Seat Deep Cleaning, Roof Cleaning, Door & Panel Cleaning, Seat Belt Cleaning, Dashboard Cleaning, AC Vent Cleaning, Steering Detailing, Gearbox & Multimedia Cleaning — added to `service_include_service.DEFAULT_ITEMS` (now 32 total) with new hand-drawn SVGs under `frontend/public/img/includes/` in the same icon language as the original 12 (96x96 viewBox, same navy/blue/gold palette, car-body/door/seat/dashboard shapes reused and recombined). Since `seed_default_include_items` is a boot task that adds any default tile missing by slug and never touches one that already exists, no manual data migration is needed — the same 20 rows appear automatically (`is_system: true`, same as the original 12) the next time production boots on this code, exactly like the original defaults did; confirmed locally (32/32 present, every image path resolves, boot task is idempotent on repeat reload). |
| 2026-12-17 | **Delhivery re-verified ready.** Re-ran the exact same real booking attempt from 2026-12-10 (`ShopCourierService.book` against the known TEST- order ORD-000012) — same clean "insufficient balance" refusal, confirming auth/payload/pickup location are still all correct a week later; the wallet remains the only blocker. Also confirmed the two free, balance-independent connections still work: pincode serviceability (`check_pincode`, used in checkout) and tracking. Delhivery's own sandbox (`staging-express.delhivery.com`) needs a SEPARATE test token from the account manager — the founder's live token doesn't work there (confirmed 2026-12-10) — so there is no self-serve "test mode" short of asking Delhivery for one; the `create_shipment` TEST- re-test above is the next best, repeatable readiness check in the meantime. |
| 2026-12-17 | **WhatsApp's first-ever question is now the lead's city** (founder's call). `_send_lead_city_ask`/`_on_lead_city` in `whatsapp_bot_service.py` fire before name, before the menu, before anything else — any chat without `city_asked` yet gets the interactive list (served cities + "My City Isn't Listed"), independent of the booking-time `_ask_city`'s own "2+ served cities" gate (2026-12-14), which is unchanged and still only about pricing once someone actually books. Picking a real city tags `whatsapp_conversations.city` and carries straight on — a synthesised "hi" re-dispatch, so a brand-new number is asked its name next and an existing one sees the menu, with zero duplicated logic. "My City Isn't Listed" answers with a fixed "expanding soon" message and a Change City button that re-opens the list; no coverage-lead capture here, that stays the booking-time picker's own job. An already-registered phone (a website account that's never messaged WhatsApp before) is linked to the conversation on this very first turn too — otherwise its next message would see no `customer_id` yet, and a bare word like "cancel" could misread as a global reset instead of a real booking command. `_handle_message` is now a thin gate in front of the renamed `_dispatch` (the old body, unchanged); both features reuse the same `"city:"` row-id shape without colliding because the gate only claims a reply when `state not in ("q_city", "await_city")`. CRM side: `city` on `whatsapp_conversations`/`_convo_out`, `WhatsAppCrmService.set_city` (an agent's override — matched to the served spelling when it's a clean match, else kept as typed), a `city` filter on `list_conversations`, and `POST /whatsapp/crm/conversations/{wa_id}/city`. Admin Inbox: a city badge per row, a City filter dropdown (reuses `GET /service-centers/cities`), and a City `<Select>` in the customer panel. Tests: `tests/test_lead_city_tag.py`. |
| 2026-12-16 | **Three live pages were 404ing — fixed.** `/products`, `/plans/monthly` and `/plans/society` had no `vercel.json` rewrite to their prerendered `_pages/*.html` file (the existing rule only covered `plans\|book\|service-policy\|cancellation-policy\|privacy-policy\|terms`, and there was no rule at all for a nested path) — confirmed live on production, not hypothetical. Fixed by adding `products` to that rule and a new `/plans/:slug(monthly\|society)` rule; `robots.txt`'s stale `/services`-as-example comment updated to `/products`. Deep Cleaning and Rubbing & Polishing get real, same-page anchors in `ServicesShowcase.tsx` (`#deep-cleaning`/`#rubbing-polishing` on whichever card matches by name — no new page, reuses the landing page's existing hash-scroll retry loop) so `PageSeo.tsx`'s `HOME_NAV`/`SiteNavigationElement` can name 4 sections (Services, Products, Rubbing & Polishing, Deep Cleaning) instead of 2 — a same-page anchor is a weaker signal to Google than a real URL, so this is best-effort. "Rubbing & Polishing" itself still has no card today (it's sold only as the "Exterior Polish" add-on) — an admin un-flagging it as a normal, non-addon service in Admin → Services is enough to make it appear; the ranking/anchor logic (`CARD_ORDER`/`anchorIdFor`) was written to match by name generically, not for one specific service. |
| 2026-12-15 | **Welcome animation, superseded same day.** The Mercedes car-wash version below shipped, then the founder asked for a logo-reveal instead; it's kept at `public/splash-carwash.html` (point `index.html`'s XHR back at it to bring it back) but no longer loads. |
| 2026-12-15 | **Welcome animation, on the real logo, each letter drawing itself (four rounds the same day — see below for the earlier two).** The brand file (a vector trace of the wordmark, `public/img/blussit-logo-source.svg` — one black compound path covering every letter and their cutouts, one gold path for the B's flag and the i's dash) is split into its 8 + 2 natural subpaths and inlined into `public/splash.html` (each shape also written once more, whole, for the fill and the shine's mask to `<use>` — so the markup never repeats the same long path data). A thin golden line actually traces each letter's boundary, all at once — one `pathLength="100"` path per piece, one shared `stroke-dashoffset` keyframe, so a short letter and a long one are drawn at the same pace and still finish together, no per-path length measurement needed. A clip-path version (transform-only, so it never has to repaint) was tried in between for lightness, but it only wiped each letter's finished outline into view rather than visibly drawing it, which read as a single pop rather than a line being drawn — so it's back to the true trace; measured smooth on a production build even with the CPU artificially slowed down 4x, so the honest fix for weight was elsewhere (below), not the drawing technique. Solid black and the original gold then rise up from the baseline into those lines; one shine, masked to the exact silhouette, crosses the finished mark; it then holds a moment before flying into the header — `fly()` in index.html, untouched since the first splash. The backdrop is white (the mark keeps its true black-and-gold rather than a white stand-in); no blur on the lines — at the size it's shown, the trace's own edges read clean. `go()` no longer waits on a font load it doesn't need (the artwork is paths, not text) — the real weight the founder felt was that wasted wait plus the path data being repeated three times over; both are gone. ~3.2 s plus a 0.76 s fly. |
| 2026-12-15 | **Welcome animation — the Blussit mark draws itself (superseded same day, see above).** Web-font (Outfit) stand-in for the wordmark with hand-placed accents; replaced in place by the real-logo version — its own commit on this branch is the only record of it now. |
| 2026-12-15 | **Hero car.** `HeroWashScene` keeps the drawn, animated wash; the car is a black boxy 4x4 in the Thar's shape (the founder's choice): flat hard top, upright windscreen, squared flares, spare on the tailgate, side step, no roof carrier and no maker's badge; foam covers the tyres and spare too. It stays SVG: a photo-real version was tried and rejected by the founder. |
| 2026-12-15 | **Public footer.** Navy (`#0A1A34`, matched to the picture) with a rendered, unbranded SUV carrying the Blussit logo (`public/img/footer-car-*.webp`; the render is AI generated, the logo composited from our own file). Words sit on the empty left of the picture from 1024px and stack above it below that; the car drives in once on scroll (`.footer-car`, transform and opacity only, off for reduced motion). The button is **Shop Products** (was Society Plans, which stays in the Plans column). Equal gaps around the car makes line and the products shelf: 56px desktop, 40px phone. |
| 2026-12-15 | **Car makes line on the landing page.** `TrustedBrands`, under the services: "Trusted By Owners Of" over the Audi, BMW, Range Rover, Mercedes-Benz and Jaguar marks in light grey (`public/img/brands/*.svg`, trimmed from Simple Icons and Wikimedia Commons; the marks are their owners' trademarks). The wording is deliberately "owners of": the makers have not endorsed Blussit, so it must not read "Trusted By <maker>" without their written permission. On a phone the 5 marks are a 3-over-2 pyramid on an explicit 6-column grid (each mark given its own `gridColumnStart`), not `flex-wrap` — flex-wrap's second row centres itself independently of the first (its own, shorter line), which drifted the pair out of register with the row of three above it; the grid places them precisely between the marks above, every width, no eyeballing. Given real clearance above (`pt-7 md:pt-8`, was a negative pull tight against the services row) rather than matching the gap below exactly: `PublicNavbar` runs `fixed` (not `sticky`) on this page so it can float over the hero, which means it overlaps whatever sits at the very top of the viewport at every scroll position, not just past some threshold — a one-line heading with too little room above it could come to rest half behind that bar mid-scroll. `ProductsBand`'s fetch failing (no backend, a network blip) used to fall through to the same "the shop has nothing in stock" illustration as a genuinely empty shelf — indistinguishable from a real problem. It now tells the two apart (`isError`): a failed fetch says "Couldn't load products right now" with a Try Again, not a cheerful drawing. Its cards also carry the same percent-off corner badge as the shop's own (`badgeOf`/`priceOf` from `components/shop/ProductCard`, reused rather than recomputed — one saving figure, calculated once). |
| 2026-12-15 | **Shop home banner carousel is admin-managed.** `ShopHero`'s 3 hardcoded gradient slides are gone; it now fetches `GET /shop/home-banners` and renders whatever the admin set in Admin > Shop > Home Banners (`shop_home_banners` collection, `ShopBundleService.create_banner`/`update_banner`/`delete_banner`/`storefront_banners`, routes in `shop_routes.py`). One banner is a photo (uploaded through the existing `POST /admin/shop/image`, same 5 MB JPG/PNG/WebP limit as everything else in the catalogue) plus an independently-optional heading, subheading and one button; the button needs a category to open, so the two are validated together both ways — set both or neither — in `HomeBannerCreate`/`Update` (`model_validator`) on create and by comparing the write's resulting state (not just what that call sent) on update, since a PATCH may touch only one of the pair. A banner with none of the three is a deliberate, valid slide: a bare offer photo, no scrim rendered over it either (the dark gradient only appears when there is text to read). If its category is later deleted, the banner itself still shows — `_banner_view` just drops the button (`category_slug: null`, `button_label: ""`) rather than erroring, so a removed category can't break a live carousel. The admin's `ImageCropUploader` (new, uses `react-easy-crop`) locks every banner photo to one shape, `BANNER_ASPECT = 4.6` (the admin crop + desktop display) in `components/shop/tokens.ts`, so what the admin frames is close to what customers see; the slide itself is responsive (`aspect-[2.7/1] md:aspect-[4.6/1]` in `ShopHero`, must track those two constants — Tailwind needs the literal class, so they can't be read from the constant at runtime), 65% of its first cut's desktop height (it was covering most of the page) and about 10% taller on phones (the first cut was too short to read there). The button's destination is a category slug, not the old free-text search query (`ShopHero`'s prop is now `onPickCategory`, wired to `ProductsPage`'s existing category filter, not a text search). No default banners are seeded in dev — there's no real photo to point a placeholder at, and an empty carousel degrades for free (`ShopHero` renders nothing when there are no banners) rather than shipping a broken placeholder image path. The "All Products" shelf no longer states its item count under the heading — the founder didn't want it shown. Reaching the last banner (autoplay or the Next arrow) no longer snaps backward through every slide to get to the first one again — a clone of the first slide is tacked on after the last (hidden from assistive tech), so the track keeps gliding forward into it, then an instant, invisible scroll-left reset (once the glide has actually settled, via a debounced scroll listener — not mid-glide, which would cut the motion short) swaps it for the real first slide underneath; same picture, so the swap is imperceptible and last-to-first reads as one continuous loop. |
| 2026-12-15 | **Cash on delivery can be switched off per product.** `ProductCreate`/`Update.cod_allowed` (default `True`) — for anything not trusted with COD yet (the founder expects to launch with some products online-only). The toggle lives in the product editor's Shipping section, next to the courier-booking fields it's closest to in spirit. One non-COD item anywhere in the cart blocks COD for the *whole* order, not just that line (`shop_order_service.price_cart` collects the blocked names, including through a combo's components — a combo is only as COD-trustworthy as its least-trusted ingredient); the actual block is enforced where every other cart-level problem already is, at order creation (`ShopOrderService.create`, alongside the existing `delivery_error`/`coupon_error`/`issues` checks) — NOT inside `price_cart` itself, which must stay a side-effect-free preview the checkout page can poll freely. `cod_available`/new `cod_unavailable_reason` in the quote response read the same whether COD failed because of the shop-wide setting, the delivery pincode, or a product; `CheckoutPage` just prints the reason it's given instead of assuming it's always the pincode. The checkout's payment-method list already only ever offers what `cod_available` allows, so a mixed cart shows Pay Online alone with the reason underneath, and adding COD back is just a matter of removing the blocking item — no separate "priority" logic needed. The field predates the 16 products already in the catalogue, so a boot task (`shop_catalog_service.backfill_cod_allowed`, same idempotent-fill-only-what's-missing pattern as the other boot tasks) sets it `True` on anything that doesn't have it yet — both `admin_get_product`/`admin_list_products` (so the product editor's switch shows On by default instead of looking off on every existing product) and the storefront. Reflected to the customer in two places: the product page's own "Payment" line names the product directly when COD isn't available for it ("...cash on delivery isn't available for this product"), and the small trust-badge row above it (`ServiceStrip`) drops its generic "Cash On Delivery" badge for that product rather than showing one that isn't true. |
| 2026-12-15 | **A pack size can share its content from another, live.** Each size is still its own product (own price, stock, SKU, weight — anything `option_group` already covered); the new part is `ProductCreate`/`Update.shares_content_from`, another product's id, that only affects description, highlights, specs, how-to-use and photos/videos: wherever THIS size's own copy of one of those is empty, that other product's is used instead, resolved fresh on every read (`shop_catalog_service.SHARED_CONTENT_FIELDS`, `public_product(..., source=)`, `ShopCatalogService._content_sources` batches the lookup for a list of rows rather than one query per row). Editing the source updates every dependent size immediately; a size can still set its own value for just one field (say a different cover photo for the 1 L) by typing into it — non-empty always wins over shared, no separate on/off flag needed. Deliberately one hop, no chains: a product already sharing can't itself be a source (`_check_content_source`, checked on create and update), so resolving a size's effective content is always exactly one lookup, never a walk. Deleting a product other sizes still depend on is refused (`delete_product`, 409) the same way a category with live products is; `bulk_products`'s delete action quietly drops a source from the batch if a surviving size (outside the batch) still needs it, rather than failing the whole batch. Admin UI: the product editor's Pack Size Options section gets a "Share Content From" picker once a group name is typed (`ProductEditor.tsx`, candidates limited to roots in that same group); each shareable field shows a greyed, read-only preview of what it would display plus a "Use Different Content For This Size" button when empty-and-sharing, instead of silently rendering someone else's words as if they were this size's own. `admin_list_products`/`admin_get_product` attach that preview (`shared_content`) and a ready-made `thumbnail` alongside the row's own (possibly empty) fields — the own fields are left untouched so the editor can still tell inherited from owned. The admin product list also stops scattering a product's sizes with nothing tying them together: each row shows "Also comes in: …" linking its siblings (by `option_group`, batched in one query per page via `_siblings_by_group`), and a new "+ Add Another Size" row action (`newSizeOf` in `ProductEditor.tsx`) opens Add Product pre-filled with everything that's usually the same across sizes (category, brand, group, tax, COD) and `shares_content_from` already pointed at the true root — even when launched from a size that itself shares, never at an in-between link, since the backend only allows one hop. |
| 2026-12-15 | **Cart recovery.** The cart itself is still priced and owned entirely by the browser (localStorage, `CartContext`) — this only mirrors it server-side while signed in, purely so the admin can see and reach whoever has something sitting in their cart: a new `shop_carts` collection (`_id` = customer id, so there's exactly one live row per customer and an upsert needs no lookup), `ShopCartService.sync`, called from `CartContext`'s own debounced (1.2 s) effect on every cart change — guarded on a `hydrated` flag so the still-loading initial `[]` state is never mistaken for "cart emptied" and wipes a previous session's mirrored row the instant a page opens. Nothing is synced for a guest; emptying the cart (including a real purchase, which already calls `clear()`) deletes the row, so a recovered customer drops off the list on their own, no separate "already bought" flag needed. Admin: `GET /admin/shop/carts` resolves each stored line back to a name/photo/price/link (dropped if the product's gone since; the whole row drops if everything in it is gone) — new page Admin > Shop > Cart Recovery, with a Call and an open-WhatsApp-chat button per row for a manual reach-out, plus "Send Reminder". That one message goes out through the exact same path staff already use to write one customer directly — `NotificationService.send_universal_message` (the "universal message" feature's own approved template, `blussit_universal_message_v1`, "Hi {name}, {message} — Team Blussit", already rate-capped at 5/24h per customer and audited) — rather than a new messaging path, so sending one costs exactly what every other admin-to-customer WhatsApp message already costs, nothing new to get approved. `ShopCartService.send_reminder` adds only what that general-purpose path doesn't assume for every message a staff member might type: the customer's own "no reminders/offers" switch (`marketing_opt_out`, refused outright — a staff-typed universal message doesn't check this today since it could be legitimately non-promotional) and its own 6-hour send-again cooldown (`shop_carts.last_reminded_at`) on top of the shared cap, so a slow double-click can't double-send. The message itself names up to 5 items with a link to each (more are summarised as "+N more"), never built from scratch by the admin. `updated_at`/`last_reminded_at` go through `from_stored()` before the API response is built — `ShopCartService` builds its own dicts by hand rather than going through `serialize_doc`, so without this they'd be the exact naive-datetime-misread-as-local-time bug `COMPUTED_INSTANT_KEYS` exists to prevent elsewhere. Clicking a row opens its full item list (name, qty, price, a link to each); that also marks it "seen" (a per-browser `localStorage` map, customer id → last-seen time — this list is checked by one or two admins, not worth a server-side read receipt), clearing the unread red dot shown next to a customer's name for anything updated since it was last opened. Admin > Shop was the one workspace missing its own `notifications` route — the shared `DashboardShell` bell does a route-relative `navigate("notifications")`, which under `/admin/shop/*` was resolving to the never-registered `/admin/shop/notifications` (404) instead of the main `/admin/notifications`; given its own sibling route like every other workspace already has. |
| 2026-12-14 | **Customer menu is five places** on phones and desktop: Home, Bookings, Products, Plans, Profile (`CustomerShell` `TABS`). Everything else is on Profile in three groups (My Account, Shopping, Help And Settings), including **My Society** for society residents (no separate Society tab any more); those pages light up Profile. The checkout note about bills is now "We Deliver Love With Care". |
| 2026-12-14 | **Checkout and customer tab bar.** Payment options are compact rows with a line below, **Expected Delivery** 4–5 days from today (`lib/shopOrder.deliveryWindow`, a fixed promise, not a courier lookup; the order page shows the courier's date once booked). Products is the middle, larger tab of the customer bottom bar; the product and checkout buy bars sit just above it. |
| 2026-12-14 | **Landing products shelf and plan cards.** `ProductsBand` is a navy panel with real shop products (in stock; featured, then ones with a photo, first; six across on desktop, four on tablets, swiped on phones; kept compact) and a gold Shop All Products button; a skeleton while loading, the drawn bottle group if the shop has none. `PlansBanners` keeps its two slim banners (icon, title, arrow over a faded photo); the founder prefers them to photo cards. Drawn bottle labels now wrap and shrink long product names. |
| 2026-12-14 | **City catalogue.** Admin Services and Combo Offers have a city switcher (Primary + served cities) with per-city Offered / Cash switches and Edit Price; "Add Service In <City>" sells only there (`primary_listed: false` = sold only where a city sheet offers it). `city_pricing.<city>` holds `{available, price fields, prepaid_only}`; a missing value follows the item. One city is written with `PUT /services|combo-offers/{id}/cities/{city}`; `POST /service-centers/cities/{city}/copy` writes explicit sheets (under More, and offered when a center is added in a city with no prices), so later Primary changes don't move that city. Plans use Primary prices and refuse city-only services. |
| 2026-12-14 | **Cash on service is per item.** `prepaid_only` per service / combo, overridable per city; any such line makes the whole visit online (same mechanism as prepaid). A no-cash line added later sets `prepaid_only` + `cash_blocked` on the booking and cash is refused; a customer edit adding one is refused. Logging a done job and Mark As Done still record cash. |
| 2026-12-14 | **Add-on rules.** `addon_rules: [{service_id, vehicle_types}]` (empty = all), enforced in `_price_services` and on-site adds (`services/addon_rules.py`, `GET /bookings/{id}/addable-services`); existing lines are exempt, combos are not judged. Rules apply to all cities. |
| 2026-12-14 | **Staff booking actions.** The booking drawer is the one place for manager/admin actions (Visit, Customer, Money, Captain, History). `lib/bookingActions.ts` decides what is offered, mirroring the server; `BookingActionDialogs.tsx` is shared with the queue cards, which show only the next step. Admin-only powers sit under "Admin Corrections"; the admin edit has no discount, cancel or captain-money controls. One discount limit everywhere (bill less tip and carried balance). `status_history` records discounts, tips, admin edits and cancellation charges. `AdjustmentTimeline` is removed. |
| 2026-12-14 | **UI kit and dashboard.** Every toggle uses `ui/Switch` (`SwitchTrack`); pickers are portalled and placed by `ui/useFloatingPanel`; `ui/DateTimeField` replaces `datetime-local`; use the shared Select / DatePicker / TimePicker, not native controls. Admin dashboard: headline tiles, Action Required, Trends, then Business / Customers / Captains / Areas. Financial, Marketing, Operations and the business-inputs popup are gone from the UI (their API endpoints remain; dashboard targets have no edit screen now). |
| 2026-12-14 | **Captain pay: four actions, one balance** (see §7.14): Pay Salary/Commission, Take Cash, Pay Allowance, Deduct Amount. Payments now net off advances and deductions (they did not come off commission payments, or later salary months). The booking's captain money box uses the same words. |
| 2026-12-14 | **One captain screen for manager and admin.** `components/team/`: `CaptainsPage` (list; `/manager/captains` and new `/admin/captains`), `AddCaptainModal`, `CaptainProfileModal` with tabs Overview (stats, live location, reset password, suspend, unblock), Pay (`payroll/PayPanel`: Summary, Commissions, Payments, Terms), Attendance (leave requests, month calendar, check-ins), Jobs, KYC. The Salary page opens the same profile on Pay (old `?captain=&tab=` links still work). Admin → Users links a captain to the profile instead of repeating the actions. |
| 2026-12-14 | **Phone layout of the staff panels.** `shared/Filters`: on a phone a search box and a Filters button (count badge), fields open on demand; inline from `sm` up (bookings, users, captains, salary, audit logs, complaints, reviews, shop products). `DataTable` shows cards below `md` by default. Page description lines are hidden on phones (`staffTheme.css`; `data-keep` keeps one). Booking queue: three views in one row, priority as one small picker, secondary actions behind More on a phone. **Wash Type** filter (`GET /bookings/center/{id}?service_id=`) on the manager queue and the admin's center bookings. |
| 2026-12-14 | **Service code on every booking confirmation** (see §7.16). |
| 2026-12-14 | **City prices for services, add-ons and combos.** The prices on a service or combo are the **primary** prices (editable as before). `city_pricing.<city_key>` `{available, price, discounted_price, original_price, vehicle_type_prices, vehicle_type_discounted_prices, vehicle_type_original_prices}` is optional: a sheet with a `price` replaces **all** price fields, `available:false` means not offered, no sheet means primary (`services/city_pricing.py`; `city_key` = lowercased, spaces collapsed, dots removed). The city of a booking is the city of the center doing the job, saved as `bookings.service_city`; `BookingService._price_services` is still the one pricing function (quote, create, edit, add-on added later, bill). Saved bookings are never repriced, except when an edit moves them to a center in another city. Plans (monthly, society, custom) keep one price everywhere; travel charge, captain fee, coupons and payroll are unchanged. Catalogue reads take `?city=` (the public view; `city_pricing` never leaves the admin). Admin: a City Prices block on the service and combo forms (`CityPricingEditor`: Same As Primary / Own Prices / Not Offered Here). |
| 2026-12-14 | **Choosing the city (website and WhatsApp).** Header button says **Select City** until chosen and the first visit to the front page is asked once (`CityPrompt`; keys `blussit:city`, `blussit:city-asked`, price city `blussit:price-city`, decided by `CityPriceSync`: staff and unserved cities see primary prices; a single served city applies when nothing is chosen). WhatsApp asks **Which city are you in?** before the services **only when two or more cities are served** (states `q_city`, `await_city`; saved to `preferred_city`); an unlisted city becomes a coverage lead. A price question uses the saved city, else primary. The bot reads the catalogue through `CityCatalogue`. |
| 2026-12-14 | **Admin books for any center.** `/admin/new-booking` uses the manager's booking form with a required Service Center select; `service_center_id` on the manager quick booking and the quote (admin: any center, manager: own only, `_staff_center`). That center prices the job, sets the slots and travel distance; a `center_warning` is shown when the address is outside it. |
| 2026-12-14 | **Paste a map location, and reuse uploaded pictures.** The location search box accepts coordinates or a Google Maps link (`lib/mapPaste.ts`); short `maps.app.goo.gl` links are followed by the server (`POST /service-zones/map-link`, Google hosts only, 30/min, `utils/map_link.py`). It needs the map to be loaded. Service, category and combo pictures can be picked from already uploaded catalogue pictures (`GET /services/images`, admin; job photos are never listed). |
| 2026-12-10 | **Delhivery audit against their API docs.** Payload: whole-cm box sizes, order date in IST, no backslash on the wire (`ensure_ascii=False`, quotes and dashes plain); parcels of ₹50,000+ are refused (e-way bill not collected); cancelling an order refreshes the courier status first, so a picked-up parcel is not refunded as unsent; shop addresses must be in English (Latin) letters. `help.delhivery.com/docs/channel-integrations` covers Shopify/WooCommerce only and does not apply to the API integration. |
| 2026-12-10 | **Shipping label.** `shop_label_service.build_label` makes our own 4 x 6 inch PDF (or the same label on A4): courier, COD/prepaid band, waybill Code 128, Delhivery sort code when their packing-slip JSON gives one, pincode, full address (shrunk to fit, never cut), items, weight/box, order barcode, return address from Shop Settings. No tax details. `GET /admin/shop/orders/{id}/courier/label?size=4x6|a4`; `/label/delhivery` still returns theirs. Booking payloads now omit empty fields. Shop settings default to the office address, return/contact number 9302964803 and pickup location `Priyanshu` (auto booking still off). Not yet scanned from a real booking. Outside production the courier reference is `TEST-{order_no}-{id}` (the token is live-only, so a local booking is real but can't collide with a real order number); tests force the token blank. The account is prepaid: a low wallet refuses booking (COD too) and the admin is told to recharge. |
| 2026-12-10 | **One action colour.** Every booking and buying button is a flat `#FFDA05` (founder's pick) with navy text (`.btn-gold`, `.shop-gold`, `btn("yellow")`); the glossy gradient, sheen and glow are gone, and the app's blue Book buttons use it too. |
| 2026-12-10 | **Customer city, home order, booking back arrow.** `users.preferred_city` (PUT /users/me), `GET /service-centers/cities` (public: cities with a working center), header `CityButton` (first three letters) and `CityPicker`. `/app/book` asks for a city if none; a city without a center shows `CityComingSoon`, which files a coverage lead with an empty pincode (`POST /coverage-leads` now accepts city only). Plan and book-again links are never gated; shop orders ignore the city. The app header, sidebar and checkout use `BrandLogo` (logo + tagline, links to `/`). Customer home: one-line greeting, car-care products, Book A Wash, upcoming, cars, plan, then a slim quick-services row. `CityPicker` offers only served cities plus "My City Isn't Listed", which files the typed city as a coverage request and leaves the profile city unchanged. **The shop ships across India** (founder 2026-12-10, replacing the MP-only-without-GSTIN rule); ticked states in Shop Settings limit it. The offers button beside the shop search is removed. |
| 2026-12-10 | **Shop redesign (listing and product page).** Palette in `components/shop/tokens.ts` + `shop.css` (royal navy, sapphire, antique gold, porcelain; `.shop-gold/.shop-ink/.shop-panel/.shop-card/.shop-skeleton`). One card shape and grid (2 to 5 across); uploaded photos fill a square tile as uploaded (`ProductStage`). Search (`SearchBox` + `lib/shop.searchProducts`): local input, 180 ms debounce, deferred grid, suggestions, URL kept with `history.replaceState`. Product page: offers under the price (`offers_here` from `ShopCouponService.for_product`), pincode check, return/replacement strip, separate panels. New `return_days` / `replace_days` on shop settings and products (empty = say nothing; product overrides shop). WhatsApp prompts removed from shop pages (the order help card too: Call Us and Write To Us only); Contact Us form has Product Enquiry and Order Help topics. |
| 2026-12-10 | **One-page checkout.** `/checkout` has no address/payment steps: Deliver To (collapsed, "Change" opens the address book), items, add-more products (side panel at 1280px+, swipe row below), coupon row, payment method and the bill; one button (Save Address / Continue To Payment / Place Order). Cart, coupon, payment method, chosen address and a half-typed address persist in `localStorage`. The quote returns `mrp_total` and per-line `list_price` (orders store `mrp_total`), and with `with_coupons` the public coupons with each one's saving or reason (`ShopCouponService.for_cart`). Signed-in customers on desktop no longer get the app sidebar on shop pages (`ShopFrame`/`useInApp` = customer AND narrower than 1024px). `ProductArt` gradient ids are per drawing (`useId`). Applying a coupon and reaching free delivery show the same self-closing `CelebratePill`; transform/opacity only, off under reduced motion, never on a remembered coupon. Deliver To is one truncated line with See More. Product pictures and names on checkout (cart lines and add-more) open the product page; combos have none. The All Offers sheet at checkout lists usable coupons first; unusable or already-used ones (`used`) say why and cannot be tapped. `FreeDeliveryBar` (checkout and cart panel) shows progress to free delivery and celebrates once when it is reached. |
| 2026-12-10 | **Delhivery booking, tracking, labels and pickup for shop orders.** `shop_courier_service` keeps `shop_orders.courier_booking` (queued, booking, booked, failed, cancelled, cancel_queued, cancel_failed). A confirmed order (COD placed, or payment settled) alerts every admin (bell + WhatsApp via the generic update template) and, when `courier_auto_book` is on (default OFF; needs `pickup_location_name`), is queued; the worker pass "shop courier" books it, retries outages (looking the reference up first, so no double booking), refreshes tracking every 30 min and finishes pending cancels. Scans move the order to shipped/delivered (COD marked collected); a returning parcel is only flagged. Cancelling an order cancels the parcel; a re-booking uses reference `ORD-n-2`. Parcel = summed product `weight_grams` (now required on new products) and product box sizes, else the settings' usual box (15x10x10 cm); the admin can override per order. Admin routes: `/admin/shop/courier[/refresh|/pickup]`, `/admin/shop/orders/{id}/courier/{parcel,book,refresh,cancel,label}`. `courier_booking` is never shown to customers. NOT yet verified against live Delhivery: booking, cancel, label and pickup payloads follow their documentation and were tested with a fake courier only. |
| 2026-12-10 | **Shop delivery address and Delhivery pincode check.** **Address:** shop orders use a courier-shaped address (`name, phone, alt_phone, line1` house/building, `line2` road/area, `landmark, city, state, pincode, address_type` home/office); `courier_text` in `shop_schema` rewrites characters Delhivery rejects (`& # % ; \\`, plus `<>`). Orders keep their own copy; older orders have no `line2`. **Address book:** new collection `shop_addresses` (max 10, one default), `GET/POST/PUT/DELETE /shop/addresses`, `POST /shop/addresses/{id}/default`; deliberately separate from the booking `addresses` collection. Checkout picks, adds, edits and deletes them; `/app/shop/addresses` manages them. **Delhivery (read-only):** `delhivery_service.check_pincode` (token `DELHIVERY_API_TOKEN`, a deploy secret; live host only, answers cached 6 h) drives `GET /shop/pincode/{pin}` (city/state autofill, rate limited), blocks unserviceable pincodes and hides COD where the courier takes none (`cod_available` on the quote). No token or Delhivery down = no block. Booking is described in the row above. |
| 2026-12-10 | **Product page, media, order tracking and help.** **Product content:** products gained `media` (ordered list of `{type: image|video|youtube, url}`, max 12; the order the admin sets is the order customers see, first = cover), `how_to_use` (one step per line), `specs` (label/value rows, max 14) and `option_group` (products sharing a group name show as pack-size chips on each other's page; `storefront_get` returns `options` only when 2+ live sizes). `images` is kept in step with `media` (pictures only, for cards/cart/JSON-LD) by `_sync_media`; older products without `media` fall back to `images` (`product_media`), and an older client sending only `images` keeps the videos. Schema validation (`MediaItem`): `youtube` links are normalised to a watch URL, `video` must be our own upload, `image` must be http(s). **Video upload:** `POST /admin/shop/video` (MP4 or WebM, 30 MB, type from the file's bytes, not the header; phone .mov refused; R2 prefix `videos/`, local `uploads/videos/`; body limit in `main.py`; counts toward the daily upload limit). **Storefront:** `ProductDetailPage` is now a gallery (`components/shop/ProductGallery.tsx`: one scroll-snap track = swipe on phones, arrows + thumbnails on laptops, video pauses when you leave its slide, YouTube loads only after a tap, lightbox for pictures) plus a data sheet (Description / How To Use / Details / Delivery And Returns / Reviews; text parsed by `lib/shopText.ts`: blank line = paragraph, `- ` = bullet), pack-size chips, section links that follow the scroll, a phone buy bar above the app tab bar, and a WhatsApp question link. **Orders:** `shop_orders.shipment` {courier, tracking_no, tracking_url, expected_delivery, shipped_at} set when marking Shipped (all optional: a hand delivery in Indore has no number; a Delhivery number gets its public tracking link automatically) and editable via `PUT /admin/shop/orders/{id}/shipment` until delivered; customers get a bell notification on Shipped and Delivered (in-app only; a WhatsApp template would need Meta approval). **Help:** `POST /shop/orders/{id}/help` (topic + message; max 3 open, one open per topic) stores `shop_orders.help[]`, bells the admins; `POST /admin/shop/orders/{id}/help/{hid}/reply` replies and/or resolves (customer gets a bell; the reply shows on the order page); admin orders filter `?status=help`, `help_open` on the order and in `/admin/shop/sales`. Customer `ShopOrderDetailPage` is now a status headline + vertical tracker with a time per step, courier card with Track Parcel / copy number, items, address/payment, bill, and the help panel (WhatsApp, call, write to us; `components/shop/orders/*`, `lib/shopOrder.ts`); `ShopOrdersPage` shows thumbnails, where each order is, filter tabs. **Admin:** `ProductEditor` has Photos And Videos (`components/admin/shop/ProductMediaManager.tsx`: one ordered list, drag or Move Earlier/Later buttons, Make Cover, YouTube link, video upload with a client-side size/type check), a longer Description with the formatting hint, How To Use, a Details Table and Pack Size Options (datalist of existing groups); the orders page has a Mark Shipped dialog (`ShipmentDialog.tsx`, all fields optional), a Delivery block with Edit Delivery Details, Help Requests (Reply And Resolve / Reply Only / Mark Resolved), a Help Requests tab and row badge, and the dashboard shows Customers Asking For Help. Order times from Mongo that lack a zone (`shipment.shipped_at`, `help[].at/replied_at`) get a `Z` in `_view` (`_zoned`). Tests: `tests/test_shop_product_page.py` (9).  |
| 2026-12-10 | **End-to-end sweep by six agents (bookings, plans, services/offers, shop storefront, shop admin, public pages).** **Shop coupons:** `shop_coupons` (code unique case-insensitive, percent/flat, `max_discount`, `min_cart_value`, scope all/category/product, window, `total_limit`, `per_user_limit` via a `uses.<userId>` map, `is_public`), `services/shop_coupon_service.py` (rules documented there: stacks on product offers and the cart offer, computed on eligible lines, never above the eligible amount or `max_discount`, leaves at least Rs 1, shipping decided before the coupon, combo lines only take 'all' coupons); admin `/admin/shop/coupons`, public `GET /shop/coupons/public` and `/shop/offers/public`; `coupon_code` on quote and order create (quote returns `coupon`, `coupon_discount`, `coupon_error`); redemption is claimed atomically at order time and released once on cancel/expiry/payment-start failure; order fields `coupon_code/title/discount/id/redeemed`, `admin_notes`; the invoice shows the coupon line. UI: Admin Coupons, checkout 'Have A Coupon?', `OffersSheet` (Offers And Coupons). **Shop admin extras:** order and product CSV export (formula-neutralised), duplicate product, bulk show/hide/delete, internal order notes, printable packing slip, admin bill download, dashboard period selector + Needs Restocking + Latest Orders, `DataTable` optional `mobileCard`. **Storefront fixes:** review eligibility now looks at delivered orders' product lines (and combo components) and `GET /shop/products/{slug}/review-status` gates the form; the cart is never emptied by a network error (only a real 4xx drops a line); bill date is the IST day; the checkout address draft is kept per customer in sessionStorage; `ProtectedRoute`/`GuestOnlyRoute` return a signed-in customer to /products, /products/*, /checkout or the deep link they came from; the cart panel traps focus. **Booking-side offers:** `GET /coupons/available` (live coupons the admin ticked `is_public` = 'Show On Offers Page'; never bundle codes, customer-specific codes or counters; for a signed-in customer also says if already used / new-customers-only), public `/offers` (footer link; not in pages.json/sitemap), Coupon Codes section on `/app/offers`, 'Available Offers' tap-to-apply under the coupon box in the booking flow, clearer coupon errors ('Has Expired' vs 'Starts On <date>'). **Bookings:** a service limited to some car types is now refused for any other type of the same class; manager error text uses 12-hour times; slot-hold errors show the server's reason; Mark Done only from the booking's day; admin drawer resolves the captain name. **Plans:** `PlansShowcase.tsx` rewritten (car-type chips, one card per plan, steps, FAQ); `/plans/monthly` and `/plans/society` are fully prerendered (`FULL_ROUTES`); `/app/subscriptions?plan=&type=` opens the purchase sheet with the car type chosen; purchase sheet and manager Sell A Plan auto-pick the only wash and hide car types with none. **Public/chrome:** 320px overflow and tap-target fixes, Forgot Password shares the Login card, service-detail hero padding, page titles for Notifications/Settings/Addresses. **Booking confirmation copy:** WhatsApp `blussit_booking_confirmed_v7` (v6 text + 'Please keep water and electricity ready for the wash.'; v6 then v5 are the fallbacks until Meta approves v7 - submit it in Admin > WhatsApp > Templates), the in-app message, and the thank-you page all say to keep water and electricity ready. |
| 2026-12-10 | **One image uploader everywhere in the admin.** `components/admin/ImageUploader.tsx`: `ImageUploader` (one picture: click or drop, preview, Change/Remove, 5 MB JPG/PNG/WebP check, clear errors) and `MultiImageUploader` (a product's photos: pick or drop several at once, up to 8, first is the main one, Make Main). Used in the product editor (Photos is now the FIRST section), shop categories, product groups (banner), shop combos, booking Combo Offers (the `image` field already existed on the API) and booking Categories (new optional `image` on `CategoryModel` and the create/update schemas; an empty string removes it). Services keep their existing photo box. Uploads go to `/admin/shop/image` (shop) or `/services/image` (bookings), the same validated uploader. |
| 2026-12-10 | **A bill exists only for a delivered order.** `shop_invoice_service.bill_ready`: status `delivered`, or `returned` after it had been delivered (the customer keeps the bill they already had). Confirmed/packed/shipped, cancelled, and returned-undelivered (RTO) orders have none, for the customer and for the admin copy alike, and no invoice number is issued early (so the numbering and the GSTIN/tax-mode snapshot are taken at delivery). `has_invoice` on the order view follows the same rule; the order page says the bill is available once the order is delivered. |
| 2026-12-10 | **The shop is a section of the customer app, not a separate place.** The separate shop bottom bar was removed. The customer app's own bottom bar (and desktop sidebar) gained a **Products** tab (`CustomerShell`; the bar now sizes its columns to the number of tabs so a Society tab still fits). `components/shop/ShopFrame.tsx` wraps `/products`, `/products/:slug` and `/checkout`: a visitor gets the public site (header, footer, SEO), a signed-in customer gets `CustomerShell` (lazy-loaded) so they keep the same bottom bar, header (logo returns to /app) and profile avatar. Signing in at checkout step 1 therefore flips the page into the app shell and the flow continues in place; the checkout's sticky action bar sits above the tab bar. Products page top row: search, **wishlist** (visitor is sent to sign in and returns), **cart**; product page has a back arrow, wishlist and cart. Customer home gets `ShopHomeTile`: a swipeable row of tiles, two products per tile, View All -> /products (hidden until the shop has products). Wishlist page back goes to /products. |
| 2026-12-10 | **Checkout is now a three-step flow (Myntra style).** `/checkout`: 1 Login (inline mobile + code, then name for first-timers: `components/shop/checkout/CheckoutLogin.tsx` uses the same OTP proof as the Log In page, WhatsApp/SMS/widget), 2 Address (a saved last-used address shows as a card with Edit; otherwise the form; live delivery-state check), 3 Payment and review (items with steppers, payment method, Price Details, then Razorpay or COD). The step is in the address bar (`?step=3`) so the phone's Back walks back a step; step 3 needs a valid address, step 1 shows whenever nobody is signed in. Minimal header with a step tracker and a sticky bottom total/action bar on phones; a signed-in strip shows the customer's name with Orders / Wishlist / Profile / Log Out. Shop pages show `ShopBottomBar` (Home, Shop, Wishlist, Bag, Profile) to a signed-in customer on phones and lift the floating Call/WhatsApp buttons above it. |
| 2026-12-10 | **Shop storefront on the real API, bills, wishlist (steps 7 and 9).** Backend: `services/shop_invoice_service.py` - PDF invoice per order (reportlab 4.2.5, bundled DejaVu Sans fonts in `app/assets/fonts` for the rupee sign); number `<prefix>-nnnnnn` from `shop_counters` is issued lazily on the first download and frozen on the order (`invoice`: number, date, seller details, tax mode, GSTIN) so later setting changes never rewrite a bill; plain INVOICE while no GSTIN, TAX INVOICE after (inclusive GST split per line from the `gst_rate`/`hsn` snapshotted on each order line; CGST+SGST in the seller's state else IGST; shipping/COD follow the principal item's rate - confirm with the CA); `GET /shop/orders/{id}/invoice` (owner only), `GET /admin/shop/orders/{id}/invoice`; CORS now exposes `Content-Disposition`. `services/shop_wishlist_service.py` + `/shop/wishlist[/ids|/{id}]` (`shop_wishlists`, one doc per user). `GET /shop/orders/last-address/me`. Dev seed `python -m app.scripts.seed_shop_dev` (guarded by `dev_tools_active`). Frontend: cart (`context/CartContext.tsx`, localStorage `blussit:cart2`) stores only kind/id/qty and gets prices from `POST /shop/cart/quote`; `api/shop.ts`; `/products` (hero, groups, combos, search, filters from the API), `/products/:slug` (photos, offer price, reviews + review form, wishlist heart, suggestions), `/checkout` (sign-in gate, address with live delivery-state check, online via Razorpay modal `lib/shopPayment.ts` or COD when enabled; a closed payment window cancels the held order and keeps the cart), customer app `/app/shop/orders`, `/app/shop/orders/:id` (progress, bill download, cancel before it ships, buy again, review links once delivered), `/app/shop/wishlist`, plus menu entries in the profile and the desktop sidebar. Tests `tests/test_shop_invoices_wishlist.py`. |
| 2026-12-10 | **Shop orders (steps 5-6).** `shop_orders` (+ `shop_counters` for ORD-nnnnnn). `services/shop_order_service.py`: `price_cart` prices ONLY from the database (the browser sends kind/id/qty; offers, combo prices, cart-level offers with a minimum, shipping fee / free-shipping threshold, COD fee), checks stock and the destination; `POST /shop/cart/quote` (public), `POST /shop/orders` (customer), `GET /shop/orders[/id]`, `POST /shop/orders/{id}/verify-payment|cancel`; admin `GET /admin/shop/orders`, `POST .../status|cancel|refund`, `GET /admin/shop/sales`. Stock is taken atomically at order time (combo lines expand to component products) and returned on cancel/expiry/return; online orders are held 30 min (`held_until`) then the worker sweep `shop order holds` cancels them unless Razorpay shows a captured payment; a payment that lands after expiry revives the order if stock is still there, otherwise it is refunded. Settlement is idempotent and shared by verify (signature + gateway fetch + amount check) and the Razorpay webhook (`PaymentService._dispatch_webhook` hands any order found in `shop_orders.payment.razorpay_order_id` to `ShopOrderService.settle_from_webhook`; the bookings payment flow is untouched). A wrong captured amount never settles: the order gets `needs_attention`. Status flow confirmed -> packed -> shipped -> delivered (-> returned, optional restock); COD delivered = cash collected; sales count confirmed/packed/shipped/delivered only. **Delivery states:** `services/shop_geo.py` - with no GSTIN saved the shop delivers only within Madhya Pradesh (pincodes 45-48 must match the state); with a GSTIN, `shop_settings.delivery_states` (empty = all India). Admin: Orders page + order detail (status buttons, cancel, refund), dashboard sales cards/graph/best sellers, Delivery States in Shop Settings. Tests `tests/test_shop_orders.py` (Razorpay replaced by a fake gateway). Not yet: PDF invoices (step 7), Delhivery (8), storefront cart/checkout on this API (9). |
| 2026-12-10 | **Shop admin steps 2-4.** Admin workspace switch (Bookings | Shop, `components/admin/WorkspaceSwitch.tsx`, `DashboardShell.workspaceSwitch`), Shop layout `/admin/shop/*` (`pages/admin/shop/*`: dashboard, products + full editor with photo upload, stock + ledger, categories, product groups, combos, offers, reviews, settings; API client `api/shopAdmin.ts`). Backend: `shop_collections` (hand-picked product groups; empty groups are hidden from the storefront) and `shop_combos` (2-12 distinct products with quantities at one price that may not exceed the items' regular total; availability = min over items of stock // qty; a combo with a hidden/removed product is not sellable) via `services/shop_bundle_service.py`, public `/shop/collections[/slug]`, `/shop/combos[/slug]`, admin `/admin/shop/collections|combos`. Order lines for a combo will be expanded into component products for stock and shipping. Tests `tests/test_shop_bundles.py`. |
| 2026-12-10 | **Shop backend, phase 1 (catalogue, stock, offers, reviews, settings).** Decisions: ONE admin panel with two clearly separate workspaces, Bookings and Shop (no new role; `require_admin`); checkout waits for GoKwik access, own cart/checkout + Razorpay is the fallback; Delhivery for courier; online payment via Razorpay, COD either through GoKwik or our own switch (`shop_settings.cod_enabled`, `cod_fee`); bills are PDF invoices in Blussit's name, plain invoices while `shop_settings.gstin` is empty (switch to tax invoices when set). New collections `shop_products` (slug, sku, price, mrp, images, weight/dimensions for the courier, hsn/gst, stock_qty + low-stock threshold, tags, `related_ids` suggestions, rating aggregates), `shop_categories`, `shop_offers` (percent/flat, scope all/category/product, window; best live offer wins; max 90% off), `shop_reviews` (customer reviews need a delivered `shop_orders` row and start `pending`; admin can add/approve/hide/reply; product rating recomputed), `shop_stock_moves` (ledger; `adjust_stock` is atomic and can never go below zero), `shop_settings` (single doc `_id: main`: legal name/address/GSTIN/invoice prefix, shipping fee + free-shipping threshold, COD, returns note). Code: `schemas/shop_schema.py`, `services/shop_catalog_service.py`, `routes/v1/shop_routes.py` (public `/shop/*` storefront - private fields like stock_qty/sku/hsn never leave; admin `/admin/shop/*`, image upload reuses the catalogue uploader). Tests: `tests/test_shop_catalog.py`. Orders, Razorpay, invoice PDF and Delhivery are the next phases. Brand font ABC Repro Trial is wired (`/public/fonts`, `--font-brand`) but the files and a web licence are still needed. |
| 2026-12-09 | **Shop (products) — decision + frontend slice.** Decision: the shop stays in the SAME deployment (same repo, same frontend bundle, same API service and worker, same Mongo, same Razorpay/WhatsApp/auth) as a new `products`/`orders` module with its own routes (`/products`, `/orders`) and collections (`products`, `product_orders`, `product_categories`); it is split into its own service only if/when product traffic or fulfilment load justifies it (the module boundary and `RUN_MODE` worker split make that a later config change, not a rewrite). Frontend built first against a swappable data layer: `src/api/products.ts` (today reads `src/data/products.ts`, later `GET /products`), `src/lib/shop.ts` (pure filter/sort), `context/CartContext.tsx` (ids+qty in localStorage `blussit:cart`, priced from the catalogue), `components/shop/*` (ProductCard, ShopHero slider, FilterSheet, CartDrawer, Sheet), pages `/products` (hero slides, search, category chips, filters, grid), `/products/:slug` (detail, add/buy now, JSON-LD Product), `/checkout` (delivery form + summary; interim "Place Order On WhatsApp" until orders + online payment exist). Detail and checkout are lazy chunks and not prerendered; checkout is `noindex`. Catalogue data is PLACEHOLDER. |
| 2026-12-08 | **Captain pay: fix an entry, explain the amount (§7.15 E):** admin Edit / Delete of hand-made ledger entries (reversing rows, one transaction, audited), `GET /payroll/captains/{id}/owed` + *What Makes Up This Amount*, self-explaining commission notes, plan washes always on the captain's board. Tests: `test_payroll_cash_marks.py`, `test_payroll_plan_wash_board.py`. |
| 2026-12-09 | **Services section (landing) + what's-included tiles:** plain service cards (picture, name, time, lowest price, **Book Now**, small "See what's included" link) and a popup with the service's tiles in two columns (picture + tag), the Not Included list and Book Now. New library `service_include_items` (`GET/POST/PUT/DELETE /service-includes`, public read of active ones, admin write, a tile still on a service can't be deleted) and `include_item_ids` / `exclude_item_ids` on services (de-duplicated, must exist, never in both). `POST /services/image` (admin; JPG/PNG/WebP ≤ 5 MB) stores a service photo or a tile picture. Admin → Services: a Service Photo (required when adding a non-add-on service) and tile pickers with a New Item tile (tag + picture); the description is written from the picked tiles so other pages keep working. Tests: `test_service_include_items.py`. |
| 2026-12-08 | **Campaign templates you write, a picker, 2 retries, resumable drafts:** Campaigns → Message Templates → New Template (the whole message typed by the admin, optional blanks and footer, nothing pre-written) is submitted to Meta; a campaign picks any approved template and fills its blanks; held-back people (Meta 131049 / 130472, on WhatsApp) are retried at most twice, a day apart, automatically 10 AM–7 PM IST or by Retry Now; drafts reopen in the wizard and can be deleted. Tests: `test_whatsapp_campaign_templates_retry.py`. |
| 2026-12-08 | **WhatsApp campaign usable from the admin screen:** the festival template was never submitted (it needed a Meta header handle only the Resumable Upload API can mint) — the Campaigns screen now has a template status card with Submit Template To Meta / Check Status, the server mints its own sample-image handle (`mint_header_handle`, optional `WHATSAPP_APP_ID`), a rejected template is resubmitted as the next version and campaigns follow the approved one. Tests: `test_whatsapp_campaign_template.py` (mocked Meta). |
| 2026-11-27 | **Society Features switch (§7.17):** default OFF — society routes answer 403 `SOCIETY_OFF`, the worker skips the two society jobs, society menus / pages / customer hub hidden; customers keep the "bring Blussit to our society" request, which is now the 4th admin red-dot inbox (`society_requests`) next to the admin On/Off switch (Customer Care → Society Requests). Nothing deleted; switching on restores everything. Tests: `test_society_switch.py`. |
| 2026-11-27 | **Manager extra amount + confirmation with code and total (§7.16):** `extra_charge` / `extra_charge_note` on manager bookings (quote, total, breakup, wizard field), `blussit_booking_confirmed_v6` (service code + total; v5 fallback until Meta approves). Tests: `test_manager_extra_amount.py`. |
| 2026-11-27 | **Captain location: one 200 m rule + Unblock (§7.10):** (1) boundary default 500 -> **200 m** (+ accuracy up to 50 m), boot migration `migrate_geofence_radius_to_200`, the SAME `boundary_check` for arrival, start, complete, collect-cash and add-ons (cash / add-on requests carry an optional position); (2) inside it nothing at all — weak accuracy, stale / repeated fix, thin trail, faked-looking trail, no position on start / complete are silent `geo_events` only; beyond it the step goes through and the manager gets the red warning (Ignore); (3) one **Unblock** (`/staff/captains/{id}/blocks`, `/unblock`) for suspended account, login lock, arrival-code lock and flagged jobs, manager (own center) or admin. Tests: `test_captain_200m_rule.py`, `test_captain_unblock.py`, `test_location_warning.py`, `test_gps_integrity.py`. |
| 2026-11-24 | **Captain money, simplified (§7.15):** (1) commissions paid by a plain payment no longer sit at "Unpaid" — `mark-paid` / `mark-unpaid` settle bookings with no money moved (reconcile-safe), dues-≤-0 warnings on the Commissions tab and the Pay wizard; (2) **cash received from a captain** — per-booking `captain_cash_returned`, `captain_cash_receipts`, wallet lift, undo, and the pay-time cash offset shares the helper; (3) **Captain Money** on every booking (drawer + Edit Booking (Admin)): set commission, mark paid, cash received, add / take money; (4) Captain Pay dialog cut to five tabs with one "To Pay Now" number. Tests: `test_payroll_cash_marks.py`. |
| 2026-11-24 | **Location never blocks the captain:** (1) arrival / start / complete accept any fix (outside, weak, missing, stale, replayed, suspicious trail) — `GeoIntegrityService.gate` refuses only `too_quick`; evidence + `geo_suspect` kept; old geo-approval endpoints answer `not_needed`, the captain's "Ask Manager To Approve" sheet is gone, heading/photo schemas take no coordinates; (2) boundary 300 -> **500 m** (`photo_geofence_radius_m`, boot migration only for an unedited 300, admin label "Location Boundary"); (3) booking-level red `location_warning` (cleared by manager/admin **Ignore**, `POST /bookings/{id}/location-warning/ignore`), in-app note to the center's managers, red in the queue (section + `scope=location_warnings`), drawer and a sidebar count; unpinned / (0, 0) address = no distance; (4) captain app `getJobPosition` (fresh fix, retry/listen for a weak one, never throws); (5) manager **Mark Arrived** and **Complete For Captain** (captain stays the earner, shared `_complete_for_captain_money`, payment choice cash / online / captain); (6) stale "on the way": `verify_vehicle` never broadcast — fixed + wrong-code ping + broadcast regression tests + refresh keys / drawer poll (§7.10, §8.3). Tests: `test_location_warning.py` (37), `test_gps_integrity.py` and `test_arrival_geofence_and_sweeps.py` rewritten. |
| 2026-11-23 | **Admin console round:** (1) **coupon status** — the admin list derives Expired / Used Up / Inactive / Scheduled / Active on the server (`status`, `status_label`, `?status=` filter; an expired coupon that is still switched on reads Expired) (§7.11); (2) **admin sidebar groups** — Dashboard, WhatsApp, Bookings on top, everything else in collapsible dropdowns with persisted state, auto-open on the active route, red dot / count roll-up (`components/layout/SidebarNav.tsx`, §8.2); (3) **red dots for new requests** — `GET /admin/nav-badges`, `seen_at` on contact messages / custom-plan requests / coverage requests, `POST /admin/inbox/{section}/seen`, live `inbox` ping, "New" rows, "Mark All As Read", boot backfill (§8.2/§8.3); (4) **pausing or archiving a service center never hides records** — Archive (soft delete + off, restorable) vs Pause, `status` on every center row, archived centers still resolve in names / Franchise / statements / settlements / Bookings-by-center, "(Paused)" / "(Archived)" labels in history filters, new-work pickers active-only; the self-operated ↔ franchise switch is a full timestamp (`effective_at`) so only jobs completed at/after the switch use the new terms (§7.13); (5) a completed booking can never be moved to another center (admin edit refuses it and any visit holding a completed car). Tests: `test_coupon_status.py`, `test_admin_inbox_badges.py`, `test_center_archive_records.py`. |
| 2026-11-23 | **Captain pay invoices and settlements (§7.14):** every captain payment now creates a numbered invoice (`BLS-PAY-YYYY-NNNNNN`, gap-free counter) in the same transaction as the ledger row and Finance entry; salary invoices are per month (part payments tracked, no double full invoice), commission invoices cover a chosen period and settle each booking exactly once (`commission_settled_by`, per-captain, conditional update; void un-settles); admin reconcile endpoint; printable invoice pages, Pay wizard, Invoices tabs, My Pay paid/unpaid. Weekly off is now a weekday set (default Saturday + Sunday, leave refused on off days), default paid leaves 0, and a plan-covered wash's commission is set by the manager, never auto-computed. |
| 2026-11-23 | **Captain pay and franchise centers (§7.13):** salary / commission / legacy basis per captain (effective-dated terms, deposit, kit), append-only `payroll_ledger` with idempotent commission accrual on every completion/edit/refund path, rupee commission on manager-done jobs (max 70 % of the job, self-operated centers only), salary maths from derived attendance with manager overrides, payments that land in Finance in the same transaction (locked entries), no double pay with the per-job wallet; service-center `operation` (self-operated / franchise, share %, fee, kits, who pays captains), frozen per-booking franchise share, settlement statement and payouts; Salary pages (manager + admin), Franchise page, captain My Pay. |
| 2026-10-29 | Founder round: admin **Website Reviews & FAQs** page, **Society Schedule Settings** (admin edit / manager read-only), unused API and frontend surface removed, **Use My Plan** correctness on every surface and the **plan + add-ons flow** on website / WhatsApp / captain (§7.3), `plan_addon_revenue` KPI; KPI legacy parity reference updated. |
| 2026-10-29 | Proactive bug sweep (4 parallel audits + fuzzing): **live updates** (§8.3: customer app and every dashboard refresh on cancel / reschedule / edit / payment / plan / wallet; `admin:live`; `kind` pings; report-cache expiry; `onApiWrite`); **WhatsApp bot** (§7.5: intent layer, live price list, plans only via website, typed answers, clearer confirmations, Title Case); **response clarity** (`utils/response_text.py`: messages name the booking, ₹ whole rupees, 12-hour slot and wallet effect; 403 carries `required_roles`/`your_role`; 422 message names the first bad field; staff reschedule and complaint notifications say the new time/status; subscription cancel refuses a repeat; storage miss and unknown conversation are 404); **9 fuzz-found 500s fixed** (bad dates, huge `days`/`page`, accounts without `created_at`); `manager_summary` and dashboard `delayed`/`top_services` exclude cancelled bookings; frontend: captains page error state, 6-digit pincode and 32-char coupon limits matched to the API, dead helpers removed. Known gaps: `dashboard` suspicions and unused routes listed in §15. |
| 2026-10-29 | Site attack / QA pass (`docs/SITE_ATTACK_QA_REPORT_2026-10-29.md`: 108 routes × 3 widths, 446 API routes × 8 roles, short load tests, read-only production smoke) and its fixes: admin Vehicle Types / Services / Plans switches are labelled and confirm before deactivating; `HEAD` works on `/api/health` and `/api/ready`; unknown API paths answer `NOT_FOUND` in the app envelope (other HTTP errors keep FastAPI's shape); wrong `/auth/otp/verify` code is `success:false`; address pincodes (profile + quick-booking) must be exactly 6 digits and vehicle-type / category / service / center / plan names at least 2 characters; a non-JSON WebSocket frame closes with 1003 (no traceback); CSP `connect-src` allows `analytics.google.com`; hero zoom starts after first paint; `/index.html` redirects to `/`; Cloud Run default concurrency 250 → 80 (one instance queued requests up to 7 s at 200 concurrent; raise with `CLOUD_RUN_CONCURRENCY`); frontend: manager-dashboard and thank-you layout-shift skeletons, ≥40 px tap targets, `<main>` landmark and page titles, staff sidebar drawer below 1024 px, duplicate-city address line, 6-digit pincode input. Not changed: login lock is per account+device+IP (the report's lockout was its own single-device load test). |
| 2026-10-29 | Complete coupon system (§7.12): coupon box on every booking path (web logged-in, no-login, WhatsApp bot with Confirm / Have A Coupon Code / Cancel); use-type (`applies_to`) enforced in every flow; restrictions (services, car types, centers, first booking, new customers, specific customers, weekday / time window, stackable with offers, combine with plan) on coupons AND bundles; one central validity function; legacy coupons migrated at startup; admin forms + list show use-type and restrictions; plan floor ₹1; attack pass (28 cases) with 3 fixes (look-alike folding, uncapped code length in 3 schemas, plan-visit oracle). |
| 2026-10-29 | Booking money tools: manager / admin **Give Discount** on an existing booking (`POST /bookings/{id}/discount`, whole-rupee target or percent, reason, idempotency key, `expected_version`, dry run, visit scope; total / due / platform earning move once, surplus of money already paid goes back to the wallet capped at what was paid), manager Reschedule exposed for every not-started booking (unpaid stays `awaiting_payment`, 8/h per booking), admin full edit `PATCH /admin/bookings/{id}` (every field, any status, dry run + money impact, append-only payment adjustments, captain-wallet delta rows) with the immutable `booking_adjustments` history, drawer UI (Give Discount, Reschedule, Edit Booking (Admin), history timeline), customer discount message, manager bell on admin edits; red-team of the booking surface (§13) with five fixes. |
| 2026-10-29 | Coupon bundles (§7.11): admin bulk-imports single-use / N-use codes from a one-column CSV with a per-row preview, manages them as one unit (benefit, one expiry, uses per code, switch off, delete rules), a server-paginated status table + CSV export for 100k-code bundles, atomic one-time redemption with release on cancel/delete/failed create, a code-guessing guard (`COUPON_MISS_*`), audit entries. New collections `coupon_bundles`, `coupon_codes`; regular coupons unchanged. |
| 2026-10-28 | Auth hardening: login throttle per (account + device + IP) with escalating locks, hashed trusted devices and an IP credential-stuffing ceiling (no account-wide lockout); OTP requests 60 s per phone re-sending the SAME live code, per-source escalating holds, per-phone reserve, platform message budget + bell alert; WhatsApp-first with SMS fallback (send error or `failed` status webhook, detect-and-fall-back — Meta can't pre-check numbers) and a Send Code By SMS Instead button in every OTP popup; no account enumeration (identical answers for customer / unknown / staff, `new_account` removed, booking-access constant, staff numbers get a pretend send); proxy trust 0 / >1 refused at boot (`ALLOW_PROXY_COUNT_GT_1`); Razorpay webhook checks captured amount + currency; temp-password template key documented. New collections `rate_counters`, `abuse_holds`; env `LOGIN_*`, `OTP_*`. Tests `test_login_lockout.py`, `test_auth_hardening_*.py`. |
| 2026-10-28 | GPS integrity (§7.10): arrived / start / complete are refused outside the geofence (accuracy-aware), on a missing, stale, future, weak or replayed fix, or when the stored breadcrumb trail teleports / freezes / has constant accuracy / is missing; refusals are 409 `GEO_CHECK_FAILED` with an Ask-Manager-To-Approve flow (single-use, expiring, audit-logged manager/admin override of one step of one job); minimum wash time; `geo_checks` / `geo_suspect` / `geo_override` evidence, `geo_events`, flag counts, staff Location Verdict; captain app sends fix metadata, queues pings, wake lock, Location Check chip. Kill switch `GEOFENCE_ENFORCE`. Tests `test_gps_integrity.py`; the old flag-only arrival tests were rewritten. |
| 2026-10-28 | WhatsApp bot alignment: holidays (warm `holiday_service.friendly_message`, next open days from `_scan_days` over the booking window, stale-tap/hold/confirm/reschedule paths), "Use My Plan" step `q_plan` (own plans via `list_my_subscriptions` judged by `pass_usability`; one plan = Use My Plan / Pay Normal Price buttons, two or more = chooser; the pick is named on the line as `subscription_id` (+ car) so quote and booking consume it through the one BookingService path; Last Booking Day respected; exhausted/scheduled plan → one-line reason and normal price), cancel prompt shows `cancellation_charge_preview` (charge, plan wash, wallet) and the wallet line after, chat linked to an account whose phone is not the sender's is dropped (`_live_customer_id`). The bot has no OTP step and does not sell plans (nothing to align there). Tests `test_whatsapp_bot_alignment.py`. |
| 2026-10-28 | KYC privacy pass: documents private by construction (local provider uses a private dir + 404 on the static path, strict random keys, sniffed type), hardened download headers, per-user rate limit, audit of every non-owner view and refusal (module `kyc`), verified packets immutable for the captain (409 + message, upload blocked), re-verification endpoint + `kyc_versions` history, `kyc_retained` on account delete, migration module/script, manager UI Request Re-Verification. Tests `test_kyc_privacy.py`. |
| 2026-10-28 | Red-team pass 2 (live, local): full 412-route role x endpoint matrix, webhook forgery, websocket and race attacks, rate-limit/proxy trust, dependency and secrets-in-history scans — see §13. Fixed: RT-01 (the recycle-bin restore now refuses a date that became a holiday), websocket hardening (`slots:` channel shape, 20 sockets per account, 64 KiB frame cap), `certifi` 2026.10.19. Tests `test_redteam2_*`; the `test_feat_holidays_booking` restore expectation was reversed. |
| 2026-10-28 | Red-team pass (local dev stack): auth/session, authz/IDOR matrix, money/booking-logic, injection/XSS/upload, infra/config and insider-abuse checks against every router — see §13. No code change (nothing low-risk-and-clear to fix was found; one finding — `restore_booking`'s deliberate holiday-check skip — reported, not fixed). Full backend suite run on a fresh local DB. |
| 2026-10-28 | Plans audit: extended passes now usable on every auto-apply path (`_usable_passes` honours `extended_until`); plan picker data (`covers`, `usable`, `unusable_reason`, `explicit_only`) on all pass lists + `subscription_ids` on quote lines; per-car plan chooser in QuickBookFlow (manager Log A Done Job + booking, customer booking); overlap rule type-pass vs car-bound (§7.3); tests `test_feat_planfix_*`. |
| 2026-10-28 | Names + customer location: deleted vehicle types keep their name (soft delete, `VehicleTypeNames` resolver, `/vehicle-types/lookup`, tombstone backfill boot task, "Removed" tag in admin, no raw ids in CRM/garage/KPI); customer home center/city/pincode on `users` (derivation precedence, address + booking hooks, resumable boot backfill + script, `/users` and `/crm/customers` filters/sort, new indexes, admin Users Center/City columns). |
| 2026-10-28 | Festival / broadcast campaigns (admin): MARKETING template `blussit_festival_greeting` (image header + one message variable, print script `print_festival_template.py`), `wa_campaigns`/`wa_campaign_recipients`, server-resolved selection (all/none/ids + excluded/included + filters) over opted-in-by-default customers, API queues and the worker drains at the token-bucket rate with leases, resumable and idempotent, status webhook counts, caps (`WHATSAPP_CAMPAIGN_*`), test send, cancel, audit; admin Campaigns tab (wizard + live progress). Tests `test_whatsapp_campaigns.py`. |
| 2026-10-28 | Finance ledger: admin-only `finance_entries` (credit/debit, paise, IST day, soft-void + audit), `/admin/finance/*` (entries, summary, CSV, categories), bookings earning read from `admin_collections.net_collected` (received money, 60 s cache), admin page "Expenses & Sales" (§7.9). Tests: `tests/test_feat_finance_*.py`. |
| 2026-10-28 | Reconcile: sweeps and views use the USABLE pass end (`pass_usable_until` = later of `end_date`/`extended_until`) — the "ends soon" sweep, wash reminder, pass-ending date text, KPI expiring count/`days_left`, society card counts — so an extended pass is never reported ended or "ends today"; vehicle delete (and retype, now incl. paused) refused while a pass is inside its extension; `refuse_overlapping_type_pass` kept (one car is never paid for twice; test setup gained a second car for the type pass to serve); customers see "Removed Car Type" instead of a blank type name; sitemap.xml stays a build artifact (revert after build). Tests: `test_reconcile_extension_sweeps.py`. |
| 2026-10-19 | Holiday system: `holidays` collection + `HolidayService` (30 s in-process cache), one HOLIDAY check in `_reserve_slot_capacity` / `hold_slot` / `precheck_quick_booking`, holiday-marked `available_slots`, admin `/admin/holidays` (list/create/edit/end/preview, audited, affected bookings — never auto-cancelled), public `/public/holidays` (60 s cache) and `/holidays/mine`; website popup (lazy, once per session, beats the offer popup), slot-picker notice + Holiday chips, `/book?date=`, bot holiday reply, manager banner (§7.8). Tests: `tests/test_feat_holidays_*.py`. |
| 2026-10-13 | Contact Card: activity/logs/reports spec — anonymous callers (hash only, per-card owner labels), owner activity log, admin overview + per-user table (purchased, activated, last used, daily calls/alerts/scans/notifications), daily roll-ups, managers see no logs. |
| 2026-10-13 | Contact Card: quiet hours owner-managed (default 10 PM–7 AM), mandatory admin-managed call limits, ExoPhone number as an admin setting (changeable, read live). |
| 2026-10-13 | Contact Card V1 decisions: admin-set price/discount/max per order/delivery fees; online-only customer orders; admin card templates (sample card + marked QR and ID places) and a sheet designer; one 8-character letters-and-digits Card ID in the QR and printed. |
| 2026-10-13 | Contact Card spec cut to V1: Indore only, hand delivery by the center's team with a per-km charge, scan-to-activate; pan-India + Shiprocket moved to V2. |
| 2026-10-12 | Design document for the Blussit Contact Card added ([CONTACT_CARD_ARCHITECTURE.md](CONTACT_CARD_ARCHITECTURE.md)); no code yet. |
| 2026-10-09 | Google Tag Manager container `GTM-NP986HT3` added to `frontend/index.html` (loaded after page load, live host only; noscript iframe after `<body>`). The container is empty — GA4 (`G-HLQLRBBC24`) and the Meta Pixel stay in index.html, so never recreate them as GTM tags (double counting). |
| 2026-10-09 | SEO scan fixes: the home page has ONE `<h1>` (the phone layout's duplicate headline is a `<p>`); the decorative plan/society card images and the noscript Meta Pixel image got descriptive `alt` text. |
| 2026-10-09 | No "set a password" screen for customers anywhere: the route guard, the mandatory-gates modal and the profile banner ignore `must_change_password` for the customer role (staff keep it), and boot task `clear_customer_password_gates` clears leftover flags and drops the temp/unknown password on customer accounts (sessions end via `token_version`). WhatsApp-created customers never carried the flag. |
| 2026-10-09 | Customer code login (`otp_login`) no longer leaves the mandatory "set a password" gate: an account carrying `must_change_password` (guest sign-up, manager-created with a temp password) has the temp/unknown password dropped and the flag cleared once the phone is proven; sessions that knew it are signed out (`token_version`). Landing "Watch How It Works" now opens https://www.youtube.com/@Blussit (also in the JSON-LD `sameAs`). |
| 2026-10-09 | Fix: the WhatsApp OTP (authentication template) was refused by Meta with 132018 "Button at index 0 must be of type Url" — the code button is now sent as a `url` button component carrying the code as text (was `copy_code`/`coupon_code`). Until this fix every OTP send failed and logins fell back to SMS. |
| 2026-10-09 | First-time login by phone: `POST /auth/otp/request` now sends a code to a number with no customer account (response `new_account: true`; staff numbers and unknown emails are still refused). `POST /auth/otp-login` for an unknown number first only CHECKS the code (non-consuming, still counts an attempt) and answers `{needs_name: true}`; the same code + `full_name` then creates the customer (`ensure_customer_by_phone`) and signs in. Login page gets a "Your Name" step after the code. `verify_otp` / `verify_phone_proof` gained `consume=False`. Fix: `lowercase_user_emails` is a module function again (it had swallowed `UserRepository.list_by_role`). |
| 2026-10-09 | Log A Completed Job: where it was done is now a saved address of the picked customer (chips, default pre-selected), "+ New Address" (map pin or typed address + optional pincode) or plain text. `ManagerLogBookingRequest` takes `address_id` (must be that customer's), `address` (QuickAddress) or `address_line`; new pinned addresses are saved with their pin; no coverage check (job is already done). |
| 2026-10-08 | Account emails are stored lower-case and email login is case-insensitive: staff create lower-cases the email, `UserRepository.find_by_email` / `find_by_identifier` match either case, boot task `lowercase_user_emails` lower-cases existing rows (skips collisions, logged); login / forgot-password / staff-create inputs lower-case as you type (no auto-capitalise on phones). |
| 2026-10-08 | FINAL-POLISH: custom-plan preview takes `renewal_of` (paid cart, or draft renewal being revised) and applies renew/revise's live-pass rule — the staff renewal builder uses it instead of its by-type workaround; `manager_paybacks[]` rows carry `reason_label` (stamped on write, filled on read in `_enrich_bookings` for old rows); pass date labels/messages unpadded via `day_label` ("6 Nov 2026"); `test_staff_car_type_service_names` plan-purchase test and `test_feat_small_plan_net`'s ±1 h window clock-safe around IST midnight (the explorer series buckets whole IST days from the window start). UI: society hub, staff society detail and the extend toast say "Last Booking Day: …"; `UserSubscription` gains `scheduled`, extension fields, `last_booking_day_label`, custom-pass fields, `starts_on(_label)` (casts removed); custom plan card headers (customer + staff) leave refunded cars out of counts and show "₹X Paid · ₹Y Refunded"; admin custom plans get Renew Plan / Refund Car (and link / cash / revise / cancel on a renewal). Tests: `tests/test_feat_polish_*.py`. |
| 2026-10-07 | Customer app (FE-CUSTOMER-3): custom-plan renewal on `CustomPlanCard` (renewal nested in the plan it renews via `arrangeCustomPlans`; "Renew Your Plan — New Period Starts …" + `pay_label`; "Next Period Starts …"; scheduled cars "Starts …", not bookable; refunded cars "Refunded ₹X To Your Wallet"; fully refunded carts under Past; "Want To Continue? Ask Us To Renew" on WhatsApp within 3 days of the end). "Last Booking Day: …" on every customer pass view (`components/customer/passDates.ts`, falls back to `last_bookable_day` / `end_date`). Wallet: `refund` = "Plan Refund", `payout` = "Paid Back To You" with reason · method. Edit Booking: bike counter uses the booking page's range (3+ bikes); "Distance Charge" from the dry run's `travel_charge`. |
| 2026-10-07 | SMALL batch: `CustomerWalletEntryKind.REFUND` ("Plan Refund") and `SubscriptionStatus.SCHEDULED` (= `PASS_SCHEDULED`); subscription overviews group scheduled passes on their own (KPI `scheduled`, `status=scheduled`; a started-but-unpromoted one reads active); car retype/removal, user and center delete guards count scheduled passes as live; renewal-aware pass-ending / pass-ended notes (`renewal_lined_up`: "Your plan continues on … — next period already paid"); net plan revenue — `plan_refunds` + `plan_revenue_net` beside the unchanged gross on KPI overviews / explorer, `refunds` / `revenue_net` on manager plan sales, `refunded_amount` / `net_amount` on plan-purchase rows, `center_plan_refunds`, index `car_refund_at`; captain booking views hide `manager_paybacks` / `paid_back_total` (and the captain's priority answer is now redacted like his other reads); PLANS-2 notes added to §6.5 / §7.3; `test_manager_subscription_offers.py` no longer asserts global collection emptiness. Tests: `tests/test_feat_small_*.py`. |
| 2026-10-07 | MONEY-2: manager payout replaced by a booking-linked **payback** (cancelled / delayed / issue bookings only; wallet credit first, else goodwill on the booking; per-booking cap; `customer_paybacks` collection; `CUSTOMER_PAYBACK` audit); admin `GET /wallet/payouts` filters by center/date and lists wallet + goodwill paybacks; collections `paid_back_by_managers` + `net_collected`, `tips_cash` / `tips_online`; tips carry `tip_method` (cash default; legacy tips migrated to cash); staff wallet view marks `own_center` and hides another center's booking details from a manager. Edits / on-site adds on a bike booking accept Extra Bike Wash × N (2 → 4 bikes prices like a fresh 4-bike booking; still refused on cars); edit answers (save + dry run) carry `travel_charge` (visit + per car). Tests: `tests/test_feat_money2_*.py`. |
| 2026-10-07 | QA fixes: centers created via `POST /service-centers` store `is_active: true` and every center lookup treats a missing field as active (new centers were invisible to address lookup); custom-plan preview takes the same customer identification as create and refuses cars on a live pass like create; `/payments/collect/cash` logs a warning without `expected_amount` (unused `paymentApi.collectCash` removed); delivery health cache 60 s → 15 s + `?fresh=1`; extension message "usable until 19 Oct 2026" and live-pass refusals honour the extension; on-site adds / edits refuse services the booking page doesn't offer the type, all add-on pickers share `offeredAddons`. UI: flag codes shown as labels (`issueLabel`), delivery-health status labels + Refresh, template catalogue as cards on phones, "Select Date", "Open In Maps", "Used For Booking". Tests: `tests/test_feat_qa_*.py`. |
| 2026-10-07 | Security review of the feature round: customer booking views no longer carry `captain_wallet_posted` / `captain_cash_collected` / `captain_wallet_captain_id` / `captain_wallet_rev`; a customer's own cancel answers redacted; universal message capped at 5 per customer per 24 h; concurrent duplicate on-site add-ons refused. Tests: `tests/test_feat_sec_*.py`. |
| 2026-10-07 | Follow-up: every display/geofence reader uses `address_snapshot` (staff directory, bot, customer 360, area KPI); legacy applied charges settle on the wallet; add-on next-job warning; edit `dry_run`; car-bound standard pass auto-apply restored (regression from the SOC-4 fix); `/payments/collect/link` returns `amount` in rupees + `amount_paise`; overview rows gain `usable_until` / `last_bookable_day` / `society_id`; charge views gain `settlement` / `wallet_credited`; manager collections gain `custom_plans`; `STAFF_RESET_REFUSED`; test-isolation fixes. Customer app: `/app/wallet`, custom-plan cards, "Book A Plan Wash" sheet for car-bound passes, Edit Booking sheet with exact preview, cancel preview with wallet outcome. |
| 2026-11-23 | **Discount: wallet or discount only.** Giving a discount on an already-paid booking used to always credit the extra to the customer's wallet; the Give Discount dialog now asks "Add To Wallet" or "Discount Only" (`payback`), tested in `test_bookedit_discount.py`. |
| 2026-11-23 | Cost: Secret Manager was ~₹2,400/month because every deploy added a version of each of the 12 secrets (~39 each, all enabled and billed). `deploy-gcp.sh` now adds a version only when the value changed; old versions were destroyed (newest 2 kept per secret; services read `:latest`). Measured 7-day use of both Cloud Run services: ~2 % CPU, ~20 % of 1 GiB. Load balancer (`blussit-api-https-rule` → NEG → `blussit-api`, cert for api.blussit.com) cannot simply be deleted: Cloud Run domain mappings are preview / not production-ready, so `api.blussit.com` needs a replacement first. |
| 2026-12-22 | **Speed + SEO pass (Lighthouse home 69 / book 77).** Home LCP was a second, later candidate: the hero H1 painted in a fallback font, then re-flowed bigger when Outfit arrived (the font was only discovered after the async Google Fonts CSS). Outfit is now self-hosted (`public/fonts/outfit-latin*.woff2`, `@font-face` at the top of `index.css`, preloaded in `index.html`, removed from the Google Fonts URL, `/fonts/*` cached immutable in `vercel.json`). `HeroWashScene` builds only the scene for the current width (`useWideScreen`; the prerender still writes both) — about half the home page's elements. `/book`: `BookSkeleton` now renders the real `BookHero` (so the `<h1>` exists while the session check runs — Bing flagged "H1 tag missing" on the JS-rendered page), hero/footer images re-encoded smaller (+ `book-hero-720`, `blussit-logo-320` srcsets, width/height). The call-button ring animates transform/opacity only (pseudo-element, not box-shadow). Contrast: booking placeholder text, slot-card date text and the Available badge darkened. New public R2 uploads carry `Cache-Control: public, max-age=31536000, immutable` (`_r2_upload`; old objects need a Cloudflare cache rule). The home "Cities we serve" chip for Indore (home city) now links to `/` like the others. |
| 2026-12-23 | **AWS Lightsail deployment (migration target, GCP kept as fallback until cutover).** One Ubuntu 24.04 VM (2 vCPU / 2 GB, Mumbai, static IP) runs Docker Compose from `deploy/lightsail/`: `api` (RUN_MODE=api, 1000 MB, health `/api/ready`), `worker` (RUN_MODE=worker, 500 MB; single-flight under the Mongo lease so a second worker idles), `caddy` (TLS via Let's Encrypt, HTTP/3, waits for the api to be healthy, hosts from `/opt/blussit/.env` `API_HOSTS`, default `api-new.blussit.com`; add `api.blussit.com` only after DNS points to the VM). Settings stay in `backend/.env.production`, copied to `/opt/blussit/secrets/` by `scripts/deploy-lightsail.sh` only when changed (no compose `env_file`, so `$` is never expanded). The script rsyncs `backend/`, builds on the VM, validates both roles with `python -m app.core.config --check --require-production` + `import app.main`, swaps `blussit-backend:current/previous`, waits up to 180 s for health and auto-rolls back; `--rollback` restores the previous image. Server hardening: key-only SSH, fail2ban, unattended-upgrades, 2 GB swap, Docker log rotation. The API hostname stays `api.blussit.com` so Razorpay / Meta webhooks, Vercel `VITE_API_BASE_URL`, CSP and CORS need no change at cutover — only the A record moves. Outbound IP is the static IP (checked from it: Delhivery, Routes API, MSG91 verify, WhatsApp Graph, Razorpay all answer; Atlas Network Access must list it). Cutover: lower TTL → stop GCP worker → start VM worker → add `api.blussit.com` to `API_HOSTS` → switch A record → watch logs. |
| 2026-12-26 | **Self-healing database connection + container restart; Android inbox fixes; themed scrollbars.** Incident 2026-12-25: after the Atlas M0 → Flex upgrade every already-running API/worker (Lightsail and Cloud Run) kept failing (`/api/ready` database timeout, TLS handshake errors) while a fresh connection worked; only a restart fixed it, and Docker never restarts an `unhealthy` container. Fix, two layers: (1) `app/core/db_watchdog.py` (started in every RUN_MODE when `APP_ENV=production` and `DB_WATCHDOG_ENABLED`, default on): every 15 s it pings with the app's own client; after 45 s of continuous failure it pings with a FRESH client — fresh OK ⇒ the long-lived client is wedged ⇒ SIGTERM self (hard exit after 15 s) so Docker/Cloud Run start a clean process; fresh also fails ⇒ real database outage ⇒ no restart (no churn); never within the first 60 s. Tests `tests/test_db_watchdog.py`. (2) `app/scripts/docker_healthcheck.py` replaces the compose health checks: after 10 consecutive failures (~5 min api, ~10 min worker) it SIGKILLs the uvicorn process so `restart: unless-stopped` recovers hangs the watchdog cannot see (no docker.sock mount needed). Runbook note: after ANY Atlas tier/cluster change, restart all API + worker processes and check `/api/ready`. Frontend: WhatsApp inbox (`InboxView.tsx`) uses `100dvh` (Android's collapsing browser bar), `overscroll-contain` on its three scroll panels, scrolls only the chat panel (not the page) and only when the reader is at the bottom or just opened the chat, and refetches on window focus / reconnect; `body.staff-v2` sets `overscroll-behavior-y: contain` so Android pull-to-refresh can no longer reload an admin/manager/captain screen (iPhones have no such gesture). `index.css`: one global scrollbar treatment (slim 4px rounded slate thumb, no track/arrows, firms on hover, brand blue while dragging; Firefox via `scrollbar-width`/`scrollbar-color`). |
| 2026-12-26 | **Performance, resilience and hardening pass (audit of 32 items; see the status table in docs/CACHING_PLAN.md §Appendix is NOT repeated here — this row is the code map).** **Database load:** `core/dependencies.resolve_access_token` fetches only the 9 fields it uses (`_AUTH_PROJECTION`) on every authenticated request; `BookingService._enrich_bookings` runs its 6 independent lookups concurrently with ONE shared users `$in` (was 7 serial calls); `BaseRepository.find_many` counts at most `COUNT_CAP`=20,000 and `PaginationParams` refuses `page × page_size` > 50,000 and any sort field that is not a plain field name (422); `CouponUsage.counts_for_user` replaces a count per coupon; shop storefront collections load their products + live offers once; manager `eligible-captains` runs its ≤5 Routes ETA calls concurrently; `/analytics/manager-dashboard` goes through `report_cache` (60 s, single-flight); the manager notification list clears handled alerts at most every 20 s per manager (`CLEAR_EVERY_SECONDS`). **Observability:** `core/metrics.py` (`MetricsMiddleware`, innermost of the request-id middleware): per-route-template latency histograms → `GET /api/metrics` (Prometheus) and `/api/metrics/summary` (p50/p95/p99, 5xx rate, DB ops/s, circuit-breaker states) — both 404 from the internet (Caddyfile `@internal`), read inside the container by `app/scripts/metrics_summary.py` / `scripts/check-latency.sh`; one JSON access-log line per request (`app.access`: method, route, status, duration_ms, user_id, role, request_id, run_mode; health/metrics skipped, 2xx sampled 10 %, every 4xx/5xx and every request ≥1 s logged); `core/db_monitor.py` (pymongo CommandListener) counts operations (the Atlas Flex ceiling is ~500 ops/s) and logs any command ≥300 ms with its collection; Mongo pool `waitQueueTimeoutMS=5000`; optional OpenTelemetry (`core/telemetry.py`, `requirements-otel.txt`, off unless `OTEL_ENABLED` + `INSTALL_OTEL=1` build). **Resilience:** `core/circuit_breaker.py` (closed/open/half-open, one probe) around Google Routes (instant haversine fallback) and the Meta WhatsApp send (open ⇒ `SendOutcome(transport_failure, reason="circuit_open")` so the delivery queue retries later, no outbox row per attempt); `core/idempotency.py` + `idempotency_keys` (TTL 24 h): `Idempotency-Key` header (24 h replay, key reuse with another body = 422) or, without it, an identical body from the same user within 20 s is a double submit and replays the first result — on `POST /shop/orders`, `/bookings`, `/bookings/quick`, `/bookings/group`, `/bookings/manager-create`; a failed first attempt is forgotten so the retry runs; an in-flight duplicate gets 409 `IDEMPOTENCY_IN_PROGRESS`. No per-request deadline middleware on purpose (cancelling a handler mid-write is worse than a slow request; every outbound call already has its own timeout) — Caddy now enforces `dial_timeout 5s`, `response_header_timeout 60s`, `lb_try_duration 8s` (rides out an API restart). **Backups:** `app/scripts/backup_mongo.py` — every collection (minus ws_events/idempotency/distance cache/locks) → canonical extended JSON → gzip → Fernet (`BACKUP_ENCRYPTION_KEY`, refuses to run without it) → private R2 bucket `backups/mongo/YYYY/MM/`, read back and sha256-checked before the run counts; 30 daily + 12 monthly kept; `--restore-check` (read-only compare with live) and `--restore NAME --into-db SCRATCH` (never the live DB); runs recorded in `backup_runs`; `scripts/deploy-lightsail.sh` installs `/etc/cron.d/blussit-backup` (02:30 IST backup, Sunday restore check) when the key is set. Atlas snapshots stay as the second copy. **Deploy safety (`scripts/deploy-lightsail.sh`):** api AND worker healthy → smoke through the PUBLIC https front door (readiness, services, vehicle types, `/api/metrics` hidden) → 60 s watch of the 5xx rate (`metrics_summary --max-error-rate 0.05`) → tag `last-good` (+ `/opt/blussit/LAST_GOOD`); any failure rolls back to `last-good` (else `previous`); `scripts/smoke-deployed.sh` is the same black-box check for any URL; `.github/workflows/backend-tests.yml` runs the suite on a throwaway replica set. **Security:** bcrypt rounds explicit (12) + rehash-on-login when the policy changes (`needs_rehash`); CORS methods/headers are explicit lists (Authorization, Content-Type, Accept, X-Device-Id, X-Request-ID, Idempotency-Key); payment-link result page HTML-escapes title/detail. **Scaling readiness:** `WEB_CONCURRENCY` (Dockerfile `--workers`, compose default 1) — with N>1 the in-process rate-limit counters, caches and Mongo pool (30 each) are per process; `APP_GZIP=false` on Lightsail so Caddy (zstd/gzip) compresses off the Python loop; Caddy is ready for more upstreams (`lb_policy least_conn`, active check on `/api/ready`). **Uploads/UI:** `POST /uploads/photo?optimize=true` re-encodes avatars/testimonials to resized WebP (proof photos untouched); invoice PDFs render in a worker thread; frontend: shared `Skeleton`/`TableSkeleton` (DataTable no longer shows a spinner), skeletons on the main customer screens, debounced society/pincode search, `dvh` heights, lazy/async images, reserved space for the offer bar and shop hero, an Inter metric-matched fallback font, optimistic notifications / inbox mark-read & status / priority / enquiry status, an opacity-only route fade (`PageTransition`), the one spring animation replaced. Not done (deliberate, see the status table in the session notes): httpOnly refresh-token cookie, server-side `must_change_password` gate, WhatsApp-webhook ack-first queue, Redis shared limiter/cache (docs/CACHING_PLAN.md), in-app Brotli. |
| 2026-12-26 | **Redis read cache, a real pre-existing booking-routing bug found and fixed, and a full test round (E2E + load + static security) on an isolated QA stack.** Cache: `app/core/cache.py` + `cache_namespaces.py` — generation-versioned keys (`gen:{ns}`, bumped on write, read before each query so a write mid-query can never leave a stale value reachable), fail-open on any Redis error (circuit breaker, 3 failures → 10 s bypass), single-flight per process. Namespaces: `cat` (services/combos/categories/service_include_items/vehicle_types + city price sheets), `ctr` (service_centers/zones, also bumps `cat`), `set` (booking_policy/pricing_config/platform_features/shop_switch), `hol` (holidays), `slot:{center}` (availability, 6 s TTL — the one read that is also a write, `_sweep_holds`). Invalidation: a `BaseRepository._bump` safety net on every `create/update_by_id/update_if/get_or_init/increment_if/push_to_array/soft_delete/restore/hard_delete` (skipped inside a session — the caller bumps after its own commit), plus ~25 explicit calls at every raw-write site that bypasses the repo (`_set_city_sheet`, `ServiceRepository.set_order`, `city_pricing.copy_city`, `CityRenameService.finish` (`finally`, covers the swallowed-failure path too), `ServiceCenterService` create/update/delete/restore, `center_manager_service`, `franchise_service` backfill, `vehicle_type_service.delete`'s slug rewrite, `vehicle_type_names` backfill, `ZoneService`, raw `settings.update_one` sites, `capacity_policy_service._resync_from`, `reconcile_slot_counters` repair, `seed.py`, the one-off migration scripts). Redis itself: a `redis:7-alpine` container on the same Lightsail VM (deploy/lightsail/docker-compose.yml), no persistence (`save ""`), 128 MB cap, `volatile-lru`, password generated once into `/opt/blussit/.env` by the deploy script — no new AWS service, no added cost. Admin escape hatch `GET/POST /api/v1/admin/cache/stats` / `/clear`. 56 new tests (`tests/test_cache*.py`), including a race test that fails without the generation-read-before-query ordering. **Bug found+fixed**: `ServiceCenterRepository.find_by_pincode` sorted by `created_at` (absent on some centers, e.g. raw-inserted ones) — a tie between two active centers sharing a pincode broke in an undefined order, so `BookingService._resolve_service_center`'s no-pin fallback could silently route a booking to the wrong center, whose capacity guard was never exercised for the real target slot (this is what an apparent "9 bookings against a capacity of 3" race turned out to be — not a concurrency bug in the reservation guard itself). Fixed: sort by `_id` (never missing, monotonic with creation). Regression test added. **QA testing round**: a fully isolated backend+database (`deploy/lightsail/qa/`, a second Mongo replica set + a second api/worker from the same image, `APP_ENV=staging`, test-mode Razorpay, `WHATSAPP_PROVIDER=log`/SMS off so no real message can ever go out) temporarily took over `api-new.blussit.com`'s Caddy routing for the test window, then was reverted and torn down — this pattern (`deploy/lightsail/qa/README.md`) is reusable for future rounds without ever touching the shared Atlas cluster or real customer data. Found and fixed live during the round: the QA env's CORS list didn't include `https://test.blussit.com` (copied from `.env.production`, which rightly doesn't), which silently broke every browser call from the test frontend — a one-line env fix, not a code bug. Load test verdict: ~150 concurrent mixed users / ~75 rps clean (0% errors, p95 < 2 s) on the single-vCPU Lightsail box; early saturation at 300 (0% errors, latency ~2x); the per-IP rate limiter correctly sheds load as 429s above that with zero 5xx/timeouts/resets even at 1000 concurrent from one source IP; a dedicated oversell-race and a dedicated cache-invalidation-under-concurrent-write race both came back clean (no oversell, 0/70 stale reads). A live autonomous exploitation pass was refused by a platform safety control regardless of authorization context (not something this repo's own config can allow); a static code review of payment verify/webhook/JWT-revalidation/IDOR found no exploitable issue (each already recomputes server-side truth and re-derives ownership from the DB). |
| 2026-12-25 | **Captain commission has no cap.** Founder: managers and admins may give a captain any commission — percent 0–100, or any fixed rupee amount per booking (even above the booking's value) — "no matter fixed or not fixed". Removed every enforcement of `max_commission_percent` (default 70): `PayrollService._validate_pay` (terms now check only 0–100), `CommissionMixin.sync_commission` (no `min(target, cap)`), `set_booking_commission`, `done_job_fields` (manager-done / logged jobs; `split_by_weight` is uncapped), the commission extra / cut and edit-entry checks in `payroll_pay` / `payroll_cash` (only "can't go below ₹0" stays), `captain_pay.validate_plan_wash_pay` (no wash-value ceiling), the center-default captain commission (`DefaultCaptainPay` now 0–100). `cap_of` / `cap_message` and the `max_paise` / `max_percent` / `max_commission_percent` API fields are gone; the setting key is kept in `business_settings` but is not read. UI: "Commission Percent (0–100)", no "Max …" hints or "Can't be more than 70%" errors (`PayFields`, `TermsTab`, `CommissionFields`, `CommissionsTab`, center default). Finance / `center_profit` / KPI profit / payroll dues read the posted ledger rows, so they needed no change: a commission above the booking value is posted, paid by invoice, subtracted in `captain_pay` / `payroll_accrued_by_center`, and `center_profit` goes negative (margin % guards a zero denominator); the money check raises nothing for it. The ≥ 40 % "High commission set" admin alert still fires (a notice, not a block). Tests: `tests/test_commission_no_cap.py` (3), updated `test_payroll_commission.py`, `test_payroll_terms.py`. |
| 2026-12-27 | **City switch can no longer show the old city's prices.** Cause: the public catalogue query used one cache key (`public-services`) while the city was read from a global at fetch time, so after a switch the previous city's prices stayed on screen until the new request finished (long on a weak network). Fix (frontend only): the catalogue is cached PER city — `publicServicesKey(city)` / `publicServicesQuery(city)` in `api/catalog.ts` (`['public-services']` = primary, `['public-services', city]`; same keys the booking flow and edit sheet already used, so they share the cache) — and every price screen reads it through `usePublicServices()` (`hooks/usePublicServices.ts`), which re-renders the moment the price city changes (`subscribePriceCity` in `lib/city.ts`). After the visitor picks a city themselves (`markCityPicked`), no previous-city data is held (`keepUnlessPicked`), so each screen's own loading skeleton runs until the new prices are back; a first visit's automatic city still keeps what is on screen. A signed-in customer's pick shows at once while it saves (`useCity`: `save.variables` while pending; a failed save restores the old city). `CityPriceSync` runs in a layout effect (no stale frame) and no longer invalidates the catalogue (new key fetches itself). Single-service reads key by city too (`['service', id, city]`). Deploys already never touch admin-owned prices/includes/offers/city sheets (boot tasks are insert-only; `tests/test_deploy_never_overwrites.py`, 11 green). |
| 2026-12-27 | **Log A Completed Job showed the wrong prices to a manager.** In `QuickBookFlow` the manager's own-center read was enabled only for the New Booking mode, so in `manager-log` the price city came from whichever center the customer's saved address fell under (or none = the primary list). Now a logged job is always priced at the logging center's city (`flowCity` = picked center for admin, own center for manager, never the address's center); the services list waits for the manager's own center instead of showing the primary list first, and no previous city's list is held while the right one loads (the server already priced the quote by the logging center — only the on-screen list was wrong). Frontend only. |
| 2026-12-27 | **Admin city tabs flipped between 2 and 7 cities; booking page ignored a city change.** (1) The admin catalogue's tab bar (`useAdminCity`) and the customer city picker (`useCity`) both cached their list under the query key `served-cities` — but they are different lists (management cities = each center's own city vs the names customers pick, i.e. covered cities). Whichever loaded first filled the cache, so the admin saw 2 tabs one time and 7 the next, and prices edited under a covered name (Delhi, Gurugram ...) went to a list customers never read. Admin now has its own key (`admin-management-cities`). (2) Backend guard: `_set_city_sheet` resolves any name sent through `resolve_city`, so a covered name files the prices on the center's OWN (pricing) city sheet — a stray list can no longer be started (`test_a_price_sheet_is_always_filed_under_the_centers_own_city_even_when_a_covered_name_is_sent`). (3) Booking page (`QuickBookFlow`): a customer's service list was priced by the center of their saved address (`coverage === 'covered'`) and ignored the city picked in the header; it now follows the chosen city (`askCity = priceCity || flowCity`; staff still price by the center doing the job). |
| 2026-12-27 | **An admin previewing the website/booking page saw primary prices whatever city was picked.** `CityPriceSync` keeps the APPLIED price city empty for staff on purpose (their own screens — catalogue editor, manager booking, quote — work on primary/explicit prices), and the public price screens read that applied city, so a signed-in admin or manager never saw a city's prices. New `useDisplayCity()` (`hooks/usePublicServices.ts`): customers/visitors = the applied city (unchanged); staff = the city picked in the header (the same rule `CityPriceSync` uses for a customer). `usePublicServices` (landing, offers, service policy) and `QuickBookFlow` in its non-manager modes (the public /book page an admin opens) use it for the list, the quote city and the coverage checks; manager/log modes and every staff screen still price by the center. Frontend only. |
| 2026-12-27 | **WhatsApp inbox: opening a chat showed a blank panel for 1–2 s on mobile data.** Server and network were fine (Cloud Run logs: list/messages/read 20–50 ms; only sends ~1.1 s and Meta media 1–4 s). The cost was client-side: every chat has its own URL, so a first open needs a CORS preflight + the request, and the panel showed only a tiny spinner. `InboxView` now prefetches a chat's thread on `pointerdown` of its row and warms the newest 4 chats when the list loads (`warmThread`, `WARM_THREADS`), and the open-chat panel shows a centred spinner with "Loading Messages…" (the first attempt used skeleton bubbles in `#EEF2F7` on the `#f6f4ef` chat background — nearly invisible, so it still looked blank). Follow-up: opening a chat also mounted the hidden customer panel (profile + tags + agents, each with its own preflight) and fired mark-read at once, all competing with the messages request on mobile data; the panel now mounts only when visible (`≥1280px` or its drawer open) and mark-read waits for the thread; newest 8 chats are warmed. No backend change. |
| 2026-12-29 | **Pay online: OTP → Razorpay window → (failed) Try Again / Pay On Delivery.** Before: booking → `/thank-you` page (lazy chunk + animation) → "Pay Now" link, slow and an extra page. Now `QuickBookFlow.submit` hands the booking's confirmation ticket to `runPayment`, which opens the Razorpay modal at once (`payWithTicket`, script preloaded while the form is filled). A guest has no session, so new public routes `routes/v1/ticket_pay_routes.py` (`/pay-ticket/create-order|verify|failure|status|state|switch-to-cash`, rate-limited like their logged-in twins) authorise by the ticket — it can only pay for, or switch to cash, ITS OWN booking/visit; every rule is the existing service's (price server-side, signature check, `BookingService.cash_refusal_reason` — new helper, `switch_to_cash` now calls it — for prepaid / plan extras / no-cash items). Not paid → `PayOrCashDialog` (Try Again, Pay On Delivery hidden when cash is refused, slot-hold minutes left from the server's clock); cash = a normal cash booking, confirmed on the spot, nothing rejected. Paid → `trackPurchase` once (same event id) → `/thank-you` as confirmed. Ticket life 30→120 min (must outlive the payment window); `GET /purchase-confirmations/{token}` now overlays the LIVE booking state (`awaiting_payment`, `payment_method`) so the page reads confirmed after paying/cash and after a refresh. The WhatsApp payment link is still sent. The same `PayOrCashDialog` (now driven by a `PayChoiceApi`: ticket for the booking flow, the signed-in customer's own booking calls on `BookingDetailPage`) appears after a failed/closed payment on the booking page too — the plan-wash sheet and the dashboard's Pay Now reach payment through that page (`?pay=1`) — and the button there reads "Pay On Delivery". Water/power note on the confirmation page is one quiet line (`WaterPowerNotice compact`). Tests: `tests/test_ticket_pay_routes.py`. |
| 2026-12-29 | **Captain "Start Heading" opens 90 minutes before the visit (was 30).** Long distances in some regions. New `HEADING_OPENS_MINUTES = 90` in `booking_service.py` gates `start_heading` only (message says 90); `START_WINDOW_MINUTES = 30` stays for the starting-soon reminder, and the lateness stages / penalties are unchanged (an early start is stage "early", no penalty). Captain UI: `headOutOpensAt` (`jobState.ts`) and the heading note (en/hi). The "taking unusually long on the way" sweep (`find_bookings_stuck_on_the_way`) now counts from the LATER of leaving and the job's own start, so leaving early never raises it. Tests: `tests/test_captain_start_window.py`. |
| 2026-12-29 | **Mark As Done showed a commission base that ignored services added on site.** The dialog's `base` came from `subtotal` (the price at booking — `add_services_on_site` raises `total_amount` / `added_services_total`, never `subtotal`), so "This job is ₹X · Y%" and the suggestion were short by every add-on. The SERVER already worked it right (`booking_money.commission_base_paise` = current total minus tip, carried balance, distance, cancellation charge and tax; plan wash adds back the waiver), so the stored commission was never wrong. New `commissionBaseOf` (`api/staffBookings.ts`) mirrors that formula and `MarkDoneForm` uses it on the cars still closing. Regression test: `test_commission_follows_the_new_price_after_services_are_added_and_a_discount_given` (`tests/test_commission_no_cap.py`). |
| 2026-12-29 | **Coverage Requests: city filter + every city counted.** The tiles showed only two "cities" because they were the top 2 groups of `pincode, or city_area when there is no pincode` — a request with a pincode (every WhatsApp one, and the website's pincode form) carried no city, so only the few who typed a city (Bhopal, Raipur) could win. Each lead now has a `city` (`coverage_leads.city`): typed city when no pincode was given, else looked up from the pincode through the courier directory (`delhivery_service.check_pincode`, cached, 2.5 s cap, never blocks the request); older leads are filled a bounded few at a time when the admin summary loads (`backfill_cities`, `city_checked_at` marks answered pincodes). `GET /coverage-leads?city=` filters (case/space-insensitive); `GET /coverage-leads/summary` adds `cities` (all, most people first). Page: tiles for the 4 busiest cities (click = filter), an All Cities dropdown with counts, City and Area columns. Tests: `tests/test_coverage_lead_cities.py`. |
| 2026-11-06 | Notifications: a read alert is deleted from the database 24 h after it was read (TTL on `read_at`, all roles). Manager Notifications page (`GET /notifications?history=true&fresh=true`): unread + read alerts (not the system-cleared ones); "Mark All Read" no longer empties the page — the read ones stay on screen, and the next time the page is opened (`fresh`) all but the newest 10 read are deleted. The bell's own polling is unchanged (unread only). |
| 2026-11-06 | Plan wash with paid extras (production BK0122: a custom-plan wash + ₹40 Rat Spray was left unpaid and released after the 30-minute window): the "Book A Plan Wash" sheet no longer says "Plan Wash Booked" for a booking that is `awaiting_payment` — it says "Pay To Confirm" and opens `/app/bookings/:id?pay=1`, where the booking page starts the Razorpay checkout once and drops the param. The booking page's "Pay Cash Instead" button is hidden when the visit is a plan wash with extras (the server's `PLAN_EXTRAS_CASH_REFUSAL` always refused it). Policy unchanged: extras on a plan wash are online-only (`BookingService._plan_extras_online_only`). |
| 2026-11-07 | Plans audit (production has two plan holders; logs carry no error bodies, so this is code + local browser repro): (1) **customers can add paid add-ons on top of a booking, a plan wash included** — new `POST /bookings/{id}/extras` (customer only, add-ons only, same lock as an edit: not once the captain is on the way / within 1 h of the slot) reuses `add_services_on_site`; the covered wash stays untouched and the extras are what is due, paid online (`amount_due`, booking page "Pay ₹X Now"); `payment` is staff-only; the customer isn't sent a notice about their own add, managers are. The Edit Booking sheet's plan card shows "Add Extras · Paid Online" chips (it used to say only date/time/address/notes can change). (2) the thank-you page said "Slot held for 30 minutes" while production's `payment_window_minutes` is 15 — it now reads the policy. (3) the unpaid-booking WhatsApp reminder and the bot's pending-payment prompt no longer offer cash for a plan wash's extras (`BookingService.visit_is_online_only`; the server always refused it). Tests: `tests/test_customer_extras.py`. |
| 2026-10-07 | Staff UI for wallet/edits/plans: `/manager/custom-plans` (cart builder + list), `/admin/custom-plans`, wallet panel + payout/adjust + Send WhatsApp Message in the customer drawer, Extend on any pass, WhatsApp new-booking switch (manager profile, admin users), template catalogue + Google review URL + config warnings (Admin → WhatsApp), Wallet Payouts tab on admin charges, Add Service / Customer Edited / Paid-Due / Part Paid in the booking drawer, Return The Plan Wash + wallet result on staff cancel. New FE modules `api/customPlans.ts`, `api/customerWallet.ts`, `api/staffBookings.ts`. |
| 2026-10-07 | Captain app: on-site "Add Service" sheet, job money card (Total / Paid / Wallet Credit Used / Due), "Customer Changed This Booking" note, "Collect ₹X — Cash or Online" at the end (409 `AMOUNT_DUE_CHANGED` refetch, wallet-credit notice, status polling). |
| 2026-10-07 | Backend of the feature round landed: customer wallet + booking money (partial payments, overpayment → wallet, delta captain wallet), customer cancel until the captain heads out, customer edit with 1-hour lock, on-site add-ons, address snapshots, custom multi-car plans + per-service quotas, extension for every pass, manager WhatsApp toggle + delivery fixes, new templates, review-request sweep. |
| 2026-10-07 | Document created. API + worker split (`RUN_MODE`, two Cloud Run services from one image), worker wiring for the pre-slot customer reminder and review requests, boot migrations (booking money, open charges → wallet, address snapshots), `WHATSAPP_BUSINESS_NUMBER` required in production. |
