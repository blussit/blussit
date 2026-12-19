import { Suspense } from "react";
import { Outlet } from "react-router-dom";
import { RouteFallback } from "../../components/shared/RouteFallback";
import { CaptainShell } from "../../components/captain/CaptainShell";
import { CaptainI18nProvider } from "../../context/i18n/CaptainI18nContext";

/** Captain app: Today · Jobs · Earnings · Profile (see CaptainShell). */
export default function CaptainLayout() {
  return (
    <CaptainI18nProvider>
      <CaptainShell>
        <Suspense fallback={<RouteFallback />}><Outlet /></Suspense>
      </CaptainShell>
    </CaptainI18nProvider>
  );
}
