import { ProductArt } from "../public/ProductArt";
import type { ShopProduct } from "../../api/shop";

const TONE: Record<string, "blue" | "yellow" | "black" | "green"> = { wash: "blue", tyre: "yellow", interior: "green" };

/** A product's main photo, or - until the admin uploads one - the drawn bottle. */
export function ShopProductArt({ p, className = "" }: { p: Pick<ShopProduct, "id" | "name" | "size_label" | "images" | "category">; className?: string }) {
  const slug = p.category?.slug ?? "";
  const tone = Object.entries(TONE).find(([k]) => slug.includes(k))?.[1] ?? "black";
  return <ProductArt product={{ id: p.id, name: p.name, size: p.size_label, art: /spray|cleaner/i.test(p.name) ? "spray" : /towel|pad|cloth/i.test(p.name) ? "towels" : "bottle", tone, image: p.images[0] }} className={className} />;
}
