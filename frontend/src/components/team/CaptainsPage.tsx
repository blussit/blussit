import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { ChevronRight, Phone, Plus, UserRound } from "lucide-react";
import { adminServiceCenterApi, adminUserApi, staffDirectoryApi } from "../../api/admin";
import { leaveApi } from "../../api/staffOps";
import { payrollApi } from "../../api/payroll";
import { Button, EmptyState, ErrorState, PageLoader, Select, StatusBadge } from "../ui";
import { Filters } from "../shared/Filters";
import { Pager, useDebouncedValue } from "../shared/ListControls";
import { useFranchisePaysCaptains } from "../payroll/useFranchisePaysCaptains";
import { currentMonth, Dues } from "../payroll/payrollUi";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { centerLabel } from "../../lib/centerLabel";
import { AddCaptainModal } from "./AddCaptainModal";
import { CaptainProfileModal, type ProfileTab } from "./CaptainProfile";
import { CaptainAvatar, KycChip } from "./captainBits";

const PAGE_SIZE = 50;

/** The team: who they are, whether they can work, what they are owed. Everything else is inside the captain's profile. */
export function CaptainsPage({ scope }: { scope: "manager" | "admin" }) {
  const admin = scope === "admin";
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const { push } = useToast();
  const [params, setParams] = useSearchParams();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [center, setCenter] = useState("");
  const [page, setPage] = useState(1);
  const [adding, setAdding] = useState(false);
  const centerId = admin ? center : user?.service_center_id || "";
  const franchisePays = useFranchisePaysCaptains();
  const showPay = admin || !franchisePays;

  const centers = useQuery({ queryKey: ["admin-centers-lite"], queryFn: () => adminServiceCenterApi.list({ page: 1, page_size: 100, include_archived: true }), enabled: admin }).data?.data;
  const debounced = useDebouncedValue(search.trim());
  const list = useQuery({
    queryKey: admin && !center ? ["admin-captains", debounced, page] : ["center-captains-page", centerId],
    queryFn: () =>
      admin && !center
        ? adminUserApi.list({ role: "captain", search: debounced || undefined, page, page_size: PAGE_SIZE, sort_by: "full_name", sort_order: 1 })
        : staffDirectoryApi.captainsForCenter(centerId, { page: 1, page_size: 100 }),
    enabled: admin || !!centerId,
  });
  const money = useQuery({
    queryKey: ["payroll-captains", { center_id: admin ? center : "", month: currentMonth(), basis: "", status: "" }],
    queryFn: () => payrollApi.captains({ center_id: admin ? center : "", month: currentMonth(), basis: "", status: "" }),
    enabled: showPay,
  });
  const dues = new Map((money.data?.rows || []).map((r) => [r.id, r.dues_paise]));

  // Leave waiting for an answer — the one thing that can't wait behind a tap.
  const leave = useQuery({ queryKey: ["center-pending-leave", centerId], queryFn: () => leaveApi.pendingForCenter(centerId, { page: 1, page_size: 50 }), enabled: !!centerId }).data?.data || [];
  const review = useMutation({
    mutationFn: ({ id, value }: { id: string; value: "approved" | "rejected" }) => leaveApi.review(id, value),
    onSuccess: (_d, v) => {
      queryClient.invalidateQueries({ queryKey: ["center-pending-leave", centerId] });
      push({ tone: "success", title: v.value === "approved" ? "Leave Approved" : "Leave Rejected", message: "The captain has been told." });
    },
    onError: (err) => push({ tone: "error", title: "Couldn't Save That", message: getErrorMessage(err) }),
  });

  const all = list.data?.data || [];
  const needle = search.trim().toLowerCase();
  const rows = all.filter(
    (c) => (!status || c.status === status) && (!needle || `${c.full_name} ${c.phone || ""} ${c.employee_id || ""}`.toLowerCase().includes(needle)),
  );
  const openId = params.get("captain");
  const open = (id: string | null) => {
    const next = new URLSearchParams(params);
    if (id) next.set("captain", id);
    else next.delete("captain");
    next.delete("tab");
    setParams(next, { replace: true });
  };
  const centerName = (id?: string | null) => {
    const found = centers?.find((c) => c.id === id);
    return found ? found.name : "";
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-3">
        <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Captains</h1>
        <Button onClick={() => setAdding(true)}>
          <Plus className="h-4 w-4" /> Add Captain
        </Button>
      </div>

      <Filters search={search} onSearch={(v) => { setSearch(v); setPage(1); }} placeholder="Name, phone or ID" active={[status, center].filter(Boolean).length} onClear={() => { setStatus(""); setCenter(""); setPage(1); }}>
        {admin && (
          <Select label="Service Center" value={center} onChange={(e) => { setCenter(e.target.value); setPage(1); }}>
            <option value="">All Centers</option>
            {(centers || []).map((c) => (
              <option key={c.id} value={c.id}>
                {centerLabel(c)}
              </option>
            ))}
          </Select>
        )}
        <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All</option>
          <option value="active">Active</option>
          <option value="suspended">Suspended</option>
        </Select>
      </Filters>

      {leave.map((l) => (
        <div key={l.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50/50 p-3 text-sm">
          <div className="min-w-0">
            <p className="font-semibold text-[var(--color-text-primary)]">Leave Request: {all.find((c) => c.id === l.captain_id)?.full_name || "Captain"}</p>
            <p className="text-xs text-[var(--color-text-secondary)]">
              {l.start_date} → {l.end_date}
              {l.reason ? ` · ${l.reason}` : ""}
            </p>
          </div>
          <div className="flex gap-2">
            <Button size="sm" disabled={review.isPending} onClick={() => review.mutate({ id: l.id, value: "approved" })}>
              Approve
            </Button>
            <Button size="sm" variant="outline" disabled={review.isPending} onClick={() => review.mutate({ id: l.id, value: "rejected" })}>
              Reject
            </Button>
          </div>
        </div>
      ))}

      {list.isLoading ? (
        <PageLoader />
      ) : list.isError && !list.data ? (
        <ErrorState message="Couldn't load your captains." busy={list.isFetching} onRetry={() => void list.refetch()} />
      ) : !rows.length ? (
        <EmptyState icon={UserRound} title={needle || status ? "No Captains Match" : "No Captains Yet"} />
      ) : (
        <ul className="grid grid-cols-1 gap-2.5 md:grid-cols-2 xl:grid-cols-3">
          {rows.map((c) => (
            <li key={c.id} className="flex items-center gap-3 rounded-2xl border border-[var(--color-card-border)] bg-white p-3">
              <button type="button" onClick={() => open(c.id)} className="flex min-w-0 flex-1 items-center gap-3 text-left" aria-label={`Open ${c.full_name}`}>
                <CaptainAvatar photoUrl={c.photo_url} name={c.full_name} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-semibold text-[var(--color-text-primary)]">{c.full_name}</span>
                  <span className="block break-words text-xs text-[var(--color-text-secondary)]">
                    {[c.employee_id, admin ? centerName(c.service_center_id) : c.phone].filter(Boolean).join(" · ")}
                  </span>
                  <span className="mt-1 flex flex-wrap items-center gap-1.5">
                    {c.status !== "active" && <StatusBadge status={c.status} />}
                    {c.kyc_status !== "verified" && <KycChip status={c.kyc_status} />}
                    {showPay && !!dues.get(c.id) && (
                      <span className="flex items-center gap-1 text-[11px] text-[var(--color-text-secondary)]">
                        {dues.get(c.id)! > 0 ? "Due" : "Paid Ahead"} <Dues paise={Math.abs(dues.get(c.id)!)} className="text-[11px]" />
                      </span>
                    )}
                  </span>
                </span>
              </button>
              {c.phone && (
                <a href={`tel:${c.phone}`} aria-label={`Call ${c.full_name}`} className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full border border-[#E4E9F1] text-[#0A66F0]">
                  <Phone className="h-4 w-4" />
                </a>
              )}
              <ChevronRight className="h-4 w-4 shrink-0 text-gray-300" aria-hidden="true" />
            </li>
          ))}
        </ul>
      )}
      {admin && !center && <Pager page={page} totalPages={list.data?.meta.total_pages || 0} total={list.data?.meta.total} onPage={setPage} />}

      <AddCaptainModal open={adding} onClose={() => setAdding(false)} centerId={centerId} centers={admin ? centers : undefined} />
      <CaptainProfileModal
        captainId={openId}
        centerId={all.find((c) => c.id === openId)?.service_center_id}
        base={admin ? "/admin" : "/manager"}
        showPay={showPay}
        initialTab={(params.get("tab") as ProfileTab) || "overview"}
        onClose={() => open(null)}
      />
    </div>
  );
}
