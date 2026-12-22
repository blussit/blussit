import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { bookingApi } from "../../api/booking";
import { moneyOf, type StaffBooking } from "../../api/staffBookings";
import { getErrorMessage } from "../../lib/api-client";
import { useToast } from "../../context/ToastContext";
import { Button, Modal } from "../ui";
import { DiscountField, discountValue } from "./DiscountField";
import { PaymentOutcomeField, emptyPaymentChoice, paymentChoicePayload, paymentChoiceProblem, type PaymentChoice } from "./PaymentOutcomeField";

const DEFAULT_NOTE = "Captain forgot to complete the job";
const REFRESH = /^(center-bookings|admin-center-bookings|admin-bookings|booking|staff-booking|booking-group|manager-kpi|manager-dashboard|collections|center-captains)/;

/**
 * Manager / admin acting for a captain who is stuck on a job:
 *  - Mark Arrived  — he is at the door but the arrival check won't pass
 *    (locked code, lost message, no signal). He goes on with the photos from
 *    his own app.
 *  - Complete For Captain — he finished the wash but his app can't (no
 *    signal, dead phone). The job closes crediting HIM; no photos needed.
 * Mark Arrived needs a reason (>= 5 characters). Complete For Captain asks, in this order: Discount Given (If Any) → How Was
 * It Paid? → a Note (optional, defaults to "Captain forgot to complete the job"); the reason is written to the booking history
 * and the audit log either way.
 */
export function StuckCaptainDialog({
  mode,
  car,
  open,
  onClose,
}: {
  mode: "arrived" | "complete";
  car: StaffBooking;
  open: boolean;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const { push } = useToast();
  const [reason, setReason] = useState("");
  const [pay, setPay] = useState<PaymentChoice>(emptyPaymentChoice);
  const dueBefore = moneyOf(car).due;
  // "Discount (If Any)": taken off BEFORE the completion records any payment — so "how was it collected" is about what is left.
  const [discountText, setDiscountText] = useState("");
  const [discountReason, setDiscountReason] = useState("");
  const [discountError, setDiscountError] = useState("");
  const discount = mode === "complete" ? discountValue(discountText) : 0;
  const due = Math.max(0, dueBefore - discount);
  const needsPayment = mode === "complete" && due > 0.004;

  useEffect(() => {
    if (!open) return;
    setReason("");
    setPay(emptyPaymentChoice());
    setDiscountText("");
    setDiscountReason("");
    setDiscountError("");
  }, [open, car.id, mode]);

  const run = useMutation({
    mutationFn: () =>
      mode === "arrived"
        ? bookingApi.markArrived(car.id, reason.trim())
        : bookingApi.completeForCaptain(
            car.id,
            reason.trim().length >= 5 ? reason.trim() : DEFAULT_NOTE,
            undefined,
            discount > 0 ? { discount_amount: discount, discount_reason: discountReason.trim() || undefined } : {},
            paymentChoicePayload(pay, due),
          ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ predicate: (q) => typeof q.queryKey[0] === "string" && REFRESH.test(q.queryKey[0]) });
      push(
        mode === "arrived"
          ? { tone: "success", title: "Arrival Confirmed", message: "The captain's app moves on to the before photo." }
          : { tone: "success", title: "Completed For The Captain", message: "He stays the earner for this job." },
      );
      onClose();
    },
    onError: (err) => {
      const message = getErrorMessage(err);
      if (mode === "complete" && /discount/i.test(message)) setDiscountError(message);
      else push({ tone: "error", title: mode === "arrived" ? "Couldn't Confirm Arrival" : "Couldn't Complete The Job", message });
    },
  });

  const ready = mode === "complete" ? !needsPayment || !paymentChoiceProblem(pay, due) : reason.trim().length >= 5;
  return (
    <Modal open={open} onClose={onClose} title={mode === "arrived" ? "Mark Arrived" : "Complete For Captain"} maxWidth="max-w-md">
      <div className="space-y-4" data-testid={`stuck-captain-${mode}`}>
        <p className="text-sm text-[var(--color-text-secondary)]">
          {mode === "arrived"
            ? "Confirm that the captain has reached the customer without the service code. He continues with the before photo from his own app."
            : "Close this job for the captain. He stays the earner — his pay, commission and wallet are posted exactly as if he had finished it himself. No photos are needed."}
        </p>
        {mode === "arrived" && (
          <label className="block">
            <span className="mb-1 block text-xs font-semibold uppercase tracking-wide text-[var(--color-text-secondary)]">Reason</span>
            <textarea
              rows={2}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Why are you doing this? (saved to the history and audit log)"
              className="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm"
              maxLength={300}
            />
          </label>
        )}
        {mode === "complete" && dueBefore > 0.004 && (
          <DiscountField amount={discountText} onAmount={setDiscountText} reason={discountReason} onReason={setDiscountReason} billRupees={dueBefore} error={discountError} disabled={run.isPending} testId="complete-discount" />
        )}
        {needsPayment && <PaymentOutcomeField due={due} value={pay} onChange={setPay} allowCaptain disabled={run.isPending} testId="complete-payment" />}
        {mode === "complete" && (
          <label className="block">
            <span className="mb-1 block text-xs font-semibold uppercase tracking-wide text-[var(--color-text-secondary)]">Note (Optional)</span>
            <textarea
              rows={2}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Captain forgot to complete the job"
              className="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm"
              maxLength={300}
            />
          </label>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose}>
            Back
          </Button>
          <Button isLoading={run.isPending} disabled={!ready} onClick={() => { setDiscountError(""); run.mutate(); }}>
            {mode === "arrived" ? "Confirm Arrival" : "Complete Job"}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
