import { Input } from "../ui";
import { INR } from "../public/landing/shared";

const LABEL = "text-[13px] font-extrabold uppercase tracking-[0.08em] text-[#5F6878]";

/** Digits only, at most `max` (the staff's % or ₹ box). */
const digits = (v: string, len: number) => v.split(".")[0].replace(/\D/g, "").slice(0, len);

/** What staff type, as the numbers the API takes ("" = 0). */
export const extraNumber = (v: string) => (v.trim() === "" ? 0 : Math.round(Number(v)) || 0);

/**
 * Staff's extra discount, on top of the city's standard tier %: a percent off
 * what the tier left and/or rupees off — both may be given.
 */
export function ExtraDiscountFields({
  percent,
  amount,
  onPercent,
  onAmount,
  error,
  className = "",
}: {
  percent: string;
  amount: string;
  onPercent: (v: string) => void;
  onAmount: (v: string) => void;
  error?: string;
  className?: string;
}) {
  const pctTooBig = extraNumber(percent) > 100;
  return (
    <section className={className} data-testid="extra-discount">
      <p className={LABEL}>Extra Discount</p>
      <div className="mt-2 grid grid-cols-2 gap-2">
        <Input
          label="% Off"
          inputMode="numeric"
          value={percent}
          onChange={(e) => onPercent(digits(e.target.value, 3))}
          placeholder="0"
          error={pctTooBig ? "Max 100%" : undefined}
        />
        <Input label="₹ Off" inputMode="numeric" value={amount} onChange={(e) => onAmount(digits(e.target.value, 6))} placeholder="0" />
      </div>
      {error && !pctTooBig && (
        <p role="alert" className="mt-2 text-[13.5px] font-medium text-[#B91C1C]">
          {error}
        </p>
      )}
    </section>
  );
}

export interface DiscountSteps {
  subtotal: number;
  /** The city's tier: percent and rupees. */
  tierPercent?: number | null;
  tierAmount?: number | null;
  /** Staff's extra: percent, the rupees that percent made, the typed rupees, and the total of both. */
  extraPercent?: number | null;
  extraPercentAmount?: number | null;
  extraAmount?: number | null;
  extraTotal?: number | null;
  total: number;
}

/** Subtotal → City Discount → Extra Discount → Total, updating as staff type. */
export function DiscountBreakdown({ steps, className = "" }: { steps: DiscountSteps; className?: string }) {
  const tier = Math.round(steps.tierAmount || 0);
  const extra = Math.round(steps.extraTotal || 0);
  if (!tier && !extra) return null;
  const parts = [steps.extraPercent ? `${steps.extraPercent}%` : "", steps.extraAmount ? INR(steps.extraAmount) : ""].filter(Boolean).join(" + ");
  return (
    <dl className={`space-y-1 border-b border-[#E4E9F1] pb-3 text-[14px] ${className}`} data-testid="discount-breakdown">
      <div className="flex justify-between gap-3 text-[#5F6878]">
        <dt>Subtotal</dt>
        <dd className="tabular-nums">{INR(steps.subtotal)}</dd>
      </div>
      {tier > 0 && (
        <div className="flex justify-between gap-3 font-semibold text-[#15803D]">
          <dt>City Discount{steps.tierPercent ? ` · ${steps.tierPercent}%` : ""}</dt>
          <dd className="tabular-nums">−{INR(tier)}</dd>
        </div>
      )}
      {extra > 0 && (
        <div className="flex justify-between gap-3 font-semibold text-[#15803D]">
          <dt>Extra Discount{parts ? ` · ${parts}` : ""}</dt>
          <dd className="tabular-nums">−{INR(extra)}</dd>
        </div>
      )}
    </dl>
  );
}
