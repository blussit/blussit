import { useState } from "react";
import { ScanSearch } from "lucide-react";
import { Modal } from "../ui";
import { MoneyHealthButton } from "../money/MoneyHealth";
import { MoneyReviewPanel } from "../money/MoneyReview";
import { useAuth } from "../../context/AuthContext";

/** The checks that read "recorded money is above what the booking received / what the captain holds". */
export const CASH_REVIEW_CODES = ["D4", "D1", "D3"];

/**
 * "Check Cash Mismatches" used to be a second, separate list with its own wording and buttons. It now opens the SAME Needs Review
 * list as Finance and Money Health, narrowed to the cash and received checks (and to one captain on the captain's pay page).
 * One list, one set of buttons: Approve Fix, Leave As It Is, Open Booking. Admin only — the fixes rewrite recorded money.
 */
export function CashMismatchesButton({ captainId }: { captainId?: string }) {
  const [open, setOpen] = useState(false);
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-4">
        {isAdmin && (
          <button type="button" className="mt-2 inline-flex items-center gap-1.5 text-xs font-semibold text-black underline underline-offset-2" onClick={() => setOpen(true)}>
            <ScanSearch className="h-3.5 w-3.5" /> Check Cash Mismatches
          </button>
        )}
        <MoneyHealthButton />
      </div>
      <Modal open={open} onClose={() => setOpen(false)} title="Check Cash Mismatches" maxWidth="max-w-6xl">
        {open && (
          <div className="space-y-3">
            <p className="text-sm text-[var(--color-text-secondary)]">
              Bookings whose recorded cash or received money is above what the booking really received — usually a discount given after the money was recorded. Approve a fix to bring the recorded money down to what the bill allows. No wallet, bill or discount changes.
            </p>
            <MoneyReviewPanel compact autoScan codes={CASH_REVIEW_CODES} captainId={captainId} />
          </div>
        )}
      </Modal>
    </>
  );
}
