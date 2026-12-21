import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { HeartPulse, ShieldCheck } from "lucide-react";
import { Button, ErrorState, Modal, SegmentedTabs } from "../ui";
import { CHECK_NAMES, moneyApi, type MoneyHealth as Health } from "../../api/moneyCheck";
import { getErrorMessage } from "../../lib/api-client";
import { useAuth } from "../../context/AuthContext";
import { MoneyChip } from "./MoneyChip";
import { MoneyReviewPanel } from "./MoneyReview";

const DAYS = [7, 30, 90];
const rupees = (n: number) => `₹${(Number(n) || 0).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;

/**
 * Admin / Finance supervisor: Money Health — how many bookings of the last N days are clean, need a check, a fix or a
 * decision (per service center), plus the read-only wallet and coupon-counter checks. Reads only; the server caches it for
 * 60 seconds. Sits next to Check Cash Mismatches.
 */
export function MoneyHealthButton({ label = "Money Health", initialTab = "health" }: { label?: string; initialTab?: "health" | "review" } = {}) {
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<"health" | "review">(initialTab);
  const { user } = useAuth();
  const isAdmin = user?.role === "admin"; // Needs Review (backfill + approve-each-fix) is admin only
  return (
    <>
      <button type="button" className="mt-2 inline-flex items-center gap-1.5 text-xs font-semibold text-black underline underline-offset-2" onClick={() => setOpen(true)}>
        <HeartPulse className="h-3.5 w-3.5" /> {label}
      </button>
      <Modal open={open} onClose={() => setOpen(false)} title="Money Health" maxWidth={tab === "review" && isAdmin ? "max-w-6xl" : "max-w-2xl"}>
        {open && (
          <div className="space-y-4">
            {isAdmin && (
              <SegmentedTabs
                label="Money Health Sections"
                tabs={[{ key: "health", label: "Health" }, { key: "review", label: "Needs Review" }] as const}
                value={tab}
                onChange={setTab}
              />
            )}
            {tab === "review" && isAdmin ? <MoneyReviewPanel /> : <HealthPanel />}
          </div>
        )}
      </Modal>
    </>
  );
}

/** Admin only: the money history (event log) switch. Off by default; turning it on writes nothing by itself — the next money change does. */
function LedgerSwitch() {
  const qc = useQueryClient();
  const status = useQuery({ queryKey: ["money-ledger-switch"], queryFn: moneyApi.ledger, retry: false, staleTime: 30_000 });
  const toggle = useMutation({
    mutationFn: (on: boolean) => moneyApi.setLedger(on),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["money-ledger-switch"] }),
  });
  if (status.isError || !status.data) return null; // not an admin (or still loading): nothing to show
  const on = status.data.enabled;
  return (
    <div className="flex items-center justify-between gap-3 rounded-xl border border-gray-100 p-3" data-testid="money-ledger-switch">
      <div>
        <p className="text-sm font-semibold text-black">Money History: {on ? "On" : "Off"}</p>
        <p className="text-xs text-[var(--color-text-secondary)]">Writes a dated line for every money change, next to today's numbers. Changes no number.</p>
        {toggle.isError && <p className="text-xs text-red-600">{getErrorMessage(toggle.error)}</p>}
      </div>
      <Button size="sm" variant={on ? "outline" : "primary"} isLoading={toggle.isPending} onClick={() => toggle.mutate(!on)}>
        {on ? "Turn Off" : "Turn On"}
      </Button>
    </div>
  );
}

function HealthPanel() {
  const [days, setDays] = useState(30);
  const query = useQuery({ queryKey: ["payroll-money-health", days], queryFn: () => moneyApi.health({ days }), staleTime: 30_000 });
  if (query.isLoading) return <p className="text-sm text-[var(--color-text-secondary)]">Checking The Last {days} Days…</p>;
  if (query.isError || !query.data) return <ErrorState message="Couldn't Read Money Health." busy={query.isFetching} onRetry={() => void query.refetch()} />;
  const d = query.data;
  const problems = d.by_center.reduce((n, c) => n + c.fix + c.decide + c.check, 0);
  return (
    <div className="space-y-4" data-testid="money-health">
      <LedgerSwitch />
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm text-[var(--color-text-secondary)]">
          {d.checked.toLocaleString("en-IN")} Bookings Checked · {problems === 0 ? "All Clean" : `${problems} To Look At`}
          {d.truncated ? " · Showing The Latest 20,000 Bookings" : ""}
        </p>
        <div className="flex gap-1" role="group" aria-label="Window">
          {DAYS.map((n) => (
            <button
              key={n}
              type="button"
              onClick={() => setDays(n)}
              aria-pressed={days === n}
              className={`rounded-full px-2.5 py-1 text-xs font-semibold ${days === n ? "bg-black text-white" : "bg-gray-100 text-gray-700"}`}
            >
              {n} Days
            </button>
          ))}
        </div>
      </div>

      <div className="overflow-x-auto rounded-xl border border-gray-100">
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-[var(--color-text-secondary)]">
            <tr>
              <th className="px-3 py-2 font-semibold">Service Center</th>
              <th className="px-3 py-2 text-right font-semibold">Clean</th>
              <th className="px-3 py-2 text-right font-semibold">Check</th>
              <th className="px-3 py-2 text-right font-semibold">Fix</th>
              <th className="px-3 py-2 text-right font-semibold">Decide</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-100">
            {d.by_center.map((c) => (
              <tr key={c.service_center_id || "none"}>
                <td className="px-3 py-2 font-medium">{c.center_name || "No Center"}</td>
                <td className="font-mono-num px-3 py-2 text-right">{c.clean}</td>
                <td className="font-mono-num px-3 py-2 text-right">{c.check}</td>
                <td className="font-mono-num px-3 py-2 text-right font-semibold">{c.fix}</td>
                <td className="font-mono-num px-3 py-2 text-right font-semibold">{c.decide}</td>
              </tr>
            ))}
            {!d.by_center.length && (
              <tr>
                <td className="px-3 py-3 text-[var(--color-text-secondary)]" colSpan={5}>
                  No Bookings In This Window.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {Object.keys(d.by_code).length > 0 && (
        <p className="text-xs text-[var(--color-text-secondary)]">
          {Object.entries(d.by_code)
            .map(([code, n]) => `${CHECK_NAMES[code] || code} (${code}) ${n}`)
            .join(" · ")}
        </p>
      )}

      {d.samples.length > 0 && (
        <ul className="divide-y divide-gray-100 rounded-xl border border-gray-100">
          {d.samples.map((s) => (
            <li key={s.booking_id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
              <span className="font-mono-num font-semibold">{s.booking_number || s.booking_id}</span>
              <span className="flex items-center gap-2">
                <span className="text-xs text-[var(--color-text-secondary)]">{s.money_flags.join(", ")}</span>
                <MoneyChip chip={s.money_chip} codes={s.money_flags} />
              </span>
            </li>
          ))}
        </ul>
      )}

      {d.refund_due && (d.refund_due.count > 0 || d.refund_due.queue_count > 0) && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm" data-testid="money-health-refund-due">
          <p className="font-semibold text-amber-900">
            Refunds Due To Customers: {rupees(d.refund_due.amount)} On {d.refund_due.count} Booking{d.refund_due.count === 1 ? "" : "s"}
            {d.refund_due.queue_count > 0 ? ` · ${d.refund_due.queue_count} Payment${d.refund_due.queue_count === 1 ? "" : "s"} (${rupees(d.refund_due.queue_amount)}) In The Payments Queue` : ""}
          </p>
          <p className="mt-0.5 text-xs text-amber-900">Nothing is added to a wallet by itself. Open each booking to pick: Add To Customer Wallet, Refund Manually, or No Refund Needed.</p>
          {d.refund_due.items.length > 0 && (
            <ul className="mt-2 divide-y divide-amber-100">
              {d.refund_due.items.map((i) => (
                <li key={i.booking_id} className="flex items-center justify-between gap-3 py-1">
                  <span className="font-mono-num font-semibold">{i.booking_number || i.booking_id}</span>
                  <span className="text-xs text-amber-900">{i.reason || "Refund Due"}</span>
                  <span className="font-mono-num font-semibold">{rupees(i.amount)}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <div className="space-y-1 text-sm">
        <HealthLine label="Customer Wallets" h={d.customer_wallets} />
        <HealthLine label="Captain Wallets" h={d.captain_wallets} />
        <HealthLine label="Coupon Counters" h={d.coupons} />
      </div>
    </div>
  );
}

function HealthLine({ label, h }: { label: string; h: Health["customer_wallets"] }) {
  const n = h.problem_count ?? h.problems.length;
  return (
    <div>
      <p>
        <span className="font-semibold">{label}</span> · {h.checked} Checked · {n === 0 ? "All Match Their Records" : `${n} Don't Match`}
      </p>
      {h.problems.slice(0, 5).map((p, i) => (
        <p key={i} className="text-xs text-[var(--color-text-secondary)]">
          {p.message}
        </p>
      ))}
    </div>
  );
}

/** 'Check This Page' — the full check (with the other tables) for the visible rows, one batched read per table. */
export function MoneyPageCheckButton({ bookings }: { bookings: { id: string; number?: string }[] }) {
  const [open, setOpen] = useState(false);
  const ids = bookings.map((b) => b.id);
  const numberOf = new Map(bookings.map((b) => [b.id, b.number]));
  const check = useMutation({ mutationFn: () => moneyApi.checkPage(ids.slice(0, 50)) });
  const rows = Object.entries(check.data?.rows || {}).filter(([, r]) => r.chip !== "clean");
  return (
    <>
      <Button
        variant="outline"
        disabled={!ids.length}
        onClick={() => {
          setOpen(true);
          check.mutate();
        }}
      >
        <ShieldCheck className="h-4 w-4" /> Check This Page
      </Button>
      <Modal open={open} onClose={() => setOpen(false)} title="Check This Page" maxWidth="max-w-md">
        {check.isPending && <p className="text-sm text-[var(--color-text-secondary)]">Checking {Math.min(ids.length, 50)} Bookings…</p>}
        {check.isError && <p role="alert" className="text-sm text-[var(--color-error)]">{getErrorMessage(check.error)}</p>}
        {check.data && (
          <div className="space-y-2">
            <p className="text-sm text-[var(--color-text-secondary)]">
              {check.data.checked} Checked · {rows.length === 0 ? "All Clean" : `${rows.length} To Look At`}
            </p>
            <ul className="divide-y divide-gray-100 rounded-xl border border-gray-100">
              {rows.map(([id, r]) => (
                <li key={id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
                  <span className="font-mono-num text-xs font-semibold">{numberOf.get(id) || id.slice(-6)}</span>
                  <span className="flex items-center gap-2">
                    <span className="text-xs text-[var(--color-text-secondary)]">{r.codes.join(", ")}</span>
                    <MoneyChip chip={r.chip as "check" | "fix" | "decide"} />
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </Modal>
    </>
  );
}
