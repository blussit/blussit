import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { ArrowRight, Bike, Check, CircleDot, DoorOpen, Droplets, Gauge, Layers, Leaf, Sparkles, Wind, X, Armchair, type LucideIcon } from "lucide-react";
import { useAuth } from "../../../context/AuthContext";
import { catalogApi } from "../../../api/catalog";
import { Modal } from "../../ui/Modal";
import type { Service } from "../../../types";
import { INR, groupServices, parseIncludes, priceView, serviceImage, serviceImageSrcSet, titleCase, type ServiceGroup } from "./shared";

const NAVY = "#0E1A33";
const MUTED = "#5F6878";
const LAST_SERVICE_KEY = "blussit:lastServiceCard";
// Landing order (founder's call); anything else follows in admin order.
const CARD_ORDER = [/deep clean/i, /waterless/i, /star/i, /jet/i, /bike|scooty|scooter/i];
const cardRank = (name: string) => {
  const i = CARD_ORDER.findIndex((re) => re.test(name));
  return i === -1 ? CARD_ORDER.length : i;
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

/**
 * The services: just a picture, the name, the lowest price and one button. "See What's Included"
 * opens a popup with what the service covers (two columns, an icon each), what it leaves out,
 * and the Book button. Phones: one card per row; laptops: a grid.
 */
export function ServicesShowcase({ id, title, subtitle }: { row?: boolean; id?: string; title?: string; subtitle?: string }) {
  const [open, setOpen] = useState<ServiceGroup<Service> | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ["public-services"],
    queryFn: () => catalogApi.services({ page_size: 100 }),
  });
  const active = (data?.data ?? []).filter((s) => s.is_active !== false);
  const groups = groupServices(active)
    .map((g, i) => ({ g, i }))
    .sort((a, b) => cardRank(a.g.primary.name) - cardRank(b.g.primary.name) || a.i - b.i)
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
        <ul className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-2 sm:gap-5 lg:grid-cols-3 xl:grid-cols-5">
          {groups.map((g, i) => (
            <li key={g.primary.id} className="flex">
              <ServiceCard group={g} index={i} onOpen={() => setOpen(g)} />
            </li>
          ))}
        </ul>
      </div>
      {open && <IncludesModal group={open} index={groups.indexOf(open)} all={mains} onClose={() => setOpen(null)} />}
    </section>
  );
}

function ServiceCard({ group, index, onOpen }: { group: ServiceGroup<Service>; index: number; onOpen: () => void }) {
  const s = group.primary;
  const pv = priceView(s);
  return (
    <article
      onClick={onOpen}
      className="group flex w-full cursor-pointer overflow-hidden rounded-[18px] border border-[#EDF0F5] bg-white shadow-[0_4px_16px_rgba(15,30,60,0.05)] transition-all duration-300 hover:-translate-y-0.5 hover:shadow-[0_12px_28px_rgba(15,30,60,0.10)] sm:flex-col"
    >
      <div className="w-[40%] shrink-0 overflow-hidden bg-[#F3F6FA] sm:aspect-[4/3] sm:w-full">
        <img
          src={serviceImage(s, index)}
          srcSet={serviceImageSrcSet(serviceImage(s, index))}
          sizes="(min-width: 1280px) 240px, (min-width: 640px) 45vw, 40vw"
          alt={titleCase(s.name)}
          loading="lazy"
          decoding="async"
          className="h-full min-h-[132px] w-full object-cover transition-transform duration-500 group-hover:scale-[1.04] sm:min-h-0"
        />
      </div>
      <div className="flex min-w-0 flex-1 flex-col justify-between gap-3 p-3.5 sm:p-4">
        <div>
          <h3 className="text-[17px] font-bold leading-snug" style={{ color: NAVY }}>
            {titleCase(s.name)}
          </h3>
          <p className="mt-1 flex items-baseline gap-1.5 whitespace-nowrap leading-none">
            {pv.varies && (
              <span className="text-[12px]" style={{ color: MUTED }}>
                From
              </span>
            )}
            <span className="text-[22px] font-extrabold" style={{ color: NAVY }}>
              {INR(pv.final)}
            </span>
            {pv.original != null && pv.original > pv.final && <span className="text-[13px] font-medium text-[#94A3B8] line-through">{INR(pv.original)}</span>}
          </p>
        </div>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onOpen();
          }}
          className="inline-flex min-h-10 w-full items-center justify-center gap-1.5 rounded-full border border-[#D5DDEA] bg-white px-3 text-[13.5px] font-semibold transition-colors hover:bg-[#F5F8FC] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0]"
          style={{ color: NAVY }}
        >
          See What&apos;s Included
          <ArrowRight className="h-3.5 w-3.5" strokeWidth={2.5} aria-hidden="true" />
        </button>
      </div>
    </article>
  );
}

function IncludesModal({ group, index, all, onClose }: { group: ServiceGroup<Service>; index: number; all: Service[]; onClose: () => void }) {
  const { user } = useAuth();
  const navigate = useNavigate();
  const s = group.primary;
  const pv = priceView(s);
  const items = lines(s);
  const left = notIncluded(s, all);

  const book = () => {
    try {
      sessionStorage.setItem(LAST_SERVICE_KEY, s.id);
    } catch {
      /* storage blocked */
    }
    navigate(`${user?.role === "customer" ? "/app/book" : "/book"}?service=${encodeURIComponent(s.slug)}`);
  };

  return (
    <Modal open onClose={onClose} title={titleCase(s.name)} maxWidth="max-w-md">
      <div className="flex items-center gap-3">
        <img src={serviceImage(s, index)} alt="" className="h-16 w-16 shrink-0 rounded-xl object-cover" />
        <p className="text-[15px]" style={{ color: MUTED }}>
          {pv.varies ? "From " : ""}
          <span className="text-[22px] font-extrabold" style={{ color: NAVY }}>
            {INR(pv.final)}
          </span>
        </p>
      </div>

      {items.length > 0 && (
        <section className="mt-5">
          <h3 className="text-[15px] font-bold" style={{ color: NAVY }}>
            What&apos;s Included
          </h3>
          <ul className="mt-3 grid grid-cols-2 gap-2.5">
            {items.map((item) => {
              const Icon = iconFor(item);
              return (
                <li key={item} className="flex flex-col items-center gap-2 rounded-2xl bg-[#F5F8FC] px-2 py-4 text-center">
                  <span className="flex h-11 w-11 items-center justify-center rounded-full bg-white text-[#0A66F0] shadow-[0_2px_8px_rgba(15,30,60,0.08)]">
                    <Icon className="h-5 w-5" strokeWidth={2} aria-hidden="true" />
                  </span>
                  <span className="text-[13px] font-semibold leading-tight" style={{ color: NAVY }}>
                    {titleCase(item)}
                  </span>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      {left.length > 0 && (
        <section className="mt-5">
          <h3 className="text-[15px] font-bold" style={{ color: NAVY }}>
            Not Included
          </h3>
          <ul className="mt-2.5 space-y-2">
            {left.map((t) => (
              <li key={t} className="flex items-center gap-2.5 text-[14px]" style={{ color: "#3A4456" }}>
                <X className="h-4 w-4 shrink-0 text-[#E5484D]" strokeWidth={2.6} aria-hidden="true" />
                {t}
              </li>
            ))}
          </ul>
        </section>
      )}

      <button
        type="button"
        onClick={book}
        className="mt-6 flex h-12 w-full items-center justify-center gap-2 rounded-xl bg-[#FFD21F] text-[15px] font-bold shadow-[0_8px_20px_rgba(255,200,0,0.28)] transition-transform hover:-translate-y-0.5"
        style={{ color: NAVY }}
      >
        Book Now
        <ArrowRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
      </button>
    </Modal>
  );
}

function SkeletonSection({ id }: { id?: string }) {
  return (
    <section id={id || "services"} className="bg-white py-8 md:py-12">
      <div className="container-page animate-pulse">
        <div className="h-8 w-56 max-w-full rounded bg-[#EEF1F5]" />
        <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-2 sm:gap-5 lg:grid-cols-3 xl:grid-cols-5">
          {[0, 1, 2, 3, 4].map((i) => (
            <div key={i} className="flex overflow-hidden rounded-[18px] border border-[#EDF0F5] sm:flex-col">
              <div className="min-h-[148px] w-[38%] bg-[#F3F6FA] sm:aspect-[16/10] sm:w-full sm:min-h-0" />
              <div className="flex-1 space-y-2 p-4">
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
