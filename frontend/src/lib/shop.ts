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

// Each product's searchable text is built once and reused for every key press.
const index = new WeakMap<ShopProduct, { name: string; all: string }>();
function textOf(p: ShopProduct) {
  let t = index.get(p);
  if (!t) {
    t = { name: p.name.toLowerCase(), all: `${p.name} ${p.size_label} ${p.category?.name ?? ""} ${p.short_description} ${p.tags.join(" ")}`.toLowerCase() };
    index.set(p, t);
  }
  return t;
}

/** Products matching every word typed (in any order), best first: the name starting with it, then a word of the name,
 *  then anywhere in the name, then the rest of the details. */
export function searchProducts(all: ShopProduct[], query: string): ShopProduct[] {
  const q = query.trim().toLowerCase();
  if (!q) return all;
  const words = q.split(/\s+/);
  const rank = (p: ShopProduct) => {
    const { name, all: text } = textOf(p);
    if (!words.every((w) => text.includes(w))) return -1;
    return name.startsWith(q) ? 0 : name.split(" ").some((w) => w.startsWith(words[0])) ? 1 : name.includes(words[0]) ? 2 : 3;
  };
  return all.map((p) => [rank(p), p] as const).filter(([r]) => r >= 0).sort((a, b) => a[0] - b[0]).map(([, p]) => p);
}

/** Pure filter + sort over what the server returned (the server already orders "popular": featured first, then the admin's order). */
export function filterProducts(all: ShopProduct[], f: ShopFilters): ShopProduct[] {
  const out = searchProducts(all, f.q).filter((p) => (f.category === "all" || p.category?.slug === f.category) && inBand(unitPrice(p), f.price) && (!f.inStockOnly || p.in_stock));
  if (f.sort === "price-asc") out.sort((a, b) => unitPrice(a) - unitPrice(b));
  else if (f.sort === "price-desc") out.sort((a, b) => unitPrice(b) - unitPrice(a));
  return out;
}

/** How many of the Filters-sheet choices are active (the category chips and search are separate). */
export const activeFilterCount = (f: ShopFilters) => (f.sort !== "popular" ? 1 : 0) + (f.price !== "any" ? 1 : 0) + (f.inStockOnly ? 1 : 0);

/** What to tell the customer about a stock problem: an item that is gone must be removed, a short one just needs fewer units. */
export const stockIssueText = (message: string) => `${message}. ${/out of stock/i.test(message) ? "Remove it to continue." : "Change the quantity to continue."}`;
