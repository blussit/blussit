import { Banknote, Repeat, RotateCcw, ShieldCheck } from "lucide-react";
import { MUTED, NAVY, RULE } from "../tokens";
import type { ShopProduct, ShopPublicSettings } from "../../../api/shop";

const days = (n: number, what: string) => `${n} Day${n === 1 ? "" : "s"} ${what}`;

/** Return, replacement and payment terms at a glance. A return or replacement is shown only when the admin has set it. */
export function ServiceStrip({ p, s }: { p: ShopProduct; s?: ShopPublicSettings }) {
  const items = [
    ...(p.return_days != null ? [{ icon: RotateCcw, text: p.return_days > 0 ? days(p.return_days, "Return") : "Not Returnable" }] : []),
    ...(p.replace_days ? [{ icon: Repeat, text: days(p.replace_days, "Replacement") }] : []),
    ...(s?.cod_enabled && p.cod_allowed ? [{ icon: Banknote, text: "Cash On Delivery" }] : []),
    { icon: ShieldCheck, text: "Secure Payment" },
  ];
  return (
    <ul className="mt-4 flex flex-wrap border-t pt-3" style={{ borderColor: RULE }} aria-label="Returns and payment">
      {items.map(({ icon: Icon, text }) => (
        <li key={text} className="flex w-1/2 items-center gap-2 py-1.5 text-[12.5px] font-semibold sm:w-auto sm:pr-6" style={{ color: NAVY }}>
          <Icon className="h-4 w-4 shrink-0" style={{ color: MUTED }} aria-hidden="true" />{text}
        </li>
      ))}
    </ul>
  );
}
