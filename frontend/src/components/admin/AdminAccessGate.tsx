import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "../../context/AuthContext";
import { canOpenAdminPath } from "../../lib/adminAccess";

/**
 * Wraps an admin layout's page area. Admin passes straight through; a
 * supervisor opening a page their sections don't cover sees one short panel
 * (or lands on their first permitted page when they open the portal's front door).
 */
export function AdminAccessGate({ children, home, front }: { children: ReactNode; home: string | null; front: string }) {
  const { user } = useAuth();
  const { pathname } = useLocation();
  if (user?.role !== "supervisor" || canOpenAdminPath(user, pathname)) return <>{children}</>;
  if (home && home !== pathname && (pathname === front || pathname === `${front}/`)) return <Navigate to={home} replace />;
  return (
    <div className="mx-auto max-w-md rounded-2xl border border-[#E4E9F1] bg-white p-8 text-center">
      <p className="text-[17px] font-bold text-[#0E1A33]">You Don't Have Access To This</p>
      <p className="mt-1 text-sm text-[#5F6878]">Ask the admin if you need it.</p>
    </div>
  );
}
