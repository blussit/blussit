import { Outlet } from "react-router-dom";
import { Boxes, FolderTree, Image, Layers, LayoutDashboard, Package, Percent, Receipt, Settings, ShoppingCart, Star, Tags, Ticket } from "lucide-react";
import { DashboardShell, type NavEntry } from "../../../components/layout/DashboardShell";
import { WorkspaceSwitch } from "../../../components/admin/WorkspaceSwitch";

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
  return (
    <DashboardShell navItems={items} portalLabel="Super Admin · Shop" workspaceSwitch={<WorkspaceSwitch current="shop" />}>
      <Outlet />
    </DashboardShell>
  );
}
