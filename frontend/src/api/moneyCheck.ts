import { apiClient, type ApiSuccess } from "../lib/api-client";

/** Money Check (docs/MONEY_SINGLE_SOURCE.md §5.4): the list chip, the per-booking check, Money Health, Legacy Correction. */
export type MoneyChip = "clean" | "check" | "fix" | "decide";

export interface MoneyFinding {
  code: string;
  severity: "info" | "fix" | "decide";
  message: string;
  /** What the booking itself says … */
  booking_says: number | string | Record<string, unknown> | null;
  /** … against what the other table says (D-checks: what it should be). */
  other_says: number | string | Record<string, unknown> | null;
  other_label: "It Should Be" | "Other Table Shows";
  needs_decision: boolean;
  acked: boolean;
  fix: { available: boolean; label: string } | null;
  can_leave: boolean;
}

export interface PayrollItem {
  captain_id: string;
  captain_name?: string | null;
  posted_paise: number;
  target_paise: number;
  settled_paise: number;
  difference_paise: number;
  difference: number;
  done: boolean;
}

export interface PayrollDifference {
  captain_id: string | null;
  captain_name?: string | null;
  posted: number;
  correct: number;
  difference: number;
  posted_text: string;
  correct_text: string;
  difference_text: string;
  done: boolean;
  acked: boolean;
  needs_decision: boolean;
  title: string;
  reasons: string[];
  items: PayrollItem[];
}

export interface MoneyCheckResult {
  booking_id: string;
  booking_number?: string;
  chip: MoneyChip;
  clean: boolean;
  received: number;
  total: number;
  findings: MoneyFinding[];
  payroll: PayrollDifference | null;
}

export interface MoneyFixResult {
  booking_id: string;
  booking_number?: string;
  code: string;
  status: "fixed" | "already_correct" | "needs_decision" | "refused" | "left_as_it_is";
  message: string;
}

export interface MoneyFixSelectedResult {
  fixed: MoneyFixResult[];
  already_correct: MoneyFixResult[];
  needs_decision: MoneyFixResult[];
  refused: MoneyFixResult[];
}

export interface MoneyPageResult {
  checked: number;
  rows: Record<string, { chip: MoneyChip; codes: string[]; payroll_difference_paise: number }>;
}

interface WalletHealth {
  checked: number;
  problem_count?: number;
  problems: { code: string; message: string; customer_id?: string; captain_id?: string; coupon?: string }[];
}

export interface MoneyHealth {
  window_days: number;
  checked: number;
  truncated: boolean;
  generated_at: string;
  by_center: { service_center_id: string | null; center_name?: string | null; checked: number; clean: number; check: number; fix: number; decide: number }[];
  by_code: Record<string, number>;
  samples: { booking_id: string; booking_number?: string; service_center_id?: string | null; money_flags: string[]; money_chip: MoneyChip }[];
  customer_wallets: WalletHealth;
  captain_wallets: WalletHealth;
  coupons: WalletHealth;
  /** Open refunds due to customers: bookings (`refund_due_amount`) + the payment attention queue. Never auto-credited to a wallet. */
  refund_due?: {
    count: number;
    amount: number;
    items: { booking_id: string; booking_number?: string; amount: number; reason?: string | null; service_center_id?: string | null }[];
    queue_count: number;
    queue_amount: number;
  };
}


// ---- Stage 3: backfill of the money history + the "Needs Review" report for older bookings (admin only) -------------------------

export interface ReviewAction {
  type: "fix" | "leave" | "open" | "pay" | "payroll_add" | "payroll_leave";
  label: string;
  code?: string;
}

export interface ReviewLine {
  code: string;
  name: string;
  /** can_fix = an admin may approve the fix · needs_decision = a person decides · info = named, nothing to do */
  status: "can_fix" | "needs_decision" | "info";
  /** ONE plain sentence: what is wrong and what approving does. */
  suggestion: string;
  current: number | string | null;
  suggested: number | string | null;
  difference?: number;
  items?: { captain_id: string; captain_name?: string | null; difference: number; posted_paise: number; target_paise: number }[];
  fix_label?: string | null;
  actions: ReviewAction[];
}

export interface ReviewRow {
  booking_id: string;
  booking_number?: string;
  scheduled_date?: string | null;
  scheduled_slot?: string | null;
  customer_name?: string | null;
  service_center_id?: string | null;
  center_name?: string | null;
  car_type?: string | null;
  service?: string | null;
  total: number;
  received: number;
  status: "fix" | "decide";
  findings: ReviewLine[];
}

export interface ReviewList {
  page: number;
  page_size: number;
  total: number;
  rows: ReviewRow[];
  cleared: number;
  counts: { fix: number; decide: number };
  /** When the newest marker was written (the last scan); null before the first scan. */
  as_of?: string | null;
}

export interface ReviewScanResult {
  scanned: number;
  flagged: number;
  fix_count: number;
  decide_count: number;
  info_count: number;
  clean_count: number;
  next_cursor: string | null;
  done: boolean;
}

export interface BackfillState {
  cursor?: string | null;
  center_id?: string | null;
  scanned?: number;
  opened?: number;
  skipped?: number;
  errors?: number;
  error_samples?: { booking_id: string; booking_number?: string; error: string }[];
  done?: boolean;
  updated_at?: string;
}

export interface BackfillPreview {
  enabled: boolean;
  bookings: number;
  already_opened: number;
  to_open: number;
  samples: { booking_id: string; booking_number?: string; status?: string; total: number; received: number; captain_held: number }[];
  state: BackfillState;
  note: string;
}

export interface BackfillRun {
  slice: { scanned: number; opened: number; skipped: number; errors: number };
  state: BackfillState;
  done: boolean;
  dry_run: boolean;
}

export const REVIEW_CODES: { code: string; label: string }[] = [
  { code: "D1", label: "Received By Method" }, { code: "D2", label: "Amount Due" }, { code: "D3", label: "Received Vs Bill" },
  { code: "D4", label: "Captain Cash" }, { code: "D12", label: "Completed, Payment Due" }, { code: "D9", label: "Tip" }, { code: "D11", label: "Captain Wallet" }, { code: "PAYROLL", label: "Payroll Already Paid" },
];

export const CHIP_LABELS: Record<MoneyChip, string> = { clean: "Money Clean", check: "Check Money", fix: "Fix Money", decide: "Money Needs Decision" };

export const CHECK_NAMES: Record<string, string> = {
  D1: "Received By Method", D2: "Amount Due", D3: "Received Vs Bill", D4: "Captain Cash", D5: "Captain + Platform Share", D6: "Bill Rows",
  D7: "Discount Parts", D8: "Refund Due", D9: "Tip", D10: "Payroll", D11: "Captain Wallet", D12: "Completed, Payment Due",
  X1: "Captain Wallet Rows", X2: "Payroll Rows", X3: "Customer Wallet Rows", X4: "Cash Receipts", X5: "Gateway Orders", X6: "Paybacks",
  X7: "History Row", X8: "Plan Counters", X9: "Franchise Rows", I10: "Customer Wallet", I11: "Coupon Counter", CW3: "Captain Wallet",
};

export const moneyApi = {
  check: (bookingId: string) => apiClient.get<ApiSuccess<MoneyCheckResult>>(`/bookings/${bookingId}/money-check`).then((r) => r.data.data),
  checkPage: (booking_ids: string[]) => apiClient.post<ApiSuccess<MoneyPageResult>>("/payroll/money/check-page", { booking_ids }).then((r) => r.data.data),
  /** The money event log switch (admin only: anyone else gets a 403 and the panel hides it). */
  ledger: () => apiClient.get<ApiSuccess<{ enabled: boolean }>>("/payroll/money/ledger").then((r) => r.data.data),
  setLedger: (enabled: boolean) => apiClient.post<ApiSuccess<{ enabled: boolean }>>("/payroll/money/ledger", { enabled }).then((r) => r.data.data),
  health: (params: { center_id?: string; days?: number }) => apiClient.get<ApiSuccess<MoneyHealth>>("/payroll/money/health", { params }).then((r) => r.data.data),
  fix: (bookingId: string, code: string) => apiClient.post<ApiSuccess<MoneyFixResult>>(`/payroll/money/${bookingId}/fix`, { code }).then((r) => r.data.data),
  fixSelected: (items: { booking_id: string; code: string }[]) =>
    apiClient.post<ApiSuccess<MoneyFixSelectedResult>>("/payroll/money/fix-selected", { items }).then((r) => ({ data: r.data.data, message: r.data.message })),
  leave: (bookingId: string, code: string, reason: string) =>
    apiClient.post<ApiSuccess<MoneyFixResult>>(`/payroll/money/${bookingId}/ack`, { code, reason }).then((r) => r.data.data),
  payrollAddEntry: (bookingId: string, captain_id: string, reason: string) =>
    apiClient.post<ApiSuccess<unknown>>(`/payroll/money/${bookingId}/payroll/add-entry`, { captain_id, reason }).then((r) => r.data),
  payrollLeave: (bookingId: string, captain_id: string, reason?: string) =>
    apiClient.post<ApiSuccess<unknown>>(`/payroll/money/${bookingId}/payroll/leave`, { captain_id, reason: reason || null }).then((r) => r.data),
  // ---- Stage 3 (admin only)
  backfillPreview: (center_id?: string) => apiClient.post<ApiSuccess<BackfillPreview>>("/payroll/money/backfill/preview", { center_id: center_id || null }).then((r) => r.data.data),
  backfillRun: (body: { limit?: number; center_id?: string; restart?: boolean }) =>
    apiClient.post<ApiSuccess<BackfillRun>>("/payroll/money/backfill/run", { limit: body.limit ?? 200, center_id: body.center_id || null, restart: !!body.restart }).then((r) => r.data.data),
  backfillStatus: () => apiClient.get<ApiSuccess<{ state: BackfillState; enabled: boolean }>>("/payroll/money/backfill/status").then((r) => r.data.data),
  reviewScan: (body: { days: number | null; center_id?: string; cursor?: string | null; limit?: number }) =>
    apiClient.post<ApiSuccess<ReviewScanResult>>("/payroll/money/review/scan", { days: body.days, center_id: body.center_id || null, cursor: body.cursor || null, limit: body.limit ?? 200 }).then((r) => r.data.data),
  reviewList: (params: { page?: number; status?: "fix" | "decide"; code?: string; center_id?: string; captain_id?: string }) =>
    apiClient.get<ApiSuccess<ReviewList>>("/payroll/money/review", { params }).then((r) => r.data.data),
  reviewFixSelected: (items: { booking_id: string; code: string }[]) =>
    apiClient.post<ApiSuccess<MoneyFixSelectedResult>>("/payroll/money/review/fix-selected", { items }).then((r) => ({ data: r.data.data, message: r.data.message })),
};
