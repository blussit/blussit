import { useLayoutEffect, useRef, type ReactNode } from "react";
import { useLocation } from "react-router-dom";

/**
 * A short fade (`.page-enter` in index.css) each time the route changes. The animation is
 * restarted in place instead of re-keying the wrapper, so the page underneath is never
 * remounted — local state, scroll position and focus behave exactly as before.
 */
export function PageTransition({ children }: { children: ReactNode }) {
  const { pathname } = useLocation();
  const ref = useRef<HTMLDivElement>(null);
  const first = useRef(true);
  useLayoutEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    const el = ref.current;
    if (!el) return;
    el.classList.remove("page-enter");
    void el.offsetWidth; // reflow so the animation starts over
    el.classList.add("page-enter");
  }, [pathname]);
  return (
    <div ref={ref} className="page-enter">
      {children}
    </div>
  );
}
