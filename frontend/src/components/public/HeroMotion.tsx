import { useEffect, useState } from "react";

/**
 * Ambient motion laid exactly over the hero photo, so the picture reads as a wash
 * happening right now: spray from the pressure gun, foam rising off the wheels and
 * gold sparkles winking across the clean bodywork. Plus a small status chip that
 * steps through the visit. Pure SVG + CSS transforms (no video, no
 * libraries); hidden entirely for people who ask for reduced motion.
 *
 * Coordinates are percentages of the photo. `phone` is the square shot, `wide` the
 * laptop shot (1747 x 900, so its y axis is scaled by 0.515). Both SVGs use
 * "slice"/exact aspect so they stay glued to the photo at every size.
 */

type Pt = [number, number];
type Layout = {
  id: string;
  /** SVG viewBox height for a 100-unit width. */
  h: number;
  nozzle: Pt;
  /** Stroke of the water stream, in viewBox units. */
  jet: number;
  sparkles: Pt[];
  bubbles: { x: [number, number]; y: [number, number]; n: number }[];
};

const PHONE: Layout = {
  id: "p",
  h: 100,
  nozzle: [76.5, 59.2],
  jet: 0.8,
  sparkles: [[52, 54], [50, 62], [70, 70], [86, 64], [42, 70], [62, 73]],
  bubbles: [
    { x: [50, 68], y: [88, 97], n: 7 },
    { x: [33, 45], y: [84, 92], n: 4 },
    { x: [56, 78], y: [57, 63], n: 4 },
  ],
};

const WIDE: Layout = {
  id: "w",
  h: 51.5,
  nozzle: [79.3, 41.5],
  jet: 0.42,
  sparkles: [[62, 37.5], [58, 48], [73, 57.5], [84, 50], [52, 60], [64, 66]],
  bubbles: [
    { x: [58, 71], y: [88, 96], n: 7 },
    { x: [44, 52], y: [82, 90], n: 4 },
    { x: [64, 80], y: [44, 50], n: 4 },
  ],
};

/** A repeatable 0..1 sequence, so server and browser render the same drops. */
const seq = (i: number, salt: number) => {
  const v = Math.sin((i + 1) * 12.9898 + salt * 78.233) * 43758.5453;
  return v - Math.floor(v);
};

const STAR = "M0 -1.7 C0.15 -0.5 0.5 -0.15 1.7 0 C0.5 0.15 0.15 0.5 0 1.7 C-0.15 0.5 -0.5 0.15 -1.7 0 C-0.5 -0.15 -0.15 -0.5 0 -1.7Z";
const CYCLE_SECONDS = 5.2;

function Scene({ layout, className }: { layout: Layout; className: string }) {
  const { h, nozzle, jet, sparkles, bubbles } = layout;
  const k = h / 100;
  const y = (v: number) => +(v * k).toFixed(2);

  const drops = Array.from({ length: 26 }, (_, i) => ({
    dx: -(3 + seq(i, 1) * 13),
    dy: y(-2 + seq(i, 2) * 9),
    r: 0.4 + seq(i, 3) * 0.6,
    delay: (i * 0.06 + seq(i, 4) * 0.2).toFixed(2),
    dur: (0.9 + seq(i, 5) * 0.7).toFixed(2),
  }));
  const foam = bubbles.flatMap((b, bi) =>
    Array.from({ length: b.n }, (_, i) => ({
      cx: b.x[0] + seq(i + bi * 9, 6) * (b.x[1] - b.x[0]),
      cy: y(b.y[0] + seq(i + bi * 9, 7) * (b.y[1] - b.y[0])),
      r: 0.9 + seq(i + bi * 9, 8) * 1.5,
      rise: -(5 + seq(i + bi * 9, 9) * 6) * (k < 1 ? 0.7 : 1),
      delay: (seq(i + bi * 9, 10) * 3).toFixed(2),
      dur: (2.2 + seq(i + bi * 9, 11) * 1.6).toFixed(2),
    })),
  );
  const [nx, ny] = nozzle;

  return (
    <svg
      viewBox={`0 0 100 ${h}`}
      preserveAspectRatio="xMidYMid slice"
      className={`hm-layer pointer-events-none absolute inset-0 h-full w-full ${className}`}
      aria-hidden="true"
      focusable="false"
    >

      {/* The jet: a soft cone from the gun towards the windscreen, pulsing. */}
      <polygon
        className="hm-cone"
        points={`${nx},${y(ny)} ${nx - 15},${y(ny - 2)} ${nx - 14},${y(ny + 6)}`}
        fill="#fff"
      />
      {/* The stream itself: dashes that run from the gun onto the glass. */}
      <path d={`M${nx} ${y(ny)} Q${nx - 8} ${y(ny - 1.5)} ${nx - 15} ${y(ny + 4)}`} fill="none" stroke="#fff" strokeOpacity="0.25" strokeWidth={jet * 2.4} strokeLinecap="round" />
      <path className="hm-jet" d={`M${nx} ${y(ny)} Q${nx - 8} ${y(ny - 1.5)} ${nx - 15} ${y(ny + 4)}`} fill="none" stroke="#fff" strokeWidth={jet} strokeLinecap="round" strokeDasharray={`${jet * 2.4} ${jet * 1.8}`} />
      {drops.map((d, i) => (
        <circle
          key={i}
          className="hm-el hm-drop"
          cx={nx}
          cy={y(ny)}
          r={d.r}
          fill="#fff"
          stroke="#8FC1FF"
          strokeWidth="0.12"
          style={{ ["--dx" as string]: `${d.dx}px`, ["--dy" as string]: `${d.dy}px`, animationDelay: `${d.delay}s`, animationDuration: `${d.dur}s` }}
        />
      ))}

      {/* Foam lifting off the wheels and the bonnet. */}
      {foam.map((f, i) => (
        <circle
          key={i}
          className="hm-el hm-foam"
          cx={f.cx}
          cy={f.cy}
          r={f.r}
          fill="#fff"
          fillOpacity="0.55"
          stroke="#7FB2F0"
          strokeWidth="0.2"
          style={{ ["--rise" as string]: `${f.rise}px`, animationDelay: `${f.delay}s`, animationDuration: `${f.dur}s` }}
        />
      ))}

      {/* The shine: gold sparkles winking across the clean paint, left to right. */}
      {[...sparkles].sort((p, q) => p[0] - q[0]).map(([sx, sy], i) => (
        <g key={i} transform={`translate(${sx} ${y(sy)}) scale(1.9)`}>
          <path
            className="hm-el hm-star"
            d={STAR}
            fill="#fff"
            stroke="#FFC800"
            strokeWidth="0.22"
            style={{ animationDuration: `${CYCLE_SECONDS}s`, animationDelay: `${(i * 0.75).toFixed(2)}s` }}
          />
        </g>
      ))}
    </svg>
  );
}

const STEPS = ["Captain Arrived", "Foam Wash", "Rinse & Shine"];

/** A status chip like a delivery app's: it walks through the visit so the page
 *  explains the service by itself. Static (first step) without motion. */
function StatusChip({ className = "" }: { className?: string }) {
  const [step, setStep] = useState(0);
  useEffect(() => {
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    const t = window.setInterval(() => setStep((s) => (s + 1) % STEPS.length), 2400);
    return () => window.clearInterval(t);
  }, []);
  return (
    <div className={`flex items-center gap-2.5 rounded-full bg-white/95 py-1.5 pl-2.5 pr-3.5 shadow-[0_4px_14px_rgba(15,30,60,0.2)] backdrop-blur ${className}`} role="status" aria-live="off">
      <span className="relative flex h-2.5 w-2.5">
        <span className="hm-ping absolute inline-flex h-full w-full rounded-full bg-[#22C55E] opacity-60" />
        <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-[#22C55E]" />
      </span>
      <span className="flex flex-col leading-tight">
        <span className="text-[10.5px] font-semibold text-[#5F6878]">At Your Doorstep</span>
        <span key={step} className="hm-step text-[13px] font-bold text-[#0E1A33]">
          {STEPS[step]}
        </span>
      </span>
      <span className="ml-1 flex gap-1" aria-hidden="true">
        {STEPS.map((_, i) => (
          <span key={i} className={`h-1 w-4 rounded-full transition-colors duration-300 ${i <= step ? "bg-[#0A66F0]" : "bg-[#DDE5F2]"}`} />
        ))}
      </span>
    </div>
  );
}

/** The two overlays (one per photo crop); the page shows the right one. */
export function HeroMotion() {
  return (
    <>
      <Scene layout={PHONE} className="lg:hidden" />
      <Scene layout={WIDE} className="hidden lg:block" />
    </>
  );
}

export { StatusChip as HeroStatusChip };
