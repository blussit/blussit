import { useState } from "react";
import { Check, MapPin } from "lucide-react";
import { Modal } from "../../ui";
import { useCity } from "./useCity";

const OTHERS = ["Bhopal", "Ujjain", "Gwalior", "Jabalpur", "Mumbai", "Pune", "Nagpur", "Ahmedabad", "Surat", "Delhi", "Jaipur", "Lucknow", "Bengaluru", "Hyderabad", "Chennai", "Kolkata"];
const tidy = (s: string) => s.trim().replace(/\s+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());

/** "Which city are you in?" - cities with washes first, then others (and any city typed in). */
export function CityPicker({ open, onClose, onPicked }: { open: boolean; onClose: () => void; onPicked?: (city: string) => void }) {
  const { city, served, same, save } = useCity();
  const [typed, setTyped] = useState("");
  // With `onPicked` the caller decides what happens next; otherwise choosing a city just closes the box.
  const pick = (name: string) => save.mutate(name, { onSuccess: () => { setTyped(""); if (onPicked) onPicked(name); else onClose(); } });
  const chip = (name: string) => {
    const on = !!city && same(city, name);
    return (
      <button key={name} type="button" disabled={save.isPending} onClick={() => pick(name)} aria-pressed={on} className={`flex h-10 items-center justify-center gap-1.5 rounded-xl border-2 px-3 text-[13.5px] font-semibold text-[#0E1A33] disabled:opacity-60 ${on ? "border-[#0E1A33] bg-[#E8F0FE]" : "border-[#E4E9F1] bg-white hover:bg-[#F5F8FC]"}`}>
        {on && <Check className="h-3.5 w-3.5" strokeWidth={3} aria-hidden="true" />}
        <span className="truncate">{name}</span>
      </button>
    );
  };
  const clean = tidy(typed);
  const valid = /^[A-Za-z][A-Za-z .'()-]{1,59}$/.test(clean);
  return (
    <Modal open={open} onClose={onClose} title="Choose Your City" maxWidth="max-w-md">
      <div className="space-y-4">
        {served.length > 0 && (
          <section aria-label="Cities with washes">
            <p className="mb-2 flex items-center gap-1.5 text-[13px] font-semibold text-[#1E7B3C]"><MapPin className="h-4 w-4" aria-hidden="true" />We Wash Here</p>
            <div className="grid grid-cols-2 gap-2">{served.map(chip)}</div>
          </section>
        )}
        <section aria-label="Other cities">
          <p className="mb-2 text-[13px] font-semibold text-[#5F6878]">Other Cities</p>
          <div className="grid grid-cols-3 gap-2">{OTHERS.filter((o) => !served.some((s) => same(s, o))).slice(0, 12).map(chip)}</div>
        </section>
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (valid) pick(clean); }}>
          <input aria-label="Type your city" value={typed} onChange={(e) => setTyped(e.target.value)} maxLength={60} placeholder="Or type your city" autoComplete="address-level2" className="h-11 min-w-0 flex-1 rounded-xl border border-[#D5DDEA] bg-white px-3.5 text-sm outline-none focus:border-[#0A66F0]" />
          <button type="submit" disabled={!valid || save.isPending} className="h-11 rounded-xl bg-[#0E1A33] px-4 text-sm font-semibold text-white disabled:opacity-40">Select</button>
        </form>
      </div>
    </Modal>
  );
}
