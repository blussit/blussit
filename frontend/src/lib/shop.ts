import { unitPrice, type ShopProduct } from "../api/shop";

export type SortKey = "popular" | "price-asc" | "price-desc";
export type PriceBand = "any" | "under-300" | "300-400" | "above-400";

export interface ShopFilters {
  q: string;
  /** A category slug, or "all". */
  category: string;
  sort: SortKey;
  price: PriceBand;
  inStockOnly: boolean;
}

export const DEFAULT_FILTERS: ShopFilters = { q: "", category: "all", sort: "popular", price: "any", inStockOnly: false };

export const SORT_LABELS: Record<SortKey, string> = { popular: "Popular", "price-asc": "Price: Low To High", "price-desc": "Price: High To Low" };
export const PRICE_LABELS: Record<PriceBand, string> = { any: "Any Price", "under-300": "Under ₹300", "300-400": "₹300 To ₹400", "above-400": "Above ₹400" };

const inBand = (price: number, band: PriceBand) => band === "any" || (band === "under-300" ? price < 300 : band === "300-400" ? price >= 300 && price <= 400 : price > 400);

/** Pure filter + sort over what the server returned (the server already orders "popular": featured first, then the admin's order). */
export function filterProducts(all: ShopProduct[], f: ShopFilters): ShopProduct[] {
  const q = f.q.trim().toLowerCase();
  const out = all.filter((p) => (f.category === "all" || p.category?.slug === f.category) && inBand(unitPrice(p), f.price) && (!f.inStockOnly || p.in_stock) && (!q || `${p.name} ${p.size_label} ${p.short_description} ${p.tags.join(" ")}`.toLowerCase().includes(q)));
  if (f.sort === "price-asc") out.sort((a, b) => unitPrice(a) - unitPrice(b));
  else if (f.sort === "price-desc") out.sort((a, b) => unitPrice(b) - unitPrice(a));
  return out;
}

/** How many of the Filters-sheet choices are active (the category chips and search are separate). */
export const activeFilterCount = (f: ShopFilters) => (f.sort !== "popular" ? 1 : 0) + (f.price !== "any" ? 1 : 0) + (f.inStockOnly ? 1 : 0);

/** What to tell the customer about a stock problem: an item that is gone must be removed, a short one just needs fewer units. */
export const stockIssueText = (message: string) => `${message}. ${/out of stock/i.test(message) ? "Remove it to continue." : "Change the quantity to continue."}`;
