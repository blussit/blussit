import { preloadVehicleImages } from "../lib/bookingImages";
import { loadBookPage, loadLoginPage } from "./prefetch";

/**
 * Start fetching a page's code the moment a finger or pointer lands on its link — a few
 * hundred milliseconds before the click completes — so the tap rarely waits on the network.
 * Only the heavy lazy entry points are listed; unknown links are left alone.
 */
const LINK_LOADERS: Record<string, () => Promise<unknown>> = {
  "/book": () => {
    preloadVehicleImages();
    return loadBookPage();
  },
  "/login": loadLoginPage,
  "/app": () => import("../pages/customer/CustomerLayout"),
};

export function installLinkPrefetch(): void {
  if (typeof window === "undefined") return;
  const saveData = (navigator as Navigator & { connection?: { saveData?: boolean } }).connection?.saveData;
  if (saveData) return;
  const seen = new Set<string>();
  const onIntent = (e: Event) => {
    const a = (e.target as Element | null)?.closest?.("a[href]");
    const href = a?.getAttribute("href");
    if (!href || !href.startsWith("/")) return;
    const path = href.split(/[?#]/)[0].replace(/\/$/, "") || "/";
    const key = path === "/app" || path.startsWith("/app/") ? "/app" : path;
    const load = LINK_LOADERS[key];
    if (!load || seen.has(key)) return;
    seen.add(key);
    void load().catch(() => seen.delete(key));
  };
  document.addEventListener("pointerover", onIntent, { passive: true });
  document.addEventListener("touchstart", onIntent, { passive: true });
}
