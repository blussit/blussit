import { useNavigate } from "react-router-dom";
import { ArrowRight, ShoppingBag, Trash2 } from "lucide-react";
import { ShopProductArt } from "./ShopProductArt";
import { INR } from "../public/landing/shared";
import { useCart } from "../../context/CartContext";
import { stockIssueText } from "../../lib/shop";
import { Sheet } from "./Sheet";
import { Stepper } from "./ProductCard";
import { IVORY, MUTED, NAVY, RULE, SERIF } from "./tokens";

/** The cart panel. Prices, names and availability are the server's quote, never what the browser remembers. */
export function CartDrawer() {
  const { open, setOpen, lines, quote, quoting, quoteFailed, retryQuote, setQty, remove } = useCart();
  const navigate = useNavigate();
  if (!open) return null;
  const close = () => setOpen(false);
  const blocked = !!quote?.issues.length;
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
                {quote ? INR(quote.subtotal - quote.discount) : "..."}
              </span>
            </div>
            {quote && quote.discount > 0 && <p className="text-[12px] font-semibold text-[#15803D]">You save {INR(quote.discount)}{quote.discount_label ? ` with ${quote.discount_label}` : ""}</p>}
            <p className="mt-1 text-[12px]" style={{ color: MUTED }}>
              {quote && quote.free_shipping_above > 0 && quote.shipping_fee > 0 ? `Add ${INR(Math.max(1, quote.free_shipping_above - (quote.subtotal - quote.discount)))} more for free delivery. ` : ""}Delivery is added at checkout.
            </p>
            <button
              type="button"
              disabled={!quote || blocked || quoting}
              onClick={() => {
                close();
                navigate("/checkout");
              }}
              className="btn-gold mt-3 flex h-12 w-full items-center justify-center gap-2 rounded-xl text-[15px] font-bold disabled:opacity-60 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0]"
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
      ) : !quote && quoteFailed ? (
        <div className="px-4 py-12 text-center" role="alert">
          <p className="text-[15px] font-semibold" style={{ color: NAVY }}>Couldn't Load Your Cart</p>
          <p className="mt-1 text-[13.5px]" style={{ color: MUTED }}>Check your connection. Your items are saved.</p>
          <button type="button" onClick={retryQuote} className="btn-gold mt-4 inline-flex h-11 items-center rounded-full px-6 text-[14px] font-bold" style={{ color: NAVY }}>Try Again</button>
        </div>
      ) : !quote ? (
        <p className="py-12 text-center text-[14px]" style={{ color: MUTED }}>Loading your cart</p>
      ) : (
        <>
          {blocked && <p className="mb-2 rounded-lg bg-[#FEF3F2] px-3 py-2 text-[13px] text-[#B42318]" role="alert">{stockIssueText(quote.issues[0].message)}</p>}
          <ul className="divide-y" style={{ borderColor: RULE }}>
            {quote.lines.map((l) => (
              <li key={`${l.kind}-${l.id}`} className="flex gap-3 py-4" style={{ borderColor: RULE }}>
                <span className="flex h-[84px] w-[72px] shrink-0 items-end justify-center rounded-xl pb-1.5" style={{ backgroundColor: IVORY }}>
                  <ShopProductArt p={{ id: l.id, name: l.name, size_label: l.size_label, images: l.image ? [l.image] : [], category: null }} className="h-[66px] w-auto" />
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="truncate text-[17px] font-semibold leading-tight" style={{ color: NAVY, fontFamily: SERIF }}>
                        {l.name}
                      </p>
                      <p className="text-[12.5px]" style={{ color: MUTED }}>
                        {[l.kind === "combo" ? "Combo" : "", l.size_label].filter(Boolean).join(" · ")}
                      </p>
                    </div>
                    <button type="button" onClick={() => remove(l.id, l.kind)} aria-label={`Remove ${l.name}`} className="-mr-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-[#94A3B8] transition-colors hover:bg-[#FEF2F2] hover:text-[#B42318]">
                      <Trash2 className="h-4 w-4" strokeWidth={2} />
                    </button>
                  </div>
                  <div className="mt-2 flex items-center justify-between">
                    <Stepper qty={l.qty} onChange={(q) => setQty(l.id, q, l.kind)} size="sm" />
                    <span className="text-[16px] font-bold" style={{ color: NAVY }}>
                      {INR(l.line_total)}
                    </span>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </Sheet>
  );
}
