import { SlidersHorizontal } from "lucide-react";
import { Select } from "../ui";
import { DatePicker } from "../ui/DatePicker";
import { PERIODS } from "../../lib/kpiPeriods";
import { centerLabel } from "../../lib/centerLabel";

export interface DashboardFilter {
  periodKey: string;
  custom: { start: string; end: string };
  /** "" = every city. */
  city: string;
  /** "" = every center (of the city, when one is picked). */
  centerId: string;
}

export interface CenterOption {
  id: string;
  name: string;
  city: string | null;
  status?: string | null;
  is_active?: boolean;
}

const chip = (on: boolean) =>
  `inline-flex min-h-9 items-center gap-1 rounded-full border px-3 text-xs font-semibold transition-colors ${
    on ? "border-[#0E1A33] bg-[#FFF4CD] text-[#0E1A33]" : "border-[#E4E9F1] bg-white text-[#5F6878] hover:border-[#0E1A33] hover:text-[#0E1A33]"
  }`;

/**
 * The one filter row of the admin dashboard: Period + City + Center. Everything below (tiles, charts, the Centers table, the
 * bridges) reads the same three choices, so no number can be on a different filter from its neighbour.
 */
export function DashboardFilters({
  value,
  onChange,
  centers,
  showCustom,
  onToggleCustom,
  allowAll = true,
}: {
  value: DashboardFilter;
  onChange: (next: DashboardFilter) => void;
  centers: CenterOption[];
  showCustom: boolean;
  onToggleCustom: (open: boolean) => void;
  /** false = the person is limited to some centers: they always see ONE of them (no company / city roll-up). */
  allowAll?: boolean;
}) {
  const cities = Array.from(new Set(centers.map((c) => c.city).filter((c): c is string => !!c))).sort();
  const inCity = value.city ? centers.filter((c) => c.city === value.city) : centers;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-1.5" role="radiogroup" aria-label="Period">
        {PERIODS.map((p) => (
          <button
            key={p.key}
            type="button"
            role="radio"
            aria-checked={value.periodKey === p.key}
            onClick={() => {
              onChange({ ...value, periodKey: p.key });
              onToggleCustom(false);
            }}
            className={chip(value.periodKey === p.key)}
          >
            {p.label}
          </button>
        ))}
        <button
          type="button"
          role="radio"
          aria-checked={value.periodKey === "custom"}
          onClick={() => {
            onToggleCustom(!showCustom);
            if (value.custom.start && value.custom.end) onChange({ ...value, periodKey: "custom" });
          }}
          className={chip(value.periodKey === "custom")}
        >
          <SlidersHorizontal className="h-3 w-3" /> Custom
        </button>
        {(allowAll ? cities.length > 1 || centers.length > 1 : centers.length > 1) && (
          <span className="ml-auto flex flex-wrap items-center gap-2">
            {allowAll && cities.length > 1 && (
              <Select
                compact
                aria-label="City"
                wrapperClassName="w-40"
                value={value.city}
                onChange={(e) => onChange({ ...value, city: e.target.value, centerId: "" })}
              >
                <option value="">All Cities</option>
                {cities.map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </Select>
            )}
            {centers.length > 1 && (
              <Select compact aria-label="Center" wrapperClassName="w-52" value={value.centerId} onChange={(e) => onChange({ ...value, centerId: e.target.value })}>
                {allowAll && <option value="">{value.city ? `All Centers In ${value.city}` : "All Centers"}</option>}
                {inCity.map((c) => (
                  <option key={c.id} value={c.id}>{centerLabel(c)}</option>
                ))}
              </Select>
            )}
          </span>
        )}
      </div>
      {showCustom && (
        <div className="flex flex-wrap items-end gap-3 rounded-2xl border border-[#E4E9F1] bg-white p-3.5">
          <DatePicker label="From" value={value.custom.start} onChange={(v) => onChange({ ...value, custom: { ...value.custom, start: v } })} />
          <DatePicker label="To" value={value.custom.end} onChange={(v) => onChange({ ...value, custom: { ...value.custom, end: v } })} />
          <button
            type="button"
            disabled={!value.custom.start || !value.custom.end}
            onClick={() => {
              onChange({ ...value, periodKey: "custom" });
              onToggleCustom(false);
            }}
            className="h-10 rounded-[10px] bg-[#FFDA05] px-4 text-sm font-bold text-[#0E1A33] transition-colors hover:bg-[#F0CC00] disabled:opacity-40"
          >
            Apply
          </button>
        </div>
      )}
    </div>
  );
}
