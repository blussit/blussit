import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { bookingPolicyApi, catalogApi, cityPagesApi, vehicleTypeApi } from "../../../api/catalog";
import { INR, groupServices, parseIncludes, priceFor, priceView, titleCase } from "../../../components/public/landing/shared";
import { cancelAnswer } from "../../../lib/cancelCopy";
import { CITY_ENTRIES, cityBySlug } from "../../../seo/cities";
import { CITY_PATH_PREFIX, type CityPageContent, type CityPageEntry } from "../../../lib/cityPages";
import type { Service, ServiceIncludeItem, VehicleTypeOption } from "../../../types";
import type { Faq } from "../../../seo/content";
import NotFoundPage from "./NotFoundPage";
import { FaqList, JsonLd, MUTED, NAVY, PageHero, SITE, SeoPage, Section, useBookHref } from "./SeoKit";

/**
 * /car-wash-in-<city> — one landing page per served city (generated from the live city list, see scripts/generate-cities.mjs).
 *
 * The page a visitor from Google lands on, and exactly what the crawler reads: the city's real prices from the admin,
 * what each wash includes, how it works, the answers people ask, and one button to book in that city. It is not linked
 * from the site navigation — only from the footer's "Service Areas" page and from its sibling cities.
 * Everything that can change (prices, intro, areas, cancellation rules) is read from the API, never typed here.
 */

/** Query keys and fetchers are shared with the build-time renderer (src/prerender/entry.tsx) so its HTML hydrates cleanly. */
export const cityServicesQuery = (name: string) => ({
  queryKey: ["city-services", name] as const,
  queryFn: () => catalogApi.services({ page_size: 100, city: name }),
  staleTime: 5 * 60_000,
});
export const CITY_PAGES_KEY = ["city-pages"] as const;

const STEPS = [
  { title: "Choose Your Wash", text: "Pick your car or bike type and the wash you want." },
  { title: "Pick A Time", text: "Select a day and a time slot that suits you." },
  { title: "We Come To You", text: "A trained captain washes it at your doorstep." },
];

export function defaultIntro(name: string): string {
  return `Pick a wash and a time, and a trained Blussit captain comes to your home or office in ${name} to wash your car or bike. The prices below are for ${name}.`;
}

/** Names of what a wash covers: the admin's picked tiles, else the lines of its description. */
function includedNames(s: Service, library: ServiceIncludeItem[]): string[] {
  if (Array.isArray(s.include_item_ids)) return s.include_item_ids.map((id) => library.find((i) => i.id === id)?.name).filter((n): n is string => !!n);
  return parseIncludes(s.description).items;
}

function sortedTypes(ids: string[] | undefined, types: VehicleTypeOption[]): VehicleTypeOption[] {
  const mine = ids?.length ? types.filter((t) => ids.includes(t.id)) : types;
  return [...mine].sort((a, b) => a.display_order - b.display_order);
}

function PriceList({ name, services, loading, types, library }: { name: string; services: Service[]; loading: boolean; types: VehicleTypeOption[]; library: ServiceIncludeItem[] }) {
  if (loading) {
    return (
      <div className="grid gap-3 sm:grid-cols-2" aria-busy="true" aria-label={`Loading prices for ${name}`}>
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="h-[132px] animate-pulse rounded-[18px] bg-[#EEF1F5]" />
        ))}
      </div>
    );
  }
  const groups = groupServices(services.filter((s) => s.is_active !== false)).sort((a, b) => (a.primary.display_order ?? 0) - (b.primary.display_order ?? 0));
  if (!groups.length) {
    return (
      <p className="text-[15px] leading-[1.6]" style={{ color: MUTED }}>
        The price list for {name} opens on the booking page.
      </p>
    );
  }
  return (
    <ul className="grid gap-3 sm:grid-cols-2 sm:gap-4">
      {groups.map(({ primary: s, variants }) => {
        const view = priceView(s);
        const inc = includedNames(s, library);
        const label = variants.length > 1 ? titleCase(s.variant_group || s.name) : titleCase(s.name);
        const perType = variants.length > 1 ? [] : sortedTypes(s.vehicle_types, types);
        return (
          <li key={s.id} className="rounded-[18px] border border-[#D9E8FF] bg-white p-4 md:p-5">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="font-display text-[18px] font-extrabold leading-[1.2]">{label}</h3>
                {s.duration_minutes > 0 && (
                  <p className="mt-0.5 text-[13px]" style={{ color: MUTED }}>
                    About {s.duration_minutes} Min
                  </p>
                )}
              </div>
              <p className="whitespace-nowrap text-right">
                {(view.varies || variants.length > 1) && (
                  <span className="mr-1 text-[12px] font-semibold" style={{ color: MUTED }}>
                    From
                  </span>
                )}
                <span className="font-mono-num text-[20px] font-extrabold">{INR(view.final)}</span>
              </p>
            </div>
            {perType.length > 1 && (
              <ul className="mt-3 flex flex-wrap gap-1.5">
                {perType.map((t) => {
                  const p = priceFor(s, t.id);
                  return (
                    <li key={t.id} className="rounded-full bg-[#F4F8FF] px-2.5 py-1 text-[12.5px] font-semibold">
                      {titleCase(t.name)} <span className="font-mono-num">{INR(p.final)}</span>
                      {p.original != null && p.original > p.final && <span className="ml-1 text-[#94A0B4] line-through">{INR(p.original)}</span>}
                    </li>
                  );
                })}
              </ul>
            )}
            {inc.length > 0 && (
              <p className="mt-3 text-[13.5px] leading-[1.55]" style={{ color: MUTED }}>
                <span className="font-semibold" style={{ color: NAVY }}>
                  Includes:
                </span>{" "}
                {inc.slice(0, 6).map(titleCase).join(", ")}
                {inc.length > 6 ? ` and ${inc.length - 6} more` : ""}
              </p>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function CityPageBody({ entry }: { entry: CityPageEntry }) {
  const { name } = entry;
  const bookBase = useBookHref();
  const bookHref = `${bookBase}?city=${encodeURIComponent(name)}`;
  const services = useQuery(cityServicesQuery(name));
  const types = useQuery({ queryKey: ["vehicle-types"], queryFn: () => vehicleTypeApi.list() });
  const library = useQuery({ queryKey: ["include-items"], queryFn: () => catalogApi.includeItems(), staleTime: 5 * 60_000 });
  const policy = useQuery({ queryKey: ["booking-policy"], queryFn: bookingPolicyApi.get });
  const content = useQuery({ queryKey: CITY_PAGES_KEY, queryFn: cityPagesApi.list, staleTime: 5 * 60_000 });
  const mine: CityPageContent | undefined = content.data?.find((c) => c.slug === entry.slug);

  const washes = (services.data?.data ?? []).filter((s) => s.is_active !== false);
  const groups = groupServices(washes);
  const waterless = groups.some((g) => g.primary.is_waterless);
  const lowest = groups.length ? Math.min(...groups.map((g) => priceView(g.primary).final)) : null;

  const faqs: Faq[] = [
    ...(lowest != null ? [{ q: `How Much Does A Car Wash Cost In ${name}?`, a: `Washes in ${name} start at ${INR(lowest)}. The exact price depends on your car type and the wash you pick — the price list above shows each one.` }] : []),
    { q: `Do You Wash Cars At My Home In ${name}?`, a: `Yes. A trained Blussit captain comes to your home or office in ${name} and washes the car where it is parked. You don't need to go anywhere.` },
    { q: "What Should I Keep Ready?", a: `Please keep water and electricity available near where the car is parked.${waterless ? " A Waterless Wash needs no water connection — just a shaded or covered spot." : ""}` },
    { q: "Can I Cancel Or Change My Booking?", a: cancelAnswer(policy.data) },
    ...(mine?.extra_faqs ?? []),
  ];
  const siblings = CITY_ENTRIES.filter((c) => c.slug !== entry.slug);

  return (
    <SeoPage
      path={entry.path}
      crumbs={[
        { label: "Service Areas", path: "/service-areas" },
        { label: name, path: entry.path },
      ]}
    >
      <JsonLd
        data={{
          "@context": "https://schema.org",
          "@type": "Service",
          name: `Doorstep Car Wash In ${name}`,
          serviceType: "Car and bike wash at the customer's location",
          provider: { "@id": `${SITE}/#organization` },
          areaServed: { "@type": "City", name },
          url: `${SITE}${entry.path}`,
        }}
      />
      <PageHero title={`Doorstep Car Wash In ${name}`} intro={mine?.intro || defaultIntro(name)}>
        <Link to={bookHref} className="mt-6 inline-flex h-12 items-center justify-center rounded-full bg-[#FFDA05] px-7 text-[15px] font-bold" style={{ color: NAVY }}>
          Book A Wash In {name}
        </Link>
      </PageHero>

      <Section title={`Prices In ${name}`} intro="What each wash costs here, by car type." tint>
        <PriceList name={name} services={washes} loading={services.isLoading} types={types.data ?? []} library={library.data ?? []} />
      </Section>

      <Section title="How It Works">
        <ol className="grid gap-3 sm:grid-cols-3 sm:gap-4">
          {STEPS.map((step, i) => (
            <li key={step.title} className="rounded-[18px] border border-[#D9E8FF] bg-white p-4 md:p-5">
              <span className="font-mono-num text-[13px] font-extrabold" style={{ color: MUTED }}>
                Step {i + 1}
              </span>
              <h3 className="mt-1 font-display text-[18px] font-extrabold leading-[1.2]">{step.title}</h3>
              <p className="mt-1.5 text-[14.5px] leading-[1.55]" style={{ color: MUTED }}>
                {step.text}
              </p>
            </li>
          ))}
        </ol>
      </Section>

      {mine && mine.areas.length > 0 && (
        <Section title={`Areas We Cover In ${name}`} tint>
          <ul className="flex flex-wrap gap-2">
            {mine.areas.map((area) => (
              <li key={area} className="rounded-full border border-[#D9E8FF] bg-white px-3.5 py-1.5 text-[14px] font-semibold">
                {area}
              </li>
            ))}
          </ul>
        </Section>
      )}

      <Section title={`Car Wash In ${name}: Questions`}>
        <FaqList faqs={faqs} />
      </Section>

      <section className="pb-10 md:pb-14">
        <div className="container-page">
          <div className="rounded-[24px] px-6 py-9 text-white md:px-10 md:py-12" style={{ backgroundColor: NAVY }}>
            <h2 className="font-display text-[24px] font-extrabold leading-[1.15] sm:text-[30px]">Book Your Wash In {name}</h2>
            <p className="mt-2 max-w-xl text-[15px] leading-[1.6] text-white/75">Pick your wash and a time slot — a verified Blussit captain comes to you.</p>
            <Link to={bookHref} className="mt-6 inline-flex h-12 items-center justify-center rounded-full bg-[#FFDA05] px-7 text-[15px] font-bold" style={{ color: NAVY }}>
              Book A Wash In {name}
            </Link>
          </div>
          {siblings.length > 0 && (
            <nav aria-label="Other cities" className="mt-8">
              <p className="text-[14px] font-semibold" style={{ color: MUTED }}>
                Also In:
              </p>
              <ul className="mt-2 flex flex-wrap gap-x-5 gap-y-1">
                {siblings.map((c) => (
                  <li key={c.slug}>
                    <Link to={c.path} className="-my-2 inline-block py-2.5 text-[15px] font-semibold underline-offset-4 hover:underline">
                      {c.name}
                    </Link>
                  </li>
                ))}
                <li>
                  <Link to="/service-areas" className="-my-2 inline-block py-2.5 text-[15px] font-semibold underline-offset-4 hover:underline">
                    All Cities
                  </Link>
                </li>
              </ul>
            </nav>
          )}
        </div>
      </section>
    </SeoPage>
  );
}

/** Mounted at "/:page" in App.tsx and the prerenderer: only "/car-wash-in-<served city>" is a page; any other
 *  single-segment URL is the ordinary not-found page. */
export default function CityRoute() {
  const { page = "" } = useParams();
  const slug = page.startsWith(CITY_PATH_PREFIX.slice(1)) ? page.slice(CITY_PATH_PREFIX.length - 1) : "";
  const entry = slug ? cityBySlug(slug) : undefined;
  return entry ? <CityPageBody entry={entry} /> : <NotFoundPage />;
}
