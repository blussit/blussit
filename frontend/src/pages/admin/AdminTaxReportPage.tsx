import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, Download, TriangleAlert } from "lucide-react";
import { adminServiceCenterApi } from "../../api/admin";
import { taxApi, type TaxReport } from "../../api/tax";
import { Button, ErrorState, Panel, Select, Spinner } from "../../components/ui";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { centerLabel } from "../../lib/centerLabel";
import { todayIST } from "../../lib/date";

/** Paise → "₹1,180" or "₹1,180.50" — tax needs the paisa, so this never rounds to whole rupees. */
const money = (paise: number) => {
  const r = paise / 100;
  const body = `₹${Math.abs(r).toLocaleString("en-IN", { minimumFractionDigits: Number.isInteger(r) ? 0 : 2, maximumFractionDigits: 2 })}`;
  return r < 0 ? `-${body}` : body;
};

/** Admin → Money → Tax Report: the month's taxable value and tax by head and rate, with a tie-out that proves it equals Finance. */
export default function AdminTaxReportPage() {
  const toast = useToast();
  const [month, setMonth] = useState(() => todayIST().slice(0, 7));
  const [centerId, setCenterId] = useState("");
  const [busy, setBusy] = useState(false);
  const centers = useQuery({ queryKey: ["admin-centers-history", "tax-filter"], queryFn: () => adminServiceCenterApi.list({ page: 1, page_size: 100, include_archived: true }), staleTime: 5 * 60_000 });
  const report = useQuery({ queryKey: ["tax-report", month, centerId], queryFn: () => taxApi.report(month, centerId || undefined), enabled: /^\d{4}-\d{2}$/.test(month) });
  const r: TaxReport | undefined = report.data;

  const download = async () => {
    setBusy(true);
    try {
      const blob = await taxApi.downloadCsv(month, centerId || undefined);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `blussit-tax-report-${month}.csv`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      toast.push({ tone: "error", title: "Couldn't download", message: getErrorMessage(e) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto max-w-6xl space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--ui-ink,#0E1A33)]">Tax Report</h1>
          <p className="text-sm text-[var(--ui-muted,#5F6878)]">Taxable value and tax for the month, by head and rate. Prices include tax.</p>
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-xs font-semibold text-[var(--ui-muted,#5F6878)]">
            Month
            <input type="month" value={month} max={todayIST().slice(0, 7)} onChange={(e) => setMonth(e.target.value)}
              className="mt-1 block h-10 rounded-xl border border-[var(--color-card-border)] bg-white px-3 text-sm text-[var(--ui-ink,#0E1A33)]" />
          </label>
          <Select compact aria-label="Service Center" value={centerId} onChange={(e) => setCenterId(e.target.value)}>
            <option value="">All Centers</option>
            {(centers.data?.data ?? []).map((c) => <option key={c.id} value={c.id}>{centerLabel(c)}</option>)}
          </Select>
          <Button variant="outline" isLoading={busy} onClick={() => void download()}><Download className="mr-1.5 h-4 w-4" aria-hidden="true" /> Download CSV</Button>
        </div>
      </div>

      {report.isLoading && <div className="flex justify-center py-10"><Spinner /></div>}
      {report.isError && <ErrorState message={getErrorMessage(report.error)} onRetry={() => void report.refetch()} />}
      {r && (
        <>
          <p className={`rounded-xl border px-3 py-2 text-xs font-semibold ${r.registered ? "border-[#BBF7D0] bg-[#F0FDF4] text-[#166534]" : "border-[#F3E5B5] bg-[#FFFCF0] text-[var(--ui-ink,#0E1A33)]"}`}>
            {r.registered ? `GSTIN ${r.company.gstin}${r.company.legal_name ? ` · ${r.company.legal_name}` : ""}` : "Not Registered: Every Rate Is 0, So Taxable Value Equals The Amount"}
          </p>
          <Panel title="Tax By Head And Rate" description={r.basis}>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[820px] text-left text-sm">
                <thead>
                  <tr className="border-b border-[var(--color-card-border)] text-xs text-[var(--ui-muted,#5F6878)]">
                    {["Head", "Rate", "Place", "Sales", "Billed", "Credit Notes", "Taxable Value", "CGST", "SGST", "IGST", "Tax"].map((h, i) => (
                      <th key={h} className={`px-3 py-2 font-semibold ${i > 2 ? "text-right" : ""}`}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--color-card-border)]">
                  {r.rows.length === 0 && <tr><td colSpan={11} className="px-3 py-6 text-center text-[var(--ui-muted,#5F6878)]">No Sales In This Month.</td></tr>}
                  {r.rows.map((x) => (
                    <tr key={`${x.head}-${x.rate_percent}-${x.place}`}>
                      <td className="px-3 py-2 font-medium">{x.label}</td>
                      <td className="px-3 py-2">{x.rate_percent}%</td>
                      <td className="px-3 py-2">{x.place === "inter" ? "Inter-State" : "Intra-State"}</td>
                      <td className="px-3 py-2 text-right font-mono-num">{x.count}</td>
                      <td className="px-3 py-2 text-right font-mono-num">{money(x.gross_paise)}</td>
                      <td className="px-3 py-2 text-right font-mono-num">{money(-x.credit_paise)}</td>
                      <td className="px-3 py-2 text-right font-mono-num">{money(x.taxable_paise)}</td>
                      <td className="px-3 py-2 text-right font-mono-num">{money(x.cgst_paise)}</td>
                      <td className="px-3 py-2 text-right font-mono-num">{money(x.sgst_paise)}</td>
                      <td className="px-3 py-2 text-right font-mono-num">{money(x.igst_paise)}</td>
                      <td className="px-3 py-2 text-right font-mono-num font-semibold">{money(x.tax_paise)}</td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr className="border-t-2 border-[var(--color-card-border)] font-semibold">
                    <td className="px-3 py-2" colSpan={3}>Total</td>
                    <td className="px-3 py-2 text-right font-mono-num">{r.totals.count}</td>
                    <td className="px-3 py-2 text-right font-mono-num">{money(r.totals.gross_paise)}</td>
                    <td className="px-3 py-2 text-right font-mono-num">{money(-r.totals.credit_paise)}</td>
                    <td className="px-3 py-2 text-right font-mono-num">{money(r.totals.taxable_paise)}</td>
                    <td className="px-3 py-2 text-right font-mono-num">{money(r.totals.cgst_paise)}</td>
                    <td className="px-3 py-2 text-right font-mono-num">{money(r.totals.sgst_paise)}</td>
                    <td className="px-3 py-2 text-right font-mono-num">{money(r.totals.igst_paise)}</td>
                    <td className="px-3 py-2 text-right font-mono-num">{money(r.totals.tax_paise)}</td>
                  </tr>
                </tfoot>
              </table>
            </div>
            {r.truncated && <p className="border-t border-[var(--color-card-border)] px-5 py-3 text-xs font-semibold text-[#B45309]">Showing The First 50,000 Sales Of A Head. Narrow By Center.</p>}
          </Panel>

          <Panel title="Does It Match Finance?" description="Every total below comes from the same numbers Finance and Analytics read.">
            <ul className="divide-y divide-[var(--color-card-border)]">
              {r.ties.map((t) => (
                <li key={t.key} className="flex flex-wrap items-start justify-between gap-3 px-5 py-3">
                  <div className="min-w-0">
                    <p className="flex items-center gap-2 text-sm font-semibold text-[var(--ui-ink,#0E1A33)]">
                      {t.ties ? <CheckCircle2 className="h-4 w-4 text-[#16A34A]" aria-hidden="true" /> : <TriangleAlert className="h-4 w-4 text-[#B45309]" aria-hidden="true" />}
                      {t.label}
                    </p>
                    <p className="mt-0.5 max-w-xl text-xs text-[var(--ui-muted,#5F6878)]">{t.ties ? "Ties To The Paisa." : `Difference ${money(t.difference_paise)}. ${t.note}`}</p>
                  </div>
                  <p className="font-mono-num text-sm">
                    {money(t.tax_report_paise)} <span className="text-[var(--ui-muted,#5F6878)]">vs</span> {money(t.finance_paise)}
                  </p>
                </li>
              ))}
              {r.extras.map((x) => (
                <li key={x.label} className="flex items-center justify-between gap-3 px-5 py-3 text-sm">
                  <span className="text-[var(--ui-muted,#5F6878)]">{x.label}</span>
                  <span className="font-mono-num">{money(x.amount_paise)}</span>
                </li>
              ))}
            </ul>
          </Panel>

          {r.received && (
            <details className="group rounded-2xl border border-[var(--color-card-border)] bg-white">
              <summary className="flex min-h-12 cursor-pointer list-none items-center justify-between px-5 py-3 text-sm font-semibold text-[var(--ui-ink,#0E1A33)] [&::-webkit-details-marker]:hidden">
                Why Money Received Differs From What Was Billed
                <span aria-hidden="true" className="text-[var(--ui-muted,#5F6878)] transition-transform duration-200 group-open:rotate-180">⌄</span>
              </summary>
              <div className="border-t border-[var(--color-card-border)] px-5 py-3 text-sm">
                <p>Earned (Bookings) ₹{r.received.earned.toLocaleString("en-IN")} → Money Received ₹{r.received.money_received.toLocaleString("en-IN")}</p>
                <ul className="mt-2 space-y-1 text-[var(--ui-muted,#5F6878)]">
                  {r.received.lines.map((l) => <li key={l.label}>{l.label}: ₹{l.amount.toLocaleString("en-IN")} ({l.count} {l.count === 1 ? "booking" : "bookings"})</li>)}
                </ul>
              </div>
            </details>
          )}

          <ul className="list-disc space-y-1 pl-5 text-xs text-[var(--ui-muted,#5F6878)]">
            {r.notes.map((n) => <li key={n}>{n}</li>)}
          </ul>
        </>
      )}
    </div>
  );
}
