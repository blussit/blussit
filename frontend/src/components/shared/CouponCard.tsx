/**
 * One coupon, in plain words: what it gives, the code, the rules and the last
 * day, with a Copy Code button. Used by the customer Offers page, the public
 * /offers page and the booking page's "Available Offers" list.
 */
import { useState, type ReactNode } from "react";
import { Check, Copy, Ticket } from "lucide-react";
import type { PublicCoupon } from "../../api/coupons";
import { asUtcInstant, format } from "../../lib/date";

export function copyText(text: string): Promise<boolean> {
  return navigator.clipboard
    ? navigator.clipboard.writeText(text).then(() => true, () => false)
    : Promise.resolve(false);
}

export function CouponCard({ coupon, action, className = "" }: { coupon: PublicCoupon; action?: ReactNode; className?: string }) {
  const [copied, setCopied] = useState(false);
  const blocked = !!coupon.unavailable_reason;
  const copy = async () => {
    await copyText(coupon.code);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  };
  return (
    <div className={`flex flex-col rounded-2xl border bg-white p-4 ${blocked ? "border-[#E4E9F1] opacity-70" : "border-[#F3E5B5]"} ${className}`} data-testid="coupon-card">
      <div className="flex items-start gap-3">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[#FFF4CD] text-[#0E1A33]">
          <Ticket className="h-5 w-5" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="font-display text-[17px] font-bold leading-tight text-[#0E1A33]">{coupon.benefit}</p>
          {coupon.description && <p className="mt-0.5 text-sm text-[#5F6878]">{coupon.description}</p>}
        </div>
      </div>

      <div className="mt-3 flex items-center justify-between gap-2 rounded-xl border border-dashed border-[#CFB963] bg-[#FFFCF0] px-3 py-2">
        <span className="font-mono-num text-[15px] font-bold tracking-wider text-[#0E1A33]">{coupon.code}</span>
        <button
          type="button"
          onClick={copy}
          aria-label={`Copy Code ${coupon.code}`}
          className="inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-[13px] font-semibold text-[#0E1A33] hover:bg-[#FFF4CD]"
        >
          {copied ? <Check className="h-4 w-4 text-[var(--color-success)]" /> : <Copy className="h-4 w-4" />}
          {copied ? "Copied" : "Copy Code"}
        </button>
      </div>

      <ul className="mt-3 space-y-1 text-[13px] leading-snug text-[#5F6878]">
        {coupon.terms.map((t) => (
          <li key={t} className="flex gap-2">
            <span aria-hidden="true" className="mt-[7px] h-1 w-1 shrink-0 rounded-full bg-[#8A94A6]" />
            <span>{t}</span>
          </li>
        ))}
        <li className="flex gap-2">
          <span aria-hidden="true" className="mt-[7px] h-1 w-1 shrink-0 rounded-full bg-[#8A94A6]" />
          <span>Valid Till {format(asUtcInstant(coupon.valid_until))}</span>
        </li>
      </ul>

      {blocked ? (
        <p className="mt-3 text-[13px] font-semibold text-[#C62828]">{coupon.unavailable_reason}</p>
      ) : (
        action && <div className="mt-auto pt-3">{action}</div>
      )}
    </div>
  );
}

export const COUPON_HOW_TO = "At checkout, tap Have A Coupon Code, paste the code and tap Apply. The discount shows before you pay.";
