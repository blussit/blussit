import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LockOpen } from "lucide-react";
import { Badge, Button, ErrorState, Input, Modal } from "../ui";
import { staffDirectoryApi } from "../../api/admin";
import { getErrorMessage } from "../../lib/api-client";
import { useToast } from "../../context/ToastContext";

/**
 * "Unblock" — everything holding a captain back, in one place: a suspended
 * account, a locked login, an arrival check locked by wrong codes, a flagged
 * job. One tap clears one block or all of them. Manager: own center's
 * captains; admin: any. Location never blocks a captain, so it isn't here.
 */
export function UnblockCaptainButton({ captainId, captainName, size = "sm" }: { captainId: string; captainName: string; size?: "sm" | "md" }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        size={size}
        variant="outline"
        data-testid="unblock-captain"
        onClick={(e) => {
          e.stopPropagation();
          setOpen(true);
        }}
      >
        <LockOpen className="h-3.5 w-3.5" /> Unblock
      </Button>
      <Modal open={open} onClose={() => setOpen(false)} title={`Unblock ${captainName}`}>
        {open && <Body captainId={captainId} captainName={captainName} onClose={() => setOpen(false)} />}
      </Modal>
    </>
  );
}

function Body({ captainId, captainName, onClose }: { captainId: string; captainName: string; onClose: () => void }) {
  const queryClient = useQueryClient();
  const { push } = useToast();
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const query = useQuery({ queryKey: ["captain-blocks", captainId], queryFn: () => staffDirectoryApi.captainBlocks(captainId) });
  const unblock = useMutation({
    mutationFn: (ids?: string[]) => staffDirectoryApi.unblockCaptain(captainId, { block_ids: ids, reason: reason.trim() || undefined }),
    onSuccess: (res) => {
      push({ tone: "success", title: res.unblocked.length ? "Unblocked" : "Nothing To Unblock", message: res.message });
      void queryClient.invalidateQueries({ queryKey: ["captain-blocks", captainId] });
      void queryClient.invalidateQueries();
      if (!res.remaining.length) onClose();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  if (query.isLoading) return <p className="text-sm text-[var(--color-text-secondary)]">Checking…</p>;
  if (query.isError || !query.data) return <ErrorState message="Couldn't load this captain's blocks." busy={query.isFetching} onRetry={() => void query.refetch()} />;
  const blocks = query.data.blocks;
  if (!blocks.length) {
    return (
      <div className="space-y-4">
        <p className="text-sm text-[var(--color-text-secondary)]">{captainName} has nothing blocked — he can carry on with his jobs.</p>
        <Button variant="outline" className="w-full" onClick={onClose}>
          Close
        </Button>
      </div>
    );
  }
  return (
    <div className="space-y-4" data-testid="captain-blocks">
      <ul className="divide-y divide-gray-100 rounded-xl border border-[#F3E5B5]">
        {blocks.map((b) => (
          <li key={b.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5">
            <div className="min-w-0">
              <p className="flex flex-wrap items-center gap-2 text-sm font-semibold text-[var(--color-text-primary)]">
                {b.label}
                {b.booking_number && <Badge tone="neutral">{b.booking_number}</Badge>}
              </p>
              <p className="text-xs text-[var(--color-text-secondary)]">{b.can_unblock ? b.detail : b.note || b.detail}</p>
            </div>
            <Button size="sm" variant="outline" disabled={!b.can_unblock || unblock.isPending} onClick={() => unblock.mutate([b.id])}>
              Unblock
            </Button>
          </li>
        ))}
      </ul>
      <Input label="Reason (Optional)" maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Checked with him — all fine" />
      {error && (
        <p role="alert" className="text-sm text-[var(--color-error)]">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button variant="outline" className="flex-1" onClick={onClose}>
          Close
        </Button>
        <Button className="flex-1" isLoading={unblock.isPending} disabled={!blocks.some((b) => b.can_unblock)} onClick={() => unblock.mutate(undefined)}>
          Unblock Everything
        </Button>
      </div>
    </div>
  );
}
