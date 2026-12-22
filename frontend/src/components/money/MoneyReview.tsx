import { Fragment, useEffect, useRef, useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Wrench } from "lucide-react";
import { Button, EmptyState, ErrorState, Input, Modal, Select } from "../ui";
import { adminServiceCenterApi } from "../../api/admin";
import { moneyApi, REVIEW_CODES, type ReviewLine, type ReviewRow } from "../../api/moneyCheck";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { formatDateTime } from "../../lib/date";
import { MoneyBackfillPanel } from "./MoneyBackfill";
import { RecordPaymentDialog } from "./RecordPaymentDialog";

const WINDOWS: { label: string; days: number | null }[] = [
  { label: "Last 90 Days", days: 90 },
  { label: "Last 30 Days", days: 30 },
  { label: "All Bookings", days: null },
];

const rupees = (v: unknown) => (typeof v === "number" ? `₹${v.toLocaleString("en-IN", { maximumFractionDigits: 2 })}` : v == null ? "—" : String(v));
const keyOf = (bookingId: string, code: string) => `${bookingId}|${code}`;

type Dialog =
  | { kind: "leave"; bookingId: string; code: string; label: string }
  | { kind: "pay"; bookingId: string; bookingNumber: string; due: number }
  | { kind: "payroll_add" | "payroll_leave"; bookingId: string; captainId: string; captainName: string; difference: number }
  | { kind: "confirm" }
  | null;
/** The dialogs that ask for a reason (everything except the confirm list and Record Payment, which has its own dialog). */
type ReasonDialog = Exclude<Dialog, null | { kind: "confirm" } | { kind: "pay" }>;

/**
 * Admin only — "Needs Review": the OLDER bookings whose money does not add up, each with ONE plain suggested fix and the numbers
 * (now → suggested). Nothing is changed until an admin approves it here, one at a time or ticked together (each ticked row is
 * re-read and re-checked on the server first). A booking whose payroll is already paid is only ever a decision.
 */
export function MoneyReviewPanel({
  codes, captainId, compact = false, autoScan = false,
}: {
  /** Open the list already narrowed to these checks (e.g. the cash / received ones) — the same list, just filtered. */
  codes?: string[];
  captainId?: string;
  /** No backfill and no scan controls: used inside the Finance / cash dialogs. */
  compact?: boolean;
  /** Re-check the last 90 days when it opens, so the list is as fresh as the old live dialogs were. */
  autoScan?: boolean;
} = {}) {
  const qc = useQueryClient();
  const toast = useToast();
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState<"" | "fix" | "decide">("");
  const [code, setCode] = useState("");
  const [center, setCenter] = useState("");
  const [days, setDays] = useState<number | null>(90);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [dialog, setDialog] = useState<Dialog>(null);
  const [reason, setReason] = useState("");
  const [scan, setScan] = useState<{ running: boolean; scanned: number; flagged: number; note: string }>({ running: false, scanned: 0, flagged: 0, note: "" });
  const pausedRef = useRef(false);

  const centers = useQuery({ queryKey: ["wa-campaign-centers"], queryFn: () => adminServiceCenterApi.list({ page_size: 100 }).then((r) => r.data), staleTime: 300_000 });
  const list = useQuery({
    queryKey: ["money-review", page, status, code, center, codes?.join(","), captainId],
    queryFn: () => moneyApi.reviewList({ page, status: status || undefined, code: code || codes?.join(",") || undefined, center_id: center || undefined, captain_id: captainId }),
    placeholderData: keepPreviousData,
  });

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["money-review"] });
    void qc.invalidateQueries({ queryKey: ["payroll-money-health"] });
    setPicked(new Set());
  };

  const approve = useMutation({
    mutationFn: (items: { booking_id: string; code: string }[]) => moneyApi.reviewFixSelected(items),
    onSuccess: ({ data }) => {
      const fixed = data.fixed.length;
      const left = data.needs_decision.length + data.refused.length;
      toast.push({
        tone: fixed ? "success" : "warning",
        title: fixed ? `${fixed} Fix${fixed === 1 ? "" : "es"} Approved` : "Nothing Was Changed",
        message: [data.already_correct.length ? `${data.already_correct.length} Already Correct` : "", left ? `${left} Need Your Decision` : ""].filter(Boolean).join(" · ") || undefined,
      });
      setDialog(null);
      refresh();
    },
    onError: (e) => toast.push({ tone: "error", title: "Couldn't Approve", message: getErrorMessage(e) }),
  });

  const decide = useMutation({
    mutationFn: async (d: ReasonDialog) => {
      if (d.kind === "leave") return moneyApi.leave(d.bookingId, d.code, reason.trim());
      if (d.kind === "payroll_add") return moneyApi.payrollAddEntry(d.bookingId, d.captainId, reason.trim());
      return moneyApi.payrollLeave(d.bookingId, d.captainId, reason.trim() || undefined);
    },
    onSuccess: () => {
      toast.push({ tone: "success", title: "Saved", message: "The Decision Is Recorded With Your Name." });
      setDialog(null);
      setReason("");
      refresh();
    },
    onError: (e) => toast.push({ tone: "error", title: "Couldn't Save", message: getErrorMessage(e) }),
  });

  async function runScan() {
    pausedRef.current = false;
    setScan({ running: true, scanned: 0, flagged: 0, note: "" });
    let cursor: string | null = null;
    let scanned = 0;
    let flagged = 0;
    try {
      for (;;) {
        const res = await moneyApi.reviewScan({ days, center_id: center || undefined, cursor, limit: 200 });
        scanned += res.scanned;
        flagged += res.flagged;
        cursor = res.next_cursor;
        setScan({ running: true, scanned, flagged, note: "" });
        if (res.done) break;
        if (pausedRef.current) {
          setScan({ running: false, scanned, flagged, note: "Paused — Run Again To Review The Rest." });
          void list.refetch();
          return;
        }
        await new Promise((r) => setTimeout(r, 100));
      }
      setScan({ running: false, scanned, flagged, note: flagged ? `${flagged} Booking${flagged === 1 ? "" : "s"} Need A Look.` : "Everything Reviewed Adds Up." });
      setPage(1);
      void list.refetch();
    } catch (e) {
      setScan({ running: false, scanned, flagged, note: getErrorMessage(e) });
    }
  }

  const autoRan = useRef(false);
  useEffect(() => {
    if (autoScan && !autoRan.current) {
      autoRan.current = true;
      void runScan();
    }
  }, [autoScan]); // eslint-disable-line react-hooks/exhaustive-deps

  const data = list.data;
  const rows = data?.rows ?? [];
  const fixable = rows.flatMap((r) => r.findings.filter((f) => f.status === "can_fix").map((f) => keyOf(r.booking_id, f.code)));
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  const toggle = (k: string) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(k)) next.delete(k);
      else next.add(k);
      return next;
    });
  const items = [...picked].map((k) => ({ booking_id: k.split("|")[0], code: k.split("|")[1] }));

  return (
    <div className="space-y-4" data-testid="money-review">
      {!compact && <MoneyBackfillPanel />}

      {compact && (scan.running || scan.scanned > 0) && (
        <p className="text-xs text-[var(--color-text-secondary)]" data-testid="money-review-scan">
          {scan.running ? "Checking The Last 90 Days…" : `Checked ${scan.scanned.toLocaleString("en-IN")} Bookings Just Now`}
        </p>
      )}

      {!compact && <div className="space-y-2 rounded-xl border border-gray-100 p-3">
        <p className="text-sm font-semibold text-black">Review Older Bookings</p>
        <p className="text-xs text-[var(--color-text-secondary)]">Finds the bookings whose money does not add up. It only marks them — nothing is changed until you approve a fix below.</p>
        <div className="flex flex-wrap items-end gap-2">
          <Select label="Window" value={days === null ? "all" : String(days)} onChange={(e) => setDays(e.target.value === "all" ? null : Number(e.target.value))}>
            {WINDOWS.map((w) => (
              <option key={w.label} value={w.days === null ? "all" : String(w.days)}>
                {w.label}
              </option>
            ))}
          </Select>
          <Button size="sm" isLoading={scan.running} onClick={() => void runScan()}>
            Review Bookings
          </Button>
          {scan.running && (
            <Button size="sm" variant="outline" onClick={() => (pausedRef.current = true)}>
              Pause
            </Button>
          )}
        </div>
        {(scan.running || scan.scanned > 0) && (
          <p className="text-xs text-[var(--color-text-secondary)]" data-testid="money-review-scan">
            {scan.scanned.toLocaleString("en-IN")} Reviewed · {scan.flagged.toLocaleString("en-IN")} Flagged {scan.note && `· ${scan.note}`}
          </p>
        )}
      </div>}

      <p className="text-xs text-[var(--color-text-secondary)]" data-testid="money-review-as-of">
        As Of Last Scan{data?.as_of ? ` · ${formatDateTime(data.as_of)}` : " · Not Scanned Yet"}. A new problem shows up after the next scan.
      </p>
      <div className={compact ? "grid gap-2 sm:grid-cols-[1fr_1fr_1fr_auto] sm:items-end" : "flex flex-wrap items-end gap-2"}>
        <Select label="Center" value={center} onChange={(e) => { setCenter(e.target.value); setPage(1); }}>
          <option value="">All Centers</option>
          {(centers.data ?? []).map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </Select>
        <Select label="Status" value={status} onChange={(e) => { setStatus(e.target.value as "" | "fix" | "decide"); setPage(1); }}>
          <option value="">All</option>
          <option value="fix">Can Be Fixed</option>
          <option value="decide">Needs Your Decision</option>
        </Select>
        <Select label="Check" value={code} onChange={(e) => { setCode(e.target.value); setPage(1); }}>
          <option value="">{codes?.length ? "These Checks" : "All Checks"}</option>
          {REVIEW_CODES.filter((c) => !codes?.length || codes.includes(c.code)).map((c) => (
            <option key={c.code} value={c.code}>
              {c.label}
            </option>
          ))}
        </Select>
        <div className="ml-auto flex items-center gap-2">
          {fixable.length > 0 && (
            <button type="button" className="text-xs font-semibold text-black underline underline-offset-2" onClick={() => setPicked(new Set(picked.size === fixable.length ? [] : fixable))}>
              {picked.size === fixable.length ? "Clear Selection" : `Select All Fixable (${fixable.length})`}
            </button>
          )}
          <Button size="sm" disabled={!picked.size} onClick={() => setDialog({ kind: "confirm" })}>
            Fix Selected {picked.size ? `(${picked.size})` : ""}
          </Button>
        </div>
      </div>

      {data && (
        <p className="text-sm text-[var(--color-text-secondary)]" data-testid="money-review-counts">
          {data.counts.fix} Can Be Fixed · {data.counts.decide} Need Your Decision · {data.total} In This View
        </p>
      )}

      {list.isLoading && <p className="text-sm text-[var(--color-text-secondary)]">Loading…</p>}
      {list.isError && !data && <ErrorState message="Couldn't Load The Review List." busy={list.isFetching} onRetry={() => void list.refetch()} />}
      {data && rows.length === 0 && <EmptyState title="Nothing To Review" description="Run Review Bookings, or every marked booking is already correct." />}

      {rows.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-gray-100">
          <table className="w-full min-w-[860px] text-sm">
            <thead className="text-left text-xs text-[var(--color-text-secondary)]">
              <tr>
                <th className="w-8 px-2 py-2" />
                <th className="px-2 py-2 font-semibold">Booking</th>
                <th className="px-2 py-2 font-semibold">Customer</th>
                <th className="px-2 py-2 font-semibold">Car And Service</th>
                <th className="px-2 py-2 font-semibold">What Is Wrong</th>
                <th className="px-2 py-2 font-semibold">Suggested Fix</th>
                <th className="px-2 py-2 font-semibold">Now → Suggested</th>
                <th className="px-2 py-2 font-semibold">Action</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <ReviewRows key={r.booking_id} row={r} picked={picked} onToggle={toggle} busy={approve.isPending} onApprove={(c) => approve.mutate([{ booking_id: r.booking_id, code: c }])} onDialog={(d) => { setReason(""); setDialog(d); }} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      {data && pages > 1 && (
        <div className="flex items-center justify-between text-sm">
          <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            Previous
          </Button>
          <span className="text-[var(--color-text-secondary)]">
            Page {page} Of {pages}
          </span>
          <Button size="sm" variant="outline" disabled={page >= pages} onClick={() => setPage(page + 1)}>
            Next
          </Button>
        </div>
      )}

      <Modal open={dialog?.kind === "confirm"} onClose={() => setDialog(null)} title="Approve Selected Fixes" maxWidth="max-w-md">
        <p className="text-sm">
          Approve {picked.size} Fix{picked.size === 1 ? "" : "es"}? Each One Is Re-Checked Before It Is Written. Wallets, Totals And Paid Payroll Are Never Touched.
        </p>
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="outline" onClick={() => setDialog(null)}>
            Cancel
          </Button>
          <Button isLoading={approve.isPending} onClick={() => approve.mutate(items)}>
            Approve Fixes
          </Button>
        </div>
      </Modal>

      <Modal
        open={!!dialog && dialog.kind !== "confirm" && dialog.kind !== "pay"}
        onClose={() => setDialog(null)}
        title={dialog?.kind === "payroll_add" ? "Add Correction Entry" : dialog?.kind === "payroll_leave" ? "Leave Payroll As It Is" : "Leave As It Is"}
        maxWidth="max-w-md"
      >
        {dialog && dialog.kind !== "confirm" && dialog.kind !== "pay" && (
          <div className="space-y-3">
            {dialog.kind === "payroll_add" && (
              <p className="text-sm">
                Adds ONE new entry dated today for {dialog.captainName || "The Captain"} ({rupees(dialog.difference)}). Nothing already paid is changed.
              </p>
            )}
            {dialog.kind === "payroll_leave" && <p className="text-sm">The Business Absorbs The Difference. No Payroll Number Changes. It Comes Back If The Numbers Move.</p>}
            {dialog.kind === "leave" && <p className="text-sm">{dialog.label} Stays As It Is. No Number Changes. It Comes Back If The Numbers Move.</p>}
            <Input label={dialog.kind === "payroll_leave" ? "Reason (Optional)" : "Reason"} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} />
            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => setDialog(null)}>
                Cancel
              </Button>
              <Button isLoading={decide.isPending} disabled={dialog.kind !== "payroll_leave" && reason.trim().length < 3} onClick={() => decide.mutate(dialog)}>
                {dialog.kind === "payroll_add" ? "Add Entry" : "Confirm"}
              </Button>
            </div>
          </div>
        )}
      </Modal>
      <RecordPaymentDialog
        open={dialog?.kind === "pay"}
        bookingId={dialog?.kind === "pay" ? dialog.bookingId : ""}
        bookingNumber={dialog?.kind === "pay" ? dialog.bookingNumber : undefined}
        due={dialog?.kind === "pay" ? dialog.due : 0}
        onClose={() => setDialog(null)}
        onDone={refresh}
      />
    </div>
  );
}

function ReviewRows({
  row, picked, onToggle, busy, onApprove, onDialog,
}: {
  row: ReviewRow;
  picked: Set<string>;
  onToggle: (key: string) => void;
  busy: boolean;
  onApprove: (code: string) => void;
  onDialog: (d: Exclude<Dialog, null | { kind: "confirm" }>) => void;
}) {
  const lines = row.findings.filter((f) => f.status !== "info");
  const span = Math.max(lines.length, 1);
  const date = row.scheduled_date ? new Date(row.scheduled_date).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "—";
  return (
    <>
      {lines.map((f, i) => (
        <Fragment key={f.code}>
          <tr className="border-t border-gray-100 align-top">
            <td className="px-2 py-2">
              {f.status === "can_fix" && <input type="checkbox" aria-label={`Select ${row.booking_number} ${f.name}`} checked={picked.has(keyOf(row.booking_id, f.code))} onChange={() => onToggle(keyOf(row.booking_id, f.code))} />}
            </td>
            {i === 0 && (
              <>
                <td className="px-2 py-2" rowSpan={span}>
                  <p className="font-mono-num font-semibold">{row.booking_number || row.booking_id.slice(-6)}</p>
                  <p className="text-xs text-[var(--color-text-secondary)]">{date}</p>
                  <p className="text-xs text-[var(--color-text-secondary)]">{row.center_name || "—"}</p>
                </td>
                <td className="px-2 py-2" rowSpan={span}>
                  <p>{row.customer_name || "—"}</p>
                  <p className="text-xs text-[var(--color-text-secondary)]">
                    Bill {rupees(row.total)} · Paid {rupees(row.received)}
                  </p>
                </td>
                <td className="px-2 py-2" rowSpan={span}>
                  <p>{row.car_type || "—"}</p>
                  <p className="text-xs text-[var(--color-text-secondary)]">{row.service || "—"}</p>
                </td>
              </>
            )}
            <td className="px-2 py-2">
              <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${f.status === "can_fix" ? "bg-amber-100 text-amber-900" : "bg-red-50 text-[var(--color-error)]"}`}>
                {f.status === "can_fix" ? <Wrench className="h-3 w-3" aria-hidden /> : <AlertTriangle className="h-3 w-3" aria-hidden />}
                {f.name}
              </span>
              <p className="mt-0.5 text-[11px] text-[var(--color-text-secondary)]">{f.status === "can_fix" ? "Can Be Fixed" : "Needs Your Decision"}</p>
            </td>
            <td className="max-w-[280px] px-2 py-2" data-testid="money-review-suggestion">
              {f.suggestion}
            </td>
            <td className="font-mono-num whitespace-nowrap px-2 py-2">
              {f.code === "PAYROLL" ? (
                <>
                  {rupees(f.current)} → {rupees(f.suggested)}
                </>
              ) : (
                <>
                  {rupees(f.current)} → <span className="font-semibold">{rupees(f.suggested)}</span>
                </>
              )}
            </td>
            <td className="px-2 py-2">
              <LineActions row={row} line={f} busy={busy} onApprove={onApprove} onDialog={onDialog} />
            </td>
          </tr>
        </Fragment>
      ))}
    </>
  );
}

function LineActions({
  row, line, busy, onApprove, onDialog,
}: {
  row: ReviewRow;
  line: ReviewLine;
  busy: boolean;
  onApprove: (code: string) => void;
  onDialog: (d: Exclude<Dialog, null | { kind: "confirm" }>) => void;
}) {
  return (
    <div className="flex flex-col items-start gap-1">
      {line.actions.map((a) => {
        if (a.type === "fix") {
          return (
            <Button key="fix" size="sm" disabled={busy} onClick={() => onApprove(line.code)}>
              {a.label || "Approve Fix"}
            </Button>
          );
        }
        if (a.type === "pay") {
          return (
            <Button key="pay" size="sm" onClick={() => onDialog({ kind: "pay", bookingId: row.booking_id, bookingNumber: row.booking_number || "", due: Number(line.current) || 0 })}>
              {a.label || "Record Payment"}
            </Button>
          );
        }
        if (a.type === "leave") {
          return (
            <Button key="leave" size="sm" variant="outline" onClick={() => onDialog({ kind: "leave", bookingId: row.booking_id, code: line.code, label: line.name })}>
              Leave As It Is
            </Button>
          );
        }
        if (a.type === "payroll_add" || a.type === "payroll_leave") {
          return (line.items ?? []).map((it) => (
            <Button
              key={`${a.type}-${it.captain_id}`}
              size="sm"
              variant={a.type === "payroll_add" ? "primary" : "outline"}
              onClick={() => onDialog({ kind: a.type as "payroll_add" | "payroll_leave", bookingId: row.booking_id, captainId: it.captain_id, captainName: it.captain_name || "", difference: it.difference })}
            >
              {a.label}
              {(line.items?.length ?? 0) > 1 && it.captain_name ? ` — ${it.captain_name}` : ""}
            </Button>
          ));
        }
        return (
          <a key="open" href={`/admin/bookings?highlight=${row.booking_id}`} target="_blank" rel="noopener noreferrer" className="text-[11px] font-semibold text-black underline underline-offset-2">
            Open Booking
          </a>
        );
      })}
    </div>
  );
}
