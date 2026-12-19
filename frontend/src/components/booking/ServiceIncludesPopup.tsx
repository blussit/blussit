import { useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, X } from "lucide-react";
import { catalogApi } from "../../api/catalog";
import { Modal } from "../ui/Modal";
import { TileCard, tilesFor } from "../public/landing/ServicesShowcase";
import { parseIncludes, titleCase } from "../public/landing/shared";
import type { Service } from "../../types";

/**
 * "What's Included" for one service of the booking picker: the same picture
 * tiles as the landing popup (green tick = covered, red cross = left out),
 * falling back to the plain description as a short list. Close it (✕, outside
 * tap, Escape) and focus goes back to the button that opened it; it never
 * picks or drops the service.
 */
export function ServiceIncludesPopup({ service, all, onClose }: { service: Service | null; all: Service[]; onClose: () => void }) {
  const { data: library } = useQuery({ queryKey: ["include-items"], queryFn: () => catalogApi.includeItems(), staleTime: 5 * 60_000, enabled: !!service });
  // Kept through the closing animation, so the content doesn't vanish before the fade ends.
  const last = useRef<Service | null>(null);
  if (service) last.current = service;
  const shown = service ?? last.current;

  // Focus returns to the row's button that opened this.
  useEffect(() => {
    if (!service) return;
    const opener = document.activeElement as HTMLElement | null;
    return () => {
      if (opener?.isConnected) opener.focus?.();
    };
  }, [service]);

  const { included, left } = shown ? tilesFor(shown, all, library ?? []) : { included: [], left: [] };
  const fallback = shown && !included.length ? parseIncludes(shown.description) : null;
  const bullets = fallback ? (fallback.items.length ? fallback.items : fallback.summary ? [fallback.summary] : []) : [];

  return (
    <Modal open={!!service} onClose={onClose} title={shown ? titleCase(shown.name) : ""} maxWidth="max-w-md" layer="z-[70]">
      {included.length > 0 && (
        <section>
          <h4 className="text-[15px] font-bold text-[#0E1A33]">What&apos;s Included</h4>
          <ul className="mt-3 grid grid-cols-2 gap-2.5">
            {included.map((t) => (
              <TileCard key={t.key} tile={t} included />
            ))}
          </ul>
        </section>
      )}
      {bullets.length > 0 && (
        <ul className="space-y-2">
          {bullets.map((b) => (
            <li key={b} className="flex items-start gap-2.5 text-[14px] text-[#3A4456]">
              <Check className="mt-0.5 h-4 w-4 shrink-0 text-[#16A34A]" strokeWidth={2.6} aria-hidden="true" />
              {titleCase(b)}
            </li>
          ))}
        </ul>
      )}
      {!included.length && !bullets.length && <p className="text-[14px] text-[#5F6878]">Details are coming soon.</p>}
      {left.length > 0 && (
        <section className="mt-5">
          <h4 className="text-[15px] font-bold text-[#0E1A33]">Not Included</h4>
          {left.some((t) => t.image) && (
            <ul className="mt-3 grid grid-cols-2 gap-2.5">
              {left.filter((t) => t.image).map((t) => (
                <TileCard key={t.key} tile={t} included={false} />
              ))}
            </ul>
          )}
          {left.some((t) => !t.image) && (
            <ul className="mt-2.5 space-y-2">
              {left.filter((t) => !t.image).map((t) => (
                <li key={t.key} className="flex items-center gap-2.5 text-[14px] text-[#3A4456]">
                  <X className="h-4 w-4 shrink-0 text-[#E5484D]" strokeWidth={2.6} aria-hidden="true" />
                  {t.label}
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </Modal>
  );
}

/** The small secondary button on a service row. Stops the tap reaching the row, so reading never selects. */
export function WhatsIncludedButton({ onOpen }: { onOpen: () => void }) {
  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        onOpen();
      }}
      className="-ml-2 mt-0.5 inline-flex min-h-10 items-center gap-1.5 rounded-full px-2.5 text-[12.5px] font-semibold text-[#0A66F0] transition-colors hover:bg-[#EAF2FF] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#0A66F0]"
    >
      <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <circle cx="12" cy="12" r="9" />
        <path d="M12 11v5M12 8h.01" />
      </svg>
      What&apos;s Included
    </button>
  );
}
