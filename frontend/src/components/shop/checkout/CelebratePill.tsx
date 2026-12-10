import { useEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import type { LucideIcon } from "lucide-react";
import "./celebrate.css";

/** A short good-news notice at the top of the screen: it settles, throws a few sparks and leaves by itself. */
export function CelebratePill({ icon: Icon, children, onDone }: { icon: LucideIcon; children: ReactNode; onDone: () => void }) {
  const done = useRef(onDone);
  done.current = onDone;
  useEffect(() => {
    const t = window.setTimeout(() => done.current(), 2600);
    return () => window.clearTimeout(t);
  }, []);
  return createPortal(
    <div className="pointer-events-none fixed inset-x-0 top-20 z-[85] flex justify-center px-4" role="status">
      <p className="celebrate-pill relative flex items-center gap-2 rounded-full bg-[#15803D] px-5 py-3 text-center text-[14.5px] font-bold text-white shadow-[0_12px_30px_-8px_rgba(21,128,61,0.55)]">
        <Icon className="celebrate-icon h-5 w-5 shrink-0" aria-hidden="true" />
        {children}
        {[...Array(8)].map((_, i) => <span key={i} aria-hidden="true" className="celebrate-spark" style={{ "--turn": `${i * 45}deg` } as React.CSSProperties} />)}
      </p>
    </div>,
    document.body,
  );
}
