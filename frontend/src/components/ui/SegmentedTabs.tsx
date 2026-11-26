import { cn } from "../../lib/cn";

/**
 * The one "pill in a box" switcher (page sections, status filters, periods).
 * Selected = light tint + dark ring (never a solid fill — see the selection
 * rule), 44px tall on touch, a soft press tint on every tab.
 */
export function SegmentedTabs<T extends string>({
  tabs,
  value,
  onChange,
  label,
  className,
}: {
  tabs: readonly { key: T; label: string }[];
  value: T;
  onChange: (key: T) => void;
  /** Accessible name of the group. */
  label: string;
  className?: string;
}) {
  return (
    <div
      role="tablist"
      aria-label={label}
      className={cn("inline-flex max-w-full gap-1 overflow-x-auto rounded-[12px] border border-[var(--color-card-border)] bg-white p-1", className)}
    >
      {tabs.map((t) => {
        const on = value === t.key;
        return (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={on}
            onClick={() => onChange(t.key)}
            className={cn(
              "min-h-11 shrink-0 whitespace-nowrap rounded-[9px] px-3.5 text-sm font-medium transition-colors active:scale-[0.98] sm:min-h-9",
              on
                ? "bg-[var(--color-primary-light)] text-[var(--ui-ink,#0E1A33)] ring-1 ring-[var(--ui-ink,#0E1A33)]"
                : "text-[var(--ui-muted,#5F6878)] hover:bg-[var(--ui-row-hover,#F7F9FC)] hover:text-[var(--ui-ink,#0E1A33)] active:bg-[var(--ui-icon-bg,#EEF3FA)]",
            )}
          >
            {t.label}
          </button>
        );
      })}
    </div>
  );
}
