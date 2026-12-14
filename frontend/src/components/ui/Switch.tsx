import { cn } from "../../lib/cn";

/**
 * The one on/off track and knob. Every switch in the app draws this inside its
 * own <button role="switch">, so none can drift: the knob is pinned with
 * `left-0.5` (without it, a button's centred text put the knob's start point in
 * the middle of the track and "on" pushed it outside).
 */
export function SwitchTrack({ checked, size = "md" }: { checked: boolean; size?: "sm" | "md" }) {
  const sm = size === "sm";
  return (
    <span aria-hidden className={cn("relative inline-block shrink-0 rounded-full transition-colors", sm ? "h-5 w-9" : "h-6 w-11", checked ? "bg-[var(--ui-accent,#0A66F0)]" : "bg-gray-300")}>
      <span
        className={cn(
          "absolute left-0.5 top-0.5 rounded-full bg-white shadow transition-transform",
          sm ? "h-4 w-4" : "h-5 w-5",
          checked ? (sm ? "translate-x-4" : "translate-x-5") : "translate-x-0"
        )}
      />
    </span>
  );
}

/**
 * A labelled on/off row. Same selection language as the booking cards:
 * light tint + black border when on, plain white when off; the track is
 * the brand gold.
 */
export function Switch({
  checked,
  onChange,
  label,
  description,
  disabled = false,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  description?: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(
        "flex w-full items-center justify-between gap-4 rounded-xl border-2 p-3 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-60",
        checked ? "border-[var(--ui-hover-line,#0A66F0)] bg-[var(--ui-tint,#E8F0FE)]" : "border-gray-200 bg-white hover:border-gray-400"
      )}
    >
      <span className="min-w-0">
        <span className="block text-sm font-semibold text-[var(--ui-ink,#0E1A33)]">{label}</span>
        {description && <span className="block text-xs text-gray-500">{description}</span>}
      </span>
      <SwitchTrack checked={checked} />
    </button>
  );
}
