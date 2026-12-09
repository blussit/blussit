import { NavLink } from "react-router-dom";
import { ListChecks, ShoppingBag } from "lucide-react";

/** The admin's two separate workspaces. Bookings and the Shop never share screens: this toggle is the only link between them. */
export function WorkspaceSwitch({ current }: { current: "bookings" | "shop" }) {
  const base = "flex flex-1 items-center justify-center gap-1.5 rounded-lg px-2 py-2 text-[13px] font-semibold transition-colors";
  const on = "bg-[#0E1A33] text-white shadow-sm";
  const off = "text-[#5F6878] hover:bg-white";
  return (
    <div className="flex gap-1 rounded-xl bg-[#EEF3FA] p-1" role="group" aria-label="Workspace">
      <NavLink to="/admin" end className={`${base} ${current === "bookings" ? on : off}`} aria-current={current === "bookings" ? "page" : undefined}>
        <ListChecks className="h-4 w-4" aria-hidden="true" /> Bookings
      </NavLink>
      <NavLink to="/admin/shop" className={`${base} ${current === "shop" ? on : off}`} aria-current={current === "shop" ? "page" : undefined}>
        <ShoppingBag className="h-4 w-4" aria-hidden="true" /> Shop
      </NavLink>
    </div>
  );
}
