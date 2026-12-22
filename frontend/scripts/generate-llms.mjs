#!/usr/bin/env node
// Writes public/llms.txt (the short index) and public/llms-full.txt (everything an AI assistant needs to answer "what is
// Blussit / where / how much / how do I book" without crawling the site) — the llmstxt.org convention that ChatGPT,
// Claude, Perplexity and other assistants read.
//
// Like the sitemap, it is generated on every build so it can never point at a URL that no longer exists (the old
// hand-written file listed /services/* pages that are 301s to the home page) or say "Indore only" after a city is added:
//   cities + page list   src/seo/cities.generated.json, src/seo/pages.json   (the same files the sitemap and the pages read)
//   wash names, "from"   GET /services?city=<name>   PUBLIC API read, nothing secret; if it fails, that city's wash line is left out
// No prices anywhere in these files (docs/SEO_KEYWORDS.md rule): they differ by city and car type and change in the admin.
// Business facts below mirror src/seo/content.ts BUSINESS (footer, JSON-LD, Google Business Profile) — keep them identical.
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import seo from "../src/seo/pages.json" with { type: "json" };

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
const API = (process.env.VITE_API_BASE_URL || "https://api.blussit.com/api/v1").replace(/\/$/, "");
const SITE = seo.siteUrl;
const shopLive = process.env.SITEMAP_SHOP_LIVE === "true";

const B = {
  phone: "+91 89622 88774",
  email: "contact.blussit@gmail.com",
  address: "88 Shivampuri Colony, Bhawarkuwa, Indore 452001",
  hours: "7:00 AM – 7:00 PM, all 7 days",
  social: [
    ["Instagram", "https://www.instagram.com/blussitwash/"],
    ["Facebook", "https://www.facebook.com/people/Blussit/61593594339671/"],
    ["YouTube", "https://www.youtube.com/@Blussit"],
  ],
};

const cityFile = JSON.parse(readFileSync(path.join(root, "src/seo/cities.generated.json"), "utf8"));
const cities = cityFile.cities || [];
const names = cities.map((c) => c.name);
const where = names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names[0] || "Indore";
const pageOf = (p) => seo.pages.find((x) => x.path === p);
const url = (p) => `${SITE}${p}`;
const link = (p, label, note) => `- [${label}](${url(p)})${note ? `: ${note}` : ""}`;

async function washes(city) {
  try {
    const res = await fetch(`${API}/services?city=${encodeURIComponent(city)}&page_size=100`, { headers: { accept: "application/json" }, signal: AbortSignal.timeout(15_000) });
    if (!res.ok) return null;
    const rows = (await res.json()).data || [];
    const base = rows.filter((s) => !s.is_addon && s.is_active !== false);
    return { names: [...new Set(base.map((s) => String(s.name).trim()).filter(Boolean))], addons: [...new Set(rows.filter((s) => s.is_addon && s.is_active !== false).map((s) => String(s.name).trim()))] };
  } catch {
    return null;
  }
}

const SUMMARY = `Blussit is a doorstep car and bike wash service in ${where}, India. A trained, ID-verified captain comes to your home, office or society parking with everything needed, so the vehicle is washed where it is parked. Book a slot online at ${SITE} or on WhatsApp.`;

const cityLinks = cities.map((c) => (c.home ? `- ${c.name} (home city; the home page is its page): ${url("/")}` : `- [Car wash at home in ${c.name}](${url(c.path)}): Doorstep car wash in ${c.name}, with this city's services and prices.`));
const pagesFor = (paths) => paths.map((p) => pageOf(p)).filter(Boolean).map((p) => link(p.path, p.title.replace(/\s*\|\s*Blussit$/, ""), p.description));

const policies = pagesFor(["/service-policy", "/cancellation-policy", "/terms", "/privacy-policy"]);
const bookingAndPlans = pagesFor(["/book", "/plans", "/plans/monthly", "/plans/society", "/offers"]);
const shop = shopLive ? pagesFor(["/products"]) : [];

const short = `# Blussit

> ${SUMMARY}

## Where we work
${cityLinks.join("\n")}
- [All cities we serve](${url("/service-areas")}): The full list, with a page for each city.

## Booking and plans
${bookingAndPlans.join("\n")}

## Policies
${policies.join("\n")}
${shop.length ? `\n## Shop\n${shop.join("\n")}\n` : ""}
## Contact
- Phone / WhatsApp: ${B.phone}
- Email: ${B.email}
- Office: ${B.address}
- Hours: ${B.hours}

## Optional
- [Full details for AI assistants](${url("/llms-full.txt")}): Washes offered in each city, how booking and payment work, cancellation and plans in one file.
${B.social.map(([n, u]) => `- [Blussit on ${n}](${u})`).join("\n")}
`;

const perCity = [];
for (const c of cities) {
  const w = await washes(c.name);
  if (!w || !w.names.length) {
    perCity.push(`### ${c.name}\n- Page: ${url(c.path)}`);
    continue;
  }
  perCity.push(
    [
      `### ${c.name}`,
      `- Page: ${url(c.path)}`,
      `- Washes: ${w.names.join(", ")}`,
      ...(w.addons.length ? [`- Add-ons: ${w.addons.join(", ")}`] : []),
    ].join("\n"),
  );
}

const full = `# Blussit — full details

> ${SUMMARY}

Last generated: ${new Date().toISOString().slice(0, 10)}. Prices are deliberately not listed here: they differ by city and car type and change in the admin. The website shows the exact price for your city and car type before you pay, and that price is final.

## What Blussit is
Blussit washes cars and bikes at the customer's location. Captains are ID-verified by Blussit before their first job and take before-and-after photos of every wash, saved on the booking. No account is needed to book — only a phone number. Customers can also manage bookings, buy plans and pay from their account.

## Cities
Served cities: ${where}. Indore is the home city and the location of the Blussit office. Services and prices are set per city.
${perCity.join("\n\n")}

## How booking works
1. Choose your city, car type (or bike) and wash on ${url("/book")}.
2. Pick a date and a time slot. Slots run within ${B.hours} (a center can have different hours; the booking page shows them).
3. Drop a pin for the exact spot. If a distance charge applies to the address it is shown before you confirm.
4. A captain arrives in the slot, washes the vehicle where it is parked, and you pay.
Booking is also possible on WhatsApp at ${B.phone}.

## What to keep ready
Park where the vehicle can be washed safely. Washes that use water need a tap and a power socket within reach. A Waterless Wash needs no water connection — a shaded or covered spot is enough. Details: ${url("/service-policy")}.

## Payment
Cash to the captain after the wash, or online by UPI, card or net banking. Some offer prices must be paid online when booking (the booking page says so). Monthly plans are paid online.

## Cancellation
Free cancellation well before the slot (up to 4 hours before); a small charge applies for later cancellations. The exact table is on ${url("/cancellation-policy")}.

## Plans
- Build Your Plan (${url("/plans/monthly")}): pick the car type, the washes and how many of each; the more washes, the bigger the discount. Paid online; booked from the customer's account; unused washes do not carry over.
- Society Plans (${url("/plans/society")}): a dedicated captain washes members' cars every morning, plus premium washes each month. A society requests a plan and the Blussit team calls back.
- Fleets and many cars: build a plan with as many washes as needed, one car at a time.

## Contact
- Phone / WhatsApp: ${B.phone}
- Email: ${B.email}
- Office: ${B.address}
- Hours: ${B.hours}
${B.social.map(([n, u]) => `- ${n}: ${u}`).join("\n")}

## Pages
${[...bookingAndPlans, ...policies, ...shop].join("\n")}
`;

writeFileSync(path.join(root, "public", "llms.txt"), short);
writeFileSync(path.join(root, "public", "llms-full.txt"), full);
console.log(`llms: wrote llms.txt (${short.length} chars) and llms-full.txt (${full.length} chars) for ${cities.length} cities`);
