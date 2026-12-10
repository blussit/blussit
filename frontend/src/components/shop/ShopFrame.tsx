import { lazy, Suspense, type ReactNode } from "react";
import { SeoPage, type Crumb } from "../../pages/public/seo/SeoKit";
import { PublicNavbar } from "../layout/PublicNavbar";
import { PublicFooter } from "../layout/PublicFooter";
import { MandatoryGates } from "../shared/MandatoryGates";
import { useAuth } from "../../context/AuthContext";
import { useDesktop } from "./useDesktop";

const CustomerShell = lazy(() => import("../customer/CustomerShell").then((m) => ({ default: m.CustomerShell })));

/** True when the shop is shown inside the customer app: a signed-in customer on a phone or tablet. */
export const useInApp = () => {
  const desktop = useDesktop();
  return useAuth().user?.role === "customer" && !desktop;
};

/**
 * The frame around every shop page. On a phone a signed-in customer keeps the app's bottom bar. On a desktop the shop
 * looks the same signed in or out (the public header carries "Dashboard"): the app's long side menu only crowded it.
 */
export function ShopFrame({ seo, children }: { seo?: { path: string; crumbs?: Crumb[] }; children: ReactNode }) {
  const inApp = useInApp();
  const customer = useAuth().user?.role === "customer";
  if (inApp) {
    return (
      <Suspense fallback={<div className="min-h-screen bg-white" />}>
        <CustomerShell>{children}</CustomerShell>
      </Suspense>
    );
  }
  const body = (
    <>
      {customer && <MandatoryGates />}
      {children}
    </>
  );
  if (seo) return <SeoPage path={seo.path} crumbs={seo.crumbs}>{body}</SeoPage>;
  return (
    <div className="min-h-screen bg-white">
      <PublicNavbar />
      {body}
      <PublicFooter />
    </div>
  );
}
