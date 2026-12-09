import { ShoppingBag } from "lucide-react";
import { useCart } from "../../context/CartContext";
import { GOLD, NAVY } from "./tokens";

export function CartButton({ className = "" }: { className?: string }) {
  const { count, setOpen } = useCart();
  return (
    <button type="button" onClick={() => setOpen(true)} aria-label={count ? `Open cart, ${count} items` : "Open cart"} className={`relative flex h-12 w-12 shrink-0 items-center justify-center rounded-full border bg-white transition-colors hover:bg-[#FAF6EC] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#B8902B] ${className}`} style={{ borderColor: GOLD, color: NAVY }}>
      <ShoppingBag className="h-5 w-5" strokeWidth={2} aria-hidden="true" />
      {count > 0 && (
        <span className="absolute -right-1 -top-1 flex h-5 min-w-5 items-center justify-center rounded-full px-1 text-[11px] font-bold text-white" style={{ backgroundColor: NAVY }}>
          {count}
        </span>
      )}
    </button>
  );
}
