import { apiClient, type ApiPaginated, type ApiSuccess } from "../lib/api-client";
import type { Booking, EquipmentUsed, TravelQuote } from "../types";
import type { CancellationChargePreview, LateCancellationCharge } from "./charges";

/** Staff cancel options: the customer asked to cancel (late-cancellation
 *  charge applies), and the amount (0..the policy amount). */
export interface StaffCancelOptions {
  at_customer_request?: boolean;
  charge_amount?: number;
}

/** One vehicle TYPE on a quick booking — "2 SUVs, Foam Wash". */
export interface QuickBookingLine {
  vehicle_type: string;
  quantity: number;
  service_ids: string[];
  service_quantities?: Record<string, number>;
  /** Default true (every existing caller keeps auto-applying the
   *  customer's matching pass, nothing to pick). A manager's booking/log
   *  form sends false for a line they explicitly unticked "use this
   *  customer's plan?" for. */
  use_subscription?: boolean;
  /** An explicit car-bound pass (custom plan / society): the saved car and
   *  the pass to use for it. Never auto-applied; quantity must be 1. */
  vehicle_id?: string;
  subscription_id?: string;
}

export interface QuickBookingPayload {
  /** Staff: the center the job is booked into (empty = the one serving the address). */
  service_center_id?: string;
  /** The chosen city, before an address is known. */
  city?: string;
  customer_name: string;
  customer_phone: string;
  /** Exactly one of these. */
  address_id?: string;
  address?: {
    line1: string;
    landmark?: string;
    city?: string;
    state?: string;
    /** Optional when latitude/longitude are given (pin with no postal code). */
    pincode?: string;
    latitude?: number | null;
    longitude?: number | null;
  };
  lines: QuickBookingLine[];
  scheduled_date: string;
  scheduled_slot: string;
  payment_method?: "cash" | "online";
  coupon_code?: string;
  customer_notes?: string;
  alternate_contact_name?: string;
  alternate_contact_phone?: string;
  /** Manager booking only: a variable amount for a request that isn't on the price list, and what it is for. */
  extra_charge?: number;
  extra_charge_note?: string;
  /** Staff only (manager-quick): "Discount (If Any)" — whole rupees off the visit, applied right after it is booked. */
  discount_amount?: number;
  discount_reason?: string;
  hold_key?: string;
  /** Proof of the phone, same kinds login uses — required for anonymous
   *  website bookings: our own OTP code, or the MSG91 widget access token. */
  phone_otp?: string;
  phone_access_token?: string;
  /** The total the customer was shown (the live quote). The server refuses
   *  with 409 PRICE_CHANGED (and the new total) if its price differs. */
  expected_total?: number;
  /** The customer ticked "I will provide Electricity & Water" (sent only when the visit needs them; the server ignores it today). */
  utilities_ack?: boolean;
}

export type PhoneProof = Pick<QuickBookingPayload, "phone_otp" | "phone_access_token">;

/** A job the manager already did himself — saved directly as done. */
export interface ManagerLogPayload {
  customer_name: string;
  customer_phone: string;
  lines: QuickBookingLine[];
  /** YYYY-MM-DD, today or earlier. */
  scheduled_date: string;
  /** HH:MM — filed under the center's slot that contains it. */
  service_time: string;
  /** Where it was done — a saved address of this customer, a new pinned/typed one, or plain text. */
  address_line?: string;
  address_id?: string;
  address?: { line1: string; city?: string; state?: string; pincode?: string; latitude?: number | null; longitude?: number | null };
  landmark?: string;
  payment_method: "cash" | "online";
  /** "How Was It Paid?" — paid_cash / paid_online / not_paid (the whole bill is then due; a reason is required). */
  payment_outcome?: "paid_cash" | "paid_online" | "not_paid";
  unpaid_reason?: string;
  customer_notes?: string;
  /** Rupees taken off the whole bill (optional) — the saved total is what was actually paid. */
  discount_amount?: number;
  /** Tip the customer gave (optional) — added to the job's total and revenue. */
  tip_amount?: number;
  /** true = the customer gets ONE WhatsApp: "service is done". */
  send_whatsapp: boolean;
  /** Who washed it (optional) — with none, nobody earns commission. */
  captain_id?: string;
  /** The captain's cut in paise (the form takes rupees) — at most 70% of the job. */
  commission_amount_paise?: number;
  /** Admin only — he has no center of his own, so he must pick one. */
  service_center_id?: string;
}

/** "Discount (If Any)" entered by staff with a booking action — whole rupees off the bill (never money received). The server
 *  applies it through the one discount writer and enforces the caps. */
/** "How Was It Paid?" fields the staff completion endpoints take (see components/shared/PaymentOutcomeField). */
export interface StaffPaymentFields {
  payment_outcome?: "paid_cash" | "paid_online" | "part_paid" | "not_paid";
  amount_received?: number;
  payment_method?: "cash" | "online";
  unpaid_reason?: string;
}

export interface StaffDiscount {
  discount_amount?: number;
  discount_reason?: string;
}

/** Who did a manager-closed job and what they earn on it (optional). */
export interface DoneCommission {
  captain_id?: string;
  commission_amount_paise?: number;
}

/** What POST /bookings/quick returns — one shape for one car or many. */
export interface QuickBookingResult {
  booking_group_id: string | null;
  bookings: Booking[];
  vehicle_count: number;
  total_amount: number;
  /** The 4-digit code the captain asks for on arrival. */
  service_code: string | null;
  booking_numbers: string[];
  scheduled_date: string;
  scheduled_slot: string;
  /** "Pay online" bookings wait for this link to be paid before they're real. */
  awaiting_payment: boolean;
  payment_link: string | null;
  customer_id: string;
  confirmation_token?: string;
  /** A previous late-cancellation charge added to this visit (in total_amount). */
  cancellation_charge?: number;
  payment_method?: "cash" | "online" | string;
  /** Staff booking: the discount that was applied, or why it could not be (the booking itself was still created). */
  discount_applied?: number;
  discount_error?: string;
}

/** What POST /bookings/quote asks — the same lines a booking sends. */
export interface BookingQuotePayload {
  /** Staff: the center the job is booked into (empty = the one serving the address). */
  service_center_id?: string;
  /** The chosen city, before an address is known. */
  city?: string;
  /** Staff / anonymous: whose first-wash status (and, staff only, plans) to use. */
  customer_phone?: string;
  lines: QuickBookingLine[];
  address_id?: string;
  address?: { latitude?: number | null; longitude?: number | null; pincode?: string };
  coupon_code?: string;
  /** "log" = a manager-logged done job (no distance charge / prepaid rule / coupon). */
  mode?: "book" | "log";
  /** Staff only: the extra amount the manager is adding, so the total includes it. */
  extra_charge?: number;
  scheduled_date?: string;
  service_time?: string;
}

/** The bill the booking WILL get — computed by the same code that prices it. */
export interface BookingQuote {
  /** Staff chose a center that doesn't normally serve this address. */
  center_warning?: string | null;
  vehicle_count: number;
  first_time_eligible: boolean;
  /** false = the first-wash price was assumed, not checked against the
   *  customer's number (anonymous quote) — so it isn't final yet. */
  first_time_confirmed?: boolean;
  lines: {
    line_index: number;
    vehicle_type: string;
    quantity: number;
    /** After any first-wash price, before plan/coupon. */
    subtotal: number;
    regular_subtotal: number;
    plan_discount: number;
    coupon_discount: number;
    /** Cars on this line a plan pays for. */
    plan_covered: number;
    total: number;
    /** Passes that paid for this line. */
    subscription_ids?: string[];
    /** What the plan pays for on this line (server prices). */
    plan_covers?: { service_id: string; name: string; qty: number; amount: number }[];
    /** What is charged on top of the plan (add-ons), per service. */
    plan_extras?: { service_id: string; name: string; qty: number; amount: number; is_addon?: boolean }[];
    plan_extras_total?: number;
    /** Set when a plan exists but covers a different car type / wash: "Your plan covers Hatchback Star Wash only — …". */
    plan_note?: string | null;
  }[];
  subtotal: number;
  regular_subtotal: number;
  first_time_savings: number;
  plan_discount: number;
  /** The plan's part and the paid add-ons on plan-covered cars. */
  plan_covered_total?: number;
  plan_extras_total?: number;
  coupon_code: string | null;
  coupon_discount: number;
  coupon_error: string | null;
  travel: TravelQuote | null;
  travel_charge: number;
  /** The manager's extra amount (inside total_amount). */
  extra_charge?: number;
  /** The visit charges travel but no address was given yet. */
  travel_pending: boolean;
  /** A previous late-cancellation charge on the customer's account —
   *  INCLUDED in total_amount. */
  cancellation_charge?: number;
  total_amount: number;
  prepaid_service: string | null;
  online_only: boolean;
}

/** Server-side manager-queue filters for GET /bookings/center/{id}. */
export type CenterQueueScope = "needs_captain" | "open_issues" | "location_warnings" | "attention" | "active" | "late_starts";
export type CenterQueueSort = "scheduled_asc" | "scheduled_desc" | "created_desc";

/** What the device says about a fix; the server cross-checks it (never trusts it alone). */
export interface GpsFix {
  // Both absent when the phone couldn't give a position: the step still goes
  // through (the server flags it to the manager — location never blocks).
  latitude?: number;
  longitude?: number;
  accuracy_m?: number;
  fix_at?: string;
  speed_mps?: number;
  heading_deg?: number;
  altitude_m?: number;
  secure_context?: boolean;
  permission_state?: string;
}

export interface HeadingPayload extends GpsFix {
  equipment_used?: EquipmentUsed[];
}

export interface PhotoCapturePayload extends GpsFix {
  image_url: string;
}

export type GeoStep = "heading" | "arrival" | "start" | "complete";

export interface GeoApproval {
  id: string;
  step: GeoStep;
  status: "pending" | "approved" | "denied" | "used";
  requested_at?: string;
  reason?: string | null;
  decided_by_name?: string | null;
  decided_at?: string | null;
  expires_at?: string | null;
}

export interface GeoCheckRecord {
  status: "verified" | "override" | "unpinned" | "unverified" | "confirmed";
  distance_m?: number | null;
  allowed_m?: number | null;
  accuracy_m?: number | null;
  reasons?: string[];
  override_by_name?: string | null;
  override_reason?: string | null;
}

export interface GeoStatus {
  checks: Partial<Record<GeoStep, GeoCheckRecord>>;
  suspect: boolean;
  suspect_reasons: string[];
  override: boolean;
  refusals: number;
  approvals: GeoApproval[];
  waiting_step: GeoStep | null;
  approval: { status: "none" | "pending" | "approved" | "denied" | "expired"; reason?: string | null };
}

export interface EligibleCaptain {
  captain_id: string;
  full_name: string;
  eligible: boolean;
  reason?: string | null;
  // From the captain's last known GPS position — either a discrete capture
  // (heading-out, before/after photo) or, while they have an active job, a
  // periodic location ping (see the "captain-location:{id}" WebSocket
  // channel / staffDirectoryApi.pingLocation) refreshing it every ~25s.
  // null if they have no capture yet, or the booking's address has no
  // coordinates to compare against.
  distance_km?: number | null;
  latitude?: number | null;
  longitude?: number | null;
  last_location_at?: string | null;
  is_on_job?: boolean;
  current_job_count?: number;
  // Road distance/ETA (Routes API, traffic-aware) computed server-side for
  // located captains — the dispatcher-facing number; distance_km above is
  // the straight-line fallback.
  road_km?: number | null;
  eta_minutes?: number | null;
  eta_source?: string | null;
}

export const bookingApi = {
  /** Our own OTP for a phone with no account yet (WhatsApp / SMS from the
   *  backend). The MSG91 widget path needs no backend call to send. */
  requestPhoneOtp: (phone: string, channel: "whatsapp" | "sms" = "whatsapp") =>
    apiClient
      .post<{ data: { otp_sent: boolean; channel?: "whatsapp" | "sms"; cooldown_seconds?: number } }>("/bookings/verify-phone/request", { phone, channel })
      .then((r) => r.data.data),

  /** The quick-booking model: name + phone + what/where/when. Anonymous
   *  callers carry phone_otp / phone_access_token; a signed-in customer books
   *  under their own account. */
  quick: (payload: QuickBookingPayload) => apiClient.post<ApiSuccess<QuickBookingResult>>("/bookings/quick", payload).then((r) => r.data.data),
  /** A job the manager did himself: saved as completed, no captain / photos. */
  managerLogCompleted: (payload: ManagerLogPayload) =>
    apiClient.post<ApiSuccess<QuickBookingResult>>("/bookings/manager-log-completed", payload).then((r) => r.data.data),
  /** The manager did this (not-yet-started) booking himself — closes it, whole visit. */
  markDone: (id: string, sendWhatsapp: boolean, commission: DoneCommission = {}, discount: StaffDiscount = {}, payment: StaffPaymentFields = {}) =>
    apiClient.post<ApiSuccess<{ completed: number; booking_numbers: string[] }>>(`/bookings/${id}/mark-done`, { send_whatsapp: sendWhatsapp, ...commission, ...discount, ...payment }).then((r) => r.data.data),
  /** Same shape, booked by a manager/admin on a customer's behalf. */
  managerQuick: (payload: QuickBookingPayload) =>
    apiClient.post<ApiSuccess<QuickBookingResult>>("/bookings/manager-quick", payload).then((r) => r.data.data),

  myBookings: (params?: { status?: string; page?: number; page_size?: number }) =>
    apiClient.get<ApiPaginated<Booking>>("/bookings/my", { params }).then((r) => r.data),

  /** scope "active": jobs still to do, soonest first. "history": completed/cancelled, newest first. */
  myJobs: (params?: { status?: string; scope?: "active" | "history" | "all"; page?: number; page_size?: number }) =>
    apiClient.get<ApiPaginated<Booking>>("/bookings/my-jobs", { params }).then((r) => r.data),

  forCenter: (
    serviceCenterId: string,
    params?: {
      status?: string; page?: number; page_size?: number; period?: string; start?: string; end?: string; date_field?: "created" | "completed";
      scope?: CenterQueueScope; date_from?: string; date_to?: string; q?: string; sort?: CenterQueueSort; service_id?: string;
      /** Admin Money Review: only the bookings the review scan marked (money that does not add up). */
      needs_money_review?: boolean;
      /** 'Completed, Payment Due': done washes that still owe money (the DUE bucket every report uses). */
      payment_due?: boolean;
    },
  ) => apiClient.get<ApiPaginated<Booking>>(`/bookings/center/${serviceCenterId}`, { params }).then((r) => r.data),

  /** The bill before booking — same code that prices the booking. */
  quote: (payload: BookingQuotePayload) => apiClient.post<ApiSuccess<BookingQuote>>("/bookings/quote", payload).then((r) => r.data.data),

  all: (params?: {
    status?: string; service_center_id?: string; page?: number; page_size?: number;
    period?: string; start?: string; end?: string; date_field?: "created" | "completed";
    service_id?: string; vehicle_type?: string; source?: string;
    /** Completed-or-not bookings that still owe money (the same due bucket every report uses). */
    payment_due?: boolean;
  }) => apiClient.get<ApiPaginated<Booking>>("/bookings", { params }).then((r) => r.data),

  get: (id: string) => apiClient.get<ApiSuccess<Booking>>(`/bookings/${id}`).then((r) => r.data.data),

  /** Admin-only recycle bin. Never blocked by attached captain-wallet
   *  money / a paid online payment / a complaint — that gate is on
   *  permanentlyDelete instead, see BookingService.soft_delete_booking. */
  recycleBin: (params?: { page?: number; page_size?: number }) =>
    apiClient.get<ApiPaginated<Booking>>("/bookings/recycle-bin", { params }).then((r) => r.data),
  softDelete: (id: string) => apiClient.post<ApiSuccess<{ deleted_count: number }>>(`/bookings/${id}/delete`).then((r) => r.data.data),
  restore: (id: string) => apiClient.post<ApiSuccess<{ restored_count: number }>>(`/bookings/${id}/restore`).then((r) => r.data.data),
  permanentlyDelete: (id: string, force = false) =>
    apiClient.delete<ApiSuccess<{ deleted_count: number }>>(`/bookings/${id}/permanent`, { params: { force } }).then((r) => r.data.data),

  assignCaptain: (id: string, captainId: string) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/assign-captain`, { captain_id: captainId }).then((r) => r.data.data),

  reassignCaptain: (id: string, captainId: string) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/reassign-captain`, { captain_id: captainId }).then((r) => r.data.data),

  /** The manager delivering this booking personally — see BookingService.self_assign. */
  selfAssign: (id: string) =>
    apiClient.post<ApiSuccess<{ claimed: number; booking_numbers: string[] }>>(`/bookings/${id}/self-assign`).then((r) => r.data.data),

  /** Every vehicle on one visit, enriched like a single booking. */
  getGroup: (groupId: string) =>
    apiClient.get<ApiSuccess<Booking[]>>(`/bookings/group/${groupId}`).then((r) => r.data.data),

  /** One decision for the whole visit. */
  switchGroupToCash: (groupId: string) =>
    apiClient.post<ApiSuccess<{ switched_count: number }>>(`/bookings/group/${groupId}/switch-to-cash`).then((r) => r.data.data),

  cancelGroup: (groupId: string, reason: string, options?: StaffCancelOptions) =>
    apiClient
      .post<ApiSuccess<{ cancelled_count: number; late_cancellation_charge?: LateCancellationCharge | null }>>(`/bookings/group/${groupId}/cancel`, { reason, ...options })
      .then((r) => r.data.data),

  /** What cancelling now would add to the customer's next booking.
   *  `wholeVisit` previews the visit cancel. */
  cancellationChargePreview: (id: string, wholeVisit = false) =>
    apiClient
      .get<ApiSuccess<CancellationChargePreview>>(`/bookings/${id}/cancellation-charge-preview`, { params: { whole_visit: wholeVisit } })
      .then((r) => r.data.data),

  /** Too many wrong arrival codes locked the visit — manager/admin reset. */
  unlockArrivalCode: (id: string) => apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/unlock-arrival-code`).then((r) => r.data.data),

  /** "I couldn't finish paying online — let me pay the captain instead."
   *  Confirms a still-unpaid booking as a cash booking. */
  switchToCash: (id: string) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/switch-to-cash`).then((r) => r.data.data),

  cancel: (id: string, reason: string, options?: StaffCancelOptions) =>
    apiClient
      .post<ApiSuccess<Booking & { late_cancellation_charge?: LateCancellationCharge | null }>>(`/bookings/${id}/cancel`, { reason, ...options })
      .then((r) => r.data.data),

  reschedule: (id: string, scheduled_date: string, scheduled_slot: string) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/reschedule`, { scheduled_date, scheduled_slot }).then((r) => r.data.data),

  /** Notes / alternate contact only — never price, capacity or
   *  assignment. Locked once the booking is completed or cancelled. */
  updateDetails: (id: string, payload: { customer_notes?: string; alternate_contact_name?: string; alternate_contact_phone?: string }) =>
    apiClient.patch<ApiSuccess<Booking>>(`/bookings/${id}/details`, payload).then((r) => r.data.data),

  // Captain job-progression flow — geo-tagged & time-gated, mirrors backend/LOGIC_README.md
  captainCancel: (id: string, reason: string) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/captain-cancel`, { reason }).then((r) => r.data.data),

  startHeading: (id: string, payload: HeadingPayload) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/heading`, payload).then((r) => r.data.data),

  // "I've reached" + plate check in one press — carries the device GPS so
  // the backend can geofence-check the arrival like it does the photos.
  // Quick-booking model: the customer's 4-digit service code is the
  // arrival check (a plate is accepted only for older saved-vehicle bookings).
  verifyVehicle: (id: string, check: { service_code?: string; registration_number?: string }, location?: GpsFix) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/verify-vehicle`, { ...check, ...location }).then((r) => r.data.data),

  resolveIssue: (id: string, note?: string) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/resolve-issue`, { note }).then((r) => r.data.data),

  updatePriority: (id: string, priority: "high" | "medium" | "low") =>
    apiClient.patch<ApiSuccess<Booking>>(`/bookings/${id}/priority`, { priority }).then((r) => r.data.data),

  captureBeforePhoto: (id: string, payload: PhotoCapturePayload) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/before-photo`, payload).then((r) => r.data.data),

  captureAfterPhoto: (id: string, payload: PhotoCapturePayload) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/after-photo`, payload).then((r) => r.data.data),

  /** Manager / admin: "Ignore" the red location warning (idempotent; own center / admin). */
  ignoreLocationWarning: (id: string, note?: string) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/location-warning/ignore`, { note }).then((r) => r.data.data),

  /** Manager / admin: confirm the arrival for a captain who is stuck at the door (reason required). */
  markArrived: (id: string, reason: string) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/mark-arrived`, { reason }).then((r) => r.data.data),

  /** Manager / admin: complete the job for a stuck captain — he stays the earner. `payment` says how
   *  any amount due was collected: cash / online (the manager took it) or captain (he collects it). */
  completeForCaptain: (id: string, reason: string, payment?: "cash" | "online" | "captain", discount: StaffDiscount = {}, outcome: StaffPaymentFields = {}) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/complete-for-captain`, { reason, payment, ...discount, ...outcome }).then((r) => r.data.data),
  /** Record Payment: money received on a COMPLETED booking that still shows Payment Due (manager own center / admin). */
  recordStaffPayment: (id: string, body: { amount: number; method: "cash" | "online"; note?: string; idempotency_key?: string }) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/staff-payment`, body).then((r) => r.data),

  geoStatus: (id: string) => apiClient.get<ApiSuccess<GeoStatus>>(`/bookings/${id}/geo-status`).then((r) => r.data.data),

  reportRisk: (id: string, note?: string) =>
    apiClient.post<ApiSuccess<Booking>>(`/bookings/${id}/report-risk`, { note }).then((r) => r.data.data),

  eligibleCaptains: (id: string) =>
    apiClient.get<ApiSuccess<EligibleCaptain[]>>(`/bookings/${id}/eligible-captains`).then((r) => r.data.data),
};

export type TravelStatus = {
  status: string;
  store_to_customer: { km: number; minutes: number | null; source: string } | null;
  captain_to_customer: { km: number; minutes: number | null; source: string; captain_name: string | null; location_updated_at: string | null } | null;
};

export const travelStatusApi = {
  get: (bookingId: string) =>
    apiClient.get<ApiSuccess<TravelStatus>>(`/bookings/${bookingId}/travel-status`).then((r) => r.data.data),
};
