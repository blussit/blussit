import { Suspense } from "react";
import { Outlet } from "react-router-dom";
import { RouteFallback } from "../../components/shared/RouteFallback";
import { PageTransition } from "../../components/shared/PageTransition";
import { CaptainShell } from "../../components/captain/CaptainShell";
import { CaptainI18nProvider } from "../../context/i18n/CaptainI18nContext";

/** Captain app: Today · Jobs · Earnings · Profile (see CaptainShell). */
export default function CaptainLayout() {
  return (
    <CaptainI18nProvider>
      <CaptainShell>
        <Suspense fallback={<RouteFallback />}><PageTransition><Outlet /></PageTransition></Suspense>
      </CaptainShell>
    </CaptainI18nProvider>
  );
}
