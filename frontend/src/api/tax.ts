import { apiClient, type ApiSuccess } from "../lib/api-client";

/** Tax settings (admin only) and the monthly tax report (finance section). Tax amounts are derived on the server from the final bill. */
export interface TaxSettings {
  gstin: string | null;
  legal_name: string | null;
  state_code: string | null;
  default_service_rate_percent: number;
  sac: string;
  price_inclusive: boolean;
  effective_from: string | null;
  registered: boolean;
  versions: number;
}

export interface TaxRow {
  head: "services" | "plans" | "society" | "shop";
  label: string;
  rate_percent: number;
  place: "intra" | "inter";
  count: number;
  gross_paise: number;
  credit_paise: number;
  net_paise: number;
  taxable_paise: number;
  cgst_paise: number;
  sgst_paise: number;
  igst_paise: number;
  tax_paise: number;
}

export interface TaxTie {
  key: string;
  label: string;
  tax_report_paise: number;
  finance_paise: number;
  difference_paise: number;
  ties: boolean;
  note: string;
}

export interface TaxReport {
  month: string;
  period: { from: string; to: string };
  registered: boolean;
  company: { gstin: string | null; legal_name: string | null; state_code: string | null };
  basis: string;
  rows: TaxRow[];
  totals: Record<"count" | "gross_paise" | "credit_paise" | "net_paise" | "taxable_paise" | "tax_paise" | "cgst_paise" | "sgst_paise" | "igst_paise", number>;
  extras: { label: string; amount_paise: number }[];
  ties: TaxTie[];
  all_tie: boolean;
  received: { earned: number; money_received: number; unexplained: number; lines: { label: string; amount: number; count: number }[] } | null;
  truncated: boolean;
  notes: string[];
}

export const taxApi = {
  settings: () => apiClient.get<ApiSuccess<TaxSettings>>("/admin/finance/tax-settings").then((r) => r.data.data),
  saveSettings: (body: Partial<Omit<TaxSettings, "registered" | "versions" | "price_inclusive">>) =>
    apiClient.put<ApiSuccess<TaxSettings>>("/admin/finance/tax-settings", body).then((r) => ({ data: r.data.data, message: r.data.message })),
  report: (month: string, centerId?: string) =>
    apiClient.get<ApiSuccess<TaxReport>>("/admin/finance/tax-report", { params: { month, ...(centerId ? { center_id: centerId } : {}) } }).then((r) => r.data.data),
  csvUrl: (month: string, centerId?: string) => {
    const base = apiClient.defaults.baseURL ?? "";
    return `${base}/admin/finance/tax-report.csv?month=${month}${centerId ? `&center_id=${centerId}` : ""}`;
  },
  downloadCsv: (month: string, centerId?: string) =>
    apiClient.get("/admin/finance/tax-report.csv", { params: { month, ...(centerId ? { center_id: centerId } : {}) }, responseType: "blob" }).then((r) => r.data as Blob),
};
