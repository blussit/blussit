import { Link } from "react-router-dom";
import { Minus, Plus, ShoppingBag } from "lucide-react";
import { ProductArt } from "../public/ProductArt";
import { INR } from "../public/landing/shared";
import { useCart, MAX_QTY } from "../../context/CartContext";
import type { Product } from "../../data/products";
import { GOLD, IVORY, MUTED, NAVY, RULE, SERIF } from "./tokens";

export function Stepper({ qty, onChange, size = "md" }: { qty: number; onChange: (q: number) => void; size?: "sm" | "md" }) {
  const d = size === "sm" ? "h-8 w-8" : "h-10 w-10";
  return (
    <div className="inline-flex items-center rounded-full border" style={{ borderColor: GOLD }}>
      <button type="button" aria-label="Decrease quantity" onClick={() => onChange(qty - 1)} className={`${d} flex items-center justify-center rounded-full transition-colors hover:bg-[#FAF6EC] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#B8902B]`} style={{ color: NAVY }}>
        <Minus className="h-4 w-4" strokeWidth={2.4} />
      </button>
      <span className="min-w-6 text-center text-[14px] font-bold tabular-nums" style={{ color: NAVY }} aria-live="polite">
        {qty}
      </span>
      <button type="button" aria-label="Increase quantity" disabled={qty >= MAX_QTY} onClick={() => onChange(qty + 1)} className={`${d} flex items-center justify-center rounded-full transition-colors hover:bg-[#FAF6EC] disabled:opacity-40 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#B8902B]`} style={{ color: NAVY }}>
        <Plus className="h-4 w-4" strokeWidth={2.4} />
      </button>
    </div>
  );
}

export function PriceBlock({ p, big }: { p: Product; big?: boolean }) {
  return (
    <p className="flex flex-wrap items-baseline gap-x-2 leading-none">
      <span className={`font-bold ${big ? "text-[28px]" : "text-[18px] sm:text-[20px]"}`} style={{ color: NAVY }}>
        {INR(p.price)}
      </span>
      {p.mrp != null && p.mrp > p.price && (
        <>
          <span className={`${big ? "text-[15px]" : "text-[12.5px]"} font-medium text-[#94A3B8] line-through`}>{INR(p.mrp)}</span>
          <span className={`${big ? "text-[13px]" : "text-[11.5px]"} font-bold text-[#15803D]`}>{Math.round(((p.mrp - p.price) / p.mrp) * 100)}% Off</span>
        </>
      )}
    </p>
  );
}

export function ProductCard({ p }: { p: Product }) {
  const { qtyOf, add, setQty, setOpen } = useCart();
  const qty = qtyOf(p.id);
  return (
    <article className="group flex h-full flex-col overflow-hidden rounded-[20px] border bg-white transition-shadow duration-300 hover:shadow-[0_18px_40px_rgba(14,26,51,0.10)]" style={{ borderColor: RULE }}>
      <Link to={`/products/${p.id}`} className="block" aria-label={`${p.name}, ${p.size}`}>
        <div className="relative flex items-end justify-center px-4 pb-4 pt-8 sm:pt-10" style={{ backgroundColor: IVORY }}>
          {!p.inStock && <span className="absolute left-3 top-3 rounded-full bg-white px-2.5 py-1 text-[11px] font-bold text-[#B42318] shadow-sm">Out Of Stock</span>}
          <ProductArt product={p} className="h-[140px] w-auto transition-transform duration-500 group-hover:-translate-y-1 sm:h-[190px]" />
        </div>
      </Link>
      <div className="flex flex-1 flex-col border-t p-3.5 sm:p-5" style={{ borderColor: RULE }}>
        <Link to={`/products/${p.id}`} className="focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#B8902B]">
          <h2 className="text-[19px] font-semibold leading-tight sm:text-[22px]" style={{ color: NAVY, fontFamily: SERIF }}>
            {p.name}
          </h2>
        </Link>
        <p className="mt-0.5 text-[12.5px] sm:text-[13.5px]" style={{ color: MUTED }}>
          {p.size}
        </p>
        <div className="mt-2.5">
          <PriceBlock p={p} />
        </div>
        <div className="mt-auto pt-3.5">
          {!p.inStock ? (
            <button type="button" disabled className="h-10 w-full rounded-full border text-[13px] font-semibold opacity-60" style={{ borderColor: RULE, color: MUTED }}>
              Currently Unavailable
            </button>
          ) : qty > 0 ? (
            <div className="flex items-center justify-between gap-2">
              <Stepper qty={qty} onChange={(q) => setQty(p.id, q)} size="sm" />
              <button type="button" onClick={() => setOpen(true)} className="text-[12.5px] font-semibold underline underline-offset-4" style={{ color: NAVY }}>
                View Cart
              </button>
            </div>
          ) : (
            <button type="button" onClick={() => add(p.id)} className="btn-gold flex h-10 w-full items-center justify-center gap-2 rounded-full text-[13.5px] font-bold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0]" style={{ color: NAVY }}>
              <ShoppingBag className="h-4 w-4" strokeWidth={2.3} aria-hidden="true" />
              Add To Cart
            </button>
          )}
        </div>
      </div>
    </article>
  );
}
