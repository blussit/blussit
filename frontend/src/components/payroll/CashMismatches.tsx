import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ScanSearch } from "lucide-react";
import { Button, ErrorState, Modal } from "../ui";
import { payrollApi, type CashMismatch } from "../../api/payroll";
import { getErrorMessage } from "../../lib/api-client";
import { rupeesText } from "../../lib/paise";
import { SkeletonRows } from "./payrollUi";
import { usePayrollWrite } from "./usePayrollWrite";
import { MoneyHealthButton } from "../money/MoneyHealth";

const paise = (rupees: number) => Math.round(rupees * 100);

/**
 * Admin only. "Take Cash" shows the cash the captain is RECORDED as holding. When that is above what the booking
 * really received (the customer paid less at the door, the difference was recorded as a discount on the service),
 * this lists the bookings and fixes the ticked ones: the captain's cash drops to what was received. No wallet
 * changes, no totals, no discount record.
 */
export function CashMismatchesButton({ captainId }: { captainId?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-4">
        <button type="button" className="mt-2 inline-flex items-center gap-1.5 text-xs font-semibold text-[#0A66F0] hover:underline" onClick={() => setOpen(true)}>
          <ScanSearch className="h-3.5 w-3.5" /> Check Cash Mismatches
        </button>
        <MoneyHealthButton />
      </div>
      <Modal open={open} onClose={() => setOpen(false)} title="Check Cash Mismatches" maxWidth="max-w-xl">
        {open && <MismatchPanel captainId={captainId} onClose={() => setOpen(false)} />}
      </Modal>
    </>
  );
}

function MismatchPanel({ captainId, onClose }: { captainId?: string; onClose: () => void }) {
  const write = usePayrollWrite();
  const query = useQuery({ queryKey: ["payroll-cash-mismatches", captainId], queryFn: () => payrollApi.cashMismatches({ captain_id: captainId }) });
  const fixable = query.data?.fixable || [];
  const decide = query.data?.needs_decision || [];
  const [picked, setPicked] = useState<string[]>([]);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState("");

  // Everything that can be fixed starts ticked: the admin unticks what they want to leave.
  useEffect(() => {
    setPicked(fixable.map((r) => r.booking_id));
  }, [query.data]); // eslint-disable-line react-hooks/exhaustive-deps

  const chosen = fixable.filter((r) => picked.includes(r.booking_id));
  const mutation = useMutation({
    mutationFn: () => payrollApi.reconcileCash(chosen.map((r) => r.booking_id)),
    onSuccess: (res) => {
      write.ok("Captain Cash Corrected", res.message);
      void query.refetch();
      setConfirming(false);
      if (res.data.fixed.length === chosen.length) onClose();
    },
    onError: (err) => {
      setError(getErrorMessage(err));
      setConfirming(false);
    },
  });

  if (query.isLoading) return <SkeletonRows rows={3} />;
  if (query.isError) return <ErrorState message="Couldn't check the cash." busy={query.isFetching} onRetry={() => void query.refetch()} />;
  if (!fixable.length && !decide.length) {
    return <p className="text-sm text-[var(--color-text-secondary)]">All Good — The Recorded Cash Matches What Each Booking Received.</p>;
  }

  return (
    <div className="space-y-4">
      <p className="text-sm text-[var(--color-text-secondary)]">
        These bookings are recorded with more cash than they really received — the customer paid less at the door and the difference was recorded as a discount afterwards. Fixing a booking lowers the recorded money to what the bill allows. Nothing else changes — no wallet, no bill, no discount.
      </p>

      {fixable.length > 0 && (
        <ul className="divide-y divide-gray-100 rounded-xl border border-gray-100" data-testid="cash-fixable">
          {fixable.map((r) => (
            <MismatchRow key={r.booking_id} row={r} checked={picked.includes(r.booking_id)} onToggle={() => setPicked((p) => (p.includes(r.booking_id) ? p.filter((i) => i !== r.booking_id) : [...p, r.booking_id]))} />
          ))}
        </ul>
      )}

      {decide.length > 0 && (
        <div>
          <p className="mb-1.5 text-sm font-semibold text-[var(--color-text-primary)]">Needs Your Decision</p>
          <ul className="divide-y divide-gray-100 rounded-xl border border-gray-100" data-testid="cash-decide">
            {decide.map((r) => (
              <MismatchRow key={r.booking_id} row={r} />
            ))}
          </ul>
        </div>
      )}

      {error && (
        <p role="alert" className="text-sm text-[var(--color-error)]">
          {error}
        </p>
      )}

      {confirming ? (
        <div className="space-y-2 rounded-xl border border-amber-200 bg-amber-50 p-3">
          <p className="text-sm font-semibold text-[var(--color-text-primary)]">
            {chosen.length === 1
              ? `${chosen[0].kind === "received_above_bill" ? "Money Received" : "Captain Cash"} Will Change From ${rupeesText(paise(chosen[0].held_before))} To ${rupeesText(paise(chosen[0].held_after))}. No Wallet Change.`
              : `Recorded Money Will Drop By ${rupeesText(paise(chosen.reduce((n, r) => n + r.difference, 0)))} Across ${chosen.length} Bookings. No Wallet Change.`}
          </p>
          <div className="flex gap-2">
            <Button type="button" variant="outline" className="flex-1" onClick={() => setConfirming(false)}>
              Back
            </Button>
            <Button type="button" className="flex-1" isLoading={mutation.isPending} onClick={() => mutation.mutate()}>
              Yes, Fix It
            </Button>
          </div>
        </div>
      ) : (
        <div className="flex gap-2">
          <Button type="button" variant="outline" className="flex-1" onClick={onClose}>
            Close
          </Button>
          <Button type="button" className="flex-1" disabled={!chosen.length} onClick={() => { setError(""); setConfirming(true); }}>
            Fix Selected
          </Button>
        </div>
      )}
    </div>
  );
}

function MismatchRow({ row, checked, onToggle }: { row: CashMismatch; checked?: boolean; onToggle?: () => void }) {
  const selectable = !!onToggle;
  return (
    <li className="flex items-start gap-3 px-3 py-2.5 text-sm">
      {selectable ? (
        <input type="checkbox" className="mt-1 h-4 w-4 shrink-0" checked={!!checked} onChange={onToggle} aria-label={`Fix ${row.booking_number || "booking"}`} />
      ) : (
        <span className="mt-1 h-4 w-4 shrink-0" aria-hidden />
      )}
      <div className="min-w-0 flex-1">
        <p className="font-semibold text-[var(--color-text-primary)]">
          {row.booking_number || "Booking"}
          {row.center_name ? <span className="font-normal text-[var(--color-text-secondary)]"> · {row.center_name}</span> : null}
        </p>
        <p className="text-xs text-[var(--color-text-secondary)]">
          Bill Received <span className="font-mono-num">{rupeesText(paise(row.received))}</span> · {row.kind === "received_above_bill" ? "Recorded Received" : "Captain Holds"} <span className="font-mono-num">{rupeesText(paise(row.held_before))}</span> · Difference{" "}
          <span className="font-mono-num font-semibold text-[var(--color-text-primary)]">{rupeesText(paise(row.difference))}</span>
        </p>
        {row.reason_text ? <p className="mt-0.5 text-xs font-medium text-amber-700">{row.reason_text}</p> : <p className="mt-0.5 text-xs text-[var(--color-text-secondary)]">{row.action}</p>}
      </div>
    </li>
  );
}
