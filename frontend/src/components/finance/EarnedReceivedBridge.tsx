import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronRight } from "lucide-react";
import { financeApi, type RevenueLine } from "../../api/finance";
import { Modal, Panel } from "../ui";
import { rupeesText } from "../../lib/paise";
import { EARNED_DEFINITION, RECEIVED_DEFINITION } from "../../lib/moneyDefinitions";
import { MoneyHealthButton } from "../money/MoneyHealth";
import { MoneyReviewPanel } from "../money/MoneyReview";
import { useAuth } from "../../context/AuthContext";

const paise = (rupees: number) => Math.round(rupees * 100);
const signed = (rupees: number) => `${rupees < 0 ? "− " : rupees > 0 ? "+ " : ""}${rupeesText(Math.abs(paise(rupees)))}`;
/** The checks behind a line that has an admin fix (the others are real, unpaid bookings). */
const REVIEW_CODES_FOR: Partial<Record<RevenueLine["key"], string[]>> = { above_bill: ["D1", "D3", "D4"] };

/**
 * The ONE bridge between Analytics' "Earned" and Finance's "Money Received" — every rupee on a named line, adding up exactly
 * (server: RevenueLedger.reconcile, which reads the same readers both screens use). It is the same component on the Finance page
 * (open) and under Analytics' Revenue Earned card (folded), for the same days, so the two screens can only differ by a named line.
 */
export function EarnedReceivedBridge({ from, to, collapsible = false }: { from: string; to: string; collapsible?: boolean }) {
  const [folded, setFolded] = useState(collapsible);
  const [open, setOpen] = useState<RevenueLine | null>(null);
  const query = useQuery({ queryKey: ["finance-reconciliation", from, to], queryFn: () => financeApi.reconciliation(from, to) });
  const r = query.data;
  if (query.isError || (!query.isLoading && !r)) return null;

  const summary = r ? `Earned ${rupeesText(paise(r.earned_total))} → Money Received ${rupeesText(paise(r.received_total))}` : "Checking…";
  const body = !r ? (
    <p className="text-sm text-[var(--color-text-secondary)]">Checking…</p>
  ) : (
    <div className="space-y-1.5 text-sm" data-testid="revenue-reconciliation">
      <p className="px-2 text-xs text-[var(--color-text-secondary)]">{EARNED_DEFINITION}</p>
      <Row label="Bookings Earned (Completed Washes)" value={rupeesText(paise(r.earned))} />
      <Row label="Plan Sales (Earned)" value={rupeesText(paise(r.plan_earned))} />
      <Row label="Earned (Total)" value={rupeesText(paise(r.earned_total))} strong />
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
      {r.plan_wallet_refunds !== 0 && <Row label="Plan Money Given Back To Customer Wallets" value={signed(-r.plan_wallet_refunds)} />}
      <div className="border-t border-gray-100 pt-1.5">
        <p className="px-2 pb-1 text-xs text-[var(--color-text-secondary)]">{RECEIVED_DEFINITION}</p>
        <Row label="Received (Cash + Online)" value={rupeesText(paise(r.received_gross))} />
        <Row label="Paid Back To Customers" value={r.paid_back ? `− ${rupeesText(paise(r.paid_back))}` : "—"} />
        <Row label="Refunded To Customers" value={r.refunded ? `− ${rupeesText(paise(r.refunded))}` : "—"} />
        <Row label="Money Received (Bookings)" value={rupeesText(paise(r.received_net))} />
        <Row label="Plan Sales (Received)" value={rupeesText(paise(r.plan_sales))} />
        <Row label="Money Received (Total)" value={rupeesText(paise(r.received_total))} strong />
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
      <div className="px-2 pt-1">
        <MoneyHealthButton label="Review In Money Health" initialTab="review" />
      </div>
    </div>
  );

  return (
    <>
      {collapsible ? (
        <div className="rounded-2xl border border-[var(--color-card-border)] bg-white">
          <button
            type="button"
            className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left"
            aria-expanded={!folded}
            onClick={() => setFolded(!folded)}
            data-testid="bridge-toggle"
          >
            <span className="text-sm font-semibold text-black">
              {summary} <span className="font-normal text-[var(--color-text-secondary)]">· Why They Differ</span>
            </span>
            <ChevronDown className={`h-4 w-4 shrink-0 text-[#5F6878] transition-transform ${folded ? "" : "rotate-180"}`} aria-hidden />
          </button>
          {!folded && <div className="border-t border-gray-100 px-3 py-3">{body}</div>}
        </div>
      ) : (
        <Panel title="Earned Vs Money Received" description="Analytics shows what was earned by washes completed in the period. Finance shows the money actually received. This is the difference, line by line.">
          {body}
        </Panel>
      )}
      <Modal open={!!open} onClose={() => setOpen(null)} title={open?.label || ""} maxWidth={open && REVIEW_CODES_FOR[open.key] ? "max-w-6xl" : "max-w-xl"}>
        {open && <LineBookings line={open} from={from} to={to} />}
      </Modal>
    </>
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

const NOT_COLLECTED_ACTION = "Ask The Captain If Cash Was Taken, Then Record The Payment On The Booking.";

function LineBookings({ line, from, to }: { line: RevenueLine; from: string; to: string }) {
  const { user } = useAuth();
  const query = useQuery({ queryKey: ["finance-reconciliation-line", line.key, from, to], queryFn: () => financeApi.reconciliationLine(line.key, from, to) });
  const codes = REVIEW_CODES_FOR[line.key];
  return (
    <div className="space-y-3">
      <p className="text-sm text-[var(--color-text-secondary)]">{line.hint}</p>
      {line.key === "not_collected" && <p className="rounded-xl bg-amber-50 px-3 py-2 text-sm font-medium text-amber-800">{NOT_COLLECTED_ACTION}</p>}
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
                  {b.scheduled_date ? ` · ${b.scheduled_date.slice(0, 10)}` : ""}
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-3">
                <span className="font-mono-num font-semibold">{signed(b.difference)}</span>
                <a href={`/admin/bookings?highlight=${b.booking_id}`} target="_blank" rel="noopener noreferrer" className="text-xs font-semibold text-black underline underline-offset-2">
                  Open Booking
                </a>
              </div>
            </li>
          ))}
        </ul>
      )}
      {codes && user?.role === "admin" && (
        <div className="space-y-2 border-t border-gray-100 pt-3">
          <p className="text-sm font-semibold text-black">Review And Fix</p>
          <p className="text-xs text-[var(--color-text-secondary)]">The same Needs Review list as Money Health, narrowed to these bookings. Approve a fix, or leave a booking as it is.</p>
          <MoneyReviewPanel compact autoScan codes={codes} />
        </div>
      )}
    </div>
  );
}
