import { useEffect, useMemo, useState, type ReactNode } from "react";
import RemovedTypeTag from "../../components/shared/RemovedTypeTag";
import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import { AlertTriangle, Ban, CalendarClock, CheckCircle2, ClipboardCheck, ChevronDown, Clock, EyeOff, HandCoins, LockOpen, MapPinOff, Pencil, Phone, Sparkles, Trash2 } from "lucide-react";
import { bookingApi } from "../../api/booking";
import { adminServiceCenterApi, staffDirectoryApi } from "../../api/admin";
import { Button, Card, DataTable, ErrorState, Input, Modal, Select, StatusBadge, Switch } from "../../components/ui";
import { bookingServiceLabel, toSlabs, type BookingSlab } from "../../lib/bookingGroups";
import { vehicleLabel } from "../../lib/constants";
import { toTitle } from "../../lib/titleCase";
import { CaptainPicker } from "../../components/manager/CaptainPicker";
import { BookingFilterBar } from "../../components/shared/BookingFilterBar";
import { Filters } from "../../components/shared/Filters";
import { WashTypeSelect } from "../../components/shared/WashTypeSelect";
import { BookingDetailDrawer } from "../../components/shared/BookingDetailDrawer";
import { CustomerEditedChip } from "../../components/shared/BookingStaffExtras";
import { moneyOf, TIP_METHOD_LABELS, type StaffBooking, type TipMethod } from "../../api/staffBookings";
import { EditBookingModal } from "../../components/shared/EditBookingModal";
import { TipModal } from "../../components/shared/TipModal";
import { StaffCancelDialog } from "../../components/shared/StaffCancelDialog";
import { SlotPicker } from "../../components/shared/SlotPicker";
import { useAuth } from "../../context/AuthContext";
import { useConfirm } from "../../context/ConfirmContext";
import { useToast } from "../../context/ToastContext";
import { format, minutesUntilSlotStart, URGENT_ASSIGNMENT_MINUTES, formatSlot, todayIST } from "../../lib/date";
import { getErrorMessage } from "../../lib/api-client";
import { hasLocationWarning, isArrivalLocked, isOpenIssue, issueLabel, needsCaptain } from "../../lib/constants";
import type { SortOrder } from "../../lib/useBookingFilters";
import { useLiveChannel } from "../../lib/socket";
import type { ApiPaginated } from "../../lib/api-client";
import type { Booking } from "../../types";
import { CommissionFields, commissionError, commissionPayload, emptyCommissionDraft, useCenterPayCaptains, useCommissionEnabled, type CommissionDraft } from "../../components/payroll/CommissionFields";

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

  const [assigningBooking, setAssigningBooking] = useState<Booking | null>(null);
  const [isReassign, setIsReassign] = useState(false);
  const [captainId, setCaptainId] = useState("");
  const [error, setError] = useState("");

  const [reschedulingBooking, setReschedulingBooking] = useState<Booking | null>(null);
  const [newDate, setNewDate] = useState("");
  const [newSlot, setNewSlot] = useState("");

  const [resolvingBooking, setResolvingBooking] = useState<Booking | null>(null);
  const [resolveNote, setResolveNote] = useState("");

  const [cancellingBooking, setCancellingBooking] = useState<Booking | null>(null);

  const [editingBooking, setEditingBooking] = useState<Booking | null>(null);

  const navigate = useNavigate();
  const { push: pushToast } = useToast();
  const confirm = useConfirm();
  const [doneBooking, setDoneBooking] = useState<Booking | null>(null);
  // Who washed it and their commission (optional) — defaults to the assigned captain.
  const [doneCommission, setDoneCommission] = useState<CommissionDraft>(emptyCommissionDraft);
  const commissionOn = useCommissionEnabled(!!doneBooking);
  const doneCaptains = useCenterPayCaptains(!!doneBooking && commissionOn);
  const [doneWhatsApp, setDoneWhatsApp] = useState(true);
  // Add / edit the tip on a job the manager did (the visit's current tip alongside).
  const [tipFor, setTipFor] = useState<{ booking: Booking; tip: number; method: TipMethod } | null>(null);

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
  const [page, setPage] = useState(1);
  useEffect(() => setPage(1), [statusFilter, query, sortOrder, dateFrom, dateTo, washType, centerId]);
  const allQuery = useQuery({
    queryKey: ["center-bookings", centerId, "all", statusFilter, query, sortOrder, dateFrom, dateTo, washType, page],
    queryFn: () =>
      bookingApi.forCenter(centerId, {
        status: statusFilter || undefined,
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
  // never appears in the captains-only list above — without this check it
  // rendered as a bare "—", indistinguishable from "nobody assigned".
  const captainName = (id?: string | null) => {
    if (!id) return "—";
    if (id === user?.id) return `${user?.full_name || "You"} (you)`;
    return captains?.data.find((c) => c.id === id)?.full_name || "—";
  };
  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["center-bookings"] });
    queryClient.invalidateQueries({ queryKey: ["manager-dashboard"] });
  };
  // Every modal shares one `error` line — a fresh modal starts without the
  // last one's failure.
  useEffect(() => {
    setError("");
  }, [reschedulingBooking, resolvingBooking]);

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

  // The captain picker's "jobs that day" count needs every live job on the
  // booking's day, not just the ones on screen.
  const assignDay = assigningBooking?.scheduled_date?.slice(0, 10) || "";
  const { data: dayBookings } = useQuery({
    queryKey: ["center-bookings", centerId, "day", assignDay],
    queryFn: () => bookingApi.forCenter(centerId, { scope: "active", date_from: assignDay, date_to: assignDay, page_size: PAGE_SIZE }),
    enabled: !!centerId && !!assignDay,
  });

  const assignMutation = useMutation({
    mutationFn: () =>
      isReassign ? bookingApi.reassignCaptain(assigningBooking!.id, captainId) : bookingApi.assignCaptain(assigningBooking!.id, captainId),
    onSuccess: () => {
      invalidate();
      pushToast({
        tone: "success",
        title: isReassign ? "Captain Changed" : "Captain Assigned",
        message: `${assigningBooking?.booking_number || "The booking"} · ${captainName(captainId)}`,
      });
      setAssigningBooking(null);
      setCaptainId("");
      setError("");
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  // "I'll deliver this myself" — no captain wallet/KYC involved at all
  // (see BookingService.self_assign); once claimed, closing it out is the
  // same "Mark done" every other booking uses.
  const selfAssignMutation = useMutation({
    mutationFn: () => bookingApi.selfAssign(assigningBooking!.id),
    onSuccess: () => {
      invalidate();
      setAssigningBooking(null);
      setCaptainId("");
      setError("");
      pushToast({ tone: "success", title: "Assigned To You" });
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const rescheduleMutation = useMutation({
    mutationFn: () => bookingApi.reschedule(reschedulingBooking!.id, newDate, newSlot),
    onSuccess: () => {
      invalidate();
      pushToast({
        tone: "success",
        title: "Booking Rescheduled",
        message: `${reschedulingBooking?.booking_number || "The booking"} · ${format(newDate)} · ${formatSlot(newSlot)} — the customer is told.`,
      });
      setReschedulingBooking(null);
      setNewDate("");
      setNewSlot("");
      setError("");
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => bookingApi.softDelete(id),
    onSuccess: () => {
      invalidate();
      pushToast({ tone: "success", title: "Moved To Recycle Bin" });
    },
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  const priorityMutation = useMutation({
    mutationFn: ({ id, priority }: { id: string; priority: "high" | "medium" | "low" }) => bookingApi.updatePriority(id, priority),
    onSuccess: invalidate,
    onError: (err) => pushToast({ tone: "error", title: "Couldn't Change The Priority", message: getErrorMessage(err) }),
  });

  const prioritySelector = (b: Booking) => (
    <select
      aria-label={`Priority of ${b.booking_number}`}
      value={b.priority || "medium"}
      disabled={priorityMutation.isPending}
      onClick={(e) => e.stopPropagation()}
      onChange={(e) => priorityMutation.mutate({ id: b.id, priority: e.target.value as "high" | "medium" | "low" })}
      className={`h-7 rounded-full border px-2 text-[11px] font-semibold outline-none disabled:opacity-50 ${
        b.priority === "high" ? "border-red-200 bg-red-50 text-[var(--color-error)]" : b.priority === "low" ? "border-[#E4E9F1] bg-white text-gray-500" : "border-amber-200 bg-amber-50 text-amber-800"
      }`}
    >
      {PRIORITY_OPTIONS.map((p) => (
        <option key={p} value={p}>
          {toTitle(p)} Priority
        </option>
      ))}
    </select>
  );

  // Too many wrong arrival codes: the manager called the customer and the
  // captain, and lets the captain try again.
  const unlockMutation = useMutation({
    mutationFn: (id: string) => bookingApi.unlockArrivalCode(id),
    onSuccess: () => {
      invalidate();
      pushToast({ tone: "success", title: "Arrival Check Unlocked", message: "The captain can enter the code again." });
    },
    onError: (err) => pushToast({ tone: "error", title: "Couldn't Unlock", message: getErrorMessage(err) }),
  });

  // The red location warning: the manager has looked into it — back to normal.
  const ignoreMutation = useMutation({
    mutationFn: (id: string) => bookingApi.ignoreLocationWarning(id),
    onSuccess: () => {
      invalidate();
      pushToast({ tone: "success", title: "Location Warning Ignored", message: "It is back to normal for this booking." });
    },
    onError: (err) => pushToast({ tone: "error", title: "Couldn't Ignore", message: getErrorMessage(err) }),
  });

  const resolveMutation = useMutation({
    // The server requires a reason (3–300 characters) — the old "optional"
    // field sent nothing and every blank resolve failed with a 422.
    mutationFn: () => bookingApi.resolveIssue(resolvingBooking!.id, resolveNote.trim()),
    onSuccess: () => {
      invalidate();
      setResolvingBooking(null);
      setResolveNote("");
      setError("");
      pushToast({ tone: "success", title: "Issue Resolved" });
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const markDoneMutation = useMutation({
    // Closes the whole visit (the backend does that); the caller only needs
    // to know it worked.
    mutationFn: () => bookingApi.markDone(doneBooking!.id, doneWhatsApp, commissionOn ? commissionPayload(doneCommission, doneCaptains.data) : {}),
    onSuccess: (res) => {
      // The queue AND the dashboard tiles / KPIs (their keys share the
      // "center-bookings-" / "manager-kpi" prefixes) move with a done job.
      queryClient.invalidateQueries({
        predicate: (q) => typeof q.queryKey[0] === "string" && /^(center-bookings|manager-kpi|manager-dashboard|center-captains)/.test(q.queryKey[0]),
      });
      pushToast({
        tone: "success",
        title: "Marked As Done",
        message: `${res.booking_numbers.join(" + ")}${doneWhatsApp ? " · customer notified on WhatsApp" : ""}`,
      });
      setDoneBooking(null);
      setError("");
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  // A collapsed visit row shows one set of actions for cars that should
  // all be in the same state — but the whole reason for this fix is that,
  // pre-convergence, they might not be. Whichever car actually still
  // needs (re)assignment is the one the click acts on; the backend then
  // converges every other car on the visit onto that same captain
  // regardless of which one triggered it.
  const actionTarget = (slab: BookingSlab): Booking =>
    slab.bookings.find(needsCaptain) || slab.bookings.find(canReassign) || slab.primary;

  const openAssign = (booking: Booking, reassign: boolean) => {
    setAssigningBooking(booking);
    setIsReassign(reassign);
    setCaptainId(reassign ? booking.captain_id || "" : "");
    setError("");
  };

  // Mirrors the backend: a captain can be swapped while pending or assigned, but not
  // once they're already on the way — the heading/before-photo trail is locked in by then.
  const canReassign = (b: Booking) => b.status === "assigned";
  const canCancel = (b: Booking) => !["completed", "cancelled"].includes(b.status);
  // Mirrors the backend: only a job the captain hasn't started can be closed
  // by the manager — once a captain is on the way or working, they finish it.
  // A job can only be marked done on its day or later — the API refuses earlier,
  // so don't offer the button for a visit that is still days away.
  const canMarkDone = (b: Booking) => ["pending", "rescheduled", "assigned"].includes(b.status) && b.scheduled_date.slice(0, 10) <= todayIST();
  const openMarkDone = (b: Booking) => {
    setDoneBooking(b);
    setDoneWhatsApp(true);
    setDoneCommission({ ...emptyCommissionDraft(), captainId: b.captain_id || "" });
    setError("");
  };
  // Every modal shares one `error` line — a failed mark-done must not
  // resurface inside the next modal that opens.
  const closeDone = () => {
    setDoneBooking(null);
    setError("");
  };
  // The whole visit closes together, so the popup speaks for every car on it.
  const { data: doneGroup } = useQuery({
    queryKey: ["center-bookings", centerId, "group", doneBooking?.booking_group_id],
    queryFn: () => bookingApi.getGroup(doneBooking!.booking_group_id!),
    enabled: !!doneBooking?.booking_group_id,
  });
  const doneVisit = doneBooking
    ? doneBooking.booking_group_id
      ? (doneGroup || [doneBooking]).filter((x) => x.status !== "cancelled")
      : [doneBooking]
    : [];
  const doneBase = doneVisit.reduce((sum, x) => sum + Math.max(0, (x.subtotal || 0) - (x.discount_amount || 0)), 0);
  const doneDue = doneVisit.filter((x) => x.status !== "completed").reduce((sum, x) => sum + moneyOf(x as StaffBooking).due, 0);
  const doneUnpaid = doneDue > 0 || doneVisit.some((x) => x.status !== "completed" && x.payment_status !== "paid");

  // Sits inside a row that now opens the booking detail drawer on click
  // (DataTable's onRowClick) — stopPropagation here so clicking any of
  // these action buttons doesn't ALSO trigger that row-open behavior.
  const [moreFor, setMoreFor] = useState<string | null>(null);
  const bookingActions = (
    b: Booking,
    visitTip = Number(b.tip_amount) || 0,
    tipMethod: TipMethod = (b as StaffBooking).tip_method === "online" ? "online" : "cash",
  ) => (
    <div className="flex flex-wrap items-center gap-2" onClick={(e) => e.stopPropagation()}>
      {b.status === "completed" && b.completed_by_role === "manager" && (user?.role === "manager" || user?.role === "admin") && (
        <Button size="sm" variant="outline" onClick={() => setTipFor({ booking: b, tip: visitTip, method: tipMethod })}>
          <HandCoins className="h-3.5 w-3.5" /> {visitTip > 0 ? `Tip ₹${visitTip} (${TIP_METHOD_LABELS[tipMethod]})` : "Add Tip"}
        </Button>
      )}
      {isArrivalLocked(b) && (
        <Button
          size="sm"
          isLoading={unlockMutation.isPending && unlockMutation.variables === b.id}
          disabled={unlockMutation.isPending}
          onClick={async () => {
            if (
              await confirm({
                title: "Unlock The Arrival Check?",
                message: "Only after you've spoken to the customer and the captain — the captain gets fresh tries at the 4-digit code.",
                confirmLabel: "Unlock",
              })
            )
              unlockMutation.mutate(b.id);
          }}
        >
          <LockOpen className="h-3.5 w-3.5" /> Unlock Arrival Check
        </Button>
      )}
      {hasLocationWarning(b) && (
        <Button
          size="sm"
          variant="outline"
          isLoading={ignoreMutation.isPending && ignoreMutation.variables === b.id}
          disabled={ignoreMutation.isPending}
          onClick={() => ignoreMutation.mutate(b.id)}
          data-testid="queue-ignore-location-warning"
        >
          <EyeOff className="h-3.5 w-3.5" /> Ignore
        </Button>
      )}
      {needsCaptain(b) && (
        <Button size="sm" onClick={() => openAssign(b, false)}>
          Assign Captain
        </Button>
      )}
      {canReassign(b) && (
        <Button size="sm" variant="outline" onClick={() => openAssign(b, true)}>
          Reassign
        </Button>
      )}
      {canMarkDone(b) && (
        <Button size="sm" variant="outline" onClick={() => openMarkDone(b)}>
          <ClipboardCheck className="h-3.5 w-3.5" /> Mark Done
        </Button>
      )}
      {isOpenIssue(b) && (
        <Button size="sm" variant="ghost" onClick={() => setResolvingBooking(b)}>
          <CheckCircle2 className="h-3.5 w-3.5" /> Resolve
        </Button>
      )}
      {(canCancel(b) || user?.role === "admin") && (
        <button
          type="button"
          aria-expanded={moreFor === b.id}
          onClick={() => setMoreFor((open) => (open === b.id ? null : b.id))}
          className="flex h-8 items-center gap-1 rounded-lg px-2 text-[13px] font-semibold text-[#0A66F0] sm:hidden"
        >
          {moreFor === b.id ? "Less" : "More"}
          <ChevronDown className={`h-3.5 w-3.5 ${moreFor === b.id ? "rotate-180" : ""}`} />
        </button>
      )}
      <div className={moreFor === b.id ? "flex w-full flex-wrap gap-2 sm:contents" : "hidden sm:contents"}>
      {/* Any booking that hasn't started can be moved (the same rules as
          the customer's own move; the money doesn't change). */}
      {["awaiting_payment", "pending", "assigned", "rescheduled"].includes(b.status) && (
        <Button size="sm" variant="outline" onClick={() => setReschedulingBooking(b)}>
          <CalendarClock className="h-3.5 w-3.5" /> Reschedule
        </Button>
      )}
      {canCancel(b) && (
        <Button size="sm" variant="outline" onClick={() => setEditingBooking(b)}>
          <Pencil className="h-3.5 w-3.5" /> Edit
        </Button>
      )}
      {canCancel(b) && (
        <Button size="sm" variant="ghost" onClick={() => setCancellingBooking(b)}>
          <Ban className="h-3.5 w-3.5" /> Cancel
        </Button>
      )}
      {user?.role === "admin" && (
        <Button
          size="sm"
          aria-label="Move To Recycle Bin"
          title="Move To Recycle Bin"
          variant="ghost"
          isLoading={deleteMutation.isPending}
          onClick={async () => {
            if (
              await confirm({
                title: `Delete ${b.booking_number}?`,
                message: "Moves it to the recycle bin — reversible for 30 days, or permanently removable from there.",
                tone: "danger",
              })
            )
              deleteMutation.mutate(b.id);
          }}
        >
          <Trash2 className="h-3.5 w-3.5 text-[var(--color-error)]" />
        </Button>
      )}
      </div>
    </div>
  );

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

      <div className="grid grid-cols-3 gap-1 rounded-xl bg-[#EEF3FA] p-1 sm:inline-grid sm:auto-cols-max sm:grid-flow-col" role="tablist">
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
            className={`flex min-h-10 items-center justify-center gap-1.5 rounded-lg px-2 text-[13px] font-semibold leading-tight sm:px-4 sm:text-sm ${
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
                        {minutesLeft < -60
                          ? "Already past its scheduled time — assign urgently or reschedule"
                          : minutesLeft <= 0
                            ? "Starting now — assign immediately"
                            : `Starts in ${Math.round(minutesLeft)} min — assign now`}
                      </div>
                    )}
                    <div className="mt-3">{bookingActions(b)}</div>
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
                      <BookingCardHead b={b} ids={b.booking_number} label={bookingLabel(b)} after={`Captain: ${captainName(b.captain_id)}`} />
                      <StatusBadge status={b.status} />
                    </div>
                    <div className="mt-2">
                      <LocationWarningLine booking={b} />
                    </div>
                    <div className="mt-3">{bookingActions(b)}</div>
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
                      <BookingCardHead b={b} ids={b.booking_number} label={bookingLabel(b)} after={`Captain: ${captainName(b.captain_id)}`} />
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
                    <div className="mt-3">{bookingActions(b)}</div>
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
                    <BookingCardHead b={b} ids={b.booking_number} label={bookingLabel(b)} after={`Captain: ${captainName(b.captain_id)}`} />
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
                  <div className="mt-3">{bookingActions(b)}</div>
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
            ]}
            extraActive={[statusFilter, washType].filter(Boolean).length}
            onExtraClear={() => {
              setStatusFilter("");
              setWashType("");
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
              { header: "Captain", accessor: (slab) => captainName(slab.primary.captain_id) },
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
              {
                header: "",
                accessor: (slab) =>
                  bookingActions(
                    actionTarget(slab),
                    slab.bookings.reduce((sum, x) => sum + (Number(x.tip_amount) || 0), 0),
                    (slab.bookings.find((x) => (Number(x.tip_amount) || 0) > 0) as StaffBooking | undefined)?.tip_method === "online" ? "online" : "cash",
                  ),
              },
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

      <Modal open={!!assigningBooking} onClose={() => setAssigningBooking(null)} title={isReassign ? "Reassign Captain" : "Assign Captain"}>
        <div className="space-y-4">
          {assigningBooking && assigningBooking.captain_id !== user?.id && (
            <Button
              variant="outline"
              className="w-full"
              isLoading={selfAssignMutation.isPending}
              disabled={assignMutation.isPending}
              onClick={() => selfAssignMutation.mutate()}
            >
              Deliver This Myself
            </Button>
          )}
          {assigningBooking && (
            <CaptainPicker
              bookingId={assigningBooking.id}
              captains={captains?.data || []}
              captainsError={captainsQuery.isError && !captains ? { onRetry: () => void captainsQuery.refetch(), busy: captainsQuery.isFetching } : null}
              centerBookings={dayBookings?.data || []}
              scheduledDate={assigningBooking.scheduled_date}
              selectedId={captainId}
              onSelect={setCaptainId}
            />
          )}
          {error && <p className="text-sm text-[var(--color-error)]">{error}</p>}
          <Button
            className="w-full"
            disabled={!captainId || (isReassign && captainId === assigningBooking?.captain_id) || selfAssignMutation.isPending}
            isLoading={assignMutation.isPending}
            onClick={() => assignMutation.mutate()}
          >
            {isReassign ? "Confirm Reassignment" : "Confirm Assignment"}
          </Button>
        </div>
      </Modal>

      <Modal open={!!reschedulingBooking} onClose={() => setReschedulingBooking(null)} title="Reschedule Booking">
        <p className="mb-3 text-sm text-[var(--color-text-secondary)]">
          This clears the current captain and issue flag, and moves the booking to a new time — you'll need to assign a captain
          again afterward.
        </p>
        <div className="space-y-4">
          <SlotPicker serviceCenterId={reschedulingBooking?.service_center_id} date={newDate} onDateChange={setNewDate} value={newSlot} onChange={setNewSlot} />
          {error && <p className="text-sm text-[var(--color-error)]">{error}</p>}
          <Button className="w-full" disabled={!newDate || !newSlot} isLoading={rescheduleMutation.isPending} onClick={() => rescheduleMutation.mutate()}>
            Confirm Reschedule
          </Button>
        </div>
      </Modal>

      <Modal open={!!resolvingBooking} onClose={() => setResolvingBooking(null)} title="Resolve Issue">
        <p className="mb-3 text-sm text-[var(--color-text-secondary)]">
          Clears the flag without reassigning or rescheduling — e.g. you called the captain and confirmed things are on track.
        </p>
        <Input
          label="What Did You Do?"
          value={resolveNote}
          maxLength={300}
          onChange={(e) => setResolveNote(e.target.value)}
          placeholder="Called captain, on the way now"
          hint="A short note (at least 3 characters) — it stays on the booking's history."
        />
        {error && <p className="mt-2 text-sm text-[var(--color-error)]">{error}</p>}
        <Button className="mt-4 w-full" disabled={resolveNote.trim().length < 3} isLoading={resolveMutation.isPending} onClick={() => resolveMutation.mutate()}>
          Mark Resolved
        </Button>
      </Modal>

      <Modal open={!!doneBooking} onClose={closeDone} title={doneBooking?.booking_group_id ? "Mark Visit As Done" : "Mark As Done"}>
        {doneBooking && (
          <div className="space-y-4">
            <p className="text-sm text-[var(--color-text-secondary)]">
              You did <span className="font-mono-num font-semibold text-[#0E1A33]">{doneVisit.map((x) => x.booking_number).join(" + ")}</span> yourself, so it closes right away — no photos needed.
              {doneBooking.booking_group_id && " Every vehicle on this visit is closed together."}
              {doneBooking.captain_id ? " The assigned captain is released — keep them below if they should earn commission, or choose no captain." : " Choose a captain below if one washed it and should earn commission."}
            </p>
            {doneUnpaid && (
              <p className="rounded-xl bg-[#F7F9FC] p-3 text-xs text-gray-600">
                {doneDue > 0 ? <span className="font-mono-num font-semibold text-[#0E1A33]">₹{Math.round(doneDue)} due </span> : "What's due "}
                is recorded as <span className="font-semibold text-[#0E1A33]">cash you collected</span> — collect it before you close the job.
              </p>
            )}
            <CommissionFields
              value={doneCommission}
              onChange={setDoneCommission}
              baseRupees={doneBase}
              vehicles={doneVisit.length}
            />
            <Switch
              checked={doneWhatsApp}
              onChange={setDoneWhatsApp}
              label="Tell The Customer On WhatsApp"
              description={`They get one message${doneBooking.customer_phone ? ` on +91 ${doneBooking.customer_phone.replace(/^\+?91/, "")}` : ""} saying the service is done. Nothing else is sent.`}
            />
            {error && <p className="text-sm text-[var(--color-error)]">{error}</p>}
            <div className="flex gap-2">
              <Button variant="outline" className="flex-1" onClick={closeDone}>
                Back
              </Button>
              <Button
                className="flex-1"
                isLoading={markDoneMutation.isPending}
                disabled={commissionOn && !!commissionError(doneCommission, doneCaptains.data, doneBase)}
                onClick={() => {
                  const problem = commissionOn ? commissionError(doneCommission, doneCaptains.data, doneBase) : "";
                  if (problem) return setError(problem);
                  markDoneMutation.mutate();
                }}
              >
                <ClipboardCheck className="h-4 w-4" /> Mark As Done
              </Button>
            </div>
          </div>
        )}
      </Modal>

      <TipModal booking={tipFor?.booking ?? null} currentTip={tipFor?.tip ?? 0} currentMethod={tipFor?.method} onClose={() => setTipFor(null)} />

      <StaffCancelDialog booking={cancellingBooking} onClose={() => setCancellingBooking(null)} />

      <BookingDetailDrawer
        booking={selectedBooking}
        onClose={() => setSelectedBooking(null)}
        onCancel={(b) => {
          setSelectedBooking(null);
          setCancellingBooking(b);
        }}
        captainName={selectedBooking ? captainName(selectedBooking.captain_id) : null}
        centerName={center?.name}
      />

      <EditBookingModal booking={editingBooking} onClose={() => setEditingBooking(null)} onSaved={invalidate} />
    </div>
  );
}
