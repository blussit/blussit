import { apiClient, type ApiPaginated, type ApiSuccess } from "../lib/api-client";
import type { Complaint, Notification, PassExtension, Review, SubscriptionPlan, UserSubscription } from "../types";

/** One subscription row on the manager's center overview. */
export interface CenterSubscriptionRow {
  subscription_id: string;
  customer_id: string;
  customer_name: string;
  customer_phone?: string | null;
  plan_id?: string | null;
  plan_name: string;
  status?: string | null;
  vehicle_type?: string | null;
  vehicle_type_name?: string | null;
  /** The one wash a monthly pass covers — null on a legacy tier plan. */
  service_id?: string | null;
  service_name?: string | null;
  /** The plan's list price — NOT what this customer necessarily paid, see amount_paid. */
  purchased_price?: number | null;
  /** What was actually charged (after any discount/coupon) — always prefer this for display. */
  amount_paid?: number | null;
  discount_amount?: number | null;
  /** The sale: list price, the city's automatic discount, the staff's extra and who gave it (staff reports only). */
  list_price?: number | null;
  discount_percent?: number | null;
  tier_discount_share?: number | null;
  extra_discount_share?: number | null;
  extra_discount_percent?: number | null;
  discount_by_name?: string | null;
  discount_by_role?: string | null;
  coupon_code?: string | null;
  payment_method?: "online" | "cash" | null;
  remaining_service_count?: number | null;
  total_service_count?: number | null;
  start_date?: string | null;
  end_date?: string | null;
  days_left?: number | null;
  /** Society pass: days added after the plan month (max 10). */
  extension_days?: number;
  extended_until?: string | null;
  extensions?: PassExtension[];
  in_extension?: boolean;
}

/** Paging for the overview endpoints: KPIs/breakdowns cover everything,
 *  `rows` is one filtered page. */
export interface OverviewPageMeta {
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
}

export type SubscriptionStatusFilter = "" | "active" | "expiring" | "expired" | "cancelled";

export interface CenterSubscriptionOverview {
  kpis: { total: number; active: number; expiring_soon: number; expired: number };
  plan_breakdown: { plan_name: string; active_count: number }[];
  plans?: { plan_id: string; plan_name: string }[];
  rows: CenterSubscriptionRow[];
  meta?: OverviewPageMeta;
}

/** One row on the admin's "all purchased plans" view — every subscription
 *  platform-wide, who paid what and which center (if any) sold it. */
export interface AdminSubscriptionRow {
  subscription_id: string;
  customer_id: string;
  customer_name: string;
  customer_phone?: string | null;
  plan_id?: string | null;
  plan_name: string;
  status?: string | null;
  /** Car type the plan was bought for + the one wash it covers. */
  vehicle_type?: string | null;
  vehicle_type_name?: string | null;
  service_id?: string | null;
  service_name?: string | null;
  amount_paid?: number | null;
  discount_amount?: number | null;
  purchased_price?: number | null;
  /** The sale: list price, the city's automatic discount, the staff's extra and who gave it (staff reports only). */
  list_price?: number | null;
  discount_percent?: number | null;
  tier_discount_share?: number | null;
  extra_discount_share?: number | null;
  extra_discount_percent?: number | null;
  discount_by_name?: string | null;
  discount_by_role?: string | null;
  coupon_code?: string | null;
  payment_method?: "online" | "cash" | null;
  auto_renew: boolean;
  service_center_id?: string | null;
  service_center_name?: string | null;
  remaining_service_count?: number | null;
  total_service_count?: number | null;
  start_date?: string | null;
  end_date?: string | null;
  /** Society pass: days a manager/admin added after the plan month (max 10). */
  extension_days?: number;
  extended_until?: string | null;
  extensions?: PassExtension[];
  in_extension?: boolean;
}

export interface AdminSubscriptionOverview {
  kpis: { total: number; active: number; expired: number; total_revenue: number };
  plan_breakdown: { plan_name: string; count: number }[];
  /** Every plan that has at least one subscription — for the plan filter. */
  plans?: { plan_id: string; plan_name: string }[];
  rows: AdminSubscriptionRow[];
  meta?: OverviewPageMeta;
}

export interface SubscriptionUsageBooking {
  booking_id: string;
  booking_number?: string | null;
  status?: string | null;
  scheduled_date?: string | null;
  scheduled_slot?: string | null;
  total_amount?: number | null;
}

/** One row in the plan-revenue drill-down — an individual plan PAYMENT
 *  settled in the selected period (the exact same set KpiService's
 *  plan_revenue tile sums), not every subscription ever like
 *  AdminSubscriptionRow. */
export interface PlanPurchaseRow {
  id: string;
  customer_id?: string | null;
  customer_name: string;
  customer_phone?: string | null;
  plan_id?: string | null;
  plan_name: string;
  /** Car type + the one wash the pass covers ("Hatchback · Star Wash"). */
  vehicle_type?: string | null;
  vehicle_type_name?: string | null;
  service_id?: string | null;
  service_name?: string | null;
  amount: number;
  discount?: number | null;
  /** A custom/builder plan's sale: list price, city discount, staff extra and who gave it. */
  list_price?: number | null;
  tier_discount?: number | null;
  extra_discount?: number | null;
  extra_discount_percent?: number | null;
  discount_by_name?: string | null;
  coupon_code?: string | null;
  payment_method?: string | null;
  subscription_id?: string | null;
  created_at: string;
}

export interface SubscriptionUsageHistory {
  subscription_id: string;
  remaining_service_count?: number | null;
  total_service_count?: number | null;
  last_used_at?: string | null;
  bookings: SubscriptionUsageBooking[];
}

/** What a monthly pass would cost for one car + one service. Priced by the
 *  same backend code that charges for it. */
export interface PassQuote {
  plan_id: string;
  plan_name: string;
  vehicle_id: string;
  vehicle_type: string;
  service_id: string;
  service_name: string;
  visits: number;
  price_per_wash: number;
  price: number;
  discount_percent: number;
  /** This car already has a live pass — one car carries one pass. */
  vehicle_has_pass: boolean;
}

/** Live price for the manager's "sell a plan" form — see
 *  PaymentService.manager_subscription_preview. No side effects. */
export interface ManagerOfferPreview {
  plan_name: string;
  service_name: string;
  visits: number;
  price_per_wash: number;
  base_price: number;
  discount: number;
  final_price: number;
  /** null = no coupon code typed yet. */
  coupon_valid: boolean | null;
  coupon_error?: string | null;
  customer_exists: boolean;
  /** This phone already holds a live pass for this vehicle type + service. */
  already_has_pass: boolean;
  /** The most "₹ off" this user may give (managers: 50% of the price). */
  max_discount?: number;
}

export interface ManagerOfferPayload {
  customer_name: string;
  customer_phone: string;
  plan_id: string;
  vehicle_type: string;
  service_id: string;
  recurring: boolean;
  payment_method: "link" | "cash";
  discount_amount?: number;
  coupon_code?: string;
  send_whatsapp: boolean;
}

export interface ManagerOfferResult {
  kind: "link" | "autopay" | "cash";
  recurring: boolean;
  amount: number;
  short_url?: string;
  order_id?: string;
  subscription?: UserSubscription;
}

export interface PlanEnquiryPayload {
  name: string;
  phone: string;
  vehicle_count: number;
  services_wanted: string;
  washes_per_month?: number;
  preferred_time?: string;
  notes?: string;
}

export const subscriptionApi = {
  quotePass: (payload: { plan_id: string; vehicle_id?: string; vehicle_type?: string; service_id: string }) =>
    apiClient.post<ApiSuccess<PassQuote>>("/subscriptions/quote", payload).then((r) => r.data.data),
  submitEnquiry: (payload: PlanEnquiryPayload) =>
    apiClient.post<ApiSuccess<null>>("/subscriptions/enquiries", payload).then((r) => r.data),
  centerOverview: (
    centerId: string,
    params?: { page?: number; page_size?: number; search?: string; status?: SubscriptionStatusFilter; plan_id?: string },
  ) =>
    apiClient
      .get<ApiSuccess<CenterSubscriptionOverview>>(`/subscriptions/center/${centerId}/overview`, { params: { ...params, status: params?.status || undefined } })
      .then((r) => r.data.data),
  /** Admin-only: every plan ever purchased or granted, platform-wide. */
  adminOverview: (params?: { page?: number; page_size?: number; search?: string; status?: SubscriptionStatusFilter; plan_id?: string }) =>
    apiClient
      .get<ApiSuccess<AdminSubscriptionOverview>>("/subscriptions/admin/overview", { params: { ...params, status: params?.status || undefined } })
      .then((r) => r.data.data),
  /** Admin-only: individual plan payments settled in a period — the
   *  plan-revenue tile's drill-down. Same `period`/`start`/`end` shape as
   *  bookingApi.all(), so a dashboard tile's number and this list agree. */
  planPurchases: (params: {
    period?: string; start?: string; end?: string; page?: number; page_size?: number;
    service_center_id?: string; plan_id?: string; service_id?: string; vehicle_type?: string;
  }) =>
    apiClient.get<ApiPaginated<PlanPurchaseRow>>("/subscriptions/admin/plan-purchases", { params }).then((r) => r.data),
  /** Same shape, scoped to one center — a manager's own Plans tab. */
  centerPlanPurchases: (centerId: string, params: { period?: string; start?: string; end?: string; page?: number; page_size?: number }) =>
    apiClient.get<ApiPaginated<PlanPurchaseRow>>(`/subscriptions/center/${centerId}/plan-purchases`, { params }).then((r) => r.data),
  /** One plan's spend history — when it was last used, bookings that drew on it. */
  usageHistory: (subscriptionId: string) =>
    apiClient.get<ApiSuccess<SubscriptionUsageHistory>>(`/subscriptions/${subscriptionId}/usage`).then((r) => r.data.data),
  plans: (activeOnly = true) =>
    apiClient.get<ApiSuccess<SubscriptionPlan[]>>("/subscription-plans", { params: { active_only: activeOnly } }).then((r) => r.data.data),
  mySubscriptions: () => apiClient.get<ApiSuccess<UserSubscription[]>>("/subscriptions/my").then((r) => r.data.data),
  forCustomer: (customerId: string) =>
    apiClient.get<ApiSuccess<UserSubscription[]>>(`/subscriptions/customer/${customerId}`).then((r) => r.data.data),
  cancel: (id: string) => apiClient.post<ApiSuccess<UserSubscription>>(`/subscriptions/${id}/cancel`).then((r) => r.data.data),
  upgrade: (id: string, newPlanId: string) =>
    apiClient.post<ApiSuccess<UserSubscription>>(`/subscriptions/${id}/upgrade`, { new_plan_id: newPlanId }).then((r) => r.data.data),
  /** Turn auto-pay OFF (the mandate is cancelled at the end of the cycle
   *  already paid for). Turning it back ON needs a fresh authorisation and
   *  is refused by the API — buy the plan again to restart it. */
  setAutoPay: (id: string, enabled: boolean) =>
    apiClient.post<ApiSuccess<UserSubscription>>(`/subscriptions/${id}/auto-pay`, { enabled }).then((r) => r.data.data),
  /** Manager/admin sells a plan: a WhatsApp payment link (one-time,
   *  optionally discounted/coupon'd), a full-rate auto-pay link, or cash
   *  collected on the spot. See PaymentService.manager_subscription_offer. */
  managerOfferPreview: (payload: Partial<ManagerOfferPayload>) =>
    apiClient.post<ApiSuccess<ManagerOfferPreview>>("/subscriptions/manager-offers/preview", payload).then((r) => r.data.data),
  managerOfferCreate: (payload: ManagerOfferPayload) =>
    apiClient.post<ApiSuccess<ManagerOfferResult>>("/subscriptions/manager-offers", payload).then((r) => r.data.data),
  managerOfferVoid: (orderId: string) =>
    apiClient.post<ApiSuccess<{ voided: boolean }>>(`/subscriptions/manager-offers/${orderId}/void`).then((r) => r.data.data),
  /** Stop SELLING a plan — is_active only, price/contents untouched.
   *  Manager-safe (unlike the full PUT edit, which stays admin-only). */
  discontinuePlan: (planId: string) =>
    apiClient.post<ApiSuccess<SubscriptionPlan>>(`/subscription-plans/${planId}/discontinue`).then((r) => r.data.data),
};

export const reviewApi = {
  /** Newest 100 — or, with ids, exactly those bookings' reviews. */
  mine: (bookingIds?: string[]) =>
    apiClient
      .get<ApiSuccess<Review[]>>("/reviews/my", { params: bookingIds?.length ? { booking_ids: bookingIds.join(",") } : undefined })
      .then((r) => r.data.data),
  create: (payload: { booking_id: string; captain_rating?: number; captain_comment?: string; service_rating: number; service_comment?: string }) =>
    apiClient.post<ApiSuccess<Review>>("/reviews", payload).then((r) => r.data.data),
  update: (id: string, payload: { captain_rating?: number; captain_comment?: string; service_rating?: number; service_comment?: string }) =>
    apiClient.put<ApiSuccess<Review>>(`/reviews/${id}`, payload).then((r) => r.data.data),
  remove: (id: string) => apiClient.delete(`/reviews/${id}`).then((r) => r.data),
  captainSummary: (captainId: string) =>
    apiClient.get<ApiSuccess<{ avg_rating: number; count: number }>>(`/reviews/captain/${captainId}/summary`).then((r) => r.data.data),
  captainReviews: (captainId: string) =>
    apiClient.get<ApiSuccess<Review[]>>(`/reviews/captain/${captainId}`).then((r) => r.data.data),
  forBooking: (bookingId: string) => apiClient.get<ApiSuccess<Review | null>>(`/reviews/booking/${bookingId}`).then((r) => r.data.data),
  // Denormalized (customer/captain/service-center names resolved) —
  // Section 12's Reviews page for admin (all centers) / manager (own
  // center only, backend-enforced).
  forCenter: (serviceCenterId: string, params?: { page?: number; page_size?: number }) =>
    apiClient.get<ApiPaginated<Review>>(`/reviews/center/${serviceCenterId}`, { params }).then((r) => r.data),
  forAdmin: (params?: {
    page?: number; page_size?: number; include_deleted?: boolean;
    service_center_id?: string; captain_id?: string; min_rating?: number;
  }) =>
    apiClient.get<ApiPaginated<Review>>("/reviews/admin/all", { params }).then((r) => r.data),
};

export const notificationApi = {
  list: (params?: { unread_only?: boolean; history?: boolean; fresh?: boolean; page?: number; page_size?: number }) =>
    apiClient.get<ApiPaginated<Notification> & { unread_count: number }>("/notifications", { params }).then((r) => r.data),
  markRead: (id: string) => apiClient.post<ApiSuccess<Notification>>(`/notifications/${id}/read`).then((r) => r.data.data),
  markAllRead: () => apiClient.post("/notifications/read-all").then((r) => r.data),
};

export const complaintApi = {
  create: (payload: { booking_id: string; subject: string; description: string; priority?: string }) =>
    apiClient.post<ApiSuccess<Complaint>>("/complaints", payload).then((r) => r.data.data),
  mine: (params?: { page?: number; page_size?: number }) =>
    apiClient.get<ApiPaginated<Complaint>>("/complaints/my", { params }).then((r) => r.data),
  /** `search`: subject, booking number, or the customer's name/phone. */
  /** `category`: "society" = society residents' issues, "booking" = the rest. */
  forCenter: (serviceCenterId: string, params?: { status?: string; page?: number; page_size?: number; search?: string; category?: "society" | "booking"; society_id?: string }) =>
    apiClient.get<ApiPaginated<Complaint>>(`/complaints/center/${serviceCenterId}`, { params }).then((r) => r.data),
  all: (params?: {
    status?: string; page?: number; page_size?: number; period?: string; start?: string; end?: string;
    search?: string; service_center_id?: string; category?: "society" | "booking"; society_id?: string;
  }) => apiClient.get<ApiPaginated<Complaint>>("/complaints", { params }).then((r) => r.data),
  /** One ticket with its current thread (customer owner, own-center manager, admin). */
  get: (id: string) => apiClient.get<ApiSuccess<Complaint>>(`/complaints/${id}`).then((r) => r.data.data),
  update: (id: string, payload: { status?: string; priority?: string; resolution_note?: string }) =>
    apiClient.put<ApiSuccess<Complaint>>(`/complaints/${id}`, payload).then((r) => r.data.data),
  reply: (id: string, payload: { message: string; status?: string }) =>
    apiClient.post<ApiSuccess<Complaint>>(`/complaints/${id}/reply`, payload).then((r) => r.data.data),
};
