import { useEffect, useRef } from "react";
import { Link } from "react-router-dom";
import { Mail, MapPin, Phone, MessageCircle, Store } from "lucide-react";
import { BUSINESS } from "../../seo/content";

// Brand marks aren't in lucide (they were removed upstream) — two tiny
// inline glyphs, sized like the lucide icons beside them.
const InstagramIcon = ({ className }: { className?: string }) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <rect x="2" y="2" width="20" height="20" rx="5" />
    <circle cx="12" cy="12" r="4" />
    <circle cx="17.5" cy="6.5" r="0.8" fill="currentColor" stroke="none" />
  </svg>
);
const FacebookIcon = ({ className }: { className?: string }) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <path d="M18 2h-3a5 5 0 0 0-5 5v3H7v4h3v8h4v-8h3l1-4h-4V7a1 1 0 0 1 1-1h3z" />
  </svg>
);

const SOCIALS = [
  { label: "Chat with us on WhatsApp", href: `https://wa.me/${import.meta.env.VITE_WHATSAPP_NUMBER || "918962288774"}`, icon: MessageCircle },
  { label: "BLUSSIT on Instagram", href: "https://www.instagram.com/blussitwash/", icon: InstagramIcon },
  { label: "BLUSSIT on Facebook", href: "https://www.facebook.com/people/Blussit/61593594339671/", icon: FacebookIcon },
];

// Every wash service now lives on the home page itself (ServicesShowcase) rather than its own
// page — one search result for any wash-related query, not one split across several pages — so
// there is only one link here; it just scrolls to that section instead of loading a separate page.
const COLUMNS = [
  {
    title: "Services",
    links: [
      { label: "All Services", href: "/#services" },
    ],
  },
  {
    title: "Plans",
    links: [
      { label: "Build Your Plan", href: "/plans/monthly" },
      { label: "Society Plans", href: "/plans/society" },
    ],
  },
  {
    title: "Company",
    links: [
      { label: "Car Wash In Indore", href: "/" },
      { label: "Book A Wash", href: "/book" },
      { label: "Offers And Coupons", href: "/offers" },
      { label: "Service Areas", href: "/service-areas" },
    ],
  },
  {
    title: "Support",
    links: [
      { label: "Service Policy", href: "/service-policy" },
      { label: "Cancellation Policy", href: "/cancellation-policy" },
      { label: "Terms And Conditions", href: "/terms" },
      { label: "Privacy Policy", href: "/privacy-policy" },
    ],
  },
];

const CONTACT = [
  { icon: Phone, label: BUSINESS.phoneDisplay, href: BUSINESS.phoneHref },
  { icon: Mail, label: BUSINESS.email, href: `mailto:${BUSINESS.email}` },
  { icon: MapPin, label: BUSINESS.address, href: BUSINESS.mapsHref, external: true },
];

/** The car drives in the first time the footer scrolls into view (transform and opacity only). */
function useDriveIn() {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined" || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    // Already on screen: leave it parked rather than making it blink.
    if (el.getBoundingClientRect().top < window.innerHeight) return;
    el.dataset.wait = "";
    const seen = new IntersectionObserver(
      ([entry]) => {
        if (!entry.isIntersecting) return;
        delete el.dataset.wait;
        seen.disconnect();
      },
      { threshold: 0.25 },
    );
    seen.observe(el);
    return () => {
      seen.disconnect();
      delete el.dataset.wait;
    };
  }, []);
  return ref;
}

export function PublicFooter() {
  const car = useDriveIn();
  return (
    <footer className="overflow-hidden bg-[#0A1A34] text-white">
      {/* The brand beside our car. Wide screens lay the words over the empty left of the picture; phones stack them. */}
      <div className="relative mx-auto max-w-[1440px]">
        <div className="relative z-10 px-5 pt-10 sm:px-8 lg:absolute lg:left-0 lg:top-0 lg:w-[31%] lg:min-w-[300px] lg:px-10 lg:pt-12 xl:pt-16">
          <Link to="/" className="-my-2.5 inline-flex min-h-11 items-center" aria-label="BLUSSIT Home">
            <img src="/img/logo-white-480.webp" width={480} height={63} loading="lazy" decoding="async" alt="Blussit" className="h-[28px] w-auto object-contain xl:h-[34px]" />
          </Link>
          <p className="mt-4 max-w-[320px] text-[15px] leading-[1.6] text-[#B9C4D9]">
            Doorstep car and bike wash in every colony of Indore.
            <span className="block whitespace-nowrap">Open {BUSINESS.hours}.</span>
          </p>
          <Link to="/products" className="btn-gold mt-5 inline-flex h-12 items-center gap-2 rounded-full px-6 text-[15px] font-bold text-[#0E1A33]">
            <Store className="h-[18px] w-[18px]" aria-hidden="true" /> Shop Products
          </Link>
          <div className="mt-5 flex items-center gap-2.5">
            {SOCIALS.map((social) => (
              <a
                key={social.label}
                href={social.href}
                target="_blank"
                rel="noreferrer"
                aria-label={social.label}
                className="flex h-11 w-11 items-center justify-center rounded-full border border-white/20 text-white transition-colors hover:border-white hover:bg-white hover:text-[#0A1A34] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
              >
                <social.icon className="h-[18px] w-[18px]" />
              </a>
            ))}
          </div>
        </div>

        <div className="relative mt-2 lg:mt-0">
          <div ref={car} className="footer-car">
            <picture>
              <source media="(min-width: 1024px)" srcSet="/img/footer-car-1792.webp" />
              <img
                src="/img/footer-car-m-1000.webp"
                width={1000}
                height={438}
                alt="A freshly washed car with the Blussit logo on its door"
                loading="lazy"
                decoding="async"
                className="block aspect-[1000/438] w-full object-cover lg:aspect-[5/2] lg:object-bottom xl:[mask-image:linear-gradient(to_right,transparent,#000_6%,#000_94%,transparent)]"
              />
            </picture>
          </div>
          {/* the wet floor melts into the footer */}
          <div className="pointer-events-none absolute inset-x-0 bottom-0 h-1/4 bg-gradient-to-t from-[#0A1A34] to-transparent" aria-hidden="true" />
        </div>
      </div>

      <div className="container-page">
        {/* Phones get a 2×2 table of link columns. */}
        <div className="grid grid-cols-2 gap-x-6 gap-y-9 border-t border-white/10 py-9 sm:py-12 lg:grid-cols-4 lg:gap-8">
          {COLUMNS.map((column) => (
            <div key={column.title}>
              <h3 className="mb-3 font-display text-[15px] font-bold sm:mb-4">{column.title}</h3>
              <ul className="space-y-2.5">
                {column.links.map((link) => (
                  <li key={link.label}>
                    <Link to={link.href} className="text-[14px] leading-5 text-[#AEBBD4] transition-colors hover:text-white">
                      {link.label}
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>

        {/* Bottom */}
        <div className="flex flex-col gap-4 border-t border-white/10 py-6 md:flex-row md:items-center md:justify-between">
          <ul className="flex flex-col sm:flex-row sm:flex-wrap sm:items-center sm:gap-x-7">
            {CONTACT.map(({ icon: Icon, label, href, external }) => (
              <li key={label}>
                <a
                  href={href}
                  {...(external ? { target: "_blank", rel: "noopener noreferrer" } : {})}
                  className="flex min-h-10 items-center gap-2 text-[13.5px] font-medium text-[#E5EAF5] transition-colors hover:text-white"
                >
                  <Icon className="h-4 w-4 shrink-0 text-[#FFDA05]" aria-hidden="true" />
                  {label}
                </a>
              </li>
            ))}
          </ul>

          {/* On every page now that the dedicated Indore page (the one place this used to be
              said) is retired — common misspellings/variants are a real, if small, on-page
              signal for the many ways people actually type the name. */}
          <p className="text-[12.5px] text-[#8290AD]">
            Blussit is spelled B-L-U-S-S-I-T. If you searched for {BUSINESS.spellings.join(", ")} — you're in the right place.
          </p>
          {/* rel="noopener noreferrer" because the credit opens in a new tab. */}
          <p className="mt-2 text-[12.5px] text-[#8290AD]">
            © {new Date().getFullYear()} BLUSSIT. All rights reserved.{" "}
            <span className="whitespace-nowrap">
              Developed by{" "}
              <a href="https://kalakartechcrew.online" target="_blank" rel="noopener noreferrer" className="underline underline-offset-2 transition-colors hover:text-white">
                Kalakartechcrew
              </a>
            </span>
          </p>
        </div>
      </div>
    </footer>
  );
}
