import { useMutation, useQuery } from "@tanstack/react-query";
import { CheckCircle2 } from "lucide-react";
import { Button } from "../ui";
import { payrollApi } from "../../api/payroll";
import { rupeesText } from "../../lib/paise";
import { format } from "../../lib/date";
import { usePayrollWrite } from "./usePayrollWrite";

/**
 * "What Makes Up This Amount": the same dues number as above, explained — the bookings whose commission
 * is not settled yet, and the rest (advances, deductions, bonuses, salary). No second calculation.
 */
export function OwedBreakdownCard({ captainId }: { captainId: string }) {
  const write = usePayrollWrite();
  const query = useQuery({ queryKey: ["payroll-owed", captainId], queryFn: () => payrollApi.owed(captainId) });
  const mark = useMutation({
    mutationFn: (bookingId: string) => payrollApi.markPaid(captainId, { booking_ids: [bookingId], reason: "Already paid" }),
    onSuccess: (res) => write.ok("Done", res.message),
    onError: (err) => write.fail(err),
  });
  const o = query.data;
  if (!o || (o.bookings.length === 0 && o.other_paise === 0)) return null;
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
              {b.unsettled_paise > 0 && o.other_paise < 0 && (
                <Button size="sm" variant="ghost" aria-label={`Mark ${b.booking_number} as already paid`} isLoading={mark.isPending} onClick={() => mark.mutate(b.booking_id)}>
                  <CheckCircle2 className="h-3.5 w-3.5" /> Already Paid
                </Button>
              )}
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
      <p className="mt-2 text-xs text-[var(--color-text-secondary)]">
        {o.other_paise < 0
          ? "A negative line means payments were recorded that no booking was marked against. If one of these bookings was covered by them, press Already Paid."
          : "Paid a booking in cash outside the app? Use Pay (Commission) or Give Advance Or Other, so the payment is recorded and what is owed goes down."}
      </p>
    </details>
  );
}
