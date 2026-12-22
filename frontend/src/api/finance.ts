import { apiClient, type ApiPaginated, type ApiSuccess } from "../lib/api-client";

export type FinanceType = "credit" | "debit";

export interface FinanceEntry {
  id: string;
  title: string;
  type: FinanceType;
  amount_paise: number;
  amount_rupees: number;
  /** IST calendar day, YYYY-MM-DD. */
  entry_date: string;
  category: string | null;
  description: string;
  done_by: string;
  reference: string | null;
  created_at: string | null;
  updated_at: string | null;
  is_deleted: boolean;
  delete_reason: string | null;
  /** Written by another module (payroll, franchise); null for hand-made entries. */
  source?: string | null;
  source_id?: string | null;
  service_center_id?: string | null;
  /** System entries are managed from Salary / Franchise, not edited here. */
  locked?: boolean;
}

export interface FinanceEntryInput {
  title: string;
  type: FinanceType;
  amount_paise: number;
  entry_date?: string;
  category?: string | null;
  description?: string;
  done_by: string;
  reference?: string | null;
  /** A center id, or "head_office". Required when creating; older entries have none ("Not Assigned"). */
  service_center_id?: string;
}

export interface FinanceFilters {
  type?: FinanceType | "";
  category?: string;
  from?: string;
  to?: string;
  q?: string;
  done_by?: string;
  include_voided?: boolean;
  service_center_id?: string;
  source?: string;
}

/** The company-level figures from the ONE reader (backend finance_picture): rupees. */
export interface FinancePicture {
  period: { from: string; to: string };
  center_id: string | null;
  earned: { bookings: number; plan: number; total: number };
  received: { bookings: number; plan: number; total: number; bookings_gross?: number; paid_back?: number; refunded?: number };
  dues: { amount: number; count: number };
  payable: {
    lines: { key: string; label: string; amount: number; count: number | null }[];
    total: number;
    information: { key: string; label: string; amount: number }[];
  };
  plan_wash_cost: { amount: number; count: number; pending: boolean; note?: string; lines?: { key: string; label: string; amount: number; count: number }[] };
  /** Captain pay in one picture: accrued and paid in the period, and payable now (accrued − paid ties to what is owed). */
  captain_pay?: { accrued: number; paid: number; payable_now: number; recoverable: number };
  shop: { revenue: number; orders: number; billed: number; shipping_and_cod: number; refunded: number; note: string };
  /** Information only (never in a total): prepaid plan washes customers still hold, valued at what each wash was sold for. */
  plan_unused_washes?: { value: number; washes: number; passes: number; by_center: { center_id: string | null; value: number; washes: number; passes: number }[]; note?: string };
  gap: number;
}

export interface FinanceSummary {
  /** The one reader's picture for the same period (additive). */
  picture?: FinancePicture;
  period: { from: string; to: string };
  bookings_earning_paise: number;
  bookings_earning_definition: string;
  credits_paise: number;
  credit_count: number;
  debits_paise: number;
  debit_count: number;
  net_other_paise: number;
  net_period_paise: number;
  total_balance_paise: number;
  /** What the total covers and what it does not — it is not a bank balance. */
  total_balance_definition?: string;
  /** Money Razorpay received that no total has applied yet (open "needs attention" payments). */
  gateway_unapplied_paise?: number;
  gateway_unapplied_count?: number;
  plan_sales_paise: number;
  plan_sales_note: string;
  all_time: { bookings_earning_paise: number; plan_sales_paise: number; credits_paise: number; debits_paise: number };
  by_category: { category: string; credit_paise: number; debit_paise: number }[];
  series_unit: "day" | "month";
  series: { key: string; credit_paise: number; debit_paise: number }[];
  /** Franchise partners: what Blussit owes (net share minus cash they hold) —
   *  informational, never part of any total above. */
  franchise_payable_paise?: number;
  franchise_receivable_paise?: number;
}

const clean = (f: FinanceFilters) => Object.fromEntries(Object.entries(f).filter(([, v]) => v !== "" && v !== undefined && v !== false));

/** One line of "Earned → Received" (rupees, not paise). `amount` is signed: what it adds to Earned to reach Received. */
export interface RevenueLine {
  key: "paid_ahead" | "completed_off_day" | "wallet" | "not_collected" | "above_bill";
  label: string;
  hint: string;
  amount: number;
  count: number;
}
export interface RevenueReconciliation {
  period: { from?: string | null; to?: string | null };
  earned: number;
  received_gross: number;
  paid_back: number;
  /** Money handed back to customers on refunded bookings (taken off Money Received). */
  refunded?: number;
  received_net: number;
  /** Plan sales kept in the period — the same figure Finance's 'Plan Sales' card and Analytics' plan revenue show. */
  plan_sales: number;
  /** The plan money Analytics counts (before custom-plan cars given back to a customer's wallet). */
  plan_earned: number;
  plan_wallet_refunds: number;
  /** The two headline numbers: the dashboard's 'Earned' (bookings + plans) and Finance's Money Received + Plan Sales. */
  earned_total: number;
  received_total: number;
  lines: RevenueLine[];
  /** Named facts outside the Earned → Received arithmetic (cash handed in before a discount; money at the gateway not yet applied). */
  memo_lines?: { key: string; label: string; hint: string; amount: number; count: number }[];
  /** What the lines fail to account for — always 0; anything else is a bug worth reporting. */
  unexplained: number;
}
export interface RevenueLineBooking {
  booking_id: string;
  booking_number?: string | null;
  status?: string | null;
  scheduled_date?: string | null;
  total: number;
  received: number;
  wallet: number;
  difference: number;
}

export const financeApi = {
  list: (filters: FinanceFilters & { page?: number; page_size?: number }) =>
    apiClient.get<ApiPaginated<FinanceEntry>>("/admin/finance/entries", { params: clean(filters) }).then((r) => r.data),
  create: (payload: FinanceEntryInput) => apiClient.post<ApiSuccess<FinanceEntry>>("/admin/finance/entries", payload).then((r) => r.data.data),
  update: (id: string, payload: Partial<FinanceEntryInput>) =>
    apiClient.patch<ApiSuccess<FinanceEntry>>(`/admin/finance/entries/${id}`, payload).then((r) => r.data.data),
  void: (id: string, reason: string) =>
    apiClient.post<ApiSuccess<FinanceEntry>>(`/admin/finance/entries/${id}/void`, { reason }).then((r) => r.data.data),
  summary: (from: string, to: string) =>
    apiClient.get<ApiSuccess<FinanceSummary>>("/admin/finance/summary", { params: { from, to } }).then((r) => r.data.data),
  /** Earned → Money Received for the same days; `centerId` narrows it to one center (the dashboards' Center filter). */
  reconciliation: (from: string, to: string, centerId?: string) =>
    apiClient.get<ApiSuccess<RevenueReconciliation>>("/admin/finance/reconciliation", { params: { from, to, ...(centerId ? { service_center_id: centerId } : {}) } }).then((r) => r.data.data),
  reconciliationLine: (line: string, from: string, to: string, centerId?: string) =>
    apiClient.get<ApiSuccess<RevenueLineBooking[]>>(`/admin/finance/reconciliation/lines/${line}`, { params: { from, to, ...(centerId ? { service_center_id: centerId } : {}) } }).then((r) => r.data.data),
  /** The one reader's picture (earned, received, dues, payable, captain pay, plan wash cost, unused plan washes) — company or one center. */
  picture: (from: string, to: string, centerId?: string) =>
    apiClient.get<ApiSuccess<FinancePicture>>("/admin/finance/picture", { params: { from, to, ...(centerId ? { service_center_id: centerId } : {}) } }).then((r) => r.data.data),
  categories: () =>
    apiClient.get<ApiSuccess<{ suggested: string[]; used: string[]; all: string[] }>>("/admin/finance/categories").then((r) => r.data.data),
  exportCsv: (filters: FinanceFilters) =>
    apiClient.get<Blob>("/admin/finance/entries.csv", { params: clean(filters), responseType: "blob" }).then((r) => r.data),
};
