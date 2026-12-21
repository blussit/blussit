import { Helmet } from "react-helmet-async";
import seoConfig from "../../seo/pages.json";
import { CITY_ENTRIES, cityByPath } from "../../seo/cities";

// Google picks sitelinks (the extra links shown under the main search result) itself, from site
// structure and real click data — nothing here can force an exact set, but a clear
// SiteNavigationElement list is the documented signal for which internal pages it should treat as
// the site's main sections. Deep Cleaning and Rubbing & Polishing are real cards in the home
// page's own Services section (ServicesShowcase.tsx gives them #deep-cleaning/#rubbing-polishing
// anchors whenever a matching service is live) — same-page anchors, never separate pages, and a
// weaker signal to Google than a standalone URL, so it may still choose not to show them.
const HOME_NAV = [
  { name: "Services", path: "/#services" },
  { name: "Products", path: "/products" },
  { name: "Rubbing & Polishing", path: "/#rubbing-polishing" },
  { name: "Deep Cleaning", path: "/#deep-cleaning" },
];

/** Home page only: the doorstep-cleaning Service and the handful of sections above as the site's main
 *  navigation (see HOME_NAV). The Organization/LocalBusiness and WebSite are defined ONCE, in
 *  index.html's @graph, and referenced here by @id — defining them again was a duplicate. */
function HomeJsonLd() {
  return (
    <Helmet>
      <script type="application/ld+json">
        {JSON.stringify({
          "@context": "https://schema.org",
          "@graph": [
            {
              "@type": "Service",
              name: "Doorstep vehicle cleaning",
              serviceType: "Car and bike cleaning at the customer's location",
              provider: { "@id": `${seoConfig.siteUrl}/#organization` },
              // Every served city is listed on /service-areas (linked from the footer), so naming them here matches what a visitor can read.
              areaServed: CITY_ENTRIES.length ? CITY_ENTRIES.map((c) => ({ "@type": "City", name: c.name })) : { "@type": "City", name: "Indore" },
            },
            ...HOME_NAV.map((n) => ({ "@type": "SiteNavigationElement", name: n.name, url: `${seoConfig.siteUrl}${n.path}` })),
          ],
        })}
      </script>
    </Helmet>
  );
}

/**
 * Per-route title/description/canonical, sourced from the single
 * src/seo/pages.json list (also used to generate sitemap.xml — see
 * scripts/generate-sitemap.mjs — so both stay in sync automatically).
 *
 * index.html deliberately has NO static <title>/description/canonical of
 * its own anymore: every route, including "/", renders one through here.
 * Two conflicting canonical tags on a page is something Google explicitly
 * warns can make it ignore BOTH — so there must only ever be one, and
 * react-helmet-async doesn't know about (or remove) tags baked into the
 * static HTML, only tags it manages itself. Splitting "one static
 * homepage-flavoured tag, overridden per-route by Helmet" would leave that
 * exact double-canonical problem after hydration; having every route go
 * through Helmet avoids it entirely.
 *
 * Open Graph/Twitter image and site-level tags DO stay static in
 * index.html — link-preview scrapers (WhatsApp, Facebook, iMessage, ...)
 * generally don't execute JavaScript, so anything Helmet-only would never
 * reach them. This component adds matching og:title/description/url on
 * top for the crawlers that DO run JS, which is pure upside.
 */
export function PageSeo({ path }: { path: string }) {
  const entry = seoConfig.pages.find((p) => p.path === path) ?? cityByPath(path);
  const title = entry?.title ?? seoConfig.defaultTitle;
  const description = entry?.description ?? seoConfig.defaultDescription;
  const url = `${seoConfig.siteUrl}${path === "/" ? "/" : path}`;

  return (
    <>
      <Helmet>
        <title>{title}</title>
        <meta name="description" content={description} />
        <link rel="canonical" href={url} />
        <meta property="og:title" content={title} />
        <meta property="og:description" content={description} />
        <meta property="og:url" content={url} />
        <meta name="twitter:title" content={title} />
        <meta name="twitter:description" content={description} />
      </Helmet>
      {path === "/" && <HomeJsonLd />}
    </>
  );
}
