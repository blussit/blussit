import type { Booking } from "../types";
import { toTitle } from "./titleCase";

// Shared across every place that renders a booking's issue_flag (manager
// queue, captain dashboard, booking detail) so they stay in sync — add a new
// flag value here once, not in three separate files.
export const ISSUE_LABELS: Record<string, string> = {
  captain_not_started: "Captain Hasn't Started — Past Scheduled Time",
  // Distinct from captain_not_started above: the window is now so far
  // expired the captain can no longer even start it (see the backend's
  // captain_start_lockout_hours) — this always needs a reschedule/reassign
  // decision, not just a nudge.
  captain_missed_window: "Missed Its Window — Reschedule Or Reassign Needed",
  captain_not_reached: "Never Got A Captain — Window Expired",
  captain_late_start: "Captain Started Late",
  captain_delay: "Taking Unusually Long On The Way",
  captain_reported_risk: "Captain Flagged A Delay Risk",
  service_overrun: "Wash Taking Longer Than Expected",
  arrival_code_locked: "Arrival Check Locked — Too Many Wrong Codes",
  completed_too_fast: "Completed Too Fast",
};

/** A flag code in words — the label above, else the code in Title Case
 *  (never the raw "snake_case" code). */
export const issueLabel = (code?: string | null): string => (code ? ISSUE_LABELS[code] || toTitle(code) : "");

/** Too many wrong arrival codes locked this visit — a manager must unlock it. */
export const isArrivalLocked = (b: Booking) =>
  (!!b.arrival_code_locked || (b.issue_flag === "arrival_code_locked" && !b.issue_resolved)) && !["completed", "cancelled"].includes(b.status);

// Every role's dashboard base path — shared so route/redirect logic doesn't
// drift across DashboardShell, ProtectedRoute, GuestOnlyRoute, etc.
export const ROLE_BASE_PATH: Record<string, string> = {
  customer: "/app",
  manager: "/manager",
  admin: "/admin",
  supervisor: "/admin",
  captain: "/captain",
};

// Matches the backend's own acceptance check in assign_captain (pending OR
// rescheduled) — a rescheduled booking (the result of a manager rescheduling
// a stuck/flagged one) needs a captain exactly the same way a brand-new
// pending booking does. Shared between the booking queue and the manager
// dashboard's urgent-bookings widget so they agree on what "needs a
// captain" means.
export const needsCaptain = (b: Booking) => b.status === "pending" || b.status === "rescheduled";

// A flag only means "needs manager action" while the booking is still live —
// once it's completed/cancelled there's nothing left to do about it (the
// backend auto-resolves on those transitions too, this is a client-side
// safety net for any older data). Shared between the booking queue and the
// manager dashboard so a captain-not-started (etc.) flag shows up in both
// places consistently.
/** A step the captain finished from outside the boundary / without GPS — RED
 * for the manager until they tap Ignore. Never blocks the captain. */
export const hasLocationWarning = (b: Booking) => !!b.location_warning && b.location_warning.resolved === false;

export const isOpenIssue = (b: Booking) => !!b.issue_flag && !b.issue_resolved && !["completed", "cancelled"].includes(b.status);

/** The booking's vehicle in one short label — "Maruti Swift · MP09AB1234",
 * falling back to whichever half the booking actually carries. Shared so
 * every booking row shows the vehicle the same way. */
export const vehicleLabel = (b: Booking): string => {
  const v = b.vehicle_snapshot;
  // Quick-booking model: the type name ("SUV") IS the vehicle — no plate,
  // no brand/model. Older saved-vehicle bookings still show all of it.
  const name = v ? [v.brand, v.model].filter(Boolean).join(" ") || v.label || "" : b.vehicle_label || "";
  const plate = v?.registration_number || b.vehicle_registration_number || "";
  return [name, plate].filter(Boolean).join(" · ") || "Vehicle";
};
