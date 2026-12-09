import { Link, useNavigate } from "react-router-dom";
import { ArrowRight, ShoppingBag, Trash2 } from "lucide-react";
import { ProductArt } from "../public/ProductArt";
import { INR } from "../public/landing/shared";
import { useCart } from "../../context/CartContext";
import { Sheet } from "./Sheet";
import { Stepper } from "./ProductCard";
import { IVORY, MUTED, NAVY, RULE, SERIF } from "./tokens";

/** The cart panel. Rendered by the shop pages; open state lives in the cart context. */
export function CartDrawer() {
  const { open, setOpen, lines, subtotal, setQty, remove } = useCart();
  const navigate = useNavigate();
  if (!open) return null;
  const close = () => setOpen(false);
  return (
    <Sheet
      title="Your Cart"
      side="right"
      onClose={close}
      footer={
        lines.length > 0 && (
          <>
            <div className="flex items-baseline justify-between">
              <span className="text-[14px]" style={{ color: MUTED }}>
                Subtotal
              </span>
              <span className="text-[22px] font-bold" style={{ color: NAVY }}>
                {INR(subtotal)}
              </span>
            </div>
            <p className="mt-1 text-[12px]" style={{ color: MUTED }}>
              Delivery and taxes are confirmed at checkout.
            </p>
            <button
              type="button"
              onClick={() => {
                close();
                navigate("/checkout");
              }}
              className="btn-gold mt-3 flex h-12 w-full items-center justify-center gap-2 rounded-xl text-[15px] font-bold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0]"
              style={{ color: NAVY }}
            >
              Continue To Checkout
              <ArrowRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
            </button>
          </>
        )
      }
    >
      {lines.length === 0 ? (
        <div className="flex flex-col items-center px-4 py-12 text-center">
          <span className="flex h-16 w-16 items-center justify-center rounded-full" style={{ backgroundColor: IVORY }}>
            <ShoppingBag className="h-7 w-7" style={{ color: NAVY }} strokeWidth={1.8} aria-hidden="true" />
          </span>
          <p className="mt-4 text-[22px] font-semibold" style={{ color: NAVY, fontFamily: SERIF }}>
            Your Cart Is Empty
          </p>
          <p className="mt-1 text-[14px]" style={{ color: MUTED }}>
            Add a product to get started.
          </p>
          <button type="button" onClick={close} className="mt-5 text-[14px] font-semibold underline underline-offset-4" style={{ color: NAVY }}>
            Keep Shopping
          </button>
        </div>
      ) : (
        <ul className="divide-y" style={{ borderColor: RULE }}>
          {lines.map(({ product: p, qty }) => (
            <li key={p.id} className="flex gap-3 py-4" style={{ borderColor: RULE }}>
              <Link to={`/products/${p.id}`} onClick={close} className="flex h-[84px] w-[72px] shrink-0 items-end justify-center rounded-xl pb-1.5" style={{ backgroundColor: IVORY }} aria-label={p.name}>
                <ProductArt product={p} className="h-[66px] w-auto" />
              </Link>
              <div className="min-w-0 flex-1">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-[17px] font-semibold leading-tight" style={{ color: NAVY, fontFamily: SERIF }}>
                      {p.name}
                    </p>
                    <p className="text-[12.5px]" style={{ color: MUTED }}>
                      {p.size}
                    </p>
                  </div>
                  <button type="button" onClick={() => remove(p.id)} aria-label={`Remove ${p.name}`} className="-mr-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-[#94A3B8] transition-colors hover:bg-[#FEF2F2] hover:text-[#B42318]">
                    <Trash2 className="h-4 w-4" strokeWidth={2} />
                  </button>
                </div>
                <div className="mt-2 flex items-center justify-between">
                  <Stepper qty={qty} onChange={(q) => setQty(p.id, q)} size="sm" />
                  <span className="text-[16px] font-bold" style={{ color: NAVY }}>
                    {INR(p.price * qty)}
                  </span>
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </Sheet>
  );
}
