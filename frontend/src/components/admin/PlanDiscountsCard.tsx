import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, X } from "lucide-react";
import { planBuilderApi, PLAN_BUILD_CONFIG_KEY, PLAN_BUILD_SETTINGS_KEY, type PlanTier } from "../../api/planBuilder";
import { serviceCenterApi } from "../../api/catalog";
import { Button, Input, Switch } from "../ui";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { useCanEdit } from "../../hooks/useCanEdit";

const SETTINGS_KEY = PLAN_BUILD_SETTINGS_KEY;
/** The key the server stores a city under: spacing and case ignored. */
const cityKey = (name: string) => name.replace(/\./g, " ").split(/\s+/).filter(Boolean).join(" ").toLowerCase();
type Row = { min_washes: string; percent: string };

const toRows = (tiers: PlanTier[]): Row[] => tiers.map((t) => ({ min_washes: String(t.min_washes), percent: String(t.percent) }));

/** Same rules the server enforces: whole numbers, washes strictly rising, the discount never dropping, at most 90%. */
function problem(rows: Row[]): string {
  if (rows.length > 10) return "At most 10 tiers.";
  let prev: PlanTier | null = null;
  for (const r of rows) {
    const washes = Number(r.min_washes);
    const percent = Number(r.percent);
    if (!Number.isInteger(washes) || washes < 1) return "Washes must be a whole number, 1 or more.";
    if (!Number.isInteger(percent) || percent < 0 || percent > 90) return "A discount can be 0 to 90%.";
    if (prev && washes <= prev.min_washes) return "Each row needs more washes than the one above.";
    if (prev && percent < prev.percent) return "A bigger plan can't get a smaller discount.";
    prev = { min_washes: washes, percent };
  }
  return "";
}

const toTiers = (rows: Row[]): PlanTier[] => rows.map((r) => ({ min_washes: Number(r.min_washes), percent: Number(r.percent) }));

/** Admin: the discount a plan earns by its number of washes — one default, and each city may have its own — and the switch for the old fixed plans. */
export function PlanDiscountsCard() {
  const canEdit = useCanEdit("plans_societies");
  const queryClient = useQueryClient();
  const { push: pushToast } = useToast();
  const { data, isError } = useQuery({ queryKey: SETTINGS_KEY, queryFn: planBuilderApi.settings });
  const { data: cities } = useQuery({ queryKey: ["plan-card-cities"], queryFn: serviceCenterApi.cities, staleTime: 10 * 60_000 });
  const [rows, setRows] = useState<Row[]>([]);
  // "" = the default tiers; otherwise one city, which either follows the default or has its own.
  const [scope, setScope] = useState("");
  const [same, setSame] = useState(false);
  const stored = data ? (scope ? data.plan_discount_tiers_by_city?.[cityKey(scope)] : data.plan_discount_tiers) : undefined;

  useEffect(() => {
    if (!data) return;
    setSame(!!scope && !stored);
    setRows(toRows(stored ?? data.plan_discount_tiers));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, scope]);

  const save = useMutation({
    mutationFn: (body: Parameters<typeof planBuilderApi.saveSettings>[0]) => planBuilderApi.saveSettings(body),
    onSuccess: (saved) => {
      queryClient.setQueryData(SETTINGS_KEY, saved);
      void queryClient.invalidateQueries({ queryKey: PLAN_BUILD_CONFIG_KEY });
      void queryClient.invalidateQueries({ queryKey: ["public-plans"] });
      pushToast({ tone: "success", title: "Saved" });
    },
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  if (isError || !data) return null;
  const issue = same ? "" : problem(rows);
  const dirty = scope
    ? same
      ? !!stored
      : !stored || JSON.stringify(rows) !== JSON.stringify(toRows(stored))
    : JSON.stringify(rows) !== JSON.stringify(toRows(data.plan_discount_tiers));
  const saveTiers = () =>
    save.mutate(scope ? { plan_discount_tiers_by_city: { [scope]: same ? null : toTiers(rows) } } : { plan_discount_tiers: toTiers(rows) });
  const editable = canEdit && !same;
  const set = (i: number, key: keyof Row, value: string) => setRows((rs) => rs.map((r, j) => (j === i ? { ...r, [key]: value.replace(/\D/g, "").slice(0, 3) } : r)));

  return (
    <section className="rounded-2xl border border-[#E4E9F1] bg-white p-5" data-testid="plan-discounts-card">
      <h2 className="text-lg font-bold text-[var(--color-text-primary)]">Plan Discounts</h2>
      <p className="mt-0.5 text-sm text-[var(--color-text-secondary)]">The more washes a customer builds into a plan, the bigger the discount.</p>

      <div className="mt-4 flex flex-wrap gap-2" role="group" aria-label="Discounts for">
        {["", ...(cities ?? [])].map((c) => {
          const on = scope === c;
          const own = !!c && !!data.plan_discount_tiers_by_city?.[cityKey(c)];
          return (
            <button
              key={c || "default"}
              type="button"
              aria-pressed={on}
              onClick={() => setScope(c)}
              className={`h-9 rounded-full border px-4 text-sm font-semibold transition-colors ${on ? "border-[#0E1A33] bg-[#EEF4FF] text-[#0E1A33]" : "border-[#D6DEEA] bg-white text-[#3A4660] hover:border-[#0E1A33]"}`}
            >
              {c || "Default"}
              {own && <span className="ml-1.5 inline-block h-1.5 w-1.5 rounded-full bg-[#0A66F0] align-middle" aria-label="Has its own discounts" />}
            </button>
          );
        })}
      </div>

      {scope && (
        <div className="mt-3">
          <Switch checked={same} disabled={!canEdit || save.isPending} onChange={setSame} label="Same As Default" description={`Off: ${scope} gets its own discounts below.`} />
        </div>
      )}

      <div className="mt-4 space-y-2">
        {rows.map((r, i) => (
          <div key={i} className="flex items-end gap-2">
            <div className="w-32">
              <Input label={i === 0 ? "Washes From" : undefined} aria-label="Washes from" inputMode="numeric" value={r.min_washes} disabled={!editable} onChange={(e) => set(i, "min_washes", e.target.value)} />
            </div>
            <div className="w-32">
              <Input label={i === 0 ? "Discount %" : undefined} aria-label="Discount percent" inputMode="numeric" value={r.percent} disabled={!editable} onChange={(e) => set(i, "percent", e.target.value)} />
            </div>
            {editable && (
              <button type="button" aria-label="Remove this row" onClick={() => setRows((rs) => rs.filter((_, j) => j !== i))} className="mb-1 flex h-10 w-10 items-center justify-center rounded-full text-gray-500 hover:bg-gray-100">
                <X className="h-4 w-4" />
              </button>
            )}
          </div>
        ))}
        {!rows.length && <p className="text-sm text-[var(--color-text-secondary)]">No discounts — every plan is at full price.</p>}
      </div>

      {issue && <p className="mt-3 text-sm text-[var(--color-error)]">{issue}</p>}

      {canEdit && (
        <div className="mt-4 flex flex-wrap gap-2">
          {!same && (
            <Button variant="outline" size="sm" disabled={rows.length >= 10} onClick={() => setRows((rs) => [...rs, { min_washes: "", percent: "" }])}>
              <Plus className="h-4 w-4" /> Add Row
            </Button>
          )}
          <Button size="sm" disabled={!dirty || !!issue} isLoading={save.isPending} onClick={saveTiers}>
            {scope ? `Save ${scope} Discounts` : "Save Discounts"}
          </Button>
        </div>
      )}

      <div className="mt-5 border-t border-gray-100 pt-4">
        <Switch
          checked={data.fixed_plans_open}
          disabled={!canEdit || save.isPending}
          onChange={(next) => save.mutate({ fixed_plans_open: next })}
          label="Sell Fixed Plans"
          description="Off: customers only build their own plan. Existing plans keep working."
        />
      </div>
    </section>
  );
}
