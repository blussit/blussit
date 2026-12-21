import { useEffect, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { Button, Modal, Switch } from "../ui";
import { formatShortDate, formatSlot } from "../../lib/date";
import type { SlotChangePlan, SlotChangeVisit } from "../../api/admin";

/**
 * "Move Bookings To The New Timings" — the confirmation a slot-timing change (a center's opening hours or slot
 * length, or the platform Slot Length) goes through when upcoming bookings sit in slots that are about to change.
 * It shows exactly what moves (booking, car type + service, date, old → new time, captain), what only warns (a new
 * slot that ends up over capacity) and what follows quietly (closures, capacity overrides, held slots, scheduled
 * capacity changes), then saves the new timings and moves everything in one go.
 */

function groupByDate(visits: SlotChangeVisit[]): [string, SlotChangeVisit[]][] {
  const groups = new Map<string, SlotChangeVisit[]>();
  for (const visit of visits) groups.set(visit.date, [...(groups.get(visit.date) ?? []), visit]);
  return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b));
}

function CenterPlan({ plan, showName }: { plan: SlotChangePlan; showName: boolean }) {
  const overrides = plan.overrides ?? [];
  const scheduled = plan.scheduled_changes ?? [];
  const over = plan.over_capacity ?? [];
  const settingsLines = [
    ...overrides.map((o) => {
      const what = o.closed ? "Closure" : `Capacity ${o.capacity ?? ""}`.trim();
      const verb = o.action === "dropped" ? "Dropped (Slots Merged)" : o.action === "merged" ? "Merged — Closed Stays" : "Moves To";
      return `${formatShortDate(o.date)} · ${o.old_slots.join(", ")} · ${what} — ${verb} ${o.action === "dropped" ? "" : o.new_slot}`.trim();
    }),
    ...(plan.holds_released ? [`${plan.holds_released} Slot ${plan.holds_released === 1 ? "Hold" : "Holds"} Released`] : []),
    ...scheduled.map((c) => `Capacity Change From ${formatShortDate(c.effective_date)} Is Re-Split Over The New Slots`),
    ...(plan.quiet_seats ? [`${plan.quiet_seats} Job${plan.quiet_seats === 1 ? "" : "s"} Underway Or Done Today Keep Their Time (Only The Seat Moves)`] : []),
  ];
  return (
    <div className="space-y-3">
      {showName && <p className="text-sm font-semibold text-[var(--ui-ink,#0E1A33)]">{plan.center_name}</p>}
      {groupByDate(plan.visits).map(([date, visits]) => (
        <div key={date} className="overflow-hidden rounded-xl border border-gray-200">
          <p className="bg-gray-50 px-3 py-1.5 text-xs font-semibold text-gray-600">{formatShortDate(date)}</p>
          <ul className="divide-y divide-gray-100">
            {visits.map((v) => (
              <li key={v.visit_id} className="px-3 py-2 text-sm">
                <div className="flex flex-wrap items-baseline justify-between gap-x-3">
                  <span className="font-medium text-[var(--ui-ink,#0E1A33)]">
                    {v.booking_numbers.join(" + ")} · {v.customer || "Customer"}
                  </span>
                  <span className="whitespace-nowrap text-[var(--ui-ink,#0E1A33)]">
                    <span className="text-gray-400 line-through">{formatSlot(v.old_slot)}</span> → <span className="font-semibold">{formatSlot(v.new_slot)}</span>
                  </span>
                </div>
                <p className="text-xs text-gray-500">
                  {v.vehicles}
                  {v.services ? ` · ${v.services}` : ""}
                  {v.captain ? ` · Captain ${v.captain}` : ""}
                  {v.already_started ? " · New Slot Already Started" : ""}
                </p>
              </li>
            ))}
          </ul>
        </div>
      ))}
      {over.length > 0 && (
        <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-900">
          <p className="mb-1 flex items-center gap-1.5 font-semibold">
            <AlertTriangle className="h-4 w-4" /> Over Capacity — These Bookings Stand, New Ones Stop
          </p>
          <ul className="space-y-0.5">
            {over.map((o) => (
              <li key={`${o.date}-${o.slot}`}>
                {formatShortDate(o.date)} · {o.slot}: {o.will_have} Booked, Capacity {o.capacity} — Over By {o.over_by}
              </li>
            ))}
          </ul>
        </div>
      )}
      {settingsLines.length > 0 && (
        <div className="rounded-xl bg-gray-50 p-3 text-xs text-gray-600">
          <p className="mb-1 font-semibold text-gray-700">Also Moving With The New Timings</p>
          <ul className="space-y-0.5">
            {settingsLines.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

export function MoveBookingsDialog({
  open,
  plans,
  notify,
  busy,
  error,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  /** One plan per center (the platform Slot Length can touch several). */
  plans: SlotChangePlan[];
  notify: { customers: number; captains: number };
  busy: boolean;
  error: string;
  onConfirm: (notifyPeople: boolean) => void;
  onCancel: () => void;
}) {
  const [tell, setTell] = useState(true);
  useEffect(() => {
    if (open) setTell(true);
  }, [open]);

  const bookings = plans.reduce((n, p) => n + p.bookings_count, 0);
  const conflicts = plans.flatMap((p) => p.conflicts ?? []);
  const newLabels = plans[0]?.slots?.new_labels ?? [];
  const headline = bookings
    ? `${bookings} ${bookings === 1 ? "Booking" : "Bookings"} Will Move`
    : "Slot Settings Will Move";

  return (
    <Modal open={open} onClose={busy ? () => {} : onCancel} title="Move Bookings To The New Timings" maxWidth="max-w-2xl" layer="z-[60]">
      <div className="space-y-4">
        <div>
          <p className="text-base font-semibold text-[var(--ui-ink,#0E1A33)]">{headline}</p>
          <p className="text-sm text-gray-500">
            Each booking goes to the new slot that covers its start time. Captains and statuses stay as they are.
            {plans.length === 1 && newLabels.length > 0 ? ` New Slots: ${newLabels.join(" · ")}.` : ""}
          </p>
        </div>

        {conflicts.length > 0 && (
          <div role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">
            <p className="font-semibold">Fix These First</p>
            <ul className="mt-1 list-disc pl-5 text-xs">
              {conflicts.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          </div>
        )}

        <div className="max-h-[48dvh] space-y-4 overflow-y-auto pr-1">
          {plans.map((p) => (
            <CenterPlan key={p.center_id ?? "plan"} plan={p} showName={plans.length > 1} />
          ))}
        </div>

        <Switch
          checked={tell}
          onChange={setTell}
          label="Notify Customers And Captains"
          description={`${notify.customers} ${notify.customers === 1 ? "Customer" : "Customers"} And ${notify.captains} ${notify.captains === 1 ? "Captain" : "Captains"} Get The New Time`}
        />

        {error && (
          <p role="alert" className="text-sm text-[var(--color-error)]">
            {error}
          </p>
        )}
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button type="button" variant="outline" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            type="button"
            className="bg-[#FFDA05] text-[#111] shadow-none hover:bg-[#FFDA05] hover:brightness-95"
            isLoading={busy}
            disabled={conflicts.length > 0}
            onClick={() => onConfirm(tell)}
          >
            Move Bookings And Save
          </Button>
        </div>
      </div>
    </Modal>
  );
}
