/**
 * The pieces every "Build Your Plan" screen shares (customer, visitor, manager,
 * admin): the car-type chips, one row per wash with a count stepper, and the
 * price summary. Prices are only ever shown from the server's quote — the
 * client never works a total out.
 */
import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { Minus, Plus } from "lucide-react";
import { catalogApi, vehicleTypeApi } from "../../api/catalog";
import { planBuilderApi, PLAN_BUILD_CONFIG_KEY, type PlanBuildQuote, type PlanBuildQuoteBody, type PlanTier } from "../../api/planBuilder";
import { VehicleIcon } from "../shared/VehicleIcon";
import { useDebouncedValue } from "../shared/ListControls";
import { getErrorMessage } from "../../lib/api-client";
import { baseGroups, bikeTypeIds } from "../../lib/serviceMix";
import { INR, titleCase } from "../public/landing/shared";
import type { Service, VehicleTypeOption } from "../../types";
import { DiscountBreakdown } from "./ExtraDiscount";

const NAVY = "#0E1A33";
const BLUE = "#0A66F0";
const MUTED = "#5F6878";

export const BUILD_CARD = "rounded-[20px] border border-[#E4E9F1] bg-white shadow-[0_6px_22px_rgba(15,30,60,0.05)]";
export const BUILD_GOLD = "btn-gold inline-flex h-12 w-full items-center justify-center gap-2 rounded-full px-6 text-[15px] font-bold disabled:cursor-not-allowed disabled:opacity-50";

export function useBuildConfig(city = "") {
  return useQuery({ queryKey: [...PLAN_BUILD_CONFIG_KEY, city], queryFn: () => planBuilderApi.config(city), staleTime: 5 * 60 * 1000 });
}

/** Car types a plan can be built for (bikes are not sold as plans). */
export function useBuildTypes(): VehicleTypeOption[] {
  const { data } = useQuery({ queryKey: ["vehicle-types"], queryFn: () => vehicleTypeApi.list() });
  return useMemo(() => {
    const bikes = bikeTypeIds(data);
    return (data ?? []).filter((t) => t.is_active !== false && !bikes.has(t.id)).sort((a, b) => (a.display_order ?? 0) - (b.display_order ?? 0));
  }, [data]);
}

/** Every wash this city sells, at this city's prices. `anyCity`: with no city chosen, the primary prices (the website). */
export function useBuildMenu(city: string, anyCity = false) {
  return useQuery({
    queryKey: ["plan-build-menu", city],
    queryFn: () => catalogApi.services({ page_size: 100, city }),
    enabled: anyCity || !!city,
    staleTime: 2 * 60 * 1000,
    placeholderData: (prev) => prev,
    select: (page) => page.data,
  });
}

/** The washes for one car type, one per product (variants collapsed). */
export function washesFor(menu: Service[] | undefined, typeId: string): Service[] {
  return typeId && menu ? baseGroups(menu, typeId).map((g) => g.primary) : [];
}

/** A live, debounced quote of the whole plan — the server's price, never ours. */
export function useBuildQuote(body: PlanBuildQuoteBody | null) {
  const key = body ? JSON.stringify(body) : "";
  const settled = useDebouncedValue(key, 350);
  const query = useQuery({
    queryKey: ["plan-build-quote", settled],
    queryFn: () => planBuilderApi.quote(JSON.parse(settled) as PlanBuildQuoteBody),
    enabled: !!settled,
    placeholderData: (prev) => prev,
    retry: false,
    staleTime: 0,
  });
  const waiting = key !== settled || query.isFetching;
  return {
    quote: key && !query.isError ? query.data ?? null : null,
    error: key && query.isError && !waiting ? getErrorMessage(query.error) : "",
    pending: !!key && waiting,
    refetch: () => query.refetch(),
  };
}

/** The washes in the plan, as the API wants them. */
export function itemsOf(counts: Record<string, number>) {
  return Object.entries(counts)
    .filter(([, n]) => n > 0)
    .map(([service_id, count]) => ({ service_id, count }));
}

export function CarTypeChips({ types, typeId, onType }: { types: VehicleTypeOption[]; typeId: string; onType: (id: string) => void }) {
  return (
    <div role="group" aria-label="Car type" className="flex flex-wrap gap-2">
      {types.map((t) => {
        const on = t.id === typeId;
        return (
          <button
            key={t.id}
            type="button"
            aria-pressed={on}
            onClick={() => onType(t.id)}
            className={`inline-flex h-11 items-center gap-2 rounded-full border px-4 text-[14.5px] font-semibold transition-colors ${
              on ? "border-[#0E1A33] bg-[#EEF4FF] text-[#0E1A33]" : "border-[#D6DEEA] bg-white text-[#3A4660] hover:border-[#0E1A33]"
            }`}
          >
            <VehicleIcon vehicleTypeId={t.id} className="h-4 w-4" />
            {titleCase(t.name)}
          </button>
        );
      })}
    </div>
  );
}

function Stepper({ value, max, onChange, label }: { value: number; max: number; onChange: (n: number) => void; label: string }) {
  const btn = "flex h-10 w-10 items-center justify-center rounded-full border border-[#D6DEEA] bg-white text-[#0E1A33] transition-colors hover:border-[#0E1A33] disabled:opacity-35 disabled:hover:border-[#D6DEEA]";
  return (
    <div className="flex shrink-0 items-center gap-1.5">
      <button type="button" aria-label={`Fewer ${label}`} disabled={value <= 0} onClick={() => onChange(value - 1)} className={btn}>
        <Minus className="h-4 w-4" aria-hidden="true" />
      </button>
      <span className="w-8 text-center text-[16px] font-extrabold tabular-nums" aria-live="polite">
        {value}
      </span>
      <button type="button" aria-label={`More ${label}`} disabled={value >= max} onClick={() => onChange(value + 1)} className={btn}>
        <Plus className="h-4 w-4" aria-hidden="true" />
      </button>
    </div>
  );
}

const QUICK_COUNTS = [2, 4, 8];

/** One row per wash: its name, its per-wash price once quoted, quick 2 · 4 · 8 chips and a stepper for any number. */
export function WashRows({
  washes,
  counts,
  onCount,
  max,
  quote,
}: {
  washes: Service[];
  counts: Record<string, number>;
  onCount: (serviceId: string, n: number) => void;
  max: number;
  quote: PlanBuildQuote | null;
}) {
  return (
    <ul className="divide-y divide-[#EDF1F7] rounded-[16px] border border-[#E4E9F1] bg-white">
      {washes.map((s) => {
        const line = quote?.lines.find((l) => l.service_id === s.id);
        const n = counts[s.id] || 0;
        return (
          <li key={s.id} className="px-4 py-3">
            <div className="flex items-center justify-between gap-3">
              <div className="min-w-0">
                <p className="truncate text-[15px] font-bold" style={{ color: NAVY }}>
                  {titleCase(s.name)}
                </p>
                {line && n > 0 && (
                  <p className="text-[13px]" style={{ color: MUTED }}>
                    {INR(line.unit_price)} Each
                  </p>
                )}
              </div>
              <Stepper value={n} max={max} onChange={(v) => onCount(s.id, v)} label={titleCase(s.name)} />
            </div>
            <div className="mt-2 flex gap-2" role="group" aria-label={`Quick count for ${titleCase(s.name)}`}>
              {QUICK_COUNTS.filter((q) => q <= max).map((q) => (
                <button
                  key={q}
                  type="button"
                  aria-pressed={n === q}
                  onClick={() => onCount(s.id, q)}
                  className={`h-9 min-w-[48px] rounded-full border px-3 text-[13.5px] font-bold tabular-nums transition-colors ${
                    n === q ? "border-[#0E1A33] bg-[#EEF4FF] text-[#0E1A33]" : "border-[#D6DEEA] bg-white text-[#3A4660] hover:border-[#0E1A33]"
                  }`}
                >
                  {q}
                </button>
              ))}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

/** "4+ Washes 5% Off · 8+ 10% Off" — one quiet line before anything is picked. */
export function TierHint({ tiers }: { tiers: PlanTier[] }) {
  if (!tiers.length) return null;
  return (
    <p className="mt-2 text-[13.5px]" style={{ color: MUTED }}>
      {tiers.map((t) => `${t.min_washes}+ Washes ${t.percent}% Off`).join(" · ")}
    </p>
  );
}

/** Washes, discount, the nudge to the next tier, and one big total. */
export function PlanSummary({ quote, pending, error }: { quote: PlanBuildQuote | null; pending: boolean; error: string }) {
  if (error) {
    return (
      <p role="alert" className="rounded-[14px] bg-[#FEF2F2] px-4 py-3 text-[14px] font-medium text-[#B91C1C]">
        {error}
      </p>
    );
  }
  if (!quote) {
    return pending ? <div className="h-[104px] animate-pulse rounded-[16px] bg-[#EEF1F5]" aria-busy="true" aria-label="Working out your price" /> : null;
  }
  return (
    <div className={`rounded-[16px] bg-[#F6F8FC] p-4 transition-opacity ${pending ? "opacity-60" : ""}`} data-testid="plan-summary">
      <ul className="mb-3 space-y-1 border-b border-[#E4E9F1] pb-3 text-[14px]" aria-label="Your washes">
        {quote.lines.map((l) => (
          <li key={l.service_id} className="flex items-baseline justify-between gap-3">
            <span className="min-w-0 truncate font-semibold" style={{ color: NAVY }}>
              {titleCase(l.name)} <span className="font-medium tabular-nums" style={{ color: MUTED }}>· {l.count} × {INR(l.unit_price)}</span>
            </span>
            <span className="shrink-0 font-semibold tabular-nums" style={{ color: NAVY }}>
              {INR(l.line_total)}
            </span>
          </li>
        ))}
      </ul>
      {quote.extra_discount_total > 0 && (
        <DiscountBreakdown
          className="mb-3"
          steps={{
            subtotal: quote.subtotal, tierPercent: quote.discount_percent, tierAmount: quote.tier_discount_amount,
            extraPercent: quote.extra_discount_percent, extraPercentAmount: quote.extra_discount_percent_amount,
            extraAmount: quote.extra_discount_amount, extraTotal: quote.extra_discount_total, total: quote.total,
          }}
        />
      )}
      <div className="flex items-end justify-between gap-3">
        <div className="min-w-0 text-[14px]" style={{ color: MUTED }}>
          <p className="font-semibold" style={{ color: NAVY }}>
            {quote.total_washes} {quote.total_washes === 1 ? "Wash" : "Washes"} · {INR(quote.per_wash_effective)} Each
          </p>
          {quote.discount_percent > 0 && !quote.extra_discount_total && (
            <p className="mt-0.5 font-semibold text-[#15803D]">
              {quote.discount_percent}% Off · You Save {INR(quote.discount_amount)}
            </p>
          )}
        </div>
        <p className="font-display text-[34px] font-extrabold leading-none tabular-nums" style={{ color: NAVY }} data-testid="plan-total">
          {INR(quote.total)}
        </p>
      </div>
      {quote.next_tier && (
        <p className="mt-2 text-[13.5px] font-semibold" style={{ color: BLUE }}>
          Add {quote.next_tier.more_washes} More {quote.next_tier.more_washes === 1 ? "Wash" : "Washes"} For {quote.next_tier.percent}% Off
        </p>
      )}
    </div>
  );
}
