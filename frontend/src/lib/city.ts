/** The visitor's city choice (signed out) and the city whose prices the catalogue is asked for. */
const CHOICE = "blussit:city";
const PRICES = "blussit:price-city";
const ASKED = "blussit:city-asked";

const read = (key: string) => { try { return localStorage.getItem(key) ?? ""; } catch { return ""; } };
const write = (key: string, value: string) => { try { if (value) localStorage.setItem(key, value); else localStorage.removeItem(key); } catch { /* storage blocked */ } };

const listeners = new Set<() => void>();
export const subscribeCity = (cb: () => void) => { listeners.add(cb); return () => { listeners.delete(cb); }; };
export const getLocalCity = () => read(CHOICE);
export const setLocalCity = (city: string) => { write(CHOICE, city); listeners.forEach((l) => l()); };

// Remembered between visits so the first price request is already the right one.
let priceCity: string | null = null;
export const getPriceCity = () => (priceCity ??= read(PRICES));
export const setPriceCity = (city: string) => {
  if (city === priceCity) return;
  priceCity = city;
  write(PRICES, city);
  priceListeners.forEach((l) => l());
};
// Screens that show prices re-render the moment the price city changes (their query key carries it).
const priceListeners = new Set<() => void>();
export const subscribePriceCity = (cb: () => void) => { priceListeners.add(cb); return () => { priceListeners.delete(cb); }; };

// Once the visitor has chosen a city themselves, the previous city's prices are never shown while the new ones load.
let picked = false;
export const markCityPicked = () => { picked = true; };
export const cityWasPicked = () => picked;

export const cityAsked = () => read(ASKED) === "1";
export const markCityAsked = () => write(ASKED, "1");
