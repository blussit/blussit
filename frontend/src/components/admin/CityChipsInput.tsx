import { useState } from "react";
import { X } from "lucide-react";
import { FIELD_HINT, FIELD_LABEL, fieldBox } from "../ui/fieldStyles";
import { toTitle } from "../../lib/titleCase";
import { cityKey } from "./city/cityPrices";

/**
 * A list of city names as chips: type a name, press Enter or comma to add it, tap a chip's × to remove it.
 * Duplicates (by city key) are ignored. Used for "Cities Covered" on a service center.
 */
export function CityChipsInput({
  label,
  value,
  onChange,
  hint,
  placeholder = "Add A City",
  suggestion,
}: {
  label: string;
  value: string[];
  onChange: (next: string[]) => void;
  hint?: string;
  placeholder?: string;
  /** The center's own city: when the list is in use and it isn't in it, customers can't pick it — offer a one-tap add. */
  suggestion?: string;
}) {
  const [draft, setDraft] = useState("");
  const add = (raw: string) => {
    const name = raw.replace(/\s+/g, " ").trim();
    if (name.length < 2) return;
    if (value.some((v) => cityKey(v) === cityKey(name))) return setDraft("");
    onChange([...value, toTitle(name)]);
    setDraft("");
  };
  const own = (suggestion || "").replace(/\s+/g, " ").trim();
  const ownMissing = own.length >= 2 && value.length > 0 && !value.some((v) => cityKey(v) === cityKey(own));
  return (
    <div className="w-full">
      <label className={FIELD_LABEL}>{label}</label>
      {value.length > 0 && (
        <div className="mb-2 flex flex-wrap gap-1.5">
          {value.map((city) => (
            <span key={city} className="inline-flex items-center gap-1 rounded-full border border-[#E4E9F1] bg-[#F5F7FA] py-1 pl-3 pr-1.5 text-xs font-medium text-[#0E1A33]">
              {city}
              <button
                type="button"
                aria-label={`Remove ${city}`}
                onClick={() => onChange(value.filter((v) => v !== city))}
                className="flex h-5 w-5 items-center justify-center rounded-full text-[#5F6878] hover:bg-[#E4E9F1]"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}
        </div>
      )}
      <input
        value={draft}
        placeholder={placeholder}
        onChange={(e) => {
          const text = e.target.value;
          if (text.includes(",")) {
            text.split(",").forEach(add);
            return;
          }
          setDraft(text);
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            add(draft);
          } else if (e.key === "Backspace" && !draft && value.length) {
            onChange(value.slice(0, -1));
          }
        }}
        onBlur={() => add(draft)}
        className={fieldBox({})}
      />
      {hint && <p className={FIELD_HINT}>{hint}</p>}
      {ownMissing && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => onChange([...value, toTitle(own)])}
            className="inline-flex items-center rounded-full border border-dashed border-[#E4E9F1] bg-white px-3 py-1 text-xs font-medium text-[#0E1A33] transition hover:bg-[#F5F7FA]"
          >
            Add “{toTitle(own)}” As A Customer City
          </button>
          <span className="text-xs text-[#5F6878]">Customers only see the cities listed here.</span>
        </div>
      )}
    </div>
  );
}
