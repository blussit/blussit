import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Button, Input, Modal, Select } from "../ui";
import { useConfirm } from "../../context/ConfirmContext";
import { getErrorMessage } from "../../lib/api-client";
import { todayIST } from "../../lib/date";
import { cleanAmountInput, rupeesInWords, rupeesText, toPaise } from "../../lib/paise";
import { newIdempotencyKey, payrollApi, type PayrollCaptainDetail, type PaymentMethod } from "../../api/payroll";
import { usePayrollWrite } from "./usePayrollWrite";

/** A single payment at or above this asks "are you sure?" with the amount in words (₹50,000 unless the server says otherwise). */
const DEFAULT_LARGE_PAISE = 5_000_000;

const METHOD_OPTIONS: { value: PaymentMethod; label: string }[] = [
  { value: "cash", label: "Cash" },
  { value: "upi", label: "UPI" },
  { value: "bank", label: "Bank" },
  { value: "other", label: "Other" },
];

type CaptainLite = Pick<PayrollCaptainDetail, "id" | "full_name"> & { alert_payment_paise?: number };

/*
 * Two of the four things that can be done with a captain's money (the others: Pay, in PayWizard, and Take Cash).
 * Each dialog makes its idempotency key when it opens, so a double tap or a retry can never record twice.
 */

/** Money handed over now for an expense (petrol, a long trip). It never changes what is otherwise owed. */
export function AllowanceModal({ captain, open, onClose }: { captain: CaptainLite; open: boolean; onClose: () => void }) {
  return (
    <Modal open={open} onClose={onClose} title={`Pay Allowance — ${captain.full_name}`}>
      <MoneyForm captain={captain} onClose={onClose} kind="allowance" />
    </Modal>
  );
}

/** Takes money off what the captain is owed (damage, a penalty): it comes off the next payment. */
export function DeductModal({ captain, open, onClose }: { captain: CaptainLite; open: boolean; onClose: () => void }) {
  return (
    <Modal open={open} onClose={onClose} title={`Deduct Amount — ${captain.full_name}`}>
      <MoneyForm captain={captain} onClose={onClose} kind="deduct" />
    </Modal>
  );
}

function MoneyForm({ captain, onClose, kind }: { captain: CaptainLite; onClose: () => void; kind: "allowance" | "deduct" }) {
  const confirm = useConfirm();
  const write = usePayrollWrite();
  const [key] = useState(newIdempotencyKey);
  const [amount, setAmount] = useState("");
  const [method, setMethod] = useState<PaymentMethod>("cash");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const paise = toPaise(amount) || 0;
  const paying = kind === "allowance";

  const mutation = useMutation({
    mutationFn: async () => {
      const res = paying
        ? await payrollApi.pay(captain.id, { amount_paise: paise, kind: "allowance", method, date: todayIST(), note: note.trim(), idempotency_key: key })
        : await payrollApi.adjust(captain.id, { kind: "deduction", amount_paise: paise, note: note.trim(), idempotency_key: key });
      return res.message;
    },
    onSuccess: (message) => {
      write.ok(paying ? "Allowance Paid" : "Amount Deducted", message);
      onClose();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const submit = async () => {
    setError("");
    if (paise <= 0) return setError("Enter the amount in whole rupees.");
    if (note.trim().length < 3) return setError("Say what this is for.");
    if (paying && paise >= (captain.alert_payment_paise || DEFAULT_LARGE_PAISE)) {
      const ok = await confirm({
        title: `Pay ${rupeesText(paise)} To ${captain.full_name}?`,
        message: `${rupeesInWords(paise / 100)}. This is a large payment and the admin is notified.`,
        confirmLabel: "Yes, Record It",
        tone: "default",
      });
      if (!ok) return;
    }
    mutation.mutate();
  };

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (!mutation.isPending) void submit();
      }}
    >
      <p className="text-sm text-[var(--color-text-secondary)]">
        {paying ? "Money you hand over for an expense, on top of pay." : "Comes off the next salary or commission payment. No money moves now."}
      </p>
      <Input label="Amount (₹)" inputMode="numeric" value={amount} onChange={(e) => setAmount(cleanAmountInput(e.target.value))} autoFocus />
      <Input label="What For" maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} placeholder={paying ? "Petrol for a long trip" : "Broken spray bottle"} />
      {paying && (
        <Select label="Paid By" value={method} onChange={(e) => setMethod(e.target.value as PaymentMethod)}>
          {METHOD_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </Select>
      )}
      {error && (
        <p role="alert" className="text-sm text-[var(--color-error)]">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="button" variant="outline" className="flex-1" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" className="flex-1" isLoading={mutation.isPending} disabled={paise <= 0}>
          {paying ? "Pay Allowance" : "Deduct"}
        </Button>
      </div>
    </form>
  );
}

/** Void a payment (a mistake is reversed, never deleted) — a reason is required. */
export function VoidPaymentModal({ ledgerId, label, onClose }: { ledgerId: string | null; label: string; onClose: () => void }) {
  return (
    <Modal open={!!ledgerId} onClose={onClose} title="Cancel Payment?">
      {ledgerId && <VoidForm ledgerId={ledgerId} label={label} onClose={onClose} />}
    </Modal>
  );
}

function VoidForm({ ledgerId, label, onClose }: { ledgerId: string; label: string; onClose: () => void }) {
  const write = usePayrollWrite();
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const mutation = useMutation({
    mutationFn: () => payrollApi.voidPayment(ledgerId, reason.trim()),
    onSuccess: (res) => {
      write.ok("Payment Cancelled", res.message);
      onClose();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });
  return (
    <div className="space-y-4">
      <p className="text-sm text-[var(--color-text-secondary)]">
        {label} will be reversed and the captain's dues go back up. The original row stays in the ledger, marked voided.
      </p>
      <Input label="Reason" maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Entered the wrong amount" autoFocus />
      {error && (
        <p role="alert" className="text-sm text-[var(--color-error)]">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button variant="outline" className="flex-1" onClick={onClose}>
          Keep It
        </Button>
        <Button variant="danger" className="flex-1" disabled={reason.trim().length < 3} isLoading={mutation.isPending} onClick={() => mutation.mutate()}>
          Cancel Payment
        </Button>
      </div>
    </div>
  );
}
