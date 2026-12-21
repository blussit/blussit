/**
 * Cancellation wording that comes from the LIVE booking policy (Admin → Settings & Pricing), never typed into the
 * website: the free window and the charges are numbers the admin can change, and copy that repeats them goes stale at
 * the next edit. Each helper takes the policy the page already fetched (query key ["booking-policy"]) and falls back to
 * the founder's launch rule (free up to 4 hours, then ₹50 / ₹80 / ₹100) only while the policy hasn't loaded.
 */
import type { BookingPolicy } from "../types";

type Policy = (Partial<BookingPolicy> & { free_cancel_hours?: number }) | null | undefined;

const whole = (v: unknown, fallback: number) => (typeof v === "number" && Number.isFinite(v) && v > 0 ? Math.round(v) : fallback);

/** Hours before the slot up to which cancelling is free. */
export function freeCancelHours(policy?: Policy): number {
  return whole(policy?.free_cancel_hours, 4);
}

/** "4 hours" / "1 hour". */
export function freeCancelText(policy?: Policy): string {
  const h = freeCancelHours(policy);
  return `${h} hour${h === 1 ? "" : "s"}`;
}

/** The charges, lowest to highest, as "₹50 to ₹100" ("" when every charge is zero). */
export function cancelChargeRange(policy?: Policy): string {
  const fees = [policy?.cancellation_fee_1_to_4h, policy?.cancellation_fee_under_1h, policy?.cancellation_fee_after_captain_left]
    .map((v) => (typeof v === "number" && Number.isFinite(v) ? Math.round(v) : null))
    .filter((v): v is number => v !== null);
  const paid = (fees.length ? fees : [50, 80, 100]).filter((v) => v > 0);
  if (!paid.length) return "";
  const lo = Math.min(...paid);
  const hi = Math.max(...paid);
  return lo === hi ? `₹${lo}` : `₹${lo} to ₹${hi}`;
}

/** The one cancellation answer the FAQ shows. */
export function cancelAnswer(policy?: Policy): string {
  const range = cancelChargeRange(policy);
  const later = range ? `After that, a small amount is deducted (${range})` : "After that, the policy's charge applies";
  return `Yes. You can change the date or time from your account until the captain is on the way. Cancelling is free up to ${freeCancelText(policy)} before your slot. ${later} — see our Cancellation Policy.`;
}
