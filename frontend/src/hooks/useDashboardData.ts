import { useMemo } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { analyticsApi, kpiApi, type HeadlineKpiBlock, type KpiExplorerData, type KpiPeriodParams } from "../api/admin";
import { financeApi } from "../api/finance";
import { centerProfitApi } from "../api/centerProfit";
import type { DashboardFilter } from "../components/dashboard/DashboardFilters";
import { periodDays } from "../lib/kpiPeriods";
import { todayIST } from "../lib/date";

export type DashboardOverviewBlock = {
  bookings: number;
  completed: number;
  new_customers?: number;
  revenue: number;
  plan_revenue: number;
  combined_revenue: number;
  kpis?: HeadlineKpiBlock;
};
export type DashboardOverview = {
  current: DashboardOverviewBlock;
  previous: DashboardOverviewBlock;
  targets?: { repeat_rate_pct?: number };
  alerts: { severity: string; text: string }[];
};

const REFRESH = { staleTime: 30_000, retry: 1 } as const;

/**
 * The admin dashboard's ONE data set. Every tile, chart and table below reads from these queries — nothing is fetched or computed
 * per tile — and each money figure comes from the same reader Finance uses:
 *
 *   Earned                   → GET /admin/finance/reconciliation  (same call as the Earned vs Money Received bridge and Finance)
 *   Kept After Captain Pay, Owed To Captains → GET /admin/finance/picture (received − captain pay paid; captain pay payable now)
 *   Customers' unpaid bills, Washes, Avg Ticket, Completion, On-Time, Repeat 60d, Slot Use, Discount Rate, Rating, Refunds Due
 *                            → GET /analytics/kpis/overview  (current.kpis, previous.kpis)
 *   Profit, Centers table    → GET /analytics/center-profit  (null while the server does not have it yet)
 *
 * A City pick covers several centers; the finance reconciliation takes exactly one, so with a City (and no single center) the money
 * tiles fall back to the KPI overview and the profit totals, and say so — they never mix two definitions silently.
 */
export function useDashboardData(filter: DashboardFilter, opts: { centerIdsOfCity: string[]; canSeeFinance: boolean }) {
  const { periodKey, custom, city, centerId } = filter;
  // A city with exactly one center IS that center.
  const effectiveCenterId = centerId || (city && opts.centerIdsOfCity.length === 1 ? opts.centerIdsOfCity[0] : "");
  const cityWide = !!city && !effectiveCenterId;

  const customReady = periodKey === "custom" && !!custom.start && !!custom.end;
  const kpiParams: KpiPeriodParams = useMemo(
    () => ({
      ...(customReady ? { start: custom.start, end: custom.end } : { period: periodKey === "custom" ? "30d" : periodKey }),
      ...(effectiveCenterId ? { center_id: effectiveCenterId } : city ? { city } : {}),
    }),
    [periodKey, customReady, custom.start, custom.end, effectiveCenterId, city],
  );
  // The same two days the Finance page sends for this named period.
  const days = periodDays(periodKey === "custom" && !customReady ? "30d" : periodKey, todayIST(), custom);

  const overview = useQuery({
    queryKey: ["dash", "overview", kpiParams],
    queryFn: () => kpiApi.section<DashboardOverview>("overview", kpiParams),
    placeholderData: keepPreviousData,
    ...REFRESH,
  });
  const bridge = useQuery({
    queryKey: ["finance-reconciliation", days.from, days.to, effectiveCenterId],
    queryFn: () => financeApi.reconciliation(days.from, days.to, effectiveCenterId || undefined),
    enabled: opts.canSeeFinance && !cityWide,
    placeholderData: keepPreviousData,
    ...REFRESH,
    retry: false,
  });
  // The one reader's picture (same as Finance): what we kept after paying captains, and what we still owe them.
  const picture = useQuery({
    queryKey: ["dash", "picture", days.from, days.to, effectiveCenterId],
    queryFn: () => financeApi.picture(days.from, days.to, effectiveCenterId || undefined),
    enabled: opts.canSeeFinance && !cityWide,
    placeholderData: keepPreviousData,
    ...REFRESH,
    retry: false,
  });
  const profit = useQuery({
    queryKey: ["dash", "profit", kpiParams],
    queryFn: () => centerProfitApi.get(kpiParams),
    placeholderData: keepPreviousData,
    ...REFRESH,
    retry: false,
  });
  const explorer = useQuery({
    queryKey: ["dash", "explorer", kpiParams],
    queryFn: () =>
      kpiApi.explorer({
        ...(customReady ? { start: custom.start, end: custom.end } : { period: (periodKey === "custom" ? "30d" : periodKey) as string }),
        ...(effectiveCenterId ? { service_center_id: effectiveCenterId } : {}),
      }) as Promise<KpiExplorerData>,
    enabled: !cityWide,
    placeholderData: keepPreviousData,
    ...REFRESH,
  });
  const visitors = useQuery({
    queryKey: ["dash", "visitors", kpiParams],
    queryFn: () => analyticsApi.visitors(customReady ? { start: custom.start, end: custom.end } : { period: periodKey === "custom" ? "30d" : periodKey }),
    enabled: opts.canSeeFinance && !effectiveCenterId && !city,
    ...REFRESH,
    retry: false,
  });

  return { kpiParams, days, effectiveCenterId, cityWide, customReady, overview, bridge, picture, profit, explorer, visitors };
}
