import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { adjustmentApi, type RefundDueAction, type StaffBooking } from "../../api/staffBookings";
import { getErrorMessage } from "../../lib/api-client";
import { refreshBookings } from "../../lib/bookingActions";
import { useToast } from "../../context/ToastContext";
import { Button, Input, Modal } from "../ui";

const rupees = (n: number) => `₹${(Number(n) || 0).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;

const CHOICES: { value: RefundDueAction; label: string; sub: string; done: string }[] = [
  { value: "wallet", label: "Add To Customer Wallet", sub: "Your decision — credits their wallet once, with your name on it", done: "Added To The Customer's Wallet" },
  { value: "manual", label: "Refund Manually", sub: "You paid it back yourself (UPI, bank or cash) — nothing goes to the wallet", done: "Refund Marked As Settled" },
  { value: "none", label: "No Refund Needed", sub: "Nothing more is owed — nothing goes to the wallet", done: "Marked As No Refund Needed" },
];

/**
 * Staff: money the customer paid above the bill (a discount, a price cut, an overpayment, a cancelled paid booking). The
 * system NEVER adds it to the customer's wallet by itself — it sits here for an admin to decide: Add To Customer Wallet,
 * Refund Manually, or No Refund Needed. Managers see it; only an admin can decide, with a short note that stays in the
 * booking's history. Renders nothing when nothing is due.
 */
export function RefundDueRow({ cars, isAdmin }: { cars: StaffBooking[]; isAdmin: boolean }) {
  const queryClient = useQueryClient();
  const { push: pushToast } = useToast();
  const [open, setOpen] = useState(false);
  const [action, setAction] = useState<RefundDueAction>("manual");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const due = cars.filter((c) => (Number(c.refund_due_amount) || 0) > 0);
  const total = due.reduce((sum, c) => sum + (Number(c.refund_due_amount) || 0), 0);

  const settle = useMutation({
    mutationFn: async () => {
      for (const c of due) await adjustmentApi.settleRefundDue(c.id, note.trim(), action);
    },
    onSuccess: () => {
      void refreshBookings(queryClient);
      pushToast({ tone: "success", title: CHOICES.find((c) => c.value === action)?.done ?? "Done", message: action === "wallet" ? "The customer was told." : "Nothing was added to the customer's wallet." });
      setOpen(false);
      setNote("");
    },
    onError: (e) => setError(getErrorMessage(e)),
  });

  if (total <= 0) return null;
  return (
    <>
      <div className="flex items-start justify-between gap-4 text-sm" data-testid="drawer-refund-due">
        <span className="shrink-0 font-semibold text-amber-800">Refund Due</span>
        <span className="text-right font-medium">
          <span className="font-mono-num font-semibold">{rupees(total)}</span>
          <span className="block text-xs font-normal text-[var(--color-text-secondary)]">Paid above the bill — never added to the wallet by itself. An admin decides.</span>
          {isAdmin && (
            <button type="button" onClick={() => setOpen(true)} className="mt-1 text-xs font-semibold text-black underline underline-offset-2">
              Decide
            </button>
          )}
        </span>
      </div>
      {isAdmin && (
        <Modal open={open} onClose={() => setOpen(false)} title="Decide The Refund" maxWidth="max-w-sm">
          <div className="space-y-4">
            <p className="text-sm text-[var(--color-text-secondary)]">{rupees(total)} was paid above the bill. What should happen to it?</p>
            <fieldset>
              <legend className="sr-only">What Should Happen</legend>
              <div className="grid gap-2" role="radiogroup">
                {CHOICES.map((o) => (
                  <button
                    key={o.value}
                    type="button"
                    role="radio"
                    aria-checked={action === o.value}
                    onClick={() => setAction(o.value)}
                    className={`rounded-xl border px-3 py-2 text-left ${action === o.value ? "border-black bg-[var(--color-primary-light)] ring-1 ring-black" : "border-gray-200 hover:border-gray-300"}`}
                  >
                    <span className="block text-sm font-semibold text-[#0E1A33]">{o.label}</span>
                    <span className="block text-xs text-[#5F6878]">{o.sub}</span>
                  </button>
                ))}
              </div>
            </fieldset>
            <Input label="Note" value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} placeholder={action === "wallet" ? "Why it goes to the wallet" : "UPI, 21 Dec"} hint="A short note — it stays in the booking's history." />
            {error && (
              <p role="alert" className="text-sm text-[var(--color-error)]">
                {error}
              </p>
            )}
            <div className="flex gap-2">
              <Button variant="outline" className="min-h-11 flex-1" onClick={() => setOpen(false)}>
                Back
              </Button>
              <Button className="min-h-11 flex-1" isLoading={settle.isPending} disabled={note.trim().length < 3} onClick={() => settle.mutate()}>
                {CHOICES.find((c) => c.value === action)?.label}
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
