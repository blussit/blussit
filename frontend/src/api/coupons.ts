import { useQuery } from "@tanstack/react-query";
import { apiClient, type ApiSuccess } from "../lib/api-client";

/** A coupon the admin chose to show — terms already in plain words. */
export interface PublicCoupon {
  id: string;
  code: string;
  /** "10% Off Up To ₹100", "₹50 Off", "Free Add-On With Selected Service". */
  benefit: string;
  description?: string | null;
  terms: string[];
  min_order_value: number;
  valid_until: string;
  /** Set when the signed-in customer can't use it ("You Have Already Used This Coupon"). */
  unavailable_reason?: string | null;
}

export const couponListApi = {
  available: () => apiClient.get<ApiSuccess<PublicCoupon[]>>("/coupons/available").then((r) => r.data.data),
};

/** The shown coupons. Signed in or not; the server marks the ones this customer can't use. */
export function usePublicCoupons(enabled = true) {
  return useQuery({ queryKey: ["public-coupons"], queryFn: couponListApi.available, staleTime: 60_000, enabled });
}
