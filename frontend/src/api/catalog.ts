import { apiClient, type ApiPaginated, type ApiSuccess } from "../lib/api-client";
import { getPriceCity } from "../lib/city";
import type { BookingPolicy, Category, CityPrice, ComboOffer, Service, ServiceCenter, ServiceIncludeItem, SlotAvailability, TravelQuote, VehicleTypeOption } from "../types";

export const catalogApi = {
  categories: (activeOnly = true) =>
    apiClient.get<ApiSuccess<Category[]>>("/categories", { params: { active_only: activeOnly } }).then((r) => r.data.data),

  /** Priced for the chosen city. `active_only: false` is an editor's list: every price, no city. */
  services: (params?: { category_id?: string; vehicle_type?: string; search?: string; active_only?: boolean; page?: number; page_size?: number; city?: string }) => {
    const city = params?.city ?? (params?.active_only === false ? "" : getPriceCity());
    return apiClient.get<ApiPaginated<Service>>("/services", { params: { ...params, city: city || undefined } }).then((r) => r.data);
  },

  service: (id: string) => apiClient.get<ApiSuccess<Service>>(`/services/${id}`, { params: { city: getPriceCity() || undefined } }).then((r) => r.data.data),

  /** What an existing booking can still take: its city's services at its prices, add-on rules applied. */
  addableServices: (bookingId: string) =>
    apiClient.get<ApiSuccess<Service[]>>(`/bookings/${bookingId}/addable-services`).then((r) => r.data.data),

  /** The "what's included" tiles (picture + tag). Visitors get the active ones; admins can ask for all. */
  includeItems: (activeOnly = true) =>
    apiClient.get<ApiSuccess<ServiceIncludeItem[]>>("/service-includes", { params: { active_only: activeOnly } }).then((r) => r.data.data),
};

/**
 * The services a PLAN is built from. A plan costs the same in every city, so its menu reads the primary prices and
 * never a service sold only in some cities (the server refuses one on a plan).
 */
export const planServicesQuery = () => ({
  queryKey: getPriceCity() ? ["plan-services"] : ["public-services"],
  queryFn: () => catalogApi.services({ page_size: 100, city: "" }),
  select: (page: ApiPaginated<Service>) => ({ ...page, data: page.data.filter((s) => s.primary_listed !== false) }),
});

/** Admin: what one city sells. */
export const cityAdminApi = {
  /** `source` "" = the primary list. */
  copy: (city: string, source: string) =>
    apiClient.post<ApiSuccess<{ changed: number }>>(`/service-centers/cities/${encodeURIComponent(city)}/copy`, { source }).then((r) => r.data.data),
  /** The city's Offered switch, prices and cash setting; offered with nothing of its own = the same as primary. */
  setServiceCity: (id: string, city: string, sheet: CityPrice) =>
    apiClient.put<ApiSuccess<Service>>(`/services/${id}/cities/${encodeURIComponent(city)}`, sheet).then((r) => r.data.data),
  setComboCity: (id: string, city: string, sheet: CityPrice) =>
    apiClient.put<ApiSuccess<ComboOffer>>(`/combo-offers/${id}/cities/${encodeURIComponent(city)}`, sheet).then((r) => r.data.data),
};

export const vehicleTypeApi = {
  list: (activeOnly = true) =>
    apiClient.get<ApiSuccess<VehicleTypeOption[]>>("/vehicle-types", { params: { active_only: activeOnly } }).then((r) => r.data.data),
  /** Every type incl. deleted ones (flagged `removed`) — display names only, never for pickers. */
  lookup: () =>
    apiClient.get<ApiSuccess<{ id: string; name: string; removed: boolean; is_active: boolean }[]>>("/vehicle-types/lookup").then((r) => r.data.data),
};

export const bookingPolicyApi = {
  get: () => apiClient.get<ApiSuccess<BookingPolicy>>("/booking-policy").then((r) => r.data.data),
};

export const serviceCenterApi = {
  /** Cities with a working service center. */
  cities: () => apiClient.get<ApiSuccess<string[]>>("/service-centers/cities").then((r) => r.data.data),
  lookupByPincode: (pincode: string) =>
    apiClient.get<ApiSuccess<ServiceCenter[]>>("/service-centers/lookup", { params: { pincode } }).then((r) => r.data.data),
  // Never exposes raw capacity — see SlotAvailability. Short refetchInterval
  // recommended at call sites since capacity can change while the picker
  // is open (real-time availability = polling + an authoritative re-check
  // at submit time, not a websocket push).
  availableSlots: (centerId: string, date: string) =>
    apiClient.get<ApiSuccess<SlotAvailability[]>>(`/service-centers/${centerId}/slots`, { params: { date } }).then((r) => r.data.data),
};

export const coverageLeadPublicApi = {
  // Public by design — fires exactly when a visitor's area fails the
  // coverage check, before any account exists (see backend route docstring).
  capture: (payload: { name: string; phone: string; pincode: string; city_area?: string; service_interest?: string }) =>
    apiClient.post<ApiSuccess<null>>("/coverage-leads", payload).then((r) => r.data),
};

export const contentApi = {
  /** Public: only the FAQs admin left showing, in admin's order. */
  faqs: () => apiClient.get<ApiSuccess<{ id: string; question: string; answer: string }[]>>("/faqs").then((r) => r.data.data),
  testimonials: () =>
    apiClient
      .get<ApiSuccess<{ id: string; customer_name: string; customer_image?: string | null; rating: number; comment: string }[]>>("/testimonials")
      .then((r) => r.data.data),
  submitContactMessage: (payload: { name: string; phone: string; email: string; message: string }) =>
    apiClient.post<ApiSuccess<Record<string, unknown>>>("/contact", payload).then((r) => r.data),
};

// ---- Slot holds (theater-seat model) --------------------------------------
/** Stable per-browser holder key; the backend converts the hold into the
 * booking when the same key is sent as hold_key at create time. */
// Storage blocked (private mode, strict settings): one key for this page's
// lifetime instead of a new one per call — a hold taken with one key and
// renewed/booked with another blocked the customer's own seat.
let memoryHolderKey: string | null = null;

export function getSlotHolderKey(): string {
  const KEY = "dvc_slot_holder";
  try {
    let k = sessionStorage.getItem(KEY);
    if (!k) {
      k = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
      sessionStorage.setItem(KEY, k);
    }
    return k;
  } catch {
    if (!memoryHolderKey) memoryHolderKey = "anon-" + Math.random().toString(36).slice(2, 14) + Math.random().toString(36).slice(2, 8);
    return memoryHolderKey;
  }
}

export const slotHoldApi = {
  hold: (service_center_id: string, date: string, slot_key: string) =>
    apiClient
      .post<ApiSuccess<{ held: boolean; renewed: boolean; expires_at: string; hold_seconds: number }>>("/bookings/hold", {
        service_center_id, date, slot_key, holder_key: getSlotHolderKey(),
      })
      .then((r) => r.data.data),
  release: (service_center_id: string, date: string, slot_key: string) =>
    apiClient.post("/bookings/hold/release", { service_center_id, date, slot_key, holder_key: getSlotHolderKey() }).catch(() => undefined),
  /** The tab is closing: a keepalive fetch survives the page going away
   *  (an XHR doesn't), so the seat is freed now instead of in 5 minutes. */
  releaseOnExit: (service_center_id: string, date: string, slot_key: string) => {
    try {
      void fetch(`${apiClient.defaults.baseURL}/bookings/hold/release`, {
        method: "POST",
        keepalive: true,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ service_center_id, date, slot_key, holder_key: getSlotHolderKey() }),
      }).catch(() => undefined);
    } catch {
      // nothing to do — the hold simply lapses on its own
    }
  },
};

export const coverageApi = {
  /** The coordinates behind a shared Google Maps short link. */
  resolveMapLink: (url: string) => apiClient.post<ApiSuccess<{ lat: number; lng: number }>>("/service-zones/map-link", { url }).then((r) => r.data.data),
  check: (payload: { latitude?: number; longitude?: number; pincode?: string }) =>
    apiClient
      .post<ApiSuccess<{ covered: boolean; center: { id: string; name: string; city: string | null; state: string | null } | null; distance_km?: number; travel?: TravelQuote }>>(
        "/service-zones/coverage-check",
        payload,
      )
      .then((r) => r.data.data),
};
