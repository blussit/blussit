import { useDeferredValue, useEffect, useMemo, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { SlidersHorizontal } from "lucide-react";
import { ShopFrame, useInApp } from "../../components/shop/ShopFrame";
import { WishlistButton } from "../../components/shop/WishlistButton";
import { OffersButton } from "../../components/shop/OffersSheet";
import { CardSkeleton, GRID, ProductCard } from "../../components/shop/ProductCard";
import { ShopHero } from "../../components/shop/ShopHero";
import { SearchBox } from "../../components/shop/SearchBox";
import { CartDrawer } from "../../components/shop/CartDrawer";
import { CartButton } from "../../components/shop/CartButton";
import { FilterSheet } from "../../components/shop/FilterSheet";
import { ComboCard } from "../../components/shop/ComboCard";
import { IVORY, MUTED, NAVY, RULE, SERIF } from "../../components/shop/tokens";
import { shopApi } from "../../api/shop";
import { DEFAULT_FILTERS, SORT_LABELS, activeFilterCount, filterProducts, type ShopFilters, type SortKey } from "../../lib/shop";

/** One white block of the shop page, with its heading. */
function Panel({ title, sub, right, id, children }: { title: string; sub?: string; right?: ReactNode; id?: string; children: ReactNode }) {
  return (
    <section id={id} aria-label={title} className="shop-panel scroll-mt-40 p-3 sm:p-5">
      <div className="mb-3 flex flex-wrap items-end justify-between gap-x-4 gap-y-2 sm:mb-4">
        <div className="min-w-0">
          <h2 className="text-[18px] font-semibold leading-tight sm:text-[21px]" style={{ fontFamily: SERIF }}>{title}</h2>
          {sub && <p className="mt-0.5 text-[13px]" style={{ color: MUTED }}>{sub}</p>}
        </div>
        {right}
      </div>
      {children}
    </section>
  );
}

function Note({ title, text, action }: { title: string; text: string; action?: ReactNode }) {
  return (
    <div className="shop-panel px-6 py-12 text-center">
      <p className="text-[20px] font-semibold" style={{ fontFamily: SERIF }}>{title}</p>
      <p className="mt-1 text-[14px]" style={{ color: MUTED }}>{text}</p>
      {action}
    </div>
  );
}

const noteButton = "shop-gold mt-5 inline-flex h-10 items-center rounded-[10px] px-5 text-[14px] font-bold";

/** /products - the Blussit shop: search, categories, banners, hand-picked shelves, combos and every product. */
export default function ProductsPage() {
  const inApp = useInApp();
  const [params] = useSearchParams();
  const [filters, setFilters] = useState<ShopFilters>({ ...DEFAULT_FILTERS, q: params.get("q") ?? "", category: params.get("cat") ?? "all" });
  const [filtersOpen, setFiltersOpen] = useState(false);

  // Keep the address shareable (?q=polish&cat=polish) without making the router redraw the page on every search.
  useEffect(() => {
    const next = new URLSearchParams();
    if (filters.q.trim()) next.set("q", filters.q.trim());
    if (filters.category !== "all") next.set("cat", filters.category);
    const url = `${window.location.pathname}${next.size ? `?${next}` : ""}`;
    window.history.replaceState(window.history.state, "", url);
  }, [filters.q, filters.category]);

  const productsQ = useQuery({ queryKey: ["shop-products"], queryFn: shopApi.allProducts, staleTime: 60_000 });
  const { data: categories = [] } = useQuery({ queryKey: ["shop-categories-public"], queryFn: shopApi.categories, staleTime: 300_000 });
  const { data: collections = [] } = useQuery({ queryKey: ["shop-collections-home"], queryFn: () => shopApi.collections(true), staleTime: 300_000 });
  const { data: combos = [] } = useQuery({ queryKey: ["shop-combos"], queryFn: shopApi.combos, staleTime: 300_000 });
  const data = useMemo(() => productsQ.data ?? [], [productsQ.data]);
  // Typing and tapping stay instant; the grid catches up right after.
  const applied = useDeferredValue(filters);
  const shown = useMemo(() => filterProducts(data, applied), [data, applied]);
  const nActive = activeFilterCount(filters);
  const searching = applied.q.trim().length > 0 || applied.category !== "all" || activeFilterCount(applied) > 0;
  const pickQuery = (q: string) => {
    setFilters((f) => ({ ...f, q, category: "all" }));
    document.getElementById("shop-results")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  const category = categories.find((c) => c.slug === applied.category);
  const heading = applied.q.trim() ? `Results for “${applied.q.trim()}”` : category ? category.name : "All Products";

  return (
    <ShopFrame seo={{ path: "/products", crumbs: [{ label: "Products", path: "/products" }] }}>
      <div className={inApp ? "-mx-4 -mt-5 pb-6 sm:-mx-6" : "pb-14"} style={{ backgroundColor: IVORY, color: NAVY }}>
        {/* Search, offers, wishlist and cart stay in reach while scrolling */}
        <div className={`sticky z-30 border-b bg-white ${inApp ? "top-14" : "top-[68px]"}`} style={{ borderColor: RULE }}>
          <div className="container-page py-2.5">
            <div className="flex items-center gap-2">
              <SearchBox value={filters.q} onSearch={(q) => setFilters((f) => ({ ...f, q }))} products={data} />
              <OffersButton />
              <WishlistButton />
              <CartButton />
            </div>
            <div className="hide-scrollbar -mx-1 mt-2 flex gap-1.5 overflow-x-auto px-1" role="tablist" aria-label="Categories">
              {[{ slug: "all", name: "All Products" }, ...categories].map((c) => {
                const on = filters.category === c.slug;
                return (
                  <button key={c.slug} type="button" role="tab" aria-selected={on} onClick={() => setFilters((f) => ({ ...f, category: c.slug }))} className="h-8 shrink-0 whitespace-nowrap rounded-lg px-3 text-[13px] font-semibold transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#23408E]" style={on ? { backgroundColor: NAVY, color: "#fff" } : { color: MUTED, backgroundColor: IVORY }}>
                    {c.name}
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        <div className="container-page space-y-3 pt-3 sm:space-y-4 sm:pt-4">
          <h1 className="sr-only">Car Care Products</h1>
          {!searching && <ShopHero onPick={pickQuery} />}

          {!searching && collections.map((c) => (
            <Panel key={c.id} title={c.title} sub={c.description}>
              <ul className="hide-scrollbar -mx-3 flex snap-x scroll-px-3 gap-2.5 overflow-x-auto px-3 py-1 sm:mx-0 sm:grid sm:grid-cols-3 sm:gap-4 sm:overflow-visible sm:px-0 lg:grid-cols-4 xl:grid-cols-5">
                {c.products.slice(0, 5).map((p, i) => <li key={p.id} className={`w-[164px] shrink-0 snap-start sm:w-auto ${i === 4 ? "sm:hidden xl:block" : i === 3 ? "sm:hidden lg:block" : ""}`}><ProductCard p={p} /></li>)}
              </ul>
            </Panel>
          ))}

          {!searching && combos.length > 0 && (
            <Panel title="Combos" sub="Products bundled at one price.">
              <ul className="grid gap-2.5 sm:grid-cols-2 sm:gap-4 xl:grid-cols-3">
                {combos.map((c) => <li key={c.id}><ComboCard c={c} /></li>)}
              </ul>
            </Panel>
          )}

          <div id="shop-results" className="scroll-mt-40">
            {productsQ.isLoading ? (
              <Panel title="All Products">
                <div className={GRID} role="status" aria-label="Loading products">{Array.from({ length: 10 }, (_, i) => <CardSkeleton key={i} />)}</div>
              </Panel>
            ) : productsQ.isError && data.length === 0 ? (
              <Note title="Couldn't Load Products" text="Check your connection and try again." action={<button type="button" onClick={() => void productsQ.refetch()} className={noteButton}>Try Again</button>} />
            ) : data.length === 0 ? (
              <Note title="Our Shop Is Getting Ready" text="New products are being added. Please check back soon." />
            ) : (
              <Panel
                title={heading}
                sub={`${shown.length} ${shown.length === 1 ? "product" : "products"}`}
                right={
                  <div className="flex items-center gap-2">
                    {searching && <button type="button" onClick={() => setFilters(DEFAULT_FILTERS)} className="mr-1 text-[13px] font-semibold underline underline-offset-4">Clear All</button>}
                    <select aria-label="Sort products" value={filters.sort} onChange={(e) => setFilters((f) => ({ ...f, sort: e.target.value as SortKey }))} className="h-9 rounded-[10px] border bg-white px-2.5 text-[13px] font-semibold outline-none" style={{ borderColor: RULE }}>
                      {(Object.keys(SORT_LABELS) as SortKey[]).map((k) => <option key={k} value={k}>{SORT_LABELS[k]}</option>)}
                    </select>
                    <button type="button" onClick={() => setFiltersOpen(true)} className="inline-flex h-9 items-center gap-1.5 rounded-[10px] border bg-white px-3 text-[13px] font-semibold" style={{ borderColor: RULE }}>
                      <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />Filters
                      {nActive > 0 && <span className="flex h-4 min-w-4 items-center justify-center rounded px-1 text-[10.5px] font-bold text-white" style={{ backgroundColor: NAVY }}>{nActive}</span>}
                    </button>
                  </div>
                }
              >
                {/* On touch screens cards far off screen are not drawn until scrolled to (with a mouse it would clip the hover lift). */}
                {shown.length > 0 ? (
                  <ul className={GRID}>{shown.map((p) => <li key={p.id} className="[@media(hover:none)]:[contain-intrinsic-size:auto_306px] [@media(hover:none)]:[content-visibility:auto]"><ProductCard p={p} /></li>)}</ul>
                ) : (
                  <div className="py-10 text-center">
                    <p className="text-[17px] font-semibold" style={{ fontFamily: SERIF }}>No Products Found</p>
                    <p className="mt-1 text-[13.5px]" style={{ color: MUTED }}>Try a different search or clear the filters.</p>
                    <button type="button" onClick={() => setFilters(DEFAULT_FILTERS)} className={noteButton}>Clear All</button>
                  </div>
                )}
              </Panel>
            )}
          </div>
        </div>
      </div>

      {filtersOpen && <FilterSheet filters={filters} onChange={setFilters} onClose={() => setFiltersOpen(false)} resultCount={shown.length} />}
      <CartDrawer />
    </ShopFrame>
  );
}
