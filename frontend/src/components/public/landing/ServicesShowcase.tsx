import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { ArrowRight, Bike, Check, ChevronRight, CircleDot, Clock, DoorOpen, Droplets, Gauge, Layers, Leaf, Sparkles, Wind, X, Armchair, type LucideIcon } from "lucide-react";
import { useAuth } from "../../../context/AuthContext";
import { catalogApi } from "../../../api/catalog";
import { useDialogStack } from "../../ui/Modal";
import { IncludeBadge } from "../../ui/IncludeBadge";
import { useBodyScrollLock } from "../../../hooks/useBodyScrollLock";
import type { Service, ServiceIncludeItem } from "../../../types";
import { INR, groupServices, parseIncludes, priceView, serviceImage, serviceImageSrcSet, titleCase, type ServiceGroup } from "./shared";

const NAVY = "#0E1A33";
const MUTED = "#5F6878";
const BLUE = "#0A66F0";
const PRICE_FONT = 'var(--font-brand), "Plus Jakarta Sans", "Inter", sans-serif';
const LAST_SERVICE_KEY = "blussit:lastServiceCard";
// Landing order (founder's call) — used only until the admin sets an order in Admin → Services.
const CARD_ORDER = [/deep clean/i, /waterless/i, /star/i, /jet/i, /bike|scooty|scooter/i, /polish/i];
const cardRank = (name: string) => {
  const i = CARD_ORDER.findIndex((re) => re.test(name));
  return i === -1 ? CARD_ORDER.length : i;
};

/** Real, same-page anchors for the two cards Google is asked to sitelink
 *  to by name (see PageSeo's HOME_NAV) — never a separate page/URL. */
const anchorIdFor = (name: string): string | undefined => {
  if (/deep clean/i.test(name)) return "deep-cleaning";
  if (/polish/i.test(name) && !/bike/i.test(name)) return "rubbing-polishing";
  return undefined;
};

/* What a line of a service's description is about, so it gets an icon and so the popup can say
   what a service leaves out (things its sister services do cover). */
const TOPICS: { key: string; label: string; re: RegExp; Icon: LucideIcon }[] = [
  { key: "foam", label: "Exterior Foam Wash", re: /foam|exterior (clean|wash)|pressure/i, Icon: Droplets },
  { key: "vacuum", label: "Interior Vacuum", re: /vacuum/i, Icon: Wind },
  { key: "dash", label: "Dashboard Polish", re: /dashboard/i, Icon: Gauge },
  { key: "seat", label: "Seat Cleaning", re: /seat/i, Icon: Armchair },
  { key: "floor", label: "Floor & Mats Cleaning", re: /floor|mats?/i, Icon: Layers },
  { key: "pedal", label: "Pedal & Door Cleaning", re: /pedal|door|gate/i, Icon: DoorOpen },
  { key: "tyre", label: "Tyre Polish", re: /tyre|tire/i, Icon: CircleDot },
];
const iconFor = (text: string): LucideIcon => {
  if (/waterless/i.test(text)) return Leaf;
  if (/bike|scooty/i.test(text)) return Bike;
  if (/polish|wax/i.test(text) && !/dashboard/i.test(text)) return Sparkles;
  return TOPICS.find((t) => t.re.test(text))?.Icon ?? Check;
};
const isBike = (name: string) => /bike|scooty|scooter/i.test(name);
const lines = (s: Service) => {
  const { items, summary } = parseIncludes(s.description);
  return items.length ? items : summary ? [summary] : [];
};
const topicsOf = (items: string[]) => new Set(TOPICS.filter((t) => items.some((i) => t.re.test(i))).map((t) => t.key));

/** Up to four things this service leaves out that a sister service (same kind of vehicle) does cover. */
function notIncluded(service: Service, all: Service[]): string[] {
  const mine = topicsOf(lines(service));
  const seen = new Set<string>();
  const out: string[] = [];
  const sisters = all.filter((o) => o.id !== service.id && isBike(o.name) === isBike(service.name)).sort((a, b) => priceView(b).final - priceView(a).final);
  for (const o of sisters) {
    for (const t of TOPICS) {
      if (!mine.has(t.key) && !seen.has(t.key) && topicsOf(lines(o)).has(t.key)) {
        seen.add(t.key);
        out.push(t.label);
      }
    }
  }
  return out.slice(0, 4);
}

/** The time on a card: always in minutes (45 -> "45 min", 90 -> "90 min"). */
export function durationLabel(mins: number): string {
  return `${Math.max(1, Math.round(mins))} min`;
}

/** 45 -> "45 min", 60 -> "1 hr", 90 -> "1 hr 30 min", 120 -> "2 hrs". */
export function formatDuration(mins: number): string {
  const m = Math.max(1, Math.round(mins));
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  const r = m % 60;
  return `${h} hr${h > 1 ? "s" : ""}${r ? ` ${r} min` : ""}`;
}

/**
 * The services: a clear picture, the name, the time, the lowest price and Book Now; a small
 * "See What's Included" link under it opens a popup with what the service covers (picture
 * tiles, two columns), what it leaves out, and Book Now again. One card per row on phones,
 * a grid on laptops. What a service covers is picked by the admin from the tile library;
 * a service that never had tiles picked falls back to its description lines.
 */
export function ServicesShowcase({ id, title, subtitle }: { row?: boolean; id?: string; title?: string; subtitle?: string }) {
  const [open, setOpen] = useState<ServiceGroup<Service> | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ["public-services"],
    queryFn: () => catalogApi.services({ page_size: 100 }),
  });
  const { data: library } = useQuery({ queryKey: ["include-items"], queryFn: () => catalogApi.includeItems(), staleTime: 5 * 60_000 });
  const active = (data?.data ?? []).filter((s) => s.is_active !== false);
  const groups = groupServices(active)
    .map((g, i) => ({ g, i }))
    // The admin's order wins; until one is set (all ranks equal) the founder's landing order below applies.
    .sort((a, b) => (a.g.primary.display_order ?? 0) - (b.g.primary.display_order ?? 0) || cardRank(a.g.primary.name) - cardRank(b.g.primary.name) || a.i - b.i)
    .map(({ g }) => g);

  if (isLoading) return <SkeletonSection id={id} />;
  if (groups.length === 0) return null;
  const mains = groups.map((g) => g.primary);

  return (
    <section id={id || "services"} className="bg-white pb-8 pt-6 md:pb-12 md:pt-8 lg:pt-12">
      <div className="container-page">
        <h2 className="font-display text-[26px] font-extrabold leading-[1.15] tracking-[-0.02em] sm:text-[30px] lg:text-[34px]" style={{ color: NAVY }}>
          {title || "Our Services"}
        </h2>
        {subtitle && (
          <p className="mt-2 max-w-[640px] text-[14px] leading-[1.55] md:text-[15px]" style={{ color: MUTED }}>
            {subtitle}
          </p>
        )}
        <ul className="mt-5 grid grid-cols-1 gap-3 sm:mt-6 sm:grid-cols-2 sm:gap-5 lg:grid-cols-3 xl:grid-cols-5">
          {groups.map((g, i) => {
            const anchor = anchorIdFor(g.primary.name);
            return (
              <li key={g.primary.id} id={anchor} className={`flex${anchor ? " scroll-mt-[76px]" : ""}`}>
                <ServiceCard group={g} index={i} onOpen={() => setOpen(g)} />
              </li>
            );
          })}
        </ul>
      </div>
      {open && <IncludesModal key={open.primary.id} group={open} index={groups.indexOf(open)} all={mains} library={library ?? []} onClose={() => setOpen(null)} />}
    </section>
  );
}

function useBook(s: Service) {
  const { user } = useAuth();
  const navigate = useNavigate();
  return () => {
    try {
      sessionStorage.setItem(LAST_SERVICE_KEY, s.id);
    } catch {
      /* storage blocked */
    }
    navigate(`${user?.role === "customer" ? "/app/book" : "/book"}?service=${encodeURIComponent(s.slug)}`);
  };
}

function PriceLine({ s, size = "md" }: { s: Service; size?: "md" | "lg" }) {
  const pv = priceView(s);
  return (
    <p className="flex items-baseline gap-1.5 whitespace-nowrap leading-none">
      {pv.varies && (
        <span className="text-[12.5px]" style={{ color: MUTED }}>
          From
        </span>
      )}
      <span className={`font-extrabold tracking-[-0.01em] ${size === "lg" ? "text-[28px]" : "text-[25px] sm:text-[28px]"}`} style={{ color: NAVY, fontFamily: PRICE_FONT }}>
        {INR(pv.final)}
      </span>
      {pv.original != null && pv.original > pv.final && <span className="text-[13px] font-medium text-[#94A3B8] line-through">{INR(pv.original)}</span>}
    </p>
  );
}

function ServiceCard({ group, index, onOpen }: { group: ServiceGroup<Service>; index: number; onOpen: () => void }) {
  const s = group.primary;
  const book = useBook(s);
  return (
    <article className="flex w-full overflow-hidden rounded-[18px] border border-[#EDF0F5] bg-white shadow-[0_4px_16px_rgba(15,30,60,0.05)] sm:flex-col sm:rounded-[22px] sm:shadow-[0_6px_22px_rgba(15,30,60,0.06)]">
      <div className="w-[40%] shrink-0 overflow-hidden bg-[#F3F6FA] sm:aspect-[4/3] sm:w-full">
        <img
          src={serviceImage(s, index)}
          srcSet={serviceImageSrcSet(serviceImage(s, index))}
          sizes="(min-width: 1280px) 240px, (min-width: 640px) 45vw, 40vw"
          alt={titleCase(s.name)}
          loading="lazy"
          decoding="async"
          className="h-full min-h-[176px] w-full object-cover sm:min-h-0"
        />
      </div>
      <div className="flex min-w-0 flex-1 flex-col p-3.5 sm:p-5">
        <p className="flex items-center justify-end gap-1 text-[11px] font-medium leading-none sm:text-[11.5px]" style={{ color: MUTED }}>
          <Clock className="h-3 w-3" strokeWidth={2.2} aria-hidden="true" />
          {durationLabel(s.duration_minutes || 45)}
        </p>
        <h3 className="mt-1.5 text-[17px] font-bold leading-snug sm:text-[20px]" style={{ color: NAVY }}>
          {titleCase(s.name)}
        </h3>
        <div className="mt-2 sm:mt-3">
          <PriceLine s={s} />
        </div>
        <button
          type="button"
          onClick={onOpen}
          className="group/see mx-auto mt-4 inline-flex min-h-9 items-center gap-0.5 rounded-full px-3 text-[12px] font-semibold underline decoration-[#0A66F0]/35 underline-offset-4 transition-colors duration-200 hover:bg-[#EAF2FF] hover:decoration-[#0A66F0] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0] sm:mt-5 sm:text-[12.5px]"
          style={{ color: BLUE }}
        >
          See what&apos;s included
          <ChevronRight className="h-3.5 w-3.5 transition-transform duration-200 group-hover/see:translate-x-0.5" strokeWidth={2.6} aria-hidden="true" />
        </button>
        <button
          type="button"
          onClick={book}
          className="mt-1 flex h-10 w-full items-center justify-center gap-1.5 rounded-xl btn-gold text-[14px] font-bold shadow-sm transition-transform hover:-translate-y-0.5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0] sm:mt-2 sm:h-12 sm:text-[15px]"
          style={{ color: NAVY }}
        >
          Book Now
          <ArrowRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
        </button>
      </div>
    </article>
  );
}

export type Tile = { key: string; label: string; image?: string; Icon?: LucideIcon };

/** The tiles for one service: the admin's picks from the library; for a service that never had any
 *  picked, its description lines (with icons) and an inferred "not included". */
export function tilesFor(service: Service, all: Service[], library: ServiceIncludeItem[]): { included: Tile[]; left: Tile[] } {
  const byId = new Map(library.map((i) => [i.id, i]));
  const fromIds = (ids: string[]): Tile[] =>
    ids.flatMap((id) => {
      const it = byId.get(id);
      return it ? [{ key: it.id, label: it.name, image: it.image }] : [];
    });
  const picked = Array.isArray(service.include_item_ids);
  const included: Tile[] = picked ? fromIds(service.include_item_ids ?? []) : lines(service).map((l) => ({ key: l, label: titleCase(l), Icon: iconFor(l) }));
  const left: Tile[] = Array.isArray(service.exclude_item_ids)
    ? fromIds(service.exclude_item_ids)
    : picked
      ? []
      : notIncluded(service, all).map((t) => ({ key: t, label: t }));
  return { included, left };
}

/** One picture tile of the popup: a green tick in the corner when the service covers it, a red cross (and a softer tile) when it doesn't. */
export function TileCard({ tile: t, included }: { tile: Tile; included: boolean }) {
  return (
    <li className={`relative flex flex-col items-center gap-2 rounded-2xl bg-[#F5F8FC] px-2 pb-3 pt-3.5 text-center${included ? "" : " opacity-70"}`}>
      <IncludeBadge included={included} />
      {t.image ? (
        <img src={t.image} alt="" width={72} height={72} loading="lazy" decoding="async" className="h-[72px] w-[72px] object-contain" />
      ) : (
        <span className="flex h-14 w-14 items-center justify-center rounded-full bg-white text-[#0A66F0] shadow-[0_2px_8px_rgba(15,30,60,0.08)]">
          {t.Icon && <t.Icon className="h-6 w-6" strokeWidth={2} aria-hidden="true" />}
        </span>
      )}
      <span className="text-[12.5px] font-semibold leading-tight" style={{ color: NAVY }}>
        {t.label}
      </span>
    </li>
  );
}

/** The popup: a sheet that slides up from the bottom on phones and eases in on laptops, with a fading backdrop; it animates out the same way.
 *  Pure CSS transitions on transform/opacity only (compositor-run, no JS per frame, no blur). The animation is started two frames after
 *  mount so the page-scroll lock's one-off reflow finishes first and can't steal the opening frames. */
function IncludesModal({ group, index, all, library, onClose }: { group: ServiceGroup<Service>; index: number; all: Service[]; library: ServiceIncludeItem[]; onClose: () => void }) {
  const s = group.primary;
  const book = useBook(s);
  const { included, left } = tilesFor(s, all, library);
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
    timer.current = window.setTimeout(onClose, 340); // fallback if transitionend never fires
  }, [onClose]);
  useDialogStack(true, close, `svc-${s.id}`);
  useBodyScrollLock(true);

  return createPortal(
    <div className={`inc-root${shown ? " inc-open" : ""}`} role="dialog" aria-modal="true" aria-label={titleCase(s.name)}>
      <div className="inc-bd" onClick={close} />
      <div
        className="inc-sheet max-h-[90dvh] w-full overflow-y-auto overscroll-contain rounded-t-[28px] bg-white p-5 pb-6 shadow-[0_-18px_60px_rgba(11,21,48,0.3)] sm:max-w-md sm:rounded-[26px] sm:p-6 sm:shadow-[0_30px_80px_rgba(11,21,48,0.35)]"
        onTransitionEnd={(e) => {
          if (closing.current && e.target === e.currentTarget && e.propertyName === "transform") onClose();
        }}
      >
        <span className="mx-auto mb-3 block h-1 w-10 rounded-full bg-[#D5DDEA] sm:hidden" aria-hidden="true" />
        <div className="flex items-start justify-between gap-3">
          <h2 className="font-display text-[20px] font-extrabold leading-tight" style={{ color: NAVY }}>
            {titleCase(s.name)}
          </h2>
          <button type="button" onClick={close} aria-label="Close" className="-mr-1 -mt-1 flex h-9 w-9 items-center justify-center rounded-full text-[#5F6878] transition-colors hover:bg-[#F1F5FA] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#0A66F0]">
            <X className="h-5 w-5" strokeWidth={2.2} />
          </button>
        </div>

        <div className="mt-3 flex items-center gap-3">
          <img src={serviceImage(s, index)} alt="" width={64} height={64} loading="lazy" decoding="async" className="h-16 w-16 shrink-0 rounded-xl object-cover" />
          <div className="space-y-1.5">
            <PriceLine s={s} size="lg" />
            <p className="flex items-center gap-1 text-[11.5px]" style={{ color: MUTED }}>
              <Clock className="h-3 w-3" strokeWidth={2.2} aria-hidden="true" />
              {durationLabel(s.duration_minutes || 45)}
            </p>
          </div>
        </div>

        {included.length > 0 && (
          <section className="mt-5">
            <h3 className="text-[15px] font-bold" style={{ color: NAVY }}>
              What&apos;s Included
            </h3>
            <ul className="mt-3 grid grid-cols-2 gap-2.5">
              {included.map((t) => (
                <TileCard key={t.key} tile={t} included />
              ))}
            </ul>
          </section>
        )}

        {left.length > 0 && (
          <section className="mt-5">
            <h3 className="text-[15px] font-bold" style={{ color: NAVY }}>
              Not Included
            </h3>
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
                  <li key={t.key} className="flex items-center gap-2.5 text-[14px]" style={{ color: "#3A4456" }}>
                    <X className="h-4 w-4 shrink-0 text-[#E5484D]" strokeWidth={2.6} aria-hidden="true" />
                    {t.label}
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}

        <button
          type="button"
          onClick={book}
          className="mt-6 flex h-12 w-full items-center justify-center gap-2 rounded-xl btn-gold text-[15px] font-bold shadow-sm transition-transform hover:-translate-y-0.5"
          style={{ color: NAVY }}
        >
          Book Now
          <ArrowRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
        </button>
      </div>
    </div>,
    document.body,
  );
}

function SkeletonSection({ id }: { id?: string }) {
  return (
    <section id={id || "services"} className="bg-white py-8 md:py-12">
      <div className="container-page animate-pulse">
        <div className="h-8 w-56 max-w-full rounded bg-[#EEF1F5]" />
        <div className="mt-6 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
          {[0, 1, 2, 3, 4].map((i) => (
            <div key={i} className="flex flex-col overflow-hidden rounded-[22px] border border-[#EDF0F5]">
              <div className="aspect-[4/3] bg-[#F3F6FA]" />
              <div className="flex-1 space-y-2 p-5">
                <div className="h-4 w-3/4 rounded bg-[#EEF1F5]" />
                <div className="h-3 w-full rounded bg-[#EEF1F5]" />
                <div className="h-3 w-1/2 rounded bg-[#EEF1F5]" />
              </div>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
