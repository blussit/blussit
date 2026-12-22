import { useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { useAuth } from "../../context/AuthContext";

const read = (key: string): boolean | null => {
  try {
    const v = localStorage.getItem(key);
    return v == null ? null : v === "1";
  } catch {
    return null;
  }
};

/**
 * A closed-by-default dropdown for "reference" panels (Earned vs Money Received, how profit is built): there when something looks
 * off, out of the way otherwise. The body is mounted only while open, so a folded panel costs no request. The open state is
 * remembered per person on this browser.
 */
export function Fold({
  title,
  summary,
  storageKey,
  children,
  defaultOpen = false,
}: {
  title: string;
  /** One line that stays visible while folded (the headline numbers). */
  summary?: ReactNode;
  storageKey?: string;
  children: ReactNode;
  defaultOpen?: boolean;
}) {
  const { user } = useAuth();
  const key = storageKey ? `blussit_fold_${storageKey}_${user?.id ?? "x"}` : null;
  const [open, setOpen] = useState<boolean>(() => (key ? read(key) : null) ?? defaultOpen);
  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (key) {
      try {
        localStorage.setItem(key, next ? "1" : "0");
      } catch {
        /* private mode — it just isn't remembered */
      }
    }
  };
  return (
    <section className="rounded-2xl border border-[#E4E9F1] bg-white">
      <button type="button" onClick={toggle} aria-expanded={open} className="flex w-full items-center justify-between gap-3 px-4 py-3.5 text-left sm:px-5">
        <span className="min-w-0">
          <span className="block text-sm font-bold text-[#0E1A33]">{title}</span>
          {summary && <span className="mt-0.5 block text-xs text-[#5F6878]">{summary}</span>}
        </span>
        <ChevronDown className={`h-4 w-4 shrink-0 text-[#5F6878] transition-transform duration-200 ${open ? "rotate-180" : ""}`} aria-hidden />
      </button>
      {open && <div className="border-t border-[#EEF2F7] px-3 py-3 sm:px-4">{children}</div>}
    </section>
  );
}
