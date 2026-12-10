import { useMutation, useQuery } from "@tanstack/react-query";
import { useAuth } from "../../../context/AuthContext";
import { useToast } from "../../../context/ToastContext";
import { serviceCenterApi } from "../../../api/catalog";
import { userApi } from "../../../api/profile";
import { getErrorMessage } from "../../../lib/api-client";

const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

/** The customer's chosen city (saved on their profile) and the cities washes are offered in. */
export function useCity() {
  const { user, refreshUser } = useAuth();
  const toast = useToast();
  const served = useQuery({ queryKey: ["served-cities"], queryFn: serviceCenterApi.cities, staleTime: 10 * 60_000 });
  const save = useMutation({
    mutationFn: async (city: string) => {
      await userApi.updateProfile({ preferred_city: city });
      await refreshUser();
    },
    onError: (e) => toast.push({ tone: "error", title: "Couldn't save your city", message: getErrorMessage(e) }),
  });
  const list = served.data ?? [];
  return {
    city: user?.preferred_city?.trim() ?? "",
    served: list,
    /** The list has arrived (or failed): decide only then, so the booking form never flashes before "coming soon". */
    ready: served.isFetched,
    /** Unknown (list not loaded) counts as served: a slow connection must never block a booking. */
    isServed: (name: string) => !list.length || list.some((c) => same(c, name)),
    same,
    save,
  };
}
