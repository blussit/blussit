import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, X } from "lucide-react";
import { planBuilderApi, PLAN_BUILD_CONFIG_KEY, type PlanTier } from "../../api/planBuilder";
import { Button, Input, Switch } from "../ui";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { useCanEdit } from "../../hooks/useCanEdit";

const SETTINGS_KEY = ["plan-build-settings"] as const;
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

/** Admin: the discount a plan earns by its number of washes, and the switch for the old fixed plans. */
export function PlanDiscountsCard() {
  const canEdit = useCanEdit("plans_societies");
  const queryClient = useQueryClient();
  const { push: pushToast } = useToast();
  const { data, isError } = useQuery({ queryKey: SETTINGS_KEY, queryFn: planBuilderApi.settings });
  const [rows, setRows] = useState<Row[]>([]);

  useEffect(() => {
    if (data) setRows(toRows(data.plan_discount_tiers));
  }, [data]);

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
  const issue = problem(rows);
  const dirty = JSON.stringify(rows) !== JSON.stringify(toRows(data.plan_discount_tiers));
  const set = (i: number, key: keyof Row, value: string) => setRows((rs) => rs.map((r, j) => (j === i ? { ...r, [key]: value.replace(/\D/g, "").slice(0, 3) } : r)));

  return (
    <section className="rounded-2xl border border-[#E4E9F1] bg-white p-5" data-testid="plan-discounts-card">
      <h2 className="text-lg font-bold text-[var(--color-text-primary)]">Plan Discounts</h2>
      <p className="mt-0.5 text-sm text-[var(--color-text-secondary)]">The more washes a customer builds into a plan, the bigger the discount.</p>

      <div className="mt-4 space-y-2">
        {rows.map((r, i) => (
          <div key={i} className="flex items-end gap-2">
            <div className="w-32">
              <Input label={i === 0 ? "Washes From" : undefined} aria-label="Washes from" inputMode="numeric" value={r.min_washes} disabled={!canEdit} onChange={(e) => set(i, "min_washes", e.target.value)} />
            </div>
            <div className="w-32">
              <Input label={i === 0 ? "Discount %" : undefined} aria-label="Discount percent" inputMode="numeric" value={r.percent} disabled={!canEdit} onChange={(e) => set(i, "percent", e.target.value)} />
            </div>
            {canEdit && (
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
          <Button variant="outline" size="sm" disabled={rows.length >= 10} onClick={() => setRows((rs) => [...rs, { min_washes: "", percent: "" }])}>
            <Plus className="h-4 w-4" /> Add Row
          </Button>
          <Button size="sm" disabled={!dirty || !!issue} isLoading={save.isPending} onClick={() => save.mutate({ plan_discount_tiers: rows.map((r) => ({ min_washes: Number(r.min_washes), percent: Number(r.percent) })) })}>
            Save Discounts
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
