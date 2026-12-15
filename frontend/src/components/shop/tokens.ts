// The shop's palette: royal navy ink, sapphire for links and selection, antique gold for the money actions, on a cool
// porcelain ground with white panels. Outfit (the brand face) for names. IVORY and SERIF keep their historic names.
import "./shop.css";

export const NAVY = "#0F1A3A";
export const SAPPHIRE = "#23408E";
export const MUTED = "#5B6479";
export const GOLD = "#B08A3C";
export const IVORY = "#F5F6FA"; // porcelain: page ground and the stage behind a drawn product
export const RULE = "#E3E6EF";
export const SERIF = 'var(--font-brand), "Outfit", "Inter", sans-serif';

// The home hero carousel's banner photos (ShopHero, AdminShopHomeBannersPage). The admin crops to
// one fixed, wide shape (matches how it's shown on desktop); the storefront shows it a little
// taller on phones, where that same wide strip would read as too short to hold any text.
export const BANNER_ASPECT = 4.6; // admin crop tool + desktop display
export const BANNER_ASPECT_MOBILE = 2.7; // < md breakpoint only
