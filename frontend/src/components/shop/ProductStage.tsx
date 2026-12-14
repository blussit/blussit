import { useState } from "react";
import { ShopProductArt } from "./ShopProductArt";
import { IVORY } from "./tokens";
import type { ShopProduct } from "../../api/shop";

type Art = Pick<ShopProduct, "id" | "name" | "size_label" | "images" | "category">;

/** The square a product is shown in. An uploaded photo fills it exactly as uploaded (nothing cropped, nothing added);
 *  without one, the drawn product stands on a porcelain stage. */
export function ProductStage({ p, className = "", eager }: { p: Art; className?: string; eager?: boolean }) {
  const [ready, setReady] = useState(false);
  // A photo that won't load is treated as no photo (the drawn product), never a broken-image mark.
  const [broken, setBroken] = useState<string | null>(null);
  const photo = p.images[0] && p.images[0] !== broken ? p.images[0] : null;
  return (
    <div className={`relative aspect-square w-full overflow-hidden ${className}`} style={{ backgroundColor: photo ? "#fff" : IVORY }}>
      {photo ? (
        <>
          {!ready && <span className="shop-skeleton absolute inset-0 !rounded-none" aria-hidden="true" />}
          <img
            src={photo}
            alt={p.name}
            loading={eager ? "eager" : "lazy"}
            decoding="async"
            ref={(el) => { if (el?.complete && el.naturalWidth > 0 && !ready) setReady(true); }}
            onLoad={() => setReady(true)}
            onError={() => setBroken(photo)}
            className={`shop-stage-art shop-fade h-full w-full object-contain ${ready ? "opacity-100" : "opacity-0"}`}
          />
        </>
      ) : (
        <div className="shop-stage-art flex h-full w-full items-end justify-center p-[9%]">
          <ShopProductArt p={photo ? p : { ...p, images: [] }} className="h-full w-auto max-w-full" />
        </div>
      )}
    </div>
  );
}
