import { useEffect } from "react";
import { NavLink } from "react-router-dom";
import { Heart, Home, ShoppingBag, Store, User } from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { useCart } from "../../context/CartContext";
import { GOLD, NAVY } from "./tokens";

/** The signed-in customer's bottom bar on shop pages (phones): Home, Shop, Wishlist, Bag, Profile. */
export function ShopBottomBar() {
  const { user } = useAuth();
  const { count, setOpen } = useCart();
  const show = user?.role === "customer";
  useEffect(() => {
    if (!show) return;
    document.documentElement.dataset.shopbar = "1"; // lifts the floating Call/WhatsApp buttons above the bar
    return () => {
      delete document.documentElement.dataset.shopbar;
    };
  }, [show]);
  if (!show) return null;
  const item = "relative flex min-h-[56px] flex-1 flex-col items-center justify-center gap-0.5 text-[11px] font-semibold";
  const cls = ({ isActive }: { isActive: boolean }) => `${item} ${isActive ? "" : "opacity-60"}`;
  return (
    <>
      <div className="h-[72px] md:hidden" aria-hidden="true" />
      <nav aria-label="Shop menu" className="fixed inset-x-0 bottom-0 z-40 border-t bg-white pb-[env(safe-area-inset-bottom)] shadow-[0_-8px_24px_rgba(14,26,51,0.08)] md:hidden" style={{ borderColor: "#EADFC0", color: NAVY }}>
        <div className="mx-auto flex max-w-md">
          <NavLink to="/" end className={cls}><Home className="h-5 w-5" />Home</NavLink>
          <NavLink to="/products" className={cls}><Store className="h-5 w-5" />Shop</NavLink>
          <NavLink to="/app/shop/wishlist" className={cls}><Heart className="h-5 w-5" />Wishlist</NavLink>
          <button type="button" onClick={() => setOpen(true)} className={`${item} opacity-60`} aria-label={count ? `Bag, ${count} items` : "Bag"}>
            <ShoppingBag className="h-5 w-5" />
            {count > 0 && <span className="absolute right-[26%] top-1 flex h-4 min-w-4 items-center justify-center rounded-full px-1 text-[10px] font-bold text-white" style={{ backgroundColor: GOLD }}>{count}</span>}
            Bag
          </button>
          <NavLink to="/app/profile" className={cls}><User className="h-5 w-5" />Profile</NavLink>
        </div>
      </nav>
    </>
  );
}
