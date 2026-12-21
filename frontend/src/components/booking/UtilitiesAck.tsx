import { useId } from "react";

/**
 * The one promise the customer must make before booking: the captain finds a tap and a power socket at the location.
 * A wasted trip costs both sides, so the box is required (the Book button stays inert until it is ticked).
 *
 * Only "Electricity" and "Water" are marked (underline + soft highlight); everything else is plain black. No blue.
 * It replaces the old amber notice on this page — one block, one message. A waterless-only visit never shows it
 * (see lib/waterNotice.ts).
 */
export function UtilitiesAck({
  checked,
  onChange,
  showError,
  className = "",
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  /** True after a Book attempt without the tick. */
  showError: boolean;
  className?: string;
}) {
  const id = useId();
  const errorId = `${id}-error`;
  const mark = "rounded-[3px] bg-[#FFF3B0] px-0.5 font-semibold text-[#0E1A33] underline decoration-[#0E1A33] decoration-1 underline-offset-[3px]";
  return (
    <div data-utilities-ack className={className}>
      <label
        htmlFor={id}
        className={`flex min-h-[44px] cursor-pointer items-start gap-3 rounded-[14px] border p-3 ${showError && !checked ? "border-[var(--color-error)] bg-[#FFF5F5]" : "border-[#E4E9F1] bg-[#FAFBFD]"}`}
      >
        <input
          id={id}
          type="checkbox"
          required
          aria-required="true"
          aria-invalid={showError && !checked}
          aria-describedby={showError && !checked ? errorId : undefined}
          checked={checked}
          onChange={(e) => onChange(e.target.checked)}
          className="mt-0.5 h-5 w-5 shrink-0 cursor-pointer accent-[#0E1A33]"
        />
        <span className="text-[14px] leading-snug text-[#0E1A33]">
          I agree that I will provide <mark className={mark}>Electricity</mark> &amp; <mark className={mark}>Water</mark> from my side.
        </span>
      </label>
      <p className="mt-1.5 px-1 text-[12px] leading-snug text-[#5F6878]">
        I accept Terms &amp; Conditions.{" "}
        <a href="/terms" target="_blank" rel="noopener noreferrer" className="font-semibold text-[#0E1A33] underline underline-offset-2">
          Read More
        </a>
      </p>
      {showError && !checked && (
        <p id={errorId} role="alert" className="mt-1 px-1 text-[12px] font-semibold text-[var(--color-error)]">
          Please Tick To Continue
        </p>
      )}
    </div>
  );
}
