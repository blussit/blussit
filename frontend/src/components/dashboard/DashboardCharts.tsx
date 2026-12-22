import { useMemo } from "react";
import type { KpiExplorerBucket, KpiExplorerData } from "../../api/admin";
import type { CenterProfit } from "../../api/centerProfit";
import { BarList, ColumnChart, compactCount, compactRupees, formatRupees, type BarRow, type SeriesPoint } from "../admin/kpi/vizCharts";
import { formatINR } from "../admin/kpi/charts";
import { toTitle } from "../../lib/titleCase";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const label = (iso: string) => {
  const [, m, d] = iso.split("-").map(Number);
  return `${d} ${MONTHS[m - 1]}`;
};
const point = (b: KpiExplorerBucket, value: number, rows: SeriesPoint["rows"]): SeriesPoint => ({
  key: b.key,
  label: label(b.start),
  title: b.end !== b.start ? `${label(b.start)} – ${label(b.end)}` : label(b.start),
  value,
  rows,
});

/** One titled chart card — same border/radius as every tile. */
export function ChartCard({ title, note, children }: { title: string; note?: string; children: React.ReactNode }) {
  return (
    <section className="min-w-0 rounded-2xl border border-[#E4E9F1] bg-white p-4 sm:p-5">
      <h3 className="text-sm font-bold text-[#0E1A33]">{title}</h3>
      {note && <p className="mb-2 text-xs text-[#5F6878]">{note}</p>}
      <div className={note ? "" : "mt-2"}>{children}</div>
    </section>
  );
}

/** Earned by day: bookings earned (completed day) + plan sales received — the two parts of the Earned tile, by bucket. */
export function EarnedByDayChart({ data }: { data: KpiExplorerData | undefined }) {
  const points = useMemo(
    () => (data?.series || []).map((b) => point(b, b.revenue + b.plan_revenue, [{ label: "Bookings Earned", value: formatRupees(b.revenue) }, { label: "Plan Sales", value: formatRupees(b.plan_revenue) }])),
    [data],
  );
  return (
    <ChartCard title="Earned By Day" note="Bookings earned + plan sales received">
      <ColumnChart points={points} format={formatRupees} axisFormat={compactRupees} height={200} ariaLabel="Earned by day" />
    </ChartCard>
  );
}

export function WashesByDayChart({ data }: { data: KpiExplorerData | undefined }) {
  const points = useMemo(
    () => (data?.series || []).map((b) => point(b, b.completed, [{ label: "Cancelled", value: String(b.cancelled) }, { label: "Bookings", value: String(b.bookings) }])),
    [data],
  );
  return (
    <ChartCard title="Washes Completed By Day" note="Cancellations are in each bar's tooltip">
      <ColumnChart points={points} axisFormat={(v) => (Number.isInteger(v) ? compactCount(v) : "")} height={200} ariaLabel="Washes completed by day" />
    </ChartCard>
  );
}

/** Profit by center when the server has it; Earned by center from the explorer until then. */
export function ByCenterChart({ profit, explorer, onSelect }: { profit: CenterProfit | null | undefined; explorer: KpiExplorerData | undefined; onSelect: (centerId: string) => void }) {
  const rows: BarRow[] = profit
    ? profit.rows.map((r) => ({ key: r.center_id, label: toTitle(r.center_name), value: Math.max(r.profit, 0), rows: [{ label: "Profit", value: formatINR(r.profit) }, { label: "Earned", value: formatINR(r.earned) }] }))
    : (explorer?.by_center || []).filter((c) => c.id).map((c) => ({ key: String(c.id), label: toTitle(c.name), value: c.revenue, rows: [{ label: "Bookings", value: String(c.bookings) }] }));
  return (
    <ChartCard title={profit ? "Profit By Center" : "Earned By Center"} note={profit ? "Losses show as an empty bar — see the table" : "Center profit arrives with this release"}>
      <BarList rows={rows} format={formatRupees} onSelect={(r) => onSelect(r.key)} limit={6} emptyText="No centers in this period." />
    </ChartCard>
  );
}
