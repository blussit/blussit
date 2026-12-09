import type { CategoryId, Product } from "../data/products";

export type SortKey = "popular" | "price-asc" | "price-desc";
export type PriceBand = "any" | "under-300" | "300-400" | "above-400";

export interface ShopFilters {
  q: string;
  category: CategoryId | "all";
  sort: SortKey;
  price: PriceBand;
  inStockOnly: boolean;
}

export const DEFAULT_FILTERS: ShopFilters = { q: "", category: "all", sort: "popular", price: "any", inStockOnly: false };

export const SORT_LABELS: Record<SortKey, string> = { popular: "Popular", "price-asc": "Price: Low To High", "price-desc": "Price: High To Low" };
export const PRICE_LABELS: Record<PriceBand, string> = { any: "Any Price", "under-300": "Under ₹300", "300-400": "₹300 To ₹400", "above-400": "Above ₹400" };

const inBand = (price: number, band: PriceBand) => band === "any" || (band === "under-300" ? price < 300 : band === "300-400" ? price >= 300 && price <= 400 : price > 400);

/** Pure filter + sort, so the same function works on local data now and API results later. */
export function filterProducts(all: Product[], f: ShopFilters): Product[] {
  const q = f.q.trim().toLowerCase();
  const out = all.filter((p) => (f.category === "all" || p.category === f.category) && inBand(p.price, f.price) && (!f.inStockOnly || p.inStock) && (!q || `${p.name} ${p.size} ${p.description}`.toLowerCase().includes(q)));
  if (f.sort === "price-asc") out.sort((a, b) => a.price - b.price);
  else if (f.sort === "price-desc") out.sort((a, b) => b.price - a.price);
  return out;
}

/** How many of the Filters-sheet choices are active (the category chips and search are separate). */
export const activeFilterCount = (f: ShopFilters) => (f.sort !== "popular" ? 1 : 0) + (f.price !== "any" ? 1 : 0) + (f.inStockOnly ? 1 : 0);
