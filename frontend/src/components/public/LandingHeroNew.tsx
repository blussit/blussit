import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowRight, Car, Droplets, Lock, Play, ShieldCheck, type LucideIcon } from "lucide-react";
import { WhatsAppFloatingButton } from "./WhatsAppFloatingButton";
import { HeroMotion, HeroStatusChip } from "./HeroMotion";

// Brand palette (the approved v2 mockup): navy ink, one blue, one yellow for the action.
const NAVY = "#0E1A33";
const BLUE = "#0A66F0";
const MUTED = "#5F6878";
const YELLOW = "#FFD21F";
const LINE = "#E4E9F1";

// One photo, three crops. Phones get the square shot (open sky, the captain and
// the car in one frame); laptops the wide shot. A single <picture> means a phone
// never downloads the desktop file and the page has one image and one <h1>.
const HERO_DESKTOP = "/img/hero-desktop-v2-1747.webp";
const HERO_DESKTOP_SMALL = "/img/hero-desktop-v2-1280.webp";
const HERO_MOBILE_SRCSET = "/img/hero-mobile-v2-720.webp 720w, /img/hero-mobile-v2-1080.webp 1080w, /img/hero-mobile-v2-1254.webp 1254w";
const HERO_FALLBACK = "/img/hero-mobile-v2-1080.webp";

// The numbers in the trust grid. Change them here as they grow.
const BOOKINGS = { to: 300, suffix: "+" };
const WATER_SAVED = { to: 15, suffix: "K+ L" };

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

type Point = { icon: LucideIcon; title: ReactNode; note: string };

/** What a first-time visitor wants settled before they book: who comes, how they
 *  pay, how big we are. Four short facts, each with a one-line note. */
const POINTS: Point[] = [
  { icon: ShieldCheck, title: "Verified Captains", note: "ID checked, in uniform" },
  { icon: Lock, title: "Secure Payment", note: "Safe online checkout" },
  {
    icon: Car,
    title: (
      <>
        <CountUp to={BOOKINGS.to} />
        {BOOKINGS.suffix} Cars Washed
      </>
    ),
    note: "Across Indore",
  },
  {
    icon: Droplets,
    title: (
      <>
        <CountUp to={WATER_SAVED.to} group={false} />
        {WATER_SAVED.suffix} Water Saved
      </>
    ),
    note: "Low-water foam wash",
  },
];

/** `offer` (phones/tablets only) sits under the Book button; the desktop strip is
 *  placed by the page. */
export function LandingHero({ onBook, offer }: { onBook: (serviceSlug?: string) => void; offer?: ReactNode }) {
  return (
    <section className="relative w-full overflow-hidden bg-white" aria-labelledby="hero-title">
      <WhatsAppFloatingButton />

      <div className="lg:relative lg:min-h-[640px] xl:min-h-[680px]">
        {/* ---------------------------- photo ---------------------------- */}
        {/* Phones/tablets: a full-width square under the navbar, nothing laid over it.
            Laptops: it fills the section, pinned right, and fades into white on the left. */}
        <div className="relative aspect-square w-full overflow-hidden sm:aspect-[4/3] lg:absolute lg:inset-0 lg:aspect-auto">
          {/* The stage is the photo's own box (square on phones, 1747x900 on laptops), so the
              motion layer lines up with the picture at every size; the slow zoom moves both. */}
          <div className="animate-hero-zoom absolute inset-0 origin-[70%_60%] lg:inset-y-0 lg:left-auto lg:right-0 lg:aspect-[1747/900] lg:origin-[75%_55%]">
            <picture>
              <source media="(min-width: 1440px)" srcSet={HERO_DESKTOP} />
              <source media="(min-width: 1024px)" srcSet={HERO_DESKTOP_SMALL} />
              <source media="(max-width: 1023px)" srcSet={HERO_MOBILE_SRCSET} sizes="100vw" />
              <img
                src={HERO_FALLBACK}
                alt="A uniformed Blussit captain washing a car at the customer's doorstep"
                fetchPriority="high"
                className="absolute inset-0 h-full w-full object-cover"
              />
            </picture>
            <HeroMotion />
          </div>
          <div
            className="pointer-events-none absolute inset-0 hidden xl:hidden lg:block"
            style={{ background: "linear-gradient(90deg, #FFFFFF 0%, rgba(255,255,255,0.96) 38%, rgba(255,255,255,0.82) 48%, rgba(255,255,255,0.3) 58%, rgba(255,255,255,0) 66%)" }}
          />
          <div
            className="pointer-events-none absolute inset-0 hidden xl:block"
            style={{ background: "linear-gradient(90deg, #FFFFFF 0%, rgba(255,255,255,0.95) 30%, rgba(255,255,255,0.75) 40%, rgba(255,255,255,0.25) 50%, rgba(255,255,255,0) 58%)" }}
          />
          <div className="pointer-events-none absolute inset-x-0 bottom-0 hidden h-24 bg-gradient-to-t from-white to-transparent lg:block" />
          <HeroStatusChip className="absolute left-3 top-3 lg:hidden" />
          {/* One callout on the photo: it names the person in it. */}
          <span className="absolute bottom-3 right-3 flex items-center gap-1.5 rounded-full bg-white py-1.5 pl-2 pr-3 text-[12px] font-semibold shadow-[0_4px_14px_rgba(15,30,60,0.22)] lg:bottom-20 lg:right-[5%] lg:text-[13px]" style={{ color: NAVY }}>
            <ShieldCheck className="h-4 w-4" style={{ color: BLUE }} strokeWidth={2.4} aria-hidden="true" />
            Verified Captain
          </span>
        </div>

        {/* ---------------------------- copy ---------------------------- */}
        <div className="container-page relative z-10 pb-8 pt-6 lg:flex lg:min-h-[640px] lg:items-center lg:py-14 xl:min-h-[680px]">
          <div className="w-full lg:w-[50%] lg:max-w-[560px] xl:w-[46%]">
            <h1
              id="hero-title"
              className="font-display text-[34px] font-extrabold leading-[1.08] tracking-[-0.03em] min-[400px]:text-[38px] lg:text-[52px] xl:text-[60px]"
              style={{ color: NAVY }}
            >
              Car Wash At
              <br />
              Your Doorstep
            </h1>
            <p className="mt-3 max-w-[32ch] text-balance text-[16px] leading-[1.5] lg:mt-4 lg:max-w-none lg:text-[18px]" style={{ color: MUTED }}>
              Professional wash at your parking spot in Indore.
            </p>

            <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:items-center sm:gap-5 lg:mt-8">
              <BookButton onClick={() => onBook()} className="h-14 w-full text-[17px] sm:w-[240px]" />
              <HowLink />
            </div>

            {/* Phones/tablets: the offer sits right under the action it belongs to. */}
            {offer && <div className="-mx-2 mt-4 lg:hidden">{offer}</div>}

            <TrustGrid className="mt-7 lg:mt-10" />
          </div>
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
      className={`flex items-center justify-center gap-2 whitespace-nowrap rounded-xl font-bold shadow-[0_8px_20px_rgba(255,200,0,0.32)] transition-transform hover:-translate-y-0.5 active:translate-y-0 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0] ${className}`}
      style={{ backgroundColor: YELLOW, color: NAVY }}
    >
      Book A Wash
      <ArrowRight className="h-[1.1em] w-[1.1em]" strokeWidth={2.5} aria-hidden="true" />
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
      className="flex min-h-11 items-center justify-center gap-2.5 text-[15px] font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0]"
      style={{ color: NAVY }}
    >
      <span className="flex h-7 w-7 items-center justify-center rounded-full" style={{ backgroundColor: BLUE }}>
        <Play className="ml-0.5 h-3 w-3 text-white" fill="currentColor" strokeWidth={0} aria-hidden="true" />
      </span>
      See How It Works
    </a>
  );
}

/** Four facts in a 2x2 grid: an icon, the fact, and a short note under it. */
function TrustGrid({ className = "" }: { className?: string }) {
  return (
    <ul className={`grid grid-cols-2 gap-x-4 gap-y-5 border-t pt-5 lg:max-w-[460px] ${className}`} style={{ borderColor: LINE }}>
      {POINTS.map(({ icon: Icon, title, note }, i) => (
        <li key={i} className="flex items-start gap-3">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl" style={{ backgroundColor: "#EAF2FF", color: BLUE }}>
            <Icon className="h-5 w-5" strokeWidth={2.2} aria-hidden="true" />
          </span>
          <span className="min-w-0">
            <span className="block text-[14px] font-bold leading-tight" style={{ color: NAVY }}>
              {title}
            </span>
            <span className="mt-0.5 block text-[12.5px] leading-snug" style={{ color: MUTED }}>
              {note}
            </span>
          </span>
        </li>
      ))}
    </ul>
  );
}
