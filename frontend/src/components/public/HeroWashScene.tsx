import type { CSSProperties } from "react";

/**
 * The hero picture, drawn: a house door, an SUV and a Blussit captain with a
 * pressure gun. One 8-second loop tells the whole service without a word:
 * dusty car -> foam -> rinse -> clean and sparkling. Everything is SVG shapes
 * animated with CSS transforms/opacity (classes `ws-*` in index.css) - no video,
 * no images, no libraries - so it is a few KB and costs the phone nothing.
 * With reduced motion the loop is off and the car simply shows clean.
 *
 * The car is drawn in its own coordinates (x 48-368, ground at y 234) and placed
 * in the scene by one transform.
 */

const BODY = "M50 214 L48 184 Q49 162 70 146 L86 130 Q92 124 104 124 L246 124 Q256 124 264 132 L300 162 L350 168 Q364 170 366 186 L368 214 Z";
const WIN_REAR = "M100 134 L154 134 L154 162 L82 162 Q86 148 100 134Z";
const WIN_FRONT = "M162 134 L242 134 Q250 134 256 140 L284 162 L162 162Z";

/** A repeatable 0..1 sequence so server and browser draw the same foam. */
const seq = (i: number, salt: number) => {
  const v = Math.sin((i + 1) * 12.9898 + salt * 78.233) * 43758.5453;
  return v - Math.floor(v);
};

const FOAM = Array.from({ length: 54 }, (_, i) => ({
  cx: 54 + seq(i, 1) * 314,
  cy: 124 + seq(i, 2) * 92,
  r: 7 + seq(i, 3) * 9,
  d: (seq(i, 4) * 1.1).toFixed(2),
}));
const DROPS = Array.from({ length: 14 }, (_, i) => ({
  dx: -(10 + seq(i, 5) * 48),
  dy: -4 + seq(i, 6) * 26,
  r: 1.1 + seq(i, 7) * 1.5,
  d: (seq(i, 8) * 1.4).toFixed(2),
}));
const BUBBLES = Array.from({ length: 9 }, (_, i) => ({
  cx: 150 + seq(i, 9) * 230,
  cy: 120 + seq(i, 10) * 30,
  r: 2.5 + seq(i, 11) * 4,
  d: (seq(i, 12) * 2.5).toFixed(2),
}));
const SPARKLES: [number, number, number][] = [
  [102, 158, 0.0], [210, 132, 0.18], [286, 166, 0.3], [338, 176, 0.42], [150, 200, 0.12], [250, 200, 0.5],
];
const STAR = "M0 -9 C1 -3 3 -1 9 0 C3 1 1 3 0 9 C-1 3 -3 1 -9 0 C-3 -1 -1 -3 0 -9Z";

const vars = (o: Record<string, string | number>) => o as unknown as CSSProperties;

export function HeroWashScene({ className = "" }: { className?: string }) {
  return (
    <svg
      viewBox="0 28 480 272"
      className={`ws-scene block h-full w-full ${className}`}
      role="img"
      aria-label="A Blussit captain washing an SUV outside a home: dusty, then foam, then rinsed and sparkling clean"
      preserveAspectRatio="xMidYMid slice"
    >
      <defs>
        <linearGradient id="ws-sky" x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="#CFE6FF" />
          <stop offset="1" stopColor="#F7FBFF" />
        </linearGradient>
        <linearGradient id="ws-clean" x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="#FFFFFF" />
          <stop offset="0.7" stopColor="#F1F5FB" />
          <stop offset="1" stopColor="#D5DFEC" />
        </linearGradient>
        <linearGradient id="ws-dusty" x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="#CFC6B6" />
          <stop offset="1" stopColor="#A89C86" />
        </linearGradient>
        <linearGradient id="ws-glass" x1="0" x2="1" y1="0" y2="1">
          <stop offset="0" stopColor="#9EC3E8" />
          <stop offset="1" stopColor="#E3F0FC" />
        </linearGradient>
        <radialGradient id="ws-sun" cx="0.5" cy="0.5" r="0.5">
          <stop offset="0" stopColor="#FFE9A0" stopOpacity="0.95" />
          <stop offset="1" stopColor="#FFE9A0" stopOpacity="0" />
        </radialGradient>
        <clipPath id="ws-body">
          <path d={BODY} />
        </clipPath>
      </defs>

      {/* ---------------- the street ---------------- */}
      <rect y="0" width="480" height="300" fill="url(#ws-sky)" />
      <circle className="ws-sun" cx="408" cy="54" r="54" fill="url(#ws-sun)" />
      <circle cx="408" cy="54" r="20" fill="#FFE08A" />
      <g className="ws-cloud" fill="#fff" opacity="0.9">
        <ellipse cx="230" cy="52" rx="34" ry="11" />
        <ellipse cx="252" cy="44" rx="22" ry="12" />
        <ellipse cx="212" cy="46" rx="18" ry="9" />
      </g>
      <g className="ws-cloud ws-cloud-b" fill="#fff" opacity="0.8">
        <ellipse cx="330" cy="86" rx="26" ry="8" />
        <ellipse cx="346" cy="80" rx="16" ry="9" />
      </g>

      {/* trees */}
      <g>
        <rect x="446" y="150" width="6" height="84" fill="#7A5A3C" />
        <circle cx="449" cy="126" r="30" fill="#62B57C" />
        <circle cx="430" cy="146" r="22" fill="#7CC893" />
        <circle cx="468" cy="148" r="20" fill="#58A872" />
      </g>

      {/* the house, and its door: this is the doorstep */}
      <rect x="0" y="74" width="150" height="160" fill="#F6F0E5" />
      <polygon points="-12,76 76,30 164,76" fill="#2B3A55" />
      <rect x="84" y="100" width="40" height="36" rx="3" fill="#CFE3F7" stroke="#fff" strokeWidth="4" />
      <line x1="104" y1="100" x2="104" y2="136" stroke="#fff" strokeWidth="3" />
      <rect x="20" y="138" width="48" height="96" rx="3" fill="#0E1A33" />
      <rect x="27" y="146" width="34" height="30" rx="2" fill="#1E3358" />
      <circle cx="60" cy="190" r="2.6" fill="#E8B84A" />
      <rect x="10" y="230" width="68" height="8" rx="2" fill="#D7DDE8" />
      <rect x="2" y="104" width="22" height="14" rx="2" fill="#fff" />
      <text x="13" y="115" textAnchor="middle" fontSize="10" fontWeight="800" fill="#0E1A33" fontFamily="Sora, Inter, sans-serif">12</text>
      <g>
        <path d="M96 232 L98 212 L112 212 L114 232Z" fill="#C9733F" />
        <circle cx="105" cy="206" r="11" fill="#58A872" />
        <circle cx="98" cy="210" r="7" fill="#6BBE86" />
      </g>

      {/* the driveway and the car's shadow */}
      <rect x="0" y="232" width="480" height="68" fill="#E8EDF4" />
      <rect x="0" y="232" width="480" height="3" fill="#D3DAE6" />
      <g stroke="#DAE1EC" strokeWidth="1.5">
        <line x1="0" y1="262" x2="480" y2="262" />
        <line x1="60" y1="235" x2="40" y2="300" />
        <line x1="200" y1="235" x2="190" y2="300" />
        <line x1="340" y1="235" x2="350" y2="300" />
      </g>
      <ellipse cx="240" cy="233" rx="168" ry="7" fill="#0E1A33" opacity="0.16" />

      {/* ---------------- the SUV ---------------- */}
      <g transform="translate(73 21.4) scale(0.9)">
        {/* dusty paint, then clean paint fading in over it */}
        <path d={BODY} fill="url(#ws-dusty)" />
        <path className="ws-clean" d={BODY} fill="url(#ws-clean)" />
        {/* rocker panel + shoulder line */}
        <g clipPath="url(#ws-body)">
          <rect x="40" y="202" width="340" height="14" fill="#2A3347" opacity="0.92" />
          <path d="M56 156 Q200 142 356 170" fill="none" stroke="#fff" strokeOpacity="0.55" strokeWidth="2" />
        </g>
        {/* roof rails */}
        <path d="M100 120 L242 120" stroke="#3A4456" strokeWidth="3" strokeLinecap="round" />
        {/* glass */}
        <path d={WIN_REAR} fill="url(#ws-glass)" />
        <path d={WIN_FRONT} fill="url(#ws-glass)" />
        <path d="M112 134 L132 134 L104 162 L90 162Z" fill="#fff" opacity="0.28" />
        <path d="M176 134 L200 134 L172 162 L162 162Z" fill="#fff" opacity="0.28" />
        {/* doors, handles, mirror */}
        <g stroke="#9AA6BA" strokeWidth="1.4" fill="none">
          <path d="M158 134 L158 204" />
          <path d="M246 134 L246 204" />
        </g>
        <rect x="128" y="171" width="18" height="4.5" rx="2" fill="#6B778C" />
        <rect x="204" y="171" width="18" height="4.5" rx="2" fill="#6B778C" />
        <path d="M262 146 L274 148 L272 157 L262 156Z" fill="#E9EEF6" stroke="#9AA6BA" strokeWidth="1" />
        {/* lights, grille */}
        <path d="M340 170 L360 174 Q364 176 363 183 L338 179Z" fill="#FFF3BD" stroke="#E8C75A" strokeWidth="1.2" />
        <rect x="359" y="188" width="8" height="16" rx="1.5" fill="#1B2336" />
        <rect x="47" y="168" width="7" height="15" rx="2" fill="#E5484D" />

        {/* dust and mud: gone after the rinse */}
        <g className="ws-dirt">
          <path d={BODY} fill="#8E7F66" opacity="0.18" />
          <path d={WIN_REAR} fill="#9A8D78" opacity="0.5" />
          <path d={WIN_FRONT} fill="#9A8D78" opacity="0.5" />
          <g fill="#7A5F43" opacity="0.62">
            <ellipse cx="92" cy="198" rx="22" ry="6" />
            <ellipse cx="146" cy="200" rx="15" ry="5" />
            <ellipse cx="208" cy="198" rx="26" ry="6" />
            <ellipse cx="272" cy="196" rx="19" ry="5" />
            <ellipse cx="326" cy="199" rx="18" ry="5" />
            <path d="M170 180 q6 8 2 16 q-5 -6 -2 -16Z" />
            <path d="M236 178 q7 9 2 18 q-6 -7 -2 -18Z" />
            <circle cx="120" cy="186" r="3.5" />
            <circle cx="298" cy="184" r="3" />
            <circle cx="84" cy="172" r="2.6" />
          </g>
        </g>

        {/* wheels */}
        {[118, 292].map((x) => (
          <g key={x}>
            <circle cx={x} cy="208" r="32" fill="#161D2D" />
            <circle cx={x} cy="208" r="26" fill="#252E42" />
            <circle cx={x} cy="208" r="16" fill="#D3DAE6" />
            <g stroke="#8F9BB0" strokeWidth="3" strokeLinecap="round">
              <path d={`M${x} 194 L${x} 222`} />
              <path d={`M${x - 13} 203 L${x + 13} 213`} />
              <path d={`M${x + 13} 203 L${x - 13} 213`} />
            </g>
            <circle cx={x} cy="208" r="4.5" fill="#6B778C" />
          </g>
        ))}

        {/* foam, clipped to the car */}
        <g clipPath="url(#ws-body)">
          <g className="ws-foam">
            {FOAM.map((f, i) => (
              <circle
                key={i}
                className="ws-el ws-pop"
                cx={f.cx}
                cy={f.cy}
                r={f.r}
                fill="#fff"
                stroke="#C9DDF4"
                strokeWidth="1"
                style={vars({ animationDelay: `${f.d}s` })}
              />
            ))}
          </g>
        </g>

        {/* sparkles on the clean paint */}
        {SPARKLES.map(([x, y, d], i) => (
          <g key={i} transform={`translate(${x} ${y})`}>
            <path className="ws-el ws-star" d={STAR} fill="#fff" stroke="#FFC800" strokeWidth="1.4" style={vars({ animationDelay: `${d}s` })} />
          </g>
        ))}
      </g>

      {/* bubbles drifting up off the foam */}
      {BUBBLES.map((b, i) => (
        <circle
          key={i}
          className="ws-el ws-bubble"
          cx={73 + b.cx * 0.9}
          cy={21.4 + b.cy * 0.9}
          r={b.r}
          fill="#fff"
          fillOpacity="0.6"
          stroke="#8FBDF0"
          strokeWidth="0.9"
          style={vars({ animationDelay: `${b.d}s` })}
        />
      ))}

      {/* ---------------- the captain ---------------- */}
      <g className="ws-captain">
        {/* tank and hose */}
        <rect x="460" y="196" width="18" height="36" rx="3" fill="#FFC800" />
        <rect x="460" y="196" width="18" height="6" rx="2" fill="#E5AE00" />
        <path d="M466 192 Q469 186 474 192" fill="none" stroke="#1B2336" strokeWidth="2.4" />
        <path d="M464 198 C 452 176, 424 192, 410 160" fill="none" stroke="#222B3E" strokeWidth="2.4" />
        {/* legs and shoes */}
        <rect x="430" y="188" width="8" height="41" fill="#1D2538" />
        <rect x="442" y="188" width="8" height="41" fill="#1D2538" />
        <rect x="427" y="228" width="12" height="5" rx="2" fill="#0B0F1A" />
        <rect x="441" y="228" width="12" height="5" rx="2" fill="#0B0F1A" />
        {/* back arm */}
        <rect x="451" y="146" width="7" height="32" rx="3.5" fill="#151B2B" />
        <circle cx="454.5" cy="180" r="3.6" fill="#C68642" />
        {/* torso */}
        <rect x="426" y="141" width="28" height="48" rx="7" fill="#151B2B" />
        <text x="440" y="159" textAnchor="middle" fontSize="5.2" fontWeight="800" fill="#fff" letterSpacing="0.4" fontFamily="Sora, Inter, sans-serif">BLUSSIT</text>
        {/* head and cap */}
        <rect x="437" y="135" width="6" height="8" fill="#B07838" />
        <circle cx="440" cy="128" r="10" fill="#C68642" />
        <path d="M429 127 Q440 111 451 127Z" fill="#111827" />
        <path d="M429 125.5 L417 128 L429 130Z" fill="#111827" />
        {/* gun arm: sweeps gently while spraying */}
        <g className="ws-arm">
          <path d="M431 149 L419 163 L407 157" fill="none" stroke="#151B2B" strokeWidth="7" strokeLinecap="round" strokeLinejoin="round" />
          <circle cx="406.5" cy="156.5" r="4" fill="#C68642" />
          <path d="M408 156 L394 151" stroke="#FFC800" strokeWidth="5" strokeLinecap="round" />
          <circle cx="392.5" cy="150.5" r="2" fill="#1B2336" />
        </g>
      </g>

      {/* ---------------- the spray ---------------- */}
      <path className="ws-jet ws-jet-foam" d="M391 150 Q366 145 338 158" fill="none" stroke="#fff" strokeWidth="6" strokeLinecap="round" strokeDasharray="9 7" />
      <path className="ws-jet ws-jet-foam-soft" d="M391 150 Q366 145 338 158" fill="none" stroke="#D5E6FA" strokeWidth="11" strokeLinecap="round" opacity="0.5" />
      <path className="ws-jet ws-jet-water" d="M391 150 Q366 145 330 156" fill="none" stroke="#7DB9FF" strokeWidth="4" strokeLinecap="round" strokeDasharray="8 6" />
      <path className="ws-jet ws-jet-water-soft" d="M391 150 Q366 145 330 156" fill="none" stroke="#BCD9FF" strokeWidth="9" strokeLinecap="round" opacity="0.45" />
      <g className="ws-drops">
        {DROPS.map((d, i) => (
          <circle
            key={i}
            className="ws-el ws-drop"
            cx="392"
            cy="150"
            r={d.r}
            fill="#fff"
            stroke="#8FBDF0"
            strokeWidth="0.8"
            style={vars({ "--dx": `${d.dx}px`, "--dy": `${d.dy}px`, animationDelay: `${d.d}s` })}
          />
        ))}
      </g>
    </svg>
  );
}
