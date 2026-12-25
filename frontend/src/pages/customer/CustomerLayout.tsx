import { Suspense } from "react";
import { Outlet } from "react-router-dom";
import { RouteFallback } from "../../components/shared/RouteFallback";
import { PageTransition } from "../../components/shared/PageTransition";
import { CustomerShell } from "../../components/customer/CustomerShell";

/**
 * The customer app: Home, Bookings, Plans and Profile as bottom tabs on a
 * phone/tablet, a sidebar from 1024px (see CustomerShell).
 */
export default function CustomerLayout() {
  return (
    <CustomerShell>
      <Suspense fallback={<RouteFallback />}><PageTransition><Outlet /></PageTransition></Suspense>
    </CustomerShell>
  );
}
