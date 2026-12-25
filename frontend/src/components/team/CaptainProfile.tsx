import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { BadgeCheck, CalendarCheck, ChevronRight, ClipboardList, KeyRound, MapPin, Phone, ShieldAlert, Star, UserX } from "lucide-react";
import { staffDirectoryApi } from "../../api/admin";
import { bookingApi } from "../../api/booking";
import { kycApi, leaveApi } from "../../api/staffOps";
import { reviewApi } from "../../api/engagement";
import { payrollApi } from "../../api/payroll";
import { Button, EmptyState, ErrorState, Input, Modal, PageLoader, StatusBadge } from "../ui";
import { LiveCaptainMap } from "../manager/LiveCaptainMap";
import { AttendanceTab } from "../payroll/AttendanceTab";
import { PayPanel, type PayTab } from "../payroll/PayPanel";
import { currentMonth, MonthPicker } from "../payroll/payrollUi";
import { UnblockCaptainButton } from "../shared/CaptainUnblockDialog";
import { PrivateDocumentLink } from "../shared/PrivateDocument";
import { StaffResetPasswordDialog } from "../shared/StaffResetPasswordDialog";
import { useConfirm } from "../../context/ConfirmContext";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { format, formatDateTime, formatSlot } from "../../lib/date";
import { toTitle } from "../../lib/titleCase";
import type { Booking, Review, User } from "../../types";
import { CaptainAvatar, KycChip } from "./captainBits";

export type ProfileTab = "overview" | "pay" | "attendance" | "jobs" | "documents";

const ACTIVE_JOB_STATUSES = ["assigned", "captain_on_the_way", "service_started"];
const mapsLink = (loc?: { latitude: number; longitude: number } | null) => (loc ? `https://www.google.com/maps?q=${loc.latitude},${loc.longitude}` : null);

type Props = {
  captainId: string;
  /** The captain's center, when the caller knows it. */
  centerId?: string | null;
  /** Where "open this booking" goes: the manager's panel or the admin's. */
  base: "/manager" | "/admin";
  /** False for a center whose captains the franchise partner pays. */
  showPay?: boolean;
  initialTab?: ProfileTab;
  initialPayTab?: PayTab;
  initialMonth?: string;
};

/**
 * One captain, one screen — the same from Captains, Salary and the admin panel: Overview, Pay, Attendance (with leave),
 * Jobs and Documents.
 */
export function CaptainProfileModal({ captainId, onClose, ...rest }: Omit<Props, "captainId"> & { captainId: string | null; onClose: () => void }) {
  return (
    <Modal open={!!captainId} onClose={onClose} title="Captain" maxWidth="max-w-3xl">
      {captainId && <Profile key={captainId} captainId={captainId} {...rest} />}
    </Modal>
  );
}

function Profile({ captainId, centerId: knownCenter, base, showPay = true, initialTab = "overview", initialPayTab = "summary", initialMonth }: Props) {
  const [tab, setTab] = useState<ProfileTab>(showPay || initialTab !== "pay" ? initialTab : "overview");
  const [payTab, setPayTab] = useState<PayTab>(initialPayTab);
  const [month, setMonth] = useState(initialMonth || currentMonth());
  const [resetFor, setResetFor] = useState<User | null>(null);
  const queryClient = useQueryClient();
  const confirm = useConfirm();
  const { push } = useToast();

  const pay = useQuery({ queryKey: ["payroll-captain", captainId], queryFn: () => payrollApi.captain(captainId), enabled: showPay && !knownCenter });
  const centerId = knownCenter || pay.data?.service_center_id || "";
  const roster = useQuery({
    queryKey: ["center-captains-page", centerId],
    queryFn: () => staffDirectoryApi.captainsForCenter(centerId, { page: 1, page_size: 100 }),
    enabled: !!centerId,
  });
  const captain = roster.data?.data.find((c) => c.id === captainId);

  // The manager-scoped status endpoint (the admin-only /users calls answer 403 for a manager).
  const statusMutation = useMutation({
    mutationFn: (status: "active" | "suspended") => staffDirectoryApi.setCaptainStatus(captainId, status),
    onSuccess: (_saved, status) => {
      for (const key of ["center-captains-page", "center-captains-list", "admin-captains", "payroll-captains"]) queryClient.invalidateQueries({ queryKey: [key] });
      push({ tone: "success", title: status === "suspended" ? "Captain Suspended" : "Captain Reactivated" });
    },
    onError: (err) => push({ tone: "error", title: "Couldn't Change The Status", message: getErrorMessage(err) }),
  });

  if (roster.isLoading || pay.isLoading) return <PageLoader />;
  if (!captain) return <ErrorState message="Couldn't load this captain." busy={roster.isFetching} onRetry={() => void roster.refetch()} />;

  const tabs: { key: ProfileTab; label: string; dot?: boolean }[] = [
    { key: "overview", label: "Overview" },
    ...(showPay ? [{ key: "pay" as const, label: "Pay" }] : []),
    { key: "attendance", label: "Attendance" },
    { key: "jobs", label: "Jobs" },
    { key: "documents", label: "KYC", dot: captain.kyc_status === "submitted" },
  ];

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <CaptainAvatar photoUrl={captain.photo_url} name={captain.full_name} className="h-14 w-14" />
        <div className="min-w-0 flex-1">
          <p className="truncate text-lg font-bold text-[var(--color-text-primary)]">{captain.full_name}</p>
          <div className="mt-1 flex flex-wrap items-center gap-1.5">
            {captain.employee_id && <span className="rounded-full bg-[#EEF3FA] px-2 py-0.5 font-mono-num text-[11px] font-bold text-[#0E1A33]">{captain.employee_id}</span>}
            <StatusBadge status={captain.status} />
            <KycChip status={captain.kyc_status} />
          </div>
        </div>
        {captain.phone && (
          <a href={`tel:${captain.phone}`} aria-label={`Call ${captain.full_name}`} className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full border border-[#E4E9F1] text-[#0A66F0]">
            <Phone className="h-4 w-4" />
          </a>
        )}
      </div>

      <div className="flex overflow-x-auto border-b border-gray-100" role="tablist">
        {tabs.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={tab === t.key}
            onClick={() => setTab(t.key)}
            className={`flex flex-1 shrink-0 items-center justify-center gap-1 border-b-2 px-2 py-2.5 text-[13px] font-semibold sm:flex-none sm:px-4 sm:text-sm ${
              tab === t.key ? "border-[#0A66F0] text-[#0A66F0]" : "border-transparent text-[var(--color-text-secondary)]"
            }`}
          >
            {t.label}
            {t.dot && <span className="h-2 w-2 rounded-full bg-amber-500" />}
          </button>
        ))}
      </div>

      {tab === "overview" && (
        <div className="space-y-4">
          <Overview captain={captain} centerId={centerId} />
          <div className="flex flex-wrap gap-2 border-t border-gray-100 pt-3">
            <UnblockCaptainButton captainId={captain.id} captainName={captain.full_name} />
            <Button size="sm" variant="outline" onClick={() => setResetFor(captain)}>
              <KeyRound className="h-3.5 w-3.5" /> Reset Password
            </Button>
            {captain.status !== "suspended" ? (
              <Button
                size="sm"
                variant="outline"
                isLoading={statusMutation.isPending}
                onClick={async () => {
                  if (await confirm({ title: `Suspend ${captain.full_name}?`, message: "They're signed out at once and can't log in or take jobs until you reactivate them.", tone: "danger" }))
                    statusMutation.mutate("suspended");
                }}
              >
                <UserX className="h-3.5 w-3.5" /> Suspend
              </Button>
            ) : (
              <Button size="sm" variant="outline" isLoading={statusMutation.isPending} onClick={() => statusMutation.mutate("active")}>
                Reactivate
              </Button>
            )}
          </div>
        </div>
      )}
      {tab === "pay" && showPay && <PayPanel captainId={captain.id} month={month} onMonthChange={setMonth} tab={payTab} onTab={setPayTab} />}
      {tab === "attendance" && <Attendance captain={captain} centerId={centerId} showPay={showPay} month={month} onMonthChange={setMonth} />}
      {tab === "jobs" && <Jobs captain={captain} centerId={centerId} base={base} />}
      {tab === "documents" && <Documents captain={captain} />}

      <StaffResetPasswordDialog staff={resetFor} onClose={() => setResetFor(null)} />
    </div>
  );
}

/** Numbers that matter, and where they are while on a job. */
function Overview({ captain, centerId }: { captain: User; centerId: string }) {
  const perf = useQuery({ queryKey: ["captain-perf", captain.id], queryFn: () => staffDirectoryApi.captainPerformance(captain.id) }).data;
  const rating = useQuery({ queryKey: ["captain-review-summary", captain.id], queryFn: () => reviewApi.captainSummary(captain.id) }).data;
  const active = useQuery({
    queryKey: ["center-bookings-for-captain-detail", centerId, "active"],
    queryFn: () => bookingApi.forCenter(centerId, { scope: "active", page: 1, page_size: 100 }),
    enabled: !!centerId,
  });
  const hasActiveJob = (active.data?.data || []).some((b) => b.captain_id === captain.id && ACTIVE_JOB_STATUSES.includes(b.status));
  // Today's GPS breadcrumb trail — drawn under the live pin.
  const since = `${new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" })}T00:00:00+05:30`;
  const trail = useQuery({ queryKey: ["captain-trail", captain.id], queryFn: () => staffDirectoryApi.locationTrail(captain.id, since), enabled: hasActiveJob }).data;

  const stats = [
    { label: "Jobs Done", value: perf?.total_jobs_completed ?? "—" },
    { label: "Rating", value: rating?.count && rating.avg_rating != null ? `${rating.avg_rating.toFixed(1)} (${rating.count})` : "—" },
    { label: "On-Time Starts", value: perf?.on_time_start_pct != null ? `${perf.on_time_start_pct}%` : "—" },
    { label: "Complaints", value: perf?.repeat_complaints ?? 0 },
  ];

  return (
    <div className="space-y-4">
      {!captain.phone && <p className="rounded-lg bg-amber-50 px-3 py-2 text-xs font-medium text-amber-700">No phone number — WhatsApp alerts can't reach this captain.</p>}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {stats.map((s) => (
          <div key={s.label} className="rounded-xl border border-gray-100 p-3 text-center">
            <p className="flex items-center justify-center gap-1 font-mono-num text-lg font-bold text-[var(--color-text-primary)]">
              {s.label === "Rating" && !!rating?.count && <Star className="h-3.5 w-3.5 fill-amber-400 text-amber-400" />}
              {s.value}
            </p>
            <p className="mt-0.5 text-[11px] text-[var(--color-text-secondary)]">{s.label}</p>
          </div>
        ))}
      </div>
      {(captain.phone || captain.email) && (
        <p className="break-all text-sm text-[var(--color-text-secondary)]">{[captain.phone, captain.email].filter(Boolean).join(" · ")}</p>
      )}
      {hasActiveJob ? (
        <div>
          <p className="mb-2 text-sm font-semibold text-[var(--color-text-primary)]">Live Location</p>
          <LiveCaptainMap captainId={captain.id} initialLatitude={captain.latitude} initialLongitude={captain.longitude} initialCapturedAt={captain.last_location_at} trail={trail} />
        </div>
      ) : (
        <p className="text-sm text-[var(--color-text-secondary)]">Not on a job right now.</p>
      )}
    </div>
  );
}

/** Leave waiting for an answer, the month, and the latest check-ins. */
function Attendance({ captain, centerId, showPay, month, onMonthChange }: { captain: User; centerId: string; showPay: boolean; month: string; onMonthChange: (m: string) => void }) {
  const queryClient = useQueryClient();
  const { push } = useToast();
  const leave = useQuery({ queryKey: ["center-pending-leave", centerId], queryFn: () => leaveApi.pendingForCenter(centerId, { page: 1, page_size: 50 }), enabled: !!centerId });
  const waiting = (leave.data?.data || []).filter((l) => l.captain_id === captain.id);
  const review = useMutation({
    mutationFn: ({ id, status }: { id: string; status: "approved" | "rejected" }) => leaveApi.review(id, status),
    onSuccess: (_d, v) => {
      queryClient.invalidateQueries({ queryKey: ["center-pending-leave", centerId] });
      queryClient.invalidateQueries({ queryKey: ["payroll-statement", captain.id] });
      push({ tone: "success", title: v.status === "approved" ? "Leave Approved" : "Leave Rejected", message: "The captain has been told." });
    },
    onError: (err) => push({ tone: "error", title: "Couldn't Save That", message: getErrorMessage(err) }),
  });
  const checkIns = useQuery({ queryKey: ["captain-attendance", captain.id], queryFn: () => staffDirectoryApi.attendance(captain.id, { page: 1, page_size: 20 }) });
  const detail = useQuery({ queryKey: ["payroll-captain", captain.id], queryFn: () => payrollApi.captain(captain.id), enabled: showPay });
  const statement = useQuery({ queryKey: ["payroll-statement", captain.id, month], queryFn: () => payrollApi.statement(captain.id, month), enabled: showPay });

  return (
    <div className="space-y-4">
      {waiting.map((l) => (
        <div key={l.id} className="rounded-xl border border-amber-200 bg-amber-50/50 p-3 text-sm">
          <p className="font-semibold text-[var(--color-text-primary)]">
            Leave Request: {l.start_date} → {l.end_date}
          </p>
          {l.reason && <p className="text-xs text-[var(--color-text-secondary)]">{l.reason}</p>}
          <div className="mt-2 flex gap-2">
            <Button size="sm" disabled={review.isPending} onClick={() => review.mutate({ id: l.id, status: "approved" })}>
              Approve
            </Button>
            <Button size="sm" variant="outline" disabled={review.isPending} onClick={() => review.mutate({ id: l.id, status: "rejected" })}>
              Reject
            </Button>
          </div>
        </div>
      ))}

      {showPay && detail.data && (
        <>
          <div className="flex justify-end">
            <MonthPicker value={month} onChange={onMonthChange} />
          </div>
          <AttendanceTab detail={detail.data} month={month} statement={statement} />
        </>
      )}

      <div>
        <p className="mb-2 flex items-center gap-2 text-sm font-semibold text-[var(--color-text-primary)]">
          <CalendarCheck className="h-4 w-4 text-[#5F6878]" /> Recent Check-Ins
        </p>
        {checkIns.isLoading ? (
          <PageLoader />
        ) : !checkIns.data?.data.length ? (
          <p className="text-sm text-[var(--color-text-secondary)]">No check-ins yet.</p>
        ) : (
          <ul className="divide-y divide-gray-100 rounded-xl border border-gray-100">
            {checkIns.data.data.map((a) => (
              <li key={a.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm">
                <span className="font-medium text-[var(--color-text-primary)]">{format(a.attendance_date)}</span>
                <span className="flex flex-wrap items-center gap-1.5 text-xs text-[var(--color-text-secondary)]">
                  In {a.check_in_time ? formatDateTime(a.check_in_time).split(",")[1]?.trim() : "—"}
                  {mapsLink(a.check_in_location) && (
                    <a href={mapsLink(a.check_in_location)!} target="_blank" rel="noreferrer" aria-label="Where they checked in" className="p-1 text-[var(--color-primary)]">
                      <MapPin className="h-3.5 w-3.5" />
                    </a>
                  )}
                  · Out {a.check_out_time ? formatDateTime(a.check_out_time).split(",")[1]?.trim() : "still on duty"}
                  {mapsLink(a.check_out_location) && (
                    <a href={mapsLink(a.check_out_location)!} target="_blank" rel="noreferrer" aria-label="Where they checked out" className="p-1 text-[var(--color-primary)]">
                      <MapPin className="h-3.5 w-3.5" />
                    </a>
                  )}
                  {a.worked_minutes != null && <span>· {Math.floor(a.worked_minutes / 60)}h {a.worked_minutes % 60}m</span>}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

function Jobs({ captain, centerId, base }: { captain: User; centerId: string; base: "/manager" | "/admin" }) {
  const navigate = useNavigate();
  // No "bookings of one captain" endpoint: the center's latest list, filtered here.
  const bookings = useQuery({ queryKey: ["center-bookings-for-captain-detail", centerId], queryFn: () => bookingApi.forCenter(centerId, { page: 1, page_size: 100 }), enabled: !!centerId });
  const reviews = useQuery({ queryKey: ["captain-reviews", captain.id], queryFn: () => reviewApi.captainReviews(captain.id) });
  const mine = (bookings.data?.data || [])
    .filter((b) => b.captain_id === captain.id)
    .sort((a, b) => new Date(b.scheduled_date).getTime() - new Date(a.scheduled_date).getTime());
  const byBooking = new Map((reviews.data || []).map((r) => [r.booking_id, r]));

  if (bookings.isLoading || reviews.isLoading) return <PageLoader />;
  if (!mine.length) return <EmptyState icon={ClipboardList} title="No Jobs Yet" />;
  return (
    <div className="space-y-2">
      {mine.map((b) => (
        <JobRow key={b.id} booking={b} review={byBooking.get(b.id)} onOpen={() => navigate(`${base}/bookings/${b.id}`)} />
      ))}
    </div>
  );
}

function JobRow({ booking, review, onOpen }: { booking: Booking; review: Review | undefined; onOpen: () => void }) {
  const rating = review ? review.captain_rating ?? review.rating ?? 0 : null;
  const comment = review?.captain_comment ?? review?.comment;
  return (
    <button type="button" onClick={onOpen} className="block w-full rounded-xl border border-gray-100 p-3 text-left text-sm hover:border-[var(--color-primary)]">
      <span className="flex items-start justify-between gap-3">
        <span className="min-w-0">
          <span className="block font-medium text-[var(--color-text-primary)]">
            {format(booking.scheduled_date)} · {formatSlot(booking.scheduled_slot)}
          </span>
          <span className="block truncate text-xs text-[var(--color-text-secondary)]">
            {booking.booking_number}
            {booking.customer_name ? ` · ${booking.customer_name}` : ""} · ₹{booking.total_amount}
          </span>
        </span>
        <span className="flex shrink-0 items-center gap-1.5">
          <StatusBadge status={booking.status} />
          <ChevronRight className="h-4 w-4 text-gray-400" />
        </span>
      </span>
      {rating != null && (
        <span className="mt-2 flex items-center gap-1.5 border-t border-gray-100 pt-2 text-xs text-[var(--color-text-secondary)]">
          <Star className="h-3 w-3 shrink-0 fill-amber-400 text-amber-400" /> {rating}/5{comment ? ` — ${comment}` : ""}
        </span>
      )}
    </button>
  );
}

/** KYC: the captain submits it from their own app; the manager (or admin) verifies it here. */
function Documents({ captain }: { captain: User }) {
  const queryClient = useQueryClient();
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<string | null>(null);
  const query = useQuery({ queryKey: ["captain-kyc", captain.id], queryFn: () => kycApi.forCaptain(captain.id) });
  const kyc = query.data;
  const review = useMutation({
    mutationFn: (status: "verified" | "rejected") =>
      kyc?.status === "verified" && status === "rejected" ? kycApi.requestReverification(captain.id, note.trim()) : kycApi.review(captain.id, status, note.trim() || undefined),
    onSuccess: () => {
      setNote("");
      setError("");
      for (const key of ["captain-kyc", "center-captains-page", "center-captains-list", "admin-captains"]) queryClient.invalidateQueries({ queryKey: [key] });
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  if (query.isLoading) return <PageLoader />;
  if (query.isError) return <ErrorState message="Couldn't load the documents." busy={query.isFetching} onRetry={() => void query.refetch()} />;
  if (!kyc || kyc.status === "pending")
    return <EmptyState icon={ShieldAlert} title="No Documents Yet" description="The captain submits them from their own app: Profile → KYC Verification." />;

  return (
    <div className="space-y-3 text-sm">
      {kyc.submitted_at && <p className="text-xs text-[var(--color-text-secondary)]">Submitted {formatDateTime(kyc.submitted_at)} · {toTitle(kyc.status)}</p>}
      <div className="flex flex-wrap items-start gap-4">
        {kyc.photo_url && (
          <button type="button" onClick={() => setPreview(kyc.photo_url!)} className="shrink-0 rounded-xl focus:outline-none focus:ring-2 focus:ring-[var(--color-primary)]">
            <img src={kyc.photo_url} alt={`View ${captain.full_name}`} loading="lazy" decoding="async" className="h-20 w-20 rounded-xl object-cover" />
          </button>
        )}
        <div className="min-w-0 space-y-1.5">
          <p>
            <span className="text-[var(--color-text-secondary)]">Aadhaar:</span> <span className="font-mono-num">{kyc.aadhaar_number || "—"}</span>{" "}
            {kyc.aadhaar_doc_url && <PrivateDocumentLink url={kyc.aadhaar_doc_url} label="Aadhaar" />}
          </p>
          <p>
            <span className="text-[var(--color-text-secondary)]">PAN:</span> <span className="font-mono-num">{kyc.pan_number || "—"}</span>{" "}
            {kyc.pan_doc_url && <PrivateDocumentLink url={kyc.pan_doc_url} label="PAN" />}
          </p>
          <p><span className="text-[var(--color-text-secondary)]">Local Address:</span> {kyc.local_address || "—"}</p>
          <p><span className="text-[var(--color-text-secondary)]">Permanent:</span> {kyc.same_as_local ? "Same as local" : kyc.permanent_address || "—"}</p>
        </div>
      </div>
      {kyc.review_note && <p className="text-xs text-[var(--color-text-secondary)]">Last Review Note: {kyc.review_note}</p>}
      <Input placeholder="Note (needed to reject or ask again)" value={note} onChange={(e) => setNote(e.target.value)} />
      {error && <p className="text-[var(--color-error)]">{error}</p>}
      <div className="flex gap-2">
        {kyc.status !== "verified" && (
          <Button size="sm" className="flex-1" isLoading={review.isPending} onClick={() => review.mutate("verified")}>
            <BadgeCheck className="h-3.5 w-3.5" /> Mark Verified
          </Button>
        )}
        <Button size="sm" variant="outline" className="flex-1" disabled={!note.trim()} isLoading={review.isPending} onClick={() => review.mutate("rejected")}>
          {kyc.status === "verified" ? "Request Re-Verification" : "Reject"}
        </Button>
      </div>
      <Modal open={!!preview} onClose={() => setPreview(null)} title={captain.full_name} maxWidth="max-w-xl">
        {preview && <img src={preview} alt={captain.full_name} decoding="async" className="max-h-[70vh] w-full rounded-xl object-contain" />}
      </Modal>
    </div>
  );
}
