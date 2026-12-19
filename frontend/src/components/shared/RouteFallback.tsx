import { Spinner } from "../ui";

/**
 * What a navigation shows while the next page's code loads: a thin bar at the
 * top of the screen plus a small spinner, so a tap always answers at once.
 * Transform/opacity animation only (see .route-bar in index.css).
 */
export function RouteFallback() {
  return (
    <div role="status" aria-label="Loading" className="flex min-h-[60vh] w-full items-center justify-center">
      <div className="route-bar" aria-hidden />
      <Spinner className="h-8 w-8" />
    </div>
  );
}
