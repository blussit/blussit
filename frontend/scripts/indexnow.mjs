#!/usr/bin/env node
// Tells IndexNow search engines (Bing — which feeds ChatGPT search and Copilot — plus Yandex, Seznam, Naver) that the
// site's pages changed, so they re-crawl now instead of days later. Google does not use IndexNow: for Google, use
// Search Console → Sitemaps / URL Inspection.
//
// Run by hand AFTER a deploy is live:   node scripts/indexnow.mjs
// It sends only the public URLs already in the public sitemap — no secrets. The key below is public by design: the engine
// checks that https://blussit.com/<key>.txt contains the same key, which proves the site's owner sent the request.
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
const HOST = "blussit.com";
const KEY = "e8b3ffc8c7d348e38d76f9a33937f25e";
const urls = [...readFileSync(path.join(root, "public", "sitemap.xml"), "utf8").matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => m[1]);
if (!urls.length) throw new Error("No URLs found in public/sitemap.xml");

const res = await fetch("https://api.indexnow.org/indexnow", {
  method: "POST",
  headers: { "content-type": "application/json; charset=utf-8" },
  body: JSON.stringify({ host: HOST, key: KEY, keyLocation: `https://${HOST}/${KEY}.txt`, urlList: urls }),
});
console.log(`IndexNow: ${urls.length} URLs sent — HTTP ${res.status} ${res.status === 200 || res.status === 202 ? "(accepted)" : "(not accepted: see https://www.indexnow.org/documentation)"}`);
