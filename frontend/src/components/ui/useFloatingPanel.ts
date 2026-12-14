import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from "react";

const MARGIN = 8;
const GAP = 6;

/**
 * Places a picker panel (calendar, time list) that is portalled to <body>:
 * under its field, above it when there's more room there, and always fully on
 * screen. Portalled so a modal or drawer can't clip it; the panel's real size
 * is measured, so a short phone screen never pushes it off the bottom. Follows
 * scroll and resize, and closes on an outside tap or Escape (Escape stops
 * here, so it doesn't also close the dialog behind).
 */
export function useFloatingPanel(
  open: boolean,
  close: () => void,
  anchorRef: RefObject<HTMLElement | null>,
  panelWidth: number
) {
  const panelRef = useRef<HTMLDivElement>(null);
  const [style, setStyle] = useState<CSSProperties | null>(null);

  useLayoutEffect(() => {
    if (!open) {
      setStyle(null);
      return;
    }
    const place = () => {
      const rect = anchorRef.current?.getBoundingClientRect();
      if (!rect) return;
      const vw = document.documentElement.clientWidth;
      const vh = window.innerHeight;
      const width = Math.min(panelWidth, vw - MARGIN * 2);
      const height = panelRef.current?.offsetHeight ?? 0;
      const below = vh - rect.bottom - GAP - MARGIN;
      const above = rect.top - GAP - MARGIN;
      const wanted = height && below < height && above > below ? rect.top - GAP - height : rect.bottom + GAP;
      const top = Math.max(MARGIN, Math.min(wanted, vh - height - MARGIN));
      const left = Math.max(MARGIN, Math.min(rect.left, vw - width - MARGIN));
      setStyle({ position: "fixed", top, left, width, maxHeight: vh - MARGIN * 2, overflowY: "auto" });
    };
    place();
    // Second pass once the panel is in the DOM and its height is known.
    const frame = requestAnimationFrame(place);
    window.addEventListener("scroll", place, true);
    window.addEventListener("resize", place);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("scroll", place, true);
      window.removeEventListener("resize", place);
    };
  }, [open, panelWidth, anchorRef]);

  const closeRef = useRef(close);
  closeRef.current = close;
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node;
      if (anchorRef.current?.contains(t) || panelRef.current?.contains(t)) return;
      closeRef.current();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      closeRef.current();
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, anchorRef]);

  return { panelRef, style };
}
