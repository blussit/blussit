import { Link } from "react-router-dom";
import { ChevronRight } from "lucide-react";
import type { CenterProfit } from "../../api/centerProfit";
import { formatINR } from "../admin/kpi/charts";
import { Fold } from "./Fold";

type Line = { key: string; label: string; hint: string; amount: number; sign: "+" | "−"; to?: string };

/**
 * How profit is built, from the server's `bridge`: Earned + plan washes − captain pay − franchise share − center costs − refunds.
 * Folded by default; each cost line opens the screen that holds its rows. Nothing here is computed in the browser.
 */
export function ProfitBridge({ data, centerId, from, to }: { data: CenterProfit; centerId: string; from: string; to: string }) {
  const b = data.bridge;
  const center = centerId ? `&center=${centerId}` : "";
  const lines: Line[] = [
    { key: "earned", label: "Earned (Washes Completed)", hint: "Bill after discounts, with tips", amount: b.earned, sign: "+" },
    { key: "plan_wash_revenue", label: "Plan Wash Revenue", hint: "Plan price recognised for plan washes done", amount: b.plan_wash_revenue, sign: "+" },
    { key: "captain_pay", label: "Captain Pay", hint: "Commission, salary, plan-wash and society pay", amount: b.captain_pay, sign: "−", to: "/admin/captain-salary" },
    { key: "franchise_share", label: "Franchise Share", hint: "Partner share on franchise centers", amount: b.franchise_share, sign: "−", to: "/admin/franchise" },
    { key: "center_costs", label: "Center Costs", hint: "Rent, supplies, repairs and other debits tagged to the center", amount: b.center_costs, sign: "−", to: `/admin/finance?type=debit&from=${from}&to=${to}${center}` },
    { key: "refunds", label: "Refunds", hint: "Money given back to customers", amount: b.refunds, sign: "−", to: `/admin/finance?category=Customer%20Refund&from=${from}&to=${to}${center}` },
  ];
  const margin = data.totals.margin_pct;
  return (
    <Fold
      title="How Profit Is Built"
      storageKey="profit-bridge"
      summary={
        <>
          Profit <span className="font-mono-num font-semibold text-[#0E1A33]">{formatINR(b.profit)}</span>
          {margin != null ? ` · ${margin}% margin` : ""} · completed-day basis
        </>
      }
    >
      <div className="space-y-0.5 text-sm" data-testid="profit-bridge">
        {lines.map((l) => {
          const row = (
            <>
              <span className="min-w-0">
                <span className="block text-[#0E1A33]">{l.label}</span>
                <span className="block text-xs text-[#5F6878]">{l.hint}</span>
              </span>
              <span className="flex shrink-0 items-center gap-1 font-mono-num">
                {l.sign} {formatINR(Math.abs(l.amount))}
                {l.to && <ChevronRight className="h-3.5 w-3.5 text-[#9AA3B2]" aria-hidden />}
              </span>
            </>
          );
          const cls = "flex w-full items-center justify-between gap-3 rounded-lg px-2.5 py-2 text-left";
          return l.to ? (
            <Link key={l.key} to={l.to} className={`${cls} transition-colors hover:bg-[#FFFCF0]`}>{row}</Link>
          ) : (
            <div key={l.key} className={cls}>{row}</div>
          );
        })}
        <div className="flex items-center justify-between gap-3 border-t border-[#0E1A33] px-2.5 pt-2.5 font-semibold text-[#0E1A33]">
          <span>Profit</span>
          <span className={`font-mono-num ${b.profit < 0 ? "text-[#B42318]" : ""}`}>{formatINR(b.profit)}</span>
        </div>
        {data.unallocated && data.unallocated.center_costs > 0 && (
          <p className="mt-2 rounded-lg bg-[#F7F9FC] px-3 py-2 text-xs text-[#5F6878]">
            Shared Costs Of {formatINR(data.unallocated.center_costs)} (Head Office, Not Assigned) Belong To No Single Center And Are Not Inside Any Center's Profit.
          </p>
        )}
      </div>
    </Fold>
  );
}
