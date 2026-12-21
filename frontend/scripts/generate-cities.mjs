#!/usr/bin/env node
// Writes src/seo/cities.generated.json: one entry per served customer city, with the title and meta description its
// page will carry. `PageSeo`, scripts/generate-sitemap.mjs and scripts/prerender.mjs all read that one file, so a new
// city becomes a page (and a sitemap URL) on the next build with no code change.
//
// Where the facts come from (all PUBLIC API reads, nothing secret):
//   GET /content/city-pages            the cities that have a page (switched on in Admin → Website → City Pages)
//   GET /service-centers/cities/public the fallback while that route doesn't exist yet (backend not deployed)
//   GET /services?city=<name>          that city's own wash names and prices -> "from ₹X" and the wash list
//
// A build must never fail or lose pages because the API had a bad minute: if the list can't be read, the last
// generated file (committed in the repo) is kept untouched.
//
// The home city (Indore) has no page of its own: the home page IS that city's page (a second one would compete with it).
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
const OUT = path.join(root, "src", "seo", "cities.generated.json");
const API = (process.env.VITE_API_BASE_URL || "https://api.blussit.com/api/v1").replace(/\/$/, "");
export const HOME_CITY = "Indore";
export const PATH_PREFIX = "/car-wash-in-";

export const slugify = (name) => String(name || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");

/** The lowest regular price a visitor can pay for one wash in this city (offers are not headlined in a meta description). */
export function fromPrice(services) {
  let best = null;
  for (const s of services) {
    if (s.is_addon || s.is_active === false) continue;
    const ids = Array.isArray(s.vehicle_types) && s.vehicle_types.length ? s.vehicle_types : [null];
    for (const id of ids) {
      const price = id != null ? (s.vehicle_type_prices?.[id] ?? s.price) : s.price;
      if (typeof price === "number" && price > 0 && (best === null || price < best)) best = Math.round(price);
    }
  }
  return best;
}

const washNames = (services) => services.filter((s) => !s.is_addon && s.is_active !== false).map((s) => String(s.name).trim()).filter(Boolean);

const joinNames = (names) => (names.length <= 1 ? names.join("") : `${names.slice(0, -1).join(", ")} or ${names.at(-1)}`);

export function buildTitle(name) {
  const full = `Car Wash At Home In ${name} | Blussit`;
  return full.length <= 60 ? full : `Car Wash In ${name} | Blussit`;
}

/** 140–160 characters, built from facts that are true of THIS city (its wash names and lowest price), so no two cities read alike. */
/** The admin's own opening sentence for a city (only when they wrote one), so cities with a written intro read differently. */
export function firstSentence(intro) {
  const text = String(intro || "").replace(/\s+/g, " ").trim();
  const match = text.match(/^.{20,95}?[.!?](?=\s|$)/);
  return match ? match[0] : "";
}

export function buildDescription(name, services, hours, intro = "") {
  const names = washNames(services).slice(0, 3);
  const price = fromPrice(services);
  const parts = [
    `Doorstep car wash in ${name} by Blussit.`,
    firstSentence(intro),
    names.length ? `Choose ${joinNames(names)}${price ? ` from ₹${price.toLocaleString("en-IN")}` : ""}.` : price ? `Washes from ₹${price.toLocaleString("en-IN")}.` : "",
    "A trained captain comes to your home or office.",
    hours ? `Open ${hours}.` : "",
    "Book online in two minutes.",
  ].filter(Boolean);
  let text = "";
  for (const part of parts) {
    const next = text ? `${text} ${part}` : part;
    if (next.length > 160) continue;
    text = next;
    if (text.length >= 140) break;
  }
  return text;
}

export function buildEntries(cities, servicesByCity) {
  return cities.map(({ name, hours, intro }) => {
    const slug = slugify(name);
    const home = name.trim().toLowerCase() === HOME_CITY.toLowerCase();
    const services = servicesByCity[name] ?? [];
    return {
      slug,
      name,
      path: home ? "/" : `${PATH_PREFIX}${slug}`,
      title: buildTitle(name),
      description: buildDescription(name, services, hours, intro),
      ...(home ? { home: true } : {}),
    };
  });
}

async function getJson(url) {
  const res = await fetch(url, { headers: { accept: "application/json" }, signal: AbortSignal.timeout(15_000) });
  if (!res.ok) throw new Error(`${res.status} ${url}`);
  return (await res.json()).data;
}

async function listCities() {
  try {
    const rows = await getJson(`${API}/content/city-pages`);
    if (Array.isArray(rows)) return rows.filter((r) => r.enabled !== false).map((r) => ({ name: r.name, hours: r.hours || null, intro: r.custom_intro ? r.intro : "" }));
  } catch (err) {
    console.warn(`cities: /content/city-pages not available (${err.message}); using the public city list`);
  }
  const names = await getJson(`${API}/service-centers/cities/public`);
  return names.map((name) => ({ name, hours: null }));
}

async function main() {
  let cities;
  try {
    cities = await listCities();
  } catch (err) {
    console.warn(`cities: could not read the city list (${err.message}); keeping ${path.relative(root, OUT)} as it is`);
    if (!existsSync(OUT)) writeFileSync(OUT, JSON.stringify({ generatedAt: null, cities: [] }, null, 2) + "\n");
    return;
  }
  if (!cities.length) {
    console.warn("cities: the API returned no cities; keeping the last generated file");
    return;
  }
  const servicesByCity = {};
  for (const { name } of cities) {
    try {
      servicesByCity[name] = await getJson(`${API}/services?city=${encodeURIComponent(name)}&page_size=100`);
    } catch (err) {
      console.warn(`cities: no prices for ${name} (${err.message}); its description is written without them`);
    }
  }
  const entries = buildEntries(cities, servicesByCity);
  // Two cities with the same title or description would tell Google they are one page.
  for (const field of ["title", "description"]) {
    const seen = new Map();
    for (const e of entries) {
      if (seen.has(e[field])) console.warn(`cities: ${e.name} and ${seen.get(e[field])} share the same ${field}`);
      seen.set(e[field], e.name);
    }
  }
  for (const e of entries) {
    if (e.description.length < 120 || e.description.length > 160) console.warn(`cities: ${e.name} description is ${e.description.length} characters`);
  }
  // Keep `generatedAt` stable when nothing changed, so a build does not dirty the committed file for no reason.
  let previous = null;
  try {
    previous = JSON.parse(readFileSync(OUT, "utf8"));
  } catch {
    /* first run */
  }
  const same = previous && JSON.stringify(previous.cities) === JSON.stringify(entries);
  const body = JSON.stringify({ generatedAt: same ? previous.generatedAt : new Date().toISOString().slice(0, 10), cities: entries }, null, 2) + "\n";
  writeFileSync(OUT, body);
  console.log(`cities: ${entries.length} served (${entries.filter((e) => !e.home).length} pages): ${entries.map((e) => e.name).join(", ")}`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await main();
