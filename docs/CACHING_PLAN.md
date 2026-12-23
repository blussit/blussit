# Caching Plan — Redis on the Lightsail VM (2026-12-23)

Status: **PLAN, nothing built yet.** Written after measuring the live system (see §1) and mapping every
write path (§7). Prices and money are never served from a cache that a write can leave stale: §4.

## 1. Why (measured, 2026-12-23)

- Atlas cluster is the free M0 tier: ~92–95 ops/s hard throttle (≈0.9 s stall each second when exceeded),
  500 connections, no backups. Normal load today is only 4–7 ops/s, but one booking-page visit costs ≈70
  DB operations (8 slot calls × ~7 ops, plus services/vehicle-types/cities/policy/coverage/quote).
- Uncached endpoints on one worker: slots 14 req/s, services 52, vehicle-types/cities ~95.
  Endpoints that already have an in-process cache (features, booking-policy): 550–730 req/s.
- Target: a visit drops from ≈70 ops to ≈10, on any Atlas tier (Flex or M10).
- Database upgrade (Flex now, M10 later) is a separate founder action and is not replaced by this plan.

## 2. Principles (non-negotiable)

1. **Correctness first.** A cache may make a page slightly old; it must never change what a customer is
   charged or let a booking happen at a stale price. Booking/quote/create paths read the database.
2. **Fail open.** Redis down, slow, full or restarted → requests go straight to MongoDB. No 500s from cache.
3. **Invalidate by generation, not by deleting keys** (§3). A single atomic `INCR` after a committed write
   makes every cached copy unreachable, on every process, with no race.
4. **Cache the public (non-editor) view only.** Admin/manager catalogue editors always read live.
5. **No new cost.** Redis runs as a container on the existing Lightsail VM (§5). No managed service.
6. **Reversible.** One env flag turns all caching off; rollback is `scripts/deploy-lightsail.sh --rollback`.

## 3. Design: namespaces + generation counters

Redis holds, per **namespace**, a generation number, and every cached entry carries that number in its key.

```
gen:{ns}                        integer, NO TTL  (never evicted — see §5 policy)
c:{ns}:{gen}:{sha1(params)}     JSON value, TTL = backstop (30–60 s catalogue, 5–10 s slots)
```

**Read path** (one Redis round trip, via a small Lua script): fetch `gen:{ns}`, build the key, GET it.
Hit → return. Miss → compute from MongoDB, store under the generation that was read *before* the query.

**Why that is race-free:** if an admin edit commits while a reader is mid-query, the reader writes its
(possibly old) result under the *old* generation key, which nobody reads any more. The next request sees
the bumped generation and recomputes. There is no window in which an old value is stored under the new key.

**Write path:** after the database write commits, `INCR gen:{ns}` for each namespace the write affects.
(After commit, not before: bumping early lets a reader re-cache the old data under the new generation.)
Bump even when a multi-step write fails part-way (e.g. city rename `finish`, swallowed errors) — an extra
bump only costs one recompute.

**Single flight:** concurrent misses for the same key share one computation (in-process, same idea as
`report_cache.cached`), so a burst after an edit hits MongoDB once per process, not once per visitor.

**Generation seed:** if `gen:{ns}` is missing (first use or Redis restart) it is created with
`SET NX` to the current epoch milliseconds, so a restarted Redis can never reuse an old generation number
(there is no persistence, so old entries are gone with it anyway).

### Namespaces

| Namespace | Endpoints cached (public view only) | Bumped by writes to |
|---|---|---|
| `cat` | GET /services, /combo-offers, /categories, /service-includes, /vehicle-types | services, combo_offers, categories, service_include_items, vehicle_types (+ city price sheets, city copy/rename) |
| `ctr` | GET /service-centers/cities/public, /service-centers/pincode, coverage-check inputs | service_centers (any field), service_zones, city rename; **also bumps `cat`** (city → price sheet resolution) |
| `set` | GET /features, /booking-policy, pricing_config reads | settings keys: booking_policy, pricing_config, platform_features, shop_switch, plan_builder, homepage config |
| `hol` | GET /public/holidays | holidays create/update/end |
| `slot:{center}` | GET /service-centers/{id}/slots?date= | see §6 |

## 4. The "admin changes a price while a customer is booking" scenario

Two independent layers, so neither depends on the cache being perfect:

1. **Server re-prices from the database on every create and compares to the total the customer saw.**
   This already exists: `expected_total` → `create_quick_booking` runs `quote_visit` fresh and
   `_ensure_expected_total` raises **409 `PRICE_CHANGED`** (new total in `details`) if the price went up
   (`booking_service.py` ~2388–2397, 3504, 3525; also reschedule/edit and plan builder). Nothing is created,
   no seat is taken, and the frontend already handles it (QuickBookFlow, EditBookingSheet, PlanWashSheet,
   BuildYourPlan). A lower price is accepted (customer benefits).
2. **New, optional: `catalogue_version`.** `/quote` and the catalogue GETs return the current `cat`
   generation. The booking request may echo it. The server never *blocks* on a version mismatch alone
   (an unrelated service edit must not bounce customers) — it only uses it to skip a stale quote early;
   the total comparison in (1) stays the authority.

**Hard rules that keep this safe**
- Cache only at the **route/controller layer**. Never under `ServiceRepository.find_by_id`,
  `ComboOfferRepository.find_by_id`, `VehicleTypeRepository.find_by_id` or inside `quote_visit` /
  `create_*` — create-time pricing must read live data.
- `POST /bookings/quote` is per-user (passes, wallet, first-time price, coupon usage): its **result is never
  cached**. Catalogue *inputs* of the quote may be cached in a later phase (P3) only behind the same
  generation, and create never uses them.
- Errors are never cached (e.g. a 400 for an unserved address).
- Slot hold/create re-check availability atomically in the database (`_reserve_slot_capacity`); a stale
  "Available" can therefore only produce a polite "slot just taken", never a double booking.

**Freshness budget** (worst case a visitor sees an old price): Redis TTL backstop + browser cache. Today
public catalogue responses carry `Cache-Control: public, max-age=30, stale-while-revalidate=120`
(`main.py:146`), which stacks. Plan: price-bearing endpoints (`/services`, `/combo-offers`) →
`max-age=10, stale-while-revalidate=20`; the rest unchanged. Combined with the 409 safety net this is fine.

## 5. Redis on the Lightsail VM (no extra cost)

- New compose service `redis` (image `redis:7-alpine`, ~58 MB), on the internal network only (no published
  port, Lightsail firewall unchanged), `requirepass` from `/opt/blussit/.env`.
- Flags: `--maxmemory 128mb --maxmemory-policy volatile-lru --save "" --appendonly no`.
  `volatile-lru` evicts only keys that have a TTL, so the `gen:*` counters (no TTL) are never evicted.
  No persistence on purpose: this is a cache, and a restart simply starts cold.
- Memory: VM has ~680 MB free + 2 GB swap; Redis is capped at 128 MB (expected use < 20 MB).
- Client: `redis.asyncio` (new dependency `redis`), `socket_timeout=0.05`, `socket_connect_timeout=0.05`,
  small pool. **Circuit breaker:** 3 failures → bypass Redis for 10 s, then probe. While open, requests read MongoDB.
- Settings: `REDIS_URL` (empty = caching off), `CACHE_ENABLED` kill switch, `CACHE_TTL_*` overrides.
- The GCP (old) stack cannot reach this Redis and will run with caching off until cutover; it keeps its
  existing behaviour. Both stacks share MongoDB, so for the test period a write made through GCP does not
  bump Lightsail's generations — the TTL backstop (30–60 s) bounds that. After cutover there is one stack.
- **Existing per-process caches** (holidays 30 s, booking policy 10 s, shop/society switches 15 s, plan builder
  settings, vehicle type names) are local-only and already stale across processes. They are migrated onto the
  same generation scheme in P1 (or reduced to ≤2 s), otherwise they would undermine Redis invalidation.

## 6. Slots (`/service-centers/{id}/slots?date=`)

`BookingService.available_slots` (`booking_service.py:4504`) is the single entry point, but it is **not
read-only** (it runs `_sweep_holds`, deleting expired holds) and it depends on the clock (booking cutoff).
Therefore:

- Cache the response per `(center, date)` with a **short TTL of 5–10 s** — the clock-dependent cutoff and
  hold expiry are bounded by it — plus explicit generation bumps (`slot:{center}`) on events that change
  seats: create, cancel (single/group), reschedule/edit, restore/soft-delete, confirm-awaiting-payment,
  `set_slot_capacity`, capacity-policy changes (`_resync_from`), slot-length/hours change
  (`SlotChangeService`, whole center), `reconcile_slot_counters` repair, and center edits that alter slot shape.
  Most of these already call `_broadcast_slots_changed(center, date)` (`booking_service.py:11008`) — the bump
  rides on it, plus explicit calls where the survey found it is not called (`_resync_from`, reconcile repair,
  `ServiceCenterService.update`, `SlotChangeService` days with only deletions).
- **Holds do not bump** (hold traffic is high); the TTL covers them. The worker's own hold sweep
  (`main.py:~703`) runs in another process and is covered by the TTL only.
- The sweep skipped on a cache hit is acceptable: the worker sweeps every pass.
- Asymmetry to respect: stale "Available" is harmless (create re-checks atomically); stale "Full" costs a
  sale. So **release events (cancel, hold expiry, reschedule-out) matter most** — they must bump, and the TTL
  stays at 5 s for the `low`/`full` days.

## 7. Write-site coverage (from the code survey; verify each while implementing)

A base-repository hook alone is **not enough**: many writes use raw `db.<coll>.update_one` /
`collection.update_one` / `bulk_write`. Layered approach:

1. **Explicit `invalidate(ns…)` calls** in each writer below (they are few and named).
2. **Safety net:** `BaseRepository` after-write hook for `create/update_by_id/update_if/soft_delete/restore/
   hard_delete/get_or_init/increment_if/push_to_array`, filtered by collection name.
3. **Structural test** (like the existing test that walks boot tasks): scans `app/` for writes to the cached
   collections and fails if a call site is not in an allow-list that names its invalidation. A new raw write
   to `services`/`settings`/… can then never be added silently.

Writers that need an explicit call (raw / bypass the repo layer):
`catalog_service._set_city_sheet` (:133), `ServiceRepository.set_order` (bulk), `city_pricing.copy_city` (:432),
all of `CityRenameService` (:131,156,178,193,198,214,215; invalidate after `finish`, also on failure),
`service_center_service` (:221,226,330,344), `center_manager_service:90`, `franchise_service:901` (boot),
`vehicle_type_service.delete` (:84), `vehicle_type_names` backfill (:169,179; worker boot),
`zone_service` (:88,107,119), raw `settings` writes (`money_backfill_service:63`, `whatsapp_service:870`,
`city_rename_service:178,215`, `booking_policy_service:290`, `seed.py:353`),
`capacity_policy_service._resync_from` (:103,109), `slot_change_service` (:405–485),
`booking_admin_edit_service` (:871,874), `holiday_service` (:608,634,664 — already call
`invalidate_holiday_cache()`), plus `seed.py` and the maintenance scripts (run manually; they call
`bump_all()` at the end).
Worker-process writes (boot backfills) bump the same Redis, so the API sees them.

## 8. Role- and city-dependent responses

- `/services`, `/vehicle-types`, `/categories`, `/combo-offers`, `/service-includes` differ for catalogue
  editors (inactive rows, `captain_fee`). **Cache the anonymous/customer view only; editors bypass.**
- Key = `(active_only, city, category_id, vehicle_type, page, page_size, search)` hashed. `city` resolves to a
  price sheet through `service_centers`, so every `service_centers` write also bumps `cat` (table in §3).
- Include tiles: `/service-includes` and the include ids inside `/services` live in the same namespace
  (`cat`); a stored `services.description` can still disagree with a renamed tile until the service is next
  saved — pre-existing, not changed by caching.

## 9. Observability and operations

- Response header `X-Cache: HIT | MISS | BYPASS` on cached routes (no sensitive data) — used by tests and
  load runs.
- Counters `stats:{ns}:hit|miss|bypass|error` (Redis `INCR`), admin-only `GET /admin/cache/stats`.
- Admin action **Clear Cache** (bumps every namespace) for emergencies, and `CACHE_ENABLED=false` + redeploy
  as the hard off switch.
- Log a WARNING when the breaker opens; alert via the existing uptime monitor (health stays green: fail open).

## 10. Test plan

Unit/integration (local docker Mongo + a throwaway Redis, never the production database):
1. Generation race: reader starts, writer commits + bumps, reader finishes → next read recomputes (no stale).
2. Price edit → `/services` shows the new price on the very next request (every namespace listed in §3).
3. Create booking with an old `expected_total` after a price rise → 409 `PRICE_CHANGED`; cache irrelevant.
4. Redis down / slow / flushed mid-request → correct responses, no 500s; breaker opens and recovers.
5. Editor vs public view never share an entry; error responses never cached.
6. Slot: book / cancel / reschedule / capacity edit → next `/slots` reflects it; hold-only changes within TTL.
7. Structural write-coverage test (§7.3).
8. Re-run the load test used on 2026-12-23: slots ≥ 400 req/s, services/vehicle-types/cities ≥ 500 req/s,
   p99 under 50 ms, and DB ops per `/book` visit ≤ ~10 (measured with `serverStatus.opcounters`).

## 11. Rollout

| Phase | Scope | Exit criteria |
|---|---|---|
| P0 | Redis container + `REDIS_URL` plumbing + client/breaker + stats; no endpoint uses it | Healthy, memory < 30 MB, breaker tested |
| P1 | Catalogue namespaces (`cat`, `ctr`, `set`, `hol`) + migrate existing per-process caches + write-site hooks + structural test | Tests green; ops/visit down; admin edits visible immediately on the test site |
| P2 | Slots (`slot:{center}`), 5–10 s TTL | Slot tests green; no double booking in a concurrency test |
| P3 (optional) | Catalogue inputs of `/quote` (services, combos, vehicle types, centers, zones, pricing_config) behind generation; result never cached | Quote p50 improves; price-change tests green |
| P4 (optional, separate decision) | Shared rate limiter / WebSocket fan-out on Redis | Only if running more than one API process/server |

Each phase deploys to the Lightsail test stack first (`api-new`), is verified on `test.blussit.com`, and is
rolled back by `--rollback` or `CACHE_ENABLED=false`.

## 12. Decisions needed from the founder

1. **Atlas tier** (Flex now, M10 later) — independent but should be done before cutover.
2. **Slot staleness:** accept 5–10 s of stale availability (recommended) vs. no slot caching.
3. **Browser cache for prices:** shorten `/services` and `/combo-offers` to `max-age=10` (recommended).
4. Redis on the VM (recommended, $0) vs. none (use only per-process caches + the same generation design via a
   Mongo-polled counter — works, but each process keeps its own copy and invalidation lags ~1 s).
