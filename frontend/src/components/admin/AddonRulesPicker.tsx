/** Which washes an add-on is offered with, and for which car types of each. No rules = every wash. */
import { toTitle } from "../../lib/titleCase";
import { cn } from "../../lib/cn";
import { SegmentedTabs } from "../ui";
import type { AddonRule, Service } from "../../types";

interface Wash {
  id: string;
  ids: string[];
  name: string;
  types: string[];
}

/** One row per wash: its variants ("2 bikes", "3 bikes") are one choice. */
function washesOf(services: Service[], typeIds: string[]): Wash[] {
  const out = new Map<string, Wash>();
  for (const s of services) {
    if (s.is_addon) continue;
    const key = s.variant_group || s.id;
    const types = s.vehicle_types?.length ? s.vehicle_types.filter((t) => typeIds.includes(t)) : typeIds;
    const had = out.get(key);
    if (had) {
      had.ids.push(s.id);
      had.types = [...new Set([...had.types, ...types])];
    } else out.set(key, { id: s.id, ids: [s.id], name: s.variant_group ? s.name.split("(")[0].trim() : s.name, types });
  }
  return [...out.values()];
}

export function AddonRulesPicker({
  services,
  types,
  addonTypes,
  value,
  onChange,
}: {
  services: Service[];
  types: { id: string; name: string }[];
  /** The car types the add-on itself is sold for (empty = all). */
  addonTypes: string[];
  /** null = offered with every wash. */
  value: AddonRule[] | null;
  onChange: (v: AddonRule[] | null) => void;
}) {
  const typeIds = types.map((t) => t.id);
  const washes = washesOf(services, typeIds);
  const ruleOf = (w: Wash) => value?.find((r) => w.ids.includes(r.service_id));
  const without = (w: Wash) => (value ?? []).filter((r) => !w.ids.includes(r.service_id));
  const name = (id: string) => toTitle(types.find((t) => t.id === id)?.name ?? "");

  return (
    <div className="rounded-xl border border-dashed border-gray-300 p-4">
      <p className="mb-2 text-sm font-medium text-[var(--color-text-primary)]">Offered With</p>
      <SegmentedTabs
        label="Offered With"
        value={value === null ? "all" : "some"}
        onChange={(v) => onChange(v === "all" ? null : [])}
        tabs={[{ key: "all", label: "All Services" }, { key: "some", label: "Chosen Services" }]}
      />
      {value !== null && (
        <ul className="mt-3 space-y-2">
          {washes.map((w) => {
            const rule = ruleOf(w);
            // The add-on's own types narrow the choice; a bike extra on a car wash shares none, so show the wash's.
            const shared = addonTypes.length ? w.types.filter((t) => addonTypes.includes(t)) : w.types;
            const choices = shared.length ? shared : w.types;
            const chosen = rule?.vehicle_types.length ? rule.vehicle_types : choices;
            return (
              <li key={w.id} className="rounded-lg border border-[var(--color-card-border)] px-3 py-1">
                <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm font-medium">
                  <input
                    type="checkbox"
                    className="h-4 w-4 rounded border-gray-300"
                    checked={!!rule}
                    onChange={(e) => onChange(e.target.checked ? [...without(w), { service_id: w.id, vehicle_types: [] }] : without(w))}
                  />
                  {toTitle(w.name)}
                </label>
                {rule && choices.length > 1 && (
                  <div className="flex flex-wrap gap-1.5 pb-2" role="group" aria-label={`Car types for ${toTitle(w.name)}`}>
                    {choices.map((t) => {
                      const on = chosen.includes(t);
                      return (
                        <button
                          key={t}
                          type="button"
                          aria-pressed={on}
                          onClick={() => {
                            const next = on ? chosen.filter((x) => x !== t) : [...chosen, t];
                            if (!next.length) return; // untick the service instead
                            const every = choices.every((c) => next.includes(c));
                            onChange([...without(w), { service_id: rule.service_id, vehicle_types: every ? [] : next }]);
                          }}
                          className={cn(
                            "min-h-10 rounded-full border px-3 text-xs font-medium",
                            on ? "border-[var(--ui-ink,#0E1A33)] bg-[var(--color-primary-light)]" : "border-gray-200 bg-white text-gray-500",
                          )}
                        >
                          {name(t)}
                        </button>
                      );
                    })}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
