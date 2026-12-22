export type UserRole = "customer" | "captain" | "manager" | "admin" | "supervisor";

/** The sections a Supervisor's account can be switched on for — keys must
 *  match backend app.core.permissions.SUPERVISOR_SECTIONS exactly. */
export type SupervisorSection =
  | "bookings"
  | "shop_orders"
  | "shop_inventory"
  | "whatsapp"
  | "service_centers"
  | "service_zones"
  | "services"
  | "plans_societies"
  | "finance"
  | "customer_care"
  | "website"
  | "reports";
export type SupervisorPermissions = Record<SupervisorSection, { view: boolean; edit: boolean }>;
export type UserStatus = "active" | "inactive" | "suspended" | "pending";
// An id referencing a VehicleTypeOption — admin-managed (Hatchback/Sedan/SUV/...),
// not a fixed set, so a plain string rather than a union of literal values.
export type VehicleType = string;

export interface VehicleTypeOption {
  id: string;
  name: string;
  slug: string;
  display_order: number;
  is_active: boolean;
}

export interface User {
  id: string;
  full_name: string;
  email?: string | null;
  phone?: string | null;
  role: UserRole;
  status: UserStatus;
  profile_image?: string | null;
  /** Customers: the city chosen in the app header, for wash bookings. */
  preferred_city?: string | null;
  service_center_id?: string | null;
  must_change_password?: boolean;
  // Set once a customer completes phone-OTP verification (gates their
  // first self-service booking/subscription) — see PhoneVerificationModal.
  phone_verified?: boolean;
  phone_verification_stale?: boolean;
  /** Staff only: the person proved this phone themselves (OTP). Until then
   *  a staff account can't reset its own password by phone. */
  phone_self_verified?: boolean;
  // Customer's own switch: true = no WhatsApp reminders/offers (booking
  // updates still go out). Absent on older accounts = opted in.
  marketing_opt_out?: boolean;
  /** Managers: "WhatsApp me new bookings" (on unless switched off). */
  whatsapp_new_booking_alerts?: boolean;
  /** Customers, staff views only: where they are (resolved from address -> latest booking). */
  home_center_id?: string | null;
  home_center_name?: string | null;
  home_city?: string | null;
  home_state?: string | null;
  home_pincode?: string | null;
  bookings_count?: number | null;
  last_booking_at?: string | null;
  created_at: string;
  // Only ever populated for captains, and only by the manager/admin-scoped
  // staff-directory endpoints (staffDirectoryApi.captainsForCenter) — see
  // StaffDirectoryService.list_captains_for_center's docstring for why
  // this isn't on the shared backend UserPublic projection. Absent
  // (undefined) on every other User-shaped response in this app.
  latitude?: number | null;
  longitude?: number | null;
  last_location_at?: string | null;
  // Same staff-directory-only story: the captain's KYC verification state
  // (pending | submitted | verified | rejected) for the manager's roster —
  // never the underlying numbers/documents (those live behind the
  // dedicated review endpoint).
  kyc_status?: "pending" | "submitted" | "verified" | "rejected";
  // Auto-assigned captain staff id ("CAP-001") — shown to customers on
  // their booking once the captain is assigned.
  employee_id?: string | null;
  // Roster photo (KYC photo first, profile image fallback) — same
  // staff-directory-only enrichment as kyc_status above.
  photo_url?: string | null;
  /** Supervisors only — which sections they can view/edit. */
  permissions?: SupervisorPermissions | null;
  /** Supervisors only — null/absent = every service center; a list narrows
   *  bookings/service_centers/service_zones to exactly those centers. */
  center_scope?: string[] | null;
}

/** The captain's public card on an enriched booking — deliberately shared
 * with the customer once assigned (photo, staff id, phone), so they know
 * who is coming to their door. */
export interface CaptainProfileSnapshot {
  full_name?: string | null;
  phone?: string | null;
  employee_id?: string | null;
  photo_url?: string | null;
  verified?: boolean;
}

export interface Vehicle {
  id: string;
  owner_id: string;
  vehicle_type: VehicleType;
  brand: string;
  model: string;
  registration_number: string;
  color?: string | null;
  image?: string | null;
  is_default: boolean;
}

export interface Address {
  id: string;
  owner_id: string;
  label: string;
  line1: string;
  line2?: string | null;
  landmark?: string | null;
  city: string;
  state: string;
  pincode: string;
  latitude?: number | null;
  longitude?: number | null;
  is_default: boolean;
}

export interface Category {
  id: string;
  name: string;
  slug: string;
  description?: string | null;
  icon?: string | null;
  image?: string | null;
  is_active: boolean;
}

/** One city's own prices for a service or combo; `price` missing = the primary prices. */
export interface CityPrice {
  available?: boolean;
  /** True = no Cash On Service in this city; empty = as the item says. */
  prepaid_only?: boolean | null;
  price?: number | null;
  discounted_price?: number | null;
  original_price?: number | null;
  vehicle_type_prices?: Record<string, number>;
  vehicle_type_discounted_prices?: Record<string, number>;
  vehicle_type_original_prices?: Record<string, number>;
  /** A city's own "What's Included" list; missing/null = follows the primary list, [] = nothing listed. */
  include_item_ids?: string[] | null;
  /** A city's own "Not Included" list; same rule. */
  exclude_item_ids?: string[] | null;
  /** Server-written: the included names as text for this city (read only). */
  description?: string | null;
}

export interface AddonRule {
  service_id: string;
  vehicle_types: string[];
}

export interface Service {
  city_pricing?: Record<string, CityPrice>;
  /** Admin's order among washes (or among add-ons); lists are served already sorted by it. */
  display_order?: number;
  id: string;
  category_id: string;
  name: string;
  slug: string;
  description?: string | null;
  vehicle_types: VehicleType[];
  price: number;
  discounted_price?: number | null;
  vehicle_type_prices?: Record<string, number>;
  vehicle_type_discounted_prices?: Record<string, number>;
  // Struck-through "actual"/MRP price shown beside `price`; display only, never charged.
  original_price?: number | null;
  vehicle_type_original_prices?: Record<string, number>;
  // Optional extra sold only on top of a main service (e.g. exterior polish +₹200).
  is_addon?: boolean;
  /** Add-on only: the washes (and their car types; none = all) it is sold with. Empty = every wash. */
  addon_rules?: AddonRule[];
  /** False = sold only in the cities whose own sheet offers it. */
  primary_listed?: boolean;
  /** Waterless wash — needs shade, and the customer supplies no water/power. */
  is_waterless?: boolean;
  // Sibling variants of one product (Bike Wash 1–4 bikes) share a group; each has a label.
  variant_group?: string | null;
  variant_label?: string | null;
  duration_minutes: number;
  image?: string | null;
  is_active: boolean;
  is_featured: boolean;
  captain_fee?: number | null;
  /** Must be paid online before the booking is confirmed — no cash. */
  prepaid_only?: boolean;
  /** Visit pays a distance charge beyond the free km (Settings & pricing). */
  charges_travel?: boolean;
  /** Short admin-set label shown as the offer tag on this service's card;
   *  the first active main service carrying one is the one the landing
   *  offer popup promotes. Empty = no offer. */
  offer_tag?: string | null;
  /** Ids of the library tiles this service covers / leaves out. Absent or null = never set (fall back to the description). */
  include_item_ids?: string[] | null;
  exclude_item_ids?: string[] | null;
}

/** One reusable "what's included" tile: a small picture and its tag. */
export interface ServiceIncludeItem {
  id: string;
  name: string;
  slug: string;
  image: string;
  display_order: number;
  is_active: boolean;
  is_system?: boolean;
}

/** Customer distance charge for a location, from the coverage check.
 *  `charge` is what the visit pays IF it includes a charges_travel service
 *  (computed server-side — never recompute it in the browser). */
export interface TravelQuote {
  distance_km: number;
  free_km: number;
  per_km_rate: number;
  charge: number;
}

export interface VisitorStats {
  /** Unique device-days in the selected period. */
  total: number;
  /** Unique devices today (IST). */
  today: number;
  /** Same measure for the equal-length period before. */
  previous_total: number;
  daily: { date: string; visitors: number }[];
}

export interface ComboOffer {
  city_pricing?: Record<string, CityPrice>;
  primary_listed?: boolean;
  /** No Cash On Service: a booking with it is paid online. */
  prepaid_only?: boolean;
  id: string;
  name: string;
  slug: string;
  description?: string | null;
  service_ids: string[];
  vehicle_types: VehicleType[];
  price: number;
  discounted_price?: number | null;
  /** The captain's flat pay for the whole combo (CaptainPay); empty = the sum of its services' fees, capped at the price. */
  captain_fee?: number | null;
  vehicle_type_prices?: Record<string, number>;
  vehicle_type_discounted_prices?: Record<string, number>;
  image?: string | null;
  is_active: boolean;
  is_featured: boolean;
}

export interface BookingPolicy {
  // Legacy — no longer used to generate/validate booking slots (every
  // service center has its own real working hours, which slots are
  // always generated from). Kept only so old references don't break.
  operating_start: string;
  operating_end: string;
  min_lead_minutes: number;
  slot_duration_minutes: number;
  slot_booking_cutoff_minutes: number;
  // How far ahead bookings/holds are accepted (days from today, inclusive).
  max_advance_days: number;
  /** How many vehicles one customer can have wash on a single visit. */
  max_vehicles_per_booking?: number;
  /** Minutes an online-pay booking is held before its slot is released. */
  payment_window_minutes?: number;
  /** Minutes before that window closes that the customer gets one nudge. */
  payment_reminder_minutes_before?: number;
  /** "I've reached" to before-photo gap that flags the manager. */
  arrival_to_start_tolerance_minutes?: number;
  /** "Time for a wash?" nudge: on/off and days since the last wash. */
  repeat_reminder_enabled?: boolean;
  repeat_reminder_days?: number;
  delay_tolerance_minutes: number;
  captain_travel_buffer_minutes: number;
  photo_geofence_radius_m: number;
  geo_accuracy_cap_m?: number;
  geo_max_fix_age_s?: number;
  geo_trail_grace_s?: number;
  geo_min_trail_pings?: number;
  geo_max_speed_kmh?: number;
  geo_min_service_seconds?: number;
  late_start_grace_minutes: number;
  // Minutes a captain gets from a LAST-MINUTE assignment before the late
  // clock starts (the booking was late, not the captain).
  late_assignment_grace_minutes: number;
  // How many hours past late_start_grace_minutes a captain can still be
  // allowed to start an ASSIGNED booking at all — past this, start_heading
  // is blocked outright and the booking needs a manager reschedule/reassign
  // (see the backend's captain_missed_window flag).
  captain_start_lockout_hours: number;
  wallet_gating_enabled: boolean;
  /** Late-cancellation charge (whole rupees) — added to the customer's
   *  NEXT booking: cancelled 1–4 h before the slot, under 1 h, or after the
   *  captain left. More than 4 h before is free. */
  cancellation_fee_1_to_4h?: number;
  cancellation_fee_under_1h?: number;
  cancellation_fee_after_captain_left?: number;
}

// What the customer picks — see BookingService.available_slots. remaining
// is only ever populated when status is "low" or "full"; never infer a
// total capacity from any combination of these fields, the backend never
// sends it.
export interface SlotAvailability {
  key: string;
  start: string;
  end: string;
  status: "available" | "low" | "full";
  remaining: number | null;
  /** Present (true) only on a slot inside an admin holiday — status is "full". */
  holiday?: boolean;
  holiday_message?: string;
  /** "3 Oct 2026" — when booking reopens after that holiday. */
  resume_label?: string;
}

// Staff-facing — unlike SlotAvailability, this carries the real numbers.
// See BookingService.admin_slot_capacity.
export interface SlotCapacityDetail {
  key: string;
  start: string;
  end: string;
  capacity: number;
  booked_count: number;
  remaining: number;
  is_closed: boolean;
}

export interface DailyCapacitySummary {
  capacity: number;
  booked_count: number;
  remaining: number;
}

// See CapacityPolicyService — the effective-dated policy (daily max +
// per-slot distribution) that a not-yet-touched date/slot starts out
// with. Distinct from SlotCapacityDetail/DailyCapacitySummary above,
// which are the actual per-date reservation counters.
export interface CapacityPolicy {
  max_bookings_per_day: number | null;
  slot_distribution: Record<string, number>;
}

export interface CapacityPolicyChange extends CapacityPolicy {
  id: string;
  service_center_id: string;
  effective_date: string;
  note?: string | null;
  created_at: string;
  status?: "active" | "scheduled" | "past";
}

export interface CapacityPolicyOverview {
  current: CapacityPolicy;
  scheduled: CapacityPolicyChange | null;
  slot_keys: string[];
}

export interface HomepageConfig {
  hero_badge_text: string;
  hero_headline: string;
  hero_subtext: string;
  featured_service_id: string | null;
  featured_combo_ids: string[];
  banner_active: boolean;
  banner_text: string;
}

export interface ContactMessage {
  id: string;
  name: string;
  phone: string;
  email: string;
  message: string;
  created_at: string;
  /** null = not opened by an admin yet (a "New" row). */
  seen_at?: string | null;
}

/** "None of the standard passes fit us" — captured from CustomPlanEnquiryModal.
 *  Upserted on phone (see PlanEnquiryService), so requests_count tracks how
 *  many times the same person has asked. */
export interface PlanEnquiry {
  id: string;
  name: string;
  phone: string;
  vehicle_count: number;
  services_wanted: string;
  washes_per_month?: number | null;
  preferred_time?: string | null;
  notes?: string | null;
  customer_id?: string | null;
  status: "new" | "contacted" | "closed";
  requests_count?: number;
  created_at: string;
  last_requested_at?: string;
  /** null = not opened by an admin yet (a "New" row). */
  seen_at?: string | null;
}

export type BookingStatus =
  /** Created and holding its slot, but NOT a real booking yet: the customer
   *  chose to pay online and hasn't finished. Nobody has been notified and
   *  no captain can be assigned until it's paid (or switched to cash). */
  | "awaiting_payment"
  | "pending"
  | "assigned"
  | "captain_on_the_way"
  | "service_started"
  | "completed"
  | "cancelled"
  | "rescheduled";

export interface LocationWarning {
  step: "arrival" | "start" | "complete";
  distance_m?: number | null;
  allowed_m?: number | null;
  reasons: string[];
  /** "Captain Ravi entered the service code 2.0 km away from the customer's address" */
  message: string;
  at?: string;
  captain_id?: string;
  captain_name?: string | null;
  resolved: boolean;
  ignored_by_name?: string | null;
  ignored_at?: string | null;
  ignore_note?: string | null;
}

export interface GeoPoint {
  latitude: number;
  longitude: number;
}

export interface PhotoCapture {
  image_url: string;
  latitude: number;
  longitude: number;
  captured_at: string;
}

export interface EquipmentUsed {
  inventory_item_id: string;
  item_name: string;
  quantity: number;
}

export interface Booking {
  id: string;
  /** Several cars wash on ONE visit share this. Null on a single booking. */
  booking_group_id?: string | null;
  /** City of the center doing the job: whose prices and services apply to it. */
  service_city?: string | null;
  /** The city the customer is told ("Noida") — never the serving center's own city name. */
  display_city?: string | null;
  /** Set when an admin sent the job back (captain released / progress reset): it may be assigned even though its slot has passed. */
  admin_reopened_at?: string | null;
  /** Minutes after the slot start this car begins — 0 for the first. */
  group_offset_minutes?: number;
  booking_number: string;
  customer_id: string;
  // Only present on the response to a customer's OWN self-service
  // POST /bookings (not on any other booking read) — the opaque ticket
  // /thank-you redeems (see PurchaseConfirmationModel).
  confirmation_token?: string;
  // Booking channel: "app" | "whatsapp" | "staff" — display metadata only.
  source?: string;
  vehicle_id?: string | null;
  address_id: string;
  service_center_id: string;
  captain_id?: string | null;
  // True when captain_id is the assigning MANAGER's own id (self-assign,
  // "Deliver this myself") — never goes through the captain heading-
  // out/verify flow, see BookingService.self_assign.
  self_assigned?: boolean;
  captain_profile?: CaptainProfileSnapshot | null;
  service_ids: string[];
  /** Only counts above 1 are stored — { [serviceId]: 3 } means "×3". */
  service_quantities?: Record<string, number> | null;
  /** Set when this was sold as a combo bundle; service_ids is its expansion. */
  combo_id?: string | null;
  subscription_id?: string | null;
  scheduled_date: string;
  scheduled_slot: string;
  slot_start?: string | null;
  slot_end?: string | null;
  estimated_start_at?: string | null;
  priority: "high" | "medium" | "low";
  duration_minutes?: number;
  actual_duration_minutes?: number | null;
  delay_minutes?: number | null;
  status: BookingStatus;
  payment_status: string;
  payment_method: string;
  subtotal: number;
  discount_amount: number;
  /** Tip the customer gave on a finished job — already INCLUDED in
   *  total_amount. One per visit (sits on one of its cars). */
  tip_amount?: number | null;
  tax_amount: number;
  /** Distance charge, once per visit (on the visit's first car), already
   *  included in total_amount. 0 when nothing on the visit charges_travel. */
  travel_charge?: number;
  /** Distance the charge was computed on (the coverage-check distance the
   *  customer was quoted) — not travel_distance_km, which is road km for the captain. */
  travel_charge_km?: number | null;
  /** Includes a prepaid_only service (not plan-covered): online payment
   *  only — no "pay cash instead", no cash collection. */
  prepaid_only?: boolean;
  total_amount: number;
  /** A late-cancellation charge from an earlier booking, carried by this
   *  one — already INCLUDED in total_amount. */
  cancellation_charge?: number;
  cancellation_charge_ids?: string[];
  /** Rupees the manager took off a job he did (already out of total_amount). */
  manager_discount?: number;
  manager_discount_by_name?: string | null;
  manager_discount_at?: string | null;
  tip_updated_by_name?: string | null;
  tip_updated_at?: string | null;
  /** Rupees of the tip that went to the job's captain (staff + his own job reads). */
  tip_captain_share?: number | null;
  /** On a manager-done job: the captain whose commission was logged on it. */
  commission_captain_id?: string | null;
  /** Online payment owed back / returned after a cancel (payment_status
   *  "refund_due" / "refunded"). */
  refunded_amount?: number | null;
  refunded_at?: string | null;
  /** Too many wrong arrival codes — the captain can't proceed until a
   *  manager unlocks it. */
  arrival_code_locked?: boolean;
  arrival_code_failures?: number;
  /** "I've reached" was tapped without a GPS fix. */
  arrival_no_gps?: boolean;
  vehicle_registration_number?: string | null;
  vehicle_verified?: boolean;
  vehicle_verified_at?: string | null;
  captain_start_stage?: "early" | "on_time" | "late" | "severely_late" | null;
  late_penalty_pct?: number;
  issue_flag?: "captain_not_reached" | "captain_delay" | string | null;
  issue_notes?: string | null;
  issue_flagged_at?: string | null;
  issue_resolved?: boolean;
  before_photo_flagged?: boolean;
  before_photo_distance_m?: number | null;
  after_photo_flagged?: boolean;
  after_photo_distance_m?: number | null;
  // GPS captured at the "I've reached" tap — with heading_location and
  // the before/after photo coordinates, the manager's evidence trail
  // (BookingDetailDrawer's "Location checks" opens each in Google Maps).
  arrival_location?: GeoPoint | null;
  arrival_flagged?: boolean;
  arrival_distance_m?: number | null;
  // GPS-integrity evidence (staff + the captain's own screen; never the customer):
  // per-step verdict, a faked-looking trail, a manager-approved step, refusals.
  geo_checks?: Partial<Record<"heading" | "arrival" | "start" | "complete", {
    status: "verified" | "override" | "unpinned" | "unverified" | "confirmed";
    distance_m?: number | null;
    allowed_m?: number | null;
    accuracy_m?: number | null;
    reasons?: string[];
    override_by_name?: string | null;
    override_reason?: string | null;
  }>>;
  /** The RED warning for the manager: a step accepted from outside the
   *  boundary / without GPS / with a weak fix. Never blocks the captain;
   *  cleared by the manager's Ignore (staff + admin only). */
  location_warning?: LocationWarning | null;
  arrival_confirmed_by_name?: string | null;
  arrival_confirmed_reason?: string | null;
  completed_on_behalf_by_name?: string | null;
  completed_on_behalf_reason?: string | null;
  geo_suspect?: boolean;
  geo_suspect_reasons?: string[];
  geo_override?: boolean;
  geo_refusals?: number;
  captain_earning?: number | null;
  /** Cash he still holds for this job (took − handed in): the manager's Take Cash figure, sent by the server. */
  captain_cash_held?: number;
  platform_earning?: number | null;
  wallet_settled?: boolean;
  // Set when the MANAGER did the job himself (logged directly, or marked
  // done) — no captain and no photos, by design.
  completed_by_role?: "manager" | "admin" | null;
  completed_by_id?: string | null;
  // Staff only: for a job the manager / admin did personally — who marked it done (Admin or Manager)
  // and who washed it (its commission captain; null = done personally).
  done_by?: { role: "admin" | "manager"; name?: string | null } | null;
  washer?: { id: string; full_name?: string | null; employee_id?: string | null } | null;
  logged_at?: string | null;
  coupon_code?: string | null;
  customer_notes?: string | null;
  alternate_contact_name?: string | null;
  alternate_contact_phone?: string | null;
  cancellation_reason?: string | null;
  is_rated: boolean;
  created_at: string;
  heading_at?: string | null;
  heading_location?: GeoPoint | null;
  equipment_used?: EquipmentUsed[];
  before_photo?: PhotoCapture | null;
  after_photo?: PhotoCapture | null;
  service_started_at?: string | null;
  completed_at?: string | null;
  assigned_at?: string | null;
  manager_notified_at?: string | null;
  closed_at?: string | null;
  status_history?: { status: string; note?: string; created_at: string }[];
  // Recycle bin only (GET /bookings/recycle-bin) — see BookingService.soft_delete_booking.
  deleted_at?: string | null;
  days_remaining?: number | null;
  deleted_flags?: { had_captain_earning: boolean; had_paid_online_payment: boolean; had_complaints: boolean } | null;
  // Denormalized onto the response for display — see BookingService._enrich_bookings.
  customer_name?: string | null;
  customer_phone?: string | null;
  /** Always present on an enriched booking. Quick-booking model: a booking
   *  is for a vehicle TYPE, so brand/model/registration are null and
   *  `label` ("SUV") is what to show; older saved-vehicle bookings carry
   *  all four plus a "Brand Model" label. */
  vehicle_snapshot?: {
    vehicle_type: VehicleType | null;
    brand: string | null;
    model: string | null;
    registration_number: string | null;
    label?: string | null;
  } | null;
  /** Denormalized on every new booking (quick-booking model). */
  vehicle_type?: string | null;
  vehicle_label?: string | null;
  /** Car TYPE name ("Sedan") on every enriched booking — even an older
   *  saved-vehicle one whose label is "Brand Model". */
  vehicle_type_name?: string | null;
  /** 4-digit code the captain asks for on arrival — one per visit. */
  service_code?: string | null;
  /** Captain reads only: the code itself is never sent to a captain —
   *  this says whether to ask the customer for it (else legacy plate). */
  requires_service_code?: boolean;
  travel_distance_km?: number | null;
  travel_eta_minutes?: number | null;
  address_snapshot?: {
    line1: string;
    landmark?: string | null;
    city: string;
    state: string;
    pincode: string;
    latitude?: number | null;
    longitude?: number | null;
  } | null;
  service_names?: string[] | null;
  combo_name?: string | null;
  /** A wash on a society pass: "Society plan (Green Acres)" reads after
   *  the service (docs/SOCIETY_PLANS.md). */
  society_id?: string | null;
  society_name?: string | null;
  plan_label?: string | null;
}

export interface CaptainWallet {
  id: string;
  captain_id: string;
  balance: number;
  minimum_balance: number;
  bank_account_number?: string | null;
  bank_ifsc?: string | null;
  bank_account_holder?: string | null;
  updated_at: string;
}

export interface WalletTransaction {
  id: string;
  captain_id: string;
  booking_id?: string | null;
  type: "credit" | "debit";
  amount: number;
  balance_after: number;
  description: string;
  created_at: string;
}

export interface WithdrawalRequest {
  id: string;
  captain_id: string;
  amount: number;
  status: "pending" | "approved" | "rejected" | "paid";
  captain_name?: string | null;
  review_note?: string | null;
  reviewed_by?: string | null;
  created_at: string;
}

export interface PricingConfig {
  per_km_rate: number;
  default_captain_service_fee: number;
  /** Customer distance charge (charges_travel services only): km included free. */
  customer_free_km: number;
  /** Customer distance charge: ₹ per km beyond customer_free_km. */
  customer_per_km_rate: number;
  /** The most a captain may take off one visit's bill at the door (whole rupees); 0 = the feature is off. */
  captain_onspot_discount_limit?: number;
  updated_at?: string;
}

export interface SubscriptionPlan {
  id: string;
  name: string;
  slug: string;
  description?: string | null;
  billing_cycle: "monthly" | "quarterly" | "yearly";
  price: number;
  discounted_price?: number | null;
  vehicle_type_prices?: Record<string, number>;
  vehicle_type_discounted_prices?: Record<string, number>;
  category_quotas?: Record<string, number>;
  // THE MENU a buyer picks ONE service from for this pass (Jet Wash,
  // Waterless, Star Wash — deliberately not Deep Cleaning). On pre-pass
  // plans this instead means "everything here is covered".
  included_service_ids?: string[];
  /** Pass saving vs paying per wash — see the backend's resolve_pass_price. */
  plan_discount_percent?: number;
  /** service_id -> vehicle_type_id -> flat monthly pass price, set by admin.
   *  A value here IS the whole monthly price and beats the calculation. */
  service_pass_prices?: Record<string, Record<string, number>>;
  total_service_count: number;
  vehicle_types: VehicleType[];
  upgrade_to_plan_ids?: string[];
  is_active: boolean;
  is_popular: boolean;
}

export interface UserSubscription {
  id: string;
  customer_id: string;
  plan_id: string;
  // Only on the response to a customer's own POST /subscriptions.
  confirmation_token?: string;
  plan_name?: string;
  // AUTHORITATIVE AGAIN on a pass: the ONE car it belongs to, named at
  // purchase. Null only on pre-pass subscriptions, which redeem by vehicle
  // TYPE instead (the server decides eligibility).
  vehicle_id?: string | null;
  /** The one main service this pass covers. Null on pre-pass subscriptions. */
  service_id?: string | null;
  // The vehicle-type TIER this subscription was bought at (VehicleType id).
  // Redeemable on that type or any type the plan prices cheaper — never a
  // costlier one. Null/absent = pre-tier purchase, plan.vehicle_types alone
  // governs. The server does the eligibility math.
  vehicle_type?: string | null;
  purchased_price?: number | null;
  /** `scheduled` (PLANS-2): a custom-plan renewal waiting for the old
   *  period to end — shown "Starts …", never bookable before `starts_on`. */
  status: "active" | "expired" | "cancelled" | "paused" | "scheduled";
  // Computed at read time — "expired" whenever end_date has passed, even if
  // the stored `status` field hasn't been lazily flipped yet (only actually
  // using a subscription triggers that write). Prefer this over `status`
  // for any "is this actually usable right now" display/filtering. A
  // scheduled pass whose start has come reads "active".
  effective_status: "active" | "expired" | "cancelled" | "paused" | "scheduled";
  total_service_count: number;
  remaining_service_count: number;
  total_by_category?: Record<string, number>;
  remaining_by_category?: Record<string, number>;
  start_date: string;
  end_date: string;
  /** Auto-pay: the plan re-bills itself every cycle instead of lapsing. */
  auto_renew?: boolean;
  /** Auto-pay pass past its end date with the next charge still due
   *  (effective_status reads "expired"): renewing, not ended — unusable
   *  until the charge lands, and not re-buyable meanwhile. */
  renewal_pending?: boolean;
  /** Present only while an auto-pay mandate backs this plan. */
  razorpay_subscription_id?: string | null;
  /** How many times auto-pay has renewed it (0 = the original cycle). */
  renewal_count?: number;
  last_renewed_at?: string | null;
  /** Upgrade response only — the old plan's mandate had to be retired. */
  auto_pay_retired?: boolean;
  /** How this pass was actually paid for — set on manager-issued offers
   *  (link, auto-pay, or cash) and on a manager/admin's free `assign` grant
   *  (absent there). */
  payment_method?: "online" | "cash" | null;
  amount_paid?: number | null;
  discount_amount?: number | null;
  coupon_code?: string | null;
  /** The manager/admin who created this offer (link, mandate, or cash). */
  assigned_by?: string | null;
  cash_collected_by?: string | null;
  cash_collected_at?: string | null;
  /** Society pass (docs/SOCIETY_PLANS.md): daily bucket washes + a premium
   *  quota. Managed by the society manager — no cancel/upgrade/auto-pay;
   *  booking and renewal happen on the society page (`society_form_path`). */
  society_id?: string | null;
  society_name?: string | null;
  society_form_path?: string | null;
  /** Bucket-wash days per 30-day cycle (society passes only). */
  bucket_days?: number | null;
  /** Pass extension (any pass kind since 2026-10-07): manager-granted days
   *  after the 30-day period, remaining washes only, ≤ 10 per period. */
  extension_days?: number;
  extension_days_left?: number;
  can_extend?: boolean;
  extended_until?: string | null;
  usable_until?: string | null;
  /** YYYY-MM-DD — the last day a booking can be dated on. */
  last_bookable_day?: string | null;
  /** Its human form, "6 Nov 2026" — shown as "Last Booking Day: …". */
  last_booking_day_label?: string | null;
  in_extension?: boolean;
  extensions?: PassExtension[];
  /** Custom multi-car plan pass: `plan_kind` "custom", its cart, the car's
   *  plate and per-service quotas (service id → washes). */
  plan_kind?: string | null;
  custom_plan_id?: string | null;
  registration_number?: string | null;
  total_by_service?: Record<string, number> | null;
  remaining_by_service?: Record<string, number> | null;
  /** /subscriptions/my: the per-service quotas with names. */
  services?: PassServiceQuota[] | null;
  /** A scheduled renewal: its first day (YYYY-MM-DD) and "6 Nov 2026". */
  starts_on?: string | null;
  starts_on_label?: string | null;
  /** Renewal links (PLANS-2): the pass this one renews / the cart that renewed it. */
  renewal_of_subscription_id?: string | null;
  renewed_by_custom_plan_id?: string | null;
  /** Picker data (PLANS-AUDIT 2026-10-28), on every staff/customer list: can
   *  this pass pay for a booking right now, and if not why not. A society or
   *  custom pass is `explicit_only` — booked by naming its car and the pass. */
  usable?: boolean;
  unusable_reason?: string | null;
  explicit_only?: boolean;
  auto_applies?: boolean;
  /** The service name of a standard pass. */
  service_name?: string | null;
  /** What the pass pays for: one row per service with washes left. */
  covers?: PassServiceQuota[] | null;
}

/** One service's washes on a custom-plan pass. */
export interface PassServiceQuota {
  service_id: string;
  service_name: string;
  total: number;
  remaining: number;
}

/** One manager/admin grant of extra days on a society pass. */
export interface PassExtension {
  days: number;
  by?: string | null;
  by_name?: string | null;
  role?: string | null;
  note?: string | null;
  at?: string | null;
  period_end?: string | null;
  extended_until?: string | null;
}

export interface ServiceCenter {
  id: string;
  name: string;
  code: string;
  location: {
    address: string;
    city: string;
    state: string;
    pincode: string;
    latitude?: number | null;
    longitude?: number | null;
    service_pincodes: string[];
    radius_km: number;
    /** The city names customers pick and see for this center (empty = its own city). `city` stays the management city. */
    covered_cities?: string[];
  };
  /** This center's distance charge: km included free / ₹ per km beyond. null = the platform default (Pricing). */
  travel_free_km?: number | null;
  travel_per_km_rate?: number | null;
  manager_id?: string | null;
  /** Who runs it (name only); null = "No Manager Yet". */
  manager?: { id: string; full_name: string | null } | null;
  contact_phone?: string | null;
  contact_email?: string | null;
  working_hours_start?: string;
  working_hours_end?: string;
  slot_duration_minutes?: number | null;
  max_bookings_per_day?: number | null;
  default_slot_capacity?: number | null;
  is_active: boolean;
  /** active | paused (switched off) | archived (deleted, every record kept). */
  status?: "active" | "paused" | "archived";
  status_label?: string;
  is_deleted?: boolean;
  /** Operation model (ARCHITECTURE.md §7.13); the API always sends it (a legacy center is self-operated). */
  operation?: ServiceCenterOperation | null;
  /** Append-only change log — admin only, absent for managers. */
  operation_history?: ServiceCenterOperationHistoryRow[] | null;
  /** Captains of this center holding an unreturned kit, and all its live captains. */
  kits_assigned?: number | null;
  captains_count?: number | null;
  /** Plain-English kit mismatch from the server, or null. */
  kits_warning?: string | null;
}

export type ServiceCenterOperationType = "self_operated" | "franchise";
export type CaptainPayManagedBy = "blussit" | "franchise";

export interface ServiceCenterOperation {
  type: ServiceCenterOperationType;
  partner?: { name?: string | null; phone?: string | null; email?: string | null } | null;
  /** The PARTNER's share of each booking, 0-100 (Blussit keeps the rest). */
  revenue_share_percent?: number | null;
  franchise_fee_paise?: number | null;
  kits_purchased?: number | null;
  kits_given?: number | null;
  captain_pay_managed_by?: CaptainPayManagedBy | null;
  default_captain_pay?: {
    basis?: "salary" | "commission" | null;
    salary_monthly_paise?: number | null;
    commission_percent?: number | null;
  } | null;
  effective_from?: string | null;
}

export interface OperationSnapshot {
  type: ServiceCenterOperationType;
  revenue_share_percent?: number | null;
  captain_pay_managed_by?: CaptainPayManagedBy | null;
  partner_name?: string | null;
}

export interface ServiceCenterOperationHistoryRow {
  at?: string | null;
  by?: { id?: string | null; role?: string | null } | null;
  effective_from?: string | null;
  changed?: string[];
  before?: OperationSnapshot | null;
  after?: OperationSnapshot | null;
}

export interface ComplaintReply {
  author_id: string;
  author_role: string;
  /** Who wrote it (staff name) — set on replies posted since 2026-10. */
  author_name?: string | null;
  message: string;
  created_at: string;
}

export interface Complaint {
  id: string;
  customer_id: string;
  // Optional only for complaints created before booking_id became
  // mandatory — every complaint created going forward always has one.
  booking_id?: string | null;
  service_center_id?: string | null;
  subject: string;
  description: string;
  priority: "low" | "medium" | "high" | "urgent";
  status: "open" | "in_progress" | "resolved" | "closed";
  resolution_note?: string | null;
  replies?: ComplaintReply[];
  created_at: string;
  // Enriched by the backend for listing/detail display — never sent by the client.
  booking_number?: string | null;
  customer_name?: string | null;
  service_center_name?: string | null;
  // A society resident's issue (docs/SOCIETY_PLANS.md §9): tagged with the
  // society, its preset type and the car — no booking.
  category?: "society" | null;
  society_id?: string | null;
  society_name?: string | null;
  issue_type?: string | null;
  issue_label?: string | null;
  registration_number?: string | null;
  flat?: string | null;
}

export interface Review {
  id: string;
  booking_id: string;
  customer_id: string;
  captain_id?: string | null;
  // Legacy — present only on reviews written before the captain/service
  // split existed. Prefer captain_rating/service_rating below.
  rating?: number | null;
  comment?: string | null;
  // Absent for a job with no captain (done by the manager).
  captain_rating?: number | null;
  captain_comment?: string | null;
  service_rating: number;
  service_comment?: string | null;
  original_review?: Record<string, unknown> | null;
  edit_count?: number;
  created_at: string;
  updated_at?: string;
  is_deleted?: boolean;
  service_center_id?: string | null;
  // Denormalized by ReviewService._enrich — only populated on the admin/
  // manager listing endpoints (list_all_for_admin, list_for_center), not
  // on the customer's own reviewApi.mine().
  customer_name?: string | null;
  booking_number?: string | null;
  service_names?: string[] | null;
  combo_name?: string | null;
  vehicle_type_id?: string | null;
  captain_name?: string | null;
  service_center_name?: string | null;
}

export interface Notification {
  id: string;
  user_id: string;
  title: string;
  message: string;
  notification_type: string;
  reference_id?: string | null;
  is_read: boolean;
  created_at: string;
}

export interface InventoryItem {
  id: string;
  service_center_id: string;
  item_name: string;
  unit: string;
  quantity_available: number;
  reorder_level: number;
}

export type CouponStatus = "active" | "scheduled" | "inactive" | "used_up" | "expired";

export interface Coupon {
  id: string;
  code: string;
  description?: string | null;
  coupon_type: "flat" | "percentage";
  value: number;
  min_order_value: number;
  offer_kind?: "standard" | "free_addon_with_service";
  eligible_service_keywords?: string[];
  free_addon_keywords?: string[];
  max_discount_amount?: number | null;
  usage_limit_per_user?: number;
  total_usage_limit?: number | null;
  total_used?: number;
  is_active: boolean;
  /** Listed on the customer and public offers pages. */
  is_public?: boolean;
  /** Derived by the server (never stored): what the coupon is right now. */
  status?: CouponStatus;
  status_label?: string;
  valid_from: string;
  valid_until: string;
  // Use-type and restrictions (components/admin/CouponRulesFields.tsx).
  applies_to?: ("services" | "plans" | "society" | "custom")[];
  applicable_service_ids?: string[];
  applicable_vehicle_types?: string[];
  applicable_center_ids?: string[];
  first_booking_only?: boolean;
  new_customers_only?: boolean;
  allowed_customer_phones?: string[];
  allowed_weekdays?: number[];
  time_window_start?: string | null;
  time_window_end?: string | null;
  stackable_with_offers?: boolean;
  combine_with_plan?: boolean;
}
