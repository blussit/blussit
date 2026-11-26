import { useQuery } from "@tanstack/react-query";
import { featuresApi } from "../api/features";

/**
 * Whether society features are switched on. Society screens, menus and cards
 * show only when this is true; until it is known — or if it can't be read — it
 * is OFF (the same fail-closed rule as the server).
 */
export function useSocietyEnabled(): boolean {
  const { data } = useQuery({
    queryKey: ["features"],
    queryFn: featuresApi.get,
    staleTime: 5 * 60_000,
    retry: 1,
    refetchOnWindowFocus: true,
  });
  return data?.society_enabled === true;
}
