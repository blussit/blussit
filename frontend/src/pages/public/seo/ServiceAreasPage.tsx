import { Link } from "react-router-dom";
import { MapPin } from "lucide-react";
import { CITY_ENTRIES } from "../../../seo/cities";
import { MUTED, NAVY, PageHero, SeoPage, Section, useBookHref } from "./SeoKit";

/**
 * /service-areas — the plain list of cities Blussit washes in, each linking to its own page. The one place the city
 * pages are linked from (a small footer link), so they have a path from the home page without crowding the navigation.
 * The list is the same served-city list the build used for the pages and the home page's `areaServed` data, so what a
 * visitor reads here is exactly what that data says.
 */
export default function ServiceAreasPage() {
  const book = useBookHref();
  return (
    <SeoPage path="/service-areas" crumbs={[{ label: "Service Areas", path: "/service-areas" }]}>
      <PageHero title="Where We Wash Cars" intro="Blussit comes to your doorstep in these cities. Pick yours to see local prices and book a wash." />
      <Section title="Our Cities">
        {CITY_ENTRIES.length ? (
          <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {CITY_ENTRIES.map((c) => (
              <li key={c.slug}>
                <Link to={c.path} className="flex min-h-[56px] items-center gap-3 rounded-[18px] border border-[#D9E8FF] bg-white px-4 py-3 text-[16px] font-bold hover:border-[#0E1A33]">
                  <MapPin className="h-5 w-5 shrink-0" style={{ color: MUTED }} aria-hidden="true" />
                  {c.name}
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-[15px]" style={{ color: MUTED }}>
            Our city list is updating. You can still book from the booking page.
          </p>
        )}
        <Link to={book} className="mt-7 inline-flex h-12 items-center justify-center rounded-full bg-[#FFDA05] px-7 text-[15px] font-bold" style={{ color: NAVY }}>
          Book A Wash
        </Link>
      </Section>
    </SeoPage>
  );
}
