import { useState } from "react";
import { Building2 } from "lucide-react";
import { CityPicker } from "./CityPicker";
import { useCity } from "./useCity";

/** Header button: the city's first three letters, tap to change. */
export function CityButton() {
  const { city } = useCity();
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} aria-label={city ? `City: ${city}. Change city` : "Choose your city"} className="flex h-10 items-center gap-1.5 rounded-full border border-[#E4E9F1] px-3 text-[13px] font-bold text-[#0E1A33] transition-colors hover:bg-[#EEF3FA]">
        <Building2 className="h-4 w-4 text-[#0A66F0]" aria-hidden="true" />
        {city ? city.slice(0, 3).toUpperCase() : "City"}
      </button>
      {open && <CityPicker open onClose={() => setOpen(false)} />}
    </>
  );
}
