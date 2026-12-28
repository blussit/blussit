/**
 * The booking dialogs the queue cards and the booking drawer share — one
 * dialog, one endpoint and one set of rules per job (assign a captain, mark
 * done, resolve a flag, unlock, ignore a warning, move to the recycle bin).
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ClipboardCheck } from "lucide-react";
import { bookingApi } from "../../api/booking";
import { staffDirectoryApi } from "../../api/admin";
import { commissionBaseOf, moneyOf, type StaffBooking } from "../../api/staffBookings";
import { useAuth } from "../../context/AuthContext";
import { useConfirm } from "../../context/ConfirmContext";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { refreshBookings } from "../../lib/bookingActions";
import { bookingServiceLabel } from "../../lib/bookingGroups";
import { format, formatSlot } from "../../lib/date";
import { carAndService } from "../../lib/titleCase";
import { CaptainPicker } from "../manager/CaptainPicker";
import { payrollApi } from "../../api/payroll";
import { CommissionFields, commissionError, commissionPayload, emptyCommissionDraft, useCenterPayCaptains, useCommissionEnabled, type CommissionDraft } from "../payroll/CommissionFields";
import { Button, Input, Modal, Switch } from "../ui";
import { DiscountField, discountValue } from "./DiscountField";
import { PaymentOutcomeField, emptyPaymentChoice, paymentChoicePayload, paymentChoiceProblem, type PaymentChoice } from "./PaymentOutcomeField";
import type { Booking } from "../../types";

/** "BK0012 · Sedan · Star Wash · 14 Dec · 9:00 AM – 12:00 PM" */
function JobLine({ booking }: { booking: Booking }) {
  return (
    <p className="rounded-xl bg-[#F7F9FC] px-3 py-2 text-sm text-[#0E1A33]">
      <span className="font-mono-num font-semibold">{booking.booking_number}</span>
      {" · "}
      {carAndService(booking.vehicle_type_name || booking.vehicle_label, bookingServiceLabel(booking))}
      <span className="block text-xs text-[#5F6878]">
        {format(booking.scheduled_date)} · {formatSlot(booking.scheduled_slot)}
      </span>
    </p>
  );
}

export function AssignCaptainDialog({ booking, onClose }: { booking: Booking | null; onClose: () => void }) {
  return (
    <Modal open={!!booking} onClose={onClose} title={booking?.status === "assigned" ? "Reassign Captain" : "Assign Captain"}>
      {booking && <AssignForm key={booking.id} booking={booking} onClose={onClose} />}
    </Modal>
  );
}

function AssignForm({ booking, onClose }: { booking: Booking; onClose: () => void }) {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const { push } = useToast();
  const centerId = booking.service_center_id;
  const reassign = booking.status === "assigned";
  const [captainId, setCaptainId] = useState(reassign && booking.captain_id !== user?.id ? booking.captain_id || "" : "");
  const [error, setError] = useState("");

  const captainsQuery = useQuery({
    queryKey: ["center-captains-list", centerId],
    queryFn: () => staffDirectoryApi.captainsForCenter(centerId, { page: 1, page_size: 100 }),
  });
  // The picker's "jobs that day" count needs every live job on that day.
  const day = booking.scheduled_date.slice(0, 10);
  const { data: dayBookings } = useQuery({
    queryKey: ["center-bookings", centerId, "day", day],
    queryFn: () => bookingApi.forCenter(centerId, { scope: "active", date_from: day, date_to: day, page_size: 100 }),
  });

  const done = (title: string, message?: string) => {
    void refreshBookings(queryClient);
    push({ tone: "success", title, message });
    onClose();
  };
  const assign = useMutation({
    mutationFn: () => (reassign ? bookingApi.reassignCaptain(booking.id, captainId) : bookingApi.assignCaptain(booking.id, captainId)),
    onSuccess: () => {
      const name = captainsQuery.data?.data.find((c) => c.id === captainId)?.full_name;
      done(reassign ? "Captain Changed" : "Captain Assigned", [booking.booking_number, name].filter(Boolean).join(" · "));
    },
    onError: (err) => setError(getErrorMessage(err)),
  });
  // "I'll deliver this myself" — no captain wallet or KYC involved.
  const selfAssign = useMutation({
    mutationFn: () => bookingApi.selfAssign(booking.id),
    onSuccess: () => done("Assigned To You", booking.booking_number),
    onError: (err) => setError(getErrorMessage(err)),
  });

  return (
    <div className="space-y-4">
      <JobLine booking={booking} />
      {booking.captain_id !== user?.id && (
        <Button variant="outline" className="min-h-11 w-full" isLoading={selfAssign.isPending} disabled={assign.isPending} onClick={() => selfAssign.mutate()}>
          Deliver This Myself
        </Button>
      )}
      <CaptainPicker
        bookingId={booking.id}
        captains={captainsQuery.data?.data || []}
        captainsError={captainsQuery.isError && !captainsQuery.data ? { onRetry: () => void captainsQuery.refetch(), busy: captainsQuery.isFetching } : null}
        centerBookings={dayBookings?.data || []}
        scheduledDate={booking.scheduled_date}
        selectedId={captainId}
        onSelect={setCaptainId}
      />
      {error && (
        <p role="alert" className="text-sm text-[var(--color-error)]">
          {error}
        </p>
      )}
      <Button
        className="min-h-11 w-full"
        disabled={!captainId || (reassign && captainId === booking.captain_id) || selfAssign.isPending}
        isLoading={assign.isPending}
        onClick={() => assign.mutate()}
      >
        {reassign ? "Confirm Reassignment" : "Confirm Assignment"}
      </Button>
    </div>
  );
}

export function MarkDoneDialog({ booking, onClose }: { booking: Booking | null; onClose: () => void }) {
  return (
    <Modal open={!!booking} onClose={onClose} title={booking?.booking_group_id ? "Mark Visit As Done" : "Mark As Done"}>
      {booking && <MarkDoneForm key={booking.id} booking={booking} onClose={onClose} />}
    </Modal>
  );
}

function MarkDoneForm({ booking, onClose }: { booking: Booking; onClose: () => void }) {
  const queryClient = useQueryClient();
  const { push } = useToast();
  const centerId = booking.service_center_id;
  const commissionOn = useCommissionEnabled(true, centerId);
  const captains = useCenterPayCaptains(commissionOn, centerId);
  // Who washed it and their commission (optional) — defaults to the assigned captain.
  const [commission, setCommission] = useState<CommissionDraft>(() => ({ ...emptyCommissionDraft(), captainId: booking.self_assigned ? "" : booking.captain_id || "" }));
  const [whatsApp, setWhatsApp] = useState(true);
  const [error, setError] = useState("");
  // "Discount (If Any)": whole rupees off the visit before it closes — entered here, at the moment it is true.
  const [discountText, setDiscountText] = useState("");
  const [discountReason, setDiscountReason] = useState("");
  const [discountError, setDiscountError] = useState("");
  // "How Was It Paid?": asked before the job closes — never closed silently, never recorded as cash nobody took.
  const [pay, setPay] = useState<PaymentChoice>(emptyPaymentChoice);
  // The whole visit closes together, so the popup speaks for every car on it.
  const { data: group } = useQuery({
    queryKey: ["booking-group", booking.booking_group_id],
    queryFn: () => bookingApi.getGroup(booking.booking_group_id!),
    enabled: !!booking.booking_group_id,
  });
  const visit = booking.booking_group_id ? (group || [booking]).filter((x) => x.status !== "cancelled") : [booking];
  // The commission base is the visit's CURRENT value — services added on site, extras and discounts already in it
  // (the server works it out the same way when the visit closes).
  const closing = visit.filter((x) => x.status !== "completed");
  const base = (closing.length ? closing : visit).reduce((sum, x) => sum + commissionBaseOf(x as StaffBooking), 0);
  // The admin's usual pay for a plan wash of this one service (Admin → Settings & Pricing → Captain Pay Rates), shown as a hint.
  const { data: payRates } = useQuery({ queryKey: ["captain-pay-rates"], queryFn: payrollApi.captainPayRates, staleTime: 60_000, enabled: visit.some((x) => !!x.subscription_id) });
  const planWashDefault = (() => {
    const only = visit.length === 1 && booking.service_ids?.length === 1 ? booking.service_ids[0] : null;
    const row = only ? payRates?.services?.[only] : null;
    if (!row) return null;
    const city = (booking.service_city || "").replace(/\./g, " ").split(/\s+/).filter(Boolean).join(" ").toLowerCase();
    return row.by_city?.[city] ?? row.default_rupees ?? null;
  })();
  const dueBefore = visit.filter((x) => x.status !== "completed").reduce((sum, x) => sum + moneyOf(x as StaffBooking).due, 0);
  const discount = discountValue(discountText);
  const due = Math.max(0, dueBefore - discount);

  const done = useMutation({
    mutationFn: () =>
      bookingApi.markDone(
        booking.id,
        whatsApp,
        commissionOn ? commissionPayload(commission, captains.data) : {},
        discount > 0 ? { discount_amount: discount, discount_reason: discountReason.trim() || undefined } : {},
        paymentChoicePayload(pay, due),
      ),
    onSuccess: (res) => {
      void refreshBookings(queryClient);
      push({ tone: "success", title: "Marked As Done", message: `${res.booking_numbers.join(" + ")}${whatsApp ? " · customer told on WhatsApp" : ""}` });
      onClose();
    },
    onError: (err) => {
      const message = getErrorMessage(err);
      if (/discount/i.test(message)) setDiscountError(message);
      else setError(message);
    },
  });
  const problem = (commissionOn ? commissionError(commission, captains.data, Math.max(0, base - discount)) : "") || paymentChoiceProblem(pay, due);

  return (
    <div className="space-y-4">
      <p className="text-sm text-[var(--color-text-secondary)]">
        For a job you did yourself: <span className="font-mono-num font-semibold text-[#0E1A33]">{visit.map((x) => x.booking_number).join(" + ")}</span> closes now, no photos needed.
        {booking.booking_group_id ? " Every vehicle on this visit closes together." : ""}
        {booking.captain_id && !booking.self_assigned ? " The assigned captain is released." : ""}
      </p>
      <DiscountField amount={discountText} onAmount={setDiscountText} reason={discountReason} onReason={setDiscountReason} billRupees={dueBefore} error={discountError} disabled={done.isPending} testId="markdone-discount" />
      <PaymentOutcomeField due={due} value={pay} onChange={setPay} disabled={done.isPending} testId="markdone-payment" />
      <CommissionFields
        value={commission} onChange={setCommission} baseRupees={Math.max(0, base - discount)} vehicles={visit.length} centerId={centerId}
        planWash={visit.some((x) => !!x.subscription_id)} planWashDefaultRupees={planWashDefault}
      />
      <Switch
        checked={whatsApp}
        onChange={setWhatsApp}
        label="Tell The Customer On WhatsApp"
        description={`One message${booking.customer_phone ? ` to +91 ${booking.customer_phone.replace(/^\+?91(?=\d{10}$)/, "")}` : ""} saying the service is done.`}
      />
      {error && (
        <p role="alert" className="text-sm text-[var(--color-error)]">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button variant="outline" className="min-h-11 flex-1" onClick={onClose}>
          Back
        </Button>
        <Button
          className="min-h-11 flex-1"
          isLoading={done.isPending}
          disabled={!!problem}
          onClick={() => {
            setError("");
            setDiscountError("");
            done.mutate();
          }}
        >
          <ClipboardCheck className="h-4 w-4" /> Mark As Done
        </Button>
      </div>
    </div>
  );
}

export function ResolveIssueDialog({ booking, onClose }: { booking: Booking | null; onClose: () => void }) {
  return (
    <Modal open={!!booking} onClose={onClose} title="Resolve Issue">
      {booking && <ResolveForm key={booking.id} booking={booking} onClose={onClose} />}
    </Modal>
  );
}

function ResolveForm({ booking, onClose }: { booking: Booking; onClose: () => void }) {
  const queryClient = useQueryClient();
  const { push } = useToast();
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const resolve = useMutation({
    mutationFn: () => bookingApi.resolveIssue(booking.id, note.trim()),
    onSuccess: () => {
      void refreshBookings(queryClient);
      push({ tone: "success", title: "Issue Resolved" });
      onClose();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });
  return (
    <div className="space-y-4">
      <p className="text-sm text-[var(--color-text-secondary)]">Clears the flag only. To change the time or the captain, use Reschedule or Reassign.</p>
      <Input
        label="What Did You Do?"
        value={note}
        maxLength={300}
        onChange={(e) => setNote(e.target.value)}
        placeholder="Called the captain, on the way now"
        hint="At least 3 characters — kept in the history."
      />
      {error && (
        <p role="alert" className="text-sm text-[var(--color-error)]">
          {error}
        </p>
      )}
      <Button className="min-h-11 w-full" disabled={note.trim().length < 3} isLoading={resolve.isPending} onClick={() => resolve.mutate()}>
        Mark Resolved
      </Button>
    </div>
  );
}

/** One-tap actions with the same wording and confirmation everywhere. */
export function useBookingQuickActions() {
  const queryClient = useQueryClient();
  const confirm = useConfirm();
  const { push } = useToast();
  const fail = (title: string) => (err: unknown) => push({ tone: "error", title, message: getErrorMessage(err) });

  const unlock = useMutation({
    mutationFn: (id: string) => bookingApi.unlockArrivalCode(id),
    onSuccess: () => {
      void refreshBookings(queryClient);
      push({ tone: "success", title: "Arrival Check Unlocked", message: "The captain can enter the code again." });
    },
    onError: fail("Couldn't Unlock"),
  });
  const ignore = useMutation({
    mutationFn: (id: string) => bookingApi.ignoreLocationWarning(id),
    onSuccess: () => {
      void refreshBookings(queryClient);
      push({ tone: "success", title: "Location Warning Ignored" });
    },
    onError: fail("Couldn't Ignore"),
  });
  const bin = useMutation({
    mutationFn: (id: string) => bookingApi.softDelete(id),
    onSuccess: (res) => {
      void refreshBookings(queryClient);
      push({ tone: "success", title: res.deleted_count > 1 ? `${res.deleted_count} Bookings Moved To Recycle Bin` : "Moved To Recycle Bin" });
    },
    onError: fail("Couldn't Delete"),
  });

  return {
    unlocking: unlock.isPending,
    ignoring: ignore.isPending,
    deleting: bin.isPending,
    unlockArrival: async (b: Booking) => {
      const ok = await confirm({
        title: "Unlock The Arrival Check?",
        message: "Only after you've spoken to the customer and the captain — the captain gets fresh tries at the 4-digit code.",
        confirmLabel: "Unlock",
        tone: "default",
      });
      if (ok) unlock.mutate(b.id);
    },
    ignoreWarning: (b: Booking) => ignore.mutate(b.id),
    /** Admin only. Resolves true once the booking is in the recycle bin. */
    moveToRecycleBin: async (b: Booking) => {
      const ok = await confirm({
        title: `Delete ${b.booking_number}?`,
        message: `${b.booking_group_id ? "Every vehicle on this visit is deleted together. " : ""}It moves to the recycle bin — restorable for 30 days.`,
        confirmLabel: "Move To Recycle Bin",
        tone: "danger",
      });
      if (!ok) return false;
      try {
        await bin.mutateAsync(b.id);
        return true;
      } catch {
        return false; // already shown by onError
      }
    },
  };
}
