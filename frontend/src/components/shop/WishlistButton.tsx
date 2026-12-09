import { Heart } from "lucide-react";
import { useNavigate, useLocation } from "react-router-dom";
import { useAuth } from "../../context/AuthContext";
import { useWishlist } from "../../hooks/useWishlist";
import { GOLD, NAVY } from "./tokens";

/** Top-of-page wishlist button (next to the cart). A visitor is sent to sign in first and returns here. */
export function WishlistButton({ className = "" }: { className?: string }) {
  const { user } = useAuth();
  const { ids } = useWishlist();
  const navigate = useNavigate();
  const location = useLocation();
  const go = () =>
    user?.role === "customer"
      ? navigate("/app/shop/wishlist")
      : navigate("/login", { state: { from: { pathname: location.pathname, search: location.search }, notice: "Sign in to see your wishlist." } });
  return (
    <button type="button" onClick={go} aria-label={ids.length ? `Wishlist, ${ids.length} saved` : "Wishlist"} className={`relative flex h-12 w-12 shrink-0 items-center justify-center rounded-full border bg-white transition-colors hover:bg-[#FAF6EC] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#B8902B] ${className}`} style={{ borderColor: GOLD, color: NAVY }}>
      <Heart className="h-5 w-5" strokeWidth={2} aria-hidden="true" />
      {ids.length > 0 && <span className="absolute -right-1 -top-1 flex h-5 min-w-5 items-center justify-center rounded-full px-1 text-[11px] font-bold text-white" style={{ backgroundColor: NAVY }}>{ids.length}</span>}
    </button>
  );
}
