import { apiClient, type ApiSuccess } from "../lib/api-client";

/** Data retention (admin only): what the clean-up would remove right now, and the pause switch. Money and tax records are never in it. */
export interface RetentionRule {
  key: string;
  label: string;
  collection: string;
  days: number;
  why: string;
  would_remove: number;
  capped: boolean;
  oldest: string | null;
}

export interface RetentionPreview {
  enabled: boolean;
  rules: RetentionRule[];
  never_deleted: string;
}

export const retentionApi = {
  preview: () => apiClient.get<ApiSuccess<RetentionPreview>>("/admin/retention/preview").then((r) => r.data.data),
  setEnabled: (enabled: boolean) =>
    apiClient.put<ApiSuccess<{ enabled: boolean }>>("/admin/retention/settings", { enabled }).then((r) => ({ data: r.data.data, message: r.data.message })),
};
