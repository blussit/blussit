/** One city's price for one service, add-on or combo: the same as primary, or its own per car type. */
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { getErrorMessage } from "../../../lib/api-client";
import { toTitle } from "../../../lib/titleCase";
import { Button, Input, Modal, SegmentedTabs } from "../../ui";
import type { CityPrice } from "../../../types";
import { hasOwnPrice, offeredIn, pricesIn, sheetOf, type CityItem } from "./cityPrices";
import { PriceLine } from "./CityViews";

const COLUMNS = [
  ["price", "vehicle_type_prices", "Price"],
  ["discounted_price", "vehicle_type_discounted_prices", "First Wash"],
  ["original_price", "vehicle_type_original_prices", "Actual"],
] as const;

interface Props {
  item: CityItem;
  city: string;
  /** Active car types this item is sold for. */
  types: { id: string; name: string }[];
  typeName: (id: string) => string;
  /** Combos carry no struck-through price. */
  showActual?: boolean;
  save: (sheet: CityPrice) => Promise<unknown>;
  onSaved: () => void;
  onClose: () => void;
}

export function CityPriceDialog({ item, city, types, typeName, showActual = true, save, onSaved, onClose }: Props) {
  const [own, setOwn] = useState(hasOwnPrice(item, city));
  const [sheet, setSheet] = useState<CityPrice>(() => pricesIn(item, city));
  const columns = showActual ? COLUMNS : COLUMNS.slice(0, 2);
  const cityName = toTitle(city);
  const standard = item.primary_listed === false ? "Standard Price" : "Same As Primary";
  const grid = showActual ? "grid-cols-[minmax(0,1.3fr)_repeat(3,minmax(0,1fr))]" : "grid-cols-[minmax(0,1.3fr)_repeat(2,minmax(0,1fr))]";

  const num = (v: string) => (v.trim() === "" ? null : Number(v));
  const mutation = useMutation({
    mutationFn: () => {
      const available = offeredIn(item, city);
      const prepaid_only = sheetOf(item, city)?.prepaid_only; // the city's Cash On Service setting is not a price
      if (!own) return save({ available, prepaid_only });
      // Only the car types on screen: a price kept for a type no longer sold would come back if it ever is.
      const kept = (m?: Record<string, number>) => Object.fromEntries(Object.entries(m ?? {}).filter(([id]) => types.some((t) => t.id === id)));
      return save({
        ...sheet,
        available,
        prepaid_only,
        vehicle_type_prices: kept(sheet.vehicle_type_prices),
        vehicle_type_discounted_prices: kept(sheet.vehicle_type_discounted_prices),
        vehicle_type_original_prices: kept(sheet.vehicle_type_original_prices),
      });
    },
    onSuccess: onSaved,
  });

  return (
    <Modal open onClose={onClose} title={`${toTitle(item.name)} · ${cityName}`} maxWidth="max-w-xl">
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          mutation.mutate();
        }}
      >
        <SegmentedTabs
          label={`Price in ${cityName}`}
          value={own ? "own" : "same"}
          onChange={(v) => setOwn(v === "own")}
          tabs={[{ key: "same", label: standard }, { key: "own", label: `${cityName} Price` }]}
        />
        {own ? (
          <div className="space-y-2">
            <div className={`grid gap-2 text-xs font-semibold text-[var(--color-text-secondary)] ${grid}`}>
              <span>Car Type</span>
              {columns.map(([, , label]) => <span key={label}>{label} (₹)</span>)}
            </div>
            <div className={`grid items-center gap-2 ${grid}`}>
              <span className="text-sm font-medium">All Types</span>
              {columns.map(([flat, , label]) => (
                <Input
                  key={flat}
                  aria-label={`${cityName} ${label}`}
                  type="number"
                  min={flat === "price" ? 1 : 0}
                  step="any"
                  required={flat === "price"}
                  value={sheet[flat] ?? ""}
                  onChange={(e) => setSheet((s) => ({ ...s, [flat]: num(e.target.value) }))}
                />
              ))}
            </div>
            {types.map((t) => (
              <div key={t.id} className={`grid items-center gap-2 ${grid}`}>
                <span className="text-sm">{toTitle(t.name)}</span>
                {columns.map(([flat, map, label]) => (
                  <Input
                    key={map}
                    aria-label={`${cityName} ${toTitle(t.name)} ${label}`}
                    type="number"
                    min={flat === "price" ? 1 : 0}
                    step="any"
                    placeholder={sheet[flat] != null ? String(sheet[flat]) : "-"}
                    value={sheet[map]?.[t.id] ?? ""}
                    onChange={(e) =>
                      setSheet((s) => {
                        const prices = { ...(s[map] ?? {}) };
                        if (e.target.value.trim() === "") delete prices[t.id];
                        else prices[t.id] = Number(e.target.value);
                        return { ...s, [map]: prices };
                      })
                    }
                  />
                ))}
              </div>
            ))}
            <p className="text-xs text-[var(--color-text-secondary)]">A blank car type uses the "All Types" price.</p>
          </div>
        ) : (
          <div className="rounded-xl bg-gray-50 p-3">
            <PriceLine item={{ ...item, city_pricing: {} }} city="" typeIds={types.map((t) => t.id)} typeName={typeName} />
          </div>
        )}
        {mutation.isError && <p className="text-sm text-[var(--color-error)]">{getErrorMessage(mutation.error)}</p>}
        <Button type="submit" className="w-full" isLoading={mutation.isPending}>Save For {cityName}</Button>
      </form>
    </Modal>
  );
}
