import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { retentionApi } from "../../api/retention";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { format } from "../../lib/date";
import { Card, CardBody, ErrorState, SwitchTrack } from "../ui";

/**
 * Admin → Settings & Pricing → Data Retention. Short-lived rows (alerts, queues, logs, abandoned checkouts and carts, GPS pings,
 * old job photos) are removed after the days shown; the switch pauses the clean-up. Money and tax records are not in the list.
 */
export function DataRetentionCard() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isLoading, isError, refetch } = useQuery({ queryKey: ["retention-preview"], queryFn: retentionApi.preview, staleTime: 60_000 });
  const toggle = useMutation({
    mutationFn: (on: boolean) => retentionApi.setEnabled(on),
    onSuccess: (res) => {
      toast.push({ tone: "success", title: res.message });
      void qc.invalidateQueries({ queryKey: ["retention-preview"] });
    },
    onError: (e) => toast.push({ tone: "error", title: "Couldn't save", message: getErrorMessage(e) }),
  });
  if (isError) return <ErrorState message="Couldn't load data retention." onRetry={() => void refetch()} />;
  const on = data?.enabled ?? true;
  return (
    <Card>
      <CardBody>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-semibold text-[var(--color-text-primary)]">Data Retention</h2>
            <p className="mt-0.5 max-w-xl text-xs text-[var(--color-text-secondary)]">
              Short-lived records are removed after the days below so the system only keeps what is still useful.
            </p>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={on}
            aria-label="Clean-Up"
            disabled={isLoading || toggle.isPending}
            onClick={() => toggle.mutate(!on)}
            className="flex min-h-11 items-center gap-2 disabled:opacity-60"
          >
            <span className="text-sm font-semibold text-[var(--color-text-primary)]">
              Clean-Up <span className={`ml-1 text-xs font-medium ${on ? "text-[var(--color-success)]" : "text-gray-400"}`}>{on ? "ON" : "PAUSED"}</span>
            </span>
            <SwitchTrack checked={on} />
          </button>
        </div>
        <p className="mt-3 flex items-center gap-2 rounded-xl border border-[#F3E5B5] bg-[#FFFCF0] px-3 py-2 text-xs font-semibold text-[var(--color-text-primary)]">
          <ShieldCheck className="h-4 w-4 shrink-0" aria-hidden="true" /> Money And Tax Records Are Never Deleted
        </p>
        <div className="mt-3 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-[var(--color-card-border)] text-xs text-[var(--color-text-secondary)]">
                <th className="py-2 pr-3 font-semibold">Record</th>
                <th className="py-2 pr-3 font-semibold">Kept For</th>
                <th className="py-2 pr-3 text-right font-semibold">Would Remove Now</th>
                <th className="py-2 font-semibold">Oldest</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--color-card-border)]">
              {(data?.rules ?? []).map((r) => (
                <tr key={r.key}>
                  <td className="py-2 pr-3">
                    <p className="font-medium text-[var(--color-text-primary)]">{r.label}</p>
                    <p className="text-xs text-[var(--color-text-secondary)]">{r.why}</p>
                  </td>
                  <td className="whitespace-nowrap py-2 pr-3">{r.days} Days</td>
                  <td className="py-2 pr-3 text-right font-mono-num font-semibold">
                    {r.would_remove.toLocaleString("en-IN")}
                    {r.capped ? "+" : ""}
                  </td>
                  <td className="whitespace-nowrap py-2 text-xs text-[var(--color-text-secondary)]">{r.oldest ? format(r.oldest) : "—"}</td>
                </tr>
              ))}
              {isLoading && (
                <tr>
                  <td colSpan={4} className="py-4 text-center text-xs text-[var(--color-text-secondary)]">Loading…</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </CardBody>
    </Card>
  );
}
