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
 * The hero: a drawn scene that washes a car (dusty, foam, rinse, sparkling) beside
 * as little text as possible. One <h1>, one loud button. On phones the scene comes
 * first, full width, then the copy; on laptops they sit side by side.
 * `offer` is the launch-offer strip, shown under the button.
 */
export function LandingHero({ onBook, offer }: { onBook: (serviceSlug?: string) => void; offer?: ReactNode }) {
  return (
    <section className="relative w-full overflow-hidden bg-white" aria-labelledby="hero-title">
      <WhatsAppFloatingButton />

      <div className="mx-auto grid w-full max-w-[1280px] grid-cols-[minmax(0,1fr)] lg:min-h-[600px] lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)] lg:items-center lg:gap-10 lg:px-6 xl:gap-16">
        {/* ------------------------------ the wash ------------------------------ */}
        <div className="relative aspect-[480/272] w-full overflow-hidden bg-[#EAF3FF] lg:order-last lg:rounded-[32px] lg:shadow-[0_24px_60px_rgba(14,26,51,0.14)]">
          <HeroWashScene />
          <SceneChip />
        </div>

        {/* ------------------------------- the copy ------------------------------- */}
        <div className="container-page w-full min-w-0 pb-8 pt-6 lg:px-0 lg:py-14">
          <h1
            id="hero-title"
            className="font-display text-[36px] font-extrabold leading-[1.06] tracking-[-0.03em] min-[400px]:text-[40px] lg:text-[56px] xl:text-[64px]"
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
                className="inline-flex items-center gap-1.5 rounded-full border bg-white px-3 py-1.5 text-[12.5px] font-semibold"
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

/** What the picture is doing right now, on the scene's own clock (CSS, no timers). */
function SceneChip() {
  return (
    <div className="absolute left-3 top-3 w-[152px] rounded-2xl bg-white/95 px-3 py-2 shadow-[0_6px_18px_rgba(15,30,60,0.18)] backdrop-blur" aria-hidden="true">
      <div className="flex items-center gap-2">
        <span className="relative flex h-2.5 w-2.5 shrink-0">
          <span className="ws-ping absolute inline-flex h-full w-full rounded-full bg-[#22C55E] opacity-60" />
          <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-[#22C55E]" />
        </span>
        <span className="text-[10.5px] font-semibold" style={{ color: MUTED }}>
          At Your Doorstep
        </span>
      </div>
      <div className="relative mt-1 h-[19px]">
        {["Captain Arrived", "Foam Wash", "Rinse", "Clean & Shining"].map((t, i) => (
          <span key={t} className={`ws-l${i + 1} absolute inset-0 text-[14px] font-extrabold leading-[19px]`} style={{ color: NAVY }}>
            {t}
          </span>
        ))}
      </div>
      <div className="mt-1.5 h-[3px] overflow-hidden rounded-full bg-[#E3EAF5]">
        <div className="ws-bar h-full w-full rounded-full" style={{ backgroundColor: BLUE }} />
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
