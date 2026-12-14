/** A location pasted into the map search: plain coordinates, or a Google Maps link that carries them. */
export interface Point {
  lat: number;
  lng: number;
}

const NUM = String.raw`(-?\d{1,3}\.\d+)`;
// Most specific first: the place pin in a long link beats the "@" map centre.
const PATTERNS = [
  new RegExp(String.raw`!3d${NUM}!4d${NUM}`),
  new RegExp(String.raw`[?&](?:q|query|ll|destination|daddr)=(?:loc:)?${NUM}(?:,|%2C)\s*${NUM}`, "i"),
  new RegExp(String.raw`/(?:place|search|dir)/(?:[^/]*/)?${NUM},\+?${NUM}`),
  new RegExp(String.raw`@${NUM},${NUM}`),
  new RegExp(String.raw`^\s*(?:geo:)?\(?\s*${NUM}\s*°?\s*[NS]?\s*[,;\s]\s*${NUM}\s*°?\s*[EW]?\s*\)?\s*(?:\?.*)?$`, "i"),
];

export function parsePoint(text: string): Point | null {
  for (const pattern of PATTERNS) {
    const m = pattern.exec(text);
    if (!m) continue;
    const lat = Number(m[1]);
    const lng = Number(m[2]);
    if (Math.abs(lat) <= 90 && Math.abs(lng) <= 180) return { lat, lng };
  }
  return null;
}

/** A short share link ("maps.app.goo.gl/...") has no coordinates in it; the server has to open it. */
export const shortMapLink = (text: string) => /https:\/\/(?:maps\.app\.goo\.gl|goo\.gl\/maps)\/[^\s]+/i.exec(text)?.[0] ?? null;
