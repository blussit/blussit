import { useEffect, useMemo, useState, type ReactNode } from "react";
import RemovedTypeTag from "../../components/shared/RemovedTypeTag";
import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import { AlertTriangle, Ban, CalendarClock, CheckCircle2, ClipboardCheck, Clock, EyeOff, LockOpen, MapPinOff, Phone, Sparkles, UserCheck } from "lucide-react";
import { bookingApi } from "../../api/booking";
import { adminServiceCenterApi, staffDirectoryApi } from "../../api/admin";
import { Button, Card, DataTable, ErrorState, Select, StatusBadge } from "../../components/ui";
import { bookingServiceLabel, toSlabs, type BookingSlab } from "../../lib/bookingGroups";
import { vehicleLabel } from "../../lib/constants";
import { toTitle } from "../../lib/titleCase";
import { BookingFilterBar } from "../../components/shared/BookingFilterBar";
import { Filters } from "../../components/shared/Filters";
import { WashTypeSelect } from "../../components/shared/WashTypeSelect";
import { BookingDetailDrawer } from "../../components/shared/BookingDetailDrawer";
import { CustomerEditedChip } from "../../components/shared/BookingStaffExtras";
import type { StaffBooking } from "../../api/staffBookings";
import { AssignCaptainDialog, MarkDoneDialog, ResolveIssueDialog, useBookingQuickActions } from "../../components/shared/BookingActionDialogs";
import { RescheduleDialog } from "../../components/shared/RescheduleDialog";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { format, minutesUntilSlotStart, URGENT_ASSIGNMENT_MINUTES, formatSlot } from "../../lib/date";
import { getErrorMessage } from "../../lib/api-client";
import { hasLocationWarning, isOpenIssue, issueLabel, needsCaptain } from "../../lib/constants";
import { refreshBookings, slotOver, visitActions } from "../../lib/bookingActions";
import type { SortOrder } from "../../lib/useBookingFilters";
import { useLiveChannel } from "../../lib/socket";
import type { ApiPaginated } from "../../lib/api-client";
import type { Booking } from "../../types";

type View = "attention" | "late_starts" | "all";

// Needs a captain AND starts soon — no lead time left, this is the one that
// actually has to be assigned right now, not just "sometime today".
const isUrgentUnassigned = (b: Booking) => needsCaptain(b) && minutesUntilSlotStart(b.scheduled_date, b.scheduled_slot) <= URGENT_ASSIGNMENT_MINUTES;

// Every booking the captain actually started late on, regardless of
// whether that flag has since been resolved — this is a monitoring list
// ("how often is this happening"), not just an actionable one, so it
// intentionally isn't limited to currently-open issues the way the
// "Flagged issues" section is.
const startedLate = (b: Booking) => b.captain_start_stage === "late" || b.captain_start_stage === "severely_late";

// "YYYY-MM" -> "August 2026" — built from plain y/m integers (never a
// timezone-sensitive Date.parse of the key itself) for the late-starts
// month filter.
const monthLabel = (key: string) => {
  const [y, m] = key.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString("en-IN", { month: "long", year: "numeric" });
};

// One-click status filters for the "All bookings" view — same pill pattern
// as the captain dashboard's filters, so a manager can jump straight to
// e.g. every completed or cancelled booking instead of digging through a
// dropdown.
const STATUS_FILTERS = [
  { label: "All", value: "" },
  // Never in the assignment queue (they aren't confirmed bookings) — this
  // filter exists so a manager can FIND one when a customer rings up
  // saying they booked and you can't see it.
  { label: "Payment Pending", value: "awaiting_payment" },
  { label: "Pending", value: "pending" },
  { label: "Assigned", value: "assigned" },
  { label: "On The Way", value: "captain_on_the_way" },
  { label: "In Progress", value: "service_started" },
  { label: "Completed", value: "completed" },
  { label: "Cancelled", value: "cancelled" },
  { label: "Rescheduled", value: "rescheduled" },
];

function byScheduledAsc(a: Booking, b: Booking) {
  const d = new Date(a.scheduled_date).getTime() - new Date(b.scheduled_date).getTime();
  return d !== 0 ? d : (a.scheduled_slot || "").localeCompare(b.scheduled_slot || "");
}

const PRIORITY_RANK: Record<string, number> = { high: 0, medium: 1, low: 2 };
// Priority first (HIGH before MEDIUM before LOW), then within the same
// priority the existing cutoff/slot-timing order — matches the ops spec's
// tiebreak sequence exactly.
function byPriorityThenScheduled(a: Booking, b: Booking) {
  const p = (PRIORITY_RANK[a.priority] ?? 1) - (PRIORITY_RANK[b.priority] ?? 1);
  return p !== 0 ? p : byScheduledAsc(a, b);
}

const PRIORITY_OPTIONS: ("high" | "medium" | "low")[] = ["high", "medium", "low"];

// Every list here is filtered and paged by the server, so however many
// bookings a center has, each one is reachable — none silently falls off
// the end of "the newest 100".
const PAGE_SIZE = 100;
// Infinite lists stop their timer refetch beyond this many loaded pages.
const MAX_POLLED_PAGES = 3;
const nextPage = (last: ApiPaginated<Booking>) => (last.meta.page < last.meta.total_pages ? last.meta.page + 1 : undefined);

/** "Sedan · Star Wash" — staff always see the car TYPE with the wash. */
function bookingLabel(b: Booking): string {
  const car = toTitle(b.vehicle_type_name || b.vehicle_label);
  const service = toTitle(bookingServiceLabel(b));
  return car ? `${car} · ${service}` : service;
}

/** One line per visit: every car on it, each with its own wash. */
function slabLabel(slab: BookingSlab): string {
  return slab.isVisit ? slab.bookings.map(bookingLabel).join(" + ") : bookingLabel(slab.primary);
}

/** The top of a booking card: who → when → booking number → what was booked
 * (car type + service, highlighted). Same order on every card in the queue. */
function BookingCardHead({ b, ids, label, chip, after }: { b: Booking; ids: string; label: string; chip?: ReactNode; after?: string }) {
  return (
    <div className="min-w-0">
      <p className="flex flex-wrap items-center gap-x-2 text-[15px] font-bold text-black">
        {b.customer_name || "Customer"}
        {b.customer_phone && (
          <span className="inline-flex items-center gap-1 text-[13px] font-medium text-[var(--color-text-secondary)]">
            <Phone className="h-3 w-3" /> {b.customer_phone}
          </span>
        )}
      </p>
      <p className="mt-0.5 text-sm font-semibold text-[var(--color-text-primary)]">
        {format(b.scheduled_date)} · {formatSlot(b.scheduled_slot)}
        {after && <span className="font-normal text-[var(--color-text-secondary)]"> · {after}</span>}
      </p>
      <p className="mt-0.5 flex flex-wrap items-center gap-2 font-mono-num text-xs font-semibold text-[var(--color-text-secondary)]">
        {ids}
        {chip}
      </p>
      <p className="mt-1.5 inline-flex max-w-full items-center gap-1.5 rounded-lg bg-[#FFF4CC] px-2 py-1 text-[13px] font-semibold text-black">
        <Sparkles className="h-3 w-3 shrink-0" /> <span className="min-w-0">{label}</span>
      </p>
    </div>
  );
}

/** The single clear answer to "what's going on with this booking" — blank
 * for a normal healthy booking, since there's nothing to explain. */
function WhatHappened({ booking }: { booking: Booking }) {
  // The location warning is RED and sits above everything else (never blocks the captain).
  if (hasLocationWarning(booking) && booking.status !== "cancelled") {
    return (
      <span className="flex flex-col gap-1">
        <LocationWarningLine booking={booking} />
        <WhatHappenedBase booking={booking} />
      </span>
    );
  }
  return <WhatHappenedBase booking={booking} />;
}

/** "Captain Ravi entered the service code 2.0 km away from the customer's address" — red. */
function LocationWarningLine({ booking }: { booking: Booking }) {
  return (
    <span className="flex items-start gap-1 text-xs font-semibold text-[var(--color-error)]" data-testid="queue-location-warning">
      <MapPinOff className="mt-0.5 h-3 w-3 shrink-0" /> {booking.location_warning?.message}
    </span>
  );
}

function WhatHappenedBase({ booking }: { booking: Booking }) {
  if (booking.status === "cancelled") {
    return (
      <span className="flex items-center gap-1 text-xs text-[var(--color-text-secondary)]">
        <Ban className="h-3 w-3" /> Cancelled{booking.cancellation_reason ? ` — ${booking.cancellation_reason}` : ""}
      </span>
    );
  }
  if (booking.issue_flag) {
    const label = issueLabel(booking.issue_flag);
    if (isOpenIssue(booking)) {
      return (
        <span className="flex items-center gap-1 text-xs font-medium text-amber-700">
          <AlertTriangle className="h-3 w-3" /> {label} — Needs Action
        </span>
      );
    }
    return <span className="text-xs text-[var(--color-text-secondary)]">{label} — Resolved</span>;
  }
  return null;
}

export default function BookingQueuePage({ centerIdOverride }: { centerIdOverride?: string } = {}) {
  const { user } = useAuth();
  // Admin, managing one center's queue from AdminBookingsPage — an admin
  // has no service_center_id of their own (they oversee every center), so
  // the picker there supplies which one explicitly. A manager's own route
  // never passes this and keeps using their own center, unchanged.
  const centerId = centerIdOverride ?? (user?.service_center_id || "");
  const queryClient = useQueryClient();

  const [view, setView] = useState<View>("attention");
  const [statusFilter, setStatusFilter] = useState("");
  const [lateStartMonth, setLateStartMonth] = useState("");
  const [lateStartCaptainId, setLateStartCaptainId] = useState("");

  // "New since I last opened this tab" — not a running total. Persisted per
  // manager so it survives a refresh; missing (never-visited) reads as 0,
  // which correctly counts everything currently late-started as new on a
  // manager's very first-ever visit to this tab.
  const lateStartsSeenKey = user?.id ? `late_starts_seen_at:${user.id}` : null;
  const [lateStartsSeenAt, setLateStartsSeenAt] = useState<number>(() => {
    const stored = lateStartsSeenKey ? localStorage.getItem(lateStartsSeenKey) : null;
    return stored ? Number(stored) : 0;
  });
  const markLateStartsSeen = () => {
    const now = Date.now();
    setLateStartsSeenAt(now);
    if (lateStartsSeenKey) localStorage.setItem(lateStartsSeenKey, String(now));
  };

  // The one-tap next steps on a card; everything else is in the booking drawer.
  const [assigning, setAssigning] = useState<Booking | null>(null);
  const [resolving, setResolving] = useState<Booking | null>(null);
  const [moving, setMoving] = useState<Booking | null>(null);
  const [doneBooking, setDoneBooking] = useState<Booking | null>(null);
  const navigate = useNavigate();
  const { push: pushToast } = useToast();
  const quick = useBookingQuickActions();

  const [selectedBooking, setSelectedBooking] = useState<Booking | null>(null);
  const { data: center } = useQuery({ queryKey: ["center-detail-for-queue", centerId], queryFn: () => adminServiceCenterApi.get(centerId), enabled: !!centerId });

  // Wash type narrows every view of the queue.
  const [washType, setWashType] = useState("");
  const washSelect = <WashTypeSelect value={washType} onChange={setWashType} />;

  // "Needs attention" = every booking still waiting for a captain plus every
  // open flag, soonest first, however old — fetched by that exact filter.
  const attentionQuery = useInfiniteQuery({
    queryKey: ["center-bookings", centerId, "attention", washType],
    queryFn: ({ pageParam }) => bookingApi.forCenter(centerId, { scope: "attention", sort: "scheduled_asc", page: pageParam, page_size: PAGE_SIZE, service_id: washType || undefined }),
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: !!centerId,
    // Live-pushed over "center-bookings:{centerId}" (see below) — this
    // interval is just the reconnect-window fallback. An interval refetch
    // re-reads every loaded page, so it stops once a manager has paged
    // deep (the live push still refreshes the list).
    refetchInterval: (query) => ((query.state.data?.pages.length ?? 0) > MAX_POLLED_PAGES ? false : 60000),
    refetchIntervalInBackground: true,
  });
  const attentionItems = useMemo(() => attentionQuery.data?.pages.flatMap((p) => p.data) ?? [], [attentionQuery.data]);
  const attentionTotal = attentionQuery.data?.pages[0]?.meta.total ?? 0;
  const isLoading = attentionQuery.isLoading;

  const lateQuery = useInfiniteQuery({
    queryKey: ["center-bookings", centerId, "late-starts", washType],
    queryFn: ({ pageParam }) => bookingApi.forCenter(centerId, { scope: "late_starts", sort: "scheduled_desc", page: pageParam, page_size: PAGE_SIZE, service_id: washType || undefined }),
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: !!centerId,
  });
  const lateItems = useMemo(() => lateQuery.data?.pages.flatMap((p) => p.data) ?? [], [lateQuery.data]);

  // "All bookings": status / search / date window / sort run on the server,
  // one page at a time.
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(search.trim()), 350);
    return () => window.clearTimeout(timer);
  }, [search]);
  const [sortOrder, setSortOrder] = useState<SortOrder>("newest");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  // 'Completed, Payment Due': done washes that still owe money (same due bucket as every report); `?money=due` opens it directly.
  const [paymentDue, setPaymentDue] = useState(() => new URLSearchParams(window.location.search).get("money") === "due");
  const [page, setPage] = useState(1);
  useEffect(() => setPage(1), [statusFilter, query, sortOrder, dateFrom, dateTo, washType, centerId, paymentDue]);
  const allQuery = useQuery({
    queryKey: ["center-bookings", centerId, "all", statusFilter, query, sortOrder, dateFrom, dateTo, washType, paymentDue, page],
    queryFn: () =>
      bookingApi.forCenter(centerId, {
        status: paymentDue ? "completed" : statusFilter || undefined,
        ...(paymentDue ? { payment_due: true } : {}),
        q: query || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        sort: sortOrder === "newest" ? "scheduled_desc" : "scheduled_asc",
        service_id: washType || undefined,
        page,
        page_size: PAGE_SIZE,
      }),
    enabled: !!centerId && view === "all",
    placeholderData: keepPreviousData,
  });
  const allItems = useMemo(() => allQuery.data?.data ?? [], [allQuery.data]);
  const allPages = allQuery.data?.meta.total_pages ?? 0;

  useLiveChannel(centerId ? `center-bookings:${centerId}` : null, (message) => {
    // The same channel also carries plan / wallet pings (useLiveRefresh
    // handles those); the queue only reacts to bookings and their money.
    if (message.kind && message.kind !== "booking" && message.kind !== "payment") return;
    queryClient.invalidateQueries({ queryKey: ["center-bookings", centerId] });
  });

  const captainsQuery = useQuery({
    queryKey: ["center-captains-list", centerId],
    queryFn: () => staffDirectoryApi.captainsForCenter(centerId, { page: 1, page_size: 100 }),
    enabled: !!centerId,
  });
  const captains = captainsQuery.data;

  // A self-assigned booking's captain_id is the MANAGER's own id, which
  // isn't in the captains list — the booking's own captain card covers it.
  const captainName = (id?: string | null, card?: string | null) => {
    if (!id) return "—";
    if (id === user?.id) return `${user?.full_name || "You"} (You)`;
    return captains?.data.find((c) => c.id === id)?.full_name || card || "—";
  };

  // Excludes anything already flagged (isOpenIssue) — once the automated
  // sweep has flagged a booking (e.g. its window fully expired with no
  // captain), it belongs ONLY in "Flagged issues" below with that section's
  // more accurate, more severe wording. Without this exclusion the exact
  // same booking showed in BOTH sections at once with contradictory
  // messages — "Starting now — assign immediately" right next to "window
  // expired — needs action" for the same booking, which is exactly the
  // confusing double-listing this line exists to prevent.
  const newBookings = useMemo(() => attentionItems.filter((b) => needsCaptain(b) && !isOpenIssue(b)).sort(byPriorityThenScheduled), [attentionItems]);
  const openIssues = useMemo(() => attentionItems.filter(isOpenIssue).sort(byPriorityThenScheduled), [attentionItems]);
  // Red: a step accepted from outside the boundary / without GPS. Bookings that are
  // ALSO flagged show it inside their flagged card instead (WhatHappened), once.
  const locationWarned = useMemo(
    () => attentionItems.filter((b) => hasLocationWarning(b) && !isOpenIssue(b)).sort(byPriorityThenScheduled),
    [attentionItems],
  );
  const lateStartBookings = useMemo(
    () => lateItems.filter(startedLate).sort((a, b) => new Date(b.scheduled_date).getTime() - new Date(a.scheduled_date).getTime()),
    [lateItems]
  );
  // heading_at is set the moment a captain starts heading out — the exact
  // instant captain_start_stage gets decided — so it's what "new" means
  // here, independent of whichever month/captain filter is active below.
  const newLateStartsCount = useMemo(
    () => lateStartBookings.filter((b) => new Date(b.heading_at || 0).getTime() > lateStartsSeenAt).length,
    [lateStartBookings, lateStartsSeenAt]
  );
  const lateStartMonths = useMemo(() => {
    const keys = new Set(lateStartBookings.map((b) => b.scheduled_date.slice(0, 7))); // "YYYY-MM"
    return Array.from(keys).sort((a, b) => b.localeCompare(a));
  }, [lateStartBookings]);
  const lateStartCaptainIds = useMemo(() => {
    const ids = new Set(lateStartBookings.map((b) => b.captain_id).filter((id): id is string => Boolean(id)));
    return Array.from(ids);
  }, [lateStartBookings]);
  const visibleLateStarts = useMemo(
    () =>
      lateStartBookings.filter(
        (b) => (!lateStartMonth || b.scheduled_date.slice(0, 7) === lateStartMonth) && (!lateStartCaptainId || b.captain_id === lateStartCaptainId)
      ),
    [lateStartBookings, lateStartMonth, lateStartCaptainId]
  );
  // Supports "jump straight to this one booking" links from elsewhere in
  // the app (e.g. a booking row in a captain's profile) — ?highlight=<id>
  // switches to the "All bookings" view and searches for that booking's
  // own number, which narrows the table down to exactly that one row
  // without needing any scroll-to-row machinery in the shared DataTable.
  const [searchParams, setSearchParams] = useSearchParams();
  useEffect(() => {
    const highlightId = searchParams.get("highlight");
    if (!highlightId) return;
    let cancelled = false;
    // Looked up by id, not searched for in whatever page is loaded — the
    // booking may be months old.
    bookingApi
      .get(highlightId)
      .then((target) => {
        if (cancelled) return;
        setView("all");
        setStatusFilter("");
        setDateFrom("");
        setDateTo("");
        setSearch(target.booking_number);
      })
      .catch(() => undefined)
      .finally(() => {
        if (cancelled) return;
        setSearchParams((prev) => {
          const next = new URLSearchParams(prev);
          next.delete("highlight");
          return next;
        }, { replace: true });
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  // Optimistic: the dropdown flips at once in every cached queue list (infinite pages and the
  // paged "all" list); a failed call restores the snapshot and shows the same error toast.
  const priorityMutation = useMutation({
    mutationFn: ({ id, priority }: { id: string; priority: "high" | "medium" | "low" }) => bookingApi.updatePriority(id, priority),
    onMutate: async ({ id, priority }) => {
      const key = ["center-bookings", centerId];
      await queryClient.cancelQueries({ queryKey: key });
      const snapshot = queryClient.getQueriesData<unknown>({ queryKey: key });
      const patchRows = (rows: Booking[]) => rows.map((b) => (b.id === id ? { ...b, priority } : b));
      queryClient.setQueriesData<unknown>({ queryKey: key }, (old: unknown) => {
        const o = old as { pages?: { data?: Booking[] }[]; data?: Booking[] } | undefined;
        if (o?.pages) return { ...o, pages: o.pages.map((p) => (Array.isArray(p.data) ? { ...p, data: patchRows(p.data) } : p)) };
        if (Array.isArray(o?.data)) return { ...o, data: patchRows(o!.data!) };
        return old;
      });
      return { snapshot };
    },
    onError: (err, _vars, ctx) => {
      ctx?.snapshot.forEach(([k, v]) => queryClient.setQueryData(k, v));
      pushToast({ tone: "error", title: "Couldn't Change The Priority", message: getErrorMessage(err) });
    },
    onSettled: () => void refreshBookings(queryClient),
  });

  const prioritySelector = (b: Booking) => (
    // Stops here, including clicks inside the dropdown: they must not open the booking.
    <div onClick={(e) => e.stopPropagation()}>
      <Select
        compact
        aria-label={`Priority of ${b.booking_number}`}
        wrapperClassName="w-[104px]"
        value={b.priority || "medium"}
        disabled={priorityMutation.isPending}
        onChange={(e) => priorityMutation.mutate({ id: b.id, priority: e.target.value as "high" | "medium" | "low" })}
      >
        {PRIORITY_OPTIONS.map((p) => (
          <option key={p} value={p}>
            {toTitle(p)}
          </option>
        ))}
      </Select>
    </div>
  );

  // Only the next step(s) on a card, by the same rules as the drawer
  // (lib/bookingActions). Reschedule, cancel and the money buttons live in the
  // drawer ("Manage"). stopPropagation: the card itself opens the drawer too.
  const bookingActions = (visit: Booking[]) => {
    const can = visitActions(visit);
    const warned = visit.find(hasLocationWarning);
    return (
      <div className="flex flex-wrap items-center gap-2" onClick={(e) => e.stopPropagation()}>
        {can.unlock && (
          <Button size="sm" isLoading={quick.unlocking} onClick={() => void quick.unlockArrival(can.unlock!)}>
            <LockOpen className="h-3.5 w-3.5" /> Unlock Arrival Check
          </Button>
        )}
        {warned && (
          <Button size="sm" variant="outline" isLoading={quick.ignoring} onClick={() => quick.ignoreWarning(warned)} data-testid="queue-ignore-location-warning">
            <EyeOff className="h-3.5 w-3.5" /> Ignore
          </Button>
        )}
        {can.assign && (
          <Button size="sm" onClick={() => setAssigning(can.assign!)}>
            <UserCheck className="h-3.5 w-3.5" /> Assign Captain
          </Button>
        )}
        {can.reassign && (
          <Button size="sm" variant="outline" onClick={() => setAssigning(can.reassign!)}>
            <UserCheck className="h-3.5 w-3.5" /> Reassign Captain
          </Button>
        )}
        {can.late && can.reschedule && (
          <Button size="sm" onClick={() => setMoving(can.reschedule!)}>
            <CalendarClock className="h-3.5 w-3.5" /> Reschedule
          </Button>
        )}
        {can.markDone && (
          <Button size="sm" variant="outline" onClick={() => setDoneBooking(can.markDone!)}>
            <ClipboardCheck className="h-3.5 w-3.5" /> Mark As Done
          </Button>
        )}
        {can.issue && (
          <Button size="sm" variant="outline" onClick={() => setResolving(can.issue!)}>
            <CheckCircle2 className="h-3.5 w-3.5" /> Resolve
          </Button>
        )}
        <Button size="sm" variant="ghost" onClick={() => setSelectedBooking(visit[0])}>
          Manage
        </Button>
      </div>
    );
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Booking Queue</h1>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">Assign captains and handle anything that needs your attention.</p>
        </div>
        {/* Manager-only: the admin's center view (centerIdOverride) can't
            use /manager/log-job, and the server logs a job into the
            MANAGER's own center (require_manager). */}
        {!centerIdOverride && (
          <Button onClick={() => navigate("/manager/log-job")}>
            <ClipboardCheck className="h-4 w-4" /> Log A Done Job
          </Button>
        )}
      </div>

      <div className="grid grid-cols-[1.4fr_1fr_1fr] gap-1 rounded-xl bg-[#EEF3FA] p-1 sm:inline-grid sm:auto-cols-max sm:grid-flow-col" role="tablist">
        {(
          [
            ["attention", "Needs Attention", attentionTotal],
            ["late_starts", "Late Starts", newLateStartsCount],
            ["all", "All Bookings", 0],
          ] as const
        ).map(([key, label, count]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={view === key}
            onClick={() => {
              setView(key);
              if (key === "late_starts") markLateStartsSeen();
            }}
            className={`flex min-h-10 items-center justify-center gap-1 whitespace-nowrap rounded-lg px-1 text-[12px] font-semibold sm:gap-1.5 sm:px-4 sm:text-sm ${
              view === key ? "bg-white text-[#0A66F0] shadow-sm" : "text-[#5F6878]"
            }`}
          >
            {label}
            {count > 0 && <span className={`rounded-full px-1.5 text-[11px] font-bold ${view === key ? "bg-[#0A66F0] text-white" : "bg-white text-[#5F6878]"}`}>{count}</span>}
          </button>
        ))}
      </div>

      {view === "attention" && attentionQuery.isError && !attentionQuery.data ? (
        <ErrorState message="Couldn't load the queue." busy={attentionQuery.isFetching} onRetry={() => void attentionQuery.refetch()} />
      ) : view === "attention" ? (
        <div className="space-y-6">
          <Filters active={washType ? 1 : 0} onClear={() => setWashType("")} className="!mb-0">
            {washSelect}
          </Filters>
          <section>
            <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold text-[var(--color-text-secondary)]">
              <CalendarClock className="h-4 w-4" /> New Bookings — Need A Captain ({newBookings.length})
            </h2>
            {!isLoading && newBookings.length === 0 ? (
              <p className="rounded-xl bg-gray-50 p-4 text-sm text-[var(--color-text-secondary)]">Nothing waiting on assignment.</p>
            ) : (
              <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                {toSlabs(newBookings).map((slab) => {
                  const b = slab.primary;
                  const minutesLeft = minutesUntilSlotStart(b.scheduled_date, b.scheduled_slot);
                  const urgent = isUrgentUnassigned(b);
                  return (
                  <Card
                    key={slab.key}
                    className={`cursor-pointer transition-shadow hover:shadow-[var(--shadow-lifted)] ${urgent ? "border-l-4 border-l-[var(--color-error)] bg-red-50/40 p-4" : "p-4"}`}
                    onClick={() => setSelectedBooking(b)}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <BookingCardHead
                        b={b}
                        ids={slab.isVisit ? slab.bookings.map((x) => x.booking_number).join(" · ") : b.booking_number}
                        label={slabLabel(slab)}
                        chip={
                          /* One trip, several cars — dispatching them
                             separately would send two captains to one gate. */
                          slab.isVisit && (
                            <span className="rounded-full bg-[#EEF3FA] px-2 py-0.5 text-[10px] font-bold text-[#0E1A33]">
                              1 Visit · {slab.vehicleCount} Vehicles
                            </span>
                          )
                        }
                      />
                      <div className="flex flex-col items-end gap-1.5">
                        <span className="font-mono-num text-sm font-semibold text-[var(--color-text-primary)]">₹{slab.totalAmount}</span>
                        {prioritySelector(b)}
                      </div>
                    </div>
                    {urgent && (
                      <div className="mt-2 flex items-center gap-1.5 text-xs font-semibold text-[var(--color-error)]">
                        <AlertTriangle className="h-3.5 w-3.5" />
                        {slotOver(b)
                          ? "Its time has passed — reschedule or cancel it"
                          : minutesLeft <= 0
                            ? "Starting now — assign immediately"
                            : `Starts in ${Math.round(minutesLeft)} min — assign now`}
                      </div>
                    )}
                    <div className="mt-3">{bookingActions(slab.bookings)}</div>
                  </Card>
                  );
                })}
              </div>
            )}
          </section>

          {locationWarned.length > 0 && (
            <section data-testid="queue-location-warnings">
              <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold text-[var(--color-error)]">
                <MapPinOff className="h-4 w-4" /> Location Warnings ({locationWarned.length})
              </h2>
              <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                {locationWarned.map((b) => (
                  <Card
                    key={b.id}
                    className="cursor-pointer border-l-4 border-l-[var(--color-error)] bg-red-50/40 p-4 transition-shadow hover:shadow-[var(--shadow-lifted)]"
                    onClick={() => setSelectedBooking(b)}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <BookingCardHead b={b} ids={b.booking_number} label={bookingLabel(b)} after={`Captain: ${captainName(b.captain_id, b.captain_profile?.full_name)}`} />
                      <StatusBadge status={b.status} />
                    </div>
                    <div className="mt-2">
                      <LocationWarningLine booking={b} />
                    </div>
                    <div className="mt-3">{bookingActions([b])}</div>
                  </Card>
                ))}
              </div>
            </section>
          )}

          <section>
            <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold text-amber-700">
              <AlertTriangle className="h-4 w-4" /> Flagged Issues ({openIssues.length})
            </h2>
            {!isLoading && openIssues.length === 0 ? (
              <p className="rounded-xl bg-gray-50 p-4 text-sm text-[var(--color-text-secondary)]">No open issues right now.</p>
            ) : (
              <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                {openIssues.map((b) => (
                  <Card
                    key={b.id}
                    className="cursor-pointer border-l-4 border-l-amber-500 bg-amber-50/40 p-4 transition-shadow hover:shadow-[var(--shadow-lifted)]"
                    onClick={() => setSelectedBooking(b)}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <BookingCardHead b={b} ids={b.booking_number} label={bookingLabel(b)} after={`Captain: ${captainName(b.captain_id, b.captain_profile?.full_name)}`} />
                      <div className="flex flex-col items-end gap-1.5">
                        <StatusBadge status={b.status} />
                        <CustomerEditedChip booking={b as StaffBooking} />
                        {prioritySelector(b)}
                      </div>
                    </div>
                    <div className="mt-2">
                      <WhatHappened booking={b} />
                    </div>
                    {b.issue_notes && <p className="mt-1.5 text-xs text-[var(--color-text-secondary)]">"{b.issue_notes}"</p>}
                    <div className="mt-3">{bookingActions([b])}</div>
                  </Card>
                ))}
              </div>
            )}
          </section>

          {attentionQuery.hasNextPage && (
            <Button variant="outline" className="w-full" isLoading={attentionQuery.isFetchingNextPage} onClick={() => void attentionQuery.fetchNextPage()}>
              Show More ({attentionTotal - attentionItems.length} not shown)
            </Button>
          )}
        </div>
      ) : view === "late_starts" ? (
        <div className="space-y-3">
          <Filters
            active={[lateStartMonth, lateStartCaptainId, washType].filter(Boolean).length}
            onClear={() => { setLateStartMonth(""); setLateStartCaptainId(""); setWashType(""); }}
          >
            <Select label="Month" value={lateStartMonth} onChange={(e) => setLateStartMonth(e.target.value)}>
              <option value="">All Months</option>
              {lateStartMonths.map((key) => (
                <option key={key} value={key}>
                  {monthLabel(key)}
                </option>
              ))}
            </Select>
            <Select label="Captain" value={lateStartCaptainId} onChange={(e) => setLateStartCaptainId(e.target.value)}>
              <option value="">All Captains</option>
              {lateStartCaptainIds.map((id) => (
                <option key={id} value={id}>
                  {captainName(id)}
                </option>
              ))}
            </Select>
            {washSelect}
          </Filters>
          {lateQuery.isError && !lateQuery.data ? (
            <ErrorState message="Couldn't load late starts." busy={lateQuery.isFetching} onRetry={() => void lateQuery.refetch()} />
          ) : !lateQuery.isLoading && visibleLateStarts.length === 0 ? (
            <p className="rounded-xl bg-gray-50 p-4 text-sm text-[var(--color-text-secondary)]">
              {lateStartBookings.length === 0 ? "No late starts recorded." : "No late starts match these filters."}
            </p>
          ) : (
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
              {visibleLateStarts.map((b) => (
                <Card
                  key={b.id}
                  className={`cursor-pointer transition-shadow hover:shadow-[var(--shadow-lifted)] ${
                    b.captain_start_stage === "severely_late"
                      ? "border-l-4 border-l-[var(--color-error)] bg-red-50/40 p-4"
                      : "border-l-4 border-l-amber-500 bg-amber-50/40 p-4"
                  }`}
                  onClick={() => setSelectedBooking(b)}
                >
                  <div className="flex items-start justify-between gap-2">
                    <BookingCardHead b={b} ids={b.booking_number} label={bookingLabel(b)} after={`Captain: ${captainName(b.captain_id, b.captain_profile?.full_name)}`} />
                    <StatusBadge status={b.status} />
                  </div>
                  <div className="mt-2 flex items-center gap-1.5 text-xs font-medium">
                    <Clock className={`h-3.5 w-3.5 ${b.captain_start_stage === "severely_late" ? "text-[var(--color-error)]" : "text-amber-700"}`} />
                    <span className={b.captain_start_stage === "severely_late" ? "text-[var(--color-error)]" : "text-amber-700"}>
                      {b.captain_start_stage === "severely_late" ? "Started Significantly Late" : "Started Late"}
                      {b.late_penalty_pct ? ` — ${b.late_penalty_pct}% pay penalty applied` : ""}
                    </span>
                  </div>
                  {isOpenIssue(b) && <p className="mt-1 text-xs text-amber-700">Still Flagged — Needs Action</p>}
                  <div className="mt-3">{bookingActions([b])}</div>
                </Card>
              ))}
            </div>
          )}
          {lateQuery.hasNextPage && (
            <Button variant="outline" className="w-full" isLoading={lateQuery.isFetchingNextPage} onClick={() => void lateQuery.fetchNextPage()}>
              Show Older Late Starts
            </Button>
          )}
        </div>
      ) : (
        <div className="space-y-4">
          <BookingFilterBar
            searchPlaceholder="Booking #, phone or customer name"
            search={search}
            onSearchChange={setSearch}
            sortOrder={sortOrder}
            onSortOrderChange={setSortOrder}
            dateFrom={dateFrom}
            onDateFromChange={setDateFrom}
            dateTo={dateTo}
            onDateToChange={setDateTo}
            extra={[
              <Select key="status" label="Status" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
                {STATUS_FILTERS.map((f) => (
                  <option key={f.label} value={f.value}>
                    {f.value ? f.label : "All Statuses"}
                  </option>
                ))}
              </Select>,
              <div key="wash">{washSelect}</div>,
              <Select key="payment" label="Payment" value={paymentDue ? "due" : ""} onChange={(e) => setPaymentDue(e.target.value === "due")}>
                <option value="">All Bookings</option>
                <option value="due">Completed, Payment Due</option>
              </Select>,
            ]}
            extraActive={[statusFilter, washType, paymentDue].filter(Boolean).length}
            onExtraClear={() => {
              setStatusFilter("");
              setWashType("");
              setPaymentDue(false);
            }}
          />

          {/* One row per VISIT — several cars wash on one trip are one
              booking to assign, reschedule or cancel. Every action below
              still fires on a single underlying car id (slab.primary),
              because the backend itself converges the whole visit onto
              whatever's chosen there (assigning/reassigning a captain,
              rescheduling, resolving a flag, changing priority) — this
              table just has to stop OFFERING two separate decisions for
              one visit, which is what let a manager assign two different
              cars of the same trip to two different captains. */}
          <DataTable<BookingSlab & { id: string }>
            isLoading={allQuery.isLoading}
            error={allQuery.isError ? allQuery.error : undefined}
            onRetry={() => void allQuery.refetch()}
            data={toSlabs(allItems).map((slab) => ({ ...slab, id: slab.key }))}
            emptyTitle="No Bookings"
            onRowClick={(slab) => setSelectedBooking(slab.primary)}
            columns={[
              {
                header: "Booking #",
                accessor: (slab) => (
                  <span className="flex flex-wrap items-center gap-1.5">
                    <span className="font-mono-num">{slab.isVisit ? slab.bookings.map((b) => b.booking_number).join(" · ") : slab.primary.booking_number}</span>
                    {slab.isVisit && (
                      <span
                        title="Several vehicles wash on one visit — one trip, one captain, one payment"
                        className="rounded-full bg-[#EEF3FA] px-1.5 py-0.5 text-[9px] font-bold text-[#0E1A33]"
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
                    <span className="text-xs text-[var(--color-text-secondary)]">{bookingLabel(slab.primary)}</span>
                  ),
              },
              { header: "Date", accessor: (slab) => `${format(slab.primary.scheduled_date)} · ${formatSlot(slab.primary.scheduled_slot)}` },
              { header: "Captain", accessor: (slab) => captainName(slab.primary.captain_id, slab.primary.captain_profile?.full_name) },
              { header: "Amount", accessor: (slab) => <span className="font-mono-num">₹{slab.totalAmount}</span> },
              {
                header: "Status",
                accessor: (slab) => (
                  <div className="flex flex-col items-start gap-1">
                    <StatusBadge status={slab.status} />
                    {slab.bookings.some((x) => x.payment_status === "partially_paid") && <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-800">Part Paid</span>}
                    {slab.bookings.filter((x) => (x as StaffBooking).customer_edited_at).slice(0, 1).map((x) => <CustomerEditedChip key={x.id} booking={x as StaffBooking} />)}
                  </div>
                ),
              },
              { header: "What Happened", accessor: (slab) => <WhatHappened booking={slab.primary} /> },
              { header: "", accessor: (slab) => bookingActions(slab.bookings) },
            ]}
          />
          {allPages > 1 && (
            <div className="flex items-center justify-between gap-3 text-sm text-[var(--color-text-secondary)]">
              <span>
                Page {page} of {allPages} · {allQuery.data?.meta.total ?? 0} bookings
              </span>
              <div className="flex gap-2">
                <Button size="sm" variant="outline" disabled={page <= 1 || allQuery.isFetching} onClick={() => setPage((p) => Math.max(1, p - 1))}>
                  Previous
                </Button>
                <Button size="sm" variant="outline" disabled={page >= allPages || allQuery.isFetching} onClick={() => setPage((p) => p + 1)}>
                  Next
                </Button>
              </div>
            </div>
          )}
        </div>
      )}

      <AssignCaptainDialog booking={assigning} onClose={() => setAssigning(null)} />
      <MarkDoneDialog booking={doneBooking} onClose={() => setDoneBooking(null)} />
      <ResolveIssueDialog booking={resolving} onClose={() => setResolving(null)} />
      {moving && <RescheduleDialog booking={moving} open onClose={() => setMoving(null)} />}

      <BookingDetailDrawer
        booking={selectedBooking}
        onClose={() => setSelectedBooking(null)}
        captainName={selectedBooking ? captainName(selectedBooking.captain_id, selectedBooking.captain_profile?.full_name) : null}
        centerName={center?.name}
      />
    </div>
  );
}
