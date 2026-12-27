import { useSyncExternalStore } from "react";
import { useQuery } from "@tanstack/react-query";
import { publicServicesQuery } from "../api/catalog";
import { useCity } from "../components/customer/city/useCity";
import { useAuth } from "../context/AuthContext";
import { cityWasPicked, getPriceCity, subscribePriceCity } from "../lib/city";

/** The city whose prices the website asks for; screens re-render the moment it changes. */
export const usePriceCity = () => useSyncExternalStore(subscribePriceCity, getPriceCity, () => "");

/**
 * The city whose prices the PUBLIC pages show. Customers and visitors: the applied price city. Staff keep the primary
 * prices on their own screens (the applied city stays empty for them), but when one previews the website or the booking
 * page and picks a city, they see that city's prices — exactly what a visitor would.
 */
export function useDisplayCity() {
  const applied = usePriceCity();
  const { user } = useAuth();
  const { city, served, ready, same } = useCity();
  const staff = !!user && user.role !== "customer";
  if (!staff || !ready) return applied;
  return served.find((s) => same(s, city)) ?? (!city && served.length === 1 ? served[0] : "");
}

/**
 * Until the visitor picks a city themselves, the list that was already on screen stays while the right one arrives
 * (a first visit's automatic city). After a pick, nothing of the old city is shown: the screen's loading state runs
 * until the new prices are back.
 */
export const keepUnlessPicked = <T,>(previous: T | undefined) => (cityWasPicked() ? undefined : previous);

/** The public catalogue at the chosen city's prices (loading, not the old city's prices, while it changes). */
export function usePublicServices(options?: { staleTime?: number; enabled?: boolean; city?: string }) {
  const shownCity = useDisplayCity();
  const city = options?.city ?? shownCity;
  return useQuery({
    ...publicServicesQuery(city),
    staleTime: options?.staleTime,
    enabled: options?.enabled,
    placeholderData: keepUnlessPicked,
  });
}
