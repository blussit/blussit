/**
 * The Products page catalogue (frontend only - there is no products backend yet).
 *
 * PLACEHOLDERS: the names, sizes and prices below are sample content so the page can be
 * reviewed. Replace them with the real range before launch. `art` picks the drawn
 * illustration (src/components/public/ProductArt.tsx); when you have real photos, add an
 * `image` path under /public/img and ProductsPage will show it instead of the drawing.
 * "Enquire" opens WhatsApp with the product name filled in, so no checkout is needed yet.
 */
export type ProductArtKind = "shampoo" | "spray" | "towels" | "tin";

export interface Product {
  id: string;
  name: string;
  /** Pack size, e.g. "1 L". */
  size: string;
  /** Whole rupees. */
  price: number;
  art: ProductArtKind;
  /** Accent colour of the illustration. */
  tone: "blue" | "yellow" | "black" | "green";
  /** Optional real photo (path under /public). */
  image?: string;
}

export const PRODUCTS: Product[] = [
  { id: "foam-shampoo", name: "Foam Car Shampoo", size: "1 L", price: 349, art: "shampoo", tone: "blue" },
  { id: "microfibre-towels", name: "Microfibre Towel Set", size: "Pack Of 3", price: 299, art: "towels", tone: "yellow" },
  { id: "quick-detailer", name: "Quick Detailer Spray", size: "500 ml", price: 399, art: "spray", tone: "blue" },
  { id: "tyre-shine", name: "Tyre And Trim Shine", size: "250 ml", price: 249, art: "tin", tone: "black" },
  { id: "interior-cleaner", name: "Interior Cleaner", size: "500 ml", price: 369, art: "spray", tone: "green" },
  { id: "dashboard-polish", name: "Dashboard Polish", size: "200 ml", price: 279, art: "shampoo", tone: "yellow" },
];

/** The products the landing's Products tile shows (the first three picture slots). */
export const TOP_PRODUCT_IDS = ["foam-shampoo", "quick-detailer", "microfibre-towels"];
export const TOP_PRODUCTS = TOP_PRODUCT_IDS.map((id) => PRODUCTS.find((p) => p.id === id)).filter((p): p is Product => !!p);
