/** The city switcher of the catalogue pages, and what one city's view shows. */
import { type ReactNode } from "react";
import { cn } from "../../../lib/cn";
import { toTitle } from "../../../lib/titleCase";
import { Badge, Button, EmptyState, SegmentedTabs, SwitchTrack } from "../../ui";
import { cashAllowedIn, citiesSelling, hasOwnIncludes, hasOwnPrice, offeredIn, pricesIn, type CityItem } from "./cityPrices";

export function CitySwitcher({ city, cities, onChange }: { city: string; cities: string[]; onChange: (city: string) => void }) {
  if (!cities.length) return null;
  return (
    <div>
      <SegmentedTabs label="City" value={city} onChange={onChange} tabs={[{ key: "", label: "Primary" }, ...cities.map((c) => ({ key: c, label: toTitle(c) }))]} />
      <p className="mt-1.5 text-xs text-[var(--color-text-secondary)]">
        {city ? `What ${toTitle(city)} sells, at its prices. Changes here stay in ${toTitle(city)}.` : "The standard list and prices. Every city without its own uses these."}
      </p>
    </div>
  );
}

/** "₹299", or one price per car type when they differ. */
export function PriceLine({ item, city, typeIds, typeName }: { item: CityItem; city: string; typeIds: string[]; typeName: (id: string) => string }) {
  const prices = pricesIn(item, city);
  const applicable = item.vehicle_types?.length ? item.vehicle_types.filter((id) => typeIds.includes(id)) : typeIds;
  const rows = applicable.map((id) => ({ id, price: prices.vehicle_type_prices?.[id] ?? prices.price }));
  if (!rows.length || rows.every((r) => r.price === rows[0].price))
    return <span className="font-mono-num text-sm font-semibold">₹{rows[0]?.price ?? prices.price}</span>;
  return (
    <span className="flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-[var(--color-text-secondary)]">
      {rows.map((r) => (
        <span key={r.id} className="whitespace-nowrap">
          {toTitle(typeName(r.id))} <span className="font-mono-num text-sm font-semibold text-[var(--color-text-primary)]">₹{r.price}</span>
        </span>
      ))}
    </span>
  );
}

/** One city's catalogue: what it sells (with an Offered switch and its price), then what it doesn't. */
export function CityCatalogueList<T extends CityItem>({
  items,
  city,
  cities,
  typeIds,
  typeName,
  onToggle,
  onToggleCash,
  onEditPrice,
  busyId,
  extraActions,
  emptyText,
  editLabel = "Edit Price",
}: {
  items: T[];
  city: string;
  cities: string[];
  typeIds: string[];
  typeName: (id: string) => string;
  onToggle: (item: T, offered: boolean) => void;
  onToggleCash: (item: T, allowed: boolean) => void;
  onEditPrice: (item: T) => void;
  busyId?: string | null;
  extraActions?: (item: T) => ReactNode;
  emptyText: string;
  /** "Edit Price" for combos; services also edit their lists here, so they say "Edit". */
  editLabel?: string;
}) {
  const sold = items.filter((i) => offeredIn(i, city));
  const off = items.filter((i) => !offeredIn(i, city));

  const row = (item: T) => {
    const offered = offeredIn(item, city);
    const onlyHere = item.primary_listed === false;
    return (
      <li key={item.id} data-testid="city-row" className="flex flex-wrap items-center gap-x-4 gap-y-2 p-3 sm:p-4">
        <div className={cn("min-w-0 flex-1 basis-56", !offered && "opacity-60")}>
          <p className="flex flex-wrap items-center gap-1.5 text-sm font-semibold">
            {toTitle(item.name)}
            {item.is_addon && <Badge className="px-2 py-0.5 text-[10px]">Add-On</Badge>}
            {!item.is_active && <Badge className="px-2 py-0.5 text-[10px]">Inactive</Badge>}
            {onlyHere ? (
              <Badge tone="info" className="px-2 py-0.5 text-[10px]">Only In {citiesSelling(item, cities).map(toTitle).join(", ") || "No City"}</Badge>
            ) : (
              offered && <Badge tone={hasOwnPrice(item, city) ? "info" : "neutral"} className="px-2 py-0.5 text-[10px]">{hasOwnPrice(item, city) ? "City Price" : "Same As Primary"}</Badge>
            )}
            {offered && hasOwnIncludes(item, city) && <Badge tone="info" className="px-2 py-0.5 text-[10px]">Custom Includes</Badge>}
          </p>
          <div className="mt-1"><PriceLine item={item} city={city} typeIds={typeIds} typeName={typeName} /></div>
        </div>
        <div className="flex w-full items-center gap-2 sm:w-auto">
          <button
            type="button"
            role="switch"
            aria-checked={offered}
            aria-label={`${toTitle(item.name)} offered in ${toTitle(city)}`}
            disabled={busyId === item.id}
            onClick={() => onToggle(item, !offered)}
            className="flex min-h-11 items-center gap-2 text-xs font-semibold disabled:opacity-60"
          >
            <SwitchTrack checked={offered} size="sm" /> Offered
          </button>
          {offered && !(item as { is_addon?: boolean }).is_addon && (
            <button
              type="button"
              role="switch"
              aria-checked={cashAllowedIn(item, city)}
              aria-label={`Cash on service for ${toTitle(item.name)} in ${toTitle(city)}`}
              disabled={busyId === item.id}
              onClick={() => onToggleCash(item, !cashAllowedIn(item, city))}
              className="flex min-h-11 items-center gap-2 text-xs font-semibold disabled:opacity-60 sm:mr-2"
            >
              <SwitchTrack checked={cashAllowedIn(item, city)} size="sm" /> Cash
            </button>
          )}
          <span className="mr-auto sm:hidden" />
          {extraActions?.(item)}
          {offered && (
            <Button size="sm" variant="outline" aria-label={`${editLabel} of ${toTitle(item.name)} in ${toTitle(city)}`} onClick={() => onEditPrice(item)}>
              {editLabel}
            </Button>
          )}
        </div>
      </li>
    );
  };

  const list = (rows: T[]) => <ul className="divide-y divide-gray-100 overflow-hidden rounded-2xl border border-[var(--color-card-border)] bg-white">{rows.map(row)}</ul>;

  return (
    <div className="space-y-5">
      {sold.length ? list(sold) : <EmptyState title={emptyText} />}
      {off.length > 0 && (
        <div>
          <h2 className="mb-2 text-sm font-semibold text-[var(--color-text-secondary)]">Not Offered In {toTitle(city)}</h2>
          {list(off)}
        </div>
      )}
    </div>
  );
}
