import { useMemo, useState } from "react";
import { ArrowDown, ArrowUp } from "lucide-react";
import type { CenterProfit, CenterProfitRow, ProfitFigures } from "../../api/centerProfit";
import { formatINR } from "../admin/kpi/charts";
import { toTitle } from "../../lib/titleCase";

type SortKey = "center_name" | "washes" | "earned" | "plan_wash_revenue" | "received" | "dues" | "captain_pay" | "other_costs" | "profit" | "margin_pct";

/** Franchise share + center costs + refunds: the costs between captain pay and profit. A sum of three API fields, labelled as such. */
const otherCosts = (f: Pick<ProfitFigures, "franchise_share" | "center_costs" | "refunds">) => f.franchise_share + f.center_costs + f.refunds;

const COLUMNS: { key: SortKey; label: string; tip?: string; right?: boolean }[] = [
  { key: "washes", label: "Washes", right: true },
  { key: "earned", label: "Earned", tip: "Bill of washes completed in the period, after discounts, with tips", right: true },
  { key: "plan_wash_revenue", label: "Plan Washes", tip: "Plan price recognised for the plan washes this center did", right: true },
  { key: "received", label: "Money Received", tip: "Cash and online actually received for this center's bookings", right: true },
  { key: "dues", label: "Dues", tip: "Completed washes still unpaid", right: true },
  { key: "captain_pay", label: "Captain Pay", tip: "Commission, salary, plan-wash and society pay accrued for this center", right: true },
  { key: "other_costs", label: "Other Costs", tip: "Franchise share + center costs + refunds", right: true },
  { key: "profit", label: "Profit", right: true },
  { key: "margin_pct", label: "Margin", right: true },
];

const valueOf = (r: CenterProfitRow, k: SortKey): number | string => (k === "other_costs" ? otherCosts(r) : k === "center_name" ? r.center_name : (r[k as keyof CenterProfitRow] as number) ?? -Infinity);

/**
 * Center-wise profit, one row per center: sortable, a click on a row filters the whole dashboard to that center. Every figure is
 * the server's (GET /analytics/center-profit); the only arithmetic here is "Other Costs" = three of its fields added.
 */
export function CentersTable({ data, selectedId, onSelect }: { data: CenterProfit; selectedId: string; onSelect: (centerId: string) => void }) {
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: "profit", dir: -1 });
  const rows = useMemo(() => {
    const copy = [...data.rows];
    copy.sort((a, b) => {
      const x = valueOf(a, sort.key);
      const y = valueOf(b, sort.key);
      return (typeof x === "string" ? x.localeCompare(String(y)) : (x as number) - (y as number)) * sort.dir;
    });
    return copy;
  }, [data.rows, sort]);
  const shared = data.unallocated?.center_costs || 0;
  const hasShared = data.unallocated != null; // the row exists for all-centers callers only (a scoped supervisor gets null)
  const toggle = (key: SortKey) => setSort((s) => (s.key === key ? { key, dir: s.dir === 1 ? -1 : 1 } : { key, dir: -1 }));

  const money = (v: number | null | undefined) => (v == null ? "—" : formatINR(v));
  const pct = (v: number | null | undefined) => (v == null ? "—" : `${v}%`);
  const profitTone = (v: number) => (v < 0 ? "text-[#B42318]" : "text-[#0E1A33]");

  const cards = (
    <ul className="space-y-2.5 md:hidden">
      {rows.map((r) => {
        const on = selectedId === r.center_id;
        const stat = (label: string, value: string, tone = "") => (
          <div className="min-w-0">
            <dt className="text-[11px] text-[#5F6878]">{label}</dt>
            <dd className={`font-mono-num text-[13px] font-semibold ${tone || "text-[#0E1A33]"}`}>{value}</dd>
          </div>
        );
        return (
          <li key={r.center_id}>
            <button
              type="button"
              onClick={() => onSelect(on ? "" : r.center_id)}
              aria-pressed={on}
              className={`w-full rounded-2xl border p-3.5 text-left transition-colors ${on ? "border-[#0E1A33] bg-[#FFF4CD]" : "border-[#E4E9F1] bg-white"}`}
            >
              <span className="flex items-start justify-between gap-3">
                <span className="min-w-0">
                  <span className="block truncate font-semibold text-[#0E1A33]">{toTitle(r.center_name)}</span>
                  {r.city && <span className="block text-xs text-[#5F6878]">{r.city}</span>}
                </span>
                <span className="shrink-0 text-right">
                  <span className={`font-mono-num block text-lg font-bold leading-none ${profitTone(r.profit)}`}>{money(r.profit)}</span>
                  <span className="text-[11px] text-[#5F6878]">Profit · {pct(r.margin_pct)}</span>
                </span>
              </span>
              <dl className="mt-3 grid grid-cols-3 gap-x-3 gap-y-2 border-t border-[#EEF2F7] pt-3">
                {stat("Washes", String(r.washes))}
                {stat("Earned", money(r.earned))}
                {stat("Plan Washes", money(r.plan_wash_revenue))}
                {stat("Received", money(r.received))}
                {stat("Dues", money(r.dues), r.dues > 0 ? "text-[#B45309]" : "")}
                {stat("Captain Pay", money(r.captain_pay))}
                {stat("Other Costs", money(otherCosts(r)))}
              </dl>
            </button>
          </li>
        );
      })}
      {hasShared && (
        <li className="rounded-2xl border border-dashed border-[#E4E9F1] px-3.5 py-3 text-sm text-[#5F6878]">
          <span className="font-medium">Head Office / Shared Costs</span> {money(shared)} <span className="text-xs">— Head Office And Not Assigned, In No Center's Profit</span>
        </li>
      )}
      <li className="rounded-2xl border border-[#0E1A33] px-3.5 py-3">
        <span className="flex items-baseline justify-between gap-3 font-semibold text-[#0E1A33]">
          <span>All Centers</span>
          <span className={`font-mono-num ${profitTone(data.totals.profit)}`}>{money(data.totals.profit)} <span className="text-[11px] font-normal text-[#5F6878]">Profit · {pct(data.totals.margin_pct)}</span></span>
        </span>
        <span className="mt-1 block text-xs text-[#5F6878]">
          {data.totals.washes} washes · Earned {money(data.totals.earned)} · Received {money(data.totals.received)} · Dues {money(data.totals.dues)}
        </span>
      </li>
    </ul>
  );

  return (
    <>
      {cards}
      <div className="hidden overflow-x-auto md:block">
      <table className="w-full min-w-[820px] text-left text-sm">
        <thead>
          <tr className="border-b border-[#E4E9F1] text-[12px] text-[#5F6878]">
            <th className="px-3 py-2.5 font-medium">
              <button type="button" onClick={() => toggle("center_name")} className="inline-flex items-center gap-1 hover:text-[#0E1A33]">
                Center {sort.key === "center_name" && (sort.dir === 1 ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />)}
              </button>
            </th>
            {COLUMNS.map((c) => (
              <th key={c.key} className="px-3 py-2.5 text-right font-medium" title={c.tip}>
                <button type="button" onClick={() => toggle(c.key)} className="inline-flex items-center gap-1 hover:text-[#0E1A33]">
                  {c.label} {sort.key === c.key && (sort.dir === 1 ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />)}
                </button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const on = selectedId === r.center_id;
            return (
              <tr
                key={r.center_id}
                onClick={() => onSelect(on ? "" : r.center_id)}
                className={`cursor-pointer border-b border-[#EEF2F7] transition-colors hover:bg-[#FFFCF0] ${on ? "bg-[#FFF4CD]" : ""}`}
                aria-selected={on}
              >
                <td className="px-3 py-3">
                  <span className="block font-semibold text-[#0E1A33]">{toTitle(r.center_name)}</span>
                  {r.city && <span className="block text-xs text-[#5F6878]">{r.city}</span>}
                </td>
                <td className="font-mono-num px-3 py-3 text-right">{r.washes}</td>
                <td className="font-mono-num px-3 py-3 text-right">{money(r.earned)}</td>
                <td className="font-mono-num px-3 py-3 text-right">{money(r.plan_wash_revenue)}</td>
                <td className="font-mono-num px-3 py-3 text-right">{money(r.received)}</td>
                <td className={`font-mono-num px-3 py-3 text-right ${r.dues > 0 ? "font-semibold text-[#B45309]" : ""}`}>{money(r.dues)}</td>
                <td className="font-mono-num px-3 py-3 text-right">{money(r.captain_pay)}</td>
                <td className="font-mono-num px-3 py-3 text-right">{money(otherCosts(r))}</td>
                <td className={`font-mono-num px-3 py-3 text-right font-bold ${profitTone(r.profit)}`}>{money(r.profit)}</td>
                <td className="font-mono-num px-3 py-3 text-right">{pct(r.margin_pct)}</td>
              </tr>
            );
          })}
          {hasShared && (
            <tr className="border-b border-[#EEF2F7] text-[#5F6878]">
              <td className="px-3 py-3" colSpan={7}>
                <span className="font-medium">Head Office / Shared Costs</span> <span className="text-xs">— Head Office And Not Assigned, Not Part Of Any Center's Profit</span>
              </td>
              <td className="font-mono-num px-3 py-3 text-right">{money(shared)}</td>
              <td colSpan={2} />
            </tr>
          )}
        </tbody>
        <tfoot>
          <tr className="border-t border-[#0E1A33] font-semibold text-[#0E1A33]">
            <td className="px-3 py-3">All Centers</td>
            <td className="font-mono-num px-3 py-3 text-right">{data.totals.washes}</td>
            <td className="font-mono-num px-3 py-3 text-right">{money(data.totals.earned)}</td>
            <td className="font-mono-num px-3 py-3 text-right">{money(data.totals.plan_wash_revenue)}</td>
            <td className="font-mono-num px-3 py-3 text-right">{money(data.totals.received)}</td>
            <td className="font-mono-num px-3 py-3 text-right">{money(data.totals.dues)}</td>
            <td className="font-mono-num px-3 py-3 text-right">{money(data.totals.captain_pay)}</td>
            <td className="font-mono-num px-3 py-3 text-right">{money(otherCosts(data.totals))}</td>
            <td className={`font-mono-num px-3 py-3 text-right ${profitTone(data.totals.profit)}`}>{money(data.totals.profit)}</td>
            <td className="font-mono-num px-3 py-3 text-right">{pct(data.totals.margin_pct)}</td>
          </tr>
        </tfoot>
      </table>
      </div>
    </>
  );
}
