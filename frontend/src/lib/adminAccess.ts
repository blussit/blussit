/**
 * What a supervisor may open in the admin portal. The backend is the real
 * gate (app/core/permissions.py allow_section) — this only keeps the menu and
 * URLs honest, so a supervisor isn't shown pages whose calls would be refused.
 * Admin sees everything; a path not listed here is admin-only.
 */
import type { SupervisorSection, User } from "../types";

export type SectionAction = "view" | "edit";

/** admin, or a supervisor holding that section's permission. */
export function canAccess(user: User | null | undefined, section: SupervisorSection, action: SectionAction = "view"): boolean {
  if (!user) return false;
  if (user.role === "admin") return true;
  if (user.role !== "supervisor") return false;
  const grant = user.permissions?.[section];
  return !!grant && (action === "view" ? grant.view || grant.edit : grant.edit);
}

/** Longest matching prefix wins; `any` = a supervisor needs ANY one of them (view). */
const ACCESS: { path: string; any: SupervisorSection[] }[] = [
  { path: "/admin/bookings", any: ["bookings"] },
  { path: "/admin/whatsapp", any: ["whatsapp"] },
  { path: "/admin/service-centers", any: ["service_centers"] },
  { path: "/admin/holidays", any: ["service_centers"] },
  { path: "/admin/service-zones", any: ["service_zones"] },
  { path: "/admin/services", any: ["services"] },
  { path: "/admin/vehicle-types", any: ["services"] },
  { path: "/admin/combo-offers", any: ["services"] },
  { path: "/admin/purchased-plans", any: ["plans_societies"] },
  { path: "/admin/subscription-plans", any: ["plans_societies"] },
  { path: "/admin/society-plans", any: ["plans_societies"] },
  { path: "/admin/plan-enquiries", any: ["plans_societies"] },
  { path: "/admin/finance", any: ["finance"] },
  { path: "/admin/tax-report", any: ["finance"] },
  { path: "/admin/franchise", any: ["finance"] },
  { path: "/admin/complaints", any: ["customer_care"] },
  { path: "/admin/reviews", any: ["customer_care"] },
  { path: "/admin/contact-messages", any: ["customer_care"] },
  { path: "/admin/coverage-requests", any: ["customer_care"] },
  { path: "/admin/homepage", any: ["website"] },
  { path: "/admin/city-pages", any: ["website"] },
  { path: "/admin/website-content", any: ["website"] },
  { path: "/admin/shop/orders", any: ["shop_orders"] },
  { path: "/admin/shop/products", any: ["shop_inventory"] },
  { path: "/admin/shop/stock", any: ["shop_inventory"] },
  { path: "/admin/shop/categories", any: ["shop_inventory"] },
];

/** Always open to any signed-in staff. */
const OPEN = ["/admin/profile", "/admin/notifications", "/admin/shop/notifications"];

const withinPath = (pathname: string, base: string) => pathname === base || pathname.startsWith(`${base}/`);

/** Can this user open this admin path? Admin: always. Supervisor: only a listed, permitted one. */
export function canOpenAdminPath(user: User | null | undefined, pathname: string): boolean {
  if (!user) return false;
  if (user.role === "admin") return true;
  if (user.role !== "supervisor") return false;
  if (OPEN.some((p) => withinPath(pathname, p))) return true;
  // The KPI dashboard (exactly /admin) reads the reports endpoints.
  if (pathname === "/admin" || pathname === "/admin/") return canAccess(user, "reports");
  const rule = ACCESS.filter((r) => withinPath(pathname, r.path)).sort((a, b) => b.path.length - a.path.length)[0];
  return !!rule && rule.any.some((s) => canAccess(user, s));
}

/** Admin-only pages are hidden from a supervisor's menu: keep only the permitted ones. */
export function filterNavForUser<T extends { to: string }>(user: User | null | undefined, items: T[]): T[] {
  return user?.role === "supervisor" ? items.filter((i) => canOpenAdminPath(user, i.to)) : items;
}

const isShop = (path: string) => path.startsWith("/admin/shop");

/** Which admin workspace(s) a user can use at all. Admin: both. */
export function hasWorkspace(user: User | null | undefined, workspace: "bookings" | "shop"): boolean {
  if (user?.role === "admin") return true;
  if (user?.role !== "supervisor") return false;
  if (workspace === "bookings" && canAccess(user, "reports")) return true;
  return ACCESS.some((r) => isShop(r.path) === (workspace === "shop") && canOpenAdminPath(user, r.path));
}

/** A supervisor's landing page: the first page their sections cover, in the workspace asked for. */
export function supervisorHome(user: User | null | undefined, workspace: "bookings" | "shop"): string | null {
  if (workspace === "bookings" && canAccess(user, "reports")) return "/admin";
  const hit = ACCESS.find((r) => isShop(r.path) === (workspace === "shop") && canOpenAdminPath(user, r.path));
  return hit?.path ?? null;
}
