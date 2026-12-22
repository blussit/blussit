import { Link } from "react-router-dom";
import { CITY_ENTRIES } from "../../../seo/cities";
import { SectionShell } from "./shared";

/**
 * The plain-language answer to "what is Blussit and where does it work" — the first thing a search engine (or an AI
 * assistant quoting the site) should be able to lift from the page. It also gives the home page a direct link to every
 * city page, which until now were reachable only through the footer's Service Areas page.
 *
 * The cities come from the same generated list as the sitemap and the structured data (scripts/generate-cities.mjs), so a
 * new city appears here, in the sitemap and in the JSON-LD on the next build. The home city is the home page itself, so it
 * is named but not linked.
 */
export function AboutBlussit({ id = "where-we-work" }: { id?: string }) {
  const names = CITY_ENTRIES.map((c) => c.name);
  const where = names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names[0] || "Indore";
  return (
    <SectionShell id={id} className="bg-white py-8 sm:py-10">
      <h2 className="text-[26px] font-extrabold leading-[1.15] tracking-[-0.02em] text-[#071A3D] sm:text-[32px]">Doorstep Car Wash In Indore And Delhi NCR</h2>
      <p className="mt-3 max-w-3xl text-[15px] leading-relaxed text-[#5F6878]">
        Blussit is a doorstep car and bike wash service. A trained, ID-verified captain comes to your home, office or society parking with everything needed and washes your vehicle right where it is parked — no queue, no
        driving. We work in {where}. Book online in about two minutes, or on WhatsApp, and pay in cash after the wash or online.
      </p>
      {CITY_ENTRIES.length > 1 && (
        <ul className="mt-4 flex flex-wrap gap-2" aria-label="Cities we serve">
          {CITY_ENTRIES.map((c) => (
            <li key={c.slug}>
              {c.home ? (
                <span className="inline-flex h-9 items-center rounded-full border border-[#E4E9F1] px-3.5 text-[13px] font-semibold text-[#0E1A33]">{c.name}</span>
              ) : (
                <Link
                  to={c.path}
                  className="inline-flex h-9 items-center rounded-full border border-[#E4E9F1] px-3.5 text-[13px] font-semibold text-[#0E1A33] transition-colors hover:border-[#0E1A33]"
                >
                  Car Wash In {c.name}
                </Link>
              )}
            </li>
          ))}
        </ul>
      )}
    </SectionShell>
  );
}
