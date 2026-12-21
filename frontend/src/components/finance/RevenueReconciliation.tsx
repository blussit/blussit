import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { financeApi, type RevenueLine } from "../../api/finance";
import { Modal, Panel } from "../ui";
import { rupeesText } from "../../lib/paise";
import { CashMismatchesButton } from "../payroll/CashMismatches";

const paise = (rupees: number) => Math.round(rupees * 100);
const signed = (rupees: number) => `${rupees < 0 ? "− " : rupees > 0 ? "+ " : ""}${rupeesText(Math.abs(paise(rupees)))}`;

/**
 * Why Analytics' "Earned" and this page's "Money Received" differ — every rupee on a named line, adding up exactly
 * (server: RevenueLedger). A line is a button: it lists the bookings behind it.
 */
export function RevenueReconciliation({ from, to }: { from: string; to: string }) {
  const [open, setOpen] = useState<RevenueLine | null>(null);
  const query = useQuery({ queryKey: ["finance-reconciliation", from, to], queryFn: () => financeApi.reconciliation(from, to) });
  const r = query.data;
  if (query.isError || (!query.isLoading && !r)) return null;

  return (
    <Panel title="Earned Vs Money Received" description="Analytics shows what was earned by washes completed in the period. Finance shows the money actually received. This is the difference, line by line.">
      {!r ? (
        <p className="text-sm text-[var(--color-text-secondary)]">Checking…</p>
      ) : (
        <div className="space-y-1.5 text-sm" data-testid="revenue-reconciliation">
          <Row label="Earned (Analytics, Completed Washes)" value={rupeesText(paise(r.earned))} strong />
          {r.lines.map((line) => (
            <button
              key={line.key}
              type="button"
              disabled={!line.count}
              onClick={() => setOpen(line)}
              className="flex w-full items-center justify-between gap-3 rounded-lg px-2 py-1.5 text-left transition-colors enabled:hover:bg-gray-50 disabled:cursor-default"
            >
              <span className={`min-w-0 ${line.key === "above_bill" && line.amount !== 0 ? "font-medium text-amber-700" : "text-[var(--color-text-secondary)]"}`}>
                {line.label}
                {line.count ? <span className="ml-1.5 text-xs text-[var(--color-text-secondary)]">({line.count})</span> : null}
              </span>
              <span className="flex shrink-0 items-center gap-1 font-mono-num">
                {line.count || line.amount ? signed(line.amount) : "—"}
                {line.count ? <ChevronRight className="h-3.5 w-3.5 text-[#5F6878]" aria-hidden /> : null}
              </span>
            </button>
          ))}
          <div className="border-t border-gray-100 pt-1.5">
            <Row label="Received (Cash + Online)" value={rupeesText(paise(r.received_gross))} strong />
            <Row label="Paid Back To Customers" value={r.paid_back ? `− ${rupeesText(paise(r.paid_back))}` : "—"} />
            <Row label="Refunded To Customers" value={r.refunded ? `− ${rupeesText(paise(r.refunded))}` : "—"} />
            <Row label="Money Received (Card Above)" value={rupeesText(paise(r.received_net))} strong />
          </div>
          {(r.memo_lines || []).filter((m) => m.amount !== 0 || m.count > 0).map((m) => (
            <p key={m.key} className="rounded-lg bg-gray-50 px-3 py-2 text-xs text-[var(--color-text-secondary)]" title={m.hint}>
              <span className="font-medium text-[var(--color-text-primary)]">{m.label}:</span> <span className="font-mono-num">{rupeesText(paise(m.amount))}</span>
              {m.count ? ` (${m.count})` : ""} — Not Part Of The Lines Above.
            </p>
          ))}
          {r.unexplained !== 0 && (
            <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-xs text-[var(--color-error)]">
              {rupeesText(paise(Math.abs(r.unexplained)))} Could Not Be Explained. Please Report This.
            </p>
          )}
        </div>
      )}
      <Modal open={!!open} onClose={() => setOpen(null)} title={open?.label || ""} maxWidth="max-w-xl">
        {open && <LineBookings line={open} from={from} to={to} />}
      </Modal>
    </Panel>
  );
}

function Row({ label, value, strong }: { label: string; value: string; strong?: boolean }) {
  return (
    <div className="flex items-center justify-between gap-3 px-2 py-1">
      <span className={strong ? "font-semibold text-[var(--color-text-primary)]" : "text-[var(--color-text-secondary)]"}>{label}</span>
      <span className={`font-mono-num ${strong ? "font-semibold text-[var(--color-text-primary)]" : ""}`}>{value}</span>
    </div>
  );
}

function LineBookings({ line, from, to }: { line: RevenueLine; from: string; to: string }) {
  const query = useQuery({ queryKey: ["finance-reconciliation-line", line.key, from, to], queryFn: () => financeApi.reconciliationLine(line.key, from, to) });
  return (
    <div className="space-y-3">
      <p className="text-sm text-[var(--color-text-secondary)]">{line.hint}</p>
      {query.isLoading ? (
        <p className="text-sm text-[var(--color-text-secondary)]">Loading…</p>
      ) : (
        <ul className="divide-y divide-gray-100 rounded-xl border border-gray-100">
          {(query.data || []).map((b) => (
            <li key={b.booking_id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
              <div className="min-w-0">
                <p className="font-semibold text-[var(--color-text-primary)]">{b.booking_number || "Booking"}</p>
                <p className="text-xs text-[var(--color-text-secondary)]">
                  Billed <span className="font-mono-num">{rupeesText(paise(b.total))}</span> · Received <span className="font-mono-num">{rupeesText(paise(b.received))}</span>
                  {b.scheduled_date ? ` · ${b.scheduled_date}` : ""}
                </p>
              </div>
              <span className="shrink-0 font-mono-num font-semibold">{signed(b.difference)}</span>
            </li>
          ))}
        </ul>
      )}
      {line.key === "above_bill" && (
        <div className="rounded-xl bg-gray-50 px-3 py-2 text-xs text-[var(--color-text-secondary)]">
          These bookings are recorded with more money than their bill. If the customer simply paid less at the door, correct them here — nothing else changes.
          <CashMismatchesButton />
        </div>
      )}
    </div>
  );
}
