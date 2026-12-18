import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight } from "lucide-react";
import { shopApi, unitPrice, type ShopProduct } from "../../../api/shop";
import { ShopProductArt } from "../../shop/ShopProductArt";
import { badgeOf } from "../../shop/ProductCard";
import { ProductScene } from "../ProductArt";
import { INR } from "./shared";
import { shopReadable, useShopState } from "../../../hooks/useShopState";

const SHOWN = 8;
/** Phones swipe the row (two cards and a peek); tablets show one row of four, desktops one row of six. */
const ROW =
  "-mx-5 flex snap-x snap-mandatory scroll-px-5 gap-3 overflow-x-auto px-5 [-ms-overflow-style:none] [scrollbar-width:none] md:mx-0 md:grid md:grid-cols-4 md:gap-3 md:overflow-visible md:px-0 lg:grid-cols-6 [&::-webkit-scrollbar]:hidden";
const CELL = "w-[138px] shrink-0 snap-start md:w-auto";

/** Featured first, then the ones with a real photo, so the shelf opens on its best. */
const rank = (p: ShopProduct) => (p.is_featured ? 2 : 0) + (p.images.length ? 1 : 0);

function ProductCard({ p }: { p: ShopProduct }) {
  const now = unitPrice(p);
  const was = p.offer_price != null ? p.price : p.mrp;
  const onOffer = was != null && was > now;
  // Same figure as the shop's own cards (badgeOf rounds off the actual saving, never an
  // admin-typed label that could drift from the price line next to it).
  const badge = onOffer ? badgeOf(p) : null;
  return (
    <Link
      to={`/products/${p.slug}`}
      className="group flex h-full flex-col rounded-2xl bg-white p-2 text-[#0E1A33] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
    >
      <span className="relative flex h-[140px] items-end justify-center overflow-hidden rounded-xl bg-[#F1F4F9] p-3 md:h-[128px]">
        {badge && <span className="absolute left-1.5 top-1.5 rounded-md bg-[#0E1A33] px-1.5 py-0.5 text-[10px] font-bold text-white">{badge}</span>}
        <ShopProductArt p={p} className="h-full w-full object-contain transition-transform duration-300 group-hover:-translate-y-1" />
      </span>
      <span className="flex flex-1 flex-col px-1.5 pb-1 pt-2.5">
        <span className="line-clamp-2 min-h-[2.6em] text-[13.5px] font-semibold leading-[1.3]">{p.name}</span>
        <span className="mt-1.5 flex flex-wrap items-baseline gap-x-1.5">
          <b className="font-display text-[17px]">{INR(now)}</b>
          {onOffer && <span className="text-[12px] text-[#7C879B] line-through">{INR(was)}</span>}
        </span>
      </span>
    </Link>
  );
}

/**
 * Below the services: the car-care shop, set apart on a navy shelf with the real products and
 * their prices. Products without a photo show the drawn bottle until the admin uploads one.
 */
export function ProductsBand() {
  const state = useShopState();
  const { data, isPending, isError, refetch } = useQuery({ queryKey: ["shop-home-products"], queryFn: () => shopApi.products({ page_size: 10 }), staleTime: 300_000, enabled: shopReadable(state) });
  const items = (data ?? []).filter((p) => p.in_stock).sort((a, b) => rank(b) - rank(a)).slice(0, SHOWN);
  // A wide screen keeps to one full row; a phone can swipe through all of them.
  const hideOnDesktop = (i: number) => (i >= 6 ? "md:hidden" : i >= 4 ? "md:hidden lg:block" : "");

  // Offline: one quiet line in the same panel — no products, no dead-end link.
  if (state === "closed") {
    return (
      <section id="products" className="bg-white pt-10 md:pt-14">
        <div className="container-page">
          <div className="rounded-[28px] bg-[#0E1A33] px-5 py-6 text-white md:px-6">
            <h2 className="font-display text-[24px] font-extrabold leading-tight tracking-[-0.01em] md:text-[26px]">Car Care Products</h2>
            <p className="mt-1.5 text-[14px] leading-snug text-[#B9C4D9] md:text-[14.5px]">Coming Soon</p>
          </div>
        </div>
      </section>
    );
  }

  return (
    <section id="products" className="bg-white pt-10 md:pt-14">
      <div className="container-page">
        <div className="overflow-hidden rounded-[28px] bg-[#0E1A33] px-5 py-6 text-white md:px-6">
          <div className="flex items-end justify-between gap-6">
            <div className="min-w-0">
              <h2 className="font-display text-[24px] font-extrabold leading-tight tracking-[-0.01em] md:text-[26px]">Car Care Products</h2>
              <p className="mt-1.5 max-w-[46ch] text-[14px] leading-snug text-[#B9C4D9] md:text-[14.5px]">Order Online, All Over India</p>
            </div>
            <Link to="/products" className="btn-gold hidden h-11 shrink-0 items-center gap-2 rounded-full px-6 text-[14px] font-bold text-[#0E1A33] md:inline-flex">
              Shop All Products
              <ArrowRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
            </Link>
          </div>

          <div className="mt-5">
            {isPending ? (
              <div className={ROW} aria-hidden="true">
                {[0, 1, 2, 3, 4, 5].map((i) => (
                  <div key={i} className={`${CELL} ${hideOnDesktop(i)} h-[226px] animate-pulse rounded-2xl bg-white/10`} />
                ))}
              </div>
            ) : isError ? (
              // Distinct from "the shop genuinely has nothing in stock" below — a failed
              // fetch used to fall through to that same empty-shelf picture, which read as
              // a broken homepage rather than what it actually was (the API unreachable).
              <div className="rounded-2xl bg-white px-4 py-8 text-center">
                <p className="text-[14px] font-semibold text-[#0E1A33]">Couldn't load products right now.</p>
                <button type="button" onClick={() => refetch()} className="mt-3 text-[13.5px] font-semibold text-[#0A66F0] underline underline-offset-4">
                  Try Again
                </button>
              </div>
            ) : items.length ? (
              <ul className={ROW}>
                {items.map((p, i) => (
                  <li key={p.id} className={`${CELL} ${hideOnDesktop(i)}`}>
                    <ProductCard p={p} />
                  </li>
                ))}
              </ul>
            ) : (
              <div className="rounded-2xl bg-white px-4 py-3">
                <ProductScene className="mx-auto block h-auto w-full max-w-[380px]" />
              </div>
            )}
          </div>

          <Link to="/products" className="btn-gold mt-5 flex h-12 w-full items-center justify-center gap-2 rounded-full text-[15px] font-bold text-[#0E1A33] md:hidden">
            Shop All Products
            <ArrowRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
          </Link>
        </div>
      </div>
    </section>
  );
}
