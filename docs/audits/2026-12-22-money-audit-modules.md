# Money audit — every module outside booking-core (AU1, read-only, 12-22)

Facts below are from reading the code in the working tree (paths are `backend/app/...`). Nothing was run against production.
Legend: TXN = one Mongo transaction · KEY = unique idempotency key · EVT = writes `money_events` (today ONLY bookings do) · R = who reads it.

## 0. The one-paragraph truth
`MoneyService.commit` + `money_events` + `report_buckets` + `payroll_difference` cover **bookings**. Every other domain keeps its own
ledger row and its own reader: plan sales live in `payment_orders` (one row, refunds edit the same row in place), society money in
`society_payments`, shop money in `shop_orders` (embedded `payment`), captain pay in `payroll_ledger` / `wallet_transactions`, partner
share in `franchise_ledger`, manual money in `finance_entries`. **No domain except bookings writes a money event, and Finance
reads only three of them** (bookings, plan/society sales, manual entries). Missing from Finance entirely: shop, accrued captain pay
(plan wash, commission, salary), customer-wallet liability, captain cash float, franchise owed (info only), refunds settled by hand,
tax. That is why "the count is not the same everywhere" will return the moment a non-booking module is touched.

## 1. Fixed subscription plans (`user_subscriptions`, `payment_orders` purpose=subscription)
Write paths
- Online checkout: `payment_service.py:646 _subscription_order` → order row; paid via `verify_payment :727` / webhook → `_activate_order_subscription :921` → `subscription_service._create_subscription :1140` (born with `amount_paid, payment_method, purchased_price` via `_plan_money_fields :970`, order stamped with `subscription_id` in the SAME txn by `_link_order_to_pass :985`). TXN ✔ KEY ✔ (order id) EVT ✘.
- Manager cash sale: `_grant_cash_subscription payment_service.py:4281` → pass + ledger row `_id=subcash_<pass>` in one txn ✔ KEY ✔ EVT ✘. Coupon spend AFTER the txn (`_spend_plan_coupon :4303`, failure only stamped) ✘.
- Manager link / autopay: `_create_manager_subscription_link :4182`, `_activate_linked_subscription :3920`, `_apply_autopay_cycle :1434` (cycle row `cycle_<mandate>_<n>`, one txn per cycle ✔), `sync_autopay_renewals :1493`.
- Refund: `record_refund :3062` → `_apply_refund :3108` edits `payment_orders.refunded_amount_paise` in place (not append-only). Cancel: `subscription_service.cancel :2366` flips status and cancels the mandate — **writes no money at all** (no refund, no pro-rata, no event). Upgrade `:2249` is free, no money row. `extend_pass :1337` (admin) no money row.
Readers
- Finance plan sales and KPI plan revenue and manager dashboard: `report_buckets.plan_money` (kept = gross − refunded) ✔ one reader. Per-center: `center_orders` joins `user_subscriptions.service_center_id` (self-serve purchases carry none → resolved through the customer's bookings, `subscription_service.py` comment at `_create_subscription`) ⇒ **center attribution of self-serve plan sales is a guess**.
- Window is `payment_orders.created_at` (`plan_order_match report_buckets.py:194`), **not `paid_at`**: a link created 30 Nov 23:50 and paid 1 Dec counts in November.
Drift risks (numbers)
- ₹1,000 plan link minted 30 Nov, paid 1 Dec → November revenue/GST month wrong by ₹1,000.
- Plan cancelled by customer after 1 of 4 washes: ₹0 refund, ₹0 event; any refund the admin gives is a hand-made Razorpay refund that updates `refunded_amount_paise` only if the webhook arrives.
- Coupon total-limit still a check not a reservation (CP2 residual).

## 2. Custom plans ("Build Your Plan", `custom_plans`, purpose=custom_plan)
- Sale: `custom_plan_service.activate_from_payment :1009` / `mark_cash_paid :951` (`payment_service.record_custom_plan_cash :3613`) → N passes via `_activate_cars :1078`, order row = ledger. Refund of one car: `refund_car :666` → TXN ✔ writes a **refund-due row** (founder rule), no money event; `custom_plan_refunds` (`subscription_service.py:742`) is the reader that subtracts "wallet refunded" from plan sales (`plan_money` `wallet_refunded_paise`).
- Same in-place order row, same `created_at` dating, same center join. Price per car and discount tier live on the cart (`custom_plans`), the order holds only the total ⇒ **per-car/per-service revenue split is not derivable from the ledger row** (needed for per-service tax rate).

## 3. Combo offers (`combo_offers`)
- A combo is a **catalogue object only** (`models/catalog.py:90`, `service_ids`, `price`, per-type and per-city prices). Selling one = a normal booking with `combo_id`; its money is the booking's `total_amount`. There is no combo money table, no event, no revenue-by-combo reader.
- Pricing: `booking_service` lines 919–936 (terms) and `_bill_view` re-price from the catalogue (D6 adjustment row).
- **Captain pay on a combo:** `calculate_split(subtotal, distance, primary_service)` with `primary_service = services[0]` (`booking_service.py:1260,1270`) — a 2–3 service combo pays ONE flat `captain_fee` of the first service (the combo model has no `captain_fee` field) and commission captains get a % of the combo price. Wash counts per service (KPI) count the component services once each; revenue per service is not split.
- Risk (numbers): "Exterior + Interior + Foam Wax" ₹899, first service `captain_fee` ₹60 → legacy captain credited ₹60 for three washes; platform_earning ₹839.

## 4. Society plans (`society_enrollments`, `society_payments`, passes in `user_subscriptions` with `society_id`, `society_attendance`)
Write paths
- Activate/renew: `society_service.activate :1633` / `renew :1898` → one txn: enrollment claim + passes + `society_payments` row (unique key) (P4 ✔, EVT ✘). Online order → `on_order_paid :2252`. Coupon: `_record_coupon :1119` outside the txn.
- Cancel: `cancel :2063` → `_flag_refunds :2138` (refund-due rows; no money event, no Finance debit).
- Extension: `extend_pass :2307` (no money).
- **Captain visits: `arrive :2563`, `set_washed :2604` write only `society_attendance.washed_vehicle_ids`.** They are NOT bookings: no commission, no captain wallet credit, no franchise share, no payroll row, no Finance line. Nothing in `payroll_*`, `wallet_service`, `money_service`, `franchise_service` mentions society (grep). Salary captains are paid by salary; a commission/per-job captain earns **₹0** for a society wash unless someone types a payroll adjustment.
- Premium add-on: `book_premium :2364` creates an ordinary booking (own money path ✔).
Readers: `report_buckets.society_money` (net of gateway refunds) ✔ used by Finance/KPI/Collections; per-society "revenue this month" on the societies list (`society_service.py:~1009`) still sums gross `society_payments` ✘ (known). Window = row `created_at` (application time) ✔.
Drift risk: a society of 40 cars × ₹600/month = ₹24,000 received, captain cost of ~120 washes invisible in every ledger.

## 5. Plan washes (a booking with `subscription_id`) — the end-to-end money story
1. **Sale** (day 0): customer pays ₹X (e.g. ₹1,396 for 4 washes). Row: `payment_orders` (`amount_paise=139600`, `base_amount_paise`, `discount_paise`) + pass `amount_paid`. Finance/KPI recognise **₹1,396 at the sale date** (cash basis, `plan_money.kept`). Center: join via pass.
2. **Wash booked** (day N): `plan_consumption` (validate) → booking insert → **`commit_consumption` AFTER the insert, not in the booking txn** (`booking_service.py:1535`, guarded `update_if` on `updated_at`); crash between ⇒ a covered wash never deducted (free wash). Restore on cancel/delete is now inside the txn (A10 ✔).
3. **Revenue for the wash:** `total_amount` = 0 + paid extras + distance; `discount_amount` holds the plan waiver (list value). Analytics "Earned" counts only `total_amount` (₹0), so no double count ✔. `kpi_service.py:229` `subscription_revenue` (list value consumed) is informational only.
4. **Captain pay — two rails, both opaque in Finance:**
   - *Legacy wallet captain:* `calculate_split` flat `captain_fee` (+ per-km travel pay) → `captain_earning` credited to `captain_wallets` through `settle_captain_wallet` at completion even for a ₹0 plan wash (`booking_service.py:1269-1278` comment "a ₹0 plan wash still pays the captain"); `platform_earning = total − captain_earning` goes **negative** (e.g. −₹60).
   - *Commission / payroll captain:* `payroll_commission._sync_in` (`payroll_commission.py:117–143`): `plan_base>0` ⇒ target = % of paid extras + `commission_plan_wash_paise`, which only a manager sets by hand (`set_booking_commission`); until then state=`pending` = "Commission Not Set" (`payroll_service.py:263`). Row type `rule="plan_wash"` in `payroll_ledger`. A payroll captain's `captain_earning` is still computed by the split but not paid (`pays_earning=False`, `booking_money.py:200`).
   - *"Manually add to the captain's wallet":* admin `wallet_service.admin_adjust` (CW) — a separate, un-linked write with no booking id.
5. **Franchise:** `franchise_service.sync_share` uses `commission_base_paise` which adds the plan waiver back ⇒ partner share is computed on the wash's list value although ₹0 was received at the wash (the cash came at sale).
6. **Where the captain's ₹Y appears in Finance:** nowhere until it is paid out: payroll invoice paid → `finance_entries` debit (category payroll, `source=payroll`, center tag ✔, `payroll_invoice_core.py:143`); legacy wallet withdrawal paid → debit `Captain Wallet Payout` (`wallet_service.py:339`). Accrued-but-unpaid cost (wallet credit, commission posted, pending "not set") is in **no** Finance figure.
Drift risks (numbers)
- 4-wash plan ₹1,396: revenue ₹1,396 on day 0; after 3 washes with a ₹175 plan-wash commission each, ₹525 cost accrued, Finance still shows full profit until the invoice is paid — overstated by ₹525 at month end.
- Pending ("not set") plan-wash commission is not payable and not accrued: understated cost = Σ unset washes × ₹ list/2.
- `commit_consumption` outside the txn (see 2).

## 6. Shop orders (`shop_orders`, `shop_products`, `shop_coupons`, stock moves)
- `shop_order_service.create :284` (stock + coupon + order = TXN ✔), Razorpay order after; `verify_payment :343`, `settle_from_webhook :376`, `_apply_paid :394`; cancel `:481`; refund `_refund :437` (intent-first claim ✔); COD: `payment.method=cod, status=cod_pending`, status progression via `set_status :584`, courier `shop_courier_service` / `delhivery_service`.
- **Money fields are embedded** (`total, subtotal, discount, shipping_fee, cod_fee, payment{...}`); no events, no ledger row; COD cash collected by the courier is never recorded as received (no remittance record).
- Reader: `sales(days) :790` sums `total` for `COUNTED = (confirmed, packed, shipped, delivered)` by `created_at` (not paid date), gross of refunds (partial refunds `payment.refund_amount` not netted), includes shipping + COD fee. Not in Finance, Analytics or any center view.
- **Tax:** the only module with tax: product `hsn_code`, `gst_rate` (percent included in the price), setting `gstin` (empty = plain invoice). `shop_invoice_service.build_invoice_data :64` computes taxable/CGST/SGST/IGST **at render time** from the order's line `gst_rate` (`_split(net, rate)`); the invoice number + `tax_mode` + seller details are frozen at first `ensure :104`. No stored tax totals ⇒ a monthly GST report needs a re-render of every invoice.
- Risks: ₹10,000 month of shop sales: ₹0 in Finance; refund of ₹500 on a shipped order: `sales()` still shows ₹500 revenue.

## 7. Coupons / credits
- Coupons (`coupons`, `coupon_usages`, `coupon_user_counters`): `coupon_service.record_usage :682` TXN ✔ KEY (`_id=coupon:booking`) ✔. The discount ₹ is **not stored on the usage row** (CP3) — the only record is the booking's `discount_amount`/`coupon_code`; plan sales store `discount_paise` on the order ✔; shop stores `coupon_discount` ✔; society stores discount on enrollment/payment.
- Cashback / referral / welcome credits: **do not exist as money** (only `referral_code` attribution on users). The customer wallet gets only `admin_credit`/`adjustment` (explicit) and restorations. No coupon liability.
- Discount report (`discount_report_service`) reads bookings + plan tiers only; shop and society coupons are not in it.

## 8. Customer wallet (`customer_wallets`, `customer_wallet_ledger`)
- Single poster `CustomerWalletService.post` (`customer_wallet_service.py`): KEY ✔ TXN ✔ credit policy ✔ (`RESTORING_KINDS`, `ADMIN_ONLY_KINDS`). Debits: booking payment, charges (`cancellation_charge`), payout. EVT ✘ (ledger row is the history). Reader: balance only; **no Finance liability line** (Σ balances = what the business owes customers). Health: `wallet_health.customer_wallet_drift` ✔.

## 9. Captain wallet + payroll (`captain_wallets`, `wallet_transactions`, `payroll_ledger`, `payroll_invoices`, `payroll_settlements`, `captain_cash_receipts`)
- Done in the payroll analysis: payroll ledger append-only paise ✔, difference/freeze ✔ (`payroll_difference.py`), invoice payment = TXN with Finance debit ✔. Remaining edges: accrued payroll not in Finance; "Mark Paid" creates no outflow; tip bonus for commission captains not on an invoice (Q9); franchise-paid centers skip the Finance debit by design.
- Captain wallet positive balance = payable to captain; negative = cash held for the business (an asset). Neither is shown in Finance. `wallet_health.captain_wallet_drift` ✔.

## 10. Franchise ledger (`franchise_ledger`)
- `franchise_service.sync_share :424` (TXN, key `fr:<booking>:<rev>`), `post_settlement :783` (TXN: ledger + Finance entry ✔, the model to copy). Share base = `commission_base_paise` (plan waiver added back). Statement uses three day bases (T4). No freeze after settlement (founder decision pending). Finance shows "Owed To Franchise Partners" as information only, outside totals.

## 11. Refunds (all modes)
| Mode | Where | What it writes | Finance effect |
|---|---|---|---|
| Razorpay refund (webhook/`record_refund`) | `payment_service.py:3062` | `payment_orders.refunded_amount_paise` (in place), booking `payment_status=refunded` | netted in plan_money / `REFUNDED` bucket ✔ |
| Manager payback (cash to customer) | `customer_charge_service` payback | `customer_paybacks` + `paid_back_total` | netted via `_paid_back` ✔ |
| Admin "Refund Manually" | `booking_adjust_service.resolve_refund_due :779`, `payment_service._settle_booking_refund_due`, `custom_plan_service.refund_car`, society `_flag_refunds`, shop `_refund` failure path | clears `refund_due_amount`, moves `refund_due_held` → `refund_due_held_resolved` | **none**: `paid_cash/paid_online` keep the money, no Finance debit, no negative received (grep: `refund_due_held_resolved` is read only by `money_invariants.py:129`) ✘ |
- Risk: a ₹67 refund paid by UPI keeps Money Received +₹67 and cash balance −₹67 (the bank) — the same class of gap the founder just fixed by hand.

## 12. Tips, travel charge
- Tip: `tip_amount` + bucket in `paid_cash/online` (single rule now `bm.move_tip_buckets`), counted in Earned and Received; bonus to captain via payroll tip-share row. Fine for bookings; no tax treatment decided.
- Distance charge: `travel_charge` in `total_amount`; excluded from commission base and franchise base ✔; captain per-km pay (legacy) separate; platform keeps the charge. One formula (`pricing_service.travel_quote`) ✔.

## 13. Finance entries (`finance_entries`)
- Manual: `FinanceService.create :190` — fields title/type/amount/date/category(free text)/done_by/reference, **no `service_center_id`**, no tax. System: `create_system_entry :212` (payroll invoices, franchise settlements, captain withdrawals) — locked, center-tagged, idempotent on (source, source_id).
- Summary `finance_service.summary :407` = bookings net received + plan sales net + manual credits − manual debits. **Not in it:** shop, accrued/unpaid captain pay, customer-wallet liability, captain cash float, refund-due liability, gateway fees, tax. Center filter: none (`summary(date_from, date_to)` is company-wide; manual entries cannot be attributed to a center).
- ⇒ "center-wise profit" is not computable today.

## 14. GST / tax — what exists
- `models/booking.py:142 tax_amount: float = 0` — never computed; `commission_base_paise` already subtracts it (so adding tax later flows correctly).
- Shop only: `hsn_code`, `gst_rate` per product, `gstin` setting, invoice numbering + tax split at render (see 6).
- Services, combos, plans, society plans, tips, distance charge: **no SAC, no rate, no taxable value, no invoice number** (customer receipts are not tax invoices). No place-of-supply / state on service bookings (address has state? pincode only).
- Derivable monthly today: gross received by method (bookings), plan sales kept, society kept — by **center only through joins and by scheduled/created date, not payment date**. Not derivable: taxable value vs tax, per rate, per state, invoice list, credit notes for refunds, shop tax totals without re-rendering.
- An accountant monthly needs: taxable value + CGST/SGST/IGST by rate and place of supply, for (a) services, (b) plans (advance receipts), (c) shop; credit notes (refunds/discounts after invoice); invoice numbers; ITC not needed.

## 15. Other drift/ACID findings (outside the above)
- A2: `commit_consumption` not in the booking txn (above). A3: `book_premium` creates a booking then consumes — same.
- `payment_orders` as the plan ledger is edited in place (`refunded_amount_paise`, `refund_status`) — history is lost when a second refund arrives.
- `sales()` (shop) windows by `created_at`; plan orders by `created_at`; bookings Finance by scheduled day; Analytics by completed day; payroll by posting day (and `event_day` for new rows) — five day bases.
- Society per-society revenue list and `discount_report` still use their own sums.

# TARGET DESIGN

## T1. Principle (unchanged)
Tables stay separate. Each domain gets ONE intent API that writes its own tables **and** appends a money event in the same transaction; every screen reads figures from ONE reader module. Events become entity-generic: add `entity_type` ("booking" | "plan_sale" | "society_payment" | "shop_order" | "refund" | "payroll_accrual") + `entity_id` to the event row (existing booking events default `entity_type="booking"`; keep `booking_adjustments` collection and its `key` unique index; add unique `(entity_type, entity_id, seq)` — bookings keep `(booking_id, seq)`). No data merged; no new collection.

## T2. Intent API per domain (each = ONE transaction + ONE event + keyed)
| Domain | Intents (module) | Writes in the one transaction |
|---|---|---|
| Plans / custom / society sale | `PlanMoney.sell(channel, customer, plan, price, discount, coupon, center)` ; `.renew_cycle` ; `.refund(order, amount, mode)` ; `.cancel(sub, refund_mode)` | pass + `payment_orders`/`society_payments` ledger row **stamped with `service_center_id`, `paid_at`, `tax` block** + coupon spend + event `plan_sale`/`plan_refund` (+ Finance refund entry when manual) |
| Plan wash | `PlanWash.complete(booking)` (called by commit on completion) | consumption already committed (move `commit_consumption` INTO the booking txn) + captain accrual (below) + event `plan_wash_consumed` (value = list price, informational) |
| Captain pay accrual (all rails) | `CaptainPay.accrue(booking_or_visit, captain, amount, rule)` where rule ∈ per_job_fee, commission, plan_wash, society_wash, tip_share | payroll_ledger row (payroll captain) **or** captain_wallet credit (legacy) + event `captain_pay_accrued` carrying center + rule — so Payable is computed from ONE place |
| Society wash | `SocietyMoney.mark_washed(captain, society, vehicles)` | attendance row + `CaptainPay.accrue(rule=society_wash, amount from setting)` per car + event |
| Combo | none (booking). Add `captain_fee` to combo (optional; default Σ components capped at price) read by `calculate_split` | — |
| Shop | `ShopMoney.place / capture(online|cod) / cod_remit(batch) / cancel / refund` | order + stock + coupon + **stored tax block** (taxable, cgst/sgst/igst per line, rate, hsn) + event; `cod_remit` writes the receivable→cash move + Finance credit |
| Refund (any entity) | `RefundMoney.record(entity, amount, mode ∈ gateway|manual|wallet_admin|none, ref)` | clears the refund-due, event `refund` (negative received on the entity), **Finance system debit (category Refunds, center-tagged, key `refund:<entity>:<n>`)** for manual modes; wallet mode posts the keyed admin_credit |
| Manual finance entry | `FinanceService.create` + required `service_center_id` (or "Head Office") + optional `tax` | entry + audit |
| Tax | `TaxMoney.stamp(amount_incl, rate, sac_hsn, place_of_supply)` pure helper; applied at booking create/edit, plan sale, society, shop | `tax_amount`, `taxable_paise`, `rate`, `code`, `state` stored with the sale (booking: existing `tax_amount`) |

## T3. Single reader per figure — new `finance_picture.py`
`picture(period, center|None)` → one dict used by Finance, Analytics headline, manager/admin dashboards, center P&L, Money Health bridge:
- **Earned (revenue recognised)** = bookings `report_buckets.EARNED` (completed day) + plan sales kept (`plan_money`, dated by **paid_at**) + society kept + shop net (ex-refunds) — each line separate, tax-exclusive column + tax column.
- **Money Received** = bookings by-method − paybacks − gateway/manual refunds + plan/society/shop received (+ COD remitted).
- **Payable (we owe)** = captain accrued unpaid (payroll_ledger Σ dues positive + captain wallet positive) + franchise owed + refunds due (customers) + customer wallet liability + shop refunds due; **Receivable** = cash held by captains (captain wallet negative) + COD not yet remitted + completed-unpaid bookings.
- **Profit (center)** = Earned ex-tax − captain pay accrued (event_day basis) − franchise share − refunds − direct expenses (`finance_entries` debit tagged to the center) ; HQ expenses shown as "Head Office". Revenue and cost on the SAME day basis (event day / completion day) so a center can be compared month to month; cash view (Received − Paid) separate.
- **Tax report** `tax_report(month, center)` → rows per (supply type, rate, state): taxable, CGST, SGST, IGST, invoice count, credit-note total.
Existing readers (`report_buckets`, `plan_money`, `society_money`, `revenue_ledger`) stay and are called only from here; a grep test forbids new pipelines in screens.

## T4. Events needed (entity-generic)
`plan_sale, plan_refund, plan_wash_consumed, society_sale, society_refund, society_wash, shop_sale, shop_refund, shop_cod_remit, captain_pay_accrued, refund (manual/gateway), expense (manual finance entry) , tax_stamp (informational)` — amounts in paise, `ist_day`, `service_center_id`, `corr`, actor, key.

## T5. Finance "Earned / Received / Payable" additions
- Add **Payable** panel (captain accrued unpaid, wallets, franchise, refunds due, wallet liability) and **Receivable** panel (captain cash, COD, completed unpaid) — so plan-wash captain pay shows up the day it is accrued and the cash outflow later reconciles to it.
- Add **Plan Wash Cost** line = Σ `captain_pay_accrued` with rule plan_wash/society_wash (cost of delivering prepaid washes) next to Plan Sales.
- Add center filter + Profit tab; manual debits require a center or "Head Office".
- Tax tab (month, center): Taxable / Tax / Total, "Not Registered" mode when no GSTIN (rates 0, same columns).

## T6. Conflict-free work groups (files each worker owns)
| WG | Scope | Files | Size | Risk | Depends |
|---|---|---|---|---|---|
| W-A Reader | `finance_picture.py`, tax_report, payable/receivable readers, extend `report_buckets` (paid_at dating, shop_money), `revenue_ledger` (bridge reuse) | new `finance_picture.py`, `report_buckets.py`, `revenue_ledger.py`, `finance_service.py` (summary → picture), `kpi_service.py`, `manager_dashboard_service.py`, finance/analytics routes | L | med (number changes: month-boundary plan sales, shop line) | none |
| W-B Events generic + refunds | `money_events` entity-generic, `RefundMoney.record`, manual refund Finance debit, plan cancel refund option | `money_events.py`, `booking_adjust_service.resolve_refund_due`, `payment_service` (refund parts only), `custom_plan_service.refund_car`, `society_service._flag_refunds`, `shop_order_service._refund`, `core/database.py` indexes | L | med | none |
| W-C Plan/society sale intents | `PlanMoney.*`, stamp center + paid_at on every order, coupon in txn, commit_consumption into booking txn | `payment_service` (sale parts), `subscription_service`, `society_service`, `custom_plan_service`, `booking_service` (consumption hunk only) | L | high (live sales) | W-B (events) |
| W-D Captain pay accrual | `CaptainPay.accrue`, plan-wash default amounts (admin data per service×city), society wash pay, Payable feed, "Commission Not Set" default | `payroll_commission.py`, `payroll_service.py`, `wallet_service.py`, `money_service.settle_captain_wallet`, `society_service.set_washed` (hunk), `pricing_service` (combo captain_fee), admin pricing UI | L | high (pay) | W-B |
| W-E Shop money + tax storage | `ShopMoney.*` incl. COD remit, stored tax block, shop_money reader | `shop_order_service`, `shop_invoice_service`, `shop_courier_service`, `shop_catalog_service` settings | M | low–med | W-A |
| W-F Tax core | `TaxMoney.stamp`, business tax settings (admin-owned), service/plan/combo `tax_rate` + SAC fields, booking `tax_amount` at create/edit | `pricing_service`, `catalog_schema/service`, `booking_service` (create hunks — coordinate with any booking worker), `subscription_service` price funcs, admin pricing UI | M–L | med | founder decision 1 |
| W-G Finance UI + entries | center filter, Payable/Receivable/Profit/Tax tabs, manual entry center tag, Earned-vs-Received dropdown | `finance_routes.py`, `finance_service.create`, frontend finance/analytics pages | L | low | W-A |
Order: W-A ‖ W-B first; then W-C ‖ W-E; then W-D, W-F; W-G last (and incrementally with W-A).
Never parallel: two workers in `payment_service.py` (W-B refund hunks vs W-C sale hunks → one worker, B before C) or `booking_service.py`.

## T7. Founder decisions (with recommended defaults)
1. **GST registration.** Registered for services? Rate and inclusive/exclusive? *Default:* build tax-ready now (fields, SAC 998714 car wash / 9987 repair, 18%, tax-inclusive since customers see inclusive prices), store rate 0 + "Not registered" until a GSTIN is saved in one Tax Settings place (reuse the shop `gstin` setting as the single company GSTIN).
2. **Plan revenue timing.** Cash at sale (today) vs spread over validity. *Default:* keep cash-at-sale for Finance/Received (matches bank), add "Plan Washes Used (Value)" and "Unused Plan Washes (Liability)" as information; tax on advance receipt at sale.
3. **Plan-wash captain pay.** *Default:* admin sets a default captain pay per service per city (admin-owned data); manager can override per booking; replaces "Commission Not Set" blank; legacy wallet captains keep the flat fee.
4. **Society wash captain pay.** *Default:* per-wash amount setting (₹ per car) accrued when the captain marks washed; salary captains = ₹0.
5. **Combo captain fee.** *Default:* optional combo-level `captain_fee`; else Σ of component fees capped at the price.
6. **Franchise freeze** (carried): `settled_through_day` recommended.
7. **Shop in Finance.** *Default:* yes, own line, ex-tax, net of refunds, head-office center; COD only when remitted.
8. **Manual refunds in Finance.** *Default:* yes — a Finance debit (category Refunds, center-tagged) and negative received on the entity.
9. **Date basis.** *Default:* revenue by completion/payment day (`paid_at` for plans), cash by received day; stop using `created_at` for plan orders.
10. **Gateway fees (MDR).** *Default:* a monthly manual Finance debit with a center tag (no automation yet).
11. **Customer-wallet liability** shown as Payable (information, not in profit). *Default:* yes.
12. **Manual finance entries need a center.** *Default:* required, with "Head Office" option.
