import { apiClient, type ApiSuccess } from "../lib/api-client";
import type { RazorpayOrder } from "./payment";

/** Build Your Plan (POST /plans/build…): the customer picks a car type, washes and how many; the server prices it. */

export interface PlanTier {
  min_washes: number;
  percent: number;
}

export interface PlanBuildConfig {
  tiers: PlanTier[];
  max_per_service: number;
}

export interface PlanBuildItem {
  service_id: string;
  count: number;
}

/** Where — staff name a center (admin) or an address; a customer's center always comes from the address. */
export interface PlanBuildWhere {
  service_center_id?: string;
  address_id?: string;
  address?: { latitude?: number | null; longitude?: number | null; pincode?: string };
}

export interface PlanBuildQuoteBody extends PlanBuildWhere {
  vehicle_type_id: string;
  items: PlanBuildItem[];
  /** The visitor's chosen city — prices the quote until an address decides the center. */
  city?: string;
  /** Staff only: an extra discount on top of the city's tier % — a percent off what the tier left and/or rupees off. */
  extra_discount_percent?: number;
  extra_discount_amount?: number;
}

export interface PlanBuildLine {
  service_id: string;
  name: string;
  count: number;
  unit_price: number;
  line_total: number;
  online_only: boolean;
}

export interface PlanBuildQuote {
  /** null while the visitor is priced by city only (no address yet). */
  service_center_id: string | null;
  center_name?: string | null;
  /** "" = primary prices (no served city chosen). The center's own city: an internal key — customers see `display_city`. */
  city: string;
  /** The city the customer is told: their pick when the center covers it, else the location's own city. */
  display_city?: string;
  /** The discount tiers of this city. */
  tiers: PlanTier[];
  vehicle_type_id: string;
  vehicle_type_name?: string | null;
  lines: PlanBuildLine[];
  total_washes: number;
  discount_percent: number;
  subtotal: number;
  /** Everything taken off: the city tier + staff's extra. */
  discount_amount: number;
  tier_discount_amount: number;
  extra_discount_percent: number;
  extra_discount_percent_amount: number;
  extra_discount_amount: number;
  extra_discount_total: number;
  total: number;
  per_wash_effective: number;
  next_tier: { min_washes: number; percent: number; more_washes: number } | null;
}

export interface PlanBuildCar {
  vehicle_id?: string;
  registration_number?: string;
}

export interface PlanBuildCreateBody extends PlanBuildQuoteBody, PlanBuildCar {
  expected_total: number;
}

export interface PlanBuildCheckout extends RazorpayOrder {
  custom_plan_id: string;
  quote: PlanBuildQuote;
}

export interface PlanBuildStaffBody extends PlanBuildCreateBody {
  customer_id?: string;
  customer_phone?: string;
  customer_name?: string;
  payment: "link" | "cash";
  send_whatsapp: boolean;
  note?: string;
}

export interface PlanBuildStaffResult {
  payment: "link" | "cash";
  quote: PlanBuildQuote;
  short_url?: string;
  amount?: number;
  sent?: boolean;
  activated?: number;
  skipped?: number;
}

export interface PlanBuildSettings {
  plan_discount_tiers: PlanTier[];
  /** A city's OWN tiers, keyed by lowercase city; a city missing here follows the default. */
  plan_discount_tiers_by_city: Record<string, PlanTier[]>;
  fixed_plans_open: boolean;
}

export interface PlanBuildSettingsChange {
  plan_discount_tiers?: PlanTier[];
  /** {city: tiers} sets a city's own tiers, {city: null} puts it back on the default. */
  plan_discount_tiers_by_city?: Record<string, PlanTier[] | null>;
  fixed_plans_open?: boolean;
}

export const planBuilderApi = {
  config: (city?: string) => apiClient.get<ApiSuccess<PlanBuildConfig>>("/plans/build/config", { params: { city: city || undefined } }).then((r) => r.data.data),
  quote: (body: PlanBuildQuoteBody) => apiClient.post<ApiSuccess<PlanBuildQuote>>("/plans/build/quote", body).then((r) => r.data.data),
  create: (body: PlanBuildCreateBody) => apiClient.post<ApiSuccess<PlanBuildCheckout>>("/plans/build", body).then((r) => r.data.data),
  staff: (body: PlanBuildStaffBody) => apiClient.post<ApiSuccess<PlanBuildStaffResult>>("/plans/build/staff", body).then((r) => r.data.data),
  settings: () => apiClient.get<ApiSuccess<PlanBuildSettings>>("/plans/build/settings").then((r) => r.data.data),
  saveSettings: (body: PlanBuildSettingsChange) => apiClient.put<ApiSuccess<PlanBuildSettings>>("/plans/build/settings", body).then((r) => r.data.data),
};

export const PLAN_BUILD_CONFIG_KEY = ["plan-build-config"] as const;
export const PLAN_BUILD_SETTINGS_KEY = ["plan-build-settings"] as const;
