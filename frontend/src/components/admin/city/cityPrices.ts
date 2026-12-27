/**
 * How the admin screens read a service or combo "as one city sells it" —
 * the same rules as the server (services/city_pricing).
 */
import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { serviceCenterApi } from "../../../api/catalog";
import type { CityPrice } from "../../../types";

export interface CityItem {
  id: string;
  name: string;
  price: number;
  discounted_price?: number | null;
  original_price?: number | null;
  vehicle_type_prices?: Record<string, number>;
  vehicle_type_discounted_prices?: Record<string, number>;
  vehicle_type_original_prices?: Record<string, number>;
  vehicle_types?: string[];
  city_pricing?: Record<string, CityPrice>;
  primary_listed?: boolean;
  is_active: boolean;
  is_addon?: boolean;
  prepaid_only?: boolean;
  description?: string | null;
  include_item_ids?: string[] | null;
  exclude_item_ids?: string[] | null;
}

export const cityKey = (name: string) => name.replace(/\./g, " ").trim().replace(/\s+/g, " ").toLowerCase();

export const sheetOf = (item: CityItem, city: string): CityPrice | undefined => item.city_pricing?.[cityKey(city)];

/** "" = the primary list. */
export function offeredIn(item: CityItem, city: string): boolean {
  const sheet = city ? sheetOf(item, city) : undefined;
  if (!sheet) return item.primary_listed !== false;
  return sheet.available !== false;
}

/** Cash On Service as this city sells it: its own setting, else the item's. */
export const cashAllowedIn = (item: CityItem, city: string): boolean => !((city ? sheetOf(item, city)?.prepaid_only : undefined) ?? item.prepaid_only);

export const hasOwnPrice = (item: CityItem, city: string) => sheetOf(item, city)?.price != null;

/** Does this city keep its own "What's Included" / "Not Included" list (either one)? */
export const hasOwnIncludes = (item: CityItem, city: string) => {
  const sheet = city ? sheetOf(item, city) : undefined;
  return sheet?.include_item_ids != null || sheet?.exclude_item_ids != null;
};

/** The price fields that apply in a city: its own sheet, else the item's. */
export function pricesIn(item: CityItem, city: string): CityPrice {
  const sheet = city ? sheetOf(item, city) : undefined;
  const from: CityPrice = sheet?.price != null ? sheet : item;
  return {
    price: from.price,
    discounted_price: from.discounted_price ?? null,
    original_price: from.original_price ?? null,
    vehicle_type_prices: from.vehicle_type_prices ?? {},
    vehicle_type_discounted_prices: from.vehicle_type_discounted_prices ?? {},
    vehicle_type_original_prices: from.vehicle_type_original_prices ?? {},
  };
}

/** Names of the cities (from their sheets) that sell an item. */
export function citiesSelling(item: CityItem, cities: string[]): string[] {
  return Object.entries(item.city_pricing ?? {})
    .filter(([, s]) => s.available !== false)
    .map(([k]) => cities.find((c) => cityKey(c) === k) ?? k.replace(/\b\w/g, (m) => m.toUpperCase()));
}

/** The city picked at the top of the catalogue pages ("" = Primary), kept in the address bar so Services and Combos share it. */
// Own query key: the customer city picker caches a DIFFERENT list ("served-cities", the names customers pick) and sharing a key made this tab bar flip between the two.
export function useAdminCity() {
  const [params, setParams] = useSearchParams();
  const { data: cities = [] } = useQuery({ queryKey: ["admin-management-cities"], queryFn: serviceCenterApi.cities, staleTime: 60_000 });
  const asked = params.get("city") ?? "";
  const city = cities.find((c) => cityKey(c) === cityKey(asked)) ?? "";
  const setCity = (next: string) => {
    const p = new URLSearchParams(params);
    if (next) p.set("city", next);
    else p.delete("city");
    setParams(p, { replace: true });
  };
  return { city, setCity, cities };
}
