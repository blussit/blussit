import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { payrollApi, type CaptainPayRates } from "../../api/payroll";
import { catalogApi, serviceCenterApi } from "../../api/catalog";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { Button, Card, CardBody, ErrorState } from "../ui";

type Draft = { def: string; byCity: Record<string, string> };

const clean = (v: string) => v.replace(/\D/g, "").slice(0, 4);
const cityKey = (c: string) => c.replace(/\./g, " ").split(/\s+/).filter(Boolean).join(" ").toLowerCase();

/**
 * Admin → Settings & Pricing → Captain Pay Rates. What a captain earns for a PLAN wash (per service, optional city override) and
 * for a SOCIETY wash. Rupees, whole numbers. Empty = not set (nothing changes from today). A manager can still type a different
 * amount on one wash. Saving writes the admin's own data only — a deploy never touches it.
 */
export function CaptainPayRatesCard() {
  const qc = useQueryClient();
  const toast = useToast();
  const rates = useQuery({ queryKey: ["captain-pay-rates"], queryFn: payrollApi.captainPayRates, staleTime: 60_000 });
  const services = useQuery({ queryKey: ["captain-pay-services"], queryFn: () => catalogApi.services({ page_size: 100, city: "", active_only: true }), staleTime: 5 * 60_000 });
  const cities = useQuery({ queryKey: ["captain-pay-cities"], queryFn: serviceCenterApi.publicCities, staleTime: 5 * 60_000 });
  const [draft, setDraft] = useState<Record<string, Draft>>({});
  const [society, setSociety] = useState("");
  const [open, setOpen] = useState<string | null>(null);

  const rows = useMemo(() => (services.data?.data ?? []).filter((s) => !s.is_addon), [services.data]);

  useEffect(() => {
    if (!rates.data) return;
    const next: Record<string, Draft> = {};
    for (const [sid, r] of Object.entries(rates.data.services)) {
      next[sid] = { def: r.default_rupees == null ? "" : String(r.default_rupees), byCity: Object.fromEntries(Object.entries(r.by_city).map(([c, v]) => [c, String(v)])) };
    }
    setDraft(next);
    setSociety(rates.data.society_per_wash_rupees == null ? "" : String(rates.data.society_per_wash_rupees));
  }, [rates.data]);

  const save = useMutation({
    mutationFn: () => {
      const body: CaptainPayRates = { services: {}, society_per_wash_rupees: society === "" ? null : Number(society) };
      for (const [sid, d] of Object.entries(draft)) {
        const by_city = Object.fromEntries(Object.entries(d.byCity).filter(([, v]) => v !== "").map(([c, v]) => [c, Number(v)]));
        if (d.def !== "" || Object.keys(by_city).length) body.services[sid] = { default_rupees: d.def === "" ? null : Number(d.def), by_city };
      }
      return payrollApi.saveCaptainPayRates(body);
    },
    onSuccess: (res) => {
      toast.push({ tone: "success", title: res.message || "Captain pay rates saved" });
      void qc.invalidateQueries({ queryKey: ["captain-pay-rates"] });
    },
    onError: (e) => toast.push({ tone: "error", title: "Couldn't save", message: getErrorMessage(e) }),
  });

  if (rates.isError) return <ErrorState message="Couldn't load captain pay rates." onRetry={() => void rates.refetch()} />;
  const set = (sid: string, patch: Partial<Draft>) =>
    setDraft((d) => {
      const cur: Draft = d[sid] ?? { def: "", byCity: {} };
      return { ...d, [sid]: { ...cur, ...patch } };
    });
  const input = "h-10 w-24 rounded-lg border border-[var(--color-card-border)] bg-white px-2 text-right font-mono-num text-sm focus:border-[#0E1A33] focus:outline-none";

  return (
    <Card>
      <CardBody>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-semibold text-[var(--color-text-primary)]">Captain Pay Rates</h2>
            <p className="mt-0.5 max-w-xl text-xs text-[var(--color-text-secondary)]">
              What a captain earns for a plan wash and a society wash. It is added the day the wash is done and shows in Finance as Plan Wash Captain Pay.
              A salary captain earns nothing extra. Leave a box empty to keep today&apos;s behaviour.
            </p>
          </div>
          <Button size="sm" isLoading={save.isPending} onClick={() => save.mutate()}>Save Rates</Button>
        </div>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#F3E5B5] bg-[#FFFCF0] px-3 py-2">
          <div>
            <p className="text-sm font-semibold text-[var(--color-text-primary)]">Society Wash (Per Car)</p>
            <p className="text-xs text-[var(--color-text-secondary)]">Paid when the captain marks the car washed; reversed if it is un-marked.</p>
          </div>
          <label className="flex items-center gap-1 text-sm">₹<input aria-label="Society wash pay in rupees" inputMode="numeric" className={input} value={society} onChange={(e) => setSociety(clean(e.target.value))} placeholder="Not set" /></label>
        </div>

        <div className="mt-3 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-[var(--color-card-border)] text-xs text-[var(--color-text-secondary)]">
                <th className="py-2 pr-3 font-semibold">Plan Wash For</th>
                <th className="py-2 pr-3 text-right font-semibold">Pay (₹)</th>
                <th className="py-2 font-semibold">City Rates</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--color-card-border)]">
              {rows.map((svc) => {
                const d = draft[svc.id] ?? { def: "", byCity: {} };
                const overrides = Object.values(d.byCity).filter((v) => v !== "").length;
                return (
                  <tr key={svc.id} className="align-top">
                    <td className="py-2 pr-3 font-medium text-[var(--color-text-primary)]">{svc.name}</td>
                    <td className="py-2 pr-3 text-right"><input aria-label={`${svc.name} plan wash pay in rupees`} inputMode="numeric" className={input} value={d.def} onChange={(e) => set(svc.id, { def: clean(e.target.value) })} placeholder="Not set" /></td>
                    <td className="py-2">
                      <button type="button" className="min-h-10 text-xs font-semibold text-[var(--color-text-primary)] underline underline-offset-2" onClick={() => setOpen(open === svc.id ? null : svc.id)}>
                        {overrides ? `${overrides} City Rate${overrides > 1 ? "s" : ""}` : "Add City Rates"}
                      </button>
                      {open === svc.id && (
                        <div className="mt-2 grid gap-2 sm:grid-cols-2">
                          {(cities.data ?? []).map((city) => (
                            <label key={city} className="flex items-center justify-between gap-2 text-xs">
                              {city}
                              <span>₹ <input aria-label={`${svc.name} pay in ${city}`} inputMode="numeric" className={input} value={d.byCity[cityKey(city)] ?? ""} onChange={(e) => set(svc.id, { byCity: { ...d.byCity, [cityKey(city)]: clean(e.target.value) } })} placeholder="Same" /></span>
                            </label>
                          ))}
                        </div>
                      )}
                    </td>
                  </tr>
                );
              })}
              {(services.isLoading || rates.isLoading) && (
                <tr><td colSpan={3} className="py-4 text-center text-xs text-[var(--color-text-secondary)]">Loading…</td></tr>
              )}
            </tbody>
          </table>
        </div>
        <p className="mt-3 text-xs text-[var(--color-text-secondary)]">
          Combos: set a Captain Fee on the combo itself (Admin → Combos). With none, a combo pays the sum of its services&apos; fees, never more than its price.
        </p>
      </CardBody>
    </Card>
  );
}
