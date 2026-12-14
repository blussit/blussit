import { Children, useState, type ReactNode } from "react";
import { Search, SlidersHorizontal } from "lucide-react";

/**
 * Every list's filters, one shape. On a phone only the search box and a "Filters" button show; the fields open below on
 * demand, two to a row. From `sm` up there is room, so they sit in one line.
 */
export function Filters({
  search,
  onSearch,
  placeholder = "Search",
  active = 0,
  onClear,
  children,
  className = "",
}: {
  search?: string;
  onSearch?: (value: string) => void;
  placeholder?: string;
  /** How many of the fields are narrowing the list right now (the search box doesn't count). */
  active?: number;
  onClear?: () => void;
  children?: ReactNode;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const fields = Children.toArray(children);
  return (
    <div className={`flex flex-wrap items-end gap-2 sm:gap-3 ${className}`}>
      {onSearch && (
        <label className="relative block min-w-0 flex-1 sm:min-w-[220px] sm:max-w-sm">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#9AA3B2]" aria-hidden="true" />
          <input
            type="search"
            value={search ?? ""}
            onChange={(e) => onSearch(e.target.value)}
            placeholder={placeholder}
            aria-label={placeholder}
            autoComplete="off"
            className="h-11 w-full rounded-xl border border-[#E4E9F1] bg-white pl-9 pr-3 text-sm text-[#0E1A33] outline-none placeholder:text-[#9AA3B2] focus:border-[#0A66F0]"
          />
        </label>
      )}
      {!!fields.length && (
        <>
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            className={`flex h-11 shrink-0 items-center gap-2 rounded-xl border px-3.5 text-sm font-semibold sm:hidden ${open || active ? "border-[#0A66F0] bg-[#F3F7FF] text-[#0A66F0]" : "border-[#E4E9F1] bg-white text-[#0E1A33]"}`}
          >
            <SlidersHorizontal className="h-4 w-4" aria-hidden="true" />
            Filters
            {active > 0 && <span className="flex h-5 min-w-5 items-center justify-center rounded-full bg-[#0A66F0] px-1 text-[11px] font-bold text-white">{active}</span>}
          </button>
          <div className={`${open ? "grid w-full grid-cols-2 gap-3 rounded-2xl border border-[#E4E9F1] bg-[#F7F9FC] p-3" : "hidden"} sm:contents`}>
            {fields.map((field, i) => (
              <div key={i} className="min-w-0 sm:w-44">
                {field}
              </div>
            ))}
          </div>
        </>
      )}
      {active > 0 && onClear && (
        <button type="button" onClick={onClear} className={`h-11 px-1 text-[13px] font-semibold text-[#0A66F0] hover:underline ${open ? "" : "hidden sm:block"}`}>
          Clear Filters
        </button>
      )}
    </div>
  );
}
