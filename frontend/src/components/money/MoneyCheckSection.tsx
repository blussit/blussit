import { useState } from "react";
import { useMutation, useQueries, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { CHECK_NAMES, moneyApi, type MoneyCheckResult, type MoneyFinding } from "../../api/moneyCheck";
import type { StaffBooking } from "../../api/staffBookings";
import { getErrorMessage } from "../../lib/api-client";
import { refreshBookings } from "../../lib/bookingActions";
import { useToast } from "../../context/ToastContext";
import { Button, Input, Modal } from "../ui";
import { MoneyChip } from "./MoneyChip";
import { RecordPaymentDialog } from "./RecordPaymentDialog";

const rupees = (n: number) => `₹${(Number(n) || 0).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;

function show(v: MoneyFinding["booking_says"]): string {
  if (v == null) return "—";
  if (typeof v === "number") return rupees(v);
  if (typeof v === "object") return Object.entries(v).map(([k, x]) => `${k.replace(/_/g, " ")} ${typeof x === "number" ? rupees(x) : String(x)}`).join(" · ");
  return String(v);
}

type Pending =
  | { kind: "fix"; car: MoneyCheckResult; finding: MoneyFinding }
  | { kind: "leave"; car: MoneyCheckResult; finding: MoneyFinding }
  | { kind: "payroll-add"; car: MoneyCheckResult }
  | { kind: "payroll-leave"; car: MoneyCheckResult }
  | null;

/**
 * Staff, inside the booking drawer: what the booking says against what the other tables say, for every money check, with a
 * Fix button where the booking's OWN received amount settles it (admin only) and 'Leave As It Is' where a person must decide.
 * A booking whose payroll was already paid never gets rewritten: it shows "Needs Your Decision" with the posted / correct /
 * difference amounts and two buttons — Add Correction Entry (one new correction row dated today) or Leave Payroll As It Is.
 */
export function MoneyCheckSection({ cars, isAdmin }: { cars: StaffBooking[]; isAdmin: boolean }) {
  const queryClient = useQueryClient();
  const { push } = useToast();
  const [forced, setForced] = useState(false);
  const [pending, setPending] = useState<Pending>(null);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [payFor, setPayFor] = useState<{ id: string; number: string; due: number } | null>(null);
  // A flagged car is checked at once; a clean one only when the admin asks (the full check reads the other tables).
  const wanted = cars.filter((c) => forced || (c.money_chip && c.money_chip !== "clean"));
  const results = useQueries({
    queries: wanted.map((c) => ({ queryKey: ["money-check", c.id], queryFn: () => moneyApi.check(c.id), staleTime: 15_000 })),
  });
  const loaded = results.map((r) => r.data).filter((d): d is MoneyCheckResult => !!d);
  const worst = cars.map((c) => c.money_chip);

  const done = (title: string, message: string) => {
    void queryClient.invalidateQueries({ queryKey: ["money-check"] });
    void refreshBookings(queryClient);
    push({ tone: "success", title, message });
    setPending(null);
    setReason("");
    setError("");
  };
  const run = useMutation({
    mutationFn: async (p: NonNullable<Pending>) => {
      const id = p.car.booking_id;
      if (p.kind === "fix") return moneyApi.fix(id, p.finding.code).then((r) => ({ title: r.status === "fixed" ? "Money Corrected" : "Nothing Changed", message: r.message }));
      if (p.kind === "leave") return moneyApi.leave(id, p.finding.code, reason.trim()).then((r) => ({ title: "Left As It Is", message: r.message }));
      const captain = p.car.payroll?.items.find((i) => i.difference_paise !== 0)?.captain_id || p.car.payroll?.captain_id || "";
      if (p.kind === "payroll-add") return moneyApi.payrollAddEntry(id, captain, reason.trim()).then((r) => ({ title: "Correction Entry Added", message: r.message || "One new entry dated today." }));
      return moneyApi.payrollLeave(id, captain, reason.trim()).then((r) => ({ title: "Payroll Left As It Is", message: r.message || "Nothing in payroll changed." }));
    },
    onSuccess: (r) => done(r.title, r.message || ""),
    onError: (e) => setError(getErrorMessage(e)),
  });

  const needsReason = pending && pending.kind !== "fix";
  const reasonOk = !needsReason || reason.trim().length >= 3;

  return (
    <section aria-label="Money Check" data-testid="drawer-money-check">
      <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-[var(--color-text-secondary)]">
        <ShieldCheck className="h-3.5 w-3.5" /> Money Check
        <MoneyChip chip={worst.includes("decide") ? "decide" : worst.includes("fix") ? "fix" : worst.includes("check") ? "check" : null} />
      </p>
      <div className="space-y-3 rounded-xl border border-gray-100 p-3">
        {!wanted.length && (
          <p className="text-sm text-[var(--color-text-secondary)]">
            Nothing Looks Off.{" "}
            <button type="button" className="font-semibold text-black underline underline-offset-2" onClick={() => setForced(true)}>
              Run Full Check
            </button>
          </p>
        )}
        {results.some((r) => r.isLoading) && <p className="text-sm text-[var(--color-text-secondary)]">Checking…</p>}
        {results.some((r) => r.isError) && <p role="alert" className="text-sm text-[var(--color-error)]">Couldn't Run The Check.</p>}
        {loaded.map((car) => (
          <div key={car.booking_id} className="space-y-2">
            {cars.length > 1 && <p className="text-xs font-semibold text-[var(--color-text-secondary)]">{car.booking_number}</p>}
            {car.clean && <p className="text-sm text-[var(--color-text-secondary)]">All Money Checks Pass. Received {rupees(car.received)} Of {rupees(car.total)}.</p>}
            {car.findings.map((f, i) => (
              <div key={`${f.code}-${i}`} className="rounded-lg border border-gray-100 px-3 py-2 text-sm" data-testid={`money-finding-${f.code}`}>
                <p className="font-semibold text-[var(--color-text-primary)]">
                  {CHECK_NAMES[f.code] || f.code} <span className="font-normal text-[var(--color-text-secondary)]">· {f.code}{f.acked ? " · Left As It Is" : ""}</span>
                </p>
                <p className="text-xs text-[var(--color-text-secondary)]">{f.message}</p>
                <p className="mt-1 text-xs">
                  Booking Shows <span className="font-mono-num font-semibold">{show(f.booking_says)}</span> → {f.other_label}{" "}
                  <span className="font-mono-num font-semibold">{show(f.other_says)}</span>
                </p>
                {f.code === "D12" && (
                  <div className="mt-1.5">
                    <button type="button" className="text-xs font-semibold text-black underline underline-offset-2" data-testid="money-record-payment" onClick={() => setPayFor({ id: car.booking_id, number: car.booking_number || "", due: Number(f.booking_says) || 0 })}>
                      Record Payment
                    </button>
                  </div>
                )}
                {isAdmin && (f.fix || f.can_leave) && (
                  <div className="mt-1.5 flex flex-wrap gap-3">
                    {f.fix && (
                      <button type="button" className="text-xs font-semibold text-black underline underline-offset-2" onClick={() => { setError(""); setPending({ kind: "fix", car, finding: f }); }}>
                        {f.fix.label}
                      </button>
                    )}
                    {f.can_leave && (
                      <button type="button" className="text-xs font-semibold text-[var(--color-text-secondary)] underline underline-offset-2" onClick={() => { setError(""); setReason(""); setPending({ kind: "leave", car, finding: f }); }}>
                        Leave As It Is
                      </button>
                    )}
                  </div>
                )}
              </div>
            ))}
            {car.payroll && (
              <div className={`rounded-lg border px-3 py-2 text-sm ${car.payroll.needs_decision ? "border-amber-300 bg-amber-50" : "border-gray-100"}`} data-testid="money-payroll-difference">
                <p className="font-semibold text-[var(--color-text-primary)]">{car.payroll.title}</p>
                {car.payroll.captain_name && <p className="text-xs text-[var(--color-text-secondary)]">Captain: {car.payroll.captain_name}</p>}
                <p className="mt-1 text-xs">
                  Posted <span className="font-mono-num font-semibold">{car.payroll.posted_text}</span> · Correct <span className="font-mono-num font-semibold">{car.payroll.correct_text}</span> · Difference{" "}
                  <span className="font-mono-num font-semibold">{car.payroll.difference_text}</span>
                </p>
                {isAdmin && car.payroll.needs_decision && (
                  <div className="mt-1.5 flex flex-wrap gap-3">
                    <button type="button" className="text-xs font-semibold text-black underline underline-offset-2" onClick={() => { setError(""); setReason(""); setPending({ kind: "payroll-add", car }); }}>
                      Add Correction Entry
                    </button>
                    <button type="button" className="text-xs font-semibold text-[var(--color-text-secondary)] underline underline-offset-2" onClick={() => { setError(""); setReason(""); setPending({ kind: "payroll-leave", car }); }}>
                      Leave Payroll As It Is
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>
        ))}
      </div>

      <RecordPaymentDialog open={!!payFor} bookingId={payFor?.id || ""} bookingNumber={payFor?.number} due={payFor?.due || 0} onClose={() => setPayFor(null)} />
      <Modal open={!!pending} onClose={() => setPending(null)} title={pending?.kind === "fix" ? "Fix This Money Check" : pending?.kind === "payroll-add" ? "Add A Correction Entry" : "Leave As It Is"} maxWidth="max-w-sm">
        {pending && (
          <div className="space-y-4">
            <p className="text-sm text-[var(--color-text-secondary)]">
              {pending.kind === "fix" && `${pending.finding.message}. This corrects the booking's money to ${show(pending.finding.other_says)}. No customer wallet, bill or discount changes.`}
              {pending.kind === "leave" && "Remember that you looked at this difference and decided to keep it. No number changes; it comes back if the numbers move."}
              {pending.kind === "payroll-add" && `Payroll was already paid. One new entry of ${pending.car.payroll?.difference_text} dated today is added; nothing already paid is rewritten.`}
              {pending.kind === "payroll-leave" && "Payroll stays exactly as it is. No number changes; it comes back if the booking's money moves again."}
            </p>
            {needsReason && <Input label="Why?" value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} placeholder="A short note for the books" />}
            {error && <p role="alert" className="text-sm text-[var(--color-error)]">{error}</p>}
            <div className="flex gap-2">
              <Button type="button" variant="outline" className="flex-1" onClick={() => setPending(null)}>
                Back
              </Button>
              <Button type="button" className="flex-1" isLoading={run.isPending} disabled={!reasonOk} onClick={() => run.mutate(pending)}>
                {pending.kind === "fix" ? "Yes, Fix It" : pending.kind === "payroll-add" ? "Add Entry" : "Leave It"}
              </Button>
            </div>
          </div>
        )}
      </Modal>
    </section>
  );
}
