/** The car-type pictures on the booking page (320 px WebP, ~14-23 KB each). One list so the
 *  picker and the early preload can never disagree about which files exist. */
export const VEHICLE_IMAGE = {
  bike: "/img/vt-bike-320.webp",
  hatchback: "/img/vt-hatchback-320.webp",
  sedan: "/img/vt-sedan-320.webp",
  suv: "/img/vt-suv-320.webp",
} as const;

const held: HTMLImageElement[] = []; // keep the requests alive until they land in the browser cache
const asked = new Set<string>();

/** True unless the visitor asked to save data or is on a very slow connection. */
export function mayPrefetch(): boolean {
  if (typeof navigator === "undefined") return false;
  const c = (navigator as Navigator & { connection?: { saveData?: boolean; effectiveType?: string } }).connection;
  return !c?.saveData && !/(^|-)2g$/.test(c?.effectiveType || "");
}

/** Start downloading pictures now so they are in the cache before a picker opens. */
export function preloadImages(urls: readonly string[]): void {
  if (!mayPrefetch()) return;
  for (const url of urls) {
    if (asked.has(url)) continue;
    asked.add(url);
    const img = new Image();
    img.decoding = "async";
    img.src = url;
    held.push(img);
  }
}

export const preloadVehicleImages = () => preloadImages(Object.values(VEHICLE_IMAGE));
