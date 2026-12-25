import { Suspense } from "react";
import { Outlet } from "react-router-dom";
import { RouteFallback } from "../../../components/shared/RouteFallback";
import { PageTransition } from "../../../components/shared/PageTransition";
import { Boxes, FolderTree, Image, Layers, LayoutDashboard, Package, Percent, Receipt, Settings, ShoppingCart, Star, Tags, Ticket } from "lucide-react";
import { DashboardShell, type NavEntry, type NavItem } from "../../../components/layout/DashboardShell";
import { WorkspaceSwitch } from "../../../components/admin/WorkspaceSwitch";
import { ShopLiveBar } from "../../../components/admin/shop/ShopLiveBar";
import { AdminAccessGate } from "../../../components/admin/AdminAccessGate";
import { useAuth } from "../../../context/AuthContext";
import { filterNavForUser, supervisorHome } from "../../../lib/adminAccess";

// The Shop workspace: its own sidebar, its own pages. Nothing here touches bookings.
const items: NavEntry[] = [
  { label: "Shop Dashboard", to: "/admin/shop", icon: LayoutDashboard, end: true },
  { label: "Home Banners", to: "/admin/shop/banners", icon: Image },
  { label: "Orders", to: "/admin/shop/orders", icon: Receipt },
  { label: "Cart Recovery", to: "/admin/shop/carts", icon: ShoppingCart },
  { label: "Products", to: "/admin/shop/products", icon: Package },
  { label: "Stock", to: "/admin/shop/stock", icon: Boxes },
  { label: "Categories", to: "/admin/shop/categories", icon: FolderTree },
  { label: "Product Groups", to: "/admin/shop/groups", icon: Layers },
  { label: "Combos", to: "/admin/shop/combos", icon: Tags },
  { label: "Offers", to: "/admin/shop/offers", icon: Percent },
  { label: "Coupons", to: "/admin/shop/coupons", icon: Ticket },
  { label: "Reviews", to: "/admin/shop/reviews", icon: Star },
  { label: "Shop Settings", to: "/admin/shop/settings", icon: Settings },
];

export default function AdminShopLayout() {
  const { user } = useAuth();
  // A supervisor sees only the shop pages their sections cover (orders, products, stock, categories).
  const visible = filterNavForUser(user, items as NavItem[]);
  return (
    <DashboardShell navItems={visible} portalLabel={user?.role === "supervisor" ? "Supervisor · Shop" : "Super Admin · Shop"} workspaceSwitch={<WorkspaceSwitch current="shop" />}>
      <AdminAccessGate home={supervisorHome(user, "shop") ?? supervisorHome(user, "bookings") ?? "/admin/profile"} front="/admin/shop">
        <ShopLiveBar />
      <Suspense fallback={<RouteFallback />}><PageTransition><Outlet /></PageTransition></Suspense>
      </AdminAccessGate>
    </DashboardShell>
  );
}
