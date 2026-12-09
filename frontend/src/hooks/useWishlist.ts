import { useCallback, useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate } from "react-router-dom";
import { shopApi } from "../api/shop";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { getErrorMessage } from "../lib/api-client";

const KEY = ["shop-wishlist-ids"];
const PENDING = "blussit:wish-pending";

/** The signed-in customer's wishlist. A visitor who taps the heart is sent to sign in and comes back to the same page. */
export function useWishlist() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const toast = useToast();
  const isCustomer = user?.role === "customer";
  const { data: ids = [] } = useQuery({ queryKey: KEY, queryFn: shopApi.wishlistIds, enabled: isCustomer, staleTime: 60_000 });
  const mutate = useMutation({
    mutationFn: (v: { id: string; on: boolean }) => (v.on ? shopApi.wishlistAdd(v.id) : shopApi.wishlistRemove(v.id)),
    onMutate: async (v) => {
      await qc.cancelQueries({ queryKey: KEY });
      const prev = qc.getQueryData<string[]>(KEY) ?? [];
      qc.setQueryData(KEY, v.on ? [...prev, v.id] : prev.filter((x) => x !== v.id));
      return { prev };
    },
    onError: (e, _v, ctx) => {
      qc.setQueryData(KEY, ctx?.prev ?? []);
      toast.push({ tone: "error", title: getErrorMessage(e) });
    },
    onSettled: () => {
      qc.invalidateQueries({ queryKey: KEY });
      qc.invalidateQueries({ queryKey: ["shop-wishlist"] });
    },
  });
  // A visitor's tap on a heart is remembered through sign-in, then saved as soon as they are back signed in.
  useEffect(() => {
    if (!isCustomer) return;
    const id = sessionStorage.getItem(PENDING);
    if (!id) return;
    sessionStorage.removeItem(PENDING);
    if (!ids.includes(id)) {
      mutate.mutate({ id, on: true });
      toast.push({ tone: "success", title: "Saved to your wishlist" });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isCustomer]);
  const toggle = useCallback(
    (id: string) => {
      if (!isCustomer) {
        sessionStorage.setItem(PENDING, id);
        navigate("/login", { state: { from: { pathname: location.pathname, search: location.search }, notice: "Sign in to save products to your wishlist." } });
        return;
      }
      mutate.mutate({ id, on: !ids.includes(id) });
    },
    [isCustomer, ids, mutate, navigate, location],
  );
  return { ids, has: (id: string) => ids.includes(id), toggle };
}
