import { usePublicCoupons } from "../../api/coupons";

/** "Available Offers" under the coupon box: tap a code to apply it. Shows
 *  nothing when the admin has no coupon listed (or the list can't load). */
export function AvailableCoupons({ onPick }: { onPick: (code: string) => void }) {
  const { data } = usePublicCoupons();
  const usable = (data ?? []).filter((c) => !c.unavailable_reason).slice(0, 4);
  if (!usable.length) return null;
  return (
    <div className="mt-3" data-testid="available-coupons">
      <p className="mb-1.5 text-xs font-semibold text-[#5F6878]">Available Offers</p>
      <ul className="space-y-1.5">
        {usable.map((c) => (
          <li key={c.id}>
            <button
              type="button"
              onClick={() => onPick(c.code)}
              className="flex w-full items-center justify-between gap-3 rounded-xl border border-dashed border-[#CFB963] bg-[#FFFCF0] px-3 py-2 text-left hover:bg-[#FFF4CD]"
            >
              <span className="min-w-0">
                <span className="block font-mono-num text-[13px] font-bold tracking-wider text-[#0E1A33]">{c.code}</span>
                <span className="block truncate text-xs text-[#5F6878]">
                  {c.benefit}
                  {c.min_order_value > 0 ? ` · Min ₹${c.min_order_value}` : ""}
                </span>
              </span>
              <span className="shrink-0 text-xs font-bold text-[#0E1A33] underline underline-offset-2">Apply</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
