import { apiClient, UPLOAD_TIMEOUT_MS, type ApiSuccess } from "../lib/api-client";

/** Festival / broadcast campaigns (admin only). Server contract: backend/app/routes/v1/whatsapp_campaign_routes.py */

export interface CampaignCounts {
  queued: number;
  sent: number;
  delivered: number;
  read: number;
  failed: number;
  skipped: number;
}

export type CampaignStatus = "draft" | "queued" | "sending" | "done" | "cancelled" | "stopped";

export interface Campaign {
  id: string;
  name: string;
  template_name: string;
  image_url: string;
  message: string;
  /** What the customer reads under the picture (the template with its values filled in). */
  rendered_message: string;
  footer?: string | null;
  /** The values for the template's {{1}}, {{2}} ... (empty for a template that is fully written). */
  params?: string[] | null;
  template_title?: string | null;
  status: CampaignStatus;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  stop_reason?: string | null;
  waiting_reason?: string | null;
  total_recipients: number;
  cost_estimate_paise: number;
  counts: CampaignCounts;
  failure_reasons?: Record<string, number>;
  materialized_count?: number;
  retry?: RetryState;
}

/** The two retries for people Meta held back (never numbers that are not on WhatsApp). */
export interface RetryState {
  max_rounds: number;
  gap_hours: number;
  /** Held-back people who still have a retry left. */
  waiting: number;
  /** Of those, how many can be retried right now. */
  due: number;
  next_at: string | null;
  /** Held-back people who used both retries. */
  given_up: number;
  retried: number;
  can_retry: boolean;
}

/** A picture-header template: written by the admin, reviewed by Meta, chosen per campaign. */
export interface CampaignTemplate {
  name: string;
  title: string;
  status: string;
  body: string;
  footer: string | null;
  param_count: number;
  examples: string[];
  rejected_reason: string | null;
  ready: boolean;
  legacy: boolean;
  created_at: string | null;
}

export interface AudienceFilter {
  search?: string;
  center_id?: string | null;
  city?: string | null;
  last_booking_from?: string | null;
  last_booking_to?: string | null;
  no_booking?: boolean | null;
  has_active_plan?: boolean | null;
  bookings_min?: number | null;
  bookings_max?: number | null;
}

/** mode "all" = everyone matching `filter` except `excluded_ids`; "none" = only `included_ids`. */
export interface Selection {
  mode: "all" | "none" | "ids";
  filter: AudienceFilter;
  excluded_ids: string[];
  included_ids: string[];
}

export interface AudienceRow {
  id: string;
  name: string;
  phone: string;
  city: string | null;
  center: string | null;
  last_booking_at: string | null;
  bookings_count: number;
  has_active_plan: boolean;
  selected: boolean;
}

export interface AudiencePage {
  items: AudienceRow[];
  total: number;
  page: number;
  page_size: number;
  selected_count: number;
}

export interface CampaignQuote {
  recipient_count: number;
  cost_paise: number;
  cost_per_message_paise: number;
  eta_seconds: number;
  rate_per_second: number;
  max_recipients: number;
  daily_cap: number;
  sent_last_24h: number;
  template: TemplateState;
  problems: string[];
  can_send: boolean;
  image_url: string;
  message: string;
  rendered_message: string;
  footer?: string | null;
  consent_note: string;
}

export interface CampaignRecipient {
  id: string;
  phone: string;
  status: string;
  delivery_status: string | null;
  reason: string | null;
  error: string | null;
  retry_round?: number;
}

export interface CampaignPayload {
  name: string;
  image_url: string;
  template_name: string;
  params: string[];
}

/** The chosen template's state with Meta (NOT_SUBMITTED / PENDING / APPROVED / REJECTED / PAUSED / LOG_PROVIDER). */
export interface TemplateState {
  name: string;
  ready: boolean;
  status: string;
  note: string;
  language?: string | null;
  can_submit?: boolean;
  /** Only on the submit result: true when this press sent it to Meta. */
  submitted?: boolean;
  message?: string;
}

const BASE = "/whatsapp/campaigns";

export const campaignApi = {
  list: (page = 1) => apiClient.get<ApiSuccess<{ items: Campaign[]; total: number }>>(BASE, { params: { page } }).then((r) => r.data.data),
  get: (id: string) => apiClient.get<ApiSuccess<Campaign>>(`${BASE}/${id}`).then((r) => r.data.data),
  uploadImage: async (file: File): Promise<string> => {
    const form = new FormData();
    form.append("file", file);
    const { data } = await apiClient.post<ApiSuccess<{ url: string }>>(`${BASE}/image`, form, { headers: { "Content-Type": undefined }, timeout: UPLOAD_TIMEOUT_MS });
    return data.data.url;
  },
  templates: (refresh = false) =>
    apiClient.get<ApiSuccess<{ items: CampaignTemplate[]; log_mode: boolean }>>(`${BASE}/templates`, { params: { refresh } }).then((r) => r.data.data),
  createTemplate: (payload: { title: string; body: string; footer: string; examples: string[] }) =>
    apiClient.post<ApiSuccess<CampaignTemplate>>(`${BASE}/templates`, payload).then((r) => r.data.data),
  hideTemplate: (name: string) => apiClient.post<ApiSuccess<null>>(`${BASE}/templates/${name}/hide`).then((r) => r.data.data),
  create: (payload: CampaignPayload) => apiClient.post<ApiSuccess<Campaign>>(BASE, payload).then((r) => r.data.data),
  update: (id: string, payload: Partial<CampaignPayload>) => apiClient.put<ApiSuccess<Campaign>>(`${BASE}/${id}`, payload).then((r) => r.data.data),
  remove: (id: string) => apiClient.delete<ApiSuccess<null>>(`${BASE}/${id}`).then((r) => r.data.data),
  retry: (id: string) => apiClient.post<ApiSuccess<Campaign & { requeued: number }>>(`${BASE}/${id}/retry`).then((r) => r.data.data),
  audience: (selection: Selection, page: number, pageSize = 25) =>
    apiClient.post<ApiSuccess<AudiencePage>>(`${BASE}/audience/selection`, { selection }, { params: { page, page_size: pageSize } }).then((r) => r.data.data),
  preview: (id: string, selection: Selection) => apiClient.post<ApiSuccess<CampaignQuote>>(`${BASE}/${id}/preview`, { selection }).then((r) => r.data.data),
  test: (id: string) => apiClient.post<ApiSuccess<{ sent_to: string }>>(`${BASE}/${id}/test`).then((r) => r.data.data),
  send: (id: string, selection: Selection, confirmCount: number) =>
    apiClient.post<ApiSuccess<Campaign>>(`${BASE}/${id}/send`, { selection, confirm_count: confirmCount }).then((r) => r.data.data),
  cancel: (id: string) => apiClient.post<ApiSuccess<Campaign>>(`${BASE}/${id}/cancel`).then((r) => r.data.data),
  recipients: (id: string, status: string, page = 1) =>
    apiClient
      .get<ApiSuccess<{ items: CampaignRecipient[]; total: number }>>(`${BASE}/${id}/recipients`, { params: { status, page, page_size: 25 } })
      .then((r) => r.data.data),
};
