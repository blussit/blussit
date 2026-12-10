import { INR } from "../../public/landing/shared";
import { MUTED, RULE } from "../tokens";
import type { Quote } from "../../../api/shop";

/** The bill in full: original price, what came off it and why, then what is paid. */
export function PriceDetailsSkeleton() {
  return (
    <div className="shop-panel space-y-3 p-5" role="status" aria-label="Working out your total">
      {["w-1/3", "w-full", "w-full", "w-4/5", "w-full"].map((w, i) => <div key={i} className={`shop-skeleton h-4 ${w}`} />)}
    </div>
  );
}

export function PriceDetails({ q, count, working }: { q: Quote; count: number; working?: boolean }) {
  const onMrp = Math.max(0, q.mrp_total - q.subtotal);
  const saved = onMrp + q.discount + q.coupon_discount;
  const off = "flex justify-between gap-3 text-[#15803D]";
  return (
    <section className="relative overflow-hidden rounded-2xl border bg-white p-5" style={{ borderColor: RULE }} aria-label="Price details" aria-busy={working}>
      {working && <span className="shop-working" aria-hidden="true" />}
      <h2 className="text-[15px] font-bold">Price Details <span className="font-medium" style={{ color: MUTED }}>({count} {count === 1 ? "item" : "items"})</span></h2>
      <dl className={`shop-fade mt-3 space-y-2 text-[14px] tabular-nums ${working ? "opacity-50" : ""}`}>
        <div className="flex justify-between"><dt>{onMrp > 0 ? "Total MRP" : "Items Total"}</dt><dd className={onMrp > 0 ? "line-through" : ""} style={onMrp > 0 ? { color: MUTED } : undefined}>{INR(onMrp > 0 ? q.mrp_total : q.subtotal)}</dd></div>
        {onMrp > 0 && <div className={off}><dt>Discount On MRP</dt><dd>−{INR(onMrp)}</dd></div>}
        {onMrp > 0 && <div className="flex justify-between"><dt>Selling Price</dt><dd>{INR(q.subtotal)}</dd></div>}
        {q.discount > 0 && <div className={off}><dt>Offer{q.discount_label ? ` (${q.discount_label})` : ""}</dt><dd>−{INR(q.discount)}</dd></div>}
        {q.coupon_discount > 0 && <div className={off}><dt>Coupon{q.coupon ? ` (${q.coupon.code})` : ""}</dt><dd>−{INR(q.coupon_discount)}</dd></div>}
        <div className="flex justify-between"><dt>Delivery</dt><dd className={q.shipping_fee ? "" : "font-semibold text-[#15803D]"}>{q.shipping_fee ? INR(q.shipping_fee) : "Free"}</dd></div>
        {q.cod_fee > 0 && <div className="flex justify-between"><dt>Cash On Delivery Fee</dt><dd>{INR(q.cod_fee)}</dd></div>}
        <div className="flex items-baseline justify-between border-t pt-3 text-[16px] font-bold" style={{ borderColor: RULE }}><dt>Total</dt><dd className="text-[20px]">{INR(q.total)}</dd></div>
      </dl>
      {saved > 0 && <p className="mt-3 rounded-lg bg-[#F0FAF3] px-3 py-2 text-[13px] font-semibold text-[#15803D]">You save {INR(saved)} on this order</p>}
    </section>
  );
}
