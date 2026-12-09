import { Outlet } from "react-router-dom";
import { Boxes, FolderTree, LayoutDashboard, Package } from "lucide-react";
import { DashboardShell, type NavEntry } from "../../../components/layout/DashboardShell";
import { WorkspaceSwitch } from "../../../components/admin/WorkspaceSwitch";

// The Shop workspace: its own sidebar, its own pages. Nothing here touches bookings.
const items: NavEntry[] = [
  { label: "Shop Dashboard", to: "/admin/shop", icon: LayoutDashboard, end: true },
  { label: "Products", to: "/admin/shop/products", icon: Package },
  { label: "Stock", to: "/admin/shop/stock", icon: Boxes },
  { label: "Categories", to: "/admin/shop/categories", icon: FolderTree },
];

export default function AdminShopLayout() {
  return (
    <DashboardShell navItems={items} portalLabel="Super Admin · Shop" workspaceSwitch={<WorkspaceSwitch current="shop" />}>
      <Outlet />
    </DashboardShell>
  );
}
