# Money — One Source Of Truth (audit + design)

Written 2026-12-20. Read-only audit of the code in the working tree (backend `app/`, frontend `src/`); **nothing here was run
against production data** and no application code was changed. Parts M (discounts never credit the wallet) and N
(Finance vs Analytics) were editing `money_service.py`, `booking_adjust_service.py`, `revenue_ledger.py` and the finance
screens while this was written, so line numbers are "as read" and will drift; function names are the stable reference.

---

## 0. Founder Summary

1. **The problem is structural, not a few bad records.** One booking document stores about 100 money keys; about 35 of them
   are *derived* numbers (amount paid, cash/online split, amount due, cash the captain holds, platform earning …) that
   26 backend files update by hand, each in its own combination. Every new feature (tips, captain discount, refund due)
   adds another combination, so something is always one field short. The two recent incidents are the same bug:
   a discount recorded *after* the money was recorded lowered the bill but not the "received" figures
   (₹1,809 vs ₹1,800 captain cash; Finance ₹5,025 vs Analytics ₹4,949, gap = ₹76 of after-payment discounts).
2. **Screens disagree because they measure different things on different dates.** Analytics = bills of washes completed that
   day; Finance = cash+online on bookings *scheduled* that day; Collections = scheduled day; Payroll = completion month;
   Discounts report = day the discount was entered. No screen is "wrong"; nothing ties them together.
3. **Target: one append-only money record per booking, one writer, one reader.** Every money action (charge, discount,
   payment, tip, handover, refund) is written once as an *event* by a single function. Every total, due amount, captain
   cash, platform earning and report is **computed from those events by one reader module**. Screens never compute money
   themselves and nobody writes a derived field by hand.
4. **Tables: one new idea, zero net new tables.** The event record is the existing `booking_adjustments` collection
   (already append-only, per-booking sequence, unique idempotency key) grown into `booking_money_events`. Wallets (customer,
   captain), payroll, Razorpay orders and finance entries stay. About 20 stored booking fields, 3 embedded arrays and up to
   4 side collections (`customer_charges`, `customer_paybacks`, `captain_cash_receipts` allocations, `booking_adjustments`
   itself) fold into the event record over time (§3.5).
5. **Stages (never silently changes a number):**
   **0** safety net — invariants + a randomised "every screen must agree" test + a read-only Money Health report (no behaviour change);
   **1** one writer for all derived fields (still the same tables → same numbers);
   **2** event dual-write; **3** admin-run backfill + parity report (exposes already-corrupt old bookings for you to approve);
   **4** switch screens to the reader one at a time with shadow comparison; **5** retire old fields/arrays.
6. **Do first: Stage 0, then Stage 1** (after Parts M and N land). They are the cheap 80 %: they fix the drift class and produce the
   exact worklist; they can ship in one or two releases. Stages 2–5 are ~6–8 more weeks and touch live money — do them one
   release at a time, each behind a flag.
7. **Honest risks:** live money; payroll months already paid/invoiced must never change (corrections go in as *new, dated*
   entries); Razorpay-settled orders must keep their idempotency keys exactly; ~2 years of legacy inference rules
   (`wallet_settled_as`, missing `paid_cash`) must be reproduced exactly by the backfill; the migration is large (26 backend
   files, 35 frontend files read booking money).
8. **Founder decisions needed (5, §4.7):** approve the staged plan; confirm the two official names/definitions (**Earned** vs
   **Received**) and that tips count as revenue; allow "Legacy Correction" events for old corrupt bookings after you review
   the parity list; confirm closed payroll months are frozen; say whether plans / society / shop join the same record later.

---

## 1. Inventory (what exists today)

PRIMARY = a thing that happened (a charge, a discount, a payment received by whom/how, a refund, a hand-over).
DERIVED = a number computed from primary facts but **stored**, therefore able to drift.

### 1.1 The booking document (`bookings`) — about 100 money keys

| Group | Keys | Kind | Written by (function, file:line as read) | Read by |
|---|---|---|---|---|
| **Price build** | `subtotal`, `discount_amount` (list-vs-charged), `tax_amount`, `travel_charge` (+`_km`, `_source`, `travel_free_km`, `travel_per_km_rate`), `extra_charge` (+note), `coupon_code`, `added_services_total`, `cancellation_charge`, `cancellation_charge_ids`, `wallet_due_carried`, `wallet_due_cleared(+_at)` | PRIMARY (priced charges) | `BookingService.create_booking` (booking_service.py:956, money state 1205, doc 1329); `MoneyService.apply_wallet_at_create` (money_service.py:96); admin edit `_apply`/`_money` (booking_admin_edit_service.py:839, 1005–1124); customer edit / add-ons (booking_service `_edit_*`); `_redue_after_delete` (:9836) | everything below |
| **Total** | `total_amount` | DERIVED (price build − discounts + tip + carried debt) | create (:1329), `_apply_logged_discount` (:2776), `_record_tip` (:9228, `$inc` delta), `set_discount` (booking_adjust_service.py:215→282), `captain_discount` (:532→596), admin edit (:1060), `_redue_after_delete` (:9836), `on_price_change` callers | **27 backend files**, 35 frontend files; KPI, manager dashboard, CRM, bot, notifications |
| **Discounts** | `manager_discount` (+`_by`, `_at`, `_reason`, `_by_name`), `captain_discount` (+`_by`, `_at`), coupon/plan discount inside `discount_amount` | PRIMARY facts stored as running totals (history only in `booking_adjustments`) | `BookingAdjustService.set_discount` (:215), `captain_discount` (:532), admin edit (:1005–1051), `_apply_logged_discount` (:2776) | Discounts Given report (`discount_report_service._booking_rows`:108–140), KPI (`$manager_discount`), payment_service collections (`manager_discount_amount`), commission base |
| **Tip** | `tip_amount`, `tip_method`, `tip_received`, `tip_captain_share`, `tip_share_captain_id`, `tip_shared_by`, `tip_share_rev`, `tip_updated_by/at` | PRIMARY (tip, who shared) | `_record_tip` (:9228–9317), `set_tip` (:9401), admin edit (:1056–1082) | KPI `tips`, collections `tips_cash/online`, payroll "Tip" row, captain earnings |
| **Money received** | `payments[]`, `payment_keys[]`, `payment_adjustments[]`, `cash_collected_by/at` | PRIMARY (events embedded as arrays) | `MoneyService._write_payment` (money_service.py:247); admin edit rows (:1076–1100) | admin drawer only; idempotency |
| | `amount_paid`, `paid_cash`, `paid_online` | **DERIVED** (Σ payments ± corrections ± tip buckets) | money_service (`apply_payment` 169, `_write_payment` 247, `on_price_change` 441, `backfill_booking_money` 823), booking_service create/log-done (:1404–1433), `_apply_logged_discount` (:2808–2810), `_record_tip` (:9248–9317), admin edit (:1076–1121), `captain_cash_reconcile_service` (:83–94), script `reconcile_captain_due.py:63` | Finance (`PaymentService._CASH/_ONLINE`, payment_service.py:2676–2681), Collections, `revenue_ledger.py`, booking views |
| | `wallet_applied` | PRIMARY link to `customer_wallet_ledger` | `apply_wallet_at_create`, `on_price_change`, cancel | booking views, `amount_due` |
| | `amount_due`, `payment_status` | **DERIVED** | `_write_payment`, `on_price_change`, create, log-done (:1404), `_apply_logged_discount` (:2808); read through `bm.amount_due()` | captain collect screen, customer pay, WhatsApp, notifications (:886) |
| | `payment_method` | label | create / `_write_payment` | collections legacy fallbacks |
| **Captain cash** | `captain_cash_collected` | **DERIVED** (cash taken at the door) | `_write_payment` (money_service.py:259–269), `on_price_change` (:547–561), `settle_captain_wallet` (:678), `_record_tip` (:9293–9298), admin edit (:888, 1085, 1121), `captain_cash_reconcile_service` (:86–94) | payroll cash position (`payroll_cash.booking_cash`), manager "Take Cash", captain wallet target |
| | `captain_cash_returned` | **DERIVED** from `captain_cash_receipts.allocations` | `payroll_cash.return_cash_in` (:198, write ≈:214), `undo_receipt_in` (:277), `captain_cash_reconcile_service` | payroll cash position |
| | `captain_wallet_posted`, `captain_wallet_rev`, `captain_wallet_captain_id` | **DERIVED** bookkeeping of what was posted to `wallet_transactions` | `MoneyService.settle_captain_wallet` (:652), `_write_payment`, `on_price_change`, admin edit (:887) | `settle_captain_wallet` only |
| **Earnings split** | `captain_earning`, `platform_earning`, `captain_travel_pay`, `captain_service_pay`, `late_penalty_pct`, `wallet_settled`, `wallet_settled_as` (legacy) | **DERIVED** at completion, then hand-adjusted by tips/discounts/edits | completion (`_complete_for_captain_money` :7116), `_record_tip` (`$inc` both), discounts, admin edit (:1062–1066), `apply_wallet_at_create` (carried debt) | KPI, captain earnings screen, payroll |
| **Payroll / franchise** | `commission_*` (13 keys), `captain_pay_mode(+_for)`, `franchise_*` (6 keys) | **DERIVED** from the above (`bm.commission_base_paise`) | `payroll_hooks.after_booking_money_change` (payroll_hooks.py:26) called from **12 sites** | payroll invoices, franchise statement |
| **Refund / paid back** | `refund_due_amount/_at/_note`, `refunded_amount`, `refunded_to`, `cancel_money_settled`, `delete_money_settled`, `manager_paybacks[]`, `paid_back_total` | mixed (events + derived) | `on_price_change` (:554), `resolve_refund_due` (booking_adjust_service.py:697), `on_booking_cancelled` (:347), `CustomerWalletService.payback` | Discounts report refund line, drawer |
| **Counters** | `money_rev`, `admin_edit_rev`, `version` | concurrency guards | money_service, booking_adjust `booking_version` (:107) | optimistic locks |

Counts (grep, backend `app/`): `total_amount` 27 files/170 lines; `amount_paid` 16/89; `payment_status` 17/86; `amount_due` 10/85;
`paid_cash` 6/37; `paid_online` 6/35; `captain_cash_collected` 6/21; `captain_earning` 10/45; `platform_earning` 8/40;
`tip_amount` 10/49. **26 backend files** touch the derived money fields; **70 write-style lines** set `amount_paid`, `paid_cash`,
`paid_online`, `captain_cash_collected`, `captain_cash_returned` or `captain_wallet_posted` outside one place.
Frontend: `total_amount` is read in 35 files, `amount_due` 11, `amount_paid` 12, `tip_amount` 10, `manager_discount` 8.

### 1.2 Money collections (25 hold money facts)

| Collection | Holds | Kind | Writers (file) | Readers |
|---|---|---|---|---|
| `bookings` | see 1.1 | mixed | 26 files | all |
| `booking_adjustments` | discount / admin-edit audit rows: `seq`, unique `key`, actor, before/after `money_snapshot` | PRIMARY (append-only) | `BookingAdjustService` (booking_adjust_service.py:165, 330), `booking_admin_edit_service` (:109); indexes database.py:210–211, 679–682 | booking "Money History" drawer, report script |
| `payment_orders` | one Razorpay attempt (order/link/subscription), status, purpose, ids | PRIMARY (external facts) | `PaymentService` (34 sites) | webhook, sweep, KPI plan revenue (`purpose`+`status`) |
| `payment_order_claims`, `razorpay_webhook_events`, `razorpay_refunds` | claims / dedupe / refund records | technical | PaymentService | PaymentService |
| `customer_wallets` | balance (+`carried_due`) | **DERIVED** from ledger (atomic in one txn) | `CustomerWalletService.post` | wallet screens, `apply_wallet_at_create` |
| `customer_wallet_ledger` | signed movements, unique `key` | PRIMARY | `CustomerWalletService.post` (:210) via MoneyService | customer/staff wallet views |
| `customer_charges` | late-cancellation charge record (tier, reductions) | PRIMARY | `CustomerChargeService` (:136) | cancel flow, waivers |
| `customer_paybacks` | manager paid money back (unique key) | PRIMARY | `CustomerWalletService.payback` (:374) | Collections "paid back", Finance `net_collected` |
| `captain_wallets` | balance | **DERIVED** from `wallet_transactions` | `WalletService._atomic_balance_change` (wallet_service.py:87) | captain wallet, assignment gating |
| `wallet_transactions` | captain wallet deltas (unique `key`) | PRIMARY | `settle_captain_wallet`, `receive_cash`, withdrawals, admin adjust | captain wallet |
| `withdrawal_requests` | payout requests | PRIMARY | `WalletService` (:172–248) | admin |
| `captain_cash_receipts` | cash handed to manager (`allocations` per booking) | PRIMARY | `payroll_cash.return_cash_in` (:198), `undo_receipt_in` (:277) | payroll cash position |
| `payroll_ledger` | salary accrual, commission, allowance, bonus, mark/unmark, offsets (paise) | PRIMARY (payroll domain) | `payroll_*` (payroll_base.py ledger writer) | payroll screens, invoices |
| `payroll_invoices`, `payroll_settlements` | issued invoices / manual "mark paid" | PRIMARY (documents) | `payroll_invoices.py`, `payroll_cash.py` | payroll |
| `franchise_ledger` | partner share postings | PRIMARY | `FranchiseService.sync_share` | partner statement |
| `finance_entries` | non-booking credits/debits (paise, IST `entry_date`) | PRIMARY | `FinanceService` (finance_service.py:183–309) | Finance page |
| `user_subscriptions`, `custom_plans`, `society_payments`, `society_enrollments` | plan/society sale amounts (`amount_paid`, `total_amount`, `discount_amount`, tier/extra discounts) | PRIMARY (sale facts, own fields) | `SubscriptionService` (:1191, 2473–2658), `CustomPlanService` (:1189), `SocietyService` (:1724…), `PaymentService._plan_money_fields` (:965) | KPI plan revenue, Finance `plan_sales`, Discounts report |
| `coupons`, `coupon_codes`, `coupon_usages`, `coupon_user_usage` (counter), `coupon_bundles` | offers + use counters | admin data + counters | `CouponService` | pricing |
| `shop_orders` (+ `shop_coupons`, `shop_collections`) | shop payments embedded (`payment.razorpay_order_id`) | PRIMARY (own domain) | `ShopOrderService` | shop admin |

### 1.3 Readers — who turns the stored fields into a figure

| Reader | Basis / date field / fields used | Where |
|---|---|---|
| Analytics "Today's Revenue" | **Earned**: Σ `total_amount` of bookings completed in the window, by `completed_at` | `KpiService._window_totals` (kpi_service.py:237–266) |
| Admin KPI drill-down "Completed Washes" | same population | kpi_service / `RevenueDrillModal` |
| Manager dashboard revenue | Σ `total_amount`, completed by `closed_at` (fallback `created_at`) | manager_dashboard_service.py:95–110 |
| Finance "Bookings Earning" | **Received**: `paid_cash + paid_online` of non-cancelled bookings **scheduled** in the window, minus manager paybacks (`net_collected`) | finance_service `_bookings_earning`:340 → `PaymentService.admin_collections` (payment_service.py:2850) |
| Collections (admin / center) | per captain: cash, online, uncollected (`_DUE` Mongo expression :2681), billed — **scheduled** day window | `center_collections` (:2764) |
| Part N reconcile | Earned vs Received with named difference lines | `revenue_ledger.py` (in progress) |
| Captain "Collect ₹X" screen | `bm.amount_due` of the visit | `PaymentService.captain_check_payment` (:2593, reply ≈:2640) and `captain_collect_cash` (:2493) |
| Manager "Take Cash ₹X" | `captain_cash_collected − captain_cash_returned` per booking | `payroll_cash.cash_position` (:173) |
| Discounts Given | `manager_discount`/`captain_discount` by the day the discount was entered (`*_at`), plans by `activated_at` | discount_report_service.py:108–175 |
| Payroll commission | `commission_base_paise` (total − tip − carried − travel − cancel charge − tax, plan add-back), completion month | booking_money.py:210, payroll_commission |
| Customer booking view / thank-you / app | `bm.money_view(booking)` | booking_service `_enrich_bookings` (:5072) |
| WhatsApp totals | `total_amount` (confirmation, link amount) | booking_service `_wa_details` (:10982), bot (:1915, 3264, 3463, 3540) |
| CRM lifetime spend / staff directory | Σ `total_amount` of completed | crm_service.py:159, staff_directory_service.py:132 |
| Invoices / PDFs | **none for bookings** (only shop invoices and payroll invoices exist) | shop_invoice_service, payroll_invoice_core |

The same "amount due" formula exists three times: Python (`bm.amount_due`, booking_money.py:87), a Mongo expression (`PaymentService._DUE`, payment_service.py:2681) and, partly, in `revenue_ledger.py`.

---

## 2. Drift map

### 2.1 Stored values that must be equal and are kept equal by hand

| # | Invariant (should always hold) | Writers that set one side | Where it already broke / can break |
|---|---|---|---|
| I1 | `amount_paid == paid_cash + paid_online` (+ wallet-credit exceptions) | money_service (3 fns), booking_service (4 sites), admin edit, reconcile service, script | after-payment discount lowered the bill but not these → **Finance ₹5,025 vs ₹4,949** |
| I2 | `amount_due == max(0, total − wallet_applied − amount_paid)`; `payment_status` follows | `_write_payment`, `on_price_change`, create, `_apply_logged_discount` (writes `amount_due` directly, :2808) | any writer that forgets one of the two |
| I3 | `captain_cash_collected ≤ paid_cash`; `captain_cash_returned ≤ captain_cash_collected` | `_write_payment`, `on_price_change`, `_record_tip`, admin edit, reconcile, payroll_cash | **Take Cash ₹1,809 vs ₹1,800** (nobody lowered it when the ₹9 discount landed) |
| I4 | `total_amount == captain_earning + platform_earning` | completion, `_record_tip` (`$inc` both), discounts, admin edit, carried debt | every price change must `$inc` both by hand |
| I5 | `captain_wallet_posted == Σ wallet_transactions for the booking`; captain wallet balance == Σ posted − receipts | `settle_captain_wallet` (7 call sites) + `receive_cash` | a writer that changes cash/earning but skips the settle call |
| I6 | commission/franchise fields follow `total_amount`, tips, discounts | `payroll_hooks.after_booking_money_change` called from 12 sites | a path that forgets the hook leaves payroll stale |
| I7 | tip counted once in `total_amount`, in the right `paid_*` bucket, in `platform_earning`/`captain_earning` split, in payroll "Tip" row | `_record_tip`, admin edit, `set_tip`, `_apply_tip_share` | 6+ fields per tip edit |
| I8 | `manager_discount` + `captain_discount` + coupon/plan == `discount_amount` shown; Discounts report == booking history | adjust service, admin edit, create | report counts `manager_discount` and `captain_discount` separately (`_CAPTAIN_PART`) |
| I9 | `refund_due_amount` ↔ `payment_status == refund_due` ↔ `customer_paybacks` | `on_price_change`, `resolve_refund_due`, cancel | two meanings of "refund due" |
| I10 | wallet balance == Σ ledger; captain wallet balance == Σ `wallet_transactions` | one atomic helper each | OK today (single helper, unique key) — the model to copy |
| I11 | coupon `used` counter == `coupon_usages` rows | `CouponUserCounterRepository` | counter has its own recount path (coupon_repository.py:106) |
| I12 | plan sale `amount_paid`/discount fields == `payment_orders` (purpose subscription/custom_plan) == Finance `plan_sales` | subscription/custom-plan/society services | separate field names per plan type |

Post-write obligations a writer must remember (each is a place drift enters): `settle_captain_wallet` (7 sites), `after_booking_money_change` (12), `_broadcast_booking_changed` (45), `void_open_links` (price change), `confirm_awaiting_payment_booking`.

### 2.2 Screens that compute "the same" number differently

| Question | Screen | Answer comes from | Window |
|---|---|---|---|
| "Revenue today" | Analytics | Σ `total_amount` (completed, **net of discount, tips included, wallet-paid portion included**) | completion day (aware UTC bounds from IST day) |
| | Manager dashboard | Σ `total_amount` (completed) | `closed_at`/`created_at` |
| "Money in" | Finance Bookings Earning | `paid_cash+paid_online` − paybacks | **scheduled** day (naive IST) |
| | Collections | same fields, per captain, plus billed/uncollected | scheduled day |
| "Cash with captain" | Payroll cash / manager Take Cash | `captain_cash_collected − captain_cash_returned` | all time |
| | Collections "uncollected" | `_DUE` of completed bookings | scheduled day |
| "Discounts given" | Discounts report | `manager_discount`/`captain_discount` (+plans) | discount entry day |
| | Finance / Analytics | already net (no discount line) | — |
| "Captain earned" | Captain earnings page / payroll | `captain_earning` / commission ledger | completion / month |
| "Customer total" | App, WhatsApp, bot | `total_amount`, `bm.money_view` | n/a |

Three different calendars (scheduled-day naive IST, completion instant, entry instant), two different bases (billed vs received),
and no shared helper — so they agree only on days where every wash was completed on its scheduled day, paid in full, with
no after-the-fact change.

---

## 3. Target design

### 3.1 Principle

> A booking's money is **only** a list of dated, signed, actor-stamped **events**. Everything else — total, discounts, received,
> due, captain cash held, earnings, platform share, reports — is **computed from events by one module**. Only one function
> writes events and any stored cache; no other code touches a money field.

### 3.2 The record: `booking_money_events` (the existing `booking_adjustments`, grown up)

`booking_adjustments` already has the right shape (append-only, `booking_id`+`seq` unique, unique `key`, actor, center,
`created_at`). Extend it instead of adding a table:

```
{ _id, booking_id, visit_id (booking_group_id), seq,           # unique (booking_id, seq)
  key,                                                         # unique idempotency key — reuse today's keys verbatim
  corr,                                                        # id shared by every event one intent produced
  kind,                                                        # see below
  amount_paise: int  (signed),                                 # ints — payroll/finance already use paise
  ts (aware UTC), ist_day "YYYY-MM-DD",                        # IST day stored once: no per-screen timezone maths
  actor {id, role, name}, center_id, customer_id, captain_id,
  detail { method?, collected_by?, source?, applies_to?, reason?, link{wallet_ledger_key?, wallet_tx_key?,
           payment_order_id?, receipt_id?}, ... },
  reverses: event_id | null }                                  # corrections are new events, history is never edited
```

Kinds (small and closed):

| kind | meaning | sign | notes |
|---|---|---|---|
| `charge` | service / add_on / travel / extra / fee / carried_debt (`detail.source`) | + | plan-covered lines are `charge` 0 with `detail.plan_value` |
| `discount` | coupon / plan_tier / plan_extra / manager / captain / admin_edit | − | `detail.applies_to ∈ {due, received}` — **never wallet** (Part M rule enforced in the writer) |
| `tip` | customer tip, `detail.method`, `detail.captain_share` | + | revenue, as today |
| `payment` | money received: `detail.method ∈ {cash, online}`, `collected_by ∈ {gateway, captain, manager, admin}`, `payment_order_id` | + | one event per car for a group payment |
| `payment_correction` | admin fix / "customer gave less at the door" | ± | always carries the same `corr` as the discount or adjustment that caused it |
| `wallet_spend` | customer credit applied to the booking | + | `link.wallet_ledger_key` |
| `refund` | `detail.to ∈ {wallet, source_manual}` | − | never produced by a discount |
| `handover` | captain → manager cash | − captain-held | `link.receipt_id` |
| `earning_set` | captain's earning for the job (absolute, from the pricing split / penalty / tip share) | n/a | platform earning is *derived* = billed − captain earning |
| `completed` / `cancelled` | status markers (amount 0) | 0 | revenue is recognised at `completed.ist_day` |
| `reversal` | undo of any event | opposite | trail kept |

### 3.3 The one reader: `money_ledger.py`

Pure reducer + queries. **Everything** below is computed here; screens and services import it and nothing else:

- `balance(booking)` → `{gross, discounts{by source}, tips, total (= gross − discounts + tips), wallet_applied, received{cash, online}, received_total, due, status, captain_held, manager_held, captain_earning, platform_earning (= total − captain_earning), refund_due, paid_back}` — all in rupees for the API, ints (paise) inside.
- `period(center_ids, from_day, to_day, basis)` with `basis ∈ {earned, received}`:
  **earned** = Σ `total` of bookings whose `completed` marker has `ist_day` in range; **received** = Σ payment-family events by `ist_day` − refunds − paybacks. Same IST day, same center scope, same cancelled/deleted rules for every caller.
- `reconcile(period)` → earned → received with the named lines (tips, travel/other, after-payment discounts, paid-ahead, wallet, not collected) — computed *from event kinds*, so the "difference" always explains itself and can never be an unexplained remainder. Part N's `RevenueLedger.reconcile` becomes this function.
- `captain_position(captain_id)`, `discounts_given(window, center, staff)`, `payroll_base(booking)` (commission base from `charge` components, so no subtracting stored fields), `customer_view`, `staff_view`, `captain_view` (hidden-field rules stay in the serializers).

Cache: `bookings.money` — **one embedded sub-document** (`rev`, `total`, `due`, `status`, `received_cash/online`, `captain_held`, `captain_earning`, `platform_earning`, `refund_due`, `completed_ist_day`, `last_seq`), written only by the writer in the same transaction as the event. It exists purely so lists and aggregations stay fast and indexable
(`(service_center_id, money.completed_ist_day)`). The ~35 loose derived keys disappear from write paths (kept read-only/dual-written during the migration, §4).

### 3.4 The one writer: intent API

Only these functions write events (and the `money` cache, wallet postings, payroll hook, broadcast — as *consequences inside the same call*):
`create_charges`, `reprice` (edit / add-on / remove service), `apply_discount(amount, source, actor)`, `record_payment`, `correct_payment`, `record_tip`, `share_tip`, `hand_over_cash`, `cancel` (fee + refund-to-wallet rules), `refund_manual`, `reverse(event)`.
Rules live **once** inside these functions (today they are scattered): a discount never touches the customer wallet; a discount made after the customer gave less at the door emits `discount` **and** `payment_correction` with one `corr`, so received and captain-held drop by construction (this is exactly the ₹9 / ₹76 case); a removed paid service refunds to the wallet; a discount on an online-paid surplus sets `refund_due`.
Today's `MoneyService.settle_after_discount` / `on_price_change` are the first draft of this API and are reused, not discarded.

Concurrency & idempotency: guarded by `money.rev` (optimistic, like `money_rev` today) + the unique `key`; event insert + cache update + wallet posting in one Mongo transaction (already how `in_transaction` is used). A multi-car visit writes events for each car under one `corr`.

### 3.5 What stays, what is retired

| Today | Target |
|---|---|
| `bookings` loose derived fields (`amount_paid`, `paid_cash`, `paid_online`, `amount_due`, `payment_status` money part, `captain_cash_collected`, `captain_cash_returned`, `captain_wallet_posted/rev/captain_id`, `platform_earning`, `refund_due_*`, `money_rev`, `paid_back_total`, `tip_received`, `wallet_settled(+_as)`) | **retired** → `money` cache + events (≈20 keys) |
| arrays `payments[]`, `payment_keys[]`, `payment_adjustments[]`, `manager_paybacks[]` | **retired** → events |
| `booking_adjustments` | **becomes** `booking_money_events` (no new table) |
| `customer_charges` (record), `customer_paybacks` | fold into `charge(fee)` / `refund` events (their unique keys kept) — later stage, optional |
| `captain_cash_receipts` | keep as the receipt document; its allocations are `handover` events |
| `customer_wallets` + `customer_wallet_ledger`, `captain_wallets` + `wallet_transactions` | **stay** (cross-booking balances), linked to events by `corr`/keys; `captain_wallet_posted` becomes Σ of linked transactions instead of a stored copy |
| `payroll_ledger`, `payroll_invoices`, `payroll_settlements`, `franchise_ledger` | **stay** (payroll domain); commission/franchise bases come from `money_ledger.payroll_base`, no stored `commission_base_paise` copy needed |
| `payment_orders` + Razorpay technical collections | **stay** (external facts); `payment` events link by `payment_order_id` |
| `finance_entries` | **stay** (non-booking money) |
| plans / society / shop sale fields | unchanged at first; the event model is entity-generic (`entity_type/entity_id` can be added) so plans can adopt it in a later stage |

Net: 25 money-fact collections today → ~16–18 at the end, **0 new**, ~20 booking keys and 4 arrays removed, three duplicate formulas (Python, Mongo expression, reconcile) collapse into one.

Gained: one place for every rule; any rupee explainable by an event trail; Finance/Analytics/Collections/Payroll computed on the same IST day and scope; real cash-basis ("received on the day it was received"); drift becomes impossible to write; invariants testable. Lost/cost: a large migration; reads need the cache or an aggregation; strict discipline (no direct writes; enforced by a test that greps for them).

### 3.6 Cross-cutting rules

- **IST day boundaries:** `ist_day` stored on every event at write time (`now_ist()`); periods match on that string — no naive/aware conversions per screen. "Scheduled-day" views stay available as an explicitly labelled filter.
- **Multi-car visits:** events per car, shared `visit_id`/`corr`; group payment split over the cars in visit order (today's `apply_payment` rule); tip on the first car; one distance charge on the paying car.
- **Plan-covered visits:** `charge` 0 (plan value in `detail`), extras are normal charges; plan sale money lives in its own entity.
- **Prepaid online / society:** `payment(online, gateway)` with `payment_order_id`; society/plan sales keep their own sale records.
- **Tips:** revenue; `tip` event + optional `share_tip` → `earning_set` and a payroll "Tip" row linked by `corr`.
- **Cancellation fees / charge-on-account:** `charge(fee)` + `refund(to wallet)`/`cancelled`; waiver is a `reversal`.
- **Razorpay refunds:** stay manual; `refund(source_manual)` records that an admin did it; `refund_due` is derived.
- **Discounts never touch the customer wallet (Part M):** enforced in `apply_discount` and by a test that scans the code path.
- **RBAC / privacy:** reader takes the caller's scope (manager = own center; supervisor center_scope; captain = own jobs, no platform earning; customer = own totals); `refund_due` and actor names stay staff-only in the serializers (existing hidden-field lists).
- **Audit trail:** every event carries actor id/role/name; no update/delete; a per-booking "Money History" screen reads events (replaces the separate adjustment/payment/payback lists).
- **Performance:** indexes `(booking_id, seq)` unique, `key` unique, `(center_id, ist_day, kind)`, `(captain_id, ist_day)`, `(customer_id, ts)`, plus `(service_center_id, money.completed_ist_day)` on bookings. At today's volume (low thousands of bookings/month, tens of events each) month-end Finance/Analytics are single aggregations; the cache keeps lists O(1).
- **Deploys never overwrite it:** boot tasks never write the ledger; backfill is admin-run only; the collection is added to `ADMIN_OWNED` in `tests/test_deploy_never_overwrites.py`.

---

## 4. Migration plan (no number changes silently)

### 4.1 Order, size, risk, rollback

| Stage | What | Size | Risk | Rollback | Ships in |
|---|---|---|---|---|---|
| **0 Safety net** | (a) `money_invariants.py`: I1–I12 as pure checks over a booking (+ its adjustments/receipts); (b) global invariant test: seeded random scenarios driving the REAL service methods (create, online/cash payment, tip, tip share, manager/captain/admin discount, admin price edit up/down, remove service, cancel, hand-over, refund due) asserting invariants after every step **and that Analytics, Finance, Collections, payroll cash, discounts report, booking view and WhatsApp total agree** (it will fail today — that is the worklist); (c) read-only admin "Money Health" report (extends Part K's *Check Cash Mismatches*) listing violators per invariant | 3–5 days | very low (no behaviour change) | delete the test/endpoint | **one release** |
| **1 One writer for derivations** | single `recompute_money_fields(doc)` + `commit(intent)` inside `MoneyService`; the 70 write-style lines in 26 files become intent calls (`apply_discount`, `record_tip`, `correct_payment`, `hand_over_cash`, …); post-write hooks (`settle_captain_wallet`, `after_booking_money_change`, broadcast, `void_open_links`) run *inside* the commit. **Same tables, same fields → numbers must not change** (old-vs-new parity test on the Stage-0 scenarios + production-shaped fixtures). A grep test forbids new direct writes to derived keys outside `MoneyService` | 1–2 weeks | medium (touches create/edit/tip/discount/cash paths) | per-intent flag `MONEY_WRITER_<intent>`; old code kept one release | **one release** (can be split in two) |
| **2 Event dual-write** | grow `booking_adjustments` → `booking_money_events` (paise, `ist_day`, `corr`, new kinds); every intent writes events + the `money` cache in the same transaction; flat fields still written | 1 week | medium | flag `MONEY_LEDGER_WRITE`; events ignored if off | 1 release |
| **3 Backfill + parity** | admin-run script/endpoint (dry-run default, `--allow-remote` needed for a remote DB, resumable by cursor, idempotent by event key, **never a boot task**): derives events from legacy bookings with *the same inference rules* as `booking_money` (missing `paid_cash` → by `payment_method`, `wallet_settled_as`, legacy tip bucket), emitting a `legacy_opening` event that reproduces the stored numbers rather than guessing history. **Parity report**: every booking where `reduce(events) ≠ stored fields`, tagged with the broken invariant and likely cause (e.g. "discount after payment, received not lowered"). Fixes are founder-approved in the admin UI and written as dated correction events | 1 week + review time | low (read-mostly) | delete the events (flag off) | 1 release |
| **4 Readers switch** | order: (1) captain job + manager Take Cash; (2) Finance + Analytics + Collections + manager dashboard via `period()` (Part N's reconcile folded in); (3) Discounts report; (4) customer screens, WhatsApp/bot totals; (5) payroll commission/franchise bases. Per screen: **shadow mode first** (compute both, log any difference for a week), then flip `MONEY_READ_<screen>`; per-screen parity test (ledger == old, or the difference is a named line) | 2 releases | medium–high (live screens) | flip the flag back | 2 releases |
| **5 Retire** | stop writing flat derived keys; drop arrays; fold `customer_charges`/`customer_paybacks`; keep read-through shims 30 days at parity 0, then remove legacy inference code | 1 week + cleanup | medium | previous release | later |
| 6 (optional) | plans / society / shop adopt the entity-generic ledger | — | — | — | later |

### 4.2 Tests per stage
- Stage 0: the invariant suite + cross-screen agreement test (randomised, seeded, includes the exact incidents: ₹1,809→₹1,800; three washes + ₹76 of after-payment discounts).
- Stage 1: old-vs-new equality on every scenario (all derived fields identical), idempotency/concurrency (parallel taps, replayed webhooks), no-direct-write grep test.
- Stage 2–3: `reduce(events) == stored fields` for all fixtures and for the backfilled legacy shapes (pre-wallet, pre-split, manager-done, plan-covered, group visit).
- Stage 4: one parity test per screen; shadow-mismatch counter must be 0 for 7 days.
- Always: `test_deploy_never_overwrites.py` extended; RBAC tests (manager/supervisor scope, captain never sees platform share).

### 4.3 What can safely ship in ONE release
Stages 0 and 1 (preferably 0 first as its own release). They change no stored shape and no displayed number except where an invariant was already violated (and those are listed, not auto-changed). Stages 2–5 each need their own release with flags and a week of shadow data.

### 4.4 Honest risk list
- **Live money:** every stage touches code that moves real rupees; mitigated by flags, shadow comparison and per-stage rollback, not by trust.
- **Payroll already paid / invoiced:** commission and franchise numbers sit on paid invoices. A later correction to a booking must **not** rewrite them — it posts a new dated event and (existing pattern) a payroll recovery line. Closed months are frozen.
- **Razorpay-settled orders:** payment idempotency keys (`payment_keys`, `payment_orders` ids, webhook event ids) must be copied into event `key`s **verbatim** so a replayed webhook can never double-post.
- **Legacy inference:** old bookings rely on missing-field rules in `booking_money.py` (`amount_paid_of`, `captain_cash_held`, `captain_wallet_posted`). The backfill must reproduce them bit-for-bit; the parity report is how we prove it.
- **Floats → paise:** stored rupee floats (`r2`) vs integer paise in the ledger; conversion rounds half-up once, in the backfill, and any 1-paise difference is reported, not hidden.
- **Size:** 26 backend files and 35 frontend files read money; Stage 4 is the long one.
- **Concurrent work:** Parts M/N change the same files — Stage 1 starts only after they merge and the full suite is green.

### 4.5 Seeds already in the code (reuse, don't rebuild)
`booking_money.py` (pure helpers → the reducer), `MoneyService.settle_after_discount` / `on_price_change` (→ `apply_discount`/`reprice`), `booking_adjustments` (→ the event collection),
`revenue_ledger.py` (→ `reconcile`), `captain_cash_reconcile_service.py` (→ the repair path of the parity report), `customer_wallet_service.post` and `wallet_service.post_delta` (the good model: one helper, unique key, atomic balance).

### 4.6 Out of scope here
Shop orders and plan/society sales (own sale records; later stage), tax/GST on shop invoices, payroll rules themselves (only their *inputs* come from the ledger).

### 4.7 Founder decisions required
1. **Approve** the principle and the staged plan: Stage 0 now, Stage 1 right after Parts M/N land, Stages 2–5 as later single releases.
2. **Official definitions:** *Earned* = bills of washes completed in the period, after discounts, tips included (today's Analytics); *Received* = money actually taken in the period by the day it was taken, minus paybacks (what Finance wants to be). Confirm both, their names on screen, and that **tips are business revenue**.
3. **Legacy corrections:** after Stage 3, may old corrupt bookings (like ₹1,809 / the ₹76) be fixed with a labelled "Legacy Correction" event that you approve from the parity list?
4. **Payroll freeze:** confirm paid/invoiced payroll months are never recalculated; corrections go in as new dated entries.
5. **Scope later:** should plans, society and shop money join the same record (Stage 6)?

---

## 5. Reuse Inventory (12-20)

Written 2026-12-20 (Part P), **read-only**: no application code or test was changed and no production data was read. It answers the
founder's final answers of 12-20: *minimum tables, create nothing new unless unavoidable; plans and society follow the SAME path as
bookings; first count what the system already does and how many times each money rule is written, then reuse/merge so workers do not
collide; old wrong bookings are fixed by an admin-approved **Legacy Correction** using the booking's own received amount as the
reference, with every booking whose other tables disagree highlighted in Admin → Bookings; payroll already paid/invoiced is never
touched (the admin is asked and decides on a new dated entry); Earned and Received are both after discounts and count tips; it must
stay fast with many users.* Line numbers are "as read" (Parts M/N/K landed just before); function names are the stable reference.

### 5.0 Founder Summary (plain language)

1. **We counted the copies.** The *same* money rule is written many times: the stored **bill total** is written in **12 places in 4
   files**; **received / due / paid-status** in **~21 places in 8 files**; **cash the captain holds** in **9**; the **captain/platform
   split** is adjusted by hand in **11**; a **discount on a booking** is applied **5 different ways** (two of them are ~45 copied lines);
   **tips** are written **2 ways**; the **price for a car type** is resolved by **8 backend functions + 14 screens**. On the reading side,
   "completed revenue" is added up in **9 places**, "money received" in **3 formulas**, "amount due" in **3**, "discounts given" in **3**,
   "plan revenue" in **6** readers over **2 ledgers**.
2. **Not everything is a mess.** These are already done right and are the **model to copy**: *payments* (1 function, 5 callers),
   *customer wallet* (1 poster, 13 call sites), *travel charge* (1 formula, 5 callers), *captain wallet settlement* (1 function),
   *whole-rupee splitting* (1 helper, used by bookings, plans, society).
3. **Plans and society already keep one row per sale** (`payment_orders` for subscriptions/custom plans, `society_payments` for society)
   that holds the base price, the discount, the amount paid and the refund. They need **no new table** — only to be read through the
   same one reader. **Shop** money is not in Finance or Analytics at all today.
4. **0 new collections.** The only storage change proposed in Stage 0–1 is *one* small embedded marker on a booking (`money_ack`: "admin decided
   on this check") — and it can wait for Stage 2 if you prefer.
5. **Admin Bookings gets a "Money Check" chip.** **11 checks cost nothing** (they read the booking row already on the page) and **9 cross-table
   checks** (captain wallet, payroll, customer wallet, hand-overs, online payments, paybacks, history, plan link, franchise) run on demand —
   all on indexes that already exist. The reference is the booking's **own received amount**; each check has a **Fix** button.
6. **Payroll rule (new behaviour):** today the commission sync posts a correcting row after *any* money change, **even after the captain was
   paid** (no guard found). New rule: a paid/invoiced booking gets **no automatic row**; the admin sees **"Needs Your Decision: Payroll Already
   Paid — Add A New Dated Entry?"** and chooses.
7. **Speed:** a page of 50 bookings needs **0 extra queries** for the 11 free checks; the cross-table checks are ≤ 9 indexed `$in` lookups for a page
   (~10–30 ms); the booking drawer ≤ 9 point lookups. **No new index** is needed for Stage 0–1.
8. **First tasks (Stage 0–1):** invariants + cross-screen agreement test → Money Check chip + Legacy Correction → payroll guard → one derive
   function → move the 21 writers onto it, one file group per worker (table in §5.6).
9. **Conflicts avoided:** each work package owns a disjoint set of files; the two hot files (`booking_service.py`, `money_service.py`) are each
   given to **one** worker at a time.
10. **Not in this part:** no code, no tests, no migration, no production read. Loadtest harness is **missing from HEAD** (recoverable from git, §5.5).

### 5.1 Rule-by-rule duplication table

`N → 1` = implementations found today → target. "Base to keep" is an **existing** implementation (we reuse it, we do not write a new one).

| # | Rule | Where it is written / computed today (function — file:line as read) | Copies, and where they differ subtly | Base to keep | N → 1 |
|---|---|---|---|---|---|
| R1 | **Price of a service for a car type** | Booking: `BookingService._resolve_price` booking_service.py:3520 (+`price_view` :3537; 14 internal calls, bot `price_view` ×6 whatsapp_bot_service.py:1676–2732). Plan: `resolve_plan_price` subscription_service.py:45, `service_price_for_type` :63, `pass_price_override` :76, `resolve_pass_price` :90. Society: `plan_price_for` society_service.py:149, `custom_price` :136, `_car_price` :1175, `_combo_prices` :504. Frontend: 14 files read `vehicle_type_prices` (`landing/shared.tsx` `priceView`, `passPricing.ts`, `EditBookingSheet`, `PlanWashSheet`, admin editors…) | `_resolve_price` is first-wash aware; `service_price_for_type` deliberately **never** uses the first-visit price (comment :63–70); `resolve_plan_price` "mirrors the shape of `_resolve_price` without the first-time dimension" (:45–54) — three copies of "per-type price wins, else flat" with different tie rules | `_resolve_price` + `service_price_for_type` merged into one `unit_price(item, vehicle_type, *, first_time=False)` | 8 backend fns → 1 (+14 screens read API prices) |
| R2 | **Building a booking's price lines** (services, add-ons, first-wash, coupon, plan split) | Core: `_price_services` :3582 — already **one** implementation with 5 callers (create :1122, quote :3892/:3899, customer edit :8459, admin edit booking_admin_edit_service.py:407). Plan/coupon helpers `_plan_split` :3679, `_subscription_discount` :4015. **Display mirrors:** `_plan_split_view` :4953, `_bill_view` :4999, bot price rows | `_bill_view` re-prices every line from the **live catalogue** and puts any gap into an "adjustment" row (:5035–5040) — a patch for not storing the price lines | `_price_services` (keep) | 1 core + 3 mirrors → 1 (mirrors read stored lines) |
| R3 | **Stored `total_amount`** | Writes: create booking_service.py:1347 · logged discount :2801 · customer edit :8519 · on-site add-on :9000 · tip `$inc` :9266 · delete re-due :9850 · reclaim charges :9888 · waive/reduce cancellation charge customer_charge_service.py:424, :513 · manager discount booking_adjust_service.py:283 · captain discount :594 · admin edit booking_admin_edit_service.py:1065 | Each re-composes the total from different pieces (`bm.total_of(car) − delta`, `undiscounted − md`, `$inc delta`); admin edit rebuilds it from subtotal/coupon/travel/added/tip (:1013–1036) | `MoneyService.on_price_change` money_service.py:441 as the base of one `reprice` intent | **12 sites / 4 files → 1** |
| R4 | **Discount applied to a booking** | `BookingAdjustService.set_discount` :215 · `captain_discount` :532 · admin edit `_money` booking_admin_edit_service.py:1004 · `_apply_logged_discount` booking_service.py:2776 · customer coupon re-price `_held_coupon_discount` :8178 + `edit_booking` :8598 · cap rule in Python `discountable_rupees` booking_adjust_service.py:122 **and TypeScript** `discountableRupees` frontend/src/lib/bookingActions.ts:64 | `set_discount` and `captain_discount` repeat the same ~45 lines (fields dict, `settle_after_discount`, guard, `find_one_and_update`, `after_booking_money_change`, adjustment row) — they differ only in cap, scope and actor; `_apply_logged_discount` writes `amount_paid/amount_due/paid_*` **directly**, bypassing `MoneyService` (:2808–2810) | `MoneyService.settle_after_discount` money_service.py:591 + one shared per-car update extracted from `set_discount` | **5 → 1** (`apply_discount`) |
| R5 | **Plan / society price and discount** | `CustomPlanService._price` custom_plan_service.py:195 (tier % → extra % → extra ₹, `MIN_PLAN_TOTAL`) · `manual_plan_discount` payment_service.py:93 (manager 50 % cap) · builder wrapper `PlanBuilderService._priced` :107 · manager sale preview/settle `manager_subscription_preview` :3869 / `_settle_manager_offer` :3969 · pass price `resolve_pass_price` · society `quote` society_service.py:1076, `payment_quote` :2163, `coupon_discount` :1106, `_apply_staff_coupon` :1798, `_discount_shares` :1826 | Whole-rupee splitting is shared (`split_whole_rupees` utils/money.py:16, used by bookings, plans, society) — **the good model**. Discount *ordering* and caps exist in 3 places (`_price`, `manual_plan_discount`, society coupon) | `CustomPlanService._price` order of operations + `manual_plan_discount` cap, society coupon through `CouponService` | 3 discount rules → 1 |
| R6 | **Tips** | `_record_tip` booking_service.py:9228 (tip fields, total `$inc`, captain/platform split, `amount_paid`, `paid_cash/online` buckets, `payment_status`) · `set_tip` :9401 · `_apply_tip_share` :9359 · admin edit tip block booking_admin_edit_service.py:1056–1100 (re-does bucket move + total + platform earning) | Admin edit re-implements the bucket move written in `_record_tip` (`old_bucket`/`buckets[...]` in both) | `_record_tip` as the `record_tip` intent | 2 → 1 |
| R7 | **Travel (distance) charge** | `compute_travel_quote` pricing_service.py:58 — **one formula**; callers booking_service.py:1158, :3943, :8435, booking_admin_edit_service.py:387, zone_routes.py:138 | none (rounding half-up, per-center rate in one place) | keep as is (**model**) | 1 → 1 |
| R8 | **On-site add-ons / extras** | `add_services_on_site` booking_service.py:8891 (own total `+delta`, `added_services_total`, optional `apply_payment` :9025, `on_price_change` :9008); admin edit `d_added`; customer edit | three ways of adding to the total | via the `reprice` intent | 3 → 1 |
| R9 | **Cancellation fee / charge-on-account / waiver** | pure quote `late_cancellation_quote` customer_charge_service.py:80 · `_cancel_charge_plan` booking_service.py:7723 · `cancellation_charge_preview` :7767 · `_cancel_money` :7510 · `MoneyService.on_booking_cancelled` money_service.py:347 · `CustomerChargeService.record_late_cancellation` :167, `claim_open` :211, `release_for_booking` :245, `reclaim_for_booking` :296, `adjust` (waive/reduce) :336 + `_lower_carriers` :476 · `_reclaim_charges` booking_service.py:9865 · carry at create `apply_wallet_at_create` money_service.py:96 · shop `ShopOrderService.cancel` shop_order_service.py:443 | `_lower_carriers` is a **full second copy** of "price went down → surplus to wallet" (own `amount_paid`/`payment_status`/`amount_due` writes, own `wallet.post` :524/:533) | `CustomerChargeService` (record) + `on_price_change` (money) | 3 money paths → 1 |
| R10 | **Recording a payment** | `MoneyService.apply_payment` money_service.py:169 → `_write_payment` :247 — **one implementation, 5 callers** (gateway settle payment_service.py:1641, captain cash :2538, manager done booking_service.py:3016, complete-for-captain :6892, on-site add-on :9025). **Bypass writers:** logged create :1387–1407, `_apply_logged_discount` :2808, `_record_tip` buckets :9298–9319, customer_charge_service.py:523–549, `_redue_after_delete` booking_service.py:9854, admin edit :1076–1121, `captain_cash_reconcile_service.py:105/162`, `scripts/reconcile_captain_due.py:63` | the bypass writers each update a different subset of `amount_paid / paid_cash / paid_online / amount_due / payment_status` — the root of I1/I2 | `apply_payment` / `_write_payment` | **~21 write sites / 8 files → 1** |
| R11 | **Surplus → customer wallet** | `on_price_change` :441 (price down) · `apply_payment` over-payment credit :233 · `_lower_carriers` customer_charge_service.py:524/:533 · `PaymentService._record_duplicate_payment` payment_service.py:998/:1040 · `on_booking_cancelled` money_service.py:412 · `_debit_wallet_for_refund` payment_service.py:3115 | five independent calculations of "how much is surplus", all posted through **one** poster `CustomerWalletService.post` (13 call sites, unique key, atomic balance) — poster is the model. **Discounts never use it (Part M).** | `CustomerWalletService.post` + `on_price_change` | 5 calculations → 1 |
| R12 | **Refund / refund due** | booking: `_flag_refunds_due` booking_service.py:7360 · `PaymentService.flag_refund_due` payment_service.py:1050, `_mark_refund_due` :1105, `clear_refund_due` :1116, `record_refund` :3058, `_mark_bookings_refunded` :3157 · `BookingAdjustService.resolve_refund_due` :697 · `refund_due_amount` set in `on_price_change` :554. plans: `CustomPlanService.refund_car` custom_plan_service.py:666 · society `_flag_refunds` society_service.py:2103 · subscription `cancel` subscription_service.py:2291. shop: `_refund` shop_order_service.py:424, `refund_order` :666 | two meanings on a booking: `payment_status == "refund_due"` (whole booking) vs `refund_due_amount` (partial, Part M) — drift I9 | one `refund_due` meaning + `resolve_refund_due` | 11 functions, 2 meanings → 1 meaning |
| R13 | **Customer wallet postings** | `CustomerWalletService.post` (13 call sites in `money_service`, `customer_charge_service`, `payment_service`) + `payback` route | one poster, unique `key` (I10 holds today) | keep (**model**) | 1 → 1 |
| R14 | **Captain cash held / wallet / hand-over** | `settle_captain_wallet` money_service.py:652 (7 call sites) · direct `post_delta` booking_admin_edit_service.py:878 · `payroll_cash.return_cash_in` :198 / `undo_receipt_in` :277 (writes `captain_cash_returned` + wallet delta :230/:290) · `payroll_pay` :228 · fallback rules `captain_cash_held` booking_money.py:178 · client-side **cash held** `CaptainEarningsPage.tsx:89` | the captain screen computes cash from `total_amount` by `payment_method`; the manager's Take Cash uses `captain_cash_collected − captain_cash_returned` (§5.7 D3) | `settle_captain_wallet` + `bm.captain_cash_held` | 9 write sites / 6 files → 1 |
| R15 | **Captain / platform split** | formula `PricingService.calculate_split` pricing_service.py:141; applied at create booking_service.py:1253–1375; hand adjustments at :2802, :2958–2961, :6294, :6367, :8518–8520, :9286–9290, booking_adjust_service.py:285/:593, admin edit :444/:1066, customer_charge_service.py:425/:514 | `platform_earning = total − captain_earning` (I4) is stored and `$inc`-ed by 10 writers | keep `captain_earning` as the one stored decision; **derive** platform | formula + 11 hand adjustments → 1 formula |
| R16 | **Payroll / franchise follow-up** | `after_booking_money_change` payroll_hooks.py:26 — 7 direct calls (booking_adjust_service.py:313/:619, booking_service.py:3022/:6898/:7134/:9020, admin edit :908 via the plural `after_bookings_money_change`) + 3 via `PaymentService._resync_pay` payment_service.py:1094 (calls :1114/:1138/:3176) | each writer must remember it; **no guard for paid/invoiced bookings** (§5.7 D5) | the hook, moved inside the one commit | 10 call sites → 1 |
| R17 | **Reports** | *Earned (Σ `total_amount` completed)*: kpi_service.py:253, :519, :1228 · manager_dashboard_service.py:110 · payment_service.py:2707 `billed_amount` · discount_report_service.py:68 `net` · crm_service.py:159 · staff_directory_service.py:132 · whatsapp_crm_service.py:731. *Received*: `PaymentService._CASH/_ONLINE` payment_service.py:2678–2679 (Mongo, reused by `revenue_ledger._paid_expr`) · `received_by_method` money_service.py:54 (Python) · `bm.amount_paid_of` booking_money.py:64. *Due*: `bm.amount_due` booking_money.py:87 · `PaymentService._DUE` payment_service.py:2681 · TS `visitDue` components/customer/money.ts:70. *Discounts*: discount_report_service.py:108–140 · kpi_service.py:264 · payment_service.py:2720. *Plan revenue*: kpi_service.py:324/:1180 (`payment_orders`) · manager_dashboard_service.py:194 · `admin_collections` subscriptions/society/custom blocks · `center_plan_revenue` subscription_service.py:2708 · `plan_purchases` :2726 · discount_report (custom_plans) | different dates: completion instant, scheduled day (naive IST), discount-entry day; Part N added `revenue_ledger.py` to *explain* the gap, not to replace the readers | `revenue_ledger.py` (Part N) as the seed of the one reader | Earned 9→1, Received 3→1, Due 3→1, Discounts 3→1, Plan revenue 6→1 |
| R18 | **Totals on customer channels** | `_wa_money` booking_service.py:10949 (Σ `total_amount`) · `_wa_details` :10982 · bot totals whatsapp_bot_service.py:1915/:3264/:3463/:3540/:3598/:3805 · `PaymentService._rupees_to_paise` payment_service.py:2489 (Σ `amount_due`) · `booking_payment_state` :2137 · `bm.money_view` booking_money.py:96 · `notification_service.py:881–889` | the link really charges Σ `amount_due`, the bot message says Σ `total_amount` (§5.7 D4) | `bm.money_view` | 4 definitions of "this visit's amount" → 1 |
| R19 | **Frontend money math** | `lib/bookingGroups.ts:112` · `lib/bookingActions.ts:64` · `components/customer/money.ts:70–79` · `pages/customer/BookingDetailPage.tsx:205/:225/:803` · `components/shared/BookingDetailDrawer.tsx:115/:175` · `pages/captain/CaptainEarningsPage.tsx:89` · `components/shared/DiscountDialog.tsx:50` · `components/customer/EditBookingSheet.tsx:175` · admin city/price editors | 35 files read `total_amount`, 14 read `amount_due`, 12 `amount_paid`; ~9 sum or re-derive money client-side | API-provided `money_view` fields | ~9 client formulas → 0 |

Headline counts (grep, `backend/app`, as read): `total_amount` in 27 files, `payment_status` 18, `amount_paid` 16, `manager_discount` 11, `amount_due` 10, `tip_amount` 10,
`captain_earning` 10, `platform_earning` 8, `paid_cash`/`paid_online` 6, `captain_cash_collected` 6, `refund_due_amount` 6. Post-write obligations a writer must
remember today: `settle_captain_wallet` (7 sites), payroll hook (10), `_broadcast_booking_changed` (44), `void_open_links` (7), `confirm_awaiting_payment_booking` (6).

### 5.2 Plans, society and shop — one vocabulary, no new collection

The event vocabulary is the same as bookings: **charge / discount / payment / refund / fee / tip / handover**. The facts already exist:

| Entity | Where the money is stored today | Fields | Maps onto | Readers today (duplicates) |
|---|---|---|---|---|
| **Subscription / pass sale** | `payment_orders` — **one row per sale**: online `kind` link/order/subscription, manager cash `kind:"cash"` inserted at `_grant_cash_subscription` payment_service.py:4130–4170; copy on `user_subscriptions` | row: `base_amount_paise`, `discount_paise`, `amount_paise`, `coupon_code`, `status`, `paid_at`, `channel`, `issued_by`, `refund_status`/`refunded_amount_paise`; copy: `amount_paid`, `purchased_price`, `discount_amount`, `coupon_code`, `payment_method`, `extra_discount_*` (`_plan_money_fields` :965) | `charge`(base) + `discount`(discount_paise) + `payment`(amount, method/collected_by) + `refund`(refund_*) — **already in one row** | KPI kpi_service.py:324/:1180 · manager dashboard :194 · `admin_collections` blocks · `center_plan_revenue` subscription_service.py:2708 · `plan_purchases` :2726. Comment at :2735 notes the **copy** (`user_subscriptions.amount_paid`) can differ from the order (a free manager-granted plan has no order) |
| **Custom plan (cart / Build Your Plan)** | `custom_plans` (cart: `cars[]` with `price`, `discount_share`, `amount`, per-car `refund{}`; top-level `subtotal`, `discount_amount`, `total_amount`, `tier_discount_amount`, `extra_discount_*`, `service_city`) + `payment_orders` purpose `custom_plan` (link/cash via `record_custom_plan_cash` payment_service.py:3490) | pricing is `CustomPlanService._price` :195 | `charge`/`discount` = the cart; `payment` = the order; `refund` = `cars[].refund` → customer wallet (kind "refund") via `refund_car` :666 | `custom_plan_refunds` subscription_service.py:707, discount_report (reads `custom_plans`), `_custom_plan_line` in `admin_collections` |
| **Society plan** | `society_enrollments` (+ per-car `user_subscriptions`) and **`society_payments`** — one row per activation/renewal actually applied (cash or online) with `amount`, `method`, `service_center_id`; gateway attempt in `payment_orders` | coupon/discount on the enrollment (`discount_amount`, `coupon_code`, `purchased_price`) | `charge`/`discount` = enrollment; `payment` = `society_payments` row; `refund` = `_flag_refunds` society_service.py:2103 + `payment_orders.refund_*` | `society_revenue` society_service.py:296 · `admin_collections` society block (payment_service.py ~2935–2960) · KPI :339 · society dashboard society_service.py:1005 |
| **Shop order** | `shop_orders` only: `subtotal`, `discount`/`coupon_discount`, shipping, `total`, embedded `payment{method,status,razorpay_order_id}`, `cancellation_fee`, `refund_amount`, `timeline` | own settlement (stock, invoice, courier) | `charge`/`discount`/`payment`/`fee`/`refund` — all present on the one document | **No reader in Finance, KPI or `revenue_ledger`** (grep): shop money is outside the platform's money figures today |

Findings:
- **Two ledgers for the same fact class** (plan sales): `payment_orders` (subscriptions + custom plans, `PLAN_ORDER_PURPOSES = ["subscription","custom_plan"]` subscription_service.py:704) and `society_payments` (society). Recommendation: **keep both collections, read them through one reader function** (`plan_money(period, center)` next to `revenue_ledger.reconcile`), replacing the six plan readers above. Folding `society_payments` into `payment_orders` is optional and later — it is not needed for one path.
- **The plan sale row is already the "one source of truth"**: `payment_orders` has base, discount, paid, refund in one document, and every revenue screen reads it. The only duplicates are the *copies* on `user_subscriptions` / `custom_plans` (`amount_paid`, `purchased_price`, `discount_amount`) — **DERIVE later (Stage 5)**, never write them from a second place.
- **Plan discounts never touch a wallet** (they reduce the price *before* payment) — consistent with Part M. Plan **refunds** to the wallet (custom plan `refund_car`) are legitimate wallet credits and stay.
- Society captain pay has **no society-specific payroll code** (no `payroll`/`commission` in society_service.py): a society wash is an ordinary booking row (`subscription_id`, ₹0 `total_amount`) whose commission base comes from `bm.plan_covered_base_paise` booking_money.py:227 + the manager's `commission_plan_wash_paise`. It therefore follows the booking path automatically once bookings do.
- KPI `subscription_revenue` (kpi_service.py:258) is the **value of plan washes consumed** (`discount_amount`/`subtotal` of completed plan bookings) — a *different measure* from plan sales (cash in); it must be labelled so, not merged.
- Shop stays **out of scope for the first stages** (founder did not include it); it already has its own complete document, so adding it later is a reader, not a migration.

### 5.3 Existing storage → target mapping (target adds **no** collection)

KEEP = unchanged · GROW = add fields/kinds to the same collection · DERIVE = stop storing (computed by the reader) · RETIRE = remove after readers moved.

| Collection / field group | Verdict | Why |
|---|---|---|
| `booking_adjustments` | **GROW** (→ `booking_money_events`: paise, `ist_day`, `corr`, kinds) — Stage 2 | already append-only, unique `key` (database.py:679) and `(booking_id, seq)` (:680); Stage 0–1 keeps writing it as today |
| `bookings` loose derived keys (`amount_paid`, `paid_cash`, `paid_online`, `amount_due`, `payment_status` money part, `captain_cash_collected/returned`, `captain_wallet_posted/rev`, `platform_earning`, `refund_due_*`, `paid_back_total`, `tip_received`, `wallet_settled(_as)`) | **DERIVE** — Stage 1 computes them in **one** `derive()` (same fields, same numbers); Stage 5 retires | the ~35 drift-prone keys; no schema change in Stage 0–1 |
| `bookings` `payments[]`, `payment_keys[]`, `payment_adjustments[]`, `manager_paybacks[]` | **RETIRE** (Stage 5) after events carry them | embedded duplicates of facts |
| `bookings.money_ack` (new embedded key, Stage 0 optional) | **GROW (one key, not a table)** | stores "admin decided: leave as is" so a decided check is not re-flagged forever |
| `payment_orders` (+ `payment_order_claims`, `razorpay_webhook_events`, `razorpay_refunds`) | **KEEP** | external facts + the plan-sale ledger row; indexes database.py:190–192, :574–611 |
| `customer_wallets` / `customer_wallet_ledger` | **KEEP** | cross-booking balance; one poster; `booking_id` sparse index :669 |
| `customer_charges` (late-cancel record), `customer_paybacks` | **KEEP** now; fold into `charge(fee)`/`refund` events only in Stage 5 | their unique keys are the idempotency |
| `captain_wallets` / `wallet_transactions` | **KEEP** | cross-booking balance; `booking_id` index :563 |
| `captain_cash_receipts` (+ `allocations`) | **KEEP** | the hand-over document; `allocations.booking_id` index payroll_repository.py:72 |
| `payroll_ledger`, `payroll_invoices`, `payroll_settlements`, `franchise_ledger` | **KEEP** (payroll domain; paid rows frozen) | only their *inputs* come from the one reader |
| `finance_entries` | **KEEP** | non-booking credits/debits |
| `user_subscriptions`, `custom_plans`, `society_enrollments`, `society_payments` | **KEEP**; money *copies* on them **DERIVE** later | sale documents; read through the plan reader |
| `shop_orders` | **KEEP** | own domain; reader added later |
| `coupons`, `coupon_usages`, counters | **KEEP** | offers + use counters (admin-owned) |

Net after Stage 5: **0 new collections**, `booking_adjustments` renamed in meaning only, ~20 booking keys + 4 arrays removed; before that (Stage 0–1) **nothing is removed or renamed**.

### 5.4 Admin Bookings "Money Check" highlight + Legacy Correction (reusing Parts K / M / N)

**Reuse, do not rebuild:** Part K `captain_cash_reconcile_service.py` (`scan` :220…, `correct_booking` :80, `correct_received` :146, `apply`), Part N `revenue_ledger.py` (`reconcile`, the named lines), Part M `refund_due_amount` + `resolve_refund_due` booking_adjust_service.py:697, the pure helpers in `booking_money.py` (`money_view` :96, `amount_due` :87, `captain_cash_held` :178, `captain_wallet_target` :197, `commission_base_paise` :210).

**Reference rule (founder):** the booking's **own received amount** — `bm.amount_paid_of(booking)`, the "Paid" figure the booking page shows — is the truth; any other table/field that disagrees is corrected **to it**. Guard: if the reference itself is not consistent with the bill (`amount_paid + wallet_applied > total_amount`, check D3), there is nothing safe to copy: the row is **Needs Your Decision** (overpayment → refund due / keep), never auto-fixed.

**Checks**

| Code | Check (should always be true) | Needs | Auto-fix to the received amount? |
|---|---|---|---|
| D1 | `paid_cash + paid_online == amount_paid` (when both present) — I1 | the booking row | yes: cash split lowered to `amount_paid` (`correct_received`); **online money is never cut** → decision |
| D2 | stored `amount_due` / `payment_status` == `bm.amount_due` / `status_for(...)` — I2 | row | yes (recompute through `derive`) |
| D3 | `amount_paid + wallet_applied ≤ total_amount` unless a `refund_due_amount` explains it ("received above the bill") | row | **no** → decision (refund due / overpayment) |
| D4 | `captain_cash_collected ≤ paid_cash`, `captain_cash_returned ≤ captain_cash_collected`, held − returned ≤ `amount_paid` — I3 (the ₹1,809/₹1,800 case) | row | yes (`correct_booking`, captain wallet follows) |
| D5 | `captain_earning + platform_earning == total_amount` (captain jobs; manager-done: `captain_earning == 0`) — I4 | row | decision (changes pay) |
| D6 | `_bill_view` adjustment row == 0 (price lines sum to the total) | row + `services` by `$in` (already batched in `_enrich_bookings`) | info only (catalogue moved or total edited by hand) |
| D7 | `captain_discount ≤ manager_discount ≤ discount_amount` — I8 | row | decision |
| D8 | `refund_due_amount` ↔ `payment_status == refund_due`; `refund_due_amount ≤ paid_by_customer` — I9 | row | decision |
| D9 | tip bucket holds the tip; `tip_captain_share ≤ tip_amount` — I7 | row | yes (bucket move) |
| D10 | `commission_paid_target_paise == commission_posted_paise` (payroll in step) — I6 | row (both fields already stored by `_sync_in`, payroll_commission.py:141–150) | **payroll guard** (below) |
| D11 | `captain_wallet_posted == bm.captain_wallet_target(booking)` — I5 (field half) | row | yes (`settle_captain_wallet`) |
| X1 | Σ `wallet_transactions` for the booking == `captain_wallet_posted` — I5 | batched `$in` on `wallet_transactions.booking_id` (index database.py:563) | yes (settle) |
| X2 | Σ commission rows in `payroll_ledger (booking_id, kind)` (payroll_repository.py:45) == `commission_posted_paise`; and **is payroll done?** (`commission_settled_by[cid] > 0`, `payroll_settlements (captain_id, booking_id)` :65, invoice line `payroll_invoices.lines.booking_id` :61) | `$in` ×2 | **payroll guard** |
| X3 | Σ `customer_wallet_ledger` rows for the booking (index :669) explains `wallet_applied` / price credits; **no ledger row created by a discount path** (Part M rule) | `$in` | decision (never auto-reverse customer money) |
| X4 | Σ `captain_cash_receipts.allocations` for the booking == `captain_cash_returned` | `$in` on `allocations.booking_id` (index payroll_repository.py:72) | decision (hand-over is a document) |
| X5 | Σ paid `payment_orders` (`booking_id`/`booking_ids`, indexes database.py:607–608) == `paid_online` (+ duplicate-payment kinds) | `$in` | decision (gateway money) |
| X6 | Σ `customer_paybacks` (index :676) == `paid_back_total` / `manager_paybacks[]` | `$in` | decision |
| X7 | last `booking_adjustments` `after` snapshot == current fields (someone changed it outside the service) | last row per booking (`(booking_id, seq)`) | info |
| X8 | `subscription_id` ↔ `user_subscriptions` consumption counters (`subscription_consumption`) | `_id $in` | decision |
| X9 | `franchise_ledger` (booking index franchise_service.py:910) == the booking's franchise fields (franchise centers only) | `$in` | decision |

**Cost per page of ≤ 50 bookings.** D1–D11 are pure Python over the page's documents (already loaded by `_enrich_bookings`) → **0 extra queries**, microseconds per row. X1–X9 are **≤ 9 indexed `$in` lookups for the whole page** (one query per collection, never per row) ≈ **10–30 ms** at current volume. Therefore:
- the **list** always returns `money_flags: [codes]` + a chip (`clean` / `check` / `fix` / `decide`) from D-checks only; no list sort/filter on it needs a join;
- the **drawer** ("Money Check" section) runs D + X for **that one booking** (≤ 9 point lookups) and shows each check as *what the booking says → what the other table says → Fix*;
- an opt-in **"Check This Page"** runs X for the visible ≤ 50 rows (batched), and a **"Money Health"** count per center is computed over the last 30 days with the D-checks (cursor, projection of money fields only, cached 60 s) — an extension of Part K's *Check Cash Mismatches* panel and Part N's reconcile lines, not a new screen.

**Fix action (Legacy Correction).** One button per check on one booking; *Fix Selected* for a batch. Server rules (all already how Part K works): re-read the booking at the click, re-run the check, apply only if it still holds; the write is guarded on `money_rev`; **no customer wallet, no totals, no discounts report** change; idempotent via a unique adjustment `key` (`lc:{booking_id}:{code}:{money_rev}`, unique index database.py:679 → a second click is a no-op "already fixed"); writes a `booking_adjustments` row (kind `legacy_correction`), a history row ("Captain cash corrected from ₹1,809 to ₹1,800"), and an `AuditService` entry naming the admin. In Stage 1 the write goes through `derive`; until then it uses the existing `correct_booking` / `correct_received`.

**Payroll-paid guard (founder rule: paid payroll is never touched).**
1. A booking is **payroll-done** if any of: `commission_settled_by[captain] > 0` (booking row), a `payroll_settlements` row (captain, booking), or a paid/issued `payroll_invoices` line for the booking. All three are indexed (payroll_repository.py:61/:65).
2. For a payroll-done booking the Legacy Correction fixes **money fields only** and **skips `after_booking_money_change`** for it; `PayrollService.sync_commission` (Stage 1 task S1.0) refuses to post a delta for a payroll-done booking — it updates `commission_paid_target_paise` but leaves `commission_posted_paise`, so **D10 shows the difference** with zero new fields.
3. The row shows **"Needs Your Decision: Payroll Already Paid — Add A New Dated Entry?"** with posted ₹X, correct ₹Y, difference ₹Z and two buttons: **Add Dated Entry** (one new `payroll_ledger` row dated today, through the existing manual-adjustment posting that payroll already uses for hand-set extras/cuts — exact function to be confirmed in S1.0) or **Leave Payroll As It Is** (writes `money_ack.payroll = {by, at}` so it stops flagging). Paid rows are never rewritten.
4. The **captain's wallet (cash he holds)** is *not* payroll: cash corrections still move it, exactly as Part K does.

### 5.5 Scalability notes for the shared reader / writer

**Indexes — what exists (verified in `core/database.py` and the module index files) and covers every Stage 0–1 read; none to add:**

| Need | Existing index |
|---|---|
| Earned by center + period | `bookings (service_center_id, status, closed_at)` database.py:789; `(status, closed_at)` :746; `(service_center_id, created_at)` :288 |
| Received / collections by center + scheduled day | `bookings (service_center_id, status, scheduled_date)` :752 |
| One booking's side tables | `wallet_transactions.booking_id` :563 · `customer_wallet_ledger.booking_id` (sparse) :669 · `customer_paybacks.booking_id` :676 · `payment_orders.booking_id` / `booking_ids` (sparse) :607–608 · `booking_adjustments (booking_id, seq)` :680 and unique `key` :679 |
| Payroll | `payroll_ledger (booking_id, kind)` payroll_repository.py:45 · `payroll_settlements (captain_id, booking_id)` :65 · `payroll_invoices lines.booking_id` :61 · `captain_cash_receipts allocations.booking_id` :72 · `bookings (commission_captain_id, completed_at)` partial :48 |
| Franchise | `franchise_ledger booking_id` (sparse) franchise_service.py:910 |
| Plan sales | `payment_orders (purpose, status, created_at)` :596; `society_payments (service_center_id, created_at)` society_repository.py:51 |

Stage 2 (event ledger) would add `(center_id, ist_day, kind)` and `(captain_id, ist_day)` on the grown `booking_adjustments` — **not needed before then**.

**Aggregation shape.** Every revenue screen is one `$group` pass with `$cond` buckets over a window (`PaymentService._COLLECTION_GROUP` payment_service.py:2689, `KpiService._window_totals` kpi_service.py:237). Move the *bucket expressions* (earned / received / due / discount / tip) into **one builder** in `revenue_ledger.py` and have the 9 "earned" pipelines, the collections group and the discounts report import it — same output, one definition. Keep the `_window_match` shape (rooted `$or`, predicates repeated per branch — measured at 100k bookings, kpi_service.py:197–214).

**Caching / invalidation.** Pattern to reuse: the 3-second in-process cache with a per-key `asyncio.Lock` in `FinanceService._bookings_earning` (finance_service.py:340–368), which already collapses simultaneous polls. TTL-only is fine (3–15 s); `finance_service.clear_cache` (:70) has **no production caller**, so do not rely on write-time invalidation in Stage 0–1. Never cache per-booking checks.

**Hot-path write cost.** Today a money write ≈ 1 guarded `find_one_and_update` on the booking + (optional) 1 customer-wallet post + 1 adjustment insert + payroll sync (2–4 reads/writes) + 1 broadcast. Replacing hand-written derivations by one pure `derive()` adds **0 queries**; Stage 0–1 must **not** add an aggregation, a second collection write or a lock to this path.

**Concurrency.** Keep the existing optimistic guards (`money_rev`, guard-on-read `find_one_and_update`, `StaleBooking`) and `in_transaction`; no cross-booking lock; a multi-car visit updates its cars in order inside one transaction (as `set_discount` does today).

**Load test.** The harness is **not in HEAD** (`scripts/loadtest/` holds only a stale `__pycache__`); it is recoverable from git: `git show c92a402:scripts/loadtest/{README.md,locustfile.py,cpu_per_request.py,seed_local.py}` (or start from `app/scripts/smoke_test_http_ws.py`). Scenarios before any screen switches to the reader: (a) 50 concurrent admin booking-list pages with `money_flags`; (b) 20 captains collecting cash on distinct bookings + 5 simultaneous discounts on the *same* booking (exactly one wins, the rest `StaleBooking`); (c) 30 admin tabs polling Finance + Analytics each second (cache hit ≥ 90 %); (d) a Razorpay webhook replay storm (idempotent). Report p95 and Mongo ops/s; run on the local docker Mongo only.

### 5.6 Stage 0–1 work breakdown (each task independently testable and deployable)

Sizes: S ≤ 2 d, M ≈ 3–4 d, L ≈ 1 wk. "Owner group" = the files one worker owns for that task; tasks in the **same** group must be sequential, different groups can run in parallel.

| ID | Task | Files (owner group) | Size | Depends on | Existing tests that protect it |
|---|---|---|---|---|---|
| S0.1 | `money_invariants.py`: D1–D11 as pure functions over a booking doc (+ X1–X9 over preloaded rows) returning `[{code, severity, expected, found}]` | new file only → **G-INV** | S | — | new `test_money_invariants.py`; reuses `test_revenue_reconciliation.py` fixtures |
| S0.2 | Cross-screen agreement test (seeded random scenarios through the REAL service methods; assert Analytics, Finance, Collections, payroll cash, discounts report, booking view, WhatsApp total agree under the named bases) — failures are listed as xfail with the cause | tests only → **G-INV** | M | S0.1 | extends `test_revenue_reconciliation.py` (14 tests), `test_scale_parity.py`, `test_discounts_never_wallet.py` |
| S0.3 | Read-only **Money Health** report (D-checks over a 30-day window, cached 60 s) added to Part K's panel | `captain_cash_reconcile_service.py`, `payroll_routes.py`, payroll captain page (frontend) → **G-RECON** | M | S0.1 | `test_captain_cash_reconcile_admin.py`, `test_captain_due_refresh.py` |
| S0.4 | **Money Check chip** in Admin → Bookings: `money_flags` on the list (D-checks, 0 queries) + `GET /bookings/{id}/money-check` (D+X) + drawer section | a small function called at the end of `_enrich_bookings` (booking_service.py:5072 — add-only edit, one hunk), `booking_routes.py`, `BookingDetailDrawer.tsx`, `AdminBookingsPage` → **G-BOOKVIEW** | M | S0.1 | `test_bookedit_*`, `test_feat_booking_money.py`, `test_scale_parity.py` (response keys: add the new key to its ignore list) |
| S0.5 | **Legacy Correction** per check + payroll-done detection ("Needs Your Decision") — extend `CaptainCashReconcileService.apply` with the D1/D2/D4/D9/D11 fixers and the guard; `money_ack` marker | `captain_cash_reconcile_service.py` (**after S0.3 — same file**) → **G-RECON** | M | S0.3, S0.4 | `test_captain_cash_reconcile_admin.py`, `test_payroll_commission.py`, `test_payroll_invoices.py` |
| S1.0 | **Payroll guard** in `PayrollService.sync_commission`: no automatic delta for a payroll-done booking; keep `commission_paid_target_paise` current | `payroll_commission.py`, `payroll_hooks.py` → **G-PAYROLL** | S | — | `test_payroll_commission.py`, `test_payroll_invoices.py`, `test_payroll_cash_marks.py`, `test_payroll_integration.py` |
| S1.1 | One pure **`derive(booking) → derived fields`** (paid, split, due, status, captain cash held, platform earning, discount parts) in `booking_money.py`, with an old-vs-new parity test on every S0.2 scenario (identical numbers) | `booking_money.py` → **G-MONEYCORE** | M | S0.1 | `test_feat_booking_money.py`, `test_feat_money2_*.py`, `test_wallet_atomicity.py` |
| S1.2 | `MoneyService.commit(intent)` wrapper: apply `derive`, then the post-write obligations inside the transaction (captain-wallet settle, payroll hook, broadcast, `void_open_links`) — **no behaviour change** | `money_service.py` → **G-MONEYCORE** | M | S1.1 | all money suites (498 tests run for Part M) |
| S1.3 | Move the **simple direct writers** onto `derive`: logged create (booking_service.py:1387–1407) + `_apply_logged_discount` (:2776) + `_redue_after_delete` (:9836) + `_reclaim_charges` (:9865) | `booking_service.py` (**hunks 1387–1407, 2776–2815, 9836–9895 only**) → **G-BOOKINGSVC** | M | S1.2 | `test_manager_done_jobs.py`, `test_feat_followup_money.py`, `test_bookedit_flows.py` |
| S1.4 | **Tips**: one `record_tip` intent used by `_record_tip` and by admin edit (delete the duplicate bucket logic) | `booking_service.py` (:9228–9335) **after S1.3** and `booking_admin_edit_service.py` (:1056–1100) → **G-BOOKINGSVC** + **G-ADJUST** | M | S1.2 | `test_feat_money2_tips.py`, `test_tip_on_captain_jobs.py`, `test_bookedit_admin.py` |
| S1.5 | **Discounts**: extract the shared per-car update from `set_discount` / `captain_discount` (−~45 duplicated lines) and route admin edit `_money` through it | `booking_adjust_service.py`, `booking_admin_edit_service.py` → **G-ADJUST** | M | S1.2 | `test_discounts_never_wallet.py` (26), `test_bookedit_discount.py`, `test_captain_onspot_discount.py`, `test_whole_rupee_discounts.py` |
| S1.6 | **Cancellation-charge waiver**: replace `_lower_carriers` (:476–550) by `on_price_change` (removes the second copy of "surplus → wallet") | `customer_charge_service.py` → **G-CHARGES** | M | S1.2 | `test_fix_coreb_charges.py`, `test_feat_followup_charges.py`, `test_wallet_atomicity.py` |
| S1.7 | **One report builder** (earned / received / due / discount / tip buckets) in `revenue_ledger.py`; KPI, manager dashboard, collections, discounts report import it — same output | `revenue_ledger.py`, `kpi_service.py`, `manager_dashboard_service.py`, `payment_service.py` (collections group only), `discount_report_service.py` → **G-REPORTS** | L | S0.2 | `test_kpis.py`, `test_kpi_explorer.py`, `test_revenue_reconciliation.py`, `test_plan_discount_finance.py`, `test_fix_coord_collections.py`, `test_scale_parity.py` |
| S1.8 | **Plan reader**: one `plan_money(period, center)` over `payment_orders` + `society_payments`, used by the 6 plan readers | `revenue_ledger.py` (**after S1.7**), `subscription_service.py:2700–2760`, `society_service.py:296` → **G-REPORTS** | M | S1.7 | `test_plan_discount_finance.py`, `test_feat_plans2_refund.py`, `test_society_plans.py`, `test_feat_small_plan_net.py` |
| S1.9 | **Frontend**: delete the TS `discountableRupees` copy (API sends `discountable`), captain Earnings "cash held" from `captain_cash_collected − returned`, `visitDue` fallback removed, bot link text uses `amount_due` (whatsapp_bot_service.py:3540) | `bookingActions.ts`, `CaptainEarningsPage.tsx`, `money.ts`, `DiscountDialog.tsx`, bot hunk → **G-FRONT** (+ 1 bot hunk, **one** worker) | M | S1.5 | `tsc --noEmit`, `test_bot_*`, `test_booking_centralization.py` |
| S1.10 | **Guard test**: allow-list of the only files that may write derived money keys (grep test) — added last, once S1.3–S1.6 land | tests only → **G-INV** | S | S1.3–S1.6 | new `test_no_direct_money_writes.py`; `test_deploy_never_overwrites.py` unchanged (no new collection) |

**Conflict matrix (who may work in parallel).** Parallel-safe sets: `{S0.1, S0.2}` ‖ `{S0.3→S0.5}` ‖ `{S0.4}` ‖ `{S1.0}`; later `{S1.1→S1.2}` ‖ `{S1.5}` ‖ `{S1.6}` ‖ `{S1.7→S1.8}` ‖ `{S1.9}`. **Never parallel:** two tasks touching `booking_service.py` (S0.4's one hunk, S1.3, S1.4) — give them to **one** worker in the order S0.4 → S1.3 → S1.4; two tasks touching `money_service.py` (S1.2 only); two tasks touching `captain_cash_reconcile_service.py` (S0.3 → S0.5). S1.2 needs S1.1; S1.3–S1.6 need S1.2. Stage 2 (event dual-write) starts only after S1.10 is green.

**Release grouping.** Release 1 = S0.1–S0.5 + S1.0 (read-only checks, Money Check chip, Legacy Correction, payroll guard — no stored shape change). Release 2 = S1.1–S1.6. Release 3 = S1.7–S1.10. Each release ends with the full suite + the load test of §5.5.

### 5.7 Divergences found while inventorying (not fixed in this part)

| # | What | Where | Why it matters |
|---|---|---|---|
| D1 | `_lower_carriers` lowers `amount_paid` for a part-paid carrier but leaves `paid_cash/paid_online` | customer_charge_service.py:521–523 | the same drift class as the ₹76 (Finance counts more than the booking received) after a waived cancellation charge |
| D2 | logged create and `_apply_logged_discount` write `amount_paid/amount_due/paid_*` directly, no `money_rev` bump | booking_service.py:1404–1407, :2808–2810 | unguarded against a concurrent write; bypasses `MoneyService` |
| D3 | captain Earnings shows "cash held" as Σ `total_amount` of cash jobs | frontend/src/pages/captain/CaptainEarningsPage.tsx:89 | different number from the manager's Take Cash (`captain_cash_collected − captain_cash_returned`, payroll_cash.py:173) |
| D4 | WhatsApp pay-link text says the link charges Σ `total_amount` | whatsapp_bot_service.py:3540 vs payment_service.py:2489–2491 (link = Σ `amount_due`) | wrong amount in the message for a part-paid / wallet-applied visit |
| D5 | commission sync posts a delta row on any money change, even for a paid/invoiced booking (no guard found in `_sync_in`) | payroll_commission.py:134–148 | conflicts with "paid payroll is never touched" |
| D6 | `_bill_view` re-prices lines from the live catalogue and absorbs the gap in an "adjustment" row | booking_service.py:4999–5040 | price lines are not stored; bills can show a row that is not a real charge |
| D7 | cap rule for a manager discount exists in Python and in TypeScript | booking_adjust_service.py:122 vs bookingActions.ts:64 | can drift; the server is the only authority |
| D8 | three formulas for "amount due", two for "received (legacy fallback)" | booking_money.py:87, payment_service.py:2681, money.ts:70; `received_by_method` money_service.py:54 vs `_LEGACY_CASH/_ONLINE` | legacy bookings can read differently in Python and in aggregations |
| D9 | `scripts/loadtest/` is missing from HEAD (only `__pycache__`) | repo | no load harness to protect the "no lag" requirement; recover from `c92a402` |
| D10 | shop money is not in Finance/Analytics; KPI "plan revenue" mixes sale cash (`payment_orders`) with "plan wash value consumed" (`subscription_revenue`, kpi_service.py:258) under similar words | finance_service.py, kpi_service.py | labels, not bugs — but the same word means two numbers |
| D11 | `finance_service.clear_cache` has no production caller | finance_service.py:70 | caches rely on a 3 s TTL only (acceptable; do not assume write-time invalidation) |

### 5.8 What still needs the founder (everything else is answered)

1. **`money_ack` marker** (one embedded key on a booking so "leave payroll as it is" is remembered): OK to add in Release 1, or wait for Stage 2? *(No new table either way.)*
2. **Payroll guard changes today's behaviour** for new edits too (a discount after the captain was paid will no longer auto-post a correcting payroll row): confirm — S1.0 implements the founder rule "paid payroll is never touched" for *all* paths, not only Legacy Corrections.
3. **Shop money** stays out of Finance/Analytics until you ask (it has its own complete document; a reader can be added later).

---

## 6. Final Design (12-21) — bookings + payroll + the edges (after the three analyses)

Inputs: §1–§5 above; `money_invariants.py` + `test_money_agreement.py` (12 strict xfails = worklist, §6.7); the payroll analysis (S1–S11, Q1–Q13, D1–D15); the "everything else" audit (PL/RZ/CW/CP/FN/FR/SH findings, ACID register A1–A12).
**Reports for this section live in the session scratchpad; their findings are folded in here, nothing is lost.**

### 6.1 The one rule (founder, restated)
A money number is changed by **one writer**, shown by **one reader**; every other table is a **record** that the writer fills in the same transaction and nobody edits by hand. Every change is a dated, signed, actor-stamped, **append-only event**, so history is the data. Each intent is **one ACID transaction**; each fact lives in **one place** (normalised); anything derived is **computed**, or cached only by the writer.

### 6.2 Layers (no new collection)
| Layer | What | Where | Rule |
|---|---|---|---|
| L1 Intent API (the only writer) | `create_charges, reprice, apply_discount, record_payment, correct_payment, record_tip, share_tip, hand_over_cash, cancel, refund_manual, reverse, legacy_correct, ack` | `MoneyService` (grown; today's `settle_after_discount`, `on_price_change`, `apply_payment`, `settle_captain_wallet` are its first intents) | a grep test forbids any other module writing a derived money key |
| L2 Event log (history) | `booking_adjustments` grown into the event log: paise ints, `kind`, `corr`, `ist_day`, `actor`, `detail`, `reverses` | existing collection, unique `key`, `(booking_id, seq)` | append-only; corrections are new events; never edited/deleted |
| L3 Cache (fast reads) | flat booking fields (today) + one embedded `money` sub-document (later) | `bookings` | written only by `derive()` inside the writer; same numbers as today |
| L4 Consequences (same transaction) | customer wallet post, captain wallet settle, commission/franchise **difference** evaluation, `void_open_links`, event append | wallet / payroll / franchise services called *by the writer* | all inside `in_transaction`; broadcast + WhatsApp + notifications run **after commit** and may only fail soft |
| L5 One reader | `money_ledger.py` (+ `revenue_ledger.py` builders) | screens import only this | Stage 4 (shadow compare first); until then every screen keeps its reader and the agreement test pins equality |

Transaction contract (ACID): one Mongo transaction per intent = `booking guarded update (money_rev)` + `event insert (unique key)` + `wallet/payroll/franchise postings` (+ `audit` entry, closing gap A5/Q11). Idempotency: the event `key` is derived from *what the user did* (corr), not from a revision guess. A replay is a no-op, never an error. Anything that previously ran "post-commit, logged only" and moves money (A10 consumption restore, A2 `_resync_pay`, A1 logged-job postings) moves **into** the transaction.

### 6.3 Payroll design (settles payroll decisions D1–D15)
Payroll's ledger is already event-sourced and sound. The design changes only its **edge to the booking**:
1. **Payroll state is derived, one reader.** `payroll_done_map(bookings)` (≤3 batched `$in` queries): booking-done = positive net `payroll_settlements` for (captain, booking) OR a line on a paid/issued invoice OR `commission_settled_by>0`. Salary-month-done = a *paid* salary invoice for the month. (D1)
2. **Frozen portion = settled amount.** On a money change the engine computes `target` (from `commission_base_paise`, same formula) and `posted = Σ ledger rows`. Anything **above what is settled** keeps syncing automatically as today (so part-settled bookings are not stuck); the **settled portion is never touched**. If `target < settled` or the booking's captain changed, nothing posts: it becomes a **Payroll Difference** item = `target − posted`, per captain, with the booking event (`corr`) that caused it. (D2/D5)
3. **Admin acts, never silently.** *Add Dated Entry* posts ONE plain `commission` row dated today with `adjustment_kind:"dated_correction"`, `corr`, `base_paise`, `rate`, reason; amount computed from **ledger Σ vs target** (not from two stored booking fields); key `pcorr:{booking}:{captain}:{corr}`; moves `commission_posted_paise` to target in the same transaction; the captain gets a notification only when posted; the next commission invoice carries it as the existing "revised" line (no new invoice mechanics). *Leave Payroll As It Is* = `ack`. (D3)
4. **`money_ack` (release 1, one embedded key, no table):** `bookings.money_ack.{payroll|cash|...} = {by, at, posted_paise, target_paise, reason}`; stale automatically if the pair changes; ALSO appended as an event (`kind: "ack"`, amount 0) so the accountant can total what the business absorbed. Never changes a number. (D4)
5. **Hand entries and periods:** paid-invoice guard on hand-entry edit/delete (bonus/deduction/allowance on a paid salary invoice; `commission_adjust` on a settled booking) → refused with "Add A New Dated Entry Instead"; `finalize_month` never writes into a month whose salary invoice is paid (posts dated today, `period` kept); tip share on commission captains gets the same guard (S7). (D6/D7/D8-lite; full "Month Closed" button deferred.)
6. **Traceability fields on every new payroll row:** `corr`, `base_paise`, `rate_percent`, `mode`, `rule`, `event_day` (booking completion IST day; `entry_date` stays posting day). Earned-by-month for commission reads `event_day`. (D11/D12)
7. **Truth stores:** posted = Σ ledger rows; settled = Σ settlements; the booking copies stay as caches + compare-and-set guards; `/payroll/reconcile` gains per-booking posted-vs-Σ and settled-vs-Σ checks (D10).
8. **Precision:** one shared half-up helper for commission and franchise (R2); `split_by_weight` redistributes capped excess (R1); Cash Held shown from the booking fields everywhere, wallet float only as a labelled check (Q10).
9. **Policy defaults chosen (reversible, flagged for the founder in §6.8):** a refund/`refund_due` of a performed paid wash becomes a *Payroll Difference* item, not an automatic reversal; late penalties unchanged; captain on-site discount still reduces his commission (`manager_discount ⊇ captain_discount`, pinned by D7); "Mark Paid" unchanged (a payment reference is a later item); **franchise partner money is NOT frozen yet** — founder decision (§6.8).

### 6.4 Booking-money design (settles §5.7 D1–D11 + xfails)
- **Derivation in one pure function** `derive(booking)` (paid, split, due, status, captain cash held, platform earning, discount parts) in `booking_money.py`; `MoneyService.commit(intent)` applies it and the consequences; the 70 write-style lines in 26 files become intent calls. Parity test: old vs new produce identical numbers on every agreement scenario.
- **xfail fixes:** C1 — an after-payment discount is cut from the non-tip part of `paid_cash` first (the cash tip bucket is protected). C4 — admin-edit price raise + later removal never credits a discount share to the wallet (shared helper). D1/D2 — `_lower_carriers` replaced by `on_price_change`; logged create and `_apply_logged_discount` go through MoneyService (guarded, `money_rev` bump). D4b — bot cash messages state `amount_due`. **C2 (discount after cash was handed in)** — *no number moves*; the reconcile gets a named line **"Discount Given After Cash Was Handed In"**, so Earned → Received has no unexplained remainder (founder rule: cash handed in is never rewritten).
- **Rounding:** all invariant/agreement maths in integer paise; one half-up helper; float rupees only at API/display edges.

### 6.5 Edges found in the audit (ACID + report fixes, by stage)
- **Transaction wraps, no behaviour change:** A1/A2 wallet (`_atomic_balance_change`, `review_withdrawal`) → `in_transaction`; A6 duplicate payment → replay the keyed wallet post; A7 refund webhook → effects first/idempotent, marker last; A9 coupon counters + row in one transaction; A3/A4/A5/A8 plan sale, autopay renewal, society activation, born-complete subscription insert → revenue row + pass in one transaction (copy `FranchiseService.post_settlement`); A10 consumption restore inside the cancel/delete transaction; A11 shop refund intent-first.
- **Report fixes:** PL1 KPI/manager dashboard plan sales net of `refunded_amount_paise` (one plan reader, S1.8); FN1 Finance entry when a captain wallet withdrawal is paid + labelled "not a bank balance" until gateway/refund lines exist; FN2 "Received At Gateway, Not Applied" total + uncapped count; RZ3 refunded bookings leave Received; PL2/PL7 wallet refunds of custom-plan cars and society refunds reduce plan sales; CP2 coupon total limit enforced at plan sale (reserve first); balance-vs-ledger health checks for both wallets (read-only, in Money Health).
- Deferred (need a founder decision or are cosmetic): SH1 shop revenue definition, FR1/FR2/T4 franchise freeze + statement bases, Q7 payroll-payable line in Finance.

### 6.6 Stages (updated; each ends with the full suite)
| # | What | Notes |
|---|---|---|
| 0 | invariants + agreement test (DONE) → Money Check chip, Money Health, Legacy Correction, `money_ack`, payroll Difference queue UI | read-only except explicit admin fixes; reference = booking's own received amount; payroll-paid guard |
| 1 | payroll edge freeze + traceability; transaction wraps; `derive` + `commit(intent)`; move writers one file group at a time; report builder + plan reader; guard test | no number changes except the named xfails |
| 2 | **Event dual-write**: events appended in the same transaction as the flat-field write; flag `money_ledger_write` (admin-owned setting, **default off** in code); *lazy opening*: the first write on a booking without events first appends a `legacy_opening` event reproducing the stored numbers, then the delta events | parity test `reduce(events)==stored` on all agreement scenarios and legacy shapes |
| 3 | **Backfill + parity report**: admin-run (dry-run default, resumable by cursor, idempotent by key, never a boot task) writes `legacy_opening` for untouched bookings; **Parity Report** lists every booking where `reduce(events) ≠ stored` with the broken check + likely cause; **admin approves each fix** (one by one or Fix Selected); each fix = dated `legacy_correction` event + history row + audit entry; payroll-done bookings → "Needs Your Decision" | UI under Admin → Finance → Money Health |
| 4 | readers switch (shadow compare a week per screen) — **not in this round** | needs a week of clean stage-2/3 data |
| 5 | retire flat keys / arrays — later | |

### 6.7 Test worklist already pinned (strict xfails in `tests/test_money_agreement.py`)
C1 cash tip eaten by a discount (seeds 101, 777) · C2 unnamed surplus after hand-in (4242, 9001) · C4 discount share to wallet after a removed service · D1 `_lower_carriers` split drift · D2 logged-job discount unguarded · D4b bot cash message shows bill not due. The fixing worker removes the xfail mark (strict ⇒ the test fails until the mark is removed — the proof it was fixed).

### 6.8 Founder decisions still open (defaults chosen above so work is not blocked)
1. Franchise partner share after a settlement: freeze via `settled_through_day` (recommended) or keep as a running balance — **not implemented until you decide**.
2. Confirm the policy defaults in §6.3(9): refund of a performed paid wash → queue item (not auto-reversal); recoveries still netted on the next invoice; "Mark Paid" with a payment reference later.
3. C2: confirm "no number moves, named line only".
4. `money_ledger_write` stays **off** until you switch it on after the deploy, once Money Health shows clean.

---

## 7. How To Review Old Bookings (founder steps, stage 3 — 12-21)

Nothing here runs by itself. Nothing is fixed without your click. No number changes until you approve it.

1. **Turn Money History On** — Admin → Finance → Money Health → Health → "Money History: Off → Turn On". From now on every money change writes a dated line next to today's numbers. (Deploys never write it.)
2. **Preview** — Money Health → **Needs Review** → "Open Older Bookings' Money History" → **Preview**. It shows how many bookings exist, how many already have a history, how many will be opened, and a few samples. It writes nothing.
3. **Run Backfill** — press **Run Backfill**. It opens the older bookings in small slices (200 at a time, each in its own transaction) with ONE opening line holding the numbers each booking already has. Pause any time; it remembers its place. Running it twice is safe. (Terminal alternative: `cd backend && .venv/bin/python -m app.scripts.backfill_money_events` — a dry run by default; `--apply` is local-only unless `--allow-remote`.)
4. **Review Bookings** — pick the window (Last 90 Days / Last 30 Days / All Bookings) and press **Review Bookings**. It marks every booking whose money does not add up; it changes nothing else. Admin Bookings now also has a **Money → Needs Money Review** filter and the existing money chip on the rows.
5. **Needs Review** — each flagged booking shows: what is wrong, **one plain suggested fix**, the numbers *now → suggested*, and the action:
   - **Approve Fix** (the booking can be corrected to its own received amount — e.g. *"Captain cash held shows ₹1,809 but the customer paid ₹1,800 — lower the captain's held cash to ₹1,800."*). One at a time, or tick several and **Fix Selected** — every ticked row is re-read and re-checked at its own click; a row that is no longer wrong says "Already Correct".
   - **Needs Your Decision** (received above the bill, online money above received, cash already handed in …) — **Leave As It Is** (remembered with your name, comes back only if the numbers move) or open the booking to refund.
   - **Payroll Already Paid** — *"Needs Your Decision: Payroll Already Paid — Add A New Dated Entry?"* with posted ₹X, correct ₹Y, difference ₹Z: **Add Dated Entry** (one new entry dated today; nothing already paid is rewritten) or **Leave Payroll As It Is**.
6. A fix changes only the money FIELDS it names (captain held cash, cash/online split, amount due, tip bucket, captain wallet posting). It never touches the customer's wallet, the bill, the discounts report or paid payroll; each fix leaves a history line and an audit entry with your name, and the booking's "needs review" marker clears.

Design notes: the backfill and the review are ADMIN ONLY (`require_admin`); the review marker `money_review {codes, status, at}` is a cache written only by the review/fix code (never feeds a number, never bumps `money_rev`, hidden from customers and captains; partial index `money_review_v1`); the history ("opening" + later events) is the same `booking_adjustments` collection (no new table); the backfill's place is the admin-owned setting `money_backfill_state`.

### 7.1 Known Limits (12-21, after the independent review)
- **Run the backfill BEFORE turning Money History on.** The first money change on an old booking that has no history lines is not a line of its own: the booking is opened at its numbers *after* that change. Opening every old booking first (Needs Review → Backfill) removes the window.
- **Two boot tasks still write at boot (pre-existing):** `backfill_booking_money` (fills missing booking money fields) and `migrate_open_charges_to_wallet` (posts wallet debits for old open cancellation charges). Neither writes history lines. Confirm the open-charges count is 0, then remove the second one from boot.
- **Commission rounding** is now one shared Decimal half-up rule (commission and franchise share). A rare old booking whose percentage sat exactly on a float boundary can show a 1-paisa Payroll Difference on its next resync.
- **The 'Needs Money Review' filter is as of the last scan** (a marker written by the review scan and by each fix); a booking that breaks after the scan appears after the next scan.

---

## 8. Release Design (12-22): every money module on the one writer / one reader, KPIs, tax, retention

Inputs (full reports in `docs/audits/`): `2026-12-22-money-audit-modules.md` (plans, society, combos, shop, plan-wash pay, tax), `…-money-audit-labels.md` (39 wording/flow findings + glossary), `…-kpi-audit.md` (KPIs, center profit, pricing ownership), `…-collections-audit.md` (120 collections, retention). Principle unchanged (§6.1): tables stay separate; ONE intent writes them in one transaction and appends ONE keyed event; ONE reader shows each figure; derived copies are caches.

### 8.1 Target
- **Entity-generic events:** `booking_adjustments` ledger events gain `entity_type` (`booking|plan_sale|society_payment|shop_order|refund|captain_pay`) + `entity_id`; bookings keep `booking_id`. No table merged.
- **Intents per domain (each = one transaction: domain tables + event + wallet/payroll consequences; keyed, replay = no-op):** `PlanMoney.sell / refund / cancel`, `PlanMoney.consume` (inside the booking transaction), `SocietyMoney.sell / refund / mark_washed`, `ShopMoney.place / capture / cod_remit / refund`, `RefundMoney.record` (manual refund ⇒ Finance debit tagged to the center + negative received on the entity), `CaptainPay.accrue` (plan wash, society wash, combo), `TaxMoney.stamp`.
- **One reader `finance_picture.py`:** Earned, Money Received, Dues (receivable), Payable (captain pay accrued-unpaid, captain wallet balances, franchise owed, refunds due, customer-wallet liability as information), Plan Wash Cost, Shop (own line, ex-tax, net of refunds), Center Profit, Monthly Tax Report. Finance, Analytics/KPI, manager dashboard, Collections, payroll pages import it (via `report_buckets` / `plan_money`) — no screen has its own formula.
- **Date basis:** plan/society sales by `paid_at` (not `created_at`); bookings earned by completed IST day; received by the day received; payroll by `event_day`.
- **Center attribution everywhere:** manual finance entries require a Center (or "Head Office"); plan sale revenue is recognised per wash on the booking that used it (price ÷ washes) — plan cash stays "Plan Sales" at sale; "Unused Plan Washes" (deferred value) is shown as information.

### 8.2 Decisions taken (defaults — reversible by the founder)
1. GST: tax-ready, rate 0 until a GSTIN is saved; SAC 998714; prices tax-inclusive; one company GSTIN setting; tax block stored at sale (taxable value, rate, tax, SAC/HSN, GSTIN) on bookings, plan/society sales and shop orders; monthly tax report by center. 2. Plan sales: cash at sale (Plan Sales), washes used / unused shown as information; wash revenue per use for center profit. 3. Plan-wash captain pay: admin default per service (and city) + manager override at Mark As Done ("Pay For This Plan Wash (₹)"); accrues the same day → Payable → paid via payroll. 4. Society wash pay: per-wash amount accrued when the captain marks washed; salary captains ₹0. 5. Combo captain fee: optional fee on the combo, else sum of component fees capped at the price. 6. Franchise freeze: NOT built (founder decision pending). 7. Shop money in Finance as its own line. 8. Manual refunds create a center-tagged Finance debit. 9. Gateway fees = monthly manual debit. 10. Customer-wallet liability shown as payable information. 11. Managers do not see profit by default; shared costs unallocated; a City selector beside the Center selector.

### 8.3 Build order (conflict-free groups; `payment_service.py` and `booking_service.py` belong to one worker at a time)
Wave 1 (parallel): **L** labels/flows (frontend + i18n, AU2) · **R** retention (AU4) · **K** KPI fixes + center-scoped authorization + pricing ownership (AU3 K1/K3/K7) · **F** `finance_picture.py`, entity-generic events, `RefundMoney`, manual-entry center tag, `paid_at` basis, shop line, payable lines.
Wave 2: **P** plan/society/combo intents + consumption inside the booking transaction · **C** `CaptainPay` (plan-wash, society, combo pay; Plan Wash Cost line).
Wave 3: **T** tax stamp + monthly report · **KP** center profit backend · **UI** admin/manager dashboards, Finance page (Earned vs Received and Profit bridges in dropdowns), tax report page, plan-wash pay field.
Wave 4: full suite, independent review, fixes, docs, deploy.

### 8.4 Retention (ephemeral only; money/tax records are never auto-deleted)
Per `collections-audit`: notifications 30 d unread / 1 d read, `notification_claims` 14 d, `whatsapp_queue` 14 d, dedup 7 d, outbox/inbox 180 d, campaign recipients 120 d, `sms_outbox` 30 d, captain locations 14 d, `slot_holds` 1 d safety TTL, past `slot_capacity/daily_capacity` > 120 d, never-paid `payment_orders` > 90 d, untouched `shop_carts` 60 d, `site_visits` 760 d, uploaded photos 400 d (files first). Audit logs: non-money 2 y, money/payroll/refund 8 y. KYC: 5 y after leaving (founder to confirm with the accountant). Drop dead: `image_webp_migration`, `sms_outbox` writer, `geo_overrides` later; cap city price backups at 5. A test forbids any rule from touching a money collection; boot/deploy never delete.
