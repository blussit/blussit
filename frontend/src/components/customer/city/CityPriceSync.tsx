import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useAuth } from "../../../context/AuthContext";
import { getPriceCity, setPriceCity } from "../../../lib/city";
import { useCity } from "./useCity";

/**
 * Decides whose prices the website asks for: the chosen city when we wash there; the only served city when nothing is
 * chosen; otherwise the primary prices. Staff always work on primary prices (they pick a center when booking).
 */
export function CityPriceSync() {
  const { user } = useAuth();
  const { city, served, ready, same } = useCity();
  const client = useQueryClient();
  const staff = !!user && user.role !== "customer";
  useEffect(() => {
    if (!ready) return;
    const chosen = served.find((s) => same(s, city));
    const next = staff ? "" : chosen ?? (!city && served.length === 1 ? served[0] : "");
    if (next === getPriceCity()) return;
    setPriceCity(next);
    void client.invalidateQueries({ predicate: (q) => /service|combo/i.test(String(q.queryKey[0])) });
  }, [ready, served, city, staff, same, client]);
  return null;
}
