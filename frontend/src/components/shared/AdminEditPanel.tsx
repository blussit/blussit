import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, ShieldCheck, Trash2 } from "lucide-react";
import { adjustmentApi, moneyOf, newIdempotencyKey, type AdminEditResult, type StaffBooking } from "../../api/staffBookings";
import { catalogApi, vehicleTypeApi } from "../../api/catalog";
import { staffDirectoryApi } from "../../api/admin";
import { getErrorCode, getErrorMessage } from "../../lib/api-client";
import { useToast } from "../../context/ToastContext";
import { useConfirm } from "../../context/ConfirmContext";
import { formatSlot } from "../../lib/date";
import { Button, Input, Modal, Select } from "../ui";
import { DateTimeField } from "../ui/DateTimeField";
import { SlotPicker } from "./SlotPicker";
import { toTitle } from "../../lib/titleCase";
import { addonAllowed } from "../../lib/serviceMix";
import { refreshBookings } from "../../lib/bookingActions";
import { PaymentOutcomeField, emptyPaymentChoice, paymentChoicePayload, paymentChoiceProblem, type PaymentChoice } from "./PaymentOutcomeField";

const SECTIONS = ["Customer & Location", "Services & Prices", "Captain", "Money", "Status"] as const;
type Section = (typeof SECTIONS)[number];
// Cancelling has its own button (with the charge and plan-wash choices).
const STATUSES = ["awaiting_payment", "pending", "assigned", "rescheduled", "captain_on_the_way", "service_started", "completed"] as const;
// What each status does when an admin sets it (the server records skipped steps as "forced").
const STATUS_NOTE: Record<string, string> = {
  awaiting_payment: "Waits For The Customer's Payment.",
  pending: "No Captain — Ready To Be Assigned.",
  assigned: "A Captain Is On The Job, Not Started.",
  rescheduled: "Needs A New Time And A Captain.",
  captain_on_the_way: "The Captain Is Heading Out. Needs A Captain.",
  service_started: "The Wash Is In Progress. Needs A Captain.",
  completed: "Completes The Job And Settles The Captain.",
};
const rupees = (n: unknown) => `₹${(Number(n) || 0).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;

interface Adj {
  /** "record" = more money was received; "take_back" = a recorded payment was wrong / given back. The amount is always positive here. */
  kind: "record" | "take_back";
  delta: string;
  method: "cash" | "online";
  payment_key: string;
  note: string;
  affects_captain_cash: boolean;
}

interface Draft {
  customer_id: string;
  line1: string;
  landmark: string;
  city: string;
  state: string;
  pincode: string;
  latitude: string;
  longitude: string;
  recompute_center: boolean;
  recompute_travel: boolean;
  customer_notes: string;
  admin_notes: string;
  vehicle_type: string;
  service_ids: string[];
  remove_coupon: boolean;
  remove_added: number[];
  date: string;
  slot: string;
  captain_id: string;
  clear_captain: boolean;
  commission: string;
  completed_at: string;
  tip: string;
  tip_method: "cash" | "online";
  adjustments: Adj[];
  status: string;
  reason: string;
}

/** Who is on the job now: its captain — or, for a job the manager / admin did personally, its washer. */
const currentCaptainId = (car: StaffBooking) => (car.completed_by_role === "manager" ? car.washer?.id || car.commission_captain_id || "" : car.captain_id || "");

function initial(car: StaffBooking): Draft {
  const a = car.address_snapshot;
  return {
    customer_id: "",
    line1: a?.line1 || "",
    landmark: a?.landmark || "",
    city: a?.city || "",
    state: a?.state || "",
    pincode: a?.pincode || "",
    latitude: a?.latitude != null ? String(a.latitude) : "",
    longitude: a?.longitude != null ? String(a.longitude) : "",
    recompute_center: false,
    recompute_travel: false,
    customer_notes: car.customer_notes || "",
    admin_notes: car.admin_notes || "",
    vehicle_type: car.vehicle_type || "",
    service_ids: [...(car.service_ids || [])],
    remove_coupon: false,
    remove_added: [],
    date: "",
    slot: "",
    captain_id: currentCaptainId(car),
    clear_captain: false,
    commission: "",
    completed_at: "",
    tip: String(Number(car.tip_amount) || 0),
    tip_method: car.tip_method === "online" ? "online" : "cash",
    adjustments: [],
    status: car.status,
    reason: "",
  };
}

/** Only what the admin actually changed, in the shape PATCH /admin/bookings/{id} takes. */
function buildPayload(d: Draft, car: StaffBooking): Record<string, unknown> {
  const p: Record<string, unknown> = {};
  const a = car.address_snapshot;
  if (d.customer_id.trim()) p.customer_id = d.customer_id.trim();
  if (d.customer_notes !== (car.customer_notes || "")) p.customer_notes = d.customer_notes;
  if (d.admin_notes !== (car.admin_notes || "")) p.admin_notes = d.admin_notes;
  const addressChanged =
    d.line1 !== (a?.line1 || "") || d.landmark !== (a?.landmark || "") || d.city !== (a?.city || "") || d.state !== (a?.state || "") ||
    d.pincode !== (a?.pincode || "") || d.latitude !== (a?.latitude != null ? String(a.latitude) : "") || d.longitude !== (a?.longitude != null ? String(a.longitude) : "");
  if (addressChanged && d.line1.trim() && d.latitude !== "" && d.longitude !== "") {
    p.address = {
      line1: d.line1.trim(), landmark: d.landmark.trim() || undefined, city: d.city.trim() || undefined, state: d.state.trim() || undefined,
      pincode: d.pincode.trim() || undefined, latitude: Number(d.latitude), longitude: Number(d.longitude),
    };
  }
  if (d.recompute_center && car.status !== "completed") p.recompute_center = true;
  if (d.recompute_travel) p.recompute_travel = true;
  const sameServices = d.service_ids.length === (car.service_ids || []).length && d.service_ids.every((s) => (car.service_ids || []).includes(s));
  if (!sameServices && d.service_ids.length) {
    p.service_ids = d.service_ids;
    const q: Record<string, number> = {};
    for (const id of d.service_ids) if ((car.service_quantities || {})[id]) q[id] = Number((car.service_quantities || {})[id]);
    if (Object.keys(q).length) p.service_quantities = q;
  }
  if (d.vehicle_type && d.vehicle_type !== car.vehicle_type) p.vehicle_type = d.vehicle_type;
  if (d.remove_coupon) p.remove_coupon = true;
  if (d.remove_added.length) p.remove_added_services = d.remove_added;
  if (d.date && d.slot) {
    p.scheduled_date = d.date;
    p.scheduled_slot = d.slot;
  }
  if (d.clear_captain) p.clear_captain = true;
  else if (d.captain_id && d.captain_id !== currentCaptainId(car)) p.captain_id = d.captain_id;
  if (car.completed_by_role === "manager" && d.commission.trim() !== "" && Number(d.commission) >= 0) p.commission_amount_paise = Math.round(Number(d.commission) * 100);
  if (d.completed_at) p.completed_at = new Date(d.completed_at).toISOString();
  if (d.tip !== "" && (Number(d.tip) !== (Number(car.tip_amount) || 0) || (Number(d.tip) > 0 && d.tip_method !== (car.tip_method === "online" ? "online" : "cash")))) {
    p.tip_amount = Math.round(Number(d.tip));
    p.tip_method = d.tip_method;
  }
  const adjustments = d.adjustments
    .filter((x) => x.delta.trim() !== "" && Number(x.delta) !== 0)
    .map((x) => ({
      delta: x.kind === "take_back" ? -Math.abs(Number(x.delta)) : Math.abs(Number(x.delta)), method: x.method, payment_key: x.payment_key || undefined, note: x.note.trim() || undefined,
      affects_captain_cash: x.affects_captain_cash || undefined,
    }));
  if (adjustments.length) p.payment_adjustments = adjustments;
  // An admin may set any status; the server records skipped steps as "forced" in the history.
  if (d.status !== car.status) {
    p.status = d.status;
    p.force_status = true;
  }
  return p;
}

function Pills<T extends string>({ value, onChange, options, label }: { value: T; onChange: (v: T) => void; options: readonly T[]; label: (v: T) => string }) {
  return (
    <div className="flex flex-wrap gap-2" role="tablist">
      {options.map((o) => (
        <button
          key={o}
          type="button"
          role="tab"
          aria-selected={value === o}
          onClick={() => onChange(o)}
          className={`min-h-11 rounded-full border px-3 py-1.5 text-xs font-medium transition-colors sm:min-h-0 ${value === o ? "border-black bg-[var(--color-primary-light)] text-black" : "border-gray-200 text-gray-600 hover:border-gray-400"}`}
        >
          {label(o)}
        </button>
      ))}
    </div>
  );
}

function Check({ checked, onChange, children }: { checked: boolean; onChange: (v: boolean) => void; children: React.ReactNode }) {
  return (
    <label className="flex min-h-11 cursor-pointer items-center gap-2 text-sm text-[var(--color-text-primary)] sm:min-h-0">
      <input type="checkbox" className="h-4 w-4 accent-black" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      {children}
    </label>
  );
}

/**
 * Admin only: edit anything on a booking, in any state. Five groups (customer
 * & location, services & prices, schedule & captain, money, status), a live
 * "money impact" preview that is the real edit run and aborted, and a saved
 * history ("Edited By Admin"). Payments are never rewritten here — a
 * correction is added beside them.
 */
export function AdminEditPanel({ car, cars, open, onClose }: { car: StaffBooking; cars: StaffBooking[]; open: boolean; onClose: () => void }) {
  const queryClient = useQueryClient();
  const { push: pushToast } = useToast();
  const confirm = useConfirm();
  const [section, setSection] = useState<Section>("Customer & Location");
  const [draft, setDraft] = useState<Draft>(() => initial(car));
  const [preview, setPreview] = useState<AdminEditResult | null>(null);
  const [previewError, setPreviewError] = useState("");
  const [previewing, setPreviewing] = useState(false);
  const [error, setError] = useState("");
  const [key, setKey] = useState(newIdempotencyKey());
  // "How Was It Paid?" — asked when this edit completes the booking.
  const [pay, setPay] = useState<PaymentChoice>(emptyPaymentChoice);
  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setDraft((d) => ({ ...d, [k]: v }));

  useEffect(() => {
    if (open) {
      setDraft(initial(car));
      setSection("Customer & Location");
      setPreview(null);
      setPreviewError("");
      setError("");
      setKey(newIdempotencyKey());
      setPay(emptyPaymentChoice());
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, car.id]);

  const typeId = draft.vehicle_type || car.vehicle_type || "";
  const { data: types = [] } = useQuery({ queryKey: ["admin-edit-vehicle-types"], queryFn: () => vehicleTypeApi.list(true), enabled: open });
  const { data: services } = useQuery({
    queryKey: ["admin-edit-services", typeId, car.service_city],
    // The booking's own city: the prices the server will reprice it at.
    queryFn: () => catalogApi.services({ vehicle_type: typeId || undefined, active_only: true, page_size: 100, city: car.service_city || "" }),
    enabled: open && !!typeId,
  });
  const mainIds = draft.service_ids.filter((id) => (services?.data || []).some((x) => x.id === id && !x.is_addon));
  const { data: captains } = useQuery({
    queryKey: ["admin-edit-captains", car.service_center_id],
    queryFn: () => staffDirectoryApi.captainsForCenter(car.service_center_id, { page: 1, page_size: 100 }),
    enabled: open && !!car.service_center_id,
  });

  // Completing a booking from here asks how it was paid (never completes it silently with money still due).
  const completing = draft.status === "completed" && car.status !== "completed";
  const dueNow = completing ? moneyOf(car).due : 0;
  const payload = useMemo(() => ({ ...buildPayload(draft, car), ...(completing ? paymentChoicePayload(pay, dueNow) : {}) }), [draft, car, pay, completing, dueNow]);
  const payProblem = completing ? paymentChoiceProblem(pay, dueNow) : "";
  const changed = Object.keys(payload).length > 0;
  const payloadKey = JSON.stringify(payload);

  // Live money impact: the real edit, aborted (dry_run).
  useEffect(() => {
    if (!open || !changed) {
      setPreview(null);
      setPreviewError("");
      return;
    }
    let live = true;
    setPreviewing(true);
    const timer = window.setTimeout(() => {
      adjustmentApi
        .adminEdit(car.id, { ...payload, reason: draft.reason.trim().length >= 5 ? draft.reason.trim() : "Preview", dry_run: true, expected_version: car.version })
        .then((r) => live && (setPreview(r), setPreviewError("")))
        .catch((e) => live && (setPreview(null), setPreviewError(getErrorMessage(e))))
        .finally(() => live && setPreviewing(false));
    }, 700);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, payloadKey]);

  const save = useMutation({
    mutationFn: () => adjustmentApi.adminEdit(car.id, { ...payload, reason: draft.reason.trim(), expected_version: car.version, idempotency_key: key }),
    onSuccess: (r) => {
      void refreshBookings(queryClient);
      pushToast({ tone: "success", title: "Booking Updated", message: r.message });
      onClose();
    },
    onError: (e) => setError(getErrorCode(e) === "STALE_BOOKING" ? "This booking changed while you were editing — close this and open it again." : getErrorMessage(e)),
  });

  const submit = async () => {
    if (draft.reason.trim().length < 5) {
      setError("Say why you are changing this booking (at least 5 characters).");
      return;
    }
    const m = preview?.money;
    const ok = await confirm({
      title: `Save Changes To ${car.booking_number}?`,
      message:
        (preview?.changes || []).map((c) => `${c.label}: ${c.from ?? "—"} → ${c.to ?? "—"}`).join("; ") +
        (m ? `. Total ${rupees(m.before.total)} → ${rupees(m.after.total)}.` : "") +
        (m && m.customer_owes > 0 ? ` The customer owes ${rupees(m.customer_owes)} more.` : "") +
        (m && m.wallet_credit > 0 ? ` ${rupees(m.wallet_credit)} of the wallet balance spent on it goes back to their wallet.` : "") +
        (m && (m.refund_due ?? 0) > 0 ? ` ${rupees(m.refund_due ?? 0)} of the discount was already paid online — a refund due, NOT wallet money.` : "") +
        " This is recorded under your name.",
      confirmLabel: "Yes, Save",
      tone: "default",
    });
    if (ok) {
      setError("");
      save.mutate();
    }
  };

  const completed = car.status === "completed" || draft.status === "completed";
  const cancelled = car.status === "cancelled";
  // Time and captain of a booking that hasn't started are moved with the
  // Reschedule / Assign buttons; here only when those can't (a finished,
  // cancelled or on-the-job booking).
  const closed = car.status === "completed" || cancelled;
  const onJob = ["captain_on_the_way", "service_started"].includes(car.status);
  const washerJob = car.completed_by_role === "manager"; // done personally by the manager / admin: no captain of its own, a washer
  const nowName = washerJob ? car.washer?.full_name || null : car.captain_profile?.full_name || null;
  const sections = SECTIONS.filter((s) => s !== "Captain" || !cancelled);
  // A finished job has its own Add / Edit Tip button.
  const tipHere = car.status !== "completed";
  const m = preview?.money;
  const paymentRows = ((car as unknown as { payments?: { key: string; amount: number; method: string; at?: string }[] }).payments || []).filter((p) => p?.key);
  const paymentLabel = (key: string) => {
    const row = paymentRows.find((p) => p.key === key);
    return row ? `${toTitle(row.method)} ${rupees(row.amount)}${row.at ? ` · ${new Date(row.at).toLocaleDateString("en-IN", { day: "numeric", month: "short" })}` : ""}` : key;
  };
  const adjProblem = draft.adjustments.some((a) => a.delta.trim() !== "" && Number(a.delta) !== 0 && a.kind === "take_back" && a.note.trim().length < 3)
    ? "Say Why You Are Taking Back The Payment."
    : "";

  return (
    <Modal open={open} onClose={onClose} title={`Edit Everything · ${car.booking_number}`} maxWidth="max-w-3xl">
      <div className="space-y-4" data-testid="admin-edit-panel">
        <p className="flex items-start gap-2 text-xs text-[var(--color-text-secondary)]">
          <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" />
          <span>
            Corrections only an admin can make; saved with your name and reason. For everyday changes use the buttons on the booking.
            {cars.length > 1 ? " Date, time, address and captain apply to the whole visit; services and money to this vehicle only." : ""}
          </span>
        </p>
        <Pills value={section} onChange={setSection} options={sections} label={(s) => s} />

        {section === "Customer & Location" && (
          <div className="space-y-3">
            <Input
              label="Move To Another Customer (Customer ID)"
              value={draft.customer_id}
              onChange={(e) => set("customer_id", e.target.value.replace(/[^0-9a-fA-F]/g, "").slice(0, 24))}
              placeholder="24-character customer id"
              hint="Existing customers only. A booking that used the customer's wallet or plan stays with them."
            />
            <div className="grid gap-3 sm:grid-cols-2">
              <Input label="Address Line" value={draft.line1} maxLength={200} onChange={(e) => set("line1", e.target.value)} />
              <Input label="Landmark" value={draft.landmark} maxLength={120} onChange={(e) => set("landmark", e.target.value)} />
              <Input label="City" value={draft.city} maxLength={80} onChange={(e) => set("city", e.target.value)} />
              <Input label="State" value={draft.state} maxLength={80} onChange={(e) => set("state", e.target.value)} />
              <Input label="Pincode" inputMode="numeric" value={draft.pincode} onChange={(e) => set("pincode", e.target.value.replace(/\D/g, "").slice(0, 6))} />
              <span />
              <Input label="Map Pin Latitude" inputMode="decimal" value={draft.latitude} onChange={(e) => set("latitude", e.target.value.replace(/[^\d.-]/g, "").slice(0, 12))} hint="−90 to 90" />
              <Input label="Map Pin Longitude" inputMode="decimal" value={draft.longitude} onChange={(e) => set("longitude", e.target.value.replace(/[^\d.-]/g, "").slice(0, 12))} hint="−180 to 180" />
            </div>
            {car.status === "completed" ? (
              // A finished job stays with the center that did it (its money,
              // commission and franchise share all point there).
              <p className="text-xs text-[var(--color-text-secondary)]">A completed booking stays with the service center that did the job.</p>
            ) : (
              <Check checked={draft.recompute_center} onChange={(v) => set("recompute_center", v)}>
                Re-Check Which Service Center Serves This Pin
              </Check>
            )}
            <Check checked={draft.recompute_travel} onChange={(v) => set("recompute_travel", v)}>
              Recalculate The Distance Charge
            </Check>
            {closed && <Input label="Customer Notes" value={draft.customer_notes} maxLength={500} onChange={(e) => set("customer_notes", e.target.value)} />}
            <Input label="Admin Notes (Staff Only)" value={draft.admin_notes} maxLength={500} onChange={(e) => set("admin_notes", e.target.value)} />
          </div>
        )}

        {section === "Services & Prices" && (
          <div className="space-y-3">
            {cancelled && <p className="text-sm text-[var(--color-text-secondary)]">A cancelled booking&apos;s money was settled to the wallet — prices can&apos;t be changed.</p>}
            <div>
              <p className="mb-1.5 text-sm font-medium">Car Type</p>
              <div className="flex flex-wrap gap-2">
                {types.map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    disabled={cancelled}
                    onClick={() => set("vehicle_type", t.id)}
                    className={`min-h-11 rounded-full border px-3 py-1.5 text-xs font-medium sm:min-h-0 ${typeId === t.id ? "border-black bg-[var(--color-primary-light)] text-black" : "border-gray-200 text-gray-600 hover:border-gray-400"}`}
                  >
                    {toTitle(t.name)}
                  </button>
                ))}
              </div>
            </div>
            <div>
              <p className="mb-1.5 text-sm font-medium">Services</p>
              <div className="max-h-56 space-y-1 overflow-y-auto rounded-xl border border-gray-100 p-2">
                {(services?.data || [])
                  // A limited add-on shows only with its washes; one already on the car stays so it can be taken off.
                  .filter((s) => !s.is_addon || draft.service_ids.includes(s.id) || addonAllowed(s, mainIds, typeId))
                  .map((s) => (
                  <Check
                    key={s.id}
                    checked={draft.service_ids.includes(s.id)}
                    onChange={(v) => set("service_ids", v ? [...draft.service_ids, s.id] : draft.service_ids.filter((x) => x !== s.id))}
                  >
                    <span className="flex-1">{toTitle(s.name)}</span>
                    <span className="font-mono-num text-xs text-[var(--color-text-secondary)]">{rupees(s.vehicle_type_prices?.[typeId] ?? s.price)}</span>
                  </Check>
                ))}
                {!services && <p className="p-2 text-xs text-[var(--color-text-secondary)]">Loading…</p>}
              </div>
            </div>
            {car.coupon_code && (
              <Check checked={draft.remove_coupon} onChange={(v) => set("remove_coupon", v)}>
                Remove Coupon {car.coupon_code}
              </Check>
            )}
            {(car.added_services || []).length > 0 && (
              <div>
                <p className="mb-1.5 text-sm font-medium">Added On Site</p>
                {(car.added_services || []).map((a, i) => (
                  <Check key={i} checked={draft.remove_added.includes(i)} onChange={(v) => set("remove_added", v ? [...draft.remove_added, i] : draft.remove_added.filter((x) => x !== i))}>
                    Remove {a.name} ×{a.qty} ({rupees(a.amount)})
                  </Check>
                ))}
              </div>
            )}
          </div>
        )}

        {section === "Captain" && (
          <div className="space-y-3">
            <div className="rounded-xl bg-gray-50 px-3 py-2.5 text-sm">
              <p className="text-xs text-[var(--color-text-secondary)]">{washerJob ? "Washed By" : "Captain Now"}</p>
              <p className="font-semibold">
                {nowName || (washerJob ? "Done Personally" : "Not Assigned")}
                {washerJob && car.washer?.employee_id ? <span className="ml-2 font-normal text-[var(--color-text-secondary)]">{car.washer.employee_id}</span> : null}
              </p>
              <p className="text-xs text-[var(--color-text-secondary)]">
                {washerJob ? `Done By ${car.done_by?.role === "admin" ? "Admin" : "Manager"}${car.done_by?.name ? ` · ${car.done_by.name}` : ""}` : toTitle(car.status.replace(/_/g, " "))}
              </p>
            </div>
            <Select
              label={washerJob ? "Who Washed It" : "New Captain"}
              value={draft.clear_captain ? "" : draft.captain_id}
              onChange={(ev) => {
                set("clear_captain", ev.target.value === "");
                set("captain_id", ev.target.value);
              }}
            >
              {(washerJob || !(onJob || car.status === "completed")) && <option value="">{washerJob ? "Done Personally (No Captain)" : "No Captain"}</option>}
              {(captains?.data || []).filter((c) => c.status === "active" || c.id === currentCaptainId(car)).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.full_name}
                </option>
              ))}
            </Select>
            {washerJob && (
              <Input
                label="Captain's Commission (₹)"
                inputMode="decimal"
                value={draft.commission}
                onChange={(e) => set("commission", e.target.value.replace(/[^\d.]/g, "").slice(0, 8))}
                hint="Leave empty to keep the same amount. Only for a captain paid by commission."
              />
            )}
            <p className="text-xs text-[var(--color-text-secondary)]">
              {washerJob
                ? "The Old Captain's Commission Is Reversed And The New One Is Credited. If It Was Already Paid, It Comes Back As A Deduction On His Next Pay."
                : car.status === "completed"
                  ? "The Earning Moves To The New Captain. If It Was Already Paid, The Old Captain's Paid Amount Comes Back As A Deduction On His Next Pay. Cash He Took Stays With Him."
                  : onJob
                    ? "The Job Continues With The New Captain — Photos And Times Stay."
                    : "The Job Moves To The New Captain."}
            </p>
            {closed && !cancelled && (
              <>
                <p className="text-sm text-[var(--color-text-secondary)]">
                  Time: <span className="font-semibold">{new Date(car.scheduled_date).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })} · {formatSlot(car.scheduled_slot)}</span>
                </p>
                <SlotPicker serviceCenterId={car.service_center_id} date={draft.date} onDateChange={(v) => set("date", v)} value={draft.slot} onChange={(v) => set("slot", v)} />
              </>
            )}
            {completed && (
              <div>
                <DateTimeField label="Completed At" value={draft.completed_at} onChange={(v) => set("completed_at", v)} />
                <p className="mt-1 text-xs text-[var(--color-text-secondary)]">Leave empty to keep the time it was completed.</p>
              </div>
            )}
          </div>
        )}

        {section === "Money" && (
          <div className="space-y-3">
            {cancelled && <p className="text-sm text-[var(--color-text-secondary)]">A cancelled booking&apos;s money was settled to the wallet — use the customer&apos;s wallet adjustment for corrections.</p>}
            {tipHere && (
              <div className="grid gap-3 sm:grid-cols-2">
                <Input label="Tip Amount (₹)" inputMode="numeric" value={draft.tip} disabled={!completed || cancelled} onChange={(e) => set("tip", e.target.value.replace(/\D/g, "").slice(0, 6))} hint={completed ? undefined : "Tips are recorded once the job is completed."} />
                <div>
                  <p className="mb-1.5 text-sm font-medium">Tip Paid By</p>
                  <Pills value={draft.tip_method} onChange={(v) => set("tip_method", v)} options={["cash", "online"] as const} label={(v) => toTitle(v)} />
                </div>
              </div>
            )}
            <div className="rounded-xl border border-gray-100 p-3" data-testid="admin-edit-payments">
              <p className="mb-1 text-sm font-medium">Payments</p>
              <p className="mb-2 text-xs text-[var(--color-text-secondary)]">
                Amount Received {rupees(car.amount_paid)}. Recorded payments are never edited or deleted — what you add here is kept beside them with your name.
              </p>
              {draft.adjustments.map((a, i) => {
                const patch = (v: Partial<Adj>) => set("adjustments", draft.adjustments.map((x, j) => (j === i ? { ...x, ...v } : x)));
                return (
                  <div key={i} className="mb-2 grid gap-2 rounded-lg bg-gray-50 p-2 sm:grid-cols-[1fr_auto]" data-testid={`admin-edit-payment-${a.kind}`}>
                    <div className="grid gap-2 sm:grid-cols-3">
                      <p className="text-sm font-semibold sm:col-span-3">{a.kind === "record" ? "Record A Payment" : "Take Back A Payment"}</p>
                      {a.kind === "take_back" && paymentRows.length > 0 && (
                        <div className="sm:col-span-3">
                          <p className="mb-1.5 text-sm font-medium">Which Payment?</p>
                          <Select
                            aria-label="Which Payment"
                            value={a.payment_key}
                            onChange={(e) => {
                              const row = paymentRows.find((p) => p.key === e.target.value);
                              patch({ payment_key: e.target.value, ...(row ? { delta: String(row.amount), method: row.method === "online" ? "online" : "cash" } : {}) });
                            }}
                          >
                            <option value="">Choose A Payment</option>
                            {paymentRows.map((p) => (
                              <option key={p.key} value={p.key}>
                                {paymentLabel(p.key)}
                              </option>
                            ))}
                          </Select>
                        </div>
                      )}
                      <Input label="Amount (₹)" inputMode="numeric" value={a.delta} onChange={(e) => patch({ delta: e.target.value.replace(/[^\d.]/g, "").slice(0, 10) })} />
                      <div>
                        <p className="mb-1.5 text-sm font-medium">{a.kind === "record" ? "Received By" : "Refunded By"}</p>
                        <Pills value={a.method} onChange={(v) => patch({ method: v })} options={["cash", "online"] as const} label={(v) => toTitle(v)} />
                      </div>
                      <div className="sm:col-span-3">
                        <Input label={a.kind === "take_back" ? "Reason (Required)" : "Note (Optional)"} value={a.note} maxLength={200} onChange={(e) => patch({ note: e.target.value })} />
                        {a.method === "cash" && (
                          <Check checked={a.affects_captain_cash} onChange={(v) => patch({ affects_captain_cash: v })}>
                            This Cash Was In The Captain&apos;s Hands
                          </Check>
                        )}
                      </div>
                    </div>
                    <Button size="sm" variant="ghost" aria-label="Remove This Payment Change" onClick={() => set("adjustments", draft.adjustments.filter((_, j) => j !== i))}>
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  </div>
                );
              })}
              {adjProblem && <p className="mb-2 text-xs font-medium text-[var(--color-error)]">{adjProblem}</p>}
              {draft.adjustments.length < 5 && !cancelled && (
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" variant="outline" onClick={() => set("adjustments", [...draft.adjustments, { kind: "record", delta: "", method: "cash", payment_key: "", note: "", affects_captain_cash: false }])}>
                    <Plus className="h-3.5 w-3.5" /> Record A Payment
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => set("adjustments", [...draft.adjustments, { kind: "take_back", delta: "", method: "cash", payment_key: "", note: "", affects_captain_cash: false }])}>
                    <Trash2 className="h-3.5 w-3.5" /> Take Back A Payment
                  </Button>
                </div>
              )}
            </div>
          </div>
        )}

        {section === "Status" && (
          <div className="space-y-3">
            <div className="flex flex-wrap gap-2">
              {STATUSES.map((s) => (
                <button
                  key={s}
                  type="button"
                  disabled={cancelled}
                  onClick={() => set("status", s)}
                  className={`min-h-11 rounded-full border px-3 py-1.5 text-xs font-medium sm:min-h-0 ${draft.status === s ? "border-black bg-[var(--color-primary-light)] text-black" : "border-gray-200 text-gray-600 hover:border-gray-400"} disabled:opacity-40`}
                >
                  {toTitle(s.replace(/_/g, " "))}
                </button>
              ))}
            </div>
            {STATUS_NOTE[draft.status] && <p className="text-xs font-medium text-[var(--color-text-primary)]">{STATUS_NOTE[draft.status]}</p>}
            {completing && <PaymentOutcomeField due={dueNow} value={pay} onChange={setPay} disabled={save.isPending} testId="admin-edit-payment" />}
            {draft.status !== car.status && ["pending", "rescheduled", "awaiting_payment"].includes(draft.status) && ["assigned", "captain_on_the_way", "service_started", "completed"].includes(car.status) && (
              <p className="text-xs font-medium text-[var(--color-text-primary)]">
                The Captain Is Released And Its Progress Is Saved In The History — Assign A New Captain Afterwards.
              </p>
            )}
            {draft.status === "assigned" && ["captain_on_the_way", "service_started", "completed"].includes(car.status) && (
              <p className="text-xs font-medium text-[var(--color-text-primary)]">
                The Same Captain Keeps The Job And Starts It Again From The Beginning.
              </p>
            )}
            <p className="text-xs text-[var(--color-text-secondary)]">
              {cancelled ? "A cancelled booking can't be re-opened." : "An admin can set any status. Skipped steps are saved in the history as forced. Completing asks how it was paid. To cancel use Cancel."}
            </p>
          </div>
        )}

        {changed && (
          <div className="rounded-xl border border-[#F3E5B5] bg-white p-3 text-sm" data-testid="admin-edit-impact">
            <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-[var(--color-text-secondary)]">Money Impact {previewing ? "· Checking…" : ""}</p>
            {previewError && <p className="text-[var(--color-error)]">{previewError}</p>}
            {m && (
              <>
                <p>
                  Total <span className="font-mono-num font-semibold">{rupees(m.before.total)}</span> → <span className="font-mono-num font-semibold">{rupees(m.after.total)}</span> · Paid{" "}
                  <span className="font-mono-num font-semibold">{rupees(m.after.amount_paid)}</span> · Due <span className="font-mono-num font-semibold">{rupees(m.after.amount_due)}</span>
                </p>
                {m.customer_owes > 0 && <p>The customer owes {rupees(m.customer_owes)} more.</p>}
                {m.wallet_credit > 0 && <p>{rupees(m.wallet_credit)} of the wallet balance spent on it goes back to the customer&apos;s wallet.</p>}
                {(m.refund_due ?? 0) > 0 && <p>{rupees(m.refund_due ?? 0)} was already paid — a refund due to the customer. An admin decides (nothing is added to the wallet by itself).</p>}
                {m.wallet_refund_on_cancel > 0 && <p>{rupees(m.wallet_refund_on_cancel)} returns to the customer&apos;s wallet on cancel.</p>}
                {m.captain_wallet_delta !== 0 && <p>Captain wallet {m.captain_wallet_delta > 0 ? "+" : "−"}{rupees(Math.abs(m.captain_wallet_delta))}.</p>}
                {(preview?.warnings || []).map((w, i) => (
                  <p key={i} className="text-[var(--color-text-secondary)]">{w}</p>
                ))}
              </>
            )}
          </div>
        )}

        <Input label="Reason For The Change" value={draft.reason} maxLength={300} onChange={(e) => set("reason", e.target.value)} placeholder="Customer called to fix the address pin" hint="At least 5 characters — kept in the booking's history." />
        {error && (
          <p role="alert" className="text-sm text-[var(--color-error)]">
            {error}
          </p>
        )}
        <div className="flex gap-2">
          <Button variant="outline" className="min-h-11 flex-1" onClick={onClose}>
            Back
          </Button>
          <Button className="min-h-11 flex-1" disabled={!changed || !!previewError || previewing || !!payProblem || !!adjProblem} isLoading={save.isPending} onClick={submit}>
            Save Changes
          </Button>
        </div>
      </div>
    </Modal>
  );
}
