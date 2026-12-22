import { useEffect, useState } from "react";
import RemovedTypeTag from "../../components/shared/RemovedTypeTag";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { AlertTriangle, ChevronLeft, ClipboardEdit, LogOut, RotateCcw, ShieldCheck, Star, Trash2 } from "lucide-react";
import { bookingApi } from "../../api/booking";
import { analyticsApi, staffDirectoryApi } from "../../api/admin";
import { centerLabel } from "../../lib/centerLabel";
import { reviewApi } from "../../api/engagement";
import { Badge, Button, Card, DataTable, ErrorState, Select, StatusBadge } from "../../components/ui";
import { MoneyChip, worstChip } from "../../components/money/MoneyChip";
import { MoneyPageCheckButton } from "../../components/money/MoneyHealth";
import type { Column } from "../../components/ui/DataTable";
import { BookingFilterBar } from "../../components/shared/BookingFilterBar";
import { BookingDetailDrawer } from "../../components/shared/BookingDetailDrawer";
import { CustomerEditedChip } from "../../components/shared/BookingStaffExtras";
import type { StaffBooking } from "../../api/staffBookings";
import { normalisePhoneSearch, Pager, useDebouncedValue } from "../../components/shared/ListControls";
import BookingQueuePage from "../manager/BookingQueuePage";
import { WashTypeSelect } from "../../components/shared/WashTypeSelect";
import { useBookingFilters } from "../../lib/useBookingFilters";
import { useConfirm } from "../../context/ConfirmContext";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { format, formatSlot } from "../../lib/date";
import { bookingServiceLabel, toSlabs, type BookingSlab } from "../../lib/bookingGroups";
import { vehicleLabel } from "../../lib/constants";
import { bookingCarAndService, toTitle } from "../../lib/titleCase";
import type { Booking } from "../../types";
import { useAuth } from "../../context/AuthContext";
import SupervisorBookingsView from "../../components/admin/SupervisorBookingsView";

/**
 * Section 10/11 of the BLUSSIT UX update — admin never sees every booking
 * from every center at once. First screen is a per-center summary; only
 * after picking one center does its booking list load, and only after
 * picking a booking does its full detail (via the shared
 * BookingDetailDrawer) open.
 */
export default function AdminBookingsPage() {
  const { user } = useAuth();
  // The center-by-center queue below runs on manager-only endpoints; a supervisor gets a plain list instead.
  if (user?.role === "supervisor") return <SupervisorBookingsView />;
  return <AdminBookingsPageInner />;
}

function AdminBookingsPageInner() {
  const [selectedCenterId, setSelectedCenterId] = useState<string | null>(() => new URLSearchParams(window.location.search).get("center"));
  const [showRecycleBin, setShowRecycleBin] = useState(false);

  // A booking notification lands here as ?highlight=<id> (via
  // /admin/bookings/:id) — open that booking's center and its detail
  // straight away instead of the bare center picker.
  const [params, setParams] = useSearchParams();
  const highlightId = params.get("highlight");
  const highlightQuery = useQuery({
    queryKey: ["admin-highlight-booking", highlightId],
    queryFn: () => bookingApi.get(highlightId!),
    enabled: !!highlightId,
    retry: false,
  });
  const highlighted = highlightQuery.data;
  useEffect(() => {
    if (highlighted?.service_center_id) setSelectedCenterId(highlighted.service_center_id);
  }, [highlighted]);
  const clearHighlight = () => {
    const next = new URLSearchParams(params);
    next.delete("highlight");
    setParams(next, { replace: true });
  };

  const view = showRecycleBin ? (
    <RecycleBinView backLabel={selectedCenterId ? "Back To Bookings" : "All Service Centers"} onBack={() => setShowRecycleBin(false)} />
  ) : selectedCenterId ? (
    <CenterBookings centerId={selectedCenterId} onBack={() => setSelectedCenterId(null)} onShowRecycleBin={() => setShowRecycleBin(true)} />
  ) : (
    <ServiceCenterOverview onSelect={setSelectedCenterId} onShowRecycleBin={() => setShowRecycleBin(true)} />
  );
  return (
    <>
      {/* The booking a notification pointed at didn't load — say so rather
          than silently landing on the center picker. */}
      {highlightId && highlightQuery.isError && !highlighted && (
        <p role="alert" className="mb-4 text-sm text-[var(--color-text-secondary)]">
          Couldn't open that booking.{" "}
          <button
            type="button"
            className="font-semibold text-[var(--color-primary)] hover:underline disabled:opacity-60"
            disabled={highlightQuery.isFetching}
            onClick={() => void highlightQuery.refetch()}
          >
            Try Again
          </button>
        </p>
      )}
      {view}
      <BookingDetailDrawer booking={highlightId && highlighted ? highlighted : null} onClose={clearHighlight} />
    </>
  );
}

function ServiceCenterOverview({ onSelect, onShowRecycleBin }: { onSelect: (centerId: string) => void; onShowRecycleBin: () => void }) {
  const { data, isLoading, isError, isFetching, refetch } = useQuery({ queryKey: ["admin-center-summaries"], queryFn: analyticsApi.serviceCenterSummaries });

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Bookings</h1>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">Select a service center to see its bookings.</p>
        </div>
        <Button variant="outline" onClick={onShowRecycleBin}>
          <Trash2 className="h-4 w-4" /> Recycle Bin
        </Button>
      </div>

      {isLoading ? (
        <p className="text-sm text-[var(--color-text-secondary)]">Loading…</p>
      ) : isError && !data ? (
        <ErrorState message="Couldn't load service centers." onRetry={() => void refetch()} busy={isFetching} />
      ) : !data?.length ? (
        <p className="rounded-xl bg-gray-50 p-4 text-sm text-[var(--color-text-secondary)]">No service centers with bookings yet.</p>
      ) : (
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
          {data.map((c) => (
            <Card key={c.service_center_id} className="cursor-pointer transition-shadow hover:shadow-[var(--shadow-lifted)] !p-3.5" onClick={() => onSelect(c.service_center_id)}>
              <div className="flex items-start justify-between gap-2">
                <p className="font-semibold text-[var(--color-text-primary)]">{c.status && c.status !== "active" ? centerLabel(c) : c.name}</p>
                {c.avg_rating != null && (
                  <span className="flex shrink-0 items-center gap-1 text-sm">
                    <Star className="h-3.5 w-3.5 fill-[var(--color-secondary)] text-[var(--color-secondary)]" />
                    <span className="font-mono-num">{c.avg_rating}</span>
                  </span>
                )}
              </div>
              <div className="mt-2 grid grid-cols-4 gap-2 text-sm">
                <Stat label="Bookings" value={c.bookings} />
                <Stat label="Completed" value={c.completed} tone="success" />
                <Stat label="Pending" value={c.pending} tone="warning" />
                <Stat label="Today" value={c.pending_today} tone={c.pending_today > 0 ? "warning" : "neutral"} />
              </div>

            </Card>
          ))}
        </div>
      )}
    </div>
  );
}

function Stat({ label, value, tone }: { label: string; value: number; tone?: "success" | "warning" | "error" | "neutral" }) {
  const toneClass = tone === "success" ? "text-[var(--color-success)]" : tone === "warning" ? "text-amber-600" : tone === "error" ? "text-[var(--color-error)]" : "text-[var(--color-text-primary)]";
  return (
    <div>
      <p className="text-xs text-[var(--color-text-secondary)]">{label}</p>
      <p className={`font-mono-num text-lg font-bold ${toneClass}`}>{value}</p>
    </div>
  );
}

function CenterBookings({ centerId, onBack, onShowRecycleBin }: { centerId: string; onBack: () => void; onShowRecycleBin: () => void }) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState("");
  const [selectedBooking, setSelectedBooking] = useState<Booking | null>(null);
  // Read-only browse (reviews, ratings, every status at a glance) is the
  // default; "Manage" swaps in the SAME queue a manager works from —
  // reassign/self-assign a captain, mark done, cancel, resolve an issue —
  // for whichever center was picked, since an admin has no center of
  // their own for that page to default to.
  const [manageMode, setManageMode] = useState(false);

  // Filters are UI state only — search, dates, sort and paging all run on
  // the server (a busy center's history never fits one fetched page).
  const { search, setSearch, sortOrder, setSortOrder, dateFrom, setDateFrom, dateTo, setDateTo } = useBookingFilters([]);
  const [page, setPage] = useState(1);
  const debouncedSearch = useDebouncedValue(normalisePhoneSearch(search), 300);
  const [washType, setWashType] = useState("");
  // Money filter: "" = all, "review" = Needs Money Review (last scan), "due" = Completed, Payment Due. `?money=due` opens it directly.
  const [moneyFilter, setMoneyFilter] = useState<"" | "review" | "due">(() => {
    const q = new URLSearchParams(window.location.search).get("money");
    return q === "due" || q === "review" ? q : "";
  });
  const moneyReview = moneyFilter === "review";
  const paymentDue = moneyFilter === "due";
  const filterKey = `${status}|${washType}|${moneyFilter}|${debouncedSearch}|${dateFrom}|${dateTo}|${sortOrder}`;
  useEffect(() => setPage(1), [filterKey]);

  const { data, isLoading, isFetching, error, refetch } = useQuery({
    queryKey: ["admin-center-bookings", centerId, status, washType, moneyFilter, debouncedSearch, dateFrom, dateTo, sortOrder, page],
    queryFn: () =>
      bookingApi.forCenter(centerId, {
        page,
        page_size: 50,
        status: status || undefined,
        service_id: washType || undefined,
        needs_money_review: moneyReview || undefined,
        ...(paymentDue ? { payment_due: true, status: "completed" } : {}),
        q: debouncedSearch || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        sort: sortOrder === "oldest" ? "scheduled_asc" : "scheduled_desc",
      }),
    enabled: !manageMode,
    placeholderData: keepPreviousData,
  });

  // Same key as the overview, so the name comes from cache.
  const { data: centers } = useQuery({ queryKey: ["admin-center-summaries"], queryFn: analyticsApi.serviceCenterSummaries });
  const centerRow = centers?.find((c) => c.service_center_id === centerId);
  const centerName = centerRow ? (centerRow.status && centerRow.status !== "active" ? centerLabel(centerRow) : centerRow.name) : undefined;

  // The drawer names the captain; same list (and cache key) the manager queue uses.
  const captainsQuery = useQuery({
    queryKey: ["center-captains-list", centerId],
    queryFn: () => staffDirectoryApi.captainsForCenter(centerId, { page: 1, page_size: 100 }),
    staleTime: 60_000,
  });
  const captainNameOf = (id?: string | null) => (id ? captainsQuery.data?.data.find((c) => c.id === id)?.full_name ?? null : null);

  const reviewsQuery = useQuery({
    queryKey: ["admin-center-bookings-reviews", centerId],
    queryFn: () => reviewApi.forCenter(centerId, { page: 1, page_size: 100 }),
    enabled: !manageMode,
  });
  const reviews = reviewsQuery.data;
  // Failed reviews read: every row would say "No Review Yet" — not true.
  const reviewsFailed = reviewsQuery.isError && !reviews;
  const reviewByBooking = new Map((reviews?.data || []).map((r) => [r.booking_id, r]));

  const slabs = toSlabs(data?.data || []).map((slab) => ({ ...slab, id: slab.key }));

  const refreshLists = () => {
    queryClient.invalidateQueries({ queryKey: ["admin-center-bookings", centerId] });
    queryClient.invalidateQueries({ queryKey: ["admin-center-summaries"] });
    queryClient.invalidateQueries({ queryKey: ["admin-recycle-bin"] });
  };

  if (manageMode) {
    const exitManage = () => {
      // The queue's own edits/deletes don't touch these keys.
      refreshLists();
      setManageMode(false);
    };
    return (
      <div className="space-y-4">
        {/* The admin is working this center's queue AS its manager — same
            screen, but every action is the admin's own (their token, their
            name on the audit trail, attributed to this center server-side).
            Never a login-as: no token of the manager's is ever used. */}
        <div
          role="status"
          className="sticky top-16 z-10 -mx-1 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-[14px] border border-[#CFDCF0] bg-[#E8F0FE] px-4 py-3 shadow-[0_8px_20px_-16px_rgba(14,26,51,0.35)]"
        >
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-white text-[#0A66F0]">
            <ShieldCheck className="h-4 w-4" />
          </span>
          <div className="min-w-0 flex-1">
            <p className="text-sm font-semibold text-[#0E1A33]">
              Viewing {centerName || "This Center"} As Admin
            </p>
            <p className="text-xs text-[#5F6878]">You act as this center's manager. Every change is logged under your name in Audit logs.</p>
          </div>
          <Button size="sm" variant="outline" onClick={exitManage}>
            <LogOut className="h-3.5 w-3.5" /> Exit Center View
          </Button>
        </div>
        <BookingQueuePage centerIdOverride={centerId} />
      </div>
    );
  }

  const columns: Column<BookingSlab & { id: string }>[] = [
    {
      header: "Booking #",
      accessor: (slab) => (
        <span className="flex flex-wrap items-center gap-1.5">
          <span className="font-mono-num">{slab.isVisit ? slab.bookings.map((b) => b.booking_number).join(" · ") : slab.primary.booking_number}</span>
          {slab.isVisit && (
            <span
              title="Several vehicles wash on one visit — one trip, one slot, one payment"
              className="rounded-full bg-gray-900 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide text-white"
            >
              {slab.vehicleCount} Vehicles
            </span>
          )}
        </span>
      ),
    },
    { header: "Customer", accessor: (slab) => slab.primary.customer_name || "—" },
    {
      header: "Vehicle & Service",
      accessor: (slab) =>
        slab.isVisit ? (
          <ul className="space-y-0.5 text-xs">
            {slab.bookings.map((b, i) => (
              <li key={b.id}>
                <span className="font-mono-num mr-1 text-gray-400">{i + 1}.</span>
                {toTitle(b.vehicle_type_name) || vehicleLabel(b) || "—"}<RemovedTypeTag typeId={b.vehicle_type} /> <span className="text-[var(--color-text-secondary)]">— {toTitle(bookingServiceLabel(b, "—"))}</span>
              </li>
            ))}
          </ul>
        ) : (
          <span>
            {toTitle(slab.primary.vehicle_type_name) || vehicleLabel(slab.primary)}<RemovedTypeTag typeId={slab.primary.vehicle_type} />
            <span className="block text-xs text-[var(--color-text-secondary)]">{toTitle(slab.serviceLabel)}</span>
          </span>
        ),
    },
    {
      header: "Added On Site",
      accessor: (slab) => {
        const added = slab.bookings.flatMap((b) => (b as StaffBooking).added_services || []);
        if (!added.length) return <span className="text-gray-300">—</span>;
        const by = added[added.length - 1];
        return (
          <span className="text-xs" data-testid="admin-added-on-site">
            <span className="font-medium">{added.map((a) => `${toTitle(a.name)}${a.qty > 1 ? ` ×${a.qty}` : ""}`).join(", ")}</span>
            <span className="block text-[var(--color-text-secondary)]">
              Added On Site By {by.by_name || toTitle(by.role)}
              {by.role && by.by_name ? ` (${toTitle(by.role)})` : ""}
              {by.stage === "completed" ? " · After The Wash" : ""}
            </span>
          </span>
        );
      },
    },
    { header: "Slot", accessor: (slab) => `${format(slab.primary.scheduled_date)} · ${formatSlot(slab.primary.scheduled_slot)}` },
    { header: "Amount", accessor: (slab) => <span className="font-mono-num">₹{slab.totalAmount}</span> },
    { header: "Priority", accessor: (slab) => (slab.primary.priority ? <Badge tone={slab.primary.priority === "high" ? "error" : "neutral"}>{toTitle(slab.primary.priority)}</Badge> : "—") },
    {
      header: "Status",
      accessor: (slab) => (
        <div className="flex flex-col items-start gap-1">
          <StatusBadge status={slab.status} />
          {slab.bookings.some((x) => x.payment_status === "partially_paid") && (
            <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-800">Part Paid</span>
          )}
          {slab.bookings.filter((x) => (x as StaffBooking).customer_edited_at).slice(0, 1).map((x) => <CustomerEditedChip key={x.id} booking={x as StaffBooking} />)}
          <MoneyChip chip={worstChip(slab.bookings.map((x) => (x as StaffBooking).money_chip))} codes={[...new Set(slab.bookings.flatMap((x) => (x as StaffBooking).money_flags || []))]} />
        </div>
      ),
    },
    {
      header: "Review",
      accessor: (slab) => {
        // Each car is rated on its own; the row shows the visit's
        // average when more than one has been rated.
        const ratings = slab.bookings
          .map((b) => reviewByBooking.get(b.id))
          .filter(Boolean)
          .map((r) => r!.captain_rating ?? r!.service_rating ?? r!.rating)
          .filter((v): v is number => typeof v === "number");
        if (!ratings.length)
          return <span className="text-xs text-[var(--color-text-secondary)]">{reviewsFailed ? "—" : "No Review Yet"}</span>;
        const rating = ratings.reduce((a, b) => a + b, 0) / ratings.length;
        return (
          <span className="flex items-center gap-1 text-xs">
            <Star className="h-3 w-3 fill-[var(--color-secondary)] text-[var(--color-secondary)]" /> {rating.toFixed(1)}
            {ratings.length > 1 ? <span className="text-[var(--color-text-secondary)]">· {ratings.length} cars</span> : null}
          </span>
        );
      },
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <button onClick={onBack} className="mb-2 flex items-center gap-1 text-sm text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]">
            <ChevronLeft className="h-4 w-4" /> All Service Centers
          </button>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">{centerName ? `Bookings · ${centerName}` : "Bookings"}</h1>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">Tap a booking to see it and act on it.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <MoneyPageCheckButton bookings={slabs.flatMap((s) => s.bookings.map((b) => ({ id: b.id, number: b.booking_number })))} />
          <Button variant="outline" onClick={onShowRecycleBin}>
            <Trash2 className="h-4 w-4" /> Recycle Bin
          </Button>
          <Button variant="outline" onClick={() => setManageMode(true)}>
            <ClipboardEdit className="h-4 w-4" /> Manage This Center's Queue
          </Button>
        </div>
      </div>

      <div className="space-y-3">
        <BookingFilterBar
          search={search}
          onSearchChange={setSearch}
          sortOrder={sortOrder}
          onSortOrderChange={setSortOrder}
          dateFrom={dateFrom}
          onDateFromChange={setDateFrom}
          dateTo={dateTo}
          onDateToChange={setDateTo}
          extraActive={[status, washType, moneyFilter].filter(Boolean).length}
          onExtraClear={() => {
            setStatus("");
            setWashType("");
            setMoneyFilter("");
          }}
          extra={[
            <Select key="status" label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">All Statuses</option>
              <option value="awaiting_payment">Payment Pending</option>
              <option value="pending">Pending</option>
              <option value="assigned">Assigned</option>
              <option value="captain_on_the_way">On The Way</option>
              <option value="service_started">In Progress</option>
              <option value="completed">Completed</option>
              <option value="cancelled">Cancelled</option>
              <option value="rescheduled">Rescheduled</option>
            </Select>,
            <WashTypeSelect key="wash" value={washType} onChange={setWashType} />,
            <Select key="money" label="Money" value={moneyFilter} onChange={(e) => setMoneyFilter(e.target.value as "" | "review" | "due")}>
              <option value="">All Bookings</option>
              <option value="due">Completed, Payment Due</option>
              <option value="review">Needs Money Review (As Of Last Scan)</option>
            </Select>,
          ]}
        />
      </div>

      {reviewsFailed && (
        <p role="alert" className="text-sm text-[var(--color-text-secondary)]">
          Couldn't load reviews for these bookings.{" "}
          <button
            type="button"
            className="font-semibold text-[var(--color-primary)] hover:underline disabled:opacity-60"
            disabled={reviewsQuery.isFetching}
            onClick={() => void reviewsQuery.refetch()}
          >
            Try Again
          </button>
        </p>
      )}

      {/* One row per VISIT: several cars wash on one trip are one job to
          dispatch and one bill, so they share a row that lists every car.
          The drawer that opens from it shows each car's own work. */}
      <DataTable<BookingSlab & { id: string }>
        isLoading={isLoading}
        data={slabs}
        error={error}
        onRetry={() => void refetch()}
        emptyTitle={debouncedSearch || dateFrom || dateTo || status ? "No Bookings Match" : "No Bookings"}
        onRowClick={(slab) => setSelectedBooking(slab.primary)}
        columns={columns}
        mobileCard={(slab) => {
          // The same cells as the table, without the labels and blanks a phone has no room for.
          const cell = (header: string) => columns.find((c) => c.header === header)!.accessor(slab);
          return (
            <div className="space-y-1.5 text-sm">
              <div className="flex items-start justify-between gap-2">
                <p className="min-w-0 font-semibold text-[var(--color-text-primary)]">{slab.primary.customer_name || "—"}</p>
                <span className="shrink-0 font-mono-num font-semibold">₹{slab.totalAmount}</span>
              </div>
              {cell("Vehicle & Service")}
              <p className="text-[13px]">{cell("Slot")}</p>
              {slab.bookings.some((b) => (b as StaffBooking).added_services?.length) && cell("Added On Site")}
              <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--color-text-secondary)]">
                {cell("Status")}
                {cell("Booking #")}
              </div>
            </div>
          );
        }}
      />

      {data?.meta && <Pager page={page} totalPages={data.meta.total_pages} total={data.meta.total} onPage={setPage} busy={isFetching} />}

      <BookingDetailDrawer
        booking={selectedBooking}
        onClose={() => setSelectedBooking(null)}
        centerName={centerName}
        captainName={selectedBooking ? captainNameOf(selectedBooking.captain_id) : null}
      />
    </div>
  );
}

/** Soft-deleted bookings, platform-wide (deletion isn't center-scoped —
 *  an admin can delete from any center). Reversible for 30 days (see
 *  main.py's purge sweep) via Restore; "Force delete permanently" is the
 *  one irreversible action here, gated by its own confirmation plus the
 *  money-attached warning chips already visible inline on the row. */
function RecycleBinView({ onBack, backLabel }: { onBack: () => void; backLabel: string }) {
  const queryClient = useQueryClient();
  const confirm = useConfirm();
  const { push: pushToast } = useToast();
  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["admin-recycle-bin"] });
    queryClient.invalidateQueries({ queryKey: ["admin-center-bookings"] });
    queryClient.invalidateQueries({ queryKey: ["admin-center-summaries"] });
  };

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["admin-recycle-bin"],
    queryFn: () => bookingApi.recycleBin({ page: 1, page_size: 100 }),
    // Deletes from the manager queue (admin "Manage" mode) don't invalidate this key.
    refetchOnMount: "always",
  });

  const restoreMutation = useMutation({
    mutationFn: (id: string) => bookingApi.restore(id),
    onSuccess: () => {
      invalidate();
      pushToast({ tone: "success", title: "Restored" });
    },
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  // Deliberately NOT a plain useMutation(force: true) — that would send
  // force on every click, making the backend's money-attached gate
  // (captain wallet / paid online payment / complaint) unreachable from
  // the product entirely. Try un-forced first; only on that specific
  // refusal does this escalate to a second, more explicit confirmation
  // before retrying with force — matching "admin FORCEFULLY deleted" as
  // a deliberate override, not the default path.
  const [permanentlyDeletingId, setPermanentlyDeletingId] = useState<string | null>(null);
  const permanentlyDelete = async (id: string, label: string) => {
    if (
      !(await confirm({
        title: `Permanently Delete ${label}?`,
        message: "This cannot be undone — the booking and everything tied to it (status history, notifications, review, GPS trail) is gone for good.",
        tone: "danger",
      }))
    )
      return;
    setPermanentlyDeletingId(id);
    try {
      await bookingApi.permanentlyDelete(id, false);
      invalidate();
      pushToast({ tone: "success", title: "Permanently deleted" });
    } catch (err) {
      const message = getErrorMessage(err);
      if (!message.includes("Use force to delete anyway")) {
        pushToast({ tone: "error", title: message });
        return;
      }
      const forced = await confirm({
        title: "Money Is Attached To This Booking",
        message: `${message} Deleting it here does not reverse any payment, payout, or refund — that stays a manual (or Razorpay) matter. Force delete anyway?`,
        tone: "danger",
        confirmLabel: "Force Delete",
      });
      if (!forced) return;
      try {
        await bookingApi.permanentlyDelete(id, true);
        invalidate();
        pushToast({ tone: "success", title: "Permanently deleted" });
      } catch (err2) {
        pushToast({ tone: "error", title: getErrorMessage(err2) });
      }
    } finally {
      setPermanentlyDeletingId(null);
    }
  };

  // Group multi-car visits into one row, same as the browse table above —
  // without this a 2-car visit's soft-delete showed as two identical-
  // looking rows, and restoring/deleting either one (both already expand
  // to the whole group server-side) left the OTHER row stale until refetch.
  const slabs = toSlabs(data?.data || []).map((slab) => ({ ...slab, id: slab.key }));

  const flagChips = (b: Booking) => {
    const flags = b.deleted_flags;
    if (!flags) return null;
    const labels = [
      flags.had_captain_earning && "Captain Already Paid",
      flags.had_paid_online_payment && "Customer Paid Online",
      flags.had_complaints && "Has A Complaint",
    ].filter(Boolean) as string[];
    if (!labels.length) return null;
    return (
      <div className="mt-1 flex flex-wrap gap-1">
        {labels.map((l) => (
          <span key={l} className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-700">
            <AlertTriangle className="h-2.5 w-2.5" /> {l}
          </span>
        ))}
      </div>
    );
  };

  return (
    <div className="space-y-6">
      <div>
        <button onClick={onBack} className="mb-2 flex items-center gap-1 text-sm text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]">
          <ChevronLeft className="h-4 w-4" /> {backLabel}
        </button>
        <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Recycle Bin</h1>
        <p className="mt-1 text-sm text-[var(--color-text-secondary)]">
          Deleted bookings stay here for 30 days before they're removed automatically — restore one, or delete it permanently now.
        </p>
      </div>

      <DataTable<BookingSlab & { id: string }>
        isLoading={isLoading}
        data={slabs}
        error={error}
        onRetry={() => void refetch()}
        emptyTitle="Recycle Bin Is Empty"
        columns={[
          {
            header: "Booking",
            accessor: (slab) => (
              <div>
                <span className="font-mono-num font-medium text-black">
                  {slab.isVisit ? slab.bookings.map((b) => b.booking_number).join(" · ") : slab.primary.booking_number}
                </span>
                <p className="text-xs text-[var(--color-text-secondary)]">{slab.primary.customer_name || "—"}</p>
                <p className="text-xs text-[var(--color-text-secondary)]">
                  {slab.isVisit ? slab.bookings.map(bookingCarAndService).filter(Boolean).join(" + ") : bookingCarAndService(slab.primary)}
                </p>
                {flagChips(slab.primary)}
              </div>
            ),
          },
          { header: "Amount", accessor: (slab) => <span className="font-mono-num">₹{slab.totalAmount}</span> },
          { header: "Status When Deleted", accessor: (slab) => <StatusBadge status={slab.status} /> },
          { header: "Deleted", accessor: (slab) => (slab.primary.deleted_at ? format(slab.primary.deleted_at) : "—") },
          {
            header: "Purge In",
            accessor: (slab) => (
              <span className={slab.primary.days_remaining != null && slab.primary.days_remaining <= 3 ? "font-semibold text-[var(--color-error)]" : ""}>
                {slab.primary.days_remaining != null ? `${slab.primary.days_remaining} day${slab.primary.days_remaining === 1 ? "" : "s"}` : "—"}
              </span>
            ),
          },
          {
            header: "",
            accessor: (slab) => (
              <div className="flex gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  isLoading={restoreMutation.isPending && restoreMutation.variables === slab.primary.id}
                  onClick={() => restoreMutation.mutate(slab.primary.id)}
                >
                  <RotateCcw className="h-3.5 w-3.5" /> Restore
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  isLoading={permanentlyDeletingId === slab.primary.id}
                  onClick={() =>
                    permanentlyDelete(slab.primary.id, slab.isVisit ? slab.bookings.map((b) => b.booking_number).join(", ") : slab.primary.booking_number)
                  }
                >
                  <Trash2 className="h-3.5 w-3.5 text-[var(--color-error)]" /> Delete Permanently
                </Button>
              </div>
            ),
          },
        ]}
      />
    </div>
  );
}
