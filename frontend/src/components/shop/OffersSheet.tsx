import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { BadgePercent, Check, Copy, Percent, Ticket } from "lucide-react";
import { Sheet } from "./Sheet";
import { shopApi, type CartCoupon } from "../../api/shop";
import { INR } from "../public/landing/shared";
import { GOLD, IVORY, MUTED, NAVY, RULE } from "./tokens";

/** Hook the offers sheet and the Products page button share (one cached request each). */
export function useShopOffers() {
  const offers = useQuery({ queryKey: ["shop-offers-public"], queryFn: shopApi.publicOffers, staleTime: 120_000 });
  const coupons = useQuery({ queryKey: ["shop-coupons-public"], queryFn: shopApi.publicCoupons, staleTime: 120_000 });
  return { offers: offers.data ?? [], coupons: coupons.data ?? [], count: (offers.data?.length ?? 0) + (coupons.data?.length ?? 0), isLoading: offers.isLoading || coupons.isLoading };
}

/** "Offers And Coupons": automatic offers (nothing to type) and public codes with Copy Code, or Apply at checkout. */
export function OffersSheet({ onClose, onApply, appliedCode, cart }: { onClose: () => void; onApply?: (code: string) => void; appliedCode?: string | null; cart?: CartCoupon[] }) {
  const { offers, coupons: all, isLoading } = useShopOffers();
  // At checkout the cart decides: usable coupons come first, the rest say why and can't be tapped.
  const fit = new Map((cart ?? []).map((c, i) => [c.code, { ...c, at: i }]));
  const coupons = cart ? [...all].sort((a, b) => (fit.get(a.code)?.at ?? 99) - (fit.get(b.code)?.at ?? 99)) : all;
  const [copied, setCopied] = useState<string | null>(null);
  const copy = (code: string) => {
    navigator.clipboard?.writeText(code).then(() => { setCopied(code); window.setTimeout(() => setCopied(null), 2000); }, () => undefined);
  };
  return (
    <Sheet title="Offers And Coupons" onClose={onClose}>
      {isLoading && <p className="py-8 text-center text-[14px]" style={{ color: MUTED }}>Loading...</p>}
      {!isLoading && offers.length === 0 && coupons.length === 0 && <p className="py-8 text-center text-[14px]" style={{ color: MUTED }}>No offers right now. Check back soon.</p>}
      {coupons.length > 0 && (
        <section aria-label="Coupons" className="mt-1">
          <h3 className="mb-2 text-[12px] font-bold uppercase tracking-wide" style={{ color: MUTED }}>Coupons</h3>
          <ul className="space-y-3">
            {coupons.map((c) => {
              const here = fit.get(c.code);
              const applied = appliedCode === c.code;
              const unusable = !!onApply && !applied && !!cart && (!here || !!here.reason);
              return (
                <li key={c.id} className="rounded-2xl border p-3.5" style={{ borderColor: RULE, backgroundColor: unusable ? "#fff" : IVORY }}>
                  <div className="flex items-center gap-3">
                    <Ticket className="h-5 w-5 shrink-0" style={{ color: unusable ? "#B8BFCB" : GOLD }} aria-hidden="true" />
                    <div className="min-w-0 flex-1">
                      <p className="font-mono text-[15px] font-bold tracking-wide" style={{ color: unusable ? MUTED : NAVY }}>{c.code}</p>
                      <p className="text-[13px] leading-snug" style={{ color: MUTED }}>{c.rule_text}</p>
                      {unusable && <p className="mt-1 text-[12.5px] font-semibold leading-snug text-[#B45309]">{here?.reason ?? "Not available for this order"}</p>}
                      {!!onApply && !applied && !!here && !here.reason && <p className="mt-1 text-[12.5px] font-semibold text-[#15803D]">Save {INR(here.discount)} on this order</p>}
                    </div>
                    {onApply ? (
                      <button type="button" disabled={applied || unusable} onClick={() => { onApply(c.code); onClose(); }} className={`h-9 shrink-0 rounded-full px-4 text-[13px] font-bold ${unusable ? "cursor-not-allowed bg-[#EEF0F4] text-[#9AA3B2]" : "shop-gold disabled:opacity-60"}`} style={unusable ? undefined : { color: NAVY }}>{applied ? "Applied" : "Apply"}</button>
                    ) : (
                      <button type="button" onClick={() => copy(c.code)} aria-label={`Copy Code ${c.code}`} className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-full border bg-white px-3.5 text-[13px] font-semibold" style={{ borderColor: RULE, color: NAVY }}>
                        {copied === c.code ? <Check className="h-4 w-4 text-[#15803D]" /> : <Copy className="h-4 w-4" />}
                        {copied === c.code ? "Copied" : "Copy Code"}
                      </button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      )}
      {offers.length > 0 && (
        <section aria-label="Automatic offers" className="mt-5 pb-1">
          <h3 className="mb-2 text-[12px] font-bold uppercase tracking-wide" style={{ color: MUTED }}>Automatic Offers</h3>
          <ul className="space-y-3">
            {offers.map((o) => (
              <li key={o.id} className="flex items-start gap-3 rounded-2xl border bg-white p-3.5" style={{ borderColor: RULE }}>
                <Percent className="mt-0.5 h-5 w-5 shrink-0" style={{ color: GOLD }} aria-hidden="true" />
                <div className="min-w-0">
                  <p className="text-[14.5px] font-semibold" style={{ color: NAVY }}>{o.title}</p>
                  <p className="text-[13px] leading-snug" style={{ color: MUTED }}>{o.rule_text}</p>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </Sheet>
  );
}

/** Top-row button (next to wishlist and cart) that opens the sheet. Hidden when there is nothing to show. */
export function OffersButton({ className = "" }: { className?: string }) {
  const { count } = useShopOffers();
  const [open, setOpen] = useState(false);
  if (count === 0) return null;
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} aria-label={`Offers and coupons, ${count} available`} className={`relative flex h-10 w-10 shrink-0 items-center justify-center rounded-[10px] border bg-white transition-colors hover:bg-[#F5F6FA] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#23408E] ${className}`} style={{ borderColor: RULE, color: NAVY }}>
        <BadgePercent className="h-5 w-5" strokeWidth={2} aria-hidden="true" />
        <span className="absolute -right-1 -top-1 flex h-5 min-w-5 items-center justify-center rounded-full px-1 text-[11px] font-bold text-white" style={{ backgroundColor: NAVY }}>{count}</span>
      </button>
      {open && <OffersSheet onClose={() => setOpen(false)} />}
    </>
  );
}
