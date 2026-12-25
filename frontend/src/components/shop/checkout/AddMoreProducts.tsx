import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Plus, Search } from "lucide-react";
import { ShopProductArt } from "../ShopProductArt";
import { Stepper } from "../ProductCard";
import { INR } from "../../public/landing/shared";
import { useCart } from "../../../context/CartContext";
import { IVORY, MUTED, NAVY, RULE } from "../tokens";
import { shopApi, unitPrice, type ShopProduct } from "../../../api/shop";

/** Everything that can be added, in-stock first and what is not in the cart yet ahead of what is. The order is fixed
 *  when the list loads, so a row never jumps away just as it is tapped. */
function useSuggestions() {
  const { lines } = useCart();
  const { data = [], isLoading } = useQuery({ queryKey: ["shop-products"], queryFn: shopApi.allProducts, staleTime: 60_000 });
  const [startedWith] = useState(() => new Set(lines.map((l) => l.id)));
  const list = useMemo(() => {
    const rank = (p: ShopProduct) => (p.in_stock ? 0 : 4) + (startedWith.has(p.id) ? 2 : 0) + (p.is_featured ? 0 : 1);
    return [...data].sort((a, b) => rank(a) - rank(b));
  }, [data, startedWith]);
  return { list, isLoading };
}

function Price({ p }: { p: ShopProduct }) {
  const now = unitPrice(p);
  const was = p.offer_price != null ? Math.max(p.price, p.mrp ?? 0) : p.mrp;
  return (
    <span className="flex flex-wrap items-baseline gap-x-1.5 leading-none">
      <b className="text-[14px]">{INR(now)}</b>
      {was != null && was > now && <span className="text-[12px] text-[#94A3B8] line-through">{INR(was)}</span>}
    </span>
  );
}

function AddControl({ p, wide }: { p: ShopProduct; wide?: boolean }) {
  const { qtyOf, add, setQty } = useCart();
  const qty = qtyOf(p.id);
  if (!p.in_stock) return <span className="text-[12px] font-semibold" style={{ color: MUTED }}>Sold Out</span>;
  if (qty > 0) return <Stepper qty={qty} onChange={(n) => setQty(p.id, n)} size="sm" />;
  return (
    <button type="button" onClick={() => add(p.id)} aria-label={`Add ${p.name} ${p.size_label}`} className={`flex h-9 items-center justify-center gap-1 rounded-full border-2 px-3.5 text-[13px] font-bold transition-colors hover:bg-[#F5F6FA] ${wide ? "w-full" : ""}`} style={{ borderColor: NAVY, color: NAVY }}>
      <Plus className="h-3.5 w-3.5" strokeWidth={3} aria-hidden="true" />Add
    </button>
  );
}

/** Desktop side panel: the whole shop, searchable, without leaving checkout. */
export function ProductPanel() {
  const { list, isLoading } = useSuggestions();
  const [q, setQ] = useState("");
  const term = q.trim().toLowerCase();
  const shown = term ? list.filter((p) => `${p.name} ${p.size_label} ${p.category?.name ?? ""}`.toLowerCase().includes(term)) : list;
  return (
    <section aria-label="Add products" className="flex max-h-[calc(100dvh-6.5rem)] flex-col overflow-hidden rounded-[20px] border bg-white" style={{ borderColor: RULE }}>
      <div className="border-b p-4" style={{ borderColor: RULE }}>
        <h2 className="text-[15px] font-bold">Add More Products</h2>
        <div className="relative mt-2.5">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2" style={{ color: MUTED }} aria-hidden="true" />
          <input aria-label="Search products" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search" className="h-10 w-full rounded-xl border bg-white pl-9 pr-3 text-[14px] outline-none focus:shadow-[0_0_0_3px_rgba(35,64,142,0.22)]" style={{ borderColor: RULE }} />
        </div>
      </div>
      <ul className="min-h-0 flex-1 divide-y overflow-y-auto px-4" style={{ borderColor: RULE }}>
        {shown.map((p) => (
          <li key={p.id} className="flex gap-3 py-3" style={{ borderColor: RULE }}>
            <Link to={`/products/${p.slug}`} tabIndex={-1} aria-hidden="true" className="flex h-[68px] w-[56px] shrink-0 items-end justify-center rounded-xl pb-1" style={{ backgroundColor: IVORY }}><ShopProductArt p={p} className="h-[56px] w-auto max-w-full" /></Link>
            <div className="min-w-0 flex-1">
              <Link to={`/products/${p.slug}`} className="block rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#23408E]">
                <span className="line-clamp-2 text-[13.5px] font-semibold leading-tight underline-offset-4 hover:underline">{p.name}</span>
                <span className="block text-[12px]" style={{ color: MUTED }}>{p.size_label}</span>
              </Link>
              <div className="mt-1.5 flex items-center justify-between gap-2"><Price p={p} /><AddControl p={p} /></div>
            </div>
          </li>
        ))}
        {!shown.length && <li className="py-8 text-center text-[13px]" style={{ color: MUTED }}>{isLoading ? "Loading" : "Nothing matches that search."}</li>}
      </ul>
    </section>
  );
}

/** Phone and tablet: the same suggestions as a row to swipe. */
export function ProductStrip() {
  const { list } = useSuggestions();
  if (!list.length) return null;
  return (
    <section aria-label="Add products" className="rounded-[20px] border bg-white p-4" style={{ borderColor: RULE }}>
      <h2 className="text-[15px] font-bold">Add More Products</h2>
      <ul className="hide-scrollbar -mx-4 mt-3 flex snap-x scroll-px-4 gap-3 overflow-x-auto px-4 pb-1">
        {list.slice(0, 12).map((p) => (
          <li key={p.id} className="flex w-[138px] shrink-0 snap-start flex-col rounded-2xl border p-2.5" style={{ borderColor: RULE }}>
            <Link to={`/products/${p.slug}`} className="block rounded-xl focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#23408E]">
              <span className="flex h-[92px] items-end justify-center rounded-xl pb-1.5" style={{ backgroundColor: IVORY }}><ShopProductArt p={p} className="h-[76px] w-auto max-w-full" /></span>
              <span className="mt-2 line-clamp-2 text-[13px] font-semibold leading-tight">{p.name}</span>
              <span className="block text-[11.5px]" style={{ color: MUTED }}>{p.size_label}</span>
            </Link>
            <div className="mt-auto pt-1.5"><Price p={p} /></div>
            <div className="mt-2 flex justify-center"><AddControl p={p} wide /></div>
          </li>
        ))}
      </ul>
    </section>
  );
}
