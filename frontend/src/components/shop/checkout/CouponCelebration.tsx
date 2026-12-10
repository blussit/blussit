import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { INR } from "../../public/landing/shared";
import { MUTED, NAVY, SERIF } from "../tokens";
import "./couponCelebration.css";

const COLOURS = ["#F5B800", "#E8C766", "#15803D", "#0A66F0", "#F5B800"];
// Spread by arithmetic rather than chance, so the fall looks the same each time and never bunches up.
const SPARKLES = Array.from({ length: 36 }, (_, i) => ({
  left: (i * 37) % 100,
  size: 8 + ((i * 7) % 11),
  delay: ((i * 13) % 20) / 25,
  time: 1.5 + ((i * 11) % 10) / 12,
  drift: ((i * 29) % 80) - 40,
  turn: i % 2 ? 220 : -180,
  colour: COLOURS[i % COLOURS.length],
}));

/** Sparkles drop once and the saving is said plainly. Done (or Escape, or a tap outside) closes it. */
export function CouponCelebration({ code, saved, onDone }: { code: string; saved: number; onDone: () => void }) {
  const done = useRef<HTMLButtonElement>(null);
  const close = useRef(onDone);
  close.current = onDone;
  useEffect(() => {
    done.current?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close.current();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  return createPortal(
    <div className="fixed inset-0 z-[90] flex items-center justify-center overflow-hidden bg-[#0E1A33]/45 px-6" onClick={onDone}>
      {SPARKLES.map((s, i) => (
        <svg key={i} aria-hidden="true" viewBox="0 0 24 24" className="coupon-sparkle" style={{ left: `${s.left}%`, width: s.size, height: s.size, fill: s.colour, animationDelay: `${s.delay}s`, animationDuration: `${s.time}s`, "--drift": `${s.drift}px`, "--turn": `${s.turn}deg` } as React.CSSProperties}>
          <path d="M12 0c1 7 5 11 12 12-7 1-11 5-12 12-1-7-5-11-12-12C7 11 11 7 12 0Z" />
        </svg>
      ))}
      <div role="dialog" aria-modal="true" aria-labelledby="coupon-saved" className="coupon-card relative w-full max-w-[300px] rounded-[24px] bg-white px-6 pb-5 pt-7 text-center" style={{ color: NAVY }} onClick={(e) => e.stopPropagation()}>
        <p id="coupon-saved" className="text-[30px] font-bold leading-tight" style={{ fontFamily: SERIF }}>{INR(saved)} Saved</p>
        <p className="mt-1 text-[14px]" style={{ color: MUTED }}><b className="font-mono tracking-wide" style={{ color: NAVY }}>{code}</b> is applied to your order</p>
        <button ref={done} type="button" onClick={onDone} className="btn-gold mt-5 h-11 w-full rounded-xl text-[15px] font-bold" style={{ color: NAVY }}>Done</button>
      </div>
    </div>,
    document.body,
  );
}
