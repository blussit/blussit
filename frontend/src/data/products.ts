/**
 * The Products page catalogue (frontend only - there is no products backend yet).
 *
 * PLACEHOLDERS: the names, sizes and prices below are sample content so the page can be
 * reviewed. Replace them with the real range before launch. `art` picks the drawn
 * illustration (src/components/public/ProductArt.tsx); when you have real photos, add an
 * `image` path under /public/img and ProductsPage will show it instead of the drawing.
 * "Enquire" opens WhatsApp with the product name filled in, so no checkout is needed yet.
 */
export type ProductArtKind = "spray" | "pump" | "bottle" | "small" | "towels";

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
  { id: "quick-detailer", name: "Quick Detailer Spray", size: "500 ml", price: 399, art: "spray", tone: "black" },
  { id: "car-polish", name: "Car Polish", size: "500 ml", price: 449, art: "bottle", tone: "black" },
  { id: "scratch-remover", name: "Scratch Remover", size: "250 ml", price: 349, art: "small", tone: "black" },
  { id: "foam-shampoo", name: "Foam Car Shampoo", size: "1 L", price: 349, art: "pump", tone: "blue" },
  { id: "microfibre-towels", name: "Microfibre Towel Set", size: "Pack Of 3", price: 299, art: "towels", tone: "blue" },
  { id: "tyre-shine", name: "Tyre And Trim Shine", size: "250 ml", price: 249, art: "small", tone: "yellow" },
];

/** The products the landing shows (the group on the podium). */
export const TOP_PRODUCT_IDS = ["quick-detailer", "car-polish", "scratch-remover"];
export const TOP_PRODUCTS = TOP_PRODUCT_IDS.map((id) => PRODUCTS.find((p) => p.id === id)).filter((p): p is Product => !!p);
