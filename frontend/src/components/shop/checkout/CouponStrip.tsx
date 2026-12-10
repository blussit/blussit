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
    <section aria-label="Coupons" className="rounded-[20px] border bg-white p-3.5" style={{ borderColor: RULE }}>
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-[15px] font-bold">Coupons</h2>
        <button type="button" onClick={onViewAll} className="min-h-[28px] text-[13px] font-semibold underline underline-offset-4">All Offers</button>
      </div>
      {q.coupons.some((c) => !c.used) && (
        <ul className="hide-scrollbar -mx-3.5 mt-2 flex snap-x scroll-px-3.5 gap-2.5 overflow-x-auto px-3.5">
          {q.coupons.filter((c) => !c.used).map((c) => {
            const on = applied === c.code;
            return (
              <li key={c.code} title={c.rule_text} className="flex w-[236px] shrink-0 snap-start items-center gap-2 rounded-xl border border-dashed px-3 py-2" style={{ borderColor: on ? "#15803D" : c.reason ? RULE : "#D9B64C", backgroundColor: on ? "#F0FAF3" : c.reason ? "#fff" : IVORY }}>
                <div className="min-w-0 flex-1">
                  <p className="flex items-center gap-1 font-mono text-[13px] font-bold leading-tight tracking-wide">{on && <Check className="h-3.5 w-3.5 shrink-0 text-[#15803D]" strokeWidth={3} aria-hidden="true" />}<span className="truncate">{c.code}</span></p>
                  <p className={`line-clamp-2 text-[11.5px] leading-snug ${c.reason ? "" : "font-semibold text-[#15803D]"}`} style={c.reason ? { color: MUTED } : undefined}>{c.reason ?? `${on ? "You save" : "Save"} ${INR(c.discount)}`}</p>
                </div>
                {!c.reason && (
                  <button type="button" disabled={!on && busy} onClick={() => onApply(on ? "" : c.code)} className="h-8 shrink-0 rounded-lg px-2.5 text-[12.5px] font-bold underline-offset-4 disabled:opacity-40" style={on ? { color: MUTED, textDecoration: "underline" } : { backgroundColor: NAVY, color: "#fff" }} aria-label={on ? `Remove coupon ${c.code}` : `Apply coupon ${c.code}`}>
                    {on ? "Remove" : "Apply"}
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {applied && !q.coupons.some((c) => c.code === applied) ? (
        <p className="mt-2 flex items-center justify-between gap-3 rounded-xl bg-[#F0FAF3] px-3 py-2.5 text-[13.5px]"><span><b className="font-mono">{applied}</b> applied, you save {INR(q.coupon_discount)}</span><button type="button" onClick={() => onApply("")} className="font-semibold underline underline-offset-4">Remove</button></p>
      ) : (
        <form className="mt-2.5 flex gap-2" onSubmit={(e) => { e.preventDefault(); if (typed.trim()) { onApply(typed); setTyped(""); } }}>
          <input aria-label="Coupon code" value={typed} onChange={(e) => setTyped(e.target.value.toUpperCase().replace(/[^A-Z0-9_-]/g, ""))} maxLength={20} placeholder="Have a code?" autoCapitalize="characters" className="h-10 min-w-0 flex-1 rounded-xl border bg-white px-3.5 font-mono text-[14px] tracking-wide outline-none focus:shadow-[0_0_0_3px_rgba(184,144,43,0.25)]" style={{ borderColor: RULE }} />
          <button type="submit" disabled={!typed.trim() || busy} className="h-10 shrink-0 rounded-xl border-2 px-4 text-[13.5px] font-bold disabled:opacity-40" style={{ borderColor: NAVY, color: NAVY }}>Apply</button>
        </form>
      )}
      {code && !applied && !busy && q.coupon_error && (
        <p className="mt-2 flex items-start justify-between gap-3 rounded-lg bg-[#FEF3F2] px-3 py-2 text-[13px] text-[#B42318]" role="alert"><span><b>{code}</b>: {q.coupon_error}</span><button type="button" onClick={() => onApply("")} className="shrink-0 font-semibold underline underline-offset-4">Clear</button></p>
      )}
    </section>
  );
}
