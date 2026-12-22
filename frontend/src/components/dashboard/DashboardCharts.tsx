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

/** Earned (bars) and washes completed (line, right axis) by day — one chart. Earned = bookings earned + plan sales received. */
export function EarnedAndWashesChart({ data }: { data: KpiExplorerData | undefined }) {
  const series = data?.series || [];
  const points = useMemo(
    () =>
      series.map((b) =>
        point(b, b.revenue + b.plan_revenue, [
          { label: "Washes Completed", value: String(b.completed) },
          { label: "Bookings Earned", value: formatRupees(b.revenue) },
          { label: "Plan Sales", value: formatRupees(b.plan_revenue) },
          { label: "Cancelled", value: String(b.cancelled) },
        ]),
      ),
    [series],
  );
  const washes = useMemo(() => series.map((b) => b.completed), [series]);
  return (
    <ChartCard title="Earned And Washes By Day" note="Bars: earned (left). Line: washes completed (right).">
      <ColumnChart points={points} format={formatRupees} axisFormat={compactRupees} height={240} ariaLabel="Earned and washes completed by day" overlay={{ values: washes, axisFormat: (v) => (Number.isInteger(v) ? compactCount(v) : "") }} />
    </ChartCard>
  );
}

/** Where bookings come from — website / app, WhatsApp, staff — for the period. */
export function BookingSourcesCard({ data }: { data: KpiExplorerData | undefined }) {
  const rows: BarRow[] = (data?.by_source || []).map((s) => ({ key: s.key, label: s.name, value: s.bookings, rows: [{ label: "Earned", value: formatRupees(s.revenue) }] }));
  const total = rows.reduce((n, r) => n + r.value, 0);
  return (
    <ChartCard title="Bookings By Source" note={total ? `${total} bookings created in this period` : "Where bookings come from"}>
      <BarList rows={rows} format={(v) => String(v)} limit={6} emptyText="No bookings in this period." />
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
