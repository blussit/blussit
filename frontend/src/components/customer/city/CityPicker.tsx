import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Check, CircleCheck, MapPin } from "lucide-react";
import { Modal } from "../../ui";
import { shopApi } from "../../../api/shop";
import { coverageLeadPublicApi } from "../../../api/catalog";
import { useAuth } from "../../../context/AuthContext";
import { getErrorMessage } from "../../../lib/api-client";
import { INDIAN_STATES } from "../../../lib/indianStates";
import { useCity } from "./useCity";

const tidy = (s: string) => s.trim().replace(/\s+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());

/** Where parcels go, said from the shop's own delivery setting, so the note never promises what checkout would refuse. */
function useProductReach() {
  const { data } = useQuery({ queryKey: ["shop-settings-public"], queryFn: shopApi.settings, staleTime: 120_000 });
  const states = data?.delivery_states;
  if (!states) return "";
  if (states.length === 0 || states.length >= INDIAN_STATES.length) return "Products ship across India.";
  return states.length === 1 ? `Products ship within ${states[0]}.` : "Products ship to selected states.";
}

/** "Which city are you in?" - only the cities with washes. Someone elsewhere can name their city: it goes to the admin's
 *  coverage requests and the header stays as it was. */
export function CityPicker({ open, onClose, onPicked }: { open: boolean; onClose: () => void; onPicked?: (city: string) => void }) {
  const { city, served, ready, same, save } = useCity();
  const reach = useProductReach();
  const [other, setOther] = useState(false);
  const [typed, setTyped] = useState("");
  const { user } = useAuth();
  const known = (user?.phone ?? "").replace(/\D/g, "").slice(-10);
  const [phone, setPhone] = useState("");
  const number = known.length === 10 ? known : phone;
  const ask = useMutation({
    mutationFn: (wanted: string) => coverageLeadPublicApi.capture({ name: user?.full_name || "Website visitor", phone: number, pincode: "", city_area: wanted, service_interest: "Wants washes in their city" }),
  });
  // With `onPicked` the caller decides what happens next; otherwise choosing a city just closes the box.
  const pick = (name: string) => save.mutate(name, { onSuccess: () => { if (onPicked) onPicked(name); else onClose(); } });
  const clean = tidy(typed);
  const valid = /^[A-Za-z][A-Za-z .'()-]{1,59}$/.test(clean);
  return (
    <Modal open={open} onClose={onClose} title="Choose Your City" maxWidth="max-w-sm">
      <div className="space-y-3">
        {!ready ? (
          <div className="h-11 animate-pulse rounded-xl bg-[#EEF3FA]" role="status" aria-label="Loading cities" />
        ) : served.length ? (
          <div className="grid grid-cols-2 gap-2">
            {served.map((name) => {
              const on = !!city && same(city, name);
              return (
                <button key={name} type="button" disabled={save.isPending} onClick={() => pick(name)} aria-pressed={on} className={`flex h-11 items-center justify-center gap-1.5 rounded-xl border-2 px-3 text-sm font-semibold text-[#0E1A33] disabled:opacity-60 ${on ? "border-[#0E1A33] bg-[#E8F0FE]" : "border-[#E4E9F1] bg-white hover:bg-[#F5F8FC]"}`}>
                  {on ? <Check className="h-4 w-4" strokeWidth={3} aria-hidden="true" /> : <MapPin className="h-4 w-4 text-[#0A66F0]" aria-hidden="true" />}
                  <span className="truncate">{name}</span>
                </button>
              );
            })}
          </div>
        ) : (
          <p className="text-sm text-[#5F6878]">Couldn't load our cities. Check your connection.</p>
        )}

        {ask.isSuccess ? (
          <div className="rounded-xl border border-[#CBEBD6] bg-[#F1FAF4] p-3.5" role="status">
            <p className="flex items-start gap-2 text-sm font-semibold text-[#1E7B3C]"><CircleCheck className="mt-px h-5 w-5 shrink-0" aria-hidden="true" />We're expanding and coming to your city soon!</p>
            <button type="button" onClick={onClose} className="mt-3 h-9 w-full rounded-lg border border-[#CBEBD6] bg-white text-sm font-semibold text-[#1E7B3C]">Done</button>
          </div>
        ) : other ? (
          <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); if (valid && number.length === 10) ask.mutate(clean); }}>
            <input autoFocus aria-label="Your city" value={typed} onChange={(e) => setTyped(e.target.value)} maxLength={60} placeholder="Your city name" autoComplete="address-level2" className="h-10 w-full rounded-xl border border-[#D5DDEA] bg-white px-3 text-sm outline-none focus:border-[#0A66F0]" />
            {known.length !== 10 && <input aria-label="Your mobile number" inputMode="numeric" value={phone} onChange={(e) => setPhone(e.target.value.replace(/\D/g, "").slice(0, 10))} placeholder="Your 10-digit mobile number" className="h-10 w-full rounded-xl border border-[#D5DDEA] bg-white px-3 text-sm outline-none focus:border-[#0A66F0]" />}
            {ask.isError && <p className="text-[13px] text-[#C62828]" role="alert">{getErrorMessage(ask.error)}</p>}
            <button type="submit" disabled={!valid || number.length !== 10 || ask.isPending} className="h-10 w-full rounded-xl bg-[#0E1A33] text-sm font-semibold text-white disabled:opacity-40">{ask.isPending ? "Sending" : "Send Request"}</button>
          </form>
        ) : (
          <button type="button" onClick={() => setOther(true)} className="min-h-8 text-[13px] font-semibold text-[#0A66F0] hover:underline">My City Isn't Listed</button>
        )}

        <p className="rounded-lg bg-[#F5F8FC] px-3 py-2 text-[12.5px] leading-snug text-[#5F6878]">Washes are city-specific. {reach}</p>
      </div>
    </Modal>
  );
}
