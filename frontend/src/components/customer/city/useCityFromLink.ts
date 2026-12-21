import { useEffect, useRef } from "react";
import { useSearchParams } from "react-router-dom";
import { useAuth } from "../../../context/AuthContext";
import { useCity } from "./useCity";

/**
 * "/book?city=Delhi" (the button on a city's page): choose that city before the booking flow asks, so the visitor lands
 * on that city's prices and time slots without a city question. Only a name on the served-city list is accepted. A
 * visitor's own choice is replaced by the link; a signed-in customer's saved city is theirs and is never changed by a
 * link, and staff choose a center themselves.
 */
export function useCityFromLink() {
  const [params] = useSearchParams();
  const { user } = useAuth();
  const { city, served, ready, same, save } = useCity();
  const wanted = params.get("city")?.trim() ?? "";
  const handled = useRef("");
  useEffect(() => {
    if (!wanted || !ready || handled.current === wanted) return;
    handled.current = wanted;
    const match = served.find((s) => same(s, wanted));
    if (!match || same(match, city)) return;
    if (user && (user.role !== "customer" || user.preferred_city)) return;
    save.mutate(match);
  }, [wanted, ready, served, city, same, save, user]);
}
