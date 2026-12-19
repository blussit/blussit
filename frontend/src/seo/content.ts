/**
 * Copy for the remaining search-landing pages (/plans and its two sub-pages).
 * Titles and meta descriptions live in pages.json next to every other
 * route's; this file is the page BODY. The individual service pages
 * (/services, /services/:slug) that used to live here were retired in
 * favour of the home page's own Services section — see docs/ARCHITECTURE.md,
 * 2026-12-15.
 */

export const BUSINESS = {
  name: "Blussit",
  phoneDisplay: "+91 89622 88774",
  phoneHref: "tel:+918962288774",
  email: "contact.blussit@gmail.com",
  city: "Indore",
  // The office — the one address used everywhere (footer, site JSON-LD in
  // index.html, Google Business Profile). Keep all of them identical.
  street: "88 Shivampuri Colony, Bhawarkuwa",
  pin: "452001",
  address: "88 Shivampuri Colony, Bhawarkuwa, Indore 452001",
  mapsHref: "https://www.google.com/maps/search/?api=1&query=88+Shivampuri+Colony%2C+Bhawarkuwa%2C+Indore+452001",
  hours: "7:00 AM – 7:00 PM, All 7 Days",
  // How people actually type the name — said once, plainly, on the Indore page.
  spellings: ["Blushit", "Blusit", "Bluss It", "Blush It", "Blasit"],
};

export interface Faq {
  q: string;
  a: string;
}

export const PLANS_FAQS: Faq[] = [
  { q: "How Does A Monthly Plan Work?", a: "You build it: pick your car type, the washes you want and how many of each. Prices follow the service prices in your area, and the more washes you add, the bigger your discount. You pay online, then book each wash from your account whenever it suits you. Extras are paid separately, and unused washes don't carry over to the next month." },
  { q: "Do You Have Car Wash Plans For Housing Societies?", a: "Yes. With a Society Plan, a dedicated captain washes members' cars every morning, and each car also gets premium washes every month. Tap \"Request For Your Society\" and our team will call you." },
  { q: "I Have Many Cars Or A Fleet. Can You Help?", a: "Yes. Build a plan with as many washes as you need, one car at a time. For a housing society, request a Society Plan and we'll call you back with a price that fits." },
  { q: "How Do I Pay For A Plan?", a: "Monthly plans are paid online when you buy them." },
];
