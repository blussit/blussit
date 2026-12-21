import type { Service } from "../types";

/**
 * Does this visit need the customer's water and power?
 *
 * `is_waterless` is a real flag on the service (admin owns it on the Services page). The notice is left out only when
 * the visit has at least one wash and EVERY wash on it is waterless; add-ons never decide it. Unsure → show it:
 * a missing notice costs a wasted trip, a surplus one costs a line of text.
 */
export function needsWaterPower(services: Pick<Service, "is_addon" | "is_waterless">[]): boolean {
  const washes = services.filter((s) => !s.is_addon);
  if (washes.length === 0) return true;
  return !washes.every((s) => !!s.is_waterless);
}
