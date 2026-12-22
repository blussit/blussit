import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowRight, Droplets, Play, ShieldCheck, Star, Users, type LucideIcon } from "lucide-react";
import { WhatsAppFloatingButton } from "./WhatsAppFloatingButton";
import { HeroWashScene } from "./HeroWashScene";

// Brand palette (the approved v2 mockup): navy ink, one blue, one yellow for the action.
const NAVY = "#0E1A33";
const BLUE = "#0A66F0";
const YELLOW = "#FFD21F";
const LINE = "#E4E9F1";

// The numbers in the trust row. Change them here as they grow.
const WATER_SAVED = { to: 25, suffix: "K+ Liters" };
const HAPPY_CUSTOMERS = { to: 1000, suffix: "+" };
const RATING = "4.9/5";

// Three illustrated customer faces beside the rating.
type Avatar = { bg: string; skin: string; hair: string; shirt: string; long?: boolean; beard?: boolean };
const AVATARS: Avatar[] = [
  { bg: "#DCE8FB", skin: "#C68642", hair: "#1B1B1B", shirt: "#0A66F0" },
  { bg: "#FFF1C2", skin: "#E3B07E", hair: "#3B2416", shirt: "#E8A900", long: true },
  { bg: "#DDF3E6", skin: "#8D5524", hair: "#141414", shirt: "#0E1A33", beard: true },
];

// The "See How It Works" link opens the Blussit YouTube channel.
const YOUTUBE_URL = "https://www.youtube.com/@Blussit";

/* ---------- solid icons, as drawn in the design ---------- */
function CountUp({ to, decimals = 0, duration = 1800, group = true }: { to: number; decimals?: number; duration?: number; group?: boolean }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [value, setValue] = useState(0);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches || !("IntersectionObserver" in window)) {
      setValue(to);
      return;
    }
    let frame = 0;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (!entry.isIntersecting) return;
        observer.disconnect();
        const start = performance.now();
        const tick = (now: number) => {
          const t = Math.min(1, (now - start) / duration);
          setValue(to * (1 - Math.pow(1 - t, 3)));
          if (t < 1) frame = requestAnimationFrame(tick);
        };
        frame = requestAnimationFrame(tick);
      },
      { threshold: 0.1 },
    );
    observer.observe(el);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [to, duration]);

  return (
    <span ref={ref}>
      {value.toLocaleString("en-IN", { minimumFractionDigits: decimals, maximumFractionDigits: decimals, useGrouping: group })}
    </span>
  );
}

type Point = { icon: LucideIcon; label: ReactNode };
const POINTS: Point[] = [
  { icon: ShieldCheck, label: "Verified Captains" },
  {
    icon: Droplets,
    // The animated number starts at 0, and a crawler (or a screen reader) reads the page before it counts up — so the real
    // figure is also in the page as text, and the moving copy is hidden from assistive tech.
    label: (
      <span>
        <span aria-hidden="true">
          <CountUp to={WATER_SAVED.to} group={false} />
          {WATER_SAVED.suffix} Water Saved
        </span>
        <span className="sr-only">
          {WATER_SAVED.to}
          {WATER_SAVED.suffix} Water Saved
        </span>
      </span>
    ),
  },
  {
    icon: Users,
    label: (
      <span>
        <span aria-hidden="true">
          <CountUp to={HAPPY_CUSTOMERS.to} group={false} />
          {HAPPY_CUSTOMERS.suffix} Happy Customers
        </span>
        <span className="sr-only">
          {HAPPY_CUSTOMERS.to}
          {HAPPY_CUSTOMERS.suffix} Happy Customers
        </span>
      </span>
    ),
  },
];

/**
 * The hero: a drawn scene that washes a car (muddy, foam, rinse, gleaming) beside as little
 * text as possible. The page's see-through header floats over its sky, so header and hero read
 * as one piece until the visitor scrolls. One <h1>, one loud button. On phones the scene comes
 * first, full width; on laptops it fills the right 60% and fades into the sky on its left edge.
 * `offer` is the launch-offer strip, shown under the button.
 */
export function LandingHero({ onBook, offer }: { onBook: (serviceSlug?: string) => void; offer?: ReactNode }) {
  return (
    <section className="hero-sky-d relative w-full overflow-hidden bg-white lg:min-h-[max(520px,calc(29.5vw+72px))]" aria-labelledby="hero-title">
      <WhatsAppFloatingButton />

      {/* ------------------------------ the wash ------------------------------ */}
      <div className="hero-sky-m relative pt-[60px] lg:absolute lg:inset-y-0 lg:right-0 lg:w-[60%] lg:pt-[72px] lg:[mask-image:linear-gradient(90deg,transparent_0,#000_12%)]">
        <div className="relative aspect-[400/372] w-full overflow-hidden sm:aspect-[520/280] lg:aspect-auto lg:h-full lg:overflow-visible">
          <HeroWashScene />
        </div>
      </div>

      {/* ------------------------------- the copy ------------------------------- */}
      <div className="container-page relative z-10 w-full min-w-0 bg-white pb-8 pt-6 lg:flex lg:min-h-[inherit] lg:items-center lg:bg-transparent lg:px-6 lg:pb-10 lg:pt-[96px]">
        <div className="w-full lg:w-[40%] xl:w-[38%]">
          <h1
            id="hero-title"
            className="text-[36px] font-extrabold leading-[1.06] tracking-normal min-[400px]:text-[40px] lg:text-[52px] xl:text-[62px]"
            style={{ color: NAVY, fontFamily: 'var(--font-brand), "Outfit", "Sora", sans-serif' }}
          >
            Car Wash At
            <br />
            Your Doorstep
          </h1>
          <div className="mt-5 flex flex-col gap-3 sm:flex-row sm:items-center sm:gap-5 lg:mt-8">
            <BookButton onClick={() => onBook()} className="h-14 w-full text-[17px] sm:w-[240px]" />
            <HowLink />
          </div>

          {offer && <div className="-mx-2 mt-3 lg:mx-0 lg:mt-4 lg:[&>div]:justify-start lg:[&>div]:px-0">{offer}</div>}

          <ul className="mt-5 flex flex-wrap gap-2 lg:mt-7">
            {POINTS.map(({ icon: Icon, label }, i) => (
              <li
                key={i}
                className="inline-flex items-center gap-1.5 rounded-full border bg-white/90 px-3 py-1.5 text-[12.5px] font-semibold"
                style={{ borderColor: LINE, color: NAVY }}
              >
                <Icon className="h-4 w-4" style={{ color: BLUE }} strokeWidth={2.3} aria-hidden="true" />
                {label}
              </li>
            ))}
            <li className="inline-flex items-center gap-2 rounded-full border bg-white/90 py-1 pl-1.5 pr-3 text-[12.5px] font-semibold" style={{ borderColor: LINE, color: NAVY }}>
              <Faces />
              <span className="inline-flex items-center gap-1">
                <Star className="h-4 w-4 fill-[#FFB400] text-[#FFB400]" strokeWidth={1.5} aria-hidden="true" />
                {RATING}
              </span>
            </li>
          </ul>
        </div>
      </div>
    </section>
  );
}

function BookButton({ onClick, className = "" }: { onClick: () => void; className?: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`btn-gold flex items-center justify-center gap-3 whitespace-nowrap rounded-xl font-bold hover:-translate-y-0.5 active:translate-y-0 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0] ${className}`}
      style={{ color: NAVY }}
    >
      Book A Wash
      <span className="flex h-8 w-8 items-center justify-center rounded-full shadow-[0_2px_6px_rgba(14,26,51,0.35)]" style={{ backgroundColor: NAVY, color: YELLOW }}>
        <ArrowRight className="h-4 w-4" strokeWidth={2.6} aria-hidden="true" />
      </span>
    </button>
  );
}

/** The quiet second action: a text link, so the page has one loud button. */
function HowLink() {
  return (
    <a
      href={YOUTUBE_URL}
      target="_blank"
      rel="noopener noreferrer"
      className="flex h-14 w-full items-center justify-center gap-2.5 whitespace-nowrap rounded-xl border-[1.5px] bg-transparent px-6 text-[15px] font-semibold transition-colors duration-200 hover:bg-black/[0.04] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0] sm:w-auto"
      style={{ color: NAVY, borderColor: "rgba(11,21,48,0.3)" }}
    >
      <span className="flex h-7 w-7 items-center justify-center rounded-full" style={{ backgroundColor: BLUE }}>
        <Play className="ml-0.5 h-3 w-3 text-white" fill="currentColor" strokeWidth={0} aria-hidden="true" />
      </span>
      See How It Works
    </a>
  );
}

function Faces() {
  return (
    <span className="flex" aria-hidden="true">
      {AVATARS.map((a, i) => (
        <span key={i} className="block h-7 w-7 overflow-hidden rounded-full ring-2 ring-white" style={{ marginLeft: i ? "-8px" : 0 }}>
          <AvatarFace a={a} />
        </span>
      ))}
    </span>
  );
}

/** A simple flat illustrated face - head, hair, smile, shoulders. */
function AvatarFace({ a }: { a: Avatar }) {
  return (
    <svg viewBox="0 0 40 40" width="100%" height="100%">
      <rect width="40" height="40" fill={a.bg} />
      {a.long && <path d="M10.5 19c0-8 4.2-12.6 9.5-12.6s9.5 4.6 9.5 12.6v11h-19z" fill={a.hair} />}
      <path d="M5 41c0-8.5 6.7-13 15-13s15 4.5 15 13z" fill={a.shirt} />
      <path d="M17 24h6v5.5c-1 1-5 1-6 0z" fill={a.skin} opacity="0.85" />
      <ellipse cx="20" cy="17.5" rx="7.6" ry="8.6" fill={a.skin} />
      {a.long ? (
        <path d="M12.2 16.5c.4-5.6 3.6-8.6 7.8-8.6s7.4 3 7.8 8.6c-2.4-2.8-5-3.9-7.8-3.9s-5.4 1.1-7.8 3.9z" fill={a.hair} />
      ) : (
        <path d="M12.3 16.2c-.2-5.9 3.3-9.3 7.7-9.3s7.9 3.4 7.7 9.3c-1-2.3-3.1-3.7-7.7-3.7s-6.7 1.4-7.7 3.7z" fill={a.hair} />
      )}
      {a.beard && <path d="M13.2 19.6c.6 4.8 3.3 6.6 6.8 6.6s6.2-1.8 6.8-6.6c-1.4 2.2-3.6 2.9-6.8 2.9s-5.4-.7-6.8-2.9z" fill={a.hair} />}
      <circle cx="17.1" cy="17.6" r="0.95" fill="#1A1A1A" />
      <circle cx="22.9" cy="17.6" r="0.95" fill="#1A1A1A" />
      <path d="M17.3 21.1c1.5 1.3 3.9 1.3 5.4 0" stroke={a.beard ? "#FFFFFF" : "#7A3E1D"} strokeWidth="0.95" strokeLinecap="round" fill="none" />
    </svg>
  );
}
