import { lazy, Suspense, type ReactNode } from "react";
import { SeoPage, type Crumb } from "../../pages/public/seo/SeoKit";
import { PublicNavbar } from "../layout/PublicNavbar";
import { PublicFooter } from "../layout/PublicFooter";
import { useAuth } from "../../context/AuthContext";

const CustomerShell = lazy(() => import("../customer/CustomerShell").then((m) => ({ default: m.CustomerShell })));

/** True for a signed-in customer: the shop then lives inside the customer app (same bottom bar as Home, Bookings, Plans, Profile). */
export const useInApp = () => useAuth().user?.role === "customer";

/**
 * The frame around every shop page. A visitor gets the public site (header, footer, search-engine tags);
 * a signed-in customer gets the app's own shell, so the shop is one more section of it, not a separate place.
 */
export function ShopFrame({ seo, children }: { seo?: { path: string; crumbs?: Crumb[] }; children: ReactNode }) {
  const inApp = useInApp();
  if (inApp) {
    return (
      <Suspense fallback={<div className="min-h-screen bg-white" />}>
        <CustomerShell>{children}</CustomerShell>
      </Suspense>
    );
  }
  if (seo) return <SeoPage path={seo.path} crumbs={seo.crumbs}>{children}</SeoPage>;
  return (
    <div className="min-h-screen bg-white">
      <PublicNavbar />
      {children}
      <PublicFooter />
    </div>
  );
}
