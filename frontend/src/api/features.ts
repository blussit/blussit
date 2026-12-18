/** Platform feature switches (docs/ARCHITECTURE.md §7.16). */
import { apiClient, type ApiSuccess } from "../lib/api-client";

export interface PlatformFeatures {
  society_enabled: boolean;
  /** The shop is open to customers. Off = Coming Soon (admins still see everything). */
  shop_live: boolean;
}

export const featuresApi = {
  get: () => apiClient.get<ApiSuccess<PlatformFeatures>>("/features").then((r) => r.data.data),
  /** Admin: switch society features on / off. */
  setSociety: (enabled: boolean) =>
    apiClient.put<ApiSuccess<PlatformFeatures>>("/admin/features/society", { enabled }).then((r) => ({ data: r.data.data, message: r.data.message })),
  /** Admin: put the shop live / take it offline. */
  setShopLive: (live: boolean) =>
    apiClient.put<ApiSuccess<{ shop_live: boolean }>>("/admin/shop/live", { live }).then((r) => ({ data: r.data.data, message: r.data.message })),
};
