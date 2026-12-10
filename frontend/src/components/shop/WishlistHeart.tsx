import { Heart } from "lucide-react";
import { useWishlist } from "../../hooks/useWishlist";

/** The heart on a product. Filled when it is on the signed-in customer's wishlist. */
export function WishlistHeart({ productId, className = "" }: { productId: string; className?: string }) {
  const { has, toggle } = useWishlist();
  const on = has(productId);
  return (
    <button
      type="button"
      aria-pressed={on}
      aria-label={on ? "Remove from wishlist" : "Add to wishlist"}
      onClick={(e) => {
        e.preventDefault();
        e.stopPropagation();
        toggle(productId);
      }}
      className={`flex h-9 w-9 items-center justify-center rounded-full bg-white/95 shadow-sm ring-1 ring-black/5 transition-transform active:scale-90 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#23408E] ${className}`}
    >
      <Heart className={`h-[18px] w-[18px] ${on ? "fill-[#E5484D] text-[#E5484D]" : "text-[#0F1A3A]"}`} strokeWidth={2} />
    </button>
  );
}
