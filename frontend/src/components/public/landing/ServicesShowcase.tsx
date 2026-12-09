import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Armchair, ArrowRight, Bike, Car, Check, Clock, Droplets, Leaf, Sparkles, type LucideIcon } from "lucide-react";
import { useAuth } from "../../../context/AuthContext";
import { catalogApi, vehicleTypeApi } from "../../../api/catalog";
import type { Service } from "../../../types";
import { INR, groupServices, parseIncludes, priceFor, priceView, serviceImage, serviceImageSrcSet, titleCase, type ServiceGroup } from "./shared";

const NAVY = "#0E1A33";
const BLUE = "#0A66F0";
const MUTED = "#5F6878";
const LAST_SERVICE_KEY = "blussit:lastServiceCard";
// Landing order (founder's call); anything else follows in admin order.
const CARD_ORDER = [/deep clean/i, /waterless/i, /star/i, /jet/i, /bike|scooty|scooter/i];
const cardRank = (name: string) => {
  const i = CARD_ORDER.findIndex((re) => re.test(name));
  return i === -1 ? CARD_ORDER.length : i;
};

/**
 * The services, as one clear list. A vehicle picker on top switches every price to the
 * visitor's own car (prices differ by vehicle type); with none picked each card shows its
 * lowest price. Phones get compact horizontal cards, laptops a grid - every service is
 * visible, nothing hides behind a swipe. (`row` is kept for the old call sites.)
 */
export function ServicesShowcase({ id, title, subtitle }: { row?: boolean; id?: string; title?: string; subtitle?: string }) {
  const [vehicle, setVehicle] = useState<string | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ["public-services"],
    queryFn: () => catalogApi.services({ page_size: 100 }),
  });
  const { data: types } = useQuery({ queryKey: ["vehicle-types"], queryFn: () => vehicleTypeApi.list() });
  const groups = groupServices((data?.data ?? []).filter((s) => s.is_active !== false))
    .map((g, i) => ({ g, i }))
    .sort((a, b) => cardRank(a.g.primary.name) - cardRank(b.g.primary.name) || a.i - b.i)
    .map(({ g }) => g);

  if (isLoading) return <SkeletonSection id={id} />;
  if (groups.length === 0) return null;

  // With a vehicle picked: only services offered for it, each variant priced for it.
  const offeredFor = (s: Service, vt: string) => !s.vehicle_types?.length || s.vehicle_types.includes(vt);
  const shown = vehicle ? groups.filter((g) => g.variants.some((v) => offeredFor(v, vehicle))) : groups;
  const pickers = (types ?? []).filter((t) => t.is_active !== false).sort((a, b) => a.display_order - b.display_order);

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

        {pickers.length > 1 && (
          <div className="mt-4" role="group" aria-label="Choose your vehicle">
            <div className="hide-scrollbar -mx-4 flex gap-2 overflow-x-auto px-4 pb-1 sm:mx-0 sm:flex-wrap sm:px-0">
              {[{ id: null as string | null, name: "All" }, ...pickers].map((t) => {
                const on = vehicle === t.id;
                return (
                  <button
                    key={t.id ?? "all"}
                    type="button"
                    onClick={() => setVehicle(t.id)}
                    aria-pressed={on}
                    className="min-h-10 shrink-0 rounded-full border px-4 text-[13.5px] font-semibold transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0]"
                    style={on ? { backgroundColor: NAVY, borderColor: NAVY, color: "#fff" } : { backgroundColor: "#fff", borderColor: "#E4E9F1", color: NAVY }}
                  >
                    {titleCase(t.name)}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        <ul className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-2 sm:gap-5 lg:grid-cols-3 xl:grid-cols-5">
          {shown.map((g, i) => (
            <li key={g.primary.id} className="flex">
              <ServiceCard group={g} index={i} vehicle={vehicle} />
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

/** One line of "what you get", from the admin description. */
/** What the service includes, from the admin description: its list items
 * (shown as ticks), or a single sentence when that's how it's written. */
function included(description?: string | null): { items: string[]; summary: string | null } {
  const { summary, items } = parseIncludes(description);
  if (items.length) return { items: items.slice(0, 2), summary: null };
  return { items: [], summary: summary || null };
}

function serviceIcon(name: string): { Icon: LucideIcon; color: string } {
  const n = name.toLowerCase();
  if (/waterless|eco/.test(n)) return { Icon: Leaf, color: "#12A150" };
  if (/bike|scooter/.test(n)) return { Icon: Bike, color: BLUE };
  if (/interior|seat|vacuum/.test(n)) return { Icon: Armchair, color: BLUE };
  if (/deep|detail|polish|wax/.test(n)) return { Icon: Sparkles, color: BLUE };
  if (/jet|pressure/.test(n)) return { Icon: Droplets, color: BLUE };
  return { Icon: Car, color: BLUE };
}

function ServiceCard({ group, index, vehicle }: { group: ServiceGroup<Service>; index: number; vehicle: string | null }) {
  const { user } = useAuth();
  const navigate = useNavigate();
  // The variant to show: for a picked vehicle, the cheapest variant offered on it.
  const pick = vehicle
    ? group.variants
        .filter((v) => !v.vehicle_types?.length || v.vehicle_types.includes(vehicle))
        .reduce((a, b) => (priceFor(b, vehicle).final < priceFor(a, vehicle).final ? b : a), group.variants[0])
    : group.primary;
  const s = pick;
  const view = vehicle ? { ...priceFor(s, vehicle), varies: false } : (() => { const v = priceView(s); return { final: v.final, original: v.original, varies: v.varies }; })();
  const { Icon, color } = serviceIcon(s.name);
  const includes = included(s.description);
  const off = view.original && view.original > view.final ? Math.round(((view.original - view.final) / view.original) * 100) : null;
  const tag = s.offer_tag?.trim();

  const book = () => {
    try {
      sessionStorage.setItem(LAST_SERVICE_KEY, s.id);
    } catch {
      /* storage blocked */
    }
    navigate(`${user?.role === "customer" ? "/app/book" : "/book"}?service=${encodeURIComponent(s.slug)}`);
  };

  return (
    <article
      id={`service-card-${group.primary.id}`}
      className="group relative flex w-full overflow-hidden rounded-[18px] border border-[#EDF0F5] bg-white shadow-[0_4px_16px_rgba(15,30,60,0.05)] transition-all duration-300 hover:-translate-y-0.5 hover:shadow-[0_12px_28px_rgba(15,30,60,0.10)] sm:flex-col"
    >
      <div className="relative w-[38%] shrink-0 sm:w-full">
        <div className="h-full min-h-[148px] w-full overflow-hidden bg-[#F3F6FA] sm:aspect-[16/10] sm:min-h-0 sm:h-auto">
          <img
            src={serviceImage(s, index)}
            srcSet={serviceImageSrcSet(serviceImage(s, index))}
            sizes="(min-width: 1280px) 240px, (min-width: 640px) 45vw, 38vw"
            alt={titleCase(s.name)}
            loading="lazy"
            decoding="async"
            className="h-full w-full object-cover transition-transform duration-500 group-hover:scale-[1.04]"
          />
        </div>
        {(tag || off != null) && (
          <div className="absolute left-2 top-2 flex max-w-[calc(100%-16px)] flex-wrap gap-1">
            {off != null && <span className="rounded-full bg-[#E11D48] px-2 py-0.5 text-[10px] font-extrabold text-white">{off}% OFF</span>}
            {tag && (
              <span className="truncate rounded-full px-2 py-0.5 text-[10px] font-extrabold uppercase tracking-wide" style={{ backgroundColor: "#FFD21F", color: NAVY }}>
                {tag}
              </span>
            )}
          </div>
        )}
      </div>

      <div className="flex min-w-0 flex-1 flex-col p-3.5 sm:p-4">
        <h3 className="flex items-center gap-1.5 text-[16px] font-bold leading-snug sm:text-[17px]" style={{ color: NAVY }}>
          <Icon className="h-[17px] w-[17px] shrink-0" style={{ color }} strokeWidth={2.2} aria-hidden="true" />
          <span className="min-w-0">{titleCase(s.name)}</span>
        </h3>
        {includes.items.length ? (
          <ul className="mt-2 space-y-1">
            {includes.items.map((item) => (
              <li key={item} className="flex items-start gap-1.5 text-[13px] leading-[1.35]" style={{ color: "#3A4456" }}>
                <Check className="mt-[2px] h-3.5 w-3.5 shrink-0" style={{ color: BLUE }} strokeWidth={3} aria-hidden="true" />
                <span className="line-clamp-1">{titleCase(item)}</span>
              </li>
            ))}
          </ul>
        ) : includes.summary ? (
          <p className="mt-1.5 line-clamp-2 text-[13px] leading-[1.45]" style={{ color: MUTED }}>
            {includes.summary}
          </p>
        ) : null}
        <p className="mt-2 flex items-center gap-1.5 text-[12.5px]" style={{ color: MUTED }}>
          <Clock className="h-3.5 w-3.5 shrink-0" strokeWidth={2} aria-hidden="true" />
          {s.duration_minutes || 45} mins
        </p>

        <div className="mt-auto flex items-end justify-between gap-2 pt-3">
          <div className="min-w-0 whitespace-nowrap leading-none">
            {view.original != null && view.original > view.final && (
              <p className="mb-1 text-[13px] font-medium text-[#94A3B8] line-through">{INR(view.original)}</p>
            )}
            <p>
              {view.varies && (
                <span className="mr-1 text-[12px]" style={{ color: MUTED }}>
                  From
                </span>
              )}
              <span className="text-[22px] font-extrabold tracking-[-0.01em] sm:text-[24px]" style={{ color: NAVY }}>
                {INR(view.final)}
              </span>
            </p>
          </div>
          <button
            type="button"
            onClick={book}
            aria-label={`Book ${titleCase(s.name)}`}
            className="inline-flex min-h-10 shrink-0 items-center gap-1.5 rounded-full px-4 text-[13.5px] font-bold transition-transform hover:translate-x-0.5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0] after:absolute after:inset-0 after:content-['']"
            style={{ backgroundColor: "#FFD21F", color: NAVY }}
          >
            Book
            <ArrowRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
          </button>
        </div>
      </div>
    </article>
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
