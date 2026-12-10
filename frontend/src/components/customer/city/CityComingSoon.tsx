import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, CircleCheck, Rocket } from "lucide-react";
import { useAuth } from "../../../context/AuthContext";
import { coverageLeadPublicApi } from "../../../api/catalog";
import { getErrorMessage } from "../../../lib/api-client";
import { btn, card } from "../ui";
import { CityPicker } from "./CityPicker";
import "../../shop/shop.css";

/** The city has no washes yet: note the customer's interest and say something cheerful. */
export function CityComingSoon({ city, onBack }: { city: string; onBack: () => void }) {
  const { user } = useAuth();
  const [changing, setChanging] = useState(false);
  const known = (user?.phone ?? "").replace(/\D/g, "").slice(-10);
  const [phone, setPhone] = useState(known);
  const [to, setTo] = useState(known.length === 10 ? known : ""); // the number the request goes in with
  // A query rather than a mutation: it is sent exactly once per city and number, however often the screen is shown.
  const send = useQuery({
    queryKey: ["city-request", city, to],
    queryFn: async () => {
      await coverageLeadPublicApi.capture({ name: user?.full_name || "Customer", phone: to, pincode: "", city_area: city, service_interest: "Asked to book from the app" });
      return true;
    },
    enabled: to.length === 10,
    staleTime: Infinity,
    gcTime: 30 * 60_000,
    retry: false,
    refetchOnWindowFocus: false,
  });

  return (
    <div className="mx-auto max-w-md">
      <button type="button" aria-label="Back" onClick={onBack} className="-ml-2 flex h-10 w-10 items-center justify-center rounded-full text-[#0E1A33] hover:bg-[#EEF3FA]"><ArrowLeft className="h-5 w-5" /></button>
      <div className={`${card} mt-2 px-6 py-8 text-center`}>
        <span className="shop-pop mx-auto flex h-16 w-16 items-center justify-center rounded-full bg-[#FFF4CC] text-[#0E1A33]"><Rocket className="h-8 w-8" aria-hidden="true" /></span>
        <h1 className="mt-4 font-display text-[22px] font-bold leading-tight text-[#0E1A33]">We're Coming To {city} Soon! 🎉</h1>
        <p className="mt-2 text-sm text-[#5F6878]">We're expanding, and doorstep washes are on the way to your city.</p>
        <div className="mt-4" aria-live="polite">
          {send.data ? (
            <p className="flex items-center justify-center gap-2 rounded-xl bg-[#F1FAF4] px-3 py-3 text-sm font-semibold text-[#1E7B3C]"><CircleCheck className="h-5 w-5 shrink-0" aria-hidden="true" />Request sent. We'll message you when we start.</p>
          ) : send.isFetching ? (
            <p className="text-sm text-[#5F6878]">Sending your request...</p>
          ) : (
            <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); if (phone.length !== 10) return; if (phone === to) void send.refetch(); else setTo(phone); }}>
              {send.isError && <p className="text-sm text-[#C62828]">{getErrorMessage(send.error)}</p>}
              <input aria-label="Mobile number" inputMode="numeric" value={phone} onChange={(e) => setPhone(e.target.value.replace(/\D/g, "").slice(0, 10))} placeholder="Your 10-digit mobile number" className="h-11 w-full rounded-xl border border-[#D5DDEA] px-3.5 text-center text-sm outline-none focus:border-[#0A66F0]" />
              <button type="submit" disabled={phone.length !== 10} className={btn("primary", "md", "w-full")}>Notify Me</button>
            </form>
          )}
        </div>
        <Link to="/products" className={btn("outline", "md", "mt-4 w-full")}>Shop Car Care Products</Link>
        <button type="button" onClick={() => setChanging(true)} className="mt-3 min-h-9 text-sm font-semibold text-[#0A66F0] hover:underline">Change City</button>
      </div>
      {changing && <CityPicker open onClose={() => setChanging(false)} />}
    </div>
  );
}
