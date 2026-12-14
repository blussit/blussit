import { useQuery } from "@tanstack/react-query";
import { Input } from "../ui";
import { serviceCenterApi } from "../../api/catalog";
import { toTitle } from "../../lib/titleCase";
import type { CityPrice } from "../../types";

const key = (name: string) => name.replace(/\./g, " ").trim().replace(/\s+/g, " ").toLowerCase();
type Mode = "same" | "own" | "off";
const modeOf = (s?: CityPrice): Mode => (!s ? "same" : s.available === false ? "off" : "own");
const COLUMNS = [["price", "vehicle_type_prices", "Price"], ["discounted_price", "vehicle_type_discounted_prices", "First Wash"], ["original_price", "vehicle_type_original_prices", "Actual"]] as const;

/**
 * City prices for a service or combo. The fields above are the primary prices (every city without its own sheet, and
 * visitors outside our cities); each city here can follow them, have its own, or not offer it.
 */
export function CityPricingEditor({ value, onChange, types, primary }: {
  value: Record<string, CityPrice>;
  onChange: (v: Record<string, CityPrice>) => void;
  types: { id: string; name: string }[];
  primary: CityPrice;
}) {
  const { data: served = [] } = useQuery({ queryKey: ["served-cities"], queryFn: serviceCenterApi.cities, staleTime: 60_000 });
  const cities = [...served.map((name) => ({ key: key(name), name })), ...Object.keys(value).filter((k) => !served.some((n) => key(n) === k)).map((k) => ({ key: k, name: toTitle(k) }))];
  if (!cities.length) return null;

  const setMode = (k: string, mode: Mode) => {
    const next = { ...value };
    if (mode === "same") delete next[k];
    else if (mode === "off") next[k] = { available: false };
    else next[k] = { ...structuredClone(primary), available: true }; // starts as a copy of the primary prices
    onChange(next);
  };
  const set = (k: string, patch: Partial<CityPrice>) => onChange({ ...value, [k]: { ...value[k], ...patch } });
  const num = (v: string) => (v.trim() === "" ? null : Number(v));

  return (
    <div className="rounded-xl border border-dashed border-gray-300 p-4">
      <p className="text-sm font-medium text-[var(--color-text-primary)]">City Prices</p>
      <p className="mb-3 text-xs text-[var(--color-text-secondary)]">The prices above are the primary prices. Change a city only if it differs.</p>
      <div className="space-y-3">
        {cities.map((c) => {
          const sheet = value[c.key];
          const mode = modeOf(sheet);
          return (
            <div key={c.key} className="rounded-lg border border-[#E4E9F1] p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-sm font-semibold">{c.name}</span>
                <select aria-label={`Prices in ${c.name}`} value={mode} onChange={(e) => setMode(c.key, e.target.value as Mode)} className="h-9 rounded-lg border border-[#D5DDEA] bg-white px-2.5 text-[13px] font-semibold">
                  <option value="same">Same As Primary</option>
                  <option value="own">Own Prices</option>
                  <option value="off">Not Offered Here</option>
                </select>
              </div>
              {mode === "own" && sheet && (
                <div className="mt-3 space-y-2">
                  <div className="grid grid-cols-4 gap-2 text-xs font-semibold text-[var(--color-text-secondary)]"><span>Vehicle</span>{COLUMNS.map(([, , label]) => <span key={label}>{label} (₹)</span>)}</div>
                  <div className="grid grid-cols-4 items-center gap-2">
                    <span className="text-sm">All Types</span>
                    {COLUMNS.map(([flat, , label]) => <Input key={flat} aria-label={`${c.name} ${label}`} type="number" min={0} step="any" required={flat === "price"} value={sheet[flat] ?? ""} onChange={(e) => set(c.key, { [flat]: num(e.target.value) })} />)}
                  </div>
                  {types.map((t) => (
                    <div key={t.id} className="grid grid-cols-4 items-center gap-2">
                      <span className="text-sm">{toTitle(t.name)}</span>
                      {COLUMNS.map(([flat, map, label]) => (
                        <Input
                          key={map}
                          aria-label={`${c.name} ${toTitle(t.name)} ${label}`}
                          type="number"
                          min={0}
                          step="any"
                          placeholder={sheet[flat] ? `₹${sheet[flat]}` : "-"}
                          value={sheet[map]?.[t.id] ?? ""}
                          onChange={(e) => {
                            const prices = { ...(sheet[map] ?? {}) };
                            if (e.target.value.trim() === "") delete prices[t.id];
                            else prices[t.id] = Number(e.target.value);
                            set(c.key, { [map]: prices });
                          }}
                        />
                      ))}
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
