/**
 * The shop catalogue (frontend data for now - the products backend comes next).
 *
 * PLACEHOLDERS: names, sizes, prices, MRPs and descriptions are sample content so the shop can be
 * reviewed end to end. Replace them with the real range before launch. `art` picks the drawn
 * illustration (src/components/public/ProductArt.tsx); add a real photo path in `image` (under
 * /public/img) and the shop shows it instead of the drawing. The shop reads products ONLY through
 * src/api/products.ts, so moving to a real API later does not touch any page.
 */
export type ProductArtKind = "spray" | "pump" | "bottle" | "small" | "towels";
export type CategoryId = "wash" | "polish" | "interior" | "tyre" | "accessories";

export interface Category {
  id: CategoryId;
  label: string;
}

export const CATEGORIES: Category[] = [
  { id: "wash", label: "Wash And Shampoo" },
  { id: "polish", label: "Polish And Protect" },
  { id: "interior", label: "Interior Care" },
  { id: "tyre", label: "Tyre And Wheel" },
  { id: "accessories", label: "Accessories" },
];

export interface Product {
  id: string;
  name: string;
  /** Pack size, e.g. "1 L". */
  size: string;
  /** Selling price, whole rupees. */
  price: number;
  /** Display-only "was" price. */
  mrp?: number;
  category: CategoryId;
  description: string;
  highlights: string[];
  inStock: boolean;
  art: ProductArtKind;
  /** Accent colour of the illustration. */
  tone: "blue" | "yellow" | "black" | "green";
  /** Optional real photo (path under /public). */
  image?: string;
}

export const PRODUCTS: Product[] = [
  { id: "quick-detailer", name: "Quick Detailer Spray", size: "500 ml", price: 399, mrp: 499, category: "polish", art: "spray", tone: "black", inStock: true,
    description: "A spray-and-wipe finish that lifts light dust and leaves a clean, deep gloss between washes.",
    highlights: ["Spray and wipe in minutes", "Safe on paint and glass", "Leaves a deep gloss"] },
  { id: "car-polish", name: "Car Polish", size: "500 ml", price: 449, mrp: 549, category: "polish", art: "bottle", tone: "black", inStock: true,
    description: "A smooth polish that brings back depth and shine to dull paintwork.",
    highlights: ["Restores shine", "Easy to apply by hand", "Works on all paint colours"] },
  { id: "scratch-remover", name: "Scratch Remover", size: "250 ml", price: 349, mrp: 449, category: "polish", art: "small", tone: "black", inStock: true,
    description: "Fine compound that softens light surface scratches and swirl marks.",
    highlights: ["For light scratches and swirls", "Hand or machine use", "Pairs well with Car Polish"] },
  { id: "foam-shampoo", name: "Foam Car Shampoo", size: "1 L", price: 349, mrp: 449, category: "wash", art: "pump", tone: "blue", inStock: true,
    description: "Rich foam that lifts dirt gently without stripping wax or sealant.",
    highlights: ["Thick, long-lasting foam", "pH balanced", "Rinses clean"] },
  { id: "glass-cleaner", name: "Streak Free Glass Cleaner", size: "500 ml", price: 199, category: "wash", art: "spray", tone: "blue", inStock: true,
    description: "Clears road film and fingerprints from windows and mirrors without streaks.",
    highlights: ["No streaks", "Safe on tinted glass", "Quick drying"] },
  { id: "microfibre-towels", name: "Microfibre Towel Set", size: "Pack Of 3", price: 299, mrp: 399, category: "accessories", art: "towels", tone: "blue", inStock: true,
    description: "Plush, lint-free towels for drying, buffing and wiping down.",
    highlights: ["Soft and lint free", "Washable and reusable", "Pack of 3"] },
  { id: "applicator-pads", name: "Foam Applicator Pads", size: "Pack Of 4", price: 149, category: "accessories", art: "towels", tone: "yellow", inStock: true,
    description: "Soft foam pads for even polish, wax and dressing application.",
    highlights: ["Even application", "Gentle on paint", "Pack of 4"] },
  { id: "tyre-shine", name: "Tyre And Trim Shine", size: "250 ml", price: 249, category: "tyre", art: "small", tone: "yellow", inStock: true,
    description: "A rich black finish for tyres and plastic trim that lasts between washes.",
    highlights: ["Deep black finish", "For tyres and trim", "Water resistant"] },
  { id: "wheel-cleaner", name: "Wheel And Rim Cleaner", size: "500 ml", price: 329, mrp: 399, category: "tyre", art: "spray", tone: "yellow", inStock: true,
    description: "Breaks down brake dust and road grime on alloys and steel rims.",
    highlights: ["Cuts brake dust", "Safe on most rims", "Spray, wait, rinse"] },
  { id: "dash-polish", name: "Dashboard Polish", size: "250 ml", price: 279, category: "interior", art: "small", tone: "black", inStock: true,
    description: "A clean, non-greasy shine for dashboards and door panels.",
    highlights: ["Non greasy", "UV protection", "Fresh finish"] },
  { id: "interior-cleaner", name: "Interior Cleaner", size: "500 ml", price: 349, category: "interior", art: "spray", tone: "green", inStock: true,
    description: "Lifts marks and stains from seats, mats and plastics.",
    highlights: ["Seats, mats and plastics", "Fresh scent", "Spray and wipe"] },
  { id: "leather-conditioner", name: "Leather Conditioner", size: "250 ml", price: 429, mrp: 529, category: "interior", art: "small", tone: "green", inStock: true,
    description: "Keeps leather seats soft and protected from cracking.",
    highlights: ["Softens and protects", "Matt natural finish", "For leather seats"] },
];

export const getProduct = (id: string): Product | undefined => PRODUCTS.find((p) => p.id === id);

/** The products the landing shows (the group on the podium). */
export const TOP_PRODUCT_IDS = ["quick-detailer", "car-polish", "scratch-remover"];
export const TOP_PRODUCTS = TOP_PRODUCT_IDS.map((id) => getProduct(id)).filter((p): p is Product => !!p);
