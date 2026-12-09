import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { MessageCircle, Search, SlidersHorizontal, X } from "lucide-react";
import { SeoPage } from "./seo/SeoKit";
import { openBlussitWhatsApp } from "../../components/public/WhatsAppFloatingButton";
import { ProductCard } from "../../components/shop/ProductCard";
import { ShopHero } from "../../components/shop/ShopHero";
import { CartDrawer } from "../../components/shop/CartDrawer";
import { CartButton } from "../../components/shop/CartButton";
import { FilterSheet } from "../../components/shop/FilterSheet";
import { GOLD, IVORY, MUTED, NAVY, RULE, SERIF, ensureSerifFont } from "../../components/shop/tokens";
import { productsApi } from "../../api/products";
import { CATEGORIES, PRODUCTS, type CategoryId } from "../../data/products";
import { DEFAULT_FILTERS, activeFilterCount, filterProducts, type ShopFilters } from "../../lib/shop";

const CAT_IDS = new Set<string>(CATEGORIES.map((c) => c.id));

/** /products - the Blussit shop: hero slides, search, category chips, filters, product grid, cart. */
export default function ProductsPage() {
  const [params, setParams] = useSearchParams();
  const initialCat = params.get("cat");
  const [filters, setFilters] = useState<ShopFilters>({ ...DEFAULT_FILTERS, q: params.get("q") ?? "", category: initialCat && CAT_IDS.has(initialCat) ? (initialCat as CategoryId) : "all" });
  const [filtersOpen, setFiltersOpen] = useState(false);
  useEffect(ensureSerifFont, []);

  // Keep the address bar shareable: ?q=polish&cat=polish
  useEffect(() => {
    const next = new URLSearchParams();
    if (filters.q.trim()) next.set("q", filters.q.trim());
    if (filters.category !== "all") next.set("cat", filters.category);
    setParams(next, { replace: true });
  }, [filters.q, filters.category, setParams]);

  // Prerender and first paint use the local catalogue directly; the query keeps this the single swap point for a real API.
  const { data } = useQuery({ queryKey: ["shop-products"], queryFn: productsApi.list, initialData: PRODUCTS, staleTime: 60_000 });
  const shown = useMemo(() => filterProducts(data, filters), [data, filters]);
  const nActive = activeFilterCount(filters);
  const searching = filters.q.trim().length > 0 || filters.category !== "all" || nActive > 0;
  const pickCategory = (c: CategoryId | "all") => {
    setFilters((f) => ({ ...f, category: c }));
    document.getElementById("shop-grid")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <SeoPage path="/products" crumbs={[{ label: "Products", path: "/products" }]}>
      <div className="container-page pb-16 pt-4 md:pt-6">
        {/* Search + cart */}
        <div className="flex items-center gap-2.5">
          <label className="relative min-w-0 flex-1">
            <span className="sr-only">Search products</span>
            <Search className="pointer-events-none absolute left-4 top-1/2 h-[18px] w-[18px] -translate-y-1/2" style={{ color: MUTED }} aria-hidden="true" />
            <input
              type="search"
              value={filters.q}
              onChange={(e) => setFilters((f) => ({ ...f, q: e.target.value }))}
              placeholder="Search Products"
              className="h-12 w-full rounded-full border bg-white pl-11 pr-11 text-[15px] outline-none transition-shadow placeholder:text-[#94A3B8] focus:shadow-[0_0_0_3px_rgba(184,144,43,0.25)]"
              style={{ borderColor: RULE, color: NAVY }}
            />
            {filters.q && (
              <button type="button" aria-label="Clear search" onClick={() => setFilters((f) => ({ ...f, q: "" }))} className="absolute right-2.5 top-1/2 flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded-full text-[#5F6878] hover:bg-[#F1F5FA]">
                <X className="h-4 w-4" />
              </button>
            )}
          </label>
          <CartButton />
        </div>

        {/* Hero */}
        <div className="mt-4 md:mt-5">
          <ShopHero onPick={pickCategory} />
        </div>

        {/* Title + filters */}
        <div id="shop-grid" className="scroll-mt-24 pt-9 md:pt-12">
          <div className="flex items-end justify-between gap-3">
            <div>
              <h1 className="text-[32px] font-semibold leading-none md:text-[44px]" style={{ color: NAVY, fontFamily: SERIF }}>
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
              {[{ id: "all" as const, label: "All Products" }, ...CATEGORIES].map((c) => {
                const on = filters.category === c.id;
                return (
                  <button key={c.id} type="button" role="tab" aria-selected={on} onClick={() => setFilters((f) => ({ ...f, category: c.id }))} className="inline-flex min-h-10 items-center whitespace-nowrap rounded-full border px-4 text-[13.5px] font-semibold transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#B8902B]" style={on ? { backgroundColor: NAVY, borderColor: NAVY, color: "#fff" } : { borderColor: RULE, color: NAVY, backgroundColor: "#fff" }}>
                    {c.label}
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
        {shown.length > 0 ? (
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
    </SeoPage>
  );
}
