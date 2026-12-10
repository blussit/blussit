import { useState } from "react";
import { Check, Copy, Tag, Truck } from "lucide-react";
import { INR } from "../../public/landing/shared";
import { GOLD, MUTED, NAVY, RULE } from "../tokens";
import type { ShopProduct, ShopPublicSettings } from "../../../api/shop";

/** "Available Offers", right under the price: automatic offers, coupon codes to copy and the free-delivery rule. */
export function Offers({ p, s }: { p: ShopProduct; s?: ShopPublicSettings }) {
  const [all, setAll] = useState(false);
  const [copied, setCopied] = useState("");
  const free = s && s.shipping_fee > 0 && s.free_shipping_above > 0 ? s.free_shipping_above : 0;
  const rows = [
    ...(p.offers_here ?? []).map((o) => ({ key: o.code ?? o.title, icon: Tag, code: o.code, title: o.title, text: o.text })),
    ...(free ? [{ key: "delivery", icon: Truck, code: null, title: "Free Delivery", text: `On orders above ${INR(free)}.` }] : []),
  ];
  if (!rows.length) return null;
  const copy = (code: string) => void navigator.clipboard?.writeText(code).then(() => { setCopied(code); window.setTimeout(() => setCopied(""), 1800); }, () => undefined);
  const shown = all ? rows : rows.slice(0, 3);
  return (
    <section aria-label="Available offers" className="mt-4">
      <h2 className="text-[14px] font-bold">Available Offers</h2>
      <ul className="mt-1.5 space-y-2">
        {shown.map(({ key, icon: Icon, code, title, text }) => (
          <li key={key} className="flex items-start gap-2.5 text-[13px] leading-snug">
            <Icon className="mt-[2px] h-3.5 w-3.5 shrink-0" style={{ color: GOLD }} aria-hidden="true" />
            <p className="min-w-0 flex-1">
              <b>{title}</b> <span style={{ color: MUTED }}>{text}</span>
              {code && (
                <button type="button" onClick={() => copy(code)} aria-label={`Copy code ${code}`} className="ml-1.5 inline-flex items-center gap-1 rounded-md border border-dashed px-1.5 font-mono text-[12px] font-bold" style={{ borderColor: GOLD, color: NAVY }}>
                  {code}{copied === code ? <Check className="h-3 w-3 text-[#0E7C50]" /> : <Copy className="h-3 w-3" />}
                </button>
              )}
            </p>
          </li>
        ))}
      </ul>
      {rows.length > 3 && <button type="button" onClick={() => setAll(!all)} className="mt-1.5 min-h-8 text-[12.5px] font-semibold text-[#23408E]">{all ? "Show Fewer Offers" : `View ${rows.length - 3} More`}</button>}
      <span className="mt-3 block h-px" style={{ backgroundColor: RULE }} aria-hidden="true" />
    </section>
  );
}
