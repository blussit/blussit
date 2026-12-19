/**
 * One compact line, the same everywhere a staff-sold plan appears (plan cards,
 * Purchased Plans, a customer's plans, KPI plan lists): list price → paid, the
 * city's automatic discount, the staff's extra and who gave it.
 *   ₹1,600 → ₹1,268 · City Discount ₹80 · Extra Discount ₹252 (10% + ₹100) · By Rahul
 * Staff screens only — the customer sees the price paid, never who gave a discount.
 */
const rupees = (n?: number | null) => `₹${Math.round(Number(n || 0)).toLocaleString("en-IN")}`;

export interface PlanDiscountFields {
  list_price?: number | null;
  paid?: number | null;
  tier_discount?: number | null;
  extra_discount?: number | null;
  extra_percent?: number | null;
  extra_amount?: number | null;
  by_name?: string | null;
  by_role?: string | null;
}

export function PlanDiscountLine({ list_price, paid, tier_discount, extra_discount, extra_percent, extra_amount, by_name, by_role }: PlanDiscountFields) {
  const tier = Number(tier_discount || 0);
  const extra = Number(extra_discount || 0);
  if (tier <= 0 && extra <= 0) return null;
  const who = by_name || (by_role ? (by_role === "admin" ? "Admin" : "Manager") : "");
  const split = extra_percent ? ` (${extra_percent}%${extra_amount ? ` + ${rupees(extra_amount)}` : ""})` : "";
  return (
    <p className="text-xs text-gray-500" data-testid="plan-discount-line">
      {list_price != null && paid != null && list_price > paid ? (
        <>
          <span className="line-through">{rupees(list_price)}</span> → {rupees(paid)} ·{" "}
        </>
      ) : null}
      {tier > 0 ? `City Discount ${rupees(tier)}` : ""}
      {tier > 0 && extra > 0 ? " · " : ""}
      {extra > 0 ? `Extra Discount ${rupees(extra)}${split}` : ""}
      {extra > 0 && who ? ` · By ${who}` : ""}
    </p>
  );
}
