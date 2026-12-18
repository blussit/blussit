import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { Helmet } from "react-helmet-async";
import { Store } from "lucide-react";
import { ShopFrame } from "./ShopFrame";
import { useShopState } from "../../hooks/useShopState";

/** The one thing customers see in place of the shop while it is offline. */
export function ShopComingSoon({ compact = false }: { compact?: boolean }) {
  return (
    <div className={compact ? "py-8 text-center" : "container-page flex min-h-[60vh] flex-col items-center justify-center py-16 text-center"}>
      <Helmet><meta name="robots" content="noindex, follow" /></Helmet>
      <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-[#F1F4F9] text-[#0E1A33]"><Store className="h-7 w-7" /></span>
      <h1 className="mt-4 font-display text-2xl font-bold text-[#0E1A33]">Shop Coming Soon</h1>
      <p className="mt-1.5 max-w-sm text-[15px] text-[#5F6878]">Our car care products are almost here.</p>
      <Link to="/book" className="shop-gold mt-5 inline-flex h-12 items-center rounded-full px-7 text-[15px] font-bold text-[#0E1A33]">Book A Wash</Link>
    </div>
  );
}

/** Shown to an admin browsing the shop while customers cannot see it. */
export function ShopOfflineBar() {
  return (
    <div role="status" className="bg-[#0E1A33] px-4 py-1.5 text-center text-[13px] font-semibold text-white">
      Shop Is Offline — Only You Can See This
    </div>
  );
}

/**
 * Route wrapper for every customer shop page. While the shop is offline the page itself never mounts, so no
 * product requests are made and nothing flashes; staff get the page with a slim bar on top.
 */
export function ShopRoute({ children }: { children: ReactNode }) {
  const state = useShopState();
  if (state === "loading") return <div className="min-h-screen bg-white" aria-busy="true" />;
  if (state === "closed") {
    return (
      <ShopFrame>
        <ShopComingSoon />
      </ShopFrame>
    );
  }
  return (
    <>
      {state === "offline-staff" && <ShopOfflineBar />}
      {children}
    </>
  );
}
