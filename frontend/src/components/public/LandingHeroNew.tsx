import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowRight, Car, Lock, Play, ShieldCheck, type LucideIcon } from "lucide-react";
import { WhatsAppFloatingButton } from "./WhatsAppFloatingButton";
import { HeroWashScene } from "./HeroWashScene";

// Brand palette (the approved v2 mockup): navy ink, one blue, one yellow for the action.
const NAVY = "#0E1A33";
const BLUE = "#0A66F0";
const MUTED = "#5F6878";
const YELLOW = "#FFD21F";
const LINE = "#E4E9F1";

// The number in the trust row. Change it here as it grows.
const BOOKINGS = { to: 300, suffix: "+" };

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
  { icon: Lock, label: "Secure Payment" },
  {
    icon: Car,
    label: (
      <>
        <span>
          <CountUp to={BOOKINGS.to} />
          {BOOKINGS.suffix} Cars Washed
        </span>
      </>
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
        <div className="relative aspect-[520/280] w-full overflow-hidden lg:aspect-auto lg:h-full lg:overflow-visible">
          <HeroWashScene />
        </div>
        <ProgressPill />
      </div>

      {/* ------------------------------- the copy ------------------------------- */}
      <div className="container-page relative z-10 w-full min-w-0 bg-white pb-8 pt-12 lg:flex lg:min-h-[inherit] lg:items-center lg:bg-transparent lg:px-6 lg:pb-10 lg:pt-[96px]">
        <div className="w-full lg:w-[40%] xl:w-[38%]">
          <h1
            id="hero-title"
            className="font-display text-[36px] font-extrabold leading-[1.06] tracking-[-0.03em] min-[400px]:text-[40px] lg:text-[52px] xl:text-[62px]"
            style={{ color: NAVY }}
          >
            Car Wash At
            <br />
            Your Doorstep
          </h1>
          <p className="mt-3 max-w-[32ch] text-balance text-[16px] leading-[1.5] lg:mt-4 lg:text-[18px]" style={{ color: MUTED }}>
            Professional wash at your parking spot in Indore.
          </p>

          <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:items-center sm:gap-5 lg:mt-8">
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
          </ul>
        </div>
      </div>
    </section>
  );
}

/** What the picture is doing right now, as dark glass on the driveway: four steps lit in turn
 *  and a gold bar, all on the scene's own CSS clock. */
function ProgressPill() {
  return (
    <div
      className="absolute bottom-0 left-4 z-20 translate-y-1/2 rounded-2xl bg-[#0B1530]/90 px-3.5 py-2.5 text-white shadow-[0_12px_32px_rgba(11,21,48,0.35)] ring-1 ring-white/10 backdrop-blur-md lg:bottom-4 lg:left-auto lg:right-5 lg:translate-y-0 lg:bg-[#0B1530]/80"
      aria-hidden="true"
    >
      <div className="flex items-center gap-2">
        <span className="relative flex h-2 w-2 shrink-0">
          <span className="ws-ping absolute inline-flex h-full w-full rounded-full bg-[#22C55E] opacity-70" />
          <span className="relative inline-flex h-2 w-2 rounded-full bg-[#22C55E]" />
        </span>
        <span className="text-[11px] font-semibold text-white/75">At Your Doorstep</span>
      </div>
      <ol className="mt-1.5 flex gap-3 text-[12.5px] font-bold leading-none">
        <li className="ws-s1">Arrive</li>
        <li className="ws-s2">Foam</li>
        <li className="ws-s3">Rinse</li>
        <li className="ws-s4">Shine</li>
      </ol>
      <div className="mt-2 h-[3px] overflow-hidden rounded-full bg-white/15">
        <div className="ws-bar h-full w-full rounded-full bg-[#FFD21F]" />
      </div>
    </div>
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
      className="flex min-h-11 items-center justify-center gap-2.5 whitespace-nowrap text-[15px] font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0]"
      style={{ color: NAVY }}
    >
      <span className="flex h-7 w-7 items-center justify-center rounded-full" style={{ backgroundColor: BLUE }}>
        <Play className="ml-0.5 h-3 w-3 text-white" fill="currentColor" strokeWidth={0} aria-hidden="true" />
      </span>
      See How It Works
    </a>
  );
}
