import { useQuery } from "@tanstack/react-query";
import { featuresApi } from "../api/features";
import { useAuth } from "../context/AuthContext";
import { canAccess } from "../lib/adminAccess";

/**
 * Where the shop stands for the person looking at it.
 *  loading       — not known yet: show nothing (never a flash of products)
 *  open          — live for everyone
 *  offline-staff — offline, but this admin / shop supervisor sees it all
 *  closed        — offline: customers and guests get Coming Soon
 * Unreadable = closed (the same fail-closed rule as the server).
 */
export type ShopState = "loading" | "open" | "offline-staff" | "closed";

export function useShopState(): ShopState {
  const { user, isLoading: authLoading } = useAuth();
  const { data, isPending } = useQuery({
    queryKey: ["features"],
    queryFn: featuresApi.get,
    staleTime: 60_000,
    retry: 1,
    refetchOnWindowFocus: true,
  });
  if (data?.shop_live === true) return "open";
  if (isPending || authLoading) return "loading";
  return canAccess(user, "shop_orders") || canAccess(user, "shop_inventory") ? "offline-staff" : "closed";
}

/** Storefront data may be fetched (live, or staff previewing an offline shop). */
export const shopReadable = (s: ShopState) => s === "open" || s === "offline-staff";
