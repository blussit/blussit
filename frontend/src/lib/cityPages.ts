/**
 * SEO city pages (/car-wash-in-<slug>) — the pieces both the app and the build scripts agree on.
 * `slugifyCity` is mirrored by backend/app/services/city_pages_service.py (`slugify`) and
 * scripts/generate-cities.mjs — keep the three identical.
 */

export const CITY_PATH_PREFIX = "/car-wash-in-";

export const slugifyCity = (name: string): string =>
  String(name || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");

export const cityPagePath = (name: string): string => `${CITY_PATH_PREFIX}${slugifyCity(name)}`;

/** What the build writes to src/seo/cities.generated.json for each served city. */
export interface CityPageEntry {
  slug: string;
  name: string;
  /** "/car-wash-in-<slug>", or "/" for the home city (the home page IS that city's page). */
  path: string;
  title: string;
  description: string;
  /** True for the city the home page already targets: listed on /service-areas, but no page of its own. */
  home?: boolean;
}

/** What GET /content/city-pages returns for one city (the words, owned by the admin). */
export interface CityPageContent {
  slug: string;
  name: string;
  path: string;
  enabled: boolean;
  intro: string;
  custom_intro: boolean;
  extra_faqs: { q: string; a: string }[];
  areas: string[];
  hours: string | null;
}
