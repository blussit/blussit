import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CircleAlert, CircleCheck, MapPin } from "lucide-react";
import { isPincode } from "../../../lib/shopAddress";
import { INR } from "../../public/landing/shared";
import { MUTED, NAVY, RULE } from "../tokens";
import { shopApi, type ShopPublicSettings } from "../../../api/shop";

const KEY = "blussit:shop-pin";
const saved = () => { try { return localStorage.getItem(KEY) ?? ""; } catch { return ""; } };

/** "Can it reach me?" answered on the product page: the pincode is remembered for next time. */
export function DeliveryCheck({ s }: { s?: ShopPublicSettings }) {
  const [typed, setTyped] = useState(saved);
  const [pin, setPin] = useState(saved);
  const { data, isFetching, isError } = useQuery({ queryKey: ["shop-pincode", pin], queryFn: () => shopApi.pincode(pin), enabled: isPincode(pin), staleTime: 600_000, retry: false });
  const check = () => {
    setPin(typed);
    try { localStorage.setItem(KEY, typed); } catch { /* storage blocked */ }
  };
  return (
    <section aria-label="Delivery" className="mt-4">
      <h2 className="flex items-center gap-1.5 text-[14px] font-bold"><MapPin className="h-4 w-4" aria-hidden="true" />Delivery</h2>
      <form className="mt-2 flex max-w-[300px] gap-2" onSubmit={(e) => { e.preventDefault(); if (isPincode(typed)) check(); }}>
        <input aria-label="Delivery pincode" inputMode="numeric" autoComplete="postal-code" placeholder="Enter pincode" value={typed} onChange={(e) => setTyped(e.target.value.replace(/\D/g, "").slice(0, 6))} className="h-9 min-w-0 flex-1 rounded-[10px] border bg-white px-3 text-[13.5px] outline-none focus:shadow-[0_0_0_3px_rgba(35,64,142,0.18)]" style={{ borderColor: RULE, color: NAVY }} />
        <button type="submit" disabled={!isPincode(typed) || isFetching} className="h-9 w-[74px] rounded-[10px] border text-[13px] font-semibold disabled:opacity-50" style={{ borderColor: NAVY, color: NAVY }}>
          {isFetching ? <span className="mx-auto block h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-t-transparent" aria-label="Checking" /> : "Check"}
        </button>
      </form>
      <div className="mt-1.5 min-h-5 text-[13px]" aria-live="polite">
        {isError ? <p style={{ color: MUTED }}>Couldn't check right now. It is confirmed at checkout.</p> : !data || data.pincode !== pin ? null : !data.deliverable ? (
          <p className="flex items-start gap-1.5 text-[#B42318]"><CircleAlert className="mt-px h-4 w-4 shrink-0" aria-hidden="true" />{data.message}</p>
        ) : (
          <p className="flex items-start gap-1.5 text-[#0E7C50]">
            <CircleCheck className="mt-px h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{data.checked ? `We deliver to ${data.city || pin}` : "Delivery is confirmed at checkout"}{data.cod && s?.cod_enabled ? ". Cash on delivery available" : ""}{s ? `. Delivery ${s.shipping_fee > 0 ? INR(s.shipping_fee) : "free"}` : ""}.</span>
          </p>
        )}
      </div>
    </section>
  );
}
