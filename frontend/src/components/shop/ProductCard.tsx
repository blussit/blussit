import { memo } from "react";
import { Link } from "react-router-dom";
import { Minus, Plus, Star } from "lucide-react";
import { ProductStage } from "./ProductStage";
import { WishlistHeart } from "./WishlistHeart";
import { INR } from "../public/landing/shared";
import { useCart, MAX_QTY } from "../../context/CartContext";
import type { ShopProduct } from "../../api/shop";
import { GOLD, MUTED, NAVY, RULE, SERIF } from "./tokens";

export function Stepper({ qty, onChange, size = "md" }: { qty: number; onChange: (q: number) => void; size?: "sm" | "md" }) {
  const d = size === "sm" ? "h-8 w-8" : "h-11 w-11";
  const btn = `${d} flex items-center justify-center rounded-lg transition-colors hover:bg-[#EEF1F8] disabled:opacity-40 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#23408E]`;
  return (
    <div className="inline-flex items-center rounded-[10px] border bg-white" style={{ borderColor: NAVY, color: NAVY }}>
      <button type="button" aria-label="Decrease quantity" onClick={() => onChange(qty - 1)} className={btn}><Minus className="h-3.5 w-3.5" strokeWidth={2.6} /></button>
      <span className="min-w-6 text-center text-[13.5px] font-bold tabular-nums" aria-live="polite">{qty}</span>
      <button type="button" aria-label="Increase quantity" disabled={qty >= MAX_QTY} onClick={() => onChange(qty + 1)} className={btn}><Plus className="h-3.5 w-3.5" strokeWidth={2.6} /></button>
    </div>
  );
}

export const priceOf = (p: ShopProduct) => {
  const now = p.offer_price ?? p.price;
  const was = p.offer_price != null ? Math.max(p.price, p.mrp ?? 0) : p.mrp;
  return { now, was: was != null && was > now ? was : null, off: was != null && was > now ? Math.round(((was - now) / was) * 100) : 0 };
};

/** The corner badge. A percentage must agree with the price line (off the original price), so an offer's own label is
 *  used only when it is a name such as "Launch Offer". */
export const badgeOf = (p: ShopProduct) => {
  const { off } = priceOf(p);
  return p.offer_label && !p.offer_label.includes("%") ? p.offer_label : off > 0 ? `${off}% Off` : p.offer_label;
};

export function PriceBlock({ p, big }: { p: ShopProduct; big?: boolean }) {
  const { now, was, off } = priceOf(p);
  return (
    <p className={`flex items-baseline leading-none tabular-nums ${big ? "flex-wrap gap-x-2" : "gap-x-1.5 overflow-hidden whitespace-nowrap max-[359px]:flex-wrap max-[359px]:gap-y-1"}`}>
      <span className={`font-bold ${big ? "text-[30px]" : "text-[15px] sm:text-[16px]"}`} style={{ color: NAVY }}>{INR(now)}</span>
      {was != null && (
        <>
          <span className={`${big ? "text-[15px]" : "text-[11px] sm:text-[12px]"} font-medium text-[#98A0B3] line-through`}>{INR(was)}</span>
          <span className={`${big ? "text-[15px]" : "text-[11px] sm:text-[12px]"} font-bold text-[#0E7C50]`}>{off}% Off</span>
        </>
      )}
    </p>
  );
}

/** Only this part listens to the cart, so adding one product does not redraw every card on the page. */
function CardAction({ p }: { p: ShopProduct }) {
  const { qtyOf, add, setQty, setOpen } = useCart();
  const qty = qtyOf(p.id);
  if (!p.in_stock) return <p className="flex h-9 items-center justify-center rounded-[10px] bg-[#F5F6FA] text-[12.5px] font-semibold" style={{ color: MUTED }}>Sold Out</p>;
  if (qty > 0) {
    return (
      <div className="shop-pop flex h-9 items-center justify-between gap-2">
        <Stepper qty={qty} onChange={(q) => setQty(p.id, q)} size="sm" />
        <button type="button" onClick={() => setOpen(true)} className="text-[12.5px] font-semibold underline underline-offset-4" style={{ color: NAVY }}>View Cart</button>
      </div>
    );
  }
  return (
    <button type="button" onClick={() => add(p.id)} className="shop-gold flex h-9 w-full items-center justify-center gap-1.5 rounded-[10px] text-[13px] font-bold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#23408E]">
      <Plus className="h-3.5 w-3.5" strokeWidth={3} aria-hidden="true" />Add To Cart
    </button>
  );
}

/** Every card is the same shape: photo, two lines for the name, size and rating on one line, price, action. */
export const ProductCard = memo(function ProductCard({ p }: { p: ShopProduct }) {
  const badge = badgeOf(p);
  return (
    <article className="shop-card flex h-full flex-col">
      <div className="relative overflow-hidden rounded-t-[13px]">
        <Link to={`/products/${p.slug}`} aria-label={`${p.name}, ${p.size_label}`} className="block focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-[#23408E]">
          <ProductStage p={p} />
        </Link>
        <span className="shop-baseline absolute inset-x-5 bottom-0 h-[2px]" style={{ backgroundColor: GOLD }} aria-hidden="true" />
        {badge && p.in_stock && <span className="absolute left-2 top-2 rounded-md px-1.5 py-0.5 text-[10.5px] font-bold text-white sm:left-2.5 sm:top-2.5 sm:text-[11px]" style={{ backgroundColor: NAVY }}>{badge}</span>}
        <WishlistHeart productId={p.id} className="absolute right-2 top-2 !h-8 !w-8" />
      </div>
      <div className="flex flex-1 flex-col border-t px-2.5 pb-2.5 pt-2 sm:px-3 sm:pb-3" style={{ borderColor: RULE }}>
        <Link to={`/products/${p.slug}`} className="focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#23408E]">
          <h3 className="line-clamp-2 min-h-[2.5em] text-[14px] font-semibold leading-[1.25]" style={{ color: NAVY, fontFamily: SERIF }}>{p.name}</h3>
        </Link>
        <p className="mt-1 flex h-4 items-center justify-between gap-2 text-[12px]" style={{ color: MUTED }}>
          <span className="truncate">{p.size_label}{p.in_stock && p.low_stock != null && <span className="font-semibold text-[#A8620A]">{p.size_label ? ", " : ""}{p.low_stock} left</span>}</span>
          {p.rating_count > 0 && <span className="flex shrink-0 items-center gap-1 font-semibold" style={{ color: NAVY }}><Star className="h-3 w-3" style={{ fill: GOLD, color: GOLD }} aria-hidden="true" />{p.rating_avg.toFixed(1)}</span>}
        </p>
        <div className="mt-2"><PriceBlock p={p} /></div>
        <div className="mt-auto pt-2.5"><CardAction p={p} /></div>
      </div>
    </article>
  );
});

export function CardSkeleton() {
  return (
    <div className="shop-panel overflow-hidden !rounded-[14px]" aria-hidden="true">
      <div className="shop-skeleton aspect-square w-full !rounded-none" />
      <div className="space-y-2.5 p-3">
        <div className="shop-skeleton h-4 w-4/5" />
        <div className="shop-skeleton h-3 w-2/5" />
        <div className="shop-skeleton h-4 w-3/5" />
        <div className="shop-skeleton h-9 w-full" />
      </div>
    </div>
  );
}

/** The one product grid used across the shop: 2 across on a phone up to 5 on a wide screen. */
export const GRID = "grid grid-cols-2 gap-2.5 sm:grid-cols-3 sm:gap-4 lg:grid-cols-4 xl:grid-cols-5";
