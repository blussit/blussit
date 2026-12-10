import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { MessageCircle, Search, SlidersHorizontal, X } from "lucide-react";
import { ShopFrame, useInApp } from "../../components/shop/ShopFrame";
import { WishlistButton } from "../../components/shop/WishlistButton";
import { OffersButton } from "../../components/shop/OffersSheet";
import { openBlussitWhatsApp } from "../../components/public/WhatsAppFloatingButton";
import { ProductCard } from "../../components/shop/ProductCard";
import { ShopHero } from "../../components/shop/ShopHero";
import { CartDrawer } from "../../components/shop/CartDrawer";
import { CartButton } from "../../components/shop/CartButton";
import { FilterSheet } from "../../components/shop/FilterSheet";
import { GOLD, IVORY, MUTED, NAVY, RULE, SERIF } from "../../components/shop/tokens";
import { shopApi } from "../../api/shop";
import { ComboCard } from "../../components/shop/ComboCard";
import { DEFAULT_FILTERS, activeFilterCount, filterProducts, type ShopFilters } from "../../lib/shop";

/** /products - the Blussit shop: hero slides, search, category chips, filters, product grid, cart. */
export default function ProductsPage() {
  const inApp = useInApp();
  const [params, setParams] = useSearchParams();
  const [filters, setFilters] = useState<ShopFilters>({ ...DEFAULT_FILTERS, q: params.get("q") ?? "", category: params.get("cat") ?? "all" });
  const [filtersOpen, setFiltersOpen] = useState(false);

  // Keep the address bar shareable: ?q=polish&cat=polish
  useEffect(() => {
    const next = new URLSearchParams();
    if (filters.q.trim()) next.set("q", filters.q.trim());
    if (filters.category !== "all") next.set("cat", filters.category);
    setParams(next, { replace: true });
  }, [filters.q, filters.category, setParams]);

  const productsQ = useQuery({ queryKey: ["shop-products"], queryFn: shopApi.allProducts, staleTime: 60_000 });
  const { data: categories = [] } = useQuery({ queryKey: ["shop-categories-public"], queryFn: shopApi.categories, staleTime: 300_000 });
  const { data: collections = [] } = useQuery({ queryKey: ["shop-collections-home"], queryFn: () => shopApi.collections(true), staleTime: 300_000 });
  const { data: combos = [] } = useQuery({ queryKey: ["shop-combos"], queryFn: shopApi.combos, staleTime: 300_000 });
  const data = productsQ.data ?? [];
  const shown = useMemo(() => filterProducts(data, filters), [data, filters]);
  const nActive = activeFilterCount(filters);
  const searching = filters.q.trim().length > 0 || filters.category !== "all" || nActive > 0;
  const pickQuery = (q: string) => {
    setFilters((f) => ({ ...f, q, category: "all" }));
    document.getElementById("shop-grid")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <ShopFrame seo={{ path: "/products", crumbs: [{ label: "Products", path: "/products" }] }}>
      <div className={inApp ? "pb-6" : "container-page pb-16 pt-4 md:pt-6"}>
        {/* Search + cart */}
        <div className="flex items-center gap-2.5">
          <label className="relative min-w-0 flex-1">
            <span className="sr-only">Search products</span>
            <Search className="pointer-events-none absolute left-4 top-1/2 h-[18px] w-[18px] -translate-y-1/2" style={{ color: MUTED }} aria-hidden="true" />
            <input
              type="search"
              value={filters.q}
              onChange={(e) => setFilters((f) => ({ ...f, q: e.target.value }))}
              className={`h-12 w-full rounded-full border bg-white pl-11 text-[15px] outline-none transition-shadow focus:shadow-[0_0_0_3px_rgba(184,144,43,0.25)] ${filters.q ? "pr-11" : "pr-4"}`}
              style={{ borderColor: RULE, color: NAVY }}
            />
            {!filters.q && <span className="pointer-events-none absolute left-11 top-1/2 -translate-y-1/2 truncate text-[15px] text-[#94A3B8]" aria-hidden="true"><span className="sm:hidden">Search</span><span className="hidden sm:inline">Search Products</span></span>}
            {filters.q && (
              <button type="button" aria-label="Clear search" onClick={() => setFilters((f) => ({ ...f, q: "" }))} className="absolute right-2.5 top-1/2 flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded-full text-[#5F6878] hover:bg-[#F1F5FA]">
                <X className="h-4 w-4" />
              </button>
            )}
          </label>
          <OffersButton />
          <WishlistButton />
          <CartButton />
        </div>

        {/* Hero */}
        <div className="mt-4 md:mt-5">
          <ShopHero onPick={pickQuery} />
        </div>

        {!searching && collections.map((c) => (
          <section key={c.id} className="pt-9 md:pt-12" aria-label={c.title}>
            <h2 className="text-[24px] font-semibold md:text-[32px]" style={{ color: NAVY, fontFamily: SERIF }}>{c.title}</h2>
            {c.description && <p className="mt-1 text-[14px]" style={{ color: MUTED }}>{c.description}</p>}
            <ul className="-mx-4 mt-4 flex snap-x gap-3 overflow-x-auto px-4 pb-2 [-ms-overflow-style:none] [scrollbar-width:none] md:mx-0 md:grid md:grid-cols-3 md:gap-5 md:overflow-visible md:px-0 lg:grid-cols-4 [&::-webkit-scrollbar]:hidden">
              {c.products.slice(0, 8).map((p) => <li key={p.id} className="w-[210px] shrink-0 snap-start md:w-auto"><ProductCard p={p} /></li>)}
            </ul>
          </section>
        ))}
        {!searching && combos.length > 0 && (
          <section className="pt-9 md:pt-12" aria-label="Combos">
            <h2 className="text-[24px] font-semibold md:text-[32px]" style={{ color: NAVY, fontFamily: SERIF }}>Combos</h2>
            <p className="mt-1 text-[14px]" style={{ color: MUTED }}>Products bundled at one price.</p>
            <ul className="-mx-4 mt-4 flex snap-x gap-3 overflow-x-auto px-4 pb-2 [-ms-overflow-style:none] [scrollbar-width:none] md:mx-0 md:grid md:grid-cols-3 md:gap-5 md:overflow-visible md:px-0 [&::-webkit-scrollbar]:hidden">
              {combos.map((c) => <li key={c.id} className="snap-start md:w-auto"><ComboCard c={c} /></li>)}
            </ul>
          </section>
        )}

        {/* Title + filters */}
        <div id="shop-grid" className="scroll-mt-24 pt-9 md:pt-12">
          <div className="flex items-end justify-between gap-3">
            <div>
              <h1 className="text-[27px] font-semibold leading-none tracking-[-0.01em] sm:text-[32px] md:text-[44px]" style={{ color: NAVY, fontFamily: SERIF }}>
                Car Care Products
              </h1>
              <span className="mt-3 block h-px w-14" style={{ backgroundColor: GOLD }} aria-hidden="true" />
            </div>
            <button type="button" onClick={() => setFiltersOpen(true)} className="relative inline-flex h-11 shrink-0 items-center gap-2 rounded-full border bg-white px-4 text-[14px] font-semibold transition-colors hover:bg-[#FAF6EC] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#B8902B]" style={{ borderColor: GOLD, color: NAVY }}>
              <SlidersHorizontal className="h-4 w-4" strokeWidth={2.2} aria-hidden="true" />
              Filters
              {nActive > 0 && (
                <span className="flex h-5 min-w-5 items-center justify-center rounded-full px-1 text-[11px] font-bold text-white" style={{ backgroundColor: NAVY }}>
                  {nActive}
                </span>
              )}
            </button>
          </div>

          {/* Category chips */}
          <div className="-mx-4 mt-5 overflow-x-auto px-4 [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden md:mx-0 md:px-0" role="tablist" aria-label="Categories">
            <div className="flex w-max gap-2 md:w-auto md:flex-wrap">
              {[{ slug: "all", name: "All Products" }, ...categories].map((c) => {
                const on = filters.category === c.slug;
                return (
                  <button key={c.slug} type="button" role="tab" aria-selected={on} onClick={() => setFilters((f) => ({ ...f, category: c.slug }))} className="inline-flex min-h-10 items-center whitespace-nowrap rounded-full border px-4 text-[13.5px] font-semibold transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#B8902B]" style={on ? { backgroundColor: NAVY, borderColor: NAVY, color: "#fff" } : { borderColor: RULE, color: NAVY, backgroundColor: "#fff" }}>
                    {c.name}
                  </button>
                );
              })}
            </div>
          </div>

          <p className="mt-5 text-[13.5px]" style={{ color: MUTED }} aria-live="polite">
            {shown.length} {shown.length === 1 ? "Product" : "Products"}
            {searching && (
              <button type="button" onClick={() => setFilters(DEFAULT_FILTERS)} className="ml-3 font-semibold underline underline-offset-4" style={{ color: NAVY }}>
                Clear All
              </button>
            )}
          </p>
        </div>

        {/* Grid */}
        {productsQ.isLoading ? (
          <p className="mt-8 text-center text-[14px]" style={{ color: MUTED }}>Loading products</p>
        ) : productsQ.isError && data.length === 0 ? (
          <div className="mt-6 rounded-[24px] border px-6 py-14 text-center" style={{ borderColor: RULE, backgroundColor: IVORY }} role="alert">
            <p className="text-[26px] font-semibold" style={{ color: NAVY, fontFamily: SERIF }}>Couldn't Load Products</p>
            <p className="mt-1 text-[14.5px]" style={{ color: MUTED }}>Check your connection and try again.</p>
            <button type="button" onClick={() => void productsQ.refetch()} className="btn-gold mt-5 inline-flex h-11 items-center rounded-full px-6 text-[14.5px] font-bold" style={{ color: NAVY }}>Try Again</button>
          </div>
        ) : data.length === 0 ? (
          <div className="mt-6 rounded-[24px] border px-6 py-14 text-center" style={{ borderColor: RULE, backgroundColor: IVORY }}>
            <p className="text-[26px] font-semibold" style={{ color: NAVY, fontFamily: SERIF }}>Our Shop Is Getting Ready</p>
            <p className="mt-1 text-[14.5px]" style={{ color: MUTED }}>New products are being added. Ask us on WhatsApp for anything you need.</p>
          </div>
        ) : shown.length > 0 ? (
          <ul className="mt-4 grid grid-cols-2 gap-3 sm:gap-5 lg:grid-cols-3 lg:gap-7 xl:grid-cols-4">
            {shown.map((p) => (
              <li key={p.id}>
                <ProductCard p={p} />
              </li>
            ))}
          </ul>
        ) : (
          <div className="mt-6 rounded-[24px] border px-6 py-14 text-center" style={{ borderColor: RULE, backgroundColor: IVORY }}>
            <p className="text-[26px] font-semibold" style={{ color: NAVY, fontFamily: SERIF }}>
              No Products Found
            </p>
            <p className="mt-1 text-[14.5px]" style={{ color: MUTED }}>
              Try a different search or clear the filters.
            </p>
            <button type="button" onClick={() => setFilters(DEFAULT_FILTERS)} className="btn-gold mt-5 inline-flex h-11 items-center rounded-full px-6 text-[14.5px] font-bold" style={{ color: NAVY }}>
              Clear All
            </button>
          </div>
        )}

        {/* Help */}
        <div className="mt-12 rounded-[24px] border px-6 py-9 text-center" style={{ borderColor: RULE, backgroundColor: IVORY }}>
          <h2 className="text-[28px] font-semibold md:text-[34px]" style={{ color: NAVY, fontFamily: SERIF }}>
            Not Sure What You Need?
          </h2>
          <p className="mx-auto mt-2 max-w-[36ch] text-[15px]" style={{ color: MUTED }}>
            Tell us about your car and we will suggest the right products.
          </p>
          <button type="button" onClick={() => openBlussitWhatsApp("Hi Blussit, can you help me choose car care products?")} className="btn-gold mt-5 inline-flex min-h-12 items-center gap-2 rounded-xl px-6 text-[15px] font-bold" style={{ color: NAVY }}>
            <MessageCircle className="h-5 w-5" aria-hidden="true" />
            Chat On WhatsApp
          </button>
          <p className="mt-5 text-[14px]" style={{ color: MUTED }}>
            Want a wash too?{" "}
            <Link to="/#services" className="font-semibold underline" style={{ color: NAVY }}>
              See Our Services
            </Link>
          </p>
        </div>
      </div>

      {filtersOpen && <FilterSheet filters={filters} onChange={setFilters} onClose={() => setFiltersOpen(false)} resultCount={shown.length} />}
      <CartDrawer />
    </ShopFrame>
  );
}
