import { useQuery } from "@tanstack/react-query";
import { payrollApi } from "../../api/payroll";
import { rupeesText } from "../../lib/paise";
import { format } from "../../lib/date";

/**
 * "What Makes Up This Amount": the same dues number as above, explained — the bookings whose commission
 * is not settled yet, and the rest (advances, deductions, bonuses, salary). No second calculation.
 */
export function OwedBreakdownCard({ captainId }: { captainId: string }) {
  const query = useQuery({ queryKey: ["payroll-owed", captainId], queryFn: () => payrollApi.owed(captainId) });
  const o = query.data;
  if (!o || (o.bookings.length === 0 && o.other_paise === 0 && !o.marked_without_payment_paise)) return null;
  return (
    <details className="group rounded-2xl border border-gray-100 p-4" data-testid="owed-breakdown">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 text-sm font-semibold text-[var(--color-text-primary)]">
        <span>What Makes Up This Amount</span>
        <span className="text-xs font-medium text-[var(--color-text-secondary)] group-open:hidden">Show</span>
      </summary>
      <ul className="mt-3 divide-y divide-gray-100 rounded-xl border border-gray-100 text-sm">
        {o.bookings.map((b) => (
          <li key={b.booking_id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
            <span className="min-w-0 text-[var(--color-text-primary)]">
              Commission · <span className="font-mono-num">{b.booking_number}</span>
              {b.day ? <span className="text-xs text-[var(--color-text-secondary)]"> · {format(b.day)}</span> : null}
            </span>
            <span className="flex items-center gap-2">
              <span className="font-mono-num font-semibold">{rupeesText(b.unsettled_paise)}</span>
            </span>
          </li>
        ))}
        {o.other_paise !== 0 && (
          <li className="flex items-center justify-between gap-2 px-3 py-2">
            <span className="text-[var(--color-text-primary)]">Everything Else <span className="text-xs text-[var(--color-text-secondary)]">(advances, bonuses, deductions, salary)</span></span>
            <span className="font-mono-num font-semibold">{o.other_paise < 0 ? "−" : ""}{rupeesText(Math.abs(o.other_paise))}</span>
          </li>
        )}
        <li className="flex items-center justify-between gap-2 bg-[var(--color-surface)] px-3 py-2 font-semibold">
          <span>Owed Now</span>
          <span className="font-mono-num">{rupeesText(o.dues_paise)}</span>
        </li>
      </ul>
      {o.other_paise < 0 && <p className="mt-2 text-xs text-[var(--color-text-secondary)]">The negative line is money already paid ahead or deducted. It comes off the next payment.</p>}
      {!!o.marked_without_payment_paise && (
        <p className="mt-2 text-xs text-[var(--color-text-secondary)]" data-testid="owed-marked">
          Not counted: {(o.marked_bookings || []).map((b) => b.booking_number).join(", ")} ({rupeesText(o.marked_without_payment_paise)}) are marked Already Paid. Mark them unpaid in the Commissions tab to owe them again.
        </p>
      )}
    </details>
  );
}
