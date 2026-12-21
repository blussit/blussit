/**
 * Which actions a manager / admin can take on a booking right now — ONE set of
 * rules for the queue cards, the lists and the booking drawer. Each mirrors the
 * server's own check, so a button is never offered that will only be refused.
 */
import type { QueryClient } from "@tanstack/react-query";
import type { StaffBooking } from "../api/staffBookings";
import type { Booking } from "../types";
import { isArrivalLocked, isOpenIssue, needsCaptain } from "./constants";
import { todayIST } from "./date";

const BOOKING_KEYS =
  /^(center-bookings|admin-center-|admin-bookings|admin-recycle-bin|admin-highlight-booking|admin-dashboard|booking|staff-booking|manager-kpi|manager-dashboard|collections|center-collections|center-captains|customer-360|customer-wallet|wallet-payouts|charges|payroll|geo-status|travel-status|cancellation-charge-preview|eligible-captains)/;

/** After any change to a booking: every screen that shows it reads again. */
export function refreshBookings(queryClient: QueryClient) {
  return queryClient.invalidateQueries({ predicate: (q) => typeof q.queryKey[0] === "string" && BOOKING_KEYS.test(q.queryKey[0]) });
}

const OPEN = ["awaiting_payment", "pending", "assigned", "rescheduled"];
const ON_JOB = ["captain_on_the_way", "service_started"];
const NOT_STARTED = ["pending", "rescheduled", "assigned"];
const isClosed = (b: Booking) => b.status === "completed" || b.status === "cancelled";

/** The slot (and its 30-minute grace) is over: the server refuses to assign a
 *  captain until the booking is moved. Slot times are IST. */
export function slotOver(b: Booking): boolean {
  // An admin sent it back on purpose: it needs a captain now, whatever its old slot says.
  if (b.admin_reopened_at) return false;
  const end = b.scheduled_slot?.split("-")[1]?.trim();
  const at = end ? Date.parse(`${b.scheduled_date.slice(0, 10)}T${end.padStart(5, "0")}:00+05:30`) : NaN;
  return Number.isFinite(at) && Date.now() > at + 30 * 60_000;
}

/** Actions on the whole VISIT (`cars` = every car on it, one for a single
 *  booking). Each value is the car to send, or undefined = not offered. */
export function visitActions<T extends Booking>(cars: T[]) {
  const live = cars.filter((c) => c.status !== "cancelled");
  const notDone = live.filter((c) => c.status !== "completed");
  const started = cars.some((c) => ON_JOB.includes(c.status));
  const unassigned = cars.find(needsCaptain);
  const late = cars.some((c) => OPEN.includes(c.status) && slotOver(c));
  return {
    /** The time has gone by: move it (or mark it done / cancel) — no captain can be assigned. */
    late: late && !started,
    assign: late ? undefined : unassigned,
    reassign: late || unassigned ? undefined : cars.find((c) => c.status === "assigned"),
    // Only a job nobody has started, on its day or later, closes as a whole.
    markDone:
      notDone.length && notDone.every((c) => NOT_STARTED.includes(c.status) && c.scheduled_date.slice(0, 10) <= todayIST())
        ? notDone[0]
        : undefined,
    reschedule: started ? undefined : cars.find((c) => OPEN.includes(c.status)),
    cancel: cars.find((c) => !isClosed(c)),
    details: cars.find((c) => !isClosed(c)),
    // Any finished job — a manager's own or one a captain did — takes a tip afterwards.
    tip: cars.find((c) => c.status === "completed"),
    unlock: cars.find(isArrivalLocked),
    issue: cars.find(isOpenIssue),
  };
}

/** What a discount may still take off this car — the SERVER's rule (`discountable` on every staff booking row);
 *  nothing here restates it, so the cap can never drift from the API. */
export const discountableRupees = (c: StaffBooking) => Math.max(0, Math.floor(Number(c.discountable) || 0));

/** The cars a discount can be given on, as the server says: an admin any that isn't cancelled, a manager only
 *  those not completed yet (`discount_admin_open` / `discount_manager_open`). */
export function discountCars(cars: StaffBooking[], admin: boolean): StaffBooking[] {
  return cars.filter((c) => (admin ? c.discount_admin_open : c.discount_manager_open) === true);
}

/** Actions on ONE car of a visit. */
export function carActions(car: StaffBooking & { commission_captain_id?: string | null }, admin: boolean) {
  const cancelled = car.status === "cancelled";
  return {
    markArrived: car.status === "captain_on_the_way" && !car.vehicle_verified && !!car.captain_id,
    completeForCaptain: ON_JOB.includes(car.status) && !!car.captain_id,
    addService: !cancelled,
    discount:
      discountCars([car], admin).length > 0 && (discountableRupees(car) > 0 || (Number(car.manager_discount) || 0) > 0),
    // A job a manager does himself has no captain money on it.
    captainMoney: !cancelled && ((!!car.captain_id && !car.self_assigned) || !!car.commission_captain_id),
  };
}
