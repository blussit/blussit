import { useSyncExternalStore } from "react";
import { useQuery } from "@tanstack/react-query";
import { publicServicesQuery } from "../api/catalog";
import { cityWasPicked, getPriceCity, subscribePriceCity } from "../lib/city";

/** The city whose prices the website asks for; screens re-render the moment it changes. */
export const usePriceCity = () => useSyncExternalStore(subscribePriceCity, getPriceCity, () => "");

/**
 * Until the visitor picks a city themselves, the list that was already on screen stays while the right one arrives
 * (a first visit's automatic city). After a pick, nothing of the old city is shown: the screen's loading state runs
 * until the new prices are back.
 */
export const keepUnlessPicked = <T,>(previous: T | undefined) => (cityWasPicked() ? undefined : previous);

/** The public catalogue at the chosen city's prices (loading, not the old city's prices, while it changes). */
export function usePublicServices(options?: { staleTime?: number; enabled?: boolean; city?: string }) {
  const priceCity = usePriceCity();
  const city = options?.city ?? priceCity;
  return useQuery({
    ...publicServicesQuery(city),
    staleTime: options?.staleTime,
    enabled: options?.enabled,
    placeholderData: keepUnlessPicked,
  });
}
