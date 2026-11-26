import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, Phone } from "lucide-react";
import { featuresApi } from "../../api/features";
import { societyLeadApi, type SocietyLeadStatus } from "../../api/society";
import { Badge, Button, ErrorState, Panel, Select, Spinner } from "../../components/ui";
import { MarkAllReadButton, NewMark } from "../../components/admin/NewMark";
import { useInboxSeen } from "../../hooks/useInboxSeen";
import { useToast } from "../../context/ToastContext";
import { useConfirm } from "../../context/ConfirmContext";
import { getErrorMessage } from "../../lib/api-client";
import { format } from "../../lib/date";

const STATUS: Record<SocietyLeadStatus, { label: string; tone: "warning" | "info" | "success" | "neutral" }> = {
  new: { label: "New", tone: "warning" },
  contacted: { label: "Contacted", tone: "info" },
  registered: { label: "Registered", tone: "success" },
  closed: { label: "Closed", tone: "neutral" },
};

/**
 * Society Requests — what customers send when they want a society plan — and
 * the one switch that wakes the whole society product up (default OFF, so the
 * cloud isn't running society jobs nobody uses). Admin only.
 */
export default function AdminSocietyRequestsPage() {
  const queryClient = useQueryClient();
  const toast = useToast();
  const confirm = useConfirm();
  const [status, setStatus] = useState("open");

  const features = useQuery({ queryKey: ["features"], queryFn: featuresApi.get, staleTime: 60_000 });
  const on = features.data?.society_enabled === true;
  const toggle = useMutation({
    mutationFn: (enabled: boolean) => featuresApi.setSociety(enabled),
    onSuccess: (res) => {
      queryClient.setQueryData(["features"], res.data);
      toast.push({ tone: "success", title: res.data.society_enabled ? "Society Features On" : "Society Features Off", message: res.message });
    },
    onError: (err) => toast.push({ tone: "error", title: "That didn't work", message: getErrorMessage(err) }),
  });
  const flip = async () => {
    const next = !on;
    const ok = await confirm({
      title: next ? "Switch Society Features On?" : "Switch Society Features Off?",
      message: next
        ? "Societies, society plans, the planner and the resident pages come back, and the background society jobs start running again."
        : "Society pages and plans go to sleep and the background society jobs stop. Nothing is deleted — switch it on again and everything is back as it was.",
      confirmLabel: next ? "Yes, Switch On" : "Yes, Switch Off",
      tone: next ? "default" : "danger",
    });
    if (ok) toggle.mutate(next);
  };

  const q = useQuery({ queryKey: ["society-leads", status], queryFn: () => societyLeadApi.list({ status: status || undefined }) });
  const seen = useInboxSeen("society_requests", q.data?.rows);
  const update = useMutation({
    mutationFn: ({ id, next }: { id: string; next: SocietyLeadStatus }) => societyLeadApi.update(id, { status: next }),
    onSuccess: () => {
      toast.push({ tone: "success", title: "Saved" });
      void queryClient.invalidateQueries({ queryKey: ["society-leads"] });
    },
    onError: (err) => toast.push({ tone: "error", title: "That didn't work", message: getErrorMessage(err) }),
  });

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Society Requests</h1>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">Housing societies that asked for a Blussit plan. Call them, then switch society features on to set them up.</p>
        </div>
        <MarkAllReadButton onClick={seen.markAll} disabled={seen.allRead} busy={seen.markingAll} />
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#F3E5B5] bg-white p-4" data-testid="society-switch">
        <div className="min-w-0">
          <p className="flex items-center gap-2 font-semibold text-black">
            Society Features <Badge tone={on ? "success" : "neutral"}>{features.isLoading ? "…" : on ? "On" : "Off"}</Badge>
          </p>
          <p className="mt-0.5 text-xs text-gray-600">
            {on
              ? "Societies, society plans and the planner are live, and their background jobs run."
              : "Asleep — society pages are hidden and no society jobs run, which saves cloud cost. Nothing is deleted."}
            {on && (
              <>
                {" "}
                <Link to="/admin/societies" className="font-semibold text-[#0A66F0] hover:underline">
                  Open Societies
                </Link>
              </>
            )}
          </p>
        </div>
        <Button variant={on ? "outline" : "primary"} disabled={features.isLoading || features.isError} isLoading={toggle.isPending} onClick={() => void flip()}>
          {on ? "Switch Off" : "Switch On"}
        </Button>
      </div>

      <Panel
        title={`Requests${q.data ? ` · ${(q.data.counts.new ?? 0) + (q.data.counts.contacted ?? 0)} Open` : ""}`}
        actions={
          <Select aria-label="Request status" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="open">Open</option>
            <option value="new">New</option>
            <option value="contacted">Contacted</option>
            <option value="registered">Registered</option>
            <option value="closed">Closed</option>
            <option value="">All</option>
          </Select>
        }
      >
        {q.isLoading ? (
          <Spinner />
        ) : q.isError && !q.data ? (
          <ErrorState message="Couldn't load society requests." onRetry={() => void q.refetch()} busy={q.isFetching} className="p-4" />
        ) : !q.data?.rows.length ? (
          <p className="py-6 text-center text-sm font-semibold text-black">{status === "open" ? "No Open Requests" : "Nothing Here"}</p>
        ) : (
          <ul className="divide-y divide-[#E4E9F1]" data-testid="society-requests">
            {q.data.rows.map((l) => (
              <li key={l.id} className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:justify-between" data-testid="society-request">
                <div className="min-w-0">
                  <p className="flex flex-wrap items-center gap-2 font-semibold text-black">
                    <Building2 className="h-4 w-4 shrink-0 text-[#0A66F0]" /> {l.society_name}
                    {seen.isNew(l.id) && <NewMark />}
                    <Badge tone={STATUS[l.status].tone}>{STATUS[l.status].label}</Badge>
                    {l.requests_count > 1 && <span className="text-xs font-normal text-gray-500">Asked {l.requests_count}×</span>}
                  </p>
                  <p className="mt-0.5 text-xs text-gray-500">
                    {l.area} · {l.pincode} · about {l.approx_cars} cars · {l.service_center_name || "no center"} · {format(l.created_at || "")}
                  </p>
                  <p className="mt-0.5 flex flex-wrap items-center gap-1 text-xs text-gray-600">
                    <Phone className="h-3.5 w-3.5" /> {l.contact_name} · <a className="font-semibold text-[#0A66F0]" href={`tel:+91${l.phone}`}>{l.phone}</a>
                    {l.note ? <span className="truncate"> · {l.note}</span> : null}
                  </p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {l.status === "new" && (
                    <Button size="sm" variant="outline" disabled={update.isPending} onClick={() => update.mutate({ id: l.id, next: "contacted" })}>
                      Mark Contacted
                    </Button>
                  )}
                  <Select aria-label={`Status of ${l.society_name}`} value={l.status} disabled={update.isPending} onChange={(e) => update.mutate({ id: l.id, next: e.target.value as SocietyLeadStatus })}>
                    <option value="new">New</option>
                    <option value="contacted">Contacted</option>
                    <option value="registered">Registered</option>
                    <option value="closed">Closed</option>
                  </Select>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}
