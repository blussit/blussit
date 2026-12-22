import { apiClient, type ApiSuccess } from "../lib/api-client";
import type { KpiPeriodParams } from "./admin";

/** One center's (or the whole company's) profit picture — every key in rupees. The server builds it (Earned − captain pay − franchise
 *  share − center costs − refunds); the screens only show it. */
export interface ProfitFigures {
  washes: number;
  earned: number;
  plan_wash_revenue: number;
  captain_pay: number;
  franchise_share: number;
  center_costs: number;
  refunds: number;
  profit: number;
  margin_pct: number | null;
  received: number;
  dues: number;
}
export interface CenterProfitRow extends ProfitFigures {
  center_id: string;
  center_name: string;
  city: string | null;
}
export interface ProfitBridgeData {
  earned: number;
  plan_wash_revenue: number;
  captain_pay: number;
  franchise_share: number;
  center_costs: number;
  refunds: number;
  profit: number;
}
export interface CenterProfit {
  period: { from: string; to: string };
  basis: "accrual_completed_day";
  rows: CenterProfitRow[];
  totals: ProfitFigures;
  /** Costs no single center owns (Head Office / Not Assigned) — shown beside the table, never inside a center's profit. `null` for a
   *  caller limited to some centers (a scoped supervisor never sees company-wide costs). `profit_after_unallocated` = totals.profit − those costs. */
  unallocated: { center_costs: number; profit_after_unallocated?: number } | null;
  bridge: ProfitBridgeData;
}

/** `null` = the profit endpoint is not live on this server yet (404): the screens show "Coming With This Release", never a made-up number. */
export type CenterProfitResult = CenterProfit | null;

export const centerProfitApi = {
  get: async (params: KpiPeriodParams): Promise<CenterProfitResult> => {
    try {
      return await apiClient.get<ApiSuccess<CenterProfit>>("/analytics/center-profit", { params }).then((r) => r.data.data);
    } catch (err) {
      const status = (err as { response?: { status?: number } })?.response?.status;
      if (status === 404 || status === 405) return null;
      throw err;
    }
  },
};
