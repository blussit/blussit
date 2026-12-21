/**
 * The one period picker and Bookings/Plans revenue-scope toggle, shared by
 * the admin dashboard's hero revenue tile and a manager's own Sales
 * section — same options, same labels, same KpiPeriodParams shape, so
 * both consumers of RevenueDrillModal behave identically.
 */
export const PERIODS = [
  { key: "today", label: "Today" },
  { key: "yesterday", label: "Yesterday" },
  { key: "7d", label: "Last 7 Days" },
  { key: "30d", label: "Last 30 Days" },
  { key: "this_month", label: "This Month" },
  { key: "last_month", label: "Last Month" },
  { key: "this_year", label: "This Year" },
] as const;

/** The same period as the Finance page's from/to days (IST). Analytics names a period; Finance sends two days — the Earned →
 *  Received bridge on both pages must read the identical window, so every named period maps to ONE pair of days here. */
export function periodDays(key: string, today: string, custom?: { start: string; end: string }): { from: string; to: string } {
  const shift = (iso: string, days: number) => {
    const d = new Date(`${iso}T12:00:00Z`);
    d.setUTCDate(d.getUTCDate() + days);
    return d.toISOString().slice(0, 10);
  };
  const [y, m] = today.split("-").map(Number);
  const pad = (n: number) => String(n).padStart(2, "0");
  switch (key) {
    case "yesterday":
      return { from: shift(today, -1), to: shift(today, -1) };
    case "7d":
      return { from: shift(today, -6), to: today };
    case "30d":
      return { from: shift(today, -29), to: today };
    case "this_month":
      return { from: `${y}-${pad(m)}-01`, to: today };
    case "last_month": {
      const last = shift(`${y}-${pad(m)}-01`, -1);
      return { from: `${last.slice(0, 8)}01`, to: last };
    }
    case "this_year":
      return { from: `${y}-01-01`, to: today };
    case "custom":
      return custom && custom.start && custom.end ? { from: custom.start, to: custom.end } : { from: shift(today, -29), to: today };
    default:
      return { from: today, to: today };
  }
}

export type RevenueScope = "combined" | "bookings" | "plans";

export const REVENUE_SCOPES: { key: RevenueScope; label: string }[] = [
  { key: "combined", label: "Bookings + Plan Sales" },
  { key: "bookings", label: "Bookings Only" },
  { key: "plans", label: "Plan Sales Only" },
];
