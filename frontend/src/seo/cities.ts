import generated from "./cities.generated.json";
import type { CityPageEntry } from "../lib/cityPages";

/** Every served city the last build saw (see scripts/generate-cities.mjs). The build never fails or loses pages when the
 *  API is unreachable: it keeps the last file, which is committed. */
export const CITY_ENTRIES: CityPageEntry[] = (generated as { cities: CityPageEntry[] }).cities;

/** The cities that get a page of their own. */
export const CITY_PAGES: CityPageEntry[] = CITY_ENTRIES.filter((c) => !c.home);

export const cityBySlug = (slug: string): CityPageEntry | undefined => CITY_PAGES.find((c) => c.slug === slug);
export const cityByPath = (path: string): CityPageEntry | undefined => CITY_PAGES.find((c) => c.path === path);
