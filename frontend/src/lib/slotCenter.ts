/**
 * Which service center's time slots the booking page shows. The address (once its coverage check says "covered")
 * always decides; before that the picked CITY decides (each city belongs to one center), and only a visitor with no
 * city falls back to the central-Indore preview. Pure so the rules are in one place.
 */

export interface PreviewInput {
  /** The city the visitor picked ("" = none). */
  city: string;
  /** The "which center serves this city" answer has arrived (or failed). */
  cityFetched: boolean;
  /** That answer's center ("" = unknown city, or several centers cover it — the address decides). */
  cityCenterId: string;
  /** The fallback preview (the center serving central Indore) has answered. */
  fallbackFetched: boolean;
  fallbackCenterId: string;
}

/** The center to preview slots for before any address. `null` = still deciding: show the loading skeleton, never
 *  another city's slots. "" = no center could be found (the page then asks for the location). */
export function previewSlotCenter(i: PreviewInput): string | null {
  if (i.city) {
    if (!i.cityFetched) return null;
    if (i.cityCenterId) return i.cityCenterId;
  }
  return i.fallbackFetched ? i.fallbackCenterId : null;
}

export interface SlotCenterState {
  center: string;
  /** True while the center is only a preview (no address has decided yet) — a city change may replace it. */
  fromPreview: boolean;
}

/** The slot center after an input changed. `null` = keep what is shown. */
export function nextSlotCenter(args: {
  /** The address's center, once its check said "covered" ("" otherwise). */
  coveredCenterId: string;
  current: SlotCenterState;
  /** A signed-in customer's saved address is about to answer — wait instead of flashing a preview. */
  savedPending: boolean;
  preview: string | null;
}): SlotCenterState | null {
  const { coveredCenterId, current, savedPending, preview } = args;
  if (coveredCenterId) return current.center === coveredCenterId && !current.fromPreview ? null : { center: coveredCenterId, fromPreview: false };
  if (savedPending || !preview) return null;
  // An address-decided center is kept while the address is re-checked; only a preview follows the city.
  if (current.center && !current.fromPreview) return null;
  return current.center === preview ? null : { center: preview, fromPreview: true };
}
