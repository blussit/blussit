import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight } from "lucide-react";
import { ShopProductArt } from "./ShopProductArt";
import { INR } from "../public/landing/shared";
import { shopApi, unitPrice, type ShopProduct } from "../../api/shop";
import { card } from "../customer/ui";

function Mini({ p }: { p: ShopProduct }) {
  const now = unitPrice(p);
  const was = p.offer_price != null ? p.price : p.mrp;
  return (
    <Link to={`/products/${p.slug}`} className="group flex min-w-0 flex-col rounded-xl p-2 transition-colors hover:bg-[#F7FAFF]">
      <span className="flex h-[104px] items-end justify-center rounded-xl bg-[#F5F6FA] px-2 pb-2 pt-3">
        <ShopProductArt p={p} className="h-full w-auto max-w-full transition-transform duration-300 group-hover:-translate-y-0.5" />
      </span>
      <span className="mt-2 line-clamp-2 min-h-[2.5rem] text-[13.5px] font-semibold leading-tight text-[#0F1A3A]">{p.name}</span>
      <span className="mt-0.5 flex items-baseline gap-1.5">
        <b className="text-[15px] text-[#0F1A3A]">{INR(now)}</b>
        {was != null && was > now && <span className="text-[11.5px] text-[#94A3B8] line-through">{INR(was)}</span>}
      </span>
    </Link>
  );
}

/** Home page tile: car-care products, two to a card, swipe sideways for more. Hidden until the shop has products. */
export function ShopHomeTile() {
  const { data } = useQuery({ queryKey: ["shop-home-products"], queryFn: () => shopApi.products({ page_size: 10 }), staleTime: 300_000 });
  const items = (data ?? []).filter((p) => p.in_stock).slice(0, 10);
  if (items.length === 0) return null;
  const pairs: ShopProduct[][] = [];
  for (let i = 0; i < items.length; i += 2) pairs.push(items.slice(i, i + 2));
  return (
    <section aria-label="Car care products">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="font-display text-[18px] font-bold text-[#0F1A3A]">Car Care Products</h2>
        <Link to="/products" className="inline-flex items-center gap-1 text-[13px] font-semibold text-[#0A66F0]">View All <ArrowRight className="h-3.5 w-3.5" /></Link>
      </div>
      <ul className="-mx-4 flex snap-x snap-mandatory gap-3 overflow-x-auto px-4 pb-1 [-ms-overflow-style:none] [scrollbar-width:none] sm:mx-0 sm:px-0 [&::-webkit-scrollbar]:hidden">
        {pairs.map((pair, i) => (
          <li key={i} className={`${card} w-[86%] shrink-0 snap-start p-2 sm:w-[340px]`}>
            <div className="grid grid-cols-2 gap-1">{pair.map((p) => <Mini key={p.id} p={p} />)}</div>
          </li>
        ))}
      </ul>
    </section>
  );
}
