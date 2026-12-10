import { Check } from "lucide-react";
import { Sheet } from "./Sheet";
import { DEFAULT_FILTERS, PRICE_LABELS, SORT_LABELS, type PriceBand, type ShopFilters, type SortKey } from "../../lib/shop";
import { GOLD, MUTED, NAVY } from "./tokens";

function Group<T extends string>({ label, value, options, onPick }: { label: string; value: T; options: Record<T, string>; onPick: (v: T) => void }) {
  return (
    <fieldset className="mt-5">
      <legend className="text-[15px] font-bold" style={{ color: NAVY }}>
        {label}
      </legend>
      <div className="mt-2.5 flex flex-wrap gap-2">
        {(Object.keys(options) as T[]).map((k) => {
          const on = value === k;
          return (
            <button key={k} type="button" aria-pressed={on} onClick={() => onPick(k)} className="inline-flex min-h-10 items-center gap-1.5 rounded-full border px-4 text-[13.5px] font-semibold transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#23408E]" style={on ? { borderColor: GOLD, backgroundColor: "#F5F6FA", color: NAVY } : { borderColor: "#E5E7EB", color: MUTED }}>
              {on && <Check className="h-3.5 w-3.5" strokeWidth={3} aria-hidden="true" />}
              {options[k]}
            </button>
          );
        })}
      </div>
    </fieldset>
  );
}

/** Sort, price band and availability. Changes apply live; Show Results just closes the sheet. */
export function FilterSheet({ filters, onChange, onClose, resultCount }: { filters: ShopFilters; onChange: (f: ShopFilters) => void; onClose: () => void; resultCount: number }) {
  return (
    <Sheet
      title="Filters"
      onClose={onClose}
      footer={
        <div className="flex items-center gap-3">
          <button type="button" onClick={() => onChange({ ...DEFAULT_FILTERS, q: filters.q, category: filters.category })} className="text-[14px] font-semibold underline underline-offset-4" style={{ color: NAVY }}>
            Clear All
          </button>
          <button type="button" onClick={onClose} className="shop-gold ml-auto h-12 flex-1 rounded-xl text-[15px] font-bold" style={{ color: NAVY }}>
            Show {resultCount} {resultCount === 1 ? "Product" : "Products"}
          </button>
        </div>
      }
    >
      <Group<SortKey> label="Sort By" value={filters.sort} options={SORT_LABELS} onPick={(sort) => onChange({ ...filters, sort })} />
      <Group<PriceBand> label="Price" value={filters.price} options={PRICE_LABELS} onPick={(price) => onChange({ ...filters, price })} />
      <fieldset className="mt-5 pb-2">
        <legend className="text-[15px] font-bold" style={{ color: NAVY }}>
          Availability
        </legend>
        <label className="mt-2.5 flex min-h-11 cursor-pointer items-center gap-3 text-[14px]" style={{ color: NAVY }}>
          <input type="checkbox" checked={filters.inStockOnly} onChange={(e) => onChange({ ...filters, inStockOnly: e.target.checked })} className="h-5 w-5 accent-[#23408E]" />
          In Stock Only
        </label>
      </fieldset>
    </Sheet>
  );
}
