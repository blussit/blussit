import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { Truck } from "lucide-react";
import { INR } from "../../public/landing/shared";
import { IVORY, NAVY, RULE } from "../tokens";
import type { Quote } from "../../../api/shop";
import "./couponCelebration.css";

// Remembers that this visit was short of free delivery, so reaching it is celebrated once, wherever the item was added.
const SHORT_KEY = "blussit:shop-delivery-short";

/** How far to free delivery; when it is reached, the truck drives in and a small notice says so. */
export function FreeDeliveryBar({ q, fresh }: { q: Quote; fresh: boolean }) {
  const goal = q.free_shipping_above;
  const have = q.subtotal - q.discount;
  const short = goal > 0 && q.shipping_fee > 0 && have < goal;
  const won = goal > 0 && q.shipping_fee === 0 && have >= goal;
  const [cheer, setCheer] = useState(false);

  useEffect(() => {
    if (!fresh) return; // a total still being worked out must not trigger anything
    try {
      if (short) sessionStorage.setItem(SHORT_KEY, "1");
      else if (won && sessionStorage.getItem(SHORT_KEY)) {
        sessionStorage.removeItem(SHORT_KEY);
        setCheer(true);
      }
    } catch { /* storage blocked: no celebration */ }
  }, [fresh, short, won]);
  useEffect(() => {
    if (!cheer) return;
    const t = window.setTimeout(() => setCheer(false), 2600);
    return () => window.clearTimeout(t);
  }, [cheer]);

  if (!short && !won) return null;
  return (
    <>
      <div className="overflow-hidden rounded-[16px] border px-4 py-3" style={{ borderColor: won ? "#BBE5C8" : RULE, backgroundColor: won ? "#F0FAF3" : IVORY, color: NAVY }} aria-live="polite">
        <p className={`flex items-center gap-2 text-[13.5px] font-semibold ${won ? "text-[#15803D]" : ""}`}>
          <Truck className={`h-[18px] w-[18px] shrink-0 ${cheer ? "delivery-truck" : ""}`} aria-hidden="true" />
          {won ? "Free delivery unlocked" : <span>Add <b>{INR(goal - have)}</b> more for free delivery</span>}
        </p>
        {short && (
          <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-white">
            <div className="h-full origin-left rounded-full bg-[#15803D] transition-transform duration-500 ease-out" style={{ transform: `scaleX(${Math.max(0.04, have / goal)})` }} />
          </div>
        )}
      </div>
      {cheer && createPortal(
        <div className="pointer-events-none fixed inset-x-0 top-20 z-[85] flex justify-center px-4" role="status">
          <p className="delivery-pill relative flex items-center gap-2 rounded-full bg-[#15803D] px-5 py-3 text-[14.5px] font-bold text-white shadow-[0_12px_30px_-8px_rgba(21,128,61,0.55)]">
            <Truck className="delivery-truck h-5 w-5" aria-hidden="true" />Free Delivery Unlocked
            {[...Array(8)].map((_, i) => <span key={i} aria-hidden="true" className="delivery-spark" style={{ "--turn": `${i * 45}deg` } as React.CSSProperties} />)}
          </p>
        </div>,
        document.body,
      )}
    </>
  );
}
