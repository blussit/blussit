import { useSyncExternalStore } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useAuth } from "../../../context/AuthContext";
import { useToast } from "../../../context/ToastContext";
import { serviceCenterApi } from "../../../api/catalog";
import { userApi } from "../../../api/profile";
import { getErrorMessage } from "../../../lib/api-client";
import { getLocalCity, markCityPicked, setLocalCity, subscribeCity } from "../../../lib/city";

const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

/** The chosen city (a customer's profile, else this browser) and the cities washes are offered in. */
export function useCity() {
  const { user, refreshUser } = useAuth();
  const toast = useToast();
  const served = useQuery({ queryKey: ["served-cities"], queryFn: serviceCenterApi.publicCities, staleTime: 10 * 60_000 });
  const customer = user?.role === "customer";
  const local = useSyncExternalStore(subscribeCity, getLocalCity, () => "");
  const save = useMutation({
    mutationFn: async (city: string) => {
      markCityPicked();
      if (!customer) return setLocalCity(city);
      await userApi.updateProfile({ preferred_city: city });
      await refreshUser();
    },
    onError: (e) => toast.push({ tone: "error", title: "Couldn't save your city", message: getErrorMessage(e) }),
  });
  const list = served.data ?? [];
  return {
    // A customer's pick shows at once, even while it saves on a slow connection; a failed save puts the old city back.
    city: (customer ? (save.isPending ? save.variables : user?.preferred_city?.trim()) : local) ?? "",
    served: list,
    /** The list has arrived (or failed): decide only then, so the booking form never flashes before "coming soon". */
    ready: served.isFetched,
    /** Unknown (list not loaded) counts as served: a slow connection must never block a booking. */
    isServed: (name: string) => !list.length || list.some((c) => same(c, name)),
    same,
    save,
  };
}
