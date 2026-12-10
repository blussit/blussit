import { Plus } from "lucide-react";
import { ShopProductArt } from "./ShopProductArt";
import { INR } from "../public/landing/shared";
import { useCart } from "../../context/CartContext";
import type { ShopComboPublic } from "../../api/shop";
import { IVORY, MUTED, NAVY, RULE, SERIF } from "./tokens";

/** A bundle: its products, one price, and what the customer saves against buying them separately. */
export function ComboCard({ c }: { c: ShopComboPublic }) {
  const { qtyOf, add, setOpen } = useCart();
  const inCart = qtyOf(c.id, "combo") > 0;
  return (
    <article className="shop-card flex h-full gap-3 p-3">
      <div className="flex w-[116px] shrink-0 items-end justify-center gap-0.5 overflow-hidden rounded-[10px] pb-2" style={{ backgroundColor: c.image ? "#fff" : IVORY }}>
        {c.image ? (
          <img src={c.image} alt={c.title} loading="lazy" decoding="async" className="h-full w-full object-contain" />
        ) : (
          c.items.slice(0, 2).map((i) => <ShopProductArt key={i.product_id} p={{ id: i.product_id, name: i.name, size_label: i.size_label, images: i.image ? [i.image] : [], category: null }} className="h-[84px] w-auto" />)
        )}
      </div>
      <div className="flex min-w-0 flex-1 flex-col">
        <h3 className="line-clamp-2 text-[14px] font-semibold leading-tight" style={{ color: NAVY, fontFamily: SERIF }}>{c.title}</h3>
        <p className="mt-1 line-clamp-2 text-[12px] leading-snug" style={{ color: MUTED }}>{c.items.map((i) => `${i.qty > 1 ? `${i.qty} × ` : ""}${i.name}`).join(" + ")}</p>
        <p className="mt-2 flex flex-wrap items-baseline gap-x-2 leading-none tabular-nums">
          <span className="text-[16px] font-bold" style={{ color: NAVY }}>{INR(c.price)}</span>
          {c.savings > 0 && <><span className="text-[12px] text-[#98A0B3] line-through">{INR(c.regular_total)}</span><span className="text-[12px] font-bold text-[#0E7C50]">Save {INR(c.savings)}</span></>}
        </p>
        <div className="mt-auto pt-2">
          {!c.in_stock ? (
            <p className="flex h-9 items-center justify-center rounded-[10px] bg-[#F5F6FA] text-[12.5px] font-semibold" style={{ color: MUTED }}>Sold Out</p>
          ) : inCart ? (
            <button type="button" onClick={() => setOpen(true)} className="h-9 w-full rounded-[10px] border text-[13px] font-semibold" style={{ borderColor: RULE, color: NAVY }}>In Your Cart, View</button>
          ) : (
            <button type="button" onClick={() => add(c.id, 1, "combo")} className="shop-gold flex h-9 w-full items-center justify-center gap-1.5 rounded-[10px] text-[13px] font-bold"><Plus className="h-3.5 w-3.5" strokeWidth={3} aria-hidden="true" />Add Combo</button>
          )}
        </div>
      </div>
    </article>
  );
}
