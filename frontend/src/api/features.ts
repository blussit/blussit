/** Platform feature switches (docs/ARCHITECTURE.md §7.16). */
import { apiClient, type ApiSuccess } from "../lib/api-client";

export interface PlatformFeatures {
  society_enabled: boolean;
}

export const featuresApi = {
  get: () => apiClient.get<ApiSuccess<PlatformFeatures>>("/features").then((r) => r.data.data),
  /** Admin: switch society features on / off. */
  setSociety: (enabled: boolean) =>
    apiClient.put<ApiSuccess<PlatformFeatures>>("/admin/features/society", { enabled }).then((r) => ({ data: r.data.data, message: r.data.message })),
};
