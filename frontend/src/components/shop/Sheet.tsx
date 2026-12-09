import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";
import { useDialogStack } from "../ui/Modal";
import { useBodyScrollLock } from "../../hooks/useBodyScrollLock";
import { SERIF } from "./tokens";

/**
 * A slide-in panel: a bottom sheet on phones, and a centred card (or a right-hand drawer with `side="right"`)
 * on larger screens. Same lightweight CSS transitions as the services popup (.inc-* in index.css):
 * transform/opacity only, started two frames after mount so the scroll-lock reflow cannot eat the opening frames.
 */
export function Sheet({ title, onClose, side, children, footer }: { title: string; onClose: () => void; side?: "right"; children: ReactNode; footer?: ReactNode }) {
  const [shown, setShown] = useState(false);
  const closing = useRef(false);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => {
    let b = 0;
    const a = requestAnimationFrame(() => {
      b = requestAnimationFrame(() => setShown(true));
    });
    return () => {
      cancelAnimationFrame(a);
      cancelAnimationFrame(b);
      window.clearTimeout(timer.current);
    };
  }, []);
  const close = useCallback(() => {
    if (closing.current) return;
    closing.current = true;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return onClose();
    setShown(false);
    timer.current = window.setTimeout(onClose, 340);
  }, [onClose]);
  useDialogStack(true, close, `sheet-${title}`);
  useBodyScrollLock(true);

  // Keyboard: move focus into the panel, keep Tab inside it, and give focus back to the button that opened it.
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    panel.current?.focus({ preventScroll: true });
    return () => opener?.focus?.({ preventScroll: true });
  }, []);
  const trap = (e: React.KeyboardEvent) => {
    if (e.key !== "Tab" || !panel.current) return;
    const items = [...panel.current.querySelectorAll<HTMLElement>('a[href],button:not([disabled]),input:not([disabled]),select,textarea,[tabindex]:not([tabindex="-1"])')].filter((el) => el.offsetParent !== null);
    if (items.length === 0) return;
    const first = items[0];
    const last = items[items.length - 1];
    const active = document.activeElement;
    if (e.shiftKey && (active === first || active === panel.current)) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && active === last) { e.preventDefault(); first.focus(); }
  };

  return createPortal(
    <div className={`inc-root${side === "right" ? " inc-root--right" : ""}${shown ? " inc-open" : ""}`} role="dialog" aria-modal="true" aria-label={title}>
      <div className="inc-bd" onClick={close} />
      <div
        ref={panel}
        tabIndex={-1}
        onKeyDown={trap}
        className="inc-sheet outline-none flex max-h-[90dvh] w-full flex-col rounded-t-[28px] bg-white shadow-[0_-18px_60px_rgba(11,21,48,0.3)] sm:max-w-md sm:rounded-[26px] sm:shadow-[0_30px_80px_rgba(11,21,48,0.35)]"
        onTransitionEnd={(e) => {
          if (closing.current && e.target === e.currentTarget && e.propertyName === "transform") onClose();
        }}
      >
        <span className="mx-auto mt-3 block h-1 w-10 shrink-0 rounded-full bg-[#D5DDEA] sm:hidden" aria-hidden="true" />
        <div className="flex shrink-0 items-center justify-between gap-3 px-5 pb-2 pt-3 sm:px-6 sm:pt-5">
          <h2 className="text-[24px] font-semibold leading-tight text-[#0E1A33]" style={{ fontFamily: SERIF }}>
            {title}
          </h2>
          <button type="button" onClick={close} aria-label="Close" className="-mr-1 flex h-9 w-9 items-center justify-center rounded-full text-[#5F6878] transition-colors hover:bg-[#F1F5FA] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#B8902B]">
            <X className="h-5 w-5" strokeWidth={2.2} />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 pb-4 sm:px-6">{children}</div>
        {footer && <div className="shrink-0 border-t border-[#EADFC0] bg-white px-5 pb-5 pt-4 sm:px-6">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}
