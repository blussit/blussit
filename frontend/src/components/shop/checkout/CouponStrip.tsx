import { useState } from "react";
import { Check } from "lucide-react";
import { INR } from "../../public/landing/shared";
import { IVORY, MUTED, NAVY, RULE } from "../tokens";
import type { Quote } from "../../../api/shop";

interface Props {
  q: Quote;
  code: string;
  busy: boolean;
  onApply: (code: string) => void;
  onViewAll: () => void;
}

/** Coupons for this cart, side by side: tap to apply, or see what is still needed. A code can also be typed. */
export function CouponStrip({ q, code, busy, onApply, onViewAll }: Props) {
  const [typed, setTyped] = useState("");
  const applied = q.coupon?.code;
  return (
    <section aria-label="Coupons" className="rounded-[20px] border bg-white p-4" style={{ borderColor: RULE }}>
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="text-[15px] font-bold">Coupons</h2>
        <button type="button" onClick={onViewAll} className="min-h-[32px] text-[13px] font-semibold underline underline-offset-4">All Offers</button>
      </div>
      {q.coupons.length > 0 && (
        <ul className="hide-scrollbar -mx-4 mt-2 flex snap-x scroll-px-4 gap-3 overflow-x-auto px-4 pb-1">
          {q.coupons.map((c) => {
            const on = applied === c.code;
            return (
              <li key={c.code} className="flex w-[218px] shrink-0 snap-start flex-col rounded-2xl border-2 border-dashed p-3" style={{ borderColor: on ? "#15803D" : RULE, backgroundColor: on ? "#F0FAF3" : c.reason ? "#fff" : IVORY }}>
                <p className="font-mono text-[14px] font-bold tracking-wide">{c.code}</p>
                <p className={`mt-0.5 text-[13px] font-semibold ${c.reason ? "" : "text-[#15803D]"}`} style={c.reason ? { color: MUTED } : undefined}>{c.reason ?? `Save ${INR(c.discount)}`}</p>
                <p className="mb-2 mt-0.5 line-clamp-2 text-[12px] leading-snug" style={{ color: MUTED }}>{c.rule_text}</p>
                <button type="button" disabled={!on && (!!c.reason || busy)} onClick={() => onApply(on ? "" : c.code)} className="mt-auto flex h-9 items-center justify-center gap-1.5 rounded-xl border-2 bg-white text-[13px] font-bold disabled:opacity-40" style={{ borderColor: NAVY, color: NAVY }} aria-label={on ? `Remove coupon ${c.code}` : `Apply coupon ${c.code}`}>
                  {on ? <><Check className="h-4 w-4 text-[#15803D]" strokeWidth={3} aria-hidden="true" />Applied, Remove</> : "Apply"}
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {applied && !q.coupons.some((c) => c.code === applied) ? (
        <p className="mt-2 flex items-center justify-between gap-3 rounded-xl bg-[#F0FAF3] px-3 py-2.5 text-[13.5px]"><span><b className="font-mono">{applied}</b> applied, you save {INR(q.coupon_discount)}</span><button type="button" onClick={() => onApply("")} className="font-semibold underline underline-offset-4">Remove</button></p>
      ) : (
        <form className="mt-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); if (typed.trim()) { onApply(typed); setTyped(""); } }}>
          <input aria-label="Coupon code" value={typed} onChange={(e) => setTyped(e.target.value.toUpperCase().replace(/[^A-Z0-9_-]/g, ""))} maxLength={20} placeholder="Have a code?" autoCapitalize="characters" className="h-11 min-w-0 flex-1 rounded-xl border bg-white px-3.5 font-mono text-[14px] tracking-wide outline-none focus:shadow-[0_0_0_3px_rgba(184,144,43,0.25)]" style={{ borderColor: RULE }} />
          <button type="submit" disabled={!typed.trim() || busy} className="h-11 shrink-0 rounded-xl border-2 px-4 text-[13.5px] font-bold disabled:opacity-40" style={{ borderColor: NAVY, color: NAVY }}>Apply</button>
        </form>
      )}
      {code && !applied && !busy && q.coupon_error && (
        <p className="mt-2 flex items-start justify-between gap-3 rounded-lg bg-[#FEF3F2] px-3 py-2 text-[13px] text-[#B42318]" role="alert"><span><b>{code}</b>: {q.coupon_error}</span><button type="button" onClick={() => onApply("")} className="shrink-0 font-semibold underline underline-offset-4">Clear</button></p>
      )}
    </section>
  );
}
