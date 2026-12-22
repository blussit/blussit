import { Input } from "../ui";

/**
 * "Discount Given (If Any)" — the ONE discount input for staff, wherever a booking is created or closed (Mark As Done, Complete For
 * Captain, a new staff booking, Log A Done Job). A discount is what the customer did NOT pay: it comes off the bill before
 * anything is received, so enter it here, at the moment it is true, instead of fixing the counts afterwards.
 *
 * Whole rupees only. The screen shows what the customer pays after it; the SERVER decides the real limit (never the browser)
 * and answers with the plain cap message, which the caller passes back in as `error`.
 */
export function DiscountField({
  amount,
  onAmount,
  reason,
  onReason,
  billRupees,
  error,
  disabled,
  label = "Discount Given (If Any)",
  withReason = true,
  testId = "discount-field",
}: {
  amount: string;
  onAmount: (next: string) => void;
  reason: string;
  onReason: (next: string) => void;
  /** The bill before this discount, in rupees — only used to show what the customer pays. */
  billRupees: number;
  error?: string;
  disabled?: boolean;
  label?: string;
  /** Show the optional reason box once an amount is typed (Log A Done Job has no reason on the server). */
  withReason?: boolean;
  testId?: string;
}) {
  const value = /^\d+$/.test(amount) ? Number(amount) : 0;
  const tooMuch = billRupees > 0 && value > billRupees;
  return (
    <div className="space-y-2" data-testid={testId}>
      <Input
        label={label}
        inputMode="numeric"
        autoComplete="off"
        value={amount}
        disabled={disabled}
        onChange={(e) => onAmount(e.target.value.replace(/\D/g, "").slice(0, 6))}
        placeholder="0"
        error={error || (tooMuch ? `The discount can't be more than the bill (₹${Math.round(billRupees)}).` : undefined)}
        hint={
          value > 0 && !tooMuch
            ? `The customer pays ₹${Math.round(billRupees - value)} instead of ₹${Math.round(billRupees)}. It is not money received.`
            : "Only if the customer paid less than the bill."
        }
        data-testid={`${testId}-amount`}
      />
      {withReason && value > 0 && (
        <Input
          label="Reason (Optional)"
          maxLength={120}
          value={reason}
          disabled={disabled}
          onChange={(e) => onReason(e.target.value)}
          placeholder="Why was it given?"
          data-testid={`${testId}-reason`}
        />
      )}
    </div>
  );
}

/** The whole-rupee number a DiscountField holds (0 when empty). */
export const discountValue = (amount: string): number => (/^\d+$/.test(amount) ? Number(amount) : 0);
