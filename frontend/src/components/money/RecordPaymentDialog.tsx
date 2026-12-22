import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { bookingApi } from "../../api/booking";
import { newIdempotencyKey } from "../../api/staffBookings";
import { getErrorMessage } from "../../lib/api-client";
import { refreshBookings } from "../../lib/bookingActions";
import { useToast } from "../../context/ToastContext";
import { Button, Input, Modal } from "../ui";

const rupees = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

/**
 * "Record Payment" for a COMPLETED booking that still shows Payment Due — the money the captain forgot to record. Manager (own
 * center) or admin. Whole rupees, never more than is due (the server re-checks); the same request key twice records it once.
 */
export function RecordPaymentDialog({
  open,
  bookingId,
  bookingNumber,
  due,
  onClose,
  onDone,
}: {
  open: boolean;
  bookingId: string;
  bookingNumber?: string;
  due: number;
  onClose: () => void;
  onDone?: () => void;
}) {
  const queryClient = useQueryClient();
  const { push } = useToast();
  const [amount, setAmount] = useState("");
  const [method, setMethod] = useState<"cash" | "online">("cash");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [key, setKey] = useState(newIdempotencyKey());

  useEffect(() => {
    if (!open) return;
    setAmount(String(Math.round(due)));
    setMethod("cash");
    setNote("");
    setError("");
    setKey(newIdempotencyKey());
  }, [open, bookingId, due]);

  const value = /^\d+$/.test(amount) ? Number(amount) : 0;
  const tooMuch = value > Math.floor(due + 0.004);
  const record = useMutation({
    mutationFn: () => bookingApi.recordStaffPayment(bookingId, { amount: value, method, note: note.trim() || undefined, idempotency_key: key }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["money-check"] });
      void queryClient.invalidateQueries({ queryKey: ["money-review"] });
      void refreshBookings(queryClient);
      push({ tone: "success", title: "Payment Recorded", message: `${rupees(value)} (${method})${bookingNumber ? ` on ${bookingNumber}` : ""}` });
      onDone?.();
      onClose();
    },
    onError: (e) => setError(getErrorMessage(e)),
  });

  return (
    <Modal open={open} onClose={onClose} title="Record Payment" maxWidth="max-w-sm">
      <div className="space-y-4" data-testid="record-payment">
        <p className="text-sm text-[var(--color-text-secondary)]">
          {bookingNumber ? `${bookingNumber} is completed but ` : "This booking is completed but "}
          <span className="font-mono-num font-semibold text-[#0E1A33]">{rupees(due)}</span> is still due. Record the money only if it was really received.
        </p>
        <Input
          label="Amount Received (₹)"
          inputMode="numeric"
          autoComplete="off"
          value={amount}
          onChange={(e) => setAmount(e.target.value.replace(/\D/g, "").slice(0, 6))}
          error={tooMuch ? `It can't be more than the ${rupees(due)} due.` : undefined}
          data-testid="record-payment-amount"
        />
        <div>
          <span className="mb-1 block text-sm font-medium text-[var(--color-text-primary)]">Received By</span>
          <div className="flex gap-2">
            {(["cash", "online"] as const).map((m) => (
              <button
                key={m}
                type="button"
                aria-pressed={method === m}
                onClick={() => setMethod(m)}
                className={`min-h-11 flex-1 rounded-lg border text-sm font-medium ${method === m ? "border-black bg-[var(--color-primary-light)]" : "border-gray-200"}`}
              >
                {m === "cash" ? "Cash" : "Online"}
              </button>
            ))}
          </div>
        </div>
        <Input label="Note (Optional)" maxLength={120} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Who gave it, and when" />
        {error && (
          <p role="alert" className="text-sm text-[var(--color-error)]">
            {error}
          </p>
        )}
        <div className="flex gap-2">
          <Button type="button" variant="outline" className="flex-1" onClick={onClose}>
            Back
          </Button>
          <Button type="button" className="flex-1" isLoading={record.isPending} disabled={value < 1 || tooMuch} onClick={() => { setError(""); record.mutate(); }}>
            Record Payment
          </Button>
        </div>
      </div>
    </Modal>
  );
}
