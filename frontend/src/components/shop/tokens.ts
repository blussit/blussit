// The shop's classic palette: ivory panels, a gold hairline, navy ink, a serif for names.
export const NAVY = "#0E1A33";
export const MUTED = "#5F6878";
export const GOLD = "#B8902B";
export const IVORY = "#FAF6EC";
export const RULE = "#EADFC0";
export const SERIF = 'var(--font-brand), "Cormorant Garamond", "Iowan Old Style", Georgia, serif';

/** The serif is only needed in the shop, so it is fetched only there. */
export function ensureSerifFont() {
  if (typeof document === "undefined" || document.getElementById("serif-font")) return;
  const link = document.createElement("link");
  link.id = "serif-font";
  link.rel = "stylesheet";
  link.href = "https://fonts.googleapis.com/css2?family=Cormorant+Garamond:wght@500;600;700&display=swap";
  document.head.appendChild(link);
}
