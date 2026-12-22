import { useState } from "react";
import type { StaffPaymentFields } from "../../api/booking";
import { Input } from "../ui";

/**
 * "How Was It Paid?" — the ONE payment question every staff screen asks (Mark As Done, Complete For Captain, the admin edit to
 * Completed, Log A Done Job). A booking is never completed silently: the person closing it says what was received (after any
 * discount), so a completed booking never shows Payment Due without a reason. The amount is never typed in the common case —
 * it is the bill after the discount.
 *
 *   Cash / Online           : the whole amount still due was received by you
 *   Not Paid Yet            : nothing received — a reason is required and the booking WILL show Payment Due
 *   Captain Will Collect It : (Complete For Captain only) he takes it from his app afterwards
 *   More Options → Part Paid: only the amount typed was received (method + amount) — rare, hidden until asked for
 *
 * The SERVER re-checks every amount against the discounted due; this component only guides and shows the live sums.
 */
export type PayOutcome = "paid_cash" | "paid_online" | "part_paid" | "not_paid" | "captain";

export interface PaymentChoice {
  outcome: PayOutcome | null;
  amount: string;
  method: "cash" | "online";
  reason: string;
  confirmUnpaid: boolean;
}

export const emptyPaymentChoice = (): PaymentChoice => ({ outcome: null, amount: "", method: "cash", reason: "", confirmUnpaid: false });

const CAPTAIN_REASON = "Captain Will Collect It";
const whole = (text: string) => (/^\d+$/.test(text) ? Number(text) : 0);

/** Why the form can't be sent yet ("" = fine). Nothing due = nothing to ask. */
export function paymentChoiceProblem(c: PaymentChoice, due: number): string {
  if (due <= 0.004) return "";
  if (!c.outcome) return "Choose How It Was Paid.";
  if (c.outcome === "part_paid") {
    const n = whole(c.amount);
    if (n < 1) return "Enter The Amount Received.";
    if (n > Math.floor(due + 0.004)) return `The Amount Can't Be More Than The ₹${Math.round(due)} Due.`;
  }
  if (c.outcome === "not_paid") {
    if (c.reason.trim().length < 3) return "Say Why It Is Not Paid Yet.";
    if (!c.confirmUnpaid) return "Confirm That This Booking Will Show Payment Due.";
  }
  return "";
}

export function paymentChoicePayload(c: PaymentChoice, due: number): StaffPaymentFields {
  if (due <= 0.004 || !c.outcome) return {};
  if (c.outcome === "captain") return { payment_outcome: "not_paid", unpaid_reason: CAPTAIN_REASON };
  if (c.outcome === "part_paid") return { payment_outcome: "part_paid", amount_received: whole(c.amount), payment_method: c.method };
  if (c.outcome === "not_paid") return { payment_outcome: "not_paid", unpaid_reason: c.reason.trim() };
  return { payment_outcome: c.outcome };
}

const OPTIONS: { value: PayOutcome; label: string; hint: string }[] = [
  { value: "paid_cash", label: "Cash", hint: "You took the whole amount in cash." },
  { value: "paid_online", label: "Online", hint: "The customer paid you the whole amount online." },
  { value: "not_paid", label: "Not Paid Yet", hint: "Nothing received — say why." },
];
const PART_OPTION: { value: PayOutcome; label: string; hint: string } = { value: "part_paid", label: "Part Paid", hint: "Only part of it was received." };

const rupees = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

export function PaymentOutcomeField({
  due,
  value,
  onChange,
  allowCaptain = false,
  allowPart = true,
  notPaidBlocked,
  disabled,
  testId = "payment-outcome",
}: {
  /** What the customer still owes AFTER any discount, in rupees. */
  due: number;
  value: PaymentChoice;
  onChange: (next: PaymentChoice) => void;
  /** Complete For Captain: also offer "Captain Will Collect It". */
  allowCaptain?: boolean;
  /** Part Paid lives under "More Options". Log A Done Job has no part payment: turn it off there. */
  allowPart?: boolean;
  /** When set, "Not Paid Yet" is unavailable and this says why (e.g. a tip means money was received). */
  notPaidBlocked?: string;
  disabled?: boolean;
  testId?: string;
}) {
  const [more, setMore] = useState(false);
  if (due <= 0.004) return null;
  const base = allowCaptain ? [...OPTIONS, { value: "captain" as PayOutcome, label: CAPTAIN_REASON, hint: "He takes it from his app (cash or QR) after the job is closed." }] : OPTIONS;
  const options = notPaidBlocked ? base.filter((o) => o.value !== "not_paid") : base;
  const showPart = allowPart && (more || value.outcome === "part_paid");
  const set = (patch: Partial<PaymentChoice>) => onChange({ ...value, ...patch });
  const paidNow =
    value.outcome === "paid_cash" || value.outcome === "paid_online" ? due : value.outcome === "part_paid" ? Math.min(due, whole(value.amount)) : 0;
  const left = Math.max(0, due - paidNow);
  const problem = value.outcome ? paymentChoiceProblem(value, due) : "";
  return (
    <div className="space-y-2" data-testid={testId}>
      <span className="block text-xs font-semibold uppercase tracking-wide text-[var(--color-text-secondary)]">How Was It Paid?</span>
      <div className="space-y-2" role="radiogroup" aria-label="How was it paid">
        {options.map((o) => (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={value.outcome === o.value}
            disabled={disabled}
            onClick={() => set({ outcome: o.value })}
            className={`min-h-11 w-full rounded-lg border px-3 py-2 text-left text-sm ${value.outcome === o.value ? "border-black bg-[var(--color-primary-light)]" : "border-gray-200"} disabled:opacity-50`}
            data-testid={`${testId}-${o.value}`}
          >
            <span className="block font-semibold text-[var(--color-text-primary)]">{o.label}</span>
            <span className="block text-xs text-[var(--color-text-secondary)]">{o.hint}</span>
          </button>
        ))}
        {showPart && (
          <button
            type="button"
            role="radio"
            aria-checked={value.outcome === "part_paid"}
            disabled={disabled}
            onClick={() => set({ outcome: "part_paid" })}
            className={`min-h-11 w-full rounded-lg border px-3 py-2 text-left text-sm ${value.outcome === "part_paid" ? "border-black bg-[var(--color-primary-light)]" : "border-gray-200"} disabled:opacity-50`}
            data-testid={`${testId}-part_paid`}
          >
            <span className="block font-semibold text-[var(--color-text-primary)]">{PART_OPTION.label}</span>
            <span className="block text-xs text-[var(--color-text-secondary)]">{PART_OPTION.hint}</span>
          </button>
        )}
      </div>
      {allowPart && !showPart && (
        <button type="button" disabled={disabled} onClick={() => setMore(true)} className="min-h-11 px-1 text-sm font-semibold text-[var(--color-text-secondary)] underline underline-offset-2" data-testid={`${testId}-more`}>
          More Options
        </button>
      )}
      {notPaidBlocked && <p className="text-xs text-[var(--color-text-secondary)]">{notPaidBlocked}</p>}
      {value.outcome === "part_paid" && (
        <div className="grid grid-cols-2 gap-2">
          <Input
            label="Amount Received (₹)"
            inputMode="numeric"
            autoComplete="off"
            value={value.amount}
            disabled={disabled}
            onChange={(e) => set({ amount: e.target.value.replace(/\D/g, "").slice(0, 6) })}
            placeholder="0"
            data-testid={`${testId}-amount`}
          />
          <div>
            <span className="mb-1 block text-sm font-medium text-[var(--color-text-primary)]">Received By</span>
            <div className="flex gap-2">
              {(["cash", "online"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  disabled={disabled}
                  aria-pressed={value.method === m}
                  onClick={() => set({ method: m })}
                  className={`min-h-11 flex-1 rounded-lg border text-sm font-medium ${value.method === m ? "border-black bg-[var(--color-primary-light)]" : "border-gray-200"}`}
                >
                  {m === "cash" ? "Cash" : "Online"}
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
      {value.outcome === "not_paid" && (
        <div className="space-y-2">
          <Input
            label="Why Is It Not Paid Yet?"
            maxLength={120}
            value={value.reason}
            disabled={disabled}
            onChange={(e) => set({ reason: e.target.value })}
            placeholder="Customer Will Pay Later"
            data-testid={`${testId}-reason`}
          />
          <label className="flex min-h-11 cursor-pointer items-center gap-2 rounded-lg bg-[#FFF8E6] px-3 text-sm font-medium text-[#7A4B00]">
            <input type="checkbox" className="h-4 w-4 accent-black" checked={value.confirmUnpaid} disabled={disabled} onChange={(e) => set({ confirmUnpaid: e.target.checked })} />
            This Booking Will Show Payment Due
          </label>
        </div>
      )}
      {value.outcome && (
        <p className="rounded-lg bg-[#F7F9FC] px-3 py-2 text-sm text-gray-700" data-testid={`${testId}-summary`}>
          Due After Discount <span className="font-mono-num font-semibold text-[#0E1A33]">{rupees(due)}</span> · Paid Now{" "}
          <span className="font-mono-num font-semibold text-[#0E1A33]">{rupees(paidNow)}</span> · Still Due{" "}
          <span className={`font-mono-num font-semibold ${left > 0 ? "text-[#B45309]" : "text-[#15803D]"}`}>{rupees(left)}</span>
        </p>
      )}
      {problem && value.outcome && (
        <p role="alert" className="text-xs font-medium text-[var(--color-error)]">
          {problem}
        </p>
      )}
    </div>
  );
}
