import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle, BadgePercent, Ban, CalendarClock, Car, CheckCheck, CheckCircle2, ClipboardCheck, Coins, CreditCard, History, LockOpen, MapPin, MapPinCheck,
  Navigation, Pencil, Plus, ShieldCheck, Star, Trash2, User as UserIcon, UserCheck, HandCoins, WifiOff, HandHeart,
} from "lucide-react";
import { getErrorMessage } from "../../lib/api-client";
import { useToast } from "../../context/ToastContext";
import { useAuth } from "../../context/AuthContext";
import { TipModal } from "./TipModal";
import { AddServiceDialog, BookingHistory, CustomerEditedChip, PAYMENT_STATUS_LABELS, paymentTone } from "./BookingStaffExtras";
import { AssignCaptainDialog, MarkDoneDialog, ResolveIssueDialog, useBookingQuickActions } from "./BookingActionDialogs";
import { StaffCancelDialog } from "./StaffCancelDialog";
import { EditBookingModal } from "./EditBookingModal";
import { moneyOf, staffBookingApi, TIP_METHOD_LABELS, type ManagerPayback, type StaffBooking } from "../../api/staffBookings";
import { PAYBACK_REASON_LABELS, PAYOUT_METHOD_LABELS, type PaybackReason, type PayoutMethod } from "../../api/customerWallet";
import { PaybackDialog, paybackOption } from "./PaybackDialog";
import { DiscountDialog } from "./DiscountDialog";
import { RefundDueRow } from "./RefundDueRow";
import { MoneyCheckSection } from "../money/MoneyCheckSection";
import { RescheduleDialog } from "./RescheduleDialog";
import { AdminEditPanel } from "./AdminEditPanel";
import { CaptainMoneyDialog } from "./CaptainMoneyPanel";
import { Badge, Button, ErrorState, Modal, Select, StatusBadge } from "../ui";
import { reviewApi } from "../../api/engagement";
import { bookingApi, travelStatusApi } from "../../api/booking";
import { asUtcInstant, formatDateTime, formatSlot } from "../../lib/date";
import { isOpenIssue, issueLabel, vehicleLabel } from "../../lib/constants";
import { bookingServiceLabel, combinedStatus } from "../../lib/bookingGroups";
import { carActions, discountCars, discountableRupees, refreshBookings, visitActions } from "../../lib/bookingActions";
import { toTitle } from "../../lib/titleCase";
import { GeoReview } from "./GeoReview";
import { StuckCaptainDialog } from "./StuckCaptainDialog";
import { PriceBreakup } from "./PriceBreakup";
import type { Booking } from "../../types";

// Statuses a captain is working in — the drawer re-reads these every so often on top of the live pings.
const LIVE_STATUSES = ["assigned", "captain_on_the_way", "service_started"];
const LIVE_POLL_MS = 20_000;

/** "Sedan" (quick booking) or "Sedan · Honda City · MP09AB1234" (older
 *  saved vehicle) — staff always see the car TYPE first. */
function carLine(c: Booking): string {
  const type = toTitle(c.vehicle_type_name);
  const label = vehicleLabel(c);
  if (!type) return label;
  if (label === "Vehicle" || label.toLowerCase() === type.toLowerCase()) return type;
  return label.toLowerCase().startsWith(type.toLowerCase()) ? label : `${type} · ${label}`;
}

const day = (iso: string) => new Date(iso).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", year: "numeric" });
const byLine = (name?: string | null, at?: string | null) => [name ? `By ${name}` : "", at ? formatDateTime(asUtcInstant(at)) : ""].filter(Boolean).join(" · ");

type Dialog = "assign" | "done" | "resolve" | "cancel" | "details" | "discount" | "reschedule" | "tip" | "payback" | "captain-money" | "admin-edit" | "arrived" | "complete" | null;

/**
 * Everything about ONE VISIT, and the ONE place its actions live — the same
 * buttons, dialogs and rules for a manager and an admin, from every list that
 * opens it. Sections: Visit, Customer, Money, Captain, History. An admin's
 * extra powers sit together under "Admin Corrections".
 *
 * A visit can be several cars at one address in one slot: one job to
 * dispatch, one bill; the per-car work (service added on site, photos, arrival,
 * completion) follows the car picked at the top.
 */
export function BookingDetailDrawer({
  booking,
  onClose,
  captainName,
  centerName,
  hasComplaint = false,
}: {
  booking: Booking | null;
  onClose: () => void;
  /** Captain's name, when the list already has it (the booking's own captain card wins). */
  captainName?: string | null;
  centerName?: string | null;
  /** Opened from a complaint: a payback for it is allowed (the server checks). */
  hasComplaint?: boolean;
}) {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const isStaff = isAdmin || user?.role === "manager";
  const queryClient = useQueryClient();
  const { push: pushToast } = useToast();
  const quick = useBookingQuickActions();

  // The rest of the visit, when the row opened is one car of several.
  const groupId = booking?.booking_group_id || null;
  const visitQuery = useQuery({
    queryKey: ["booking-group", groupId],
    queryFn: () => bookingApi.getGroup(groupId as string),
    enabled: !!groupId,
    // A job in the field changes without anyone touching this screen: if the
    // live ping is missed (socket down, tab asleep) it still catches up.
    refetchInterval: (q) => (q.state.data?.some((c) => LIVE_STATUSES.includes(c.status)) ? LIVE_POLL_MS : false),
  });
  const visitBookings = visitQuery.data;
  // Without the group read a multi-car visit would show as one car.
  const visitFailed = !!groupId && visitQuery.isError && !visitBookings;
  // A single booking's list row has no history (and may be stale): re-read it.
  const freshQuery = useQuery({
    queryKey: ["staff-booking", booking?.id],
    queryFn: () => staffBookingApi.get(booking!.id),
    enabled: !!booking && !groupId && isStaff,
    refetchInterval: (q) => (q.state.data && LIVE_STATUSES.includes(q.state.data.status) ? LIVE_POLL_MS : false),
  });
  const single: StaffBooking | null = booking
    ? ({ ...booking, ...(freshQuery.data && freshQuery.data.id === booking.id ? freshQuery.data : {}) } as StaffBooking)
    : null;
  const cars: StaffBooking[] = groupId && visitBookings?.length ? visitBookings : single ? [single] : [];
  const isVisit = cars.length > 1;
  // A cancelled car is off the visit: not billed, not in the total.
  const liveCars = cars.filter((c) => c.status !== "cancelled");
  const billed = liveCars.length ? liveCars : cars;
  const visitTotal = billed.reduce((sum, c) => sum + (c.total_amount || 0), 0);
  const allCancelled = cars.length > 0 && !liveCars.length;

  // Which car's work is on show. Defaults to the one whose row was clicked.
  const [carId, setCarId] = useState<string | null>(null);
  useEffect(() => setCarId(booking?.id || null), [booking?.id]);
  const car: StaffBooking | null = cars.find((c) => c.id === carId) || single;
  // The row that opened the drawer, as it stands now.
  const lead: StaffBooking | null = cars.find((c) => c.id === booking?.id) || single;

  const [dialog, setDialog] = useState<Dialog>(null);
  // The car a dialog was opened for. Kept as it was at that moment: once a
  // visit changes (a cancel, say) the "next car" differs, and the dialog must
  // not restart on another one while it is showing its result.
  const [target, setTarget] = useState<StaffBooking | null>(null);
  const openFor = (kind: Exclude<Dialog, null>, booking: StaffBooking | undefined) => {
    setTarget(booking ?? null);
    setDialog(kind);
  };
  const [addFor, setAddFor] = useState<StaffBooking | null>(null);
  useEffect(() => {
    setDialog(null);
    setAddFor(null);
  }, [booking?.id]);
  const close = () => setDialog(null);

  const travelActive = car != null && ["assigned", "captain_on_the_way"].includes(car.status);
  const { data: travel } = useQuery({
    queryKey: ["travel-status", car?.id],
    queryFn: () => travelStatusApi.get(car!.id),
    enabled: car != null,
    refetchInterval: travelActive ? 45000 : false,
  });
  const reviewQuery = useQuery({
    queryKey: ["booking-review", car?.id],
    queryFn: () => reviewApi.forBooking(car!.id),
    enabled: !!car && car.status === "completed",
  });
  const review = reviewQuery.data;

  const priority = useMutation({
    mutationFn: (value: "high" | "medium" | "low") => bookingApi.updatePriority(lead!.id, value),
    onSuccess: () => void refreshBookings(queryClient),
    onError: (err) => pushToast({ tone: "error", title: "Couldn't Change The Priority", message: getErrorMessage(err) }),
  });

  // -- money of the visit
  const money = billed.reduce(
    (acc, c) => {
      const m = moneyOf(c);
      return { wallet: acc.wallet + m.wallet, paid: acc.paid + m.paid, due: acc.due + m.due };
    },
    { wallet: 0, paid: 0, due: 0 },
  );
  const payStatus = billed.every((c) => c.payment_status === "paid")
    ? "paid"
    : billed.some((c) => c.payment_status === "partially_paid") || (money.paid > 0 && money.due > 0)
      ? "partially_paid"
      : "pending";
  const refundCars = cars.filter((c) => c.payment_status === "refund_due" || c.payment_status === "refunded");
  const refundAmount = refundCars.reduce((sum, c) => sum + (Number(c.refunded_amount) || c.total_amount || 0), 0);
  const refundDone = refundCars.length > 0 && refundCars.every((c) => c.payment_status === "refunded");
  const refundedAt = refundCars.map((c) => c.refunded_at).filter(Boolean).sort().pop() || null;
  const discountCar = billed.find((c) => (Number(c.manager_discount) || 0) > 0) || null;
  const tipCar = billed.find((c) => (Number(c.tip_amount) || 0) > 0) || null;
  const visitTip = billed.reduce((sum, c) => sum + (Number(c.tip_amount) || 0), 0);
  const paybacks: (ManagerPayback & { carNumber?: string })[] = cars.flatMap((c) =>
    (c.manager_paybacks || []).map((p) => ({ ...p, carNumber: isVisit ? c.booking_number : undefined })),
  );
  const paidBackTotal = cars.reduce((sum, c) => sum + (Number(c.paid_back_total) || 0), 0);

  // -- what can be done now (lib/bookingActions mirrors the server's rules)
  const visit = visitActions(cars);
  const one = car ? carActions(car, isAdmin) : null;
  const discountList = discountCars(cars, isAdmin);
  const canDiscount = discountList.some((c) => discountableRupees(c) > 0 || (Number(c.manager_discount) || 0) > 0);
  const discountTarget = discountList.find((c) => c.id === car?.id) || discountList[0] || null;
  // "Whole Visit" only when every car of it may be discounted by this person.
  const discountScope = discountList.length === liveCars.length ? discountList : discountTarget ? [discountTarget] : [];
  // Pay Back only for a booking with a problem that the customer has paid for.
  const paybackChoices = cars.map((c) => paybackOption(c, hasComplaint)).filter((o) => o.signals.length > 0 && o.paid - o.paidBack > 0);

  const flagged = cars.filter(isOpenIssue);
  const noGps = cars.some((c) => c.arrival_no_gps);
  const editedCars = cars.filter((c) => c.customer_edited_at);
  // The red location warning (a step accepted from outside the boundary /
  // without GPS): stays until a manager or admin taps Ignore.
  const warnedCars = cars.filter((c) => c.location_warning && !c.location_warning.resolved);
  const warnings = warnedCars.filter((c, i, all) => all.findIndex((o) => o.location_warning?.message === c.location_warning?.message) === i);
  const ignoredWarning = !warnedCars.length ? (cars.find((c) => c.location_warning?.resolved)?.location_warning ?? null) : null;

  const carTag = (c: Booking) => `Car ${cars.indexOf(c as StaffBooking) + 1} · ${carLine(c) || c.booking_number}`;
  const perCar = isVisit && car ? ` · Car ${cars.indexOf(car) + 1}` : "";
  // A job the manager / admin did personally has no captain of its own: its washer (commission captain) is who did it.
  const doneByStaff = car?.completed_by_role === "manager";
  const doneByLabel = doneByStaff ? `Done By ${car?.done_by?.role === "admin" ? "Admin" : "Manager"}` : null;
  const captain = doneByStaff
    ? car?.washer?.full_name || "Done Personally"
    : car?.captain_profile?.full_name || captainName || (car?.captain_id ? "Assigned" : "Not Yet Assigned");

  const action = (label: string, Icon: typeof UserIcon, onClick: () => void, opts: { testId?: string; primary?: boolean; danger?: boolean; busy?: boolean } = {}) => (
    <Button
      key={label}
      size="sm"
      variant={opts.primary ? "primary" : "outline"}
      className={`min-h-11 sm:min-h-9 ${opts.danger ? "col-span-2 border-red-200 text-[var(--color-error)] hover:bg-red-50 sm:col-span-1" : ""}`}
      isLoading={opts.busy}
      onClick={onClick}
      data-testid={opts.testId}
    >
      <Icon className={`h-3.5 w-3.5 shrink-0 ${opts.danger ? "text-[var(--color-error)]" : ""}`} /> {label}
    </Button>
  );

  const actions = !isStaff || !car || !one
    ? []
    : [
        visit.unlock && action("Unlock Arrival Check", LockOpen, () => void quick.unlockArrival(visit.unlock!), { primary: true, busy: quick.unlocking, testId: "drawer-unlock-arrival" }),
        visit.assign && action("Assign Captain", UserCheck, () => openFor("assign", visit.assign), { primary: true, testId: "drawer-assign" }),
        visit.reassign && action("Reassign Captain", UserCheck, () => openFor("assign", visit.reassign), { testId: "drawer-reassign" }),
        one.markArrived && action("Mark Arrived", MapPinCheck, () => setDialog("arrived"), { testId: "drawer-mark-arrived" }),
        one.completeForCaptain && action(`Complete For Captain${perCar}`, CheckCheck, () => setDialog("complete"), { testId: "drawer-complete-for-captain" }),
        visit.markDone && action("Mark As Done", ClipboardCheck, () => openFor("done", visit.markDone), { testId: "drawer-mark-done" }),
        visit.reschedule && action("Reschedule", CalendarClock, () => openFor("reschedule", visit.reschedule), { testId: "drawer-reschedule", primary: visit.late }),
        one.addService && action(`Add Service${perCar}`, Plus, () => setAddFor(car), { testId: "drawer-add-service" }),
        canDiscount && action(discountCar ? "Change Discount" : "Give Discount", BadgePercent, () => setDialog("discount"), { testId: "drawer-discount" }),
        visit.tip && action(visitTip > 0 ? "Edit Tip" : "Add Tip", HandHeart, () => setDialog("tip"), { testId: "drawer-tip" }),
        paybackChoices.length > 0 && !!booking?.customer_id && action("Refund To Customer", HandCoins, () => setDialog("payback"), { testId: "drawer-payback" }),
        one.captainMoney && action("Captain Money", Coins, () => setDialog("captain-money"), { testId: "drawer-captain-money" }),
        visit.details && action("Notes & Contact", Pencil, () => openFor("details", visit.details), { testId: "drawer-details" }),
        visit.cancel && action(isVisit ? "Cancel Visit" : "Cancel Booking", Ban, () => openFor("cancel", visit.cancel), { danger: true, testId: "drawer-cancel" }),
      ].filter(Boolean);

  const carPicker = isVisit && car && (
    <div>
      <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-[var(--color-text-secondary)]">
        <Car className="h-3.5 w-3.5" /> Vehicle
      </p>
      <div className="flex flex-wrap gap-2">
        {cars.map((c) => (
          <button
            key={c.id}
            type="button"
            aria-pressed={c.id === car.id}
            onClick={() => setCarId(c.id)}
            className={`min-h-11 rounded-full border px-3 py-1.5 text-xs font-medium transition-colors sm:min-h-0 ${
              c.id === car.id ? "border-black bg-[var(--color-primary-light)] text-[var(--color-text-primary)]" : "border-gray-200 text-[var(--color-text-secondary)] hover:border-gray-300"
            }`}
          >
            {carTag(c)}
            <span className="ml-1.5 text-[var(--color-text-secondary)]">{toTitle(c.status.replace(/_/g, " "))}</span>
          </button>
        ))}
      </div>
    </div>
  );

  return (
    <Modal
      open={!!booking}
      onClose={onClose}
      title={booking ? (isVisit ? `${booking.booking_number} · ${cars.length} Vehicles` : booking.booking_number) : "Booking"}
      maxWidth="max-w-2xl"
    >
      {booking && car && lead && (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center gap-2">
            {/* The VISIT's status: least-advanced car wins. */}
            <StatusBadge status={isVisit ? combinedStatus(cars) : car.status} />
            {lead.priority === "high" && <Badge tone="error">High Priority</Badge>}
            {cars.some((c) => c.prepaid_only) && (
              <Badge tone="info">
                <CreditCard className="h-3 w-3" /> Prepaid
              </Badge>
            )}
            {lead.source === "whatsapp" && <Badge tone="success">Booked Via WhatsApp</Badge>}
            {lead.source === "staff" && <Badge tone="neutral">Booked By Staff</Badge>}
            {doneByLabel && <Badge tone="success">{doneByLabel}{car.done_by?.name ? ` · ${car.done_by.name}` : ""}</Badge>}
            {car.completed_by_role === "admin" && <Badge tone="success">Completed By Admin</Badge>}
            {isStaff && editedCars.map((c) => <CustomerEditedChip key={c.id} booking={c} withTime />)}
            {noGps && (
              <Badge tone="warning">
                <WifiOff className="h-3 w-3" /> Reached Without GPS
              </Badge>
            )}
          </div>

          {visitFailed && (
            <p role="alert" className="text-xs text-[var(--color-text-secondary)]">
              Couldn't load the other cars on this visit.{" "}
              <button type="button" className="font-semibold text-[var(--color-primary)] hover:underline disabled:opacity-60" disabled={visitQuery.isFetching} onClick={() => void visitQuery.refetch()}>
                Try Again
              </button>
            </p>
          )}
          {warnings.map((w) => (
            <div key={w.id} role="alert" data-testid="drawer-location-warning" className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-red-300 bg-red-50 px-3 py-2.5">
              <span className="flex min-w-0 flex-1 items-start gap-2 text-sm font-semibold text-[var(--color-error)]">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{w.location_warning!.message}</span>
              </span>
              {isStaff && (
                <Button size="sm" variant="outline" className="min-h-11 shrink-0 sm:min-h-0" isLoading={quick.ignoring} onClick={() => quick.ignoreWarning(w)} data-testid="drawer-ignore-location-warning">
                  Ignore
                </Button>
              )}
            </div>
          ))}
          {flagged.length > 0 && (
            <div className="flex flex-wrap items-start justify-between gap-3 rounded-lg bg-red-50 px-3 py-2.5">
              <div className="min-w-0 flex-1 space-y-1 text-sm">
                {flagged.map((f) => (
                  <p key={f.id} className="flex items-start gap-2">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--color-error)]" />
                    <span>
                      <span className="font-semibold text-[var(--color-error)]">{issueLabel(f.issue_flag)}</span>
                      {isVisit && <span className="font-mono-num ml-1.5 text-xs text-gray-500">{f.booking_number}</span>}
                      {f.issue_notes && <span className="block text-[var(--color-text-primary)]">{f.issue_notes}</span>}
                    </span>
                  </p>
                ))}
              </div>
              {isStaff && (
                <Button size="sm" variant="outline" className="min-h-11 shrink-0 sm:min-h-0" onClick={() => openFor("resolve", visit.issue)} data-testid="drawer-resolve">
                  <CheckCircle2 className="h-3.5 w-3.5" /> Resolve
                </Button>
              )}
            </div>
          )}

          {carPicker}

          {actions.length > 0 && (
            <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap" data-testid="drawer-actions">
              {actions}
            </div>
          )}
          {isAdmin && (
            <div className="rounded-xl border border-dashed border-gray-300 p-3" data-testid="drawer-admin">
              <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-[var(--color-text-secondary)]">
                <ShieldCheck className="h-3.5 w-3.5" /> Admin Corrections
              </p>
              <div className="grid grid-cols-2 gap-2 sm:flex">
                {action("Edit Everything", ShieldCheck, () => setDialog("admin-edit"), { testId: "drawer-admin-edit" })}
                {action(
                  "Move To Recycle Bin",
                  Trash2,
                  () => void quick.moveToRecycleBin(lead).then((done) => done && onClose()),
                  { busy: quick.deleting, testId: "drawer-delete" },
                )}
              </div>
            </div>
          )}

          <Section title="Visit" icon={CalendarClock}>
            <Row label="Date" value={day(lead.scheduled_date)} />
            <Row label="Time" value={<span className="font-mono-num">{formatSlot(lead.scheduled_slot)}</span>} />
            {lead.address_snapshot && (
              <Row
                label="Address"
                value={
                  <span>
                    {[lead.address_snapshot.line1, lead.address_snapshot.landmark, lead.address_snapshot.city, lead.address_snapshot.pincode].filter(Boolean).join(", ")}
                    {lead.address_snapshot.latitude != null && lead.address_snapshot.longitude != null && (
                      <a
                        href={`https://www.google.com/maps/dir/?api=1&destination=${lead.address_snapshot.latitude},${lead.address_snapshot.longitude}`}
                        target="_blank"
                        rel="noreferrer"
                        className="ml-2 inline-flex items-center gap-1 text-xs font-semibold text-[var(--color-primary)] underline"
                      >
                        <MapPin className="h-3 w-3" /> Open In Maps
                      </a>
                    )}
                  </span>
                }
              />
            )}
            {travel?.store_to_customer && (
              <Row
                label="From Center"
                value={
                  <span className="font-mono-num">
                    {travel.store_to_customer.km} km
                    {travel.store_to_customer.minutes != null ? ` · ~${travel.store_to_customer.minutes} min` : ""}
                  </span>
                }
              />
            )}
            <Row label="Service Center" value={centerName} />
            {lead.service_code && <Row label="Service Code" value={<span className="font-mono-num tracking-[0.2em]">{lead.service_code}</span>} />}
            <Row label="Customer Notes" value={lead.customer_notes} />
            <Row
              label="Alternate Contact"
              value={[lead.alternate_contact_name, lead.alternate_contact_phone].filter(Boolean).join(" · ")}
            />
            {isStaff && <Row label="Admin Notes" value={lead.admin_notes} />}
            {isStaff && !["completed", "cancelled"].includes(lead.status) && (
              <Row
                label="Priority"
                value={
                  <Select
                    compact
                    aria-label="Priority"
                    wrapperClassName="w-32"
                    value={lead.priority || "medium"}
                    disabled={priority.isPending}
                    onChange={(e) => priority.mutate(e.target.value as "high" | "medium" | "low")}
                  >
                    <option value="high">High</option>
                    <option value="medium">Medium</option>
                    <option value="low">Low</option>
                  </Select>
                }
              />
            )}
          </Section>

          <Section title="Customer" icon={UserIcon}>
            <Row label="Name" value={lead.customer_name} />
            {lead.customer_phone && (
              <Row label="Phone" value={<a href={`tel:${lead.customer_phone}`} className="text-[var(--color-primary)]">{lead.customer_phone}</a>} />
            )}
            {/* Every car with what it is having done — car type and service together. */}
            <div className="mt-1 space-y-2 border-t border-gray-100 pt-2">
              {cars.map((c, i) => (
                <div key={c.id} className="flex items-start justify-between gap-3 text-sm">
                  <span className="min-w-0">
                    <span className="block font-medium text-[var(--color-text-primary)]">
                      {isVisit && <span className="text-[var(--color-text-secondary)]">{i + 1}. </span>}
                      {carLine(c) || c.vehicle_registration_number}
                    </span>
                    <span className="block text-xs text-[var(--color-text-secondary)]">
                      {toTitle(bookingServiceLabel(c))}
                      {isVisit && <span className="font-mono-num ml-1.5 text-gray-400">{c.booking_number}</span>}
                      {c.status === "cancelled" && isVisit ? " · Cancelled" : ""}
                    </span>
                  </span>
                  <span className={`font-mono-num shrink-0 font-medium ${c.status === "cancelled" ? "text-gray-400 line-through" : "text-[var(--color-text-primary)]"}`}>₹{c.total_amount}</span>
                </div>
              ))}
            </div>
          </Section>

          <Section title="Money" icon={CreditCard}>
            {isStaff && !allCancelled && money.due > 0.004 && billed.some((c) => c.status === "completed") && (
              <p className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-800" data-testid="drawer-completed-unpaid">
                Completed With Payment Due — {(billed.find((c) => c.completed_unpaid?.reason)?.completed_unpaid?.reason) || "Not Recorded"}
              </p>
            )}
            {billed.every((c) => !!c.bill) && (
              <PriceBreakup
                discountBy={isStaff ? byLine(discountCar?.manager_discount_by_name, discountCar?.manager_discount_at) || undefined : undefined}
                cars={billed.map((c) => ({ id: c.id, bill: c.bill, label: carLine(c) || c.booking_number }))}
              />
            )}
            <div className="flex items-start justify-between gap-4 border-t border-[var(--color-border)] pt-2 text-sm font-bold text-[var(--color-text-primary)]">
              <span>{billed.length > 1 ? `Total · ${billed.length} Vehicles` : "Total"}</span>
              <span className="font-mono-num" data-testid="drawer-total">₹{visitTotal}</span>
            </div>
            {money.wallet > 0 && <Row label="Paid From Wallet" value={<span className="font-mono-num">₹{Math.round(money.wallet)}</span>} />}
            {!allCancelled && !refundCars.length && (
              <>
                <Row label="Amount Received" value={<span className="font-mono-num text-[var(--color-success)]">₹{Math.round(money.paid)}</span>} />
                <Row label="Amount Due" value={<span className={`font-mono-num ${money.due > 0 ? "font-bold text-amber-700" : ""}`} data-testid="drawer-due">₹{Math.round(money.due)}</span>} />
              </>
            )}
            <Row label="Method" value={toTitle(lead.payment_method)} />
            <Row
              label="Status"
              value={
                refundCars.length ? (
                  <Badge tone={refundDone ? "neutral" : "warning"}>{refundDone ? `Refunded ₹${Math.round(refundAmount)}` : `Refund Due ₹${Math.round(refundAmount)}`}</Badge>
                ) : allCancelled ? (
                  <Badge tone="neutral">Nothing Due</Badge>
                ) : (
                  <Badge tone={paymentTone(payStatus)}>{PAYMENT_STATUS_LABELS[payStatus]}</Badge>
                )
              }
            />
            {refundDone && refundedAt && <Row label="Refunded On" value={<span className="font-mono-num text-xs">{formatDateTime(asUtcInstant(refundedAt))}</span>} />}
            {isStaff && visitTip > 0 && (
              <Row
                label="Tip"
                value={
                  <span className="font-mono-num">
                    ₹{visitTip} ({TIP_METHOD_LABELS[tipCar?.tip_method === "online" ? "online" : "cash"]})
                    <span className="block text-xs font-normal text-[var(--color-text-secondary)]">{byLine(tipCar?.tip_updated_by_name, tipCar?.tip_updated_at)}</span>
                  </span>
                }
              />
            )}
            {isStaff && visitTip > 0 && (Number(tipCar?.tip_captain_share) || 0) > 0 && (
              <Row
                label="Shared With Captain"
                value={
                  <span className="font-mono-num">
                    Captain ₹{Number(tipCar?.tip_captain_share)} · Blussit ₹{visitTip - Number(tipCar?.tip_captain_share)}
                  </span>
                }
              />
            )}
            {isStaff && <RefundDueRow cars={cars} isAdmin={isAdmin} />}
            {isStaff && paybacks.length > 0 && (
              <div className="mt-1 space-y-1 border-t border-gray-100 pt-2" data-testid="drawer-paybacks">
                {paybacks.map((p, i) => (
                  <p key={p.id || i} className="text-sm text-[var(--color-text-primary)]">
                    <span className="font-semibold">
                      Refunded <span className="font-mono-num">₹{Math.round(p.amount)}</span>
                      {p.by_name ? ` By ${p.by_name}` : ""}
                    </span>
                    <span className="text-[var(--color-text-secondary)]">
                      {[
                        p.reason_label || (p.reason ? PAYBACK_REASON_LABELS[p.reason as PaybackReason] || toTitle(p.reason) : ""),
                        p.method ? PAYOUT_METHOD_LABELS[p.method as PayoutMethod] || toTitle(p.method) : "",
                        p.reference ? `Ref ${p.reference}` : "",
                        p.carNumber || "",
                      ]
                        .filter(Boolean)
                        .map((x) => ` · ${x}`)
                        .join("")}
                    </span>
                    {p.at && <span className="block text-xs text-[var(--color-text-secondary)]">{formatDateTime(asUtcInstant(p.at))}</span>}
                  </p>
                ))}
                <Row label="Refunded To Customer" value={<span className="font-mono-num">₹{Math.round(paidBackTotal)}</span>} />
              </div>
            )}
          </Section>

          {isStaff && <MoneyCheckSection cars={cars} isAdmin={isAdmin} />}

          <Section title={isVisit ? `Captain · ${carTag(car)}` : "Captain"} icon={UserCheck}>
            <Row label={doneByStaff ? "Washed By" : "Captain"} value={car.self_assigned && !doneByStaff ? `${captain} (Self)` : captain} />
            {doneByStaff && car.washer?.employee_id && <Row label="Staff Id" value={car.washer.employee_id} />}
            {car.captain_profile?.phone && !car.self_assigned && car.completed_by_role !== "manager" && (
              <Row label="Phone" value={<a href={`tel:${car.captain_profile.phone}`} className="text-[var(--color-primary)]">{car.captain_profile.phone}</a>} />
            )}
            {travel?.captain_to_customer && (
              <div className="flex items-center gap-2 rounded-xl bg-[var(--color-primary-light)] px-3 py-2.5">
                <Navigation className="h-4 w-4 shrink-0 text-[var(--color-primary)] animate-pulse" />
                <p className="text-sm text-[var(--color-text-primary)]">
                  {travel.captain_to_customer.minutes != null ? (
                    <>About <span className="font-mono-num font-bold">{travel.captain_to_customer.minutes} min</span> away · {travel.captain_to_customer.km} km</>
                  ) : (
                    <><span className="font-mono-num font-bold">{travel.captain_to_customer.km} km</span> away</>
                  )}
                </p>
              </div>
            )}
            <TimeRow label="Assigned" value={car.assigned_at} />
            <TimeRow label="Heading Out" value={car.heading_at} />
            <TimeRow label="Arrived" value={car.vehicle_verified_at} />
            <TimeRow label="Service Started" value={car.service_started_at} />
            <TimeRow label="Completed" value={car.completed_at} />
            {car.delay_minutes != null && car.delay_minutes > 0 && (
              <p className="flex items-center gap-1.5 text-xs font-medium text-[var(--color-error)]">
                <AlertTriangle className="h-3.5 w-3.5" /> {car.delay_minutes} min over the expected time
              </p>
            )}
            {isStaff && car.arrival_confirmed_by_name && (
              <p className="text-xs text-[var(--color-text-secondary)]" data-testid="drawer-acted-for-captain">
                Arrival confirmed by <span className="font-semibold">{car.arrival_confirmed_by_name}</span>
                {car.arrival_confirmed_reason ? ` — ${car.arrival_confirmed_reason}` : ""}
              </p>
            )}
            {isStaff && car.completed_on_behalf_by_name && (
              <p className="text-xs text-[var(--color-text-secondary)]">
                Completed for the captain by <span className="font-semibold">{car.completed_on_behalf_by_name}</span>
                {car.completed_on_behalf_reason ? ` — ${car.completed_on_behalf_reason}` : ""}
              </p>
            )}
            {ignoredWarning && (
              <p className="text-xs text-[var(--color-text-secondary)]" data-testid="drawer-location-warning-ignored">
                Location warning ignored{ignoredWarning.ignored_by_name ? ` by ${ignoredWarning.ignored_by_name}` : ""} — {ignoredWarning.message}
              </p>
            )}
          </Section>

          {/* Every workflow tap's captured GPS — the evidence behind a location warning. */}
          {(car.heading_location || car.arrival_location || car.before_photo || car.after_photo) && (
            <Section title="Location Checks" icon={MapPin}>
              <LocationCheckRow label="Started Heading From" point={car.heading_location} at={car.heading_at} />
              <LocationCheckRow label="Reached" point={car.arrival_location} at={car.vehicle_verified_at} flagged={car.arrival_flagged} distanceM={car.arrival_distance_m} />
              <LocationCheckRow label="Before Photo" point={car.before_photo} at={car.before_photo?.captured_at} flagged={car.before_photo_flagged} distanceM={car.before_photo_distance_m} />
              <LocationCheckRow label="After Photo" point={car.after_photo} at={car.after_photo?.captured_at} flagged={car.after_photo_flagged} distanceM={car.after_photo_distance_m} />
            </Section>
          )}
          {isStaff && car.captain_id && ["assigned", "captain_on_the_way", "service_started", "completed"].includes(car.status) && <GeoReview car={car} />}
          {(car.before_photo || car.after_photo) && (
            <div className="grid grid-cols-2 gap-3">
              {car.before_photo && (
                <div>
                  <p className="mb-1 text-xs font-medium text-[var(--color-text-secondary)]">Before{car.before_photo_flagged ? " (Location Mismatch)" : ""}</p>
                  <img src={car.before_photo.image_url} alt="Before service" loading="lazy" decoding="async" className="aspect-square w-full rounded-lg object-cover" />
                </div>
              )}
              {car.after_photo && (
                <div>
                  <p className="mb-1 text-xs font-medium text-[var(--color-text-secondary)]">After{car.after_photo_flagged ? " (Location Mismatch)" : ""}</p>
                  <img src={car.after_photo.image_url} alt="After service" loading="lazy" decoding="async" className="aspect-square w-full rounded-lg object-cover" />
                </div>
              )}
            </div>
          )}
          {car.status === "completed" && (
            <Section title="Review" icon={Star}>
              {reviewQuery.isError && review === undefined ? (
                <ErrorState message="Couldn't load the review." onRetry={() => void reviewQuery.refetch()} busy={reviewQuery.isFetching} className="p-4" />
              ) : review ? (
                <div className="space-y-2">
                  {(review.captain_rating != null || review.rating != null) && <StarRow label="Captain" rating={review.captain_rating ?? review.rating ?? 0} />}
                  <StarRow label="Service" rating={review.service_rating ?? review.rating ?? 0} />
                  {(review.captain_comment || review.service_comment || review.comment) && (
                    <p className="text-sm text-[var(--color-text-primary)]">{review.captain_comment || review.service_comment || review.comment}</p>
                  )}
                </div>
              ) : (
                <p className="text-sm text-[var(--color-text-secondary)]">No Review Yet</p>
              )}
            </Section>
          )}

          <Section title="History" icon={History}>
            <BookingHistory cars={cars} />
            <div className="border-t border-gray-100 pt-2">
              <TimeRow label="Booked" value={lead.created_at} />
              <TimeRow label="Manager Notified" value={lead.manager_notified_at} />
            </div>
          </Section>
        </div>
      )}

      <AssignCaptainDialog booking={dialog === "assign" ? target : null} onClose={close} />
      <MarkDoneDialog booking={dialog === "done" ? target : null} onClose={close} />
      <ResolveIssueDialog booking={dialog === "resolve" ? target : null} onClose={close} />
      <StaffCancelDialog booking={dialog === "cancel" ? target : null} onClose={close} />
      <EditBookingModal booking={dialog === "details" ? target : null} onClose={close} />
      <AddServiceDialog booking={addFor} onClose={() => setAddFor(null)} />
      <TipModal
        booking={dialog === "tip" ? visit.tip || null : null}
        currentTip={visitTip}
        currentMethod={tipCar?.tip_method === "online" ? "online" : "cash"}
        currentShare={Number(tipCar?.tip_captain_share) || 0}
        onClose={close}
      />
      {discountTarget && <DiscountDialog open={dialog === "discount"} onClose={close} car={discountTarget} cars={discountScope} />}
      {dialog === "reschedule" && target && <RescheduleDialog open onClose={close} booking={target} />}
      {isStaff && car && <CaptainMoneyDialog bookingId={car.id} bookingNumber={car.booking_number} open={dialog === "captain-money"} onClose={close} />}
      {isAdmin && car && <AdminEditPanel open={dialog === "admin-edit"} onClose={close} car={car} cars={cars} />}
      {isStaff && car && (dialog === "arrived" || dialog === "complete") && <StuckCaptainDialog mode={dialog} car={car} open onClose={close} />}
      {isStaff && booking?.customer_id && (
        <PaybackDialog
          open={dialog === "payback"}
          onClose={close}
          customerId={booking.customer_id}
          customerName={booking.customer_name}
          bookings={paybackChoices}
          defaultBookingId={paybackChoices.some((o) => o.id === car?.id) ? car?.id : paybackChoices[0]?.id}
        />
      )}
    </Modal>
  );
}

function TimeRow({ label, value }: { label: string; value?: string | null }) {
  return value ? <Row label={label} value={<span className="font-mono-num text-xs">{formatDateTime(value)}</span>} /> : null;
}

function Section({ title, icon: Icon, children }: { title: string; icon: typeof UserIcon; children: React.ReactNode }) {
  return (
    <section aria-label={title}>
      <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-[var(--color-text-secondary)]">
        <Icon className="h-3.5 w-3.5" /> {title}
      </p>
      <div className="space-y-1.5 rounded-xl border border-gray-100 p-3">{children}</div>
    </section>
  );
}

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  if (value == null || value === "") return null;
  return (
    <div className="flex items-start justify-between gap-4 text-sm">
      <span className="shrink-0 text-[var(--color-text-secondary)]">{label}</span>
      <span className="text-right font-medium text-[var(--color-text-primary)]">{value}</span>
    </div>
  );
}

function LocationCheckRow({
  label,
  point,
  at,
  flagged,
  distanceM,
}: {
  label: string;
  point?: { latitude: number; longitude: number } | null;
  at?: string | null;
  flagged?: boolean;
  distanceM?: number | null;
}) {
  if (!point || point.latitude == null || point.longitude == null) return null;
  return (
    <div className={`flex flex-wrap items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-sm ${flagged ? "bg-red-50" : ""}`}>
      <span className="min-w-0">
        <span className={flagged ? "font-semibold text-[var(--color-error)]" : "text-[var(--color-text-secondary)]"}>{label}</span>
        {at && <span className="ml-1.5 font-mono-num text-xs text-gray-400">{formatDateTime(at)}</span>}
        {distanceM != null && (
          <span className={`ml-1.5 text-xs ${flagged ? "font-bold text-[var(--color-error)]" : "text-gray-400"}`}>
            {distanceM >= 1000 ? `${(distanceM / 1000).toFixed(1)} km` : `${Math.round(distanceM)} m`} from the customer's address{flagged ? " — flagged" : ""}
          </span>
        )}
      </span>
      <a
        href={`https://www.google.com/maps?q=${point.latitude},${point.longitude}`}
        target="_blank"
        rel="noreferrer"
        className="flex shrink-0 items-center gap-1 rounded-lg border border-gray-200 px-2 py-1 text-xs font-semibold text-[var(--color-text-primary)] hover:border-black"
      >
        <MapPin className="h-3 w-3" /> Open In Maps
      </a>
    </div>
  );
}

function StarRow({ label, rating }: { label: string; rating: number }) {
  return (
    <div className="flex items-center gap-2 text-sm">
      <span className="w-14 shrink-0 text-[var(--color-text-secondary)]">{label}</span>
      <div className="flex items-center gap-0.5">
        {Array.from({ length: 5 }).map((_, i) => (
          <Star key={i} className={`h-3.5 w-3.5 ${i < rating ? "fill-[var(--color-secondary)] text-[var(--color-secondary)]" : "text-gray-200"}`} />
        ))}
      </div>
      <span className="font-mono-num text-xs text-[var(--color-text-secondary)]">{rating.toFixed(1)}</span>
    </div>
  );
}

