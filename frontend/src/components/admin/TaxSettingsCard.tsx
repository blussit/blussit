import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Receipt } from "lucide-react";
import { taxApi } from "../../api/tax";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { Button, Card, CardBody, ErrorState, Input } from "../ui";

/**
 * Admin → Settings & Pricing → Tax Settings. Tax-ready by default: with no GSTIN saved every rate is 0 and every report says
 * "Not Registered". Prices are tax-inclusive. A saved change applies from its effective date; older sales keep the rate they had.
 */
export function TaxSettingsCard() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isError, refetch } = useQuery({ queryKey: ["tax-settings"], queryFn: taxApi.settings, staleTime: 60_000 });
  const [form, setForm] = useState({ gstin: "", legal_name: "", rate: "0", sac: "998714", effective_from: "" });

  useEffect(() => {
    if (!data) return;
    setForm({
      gstin: data.gstin ?? "", legal_name: data.legal_name ?? "", rate: String(data.default_service_rate_percent ?? 0),
      sac: data.sac ?? "998714", effective_from: data.effective_from ?? "",
    });
  }, [data]);

  const save = useMutation({
    mutationFn: () =>
      taxApi.saveSettings({
        gstin: form.gstin.trim().toUpperCase() || null,
        legal_name: form.legal_name.trim() || null,
        default_service_rate_percent: Number(form.rate || 0),
        sac: form.sac.trim() || "998714",
        effective_from: form.effective_from || null,
      }),
    onSuccess: (res) => {
      toast.push({ tone: "success", title: res.message || "Tax settings saved" });
      void qc.invalidateQueries({ queryKey: ["tax-settings"] });
    },
    onError: (e) => toast.push({ tone: "error", title: "Couldn't save", message: getErrorMessage(e) }),
  });

  if (isError) return <ErrorState message="Couldn't load tax settings." onRetry={() => void refetch()} />;
  const registered = !!data?.registered;
  return (
    <Card>
      <CardBody>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-semibold text-[var(--color-text-primary)]">Tax Settings</h2>
            <p className="mt-0.5 max-w-xl text-xs text-[var(--color-text-secondary)]">
              One company GSTIN for services, plans and the monthly tax report. Prices already include tax; the report splits it out.
            </p>
          </div>
          <Link to="/admin/tax-report" className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-[var(--color-card-border)] px-3 text-sm font-semibold text-[var(--color-text-primary)]">
            <Receipt className="h-4 w-4" aria-hidden="true" /> Tax Report
          </Link>
        </div>
        <p className={`mt-3 rounded-xl border px-3 py-2 text-xs font-semibold ${registered ? "border-[#BBF7D0] bg-[#F0FDF4] text-[#166534]" : "border-[#F3E5B5] bg-[#FFFCF0] text-[var(--color-text-primary)]"}`}>
          {registered ? `Registered · GSTIN ${data?.gstin} · Rate ${data?.default_service_rate_percent}%` : "Not Registered: Tax Rate 0. Save a GSTIN to start tax on services."}
        </p>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <Input label="GSTIN" value={form.gstin} maxLength={15} placeholder="23ABCDE1234F1Z5" onChange={(e) => setForm({ ...form, gstin: e.target.value.toUpperCase() })} />
          <Input label="Legal Name" value={form.legal_name} onChange={(e) => setForm({ ...form, legal_name: e.target.value })} />
          <Input label="Tax Rate On Services (%)" inputMode="decimal" value={form.rate} onChange={(e) => setForm({ ...form, rate: e.target.value.replace(/[^\d.]/g, "") })} />
          <Input label="SAC Code" inputMode="numeric" value={form.sac} maxLength={8} onChange={(e) => setForm({ ...form, sac: e.target.value.replace(/\D/g, "") })} />
          <Input label="Applies From" type="date" value={form.effective_from} onChange={(e) => setForm({ ...form, effective_from: e.target.value })} />
        </div>
        <p className="mt-2 text-xs text-[var(--color-text-secondary)]">
          A change applies from the date above. Sales made earlier keep the rate they had, so a past month never changes.
        </p>
        <div className="mt-3">
          <Button isLoading={save.isPending} onClick={() => save.mutate()}>Save Tax Settings</Button>
        </div>
      </CardBody>
    </Card>
  );
}
