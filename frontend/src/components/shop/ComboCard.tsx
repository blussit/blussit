import { ShoppingBag } from "lucide-react";
import { ShopProductArt } from "./ShopProductArt";
import { INR } from "../public/landing/shared";
import { useCart } from "../../context/CartContext";
import type { ShopComboPublic } from "../../api/shop";
import { GOLD, IVORY, MUTED, NAVY, RULE, SERIF } from "./tokens";

/** A bundle: its products, one price, and what the customer saves against buying them separately. */
export function ComboCard({ c }: { c: ShopComboPublic }) {
  const { qtyOf, add, setOpen } = useCart();
  const inCart = qtyOf(c.id, "combo") > 0;
  return (
    <article className="flex h-full w-[280px] shrink-0 flex-col overflow-hidden rounded-[20px] border bg-white sm:w-auto" style={{ borderColor: RULE }}>
      <div className="flex items-end justify-center gap-1 px-4 pb-3 pt-5" style={{ backgroundColor: IVORY }}>
        {c.image ? (
          <img src={c.image} alt={c.title} loading="lazy" className="h-[120px] w-full object-contain" />
        ) : (
          c.items.slice(0, 3).map((i) => <ShopProductArt key={i.product_id} p={{ id: i.product_id, name: i.name, size_label: i.size_label, images: i.image ? [i.image] : [], category: null }} className="h-[110px] w-auto" />)
        )}
      </div>
      <div className="flex flex-1 flex-col border-t p-4" style={{ borderColor: RULE }}>
        <h3 className="text-[19px] font-semibold leading-tight" style={{ color: NAVY, fontFamily: SERIF }}>{c.title}</h3>
        <p className="mt-1 line-clamp-2 text-[12.5px]" style={{ color: MUTED }}>{c.items.map((i) => `${i.qty > 1 ? `${i.qty} × ` : ""}${i.name}`).join(" + ")}</p>
        <p className="mt-2.5 flex flex-wrap items-baseline gap-x-2 leading-none">
          <span className="text-[20px] font-bold" style={{ color: NAVY }}>{INR(c.price)}</span>
          {c.savings > 0 && <><span className="text-[12.5px] font-medium text-[#94A3B8] line-through">{INR(c.regular_total)}</span><span className="text-[11.5px] font-bold text-[#15803D]">Save {INR(c.savings)}</span></>}
        </p>
        <div className="mt-auto pt-3.5">
          {!c.in_stock ? (
            <button type="button" disabled className="h-10 w-full rounded-full border text-[13px] font-semibold opacity-60" style={{ borderColor: RULE, color: MUTED }}>Currently Unavailable</button>
          ) : inCart ? (
            <button type="button" onClick={() => setOpen(true)} className="h-10 w-full rounded-full border text-[13.5px] font-semibold" style={{ borderColor: GOLD, color: NAVY }}>In Your Cart · View</button>
          ) : (
            <button type="button" onClick={() => add(c.id, 1, "combo")} className="btn-gold flex h-10 w-full items-center justify-center gap-2 rounded-full text-[13.5px] font-bold" style={{ color: NAVY }}>
              <ShoppingBag className="h-4 w-4" strokeWidth={2.3} aria-hidden="true" />Add Combo
            </button>
          )}
        </div>
      </div>
    </article>
  );
}
