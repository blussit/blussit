import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { shopAdminApi } from "../../../api/shopAdmin";

/** Tick products from the shop catalogue (search box + checklist). The order they are ticked in is kept. */
export function ProductPicker({ value, onChange, max = 40 }: { value: string[]; onChange: (ids: string[]) => void; max?: number }) {
  const [q, setQ] = useState("");
  const { data } = useQuery({ queryKey: ["shop-products-pick"], queryFn: () => shopAdminApi.products({ page_size: 100 }) });
  const all = data?.data ?? [];
  const shown = useMemo(() => all.filter((p) => !q.trim() || `${p.name} ${p.sku}`.toLowerCase().includes(q.trim().toLowerCase())), [all, q]);
  return (
    <div className="rounded-xl border border-[#E4E9F1]">
      <div className="relative border-b border-[#E4E9F1]">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400" aria-hidden="true" />
        <input aria-label="Search products to pick" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search products" className="h-10 w-full rounded-t-xl bg-transparent pl-9 pr-3 text-sm outline-none" />
      </div>
      <div className="max-h-48 space-y-0.5 overflow-y-auto p-1.5">
        {shown.length === 0 && <p className="p-2 text-sm text-[var(--color-text-secondary)]">No products found.</p>}
        {shown.map((p) => {
          const on = value.includes(p.id);
          return (
            <label key={p.id} className="flex min-h-9 cursor-pointer items-center gap-2.5 rounded-lg px-2 text-sm hover:bg-gray-50">
              <input type="checkbox" checked={on} disabled={!on && value.length >= max} onChange={() => onChange(on ? value.filter((x) => x !== p.id) : [...value, p.id])} />
              <span className="min-w-0 flex-1 truncate">{p.name}</span>
              <span className="text-xs text-[var(--color-text-secondary)]">{p.size_label}</span>
            </label>
          );
        })}
      </div>
      <p className="border-t border-[#E4E9F1] px-3 py-1.5 text-xs text-[var(--color-text-secondary)]">{value.length} picked</p>
    </div>
  );
}
