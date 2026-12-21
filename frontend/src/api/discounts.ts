import { apiClient, type ApiSuccess } from "../lib/api-client";

/** One person (or the automatic city rule, staff_id null) in the Discounts Given report. */
export interface DiscountStaffRow {
  staff_id: string | null;
  staff_name: string;
  role?: string | null;
  plans: number;
  plan_extra_discount: number;
  plan_tier_discount: number;
  bookings: number;
  booking_discount: number;
  total: number;
}

export interface DiscountCenterRow {
  service_center_id: string | null;
  center_name?: string | null;
  plans: number;
  plan_tier_discount: number;
  plan_extra_discount: number;
  bookings: number;
  booking_discount: number;
  total: number;
}

export interface DiscountReport {
  period?: { from?: string | null; to?: string | null };
  plans: {
    count: number;
    list_price: number;
    tier_discount: number;
    extra_percent_discount: number;
    extra_amount_discount: number;
    extra_discount: number;
    discount_total: number;
    /** What the customers were charged — the figure revenue and finance count. */
    net: number;
    refunded?: number;
  };
  bookings: { count: number; amount: number };
  /** Paid above a discounted bill — a refund staff settle by hand (a discount never goes to a wallet). */
  refund_due?: { count: number; amount: number };
  total_given: number;
  given_by_staff: number;
  by_staff: DiscountStaffRow[];
  by_center: DiscountCenterRow[];
}

export interface DiscountParams {
  from?: string;
  to?: string;
  service_center_id?: string;
  staff_id?: string;
}

const clean = (p: DiscountParams) => Object.fromEntries(Object.entries(p).filter(([, v]) => v)) as DiscountParams;

export const discountApi = {
  /** Admin finance page. */
  finance: (params: DiscountParams) =>
    apiClient.get<ApiSuccess<DiscountReport>>("/admin/finance/discounts", { params: clean(params) }).then((r) => r.data.data),
  /** Admin dashboard (reports). */
  admin: (params: DiscountParams) =>
    apiClient.get<ApiSuccess<DiscountReport>>("/analytics/discounts", { params: clean(params) }).then((r) => r.data.data),
  /** A manager's own center. */
  center: (centerId: string, params: Omit<DiscountParams, "service_center_id">) =>
    apiClient.get<ApiSuccess<DiscountReport>>(`/analytics/center-discounts/${centerId}`, { params: clean(params) }).then((r) => r.data.data),
};
