import { useEffect, useState, type CSSProperties } from "react";

/**
 * The hero picture, drawn: a home's front door, an SUV and a Blussit captain with a
 * pressure washer. One 8-second loop tells the whole service without a word:
 * muddy car -> foam -> rinse -> clean and gleaming. SVG shapes animated with CSS
 * transforms/opacity (classes `ws-*` in index.css): no video, no libraries, a few KB.
 * Reduced motion: the loop is off and the car simply shows clean.
 *
 * Coordinates: the scene is 570 x 280 (x from -50: empty sky and drive on the left, so a fade there never touches the house). The car is drawn in its own 620 x 250 space
 * (ground at y 240) and placed by one transform; the sky is the page's, so the
 * picture melts into the section behind it.
 */

/* ------------------------------ the car (local space) ------------------------------ */
/* A boxy, open-road 4x4 in the Thar's shape: upright windscreen, flat hard top and bonnet,
   squared flares, the spare on the tailgate. No maker's badge. */
const BODY =
  "M66 196 L66 26 C66 16 73 10 84 10 L338 10 C350 10 357 15 361 25 L389 103 L538 108 " +
  "C551 109 558 115 558 126 L558 190 C558 194 554 196 548 196 Z";
const WIN_REAR = "M86 31 C86 27 89 24 94 24 L196 24 L196 94 L94 94 C89 94 86 91 86 87 Z";
const WIN_FRONT = "M214 24 L334 24 C341 24 345 27 347 32 L370 94 L214 94 Z";
/** Flat-topped flares, wider than the wheel: rear, then front (which runs on to the nose). */
const FLARES = [
  "M96 194 L108 142 C110 132 118 126 128 126 L204 126 C214 126 221 132 224 142 L236 194 L220 194 L210 148 C208 141 204 138 197 138 L136 138 C129 138 125 141 123 148 L112 194 Z",
  "M410 194 L424 140 C427 129 436 122 448 122 L544 122 C560 122 570 130 572 144 L572 154 L540 154 L534 146 C531 141 527 138 520 138 L450 138 C443 138 439 141 437 148 L426 194 Z",
];
const WELLS = [
  "M112 194 L123 148 C125 141 129 138 136 138 L197 138 C204 138 208 141 210 148 L220 194 Z",
  "M426 194 L437 148 C439 141 443 138 450 138 L520 138 C527 138 531 141 534 146 L540 194 Z",
];
const SPARE = "M44 66 C44 60 49 56 55 56 L66 56 L66 168 L55 168 C49 168 44 164 44 158 Z";
const WHEELS: [number, number][] = [[166, 188], [482, 188]];
/** Repeatable 0..1 sequence: server and browser draw identical mud and foam. */
const seq = (i: number, salt: number) => {
  const v = Math.sin((i + 1) * 12.9898 + salt * 78.233) * 43758.5453;
  return v - Math.floor(v);
};
const vars = (o: Record<string, string | number>) => o as unknown as CSSProperties;

const SPLATTER = Array.from({ length: 110 }, (_, i) => {
  const x = 22 + seq(i, 1) * 580;
  const lift = Math.pow(seq(i, 2), 2.2) * 86;
  return { x, y: 212 - lift, r: 0.7 + seq(i, 3) * 2.6 * (1 - lift / 120) };
});
const STREAKS = Array.from({ length: 13 }, (_, i) => {
  const x = 40 + seq(i, 4) * 540;
  const y = 118 + seq(i, 5) * 22;
  return { d: `M${x.toFixed(1)} ${y.toFixed(1)} q${(seq(i, 6) * 6 - 3).toFixed(1)} ${(14 + seq(i, 7) * 14).toFixed(1)} ${(seq(i, 8) * 4 - 2).toFixed(1)} ${(34 + seq(i, 9) * 36).toFixed(1)}`, w: 1.6 + seq(i, 10) * 2.6 };
});
const FOAM = Array.from({ length: 150 }, (_, i) => {
  const cx = 20 + seq(i, 11) * 590;
  const cy = 10 + Math.pow(seq(i, 12), 0.8) * 188;
  return { cx, cy, r: 5 + seq(i, 13) * 9, d: ((1 - cx / 620) * 0.8 + seq(i, 14) * 0.08).toFixed(2) };
});
const TYRE = 52;
const TYRE_FOAM = WHEELS.flatMap(([x, y], w) =>
  Array.from({ length: 34 }, (_, i) => {
    const k = w * 34 + i;
    const at = seq(k, 22) * Math.PI * 2;
    const out = Math.sqrt(seq(k, 23)) * (TYRE - 6);
    const cx = x + Math.cos(at) * out;
    return { cx, cy: y + Math.sin(at) * out, r: 6 + seq(k, 24) * 8, d: ((1 - cx / 620) * 0.8 + seq(k, 25) * 0.08).toFixed(2) };
  }),
);
const SPARKS: [number, number, number][] = [
  [128, 42, 0.0], [252, 18, 0.14], [334, 58, 0.26], [446, 114, 0.4], [540, 134, 0.52], [330, 150, 0.34], [96, 140, 0.1],
];
const STAR = "M0 -11 C1.2 -3.6 3.6 -1.2 11 0 C3.6 1.2 1.2 3.6 0 11 C-1.2 3.6 -3.6 1.2 -11 0 C-3.6 -1.2 -1.2 -3.6 0 -11Z";
const DROPS = Array.from({ length: 16 }, (_, i) => ({
  dx: -(6 + seq(i, 15) * 40), dy: -2 + seq(i, 16) * 26, r: 0.9 + seq(i, 17) * 1.5, d: (seq(i, 18) * 1.1).toFixed(2),
}));
const RUN = Array.from({ length: 8 }, (_, i) => ({ x: 130 + seq(i, 19) * 280, d: (seq(i, 20) * 1.8).toFixed(2), r: 0.9 + seq(i, 21) * 0.9 }));

function Wheel({ x, y, p }: { x: number; y: number; p: string }) {
  return (
    <g transform={`translate(${x} ${y}) scale(1.18)`}>
      <circle r="44" fill="#1A1D24" />
      {/* tread blocks and sidewall */}
      <circle r="41.5" fill="none" stroke="#05060A" strokeWidth="5" strokeDasharray="7 4.6" />
      <circle r="36" fill="none" stroke="#333946" strokeWidth="1.6" />
      <circle r="28" fill={`url(#${p}-rim)`} />
      <circle r="25" fill="#20252F" />
      {[0, 60, 120, 180, 240, 300].map((a) => (
        <g key={a} transform={`rotate(${a})`}>
          <path d="M-3.6 -7 L-5.4 -24 L5.4 -24 L3.6 -7Z" fill={`url(#${p}-spoke)`} />
          <path d="M-3.6 -7 L-5.4 -24" stroke="#fff" strokeOpacity="0.6" strokeWidth="0.9" />
          <circle cy="-12.5" r="1.3" fill="#12151C" />
        </g>
      ))}
      <circle r="26" fill="none" stroke="#fff" strokeOpacity="0.3" strokeWidth="1" />
      <circle r="8.5" fill="#12151C" />
      <circle r="5" fill="#AEB8C8" />
      {/* brake dust, gone after the wash */}
      <g className="ws-dirt">
        <circle r="28" fill="#7A5E43" opacity="0.5" />
        <path d="M-42 13 A44 44 0 0 0 42 13 Q28 32 0 34 Q-28 32 -42 13Z" fill="#5A4430" opacity="0.8" />
      </g>
    </g>
  );
}

function Defs({ p }: { p: string }) {
  return (
    <defs>
        <radialGradient id={`${p}-sun`} cx="0.5" cy="0.5" r="0.5">
          <stop offset="0" stopColor="#FFF1B8" stopOpacity="0.95" />
          <stop offset="1" stopColor="#FFF1B8" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={`${p}-paint`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="#3B4150" />
          <stop offset="0.4" stopColor="#141821" />
          <stop offset="0.56" stopColor="#272D3A" />
          <stop offset="0.74" stopColor="#0E1117" />
          <stop offset="1" stopColor="#05070B" />
        </linearGradient>
        <linearGradient id={`${p}-mudpaint`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="#56524B" />
          <stop offset="0.55" stopColor="#4F473B" />
          <stop offset="1" stopColor="#5E4A30" />
        </linearGradient>
        <linearGradient id={`${p}-roof`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="#414857" />
          <stop offset="0.35" stopColor="#1A1E27" />
          <stop offset="1" stopColor="#0B0D12" />
        </linearGradient>
        <linearGradient id={`${p}-mud`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="#7A5A3B" />
          <stop offset="1" stopColor="#3F2E1E" />
        </linearGradient>
        <linearGradient id={`${p}-glass`} x1="0" x2="1" y1="0" y2="1">
          <stop offset="0" stopColor="#16233F" />
          <stop offset="0.55" stopColor="#355A8C" />
          <stop offset="1" stopColor="#9DC3EE" />
        </linearGradient>
        <linearGradient id={`${p}-rim`} x1="0" x2="1" y1="0" y2="1">
          <stop offset="0" stopColor="#F2F5FA" />
          <stop offset="1" stopColor="#8E9AAE" />
        </linearGradient>
        <linearGradient id={`${p}-spoke`} x1="0" x2="1" y1="0" y2="0">
          <stop offset="0" stopColor="#E6ECF4" />
          <stop offset="1" stopColor="#8794A9" />
        </linearGradient>
        <linearGradient id={`${p}-lamp`} x1="0" x2="1" y1="0" y2="1">
          <stop offset="0" stopColor="#FFFFFF" />
          <stop offset="1" stopColor="#CFE0F3" />
        </linearGradient>
        <linearGradient id={`${p}-tail`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="#FF5A5F" />
          <stop offset="1" stopColor="#A6121C" />
        </linearGradient>
        <linearGradient id={`${p}-gloss`} x1="0" x2="1" y1="0" y2="0">
          <stop offset="0" stopColor="#fff" stopOpacity="0" />
          <stop offset="0.5" stopColor="#fff" stopOpacity="0.95" />
          <stop offset="1" stopColor="#fff" stopOpacity="0" />
        </linearGradient>
        <linearGradient id={`${p}-ground`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="#E7ECF3" />
          <stop offset="1" stopColor="#D7DFEA" />
        </linearGradient>
        <radialGradient id={`${p}-shadow`} cx="0.5" cy="0.5" r="0.5">
          <stop offset="0" stopColor="#0E1A33" stopOpacity="0.45" />
          <stop offset="1" stopColor="#0E1A33" stopOpacity="0" />
        </radialGradient>
        <clipPath id={`${p}-body`}>
          <path d={BODY} />
        </clipPath>
        <clipPath id={`${p}-tyres`}>
          <path d={SPARE} />
          {WHEELS.map(([x, y]) => (
            <circle key={x} cx={x} cy={y} r={TYRE} />
          ))}
        </clipPath>
        <clipPath id={`${p}-greenhouse`}>
          <path d={WIN_REAR} />
          <path d={WIN_FRONT} />
        </clipPath>
    </defs>
  );
}

function Sky({ p }: { p: string }) {
  return (
    <>
      {/* ---------------- sky, far away ---------------- */}
      <circle className="ws-sun" cx="436" cy="52" r="64" fill={`url(#${p}-sun)`} />
      <circle cx="436" cy="52" r="19" fill="#FFE9A0" />
      <g className="ws-cloud" fill="#fff" opacity="0.92">
        <ellipse cx="250" cy="46" rx="38" ry="10" />
        <ellipse cx="272" cy="38" rx="24" ry="12" />
        <ellipse cx="230" cy="40" rx="20" ry="8" />
      </g>
      <g className="ws-cloud ws-cloud-b" fill="#fff" opacity="0.8">
        <ellipse cx="352" cy="92" rx="28" ry="7.5" />
        <ellipse cx="370" cy="86" rx="17" ry="8.5" />
      </g>

    </>
  );
}

function Background() {
  return (
    <>
      {/* trees behind the wall */}
      <g>
        <rect x="476" y="136" width="7" height="80" fill="#7A5A3C" />
        <circle cx="480" cy="112" r="34" fill="#5FB57C" />
        <circle cx="458" cy="134" r="24" fill="#7BC993" />
        <circle cx="504" cy="136" r="22" fill="#52A86E" />
        <circle cx="486" cy="98" r="18" fill="#76C790" />
        <circle cx="300" cy="172" r="26" fill="#6CBF86" opacity="0.9" />
        <circle cx="326" cy="178" r="20" fill="#58AE72" opacity="0.9" />
      </g>

      {/* ---------------- the house ---------------- */}
      <rect x="18" y="66" width="152" height="150" fill="#F6F0E5" />
      <g stroke="#E8DFCE" strokeWidth="1">
        {[82, 98, 114, 130, 146, 162, 178, 194].map((y) => (
          <line key={y} x1="18" y1={y} x2="170" y2={y} />
        ))}
      </g>
      <polygon points="2,68 94,12 186,68" fill="#2B3A55" />
      <polygon points="14,68 94,20 174,68" fill="#34476B" />
      <rect x="2" y="66" width="184" height="5" fill="#222E47" />
      <rect x="102" y="92" width="46" height="42" rx="2" fill="#D6E8FA" stroke="#fff" strokeWidth="4" />
      <line x1="125" y1="92" x2="125" y2="134" stroke="#fff" strokeWidth="3" />
      <line x1="102" y1="113" x2="148" y2="113" stroke="#fff" strokeWidth="3" />
      <path d="M104 94 L124 94 L104 114Z" fill="#fff" opacity="0.5" />
      <rect x="98" y="134" width="54" height="5" rx="1.5" fill="#E6DCC8" />
      {/* the front door: this is the doorstep */}
      <rect x="32" y="118" width="50" height="98" rx="3" fill="#0E1A33" />
      <rect x="39" y="126" width="36" height="32" rx="2" fill="#1E3358" />
      <rect x="39" y="164" width="36" height="42" rx="2" fill="#16264A" />
      <path d="M41 128 L58 128 L41 146Z" fill="#fff" opacity="0.14" />
      <circle cx="72" cy="170" r="2.8" fill="#E8B84A" />
      <rect x="22" y="212" width="72" height="9" rx="2" fill="#D3DAE6" />
      <rect x="22" y="212" width="72" height="2" fill="#EEF2F8" />
      <rect x="40" y="100" width="26" height="14" rx="2" fill="#fff" />
      <text x="53" y="111" textAnchor="middle" fontSize="10.5" fontWeight="800" fill="#0E1A33" fontFamily="Sora, Inter, sans-serif">12</text>
      <rect x="86" y="112" width="6" height="10" rx="2" fill="#E8B84A" />
      <g>
        <path d="M104 214 L107 190 L125 190 L128 214Z" fill="#C9733F" />
        <rect x="103" y="188" width="26" height="5" rx="2" fill="#B5622F" />
        <circle cx="116" cy="178" r="13" fill="#58A872" />
        <circle cx="106" cy="184" r="8" fill="#6BBE86" />
        <circle cx="127" cy="184" r="8" fill="#4F9C69" />
        <circle cx="112" cy="173" r="3" fill="#FF8FA3" />
        <circle cx="123" cy="177" r="3" fill="#FFD21F" />
      </g>

      {/* garden wall */}
      <rect x="170" y="176" width="350" height="40" fill="#EDF0F5" />
      <rect x="170" y="172" width="350" height="6" fill="#DDE3EC" />
      {[230, 330, 430].map((x) => (
        <rect key={x} x={x} y="172" width="8" height="44" fill="#E2E8F0" />
      ))}

    </>
  );
}

function GroundWide({ p }: { p: string }) {
  return (
    <>
      {/* ---------------- the ground ---------------- */}
      <rect x="-60" y="214" width="600" height="66" fill={`url(#${p}-ground)`} />
      <rect x="-60" y="214" width="600" height="3" fill="#C9D2DF" />
      <g stroke="#CBD4E1" strokeWidth="1.2">
        <line x1="-60" y1="246" x2="540" y2="246" />
        <line x1="70" y1="217" x2="42" y2="280" />
        <line x1="190" y1="217" x2="178" y2="280" />
        <line x1="330" y1="217" x2="334" y2="280" />
        <line x1="460" y1="217" x2="490" y2="280" />
      </g>
    </>
  );
}

function Unit({ p }: { p: string }) {
  return (
    <>
      <ellipse cx="260" cy="222" rx="170" ry="11" fill={`url(#${p}-shadow)`} />
      <ellipse cx="183" cy="222.5" rx="30" ry="3.4" fill="#0E1A33" opacity="0.35" />
      <ellipse cx="341" cy="222.5" rx="30" ry="3.4" fill="#0E1A33" opacity="0.35" />
      {/* run-off collecting on the drive after the rinse */}
      <ellipse className="ws-el ws-puddle" cx="250" cy="231" rx="140" ry="8" fill="#BFDDFB" opacity="0.8" />
      <ellipse className="ws-el ws-puddle" cx="250" cy="231" rx="90" ry="4" fill="#fff" opacity="0.6" />

      {/* ---------------- the 4x4 ---------------- */}
      <g transform="translate(100 102) scale(0.5)">
        {/* spare wheel on the tailgate, seen edge on */}
        <path d={SPARE} fill="#15181F" />
        <path d="M46 74 L62 74 M45 90 L62 90 M45 106 L62 106 M45 122 L62 122 M45 138 L62 138 M46 154 L62 154" stroke="#353C4A" strokeWidth="5" strokeLinecap="round" />

        {/* two coats of paint: muddy underneath, clean fading in over it while the foam hides it */}
        <path d={BODY} fill={`url(#${p}-mudpaint)`} />
        <path d={BODY} fill="none" stroke="#3A2E1E" strokeWidth="1.6" strokeLinejoin="round" />
        <g className="ws-clean">
          <path d={BODY} fill={`url(#${p}-paint)`} />
          <path d={BODY} fill="none" stroke="#04060A" strokeWidth="2" strokeLinejoin="round" />
          <g clipPath={`url(#${p}-body)`}>
            {/* the flat panels catch the sky in straight bands */}
            <path d="M66 112 L558 118 L558 125 L66 121Z" fill="#fff" opacity="0.22" />
            <path d="M232 146 L404 146 L396 162 L240 162Z" fill="#8FB4E8" opacity="0.14" />
            <path d="M392 106 L540 111 L552 116 L394 113Z" fill="#fff" opacity="0.28" />
          </g>
        </g>

        {/* hard top: flat, with its seam and rain gutter */}
        <path d="M66 26 C66 16 73 10 84 10 L338 10 C350 10 357 15 361 25 L362 28 L66 28Z" fill={`url(#${p}-roof)`} />
        <path d="M78 16 L344 16" stroke="#fff" strokeOpacity="0.35" strokeWidth="1.6" strokeLinecap="round" />
        <path d="M70 103 L386 103" stroke="#05070B" strokeWidth="3" />
        <path d="M70 106 L386 106" stroke="#fff" strokeOpacity="0.22" strokeWidth="1.2" />

        {/* squared glass */}
        <path d={WIN_REAR} fill={`url(#${p}-glass)`} stroke="#05070B" strokeWidth="5" strokeLinejoin="round" />
        <path d={WIN_FRONT} fill={`url(#${p}-glass)`} stroke="#05070B" strokeWidth="5" strokeLinejoin="round" />
        <g clipPath={`url(#${p}-greenhouse)`} opacity="0.34">
          <path d="M100 96 L150 22 L174 22 L124 96Z" fill="#fff" />
          <path d="M228 96 L278 22 L298 22 L248 96Z" fill="#fff" />
          <path d="M300 96 L340 36 L350 36 L314 96Z" fill="#fff" />
        </g>

        {/* door, its outside hinges and handle */}
        <path d="M208 20 L343 20 C350 20 354 24 356 30 L380 101 L380 186 L208 186 Z" fill="none" stroke="#fff" strokeOpacity="0.2" strokeWidth="1.6" strokeLinejoin="round" />
        <rect x="370" y="114" width="16" height="9" rx="2" fill="#3A4150" />
        <rect x="370" y="160" width="16" height="9" rx="2" fill="#3A4150" />
        <rect x="222" y="116" width="34" height="9" rx="3" fill="#8D97A8" />
        <rect x="222" y="121" width="34" height="4" rx="2" fill="#0A0D13" />

        {/* mirror on its arm */}
        <path d="M378 92 L392 100" stroke="#0A0D13" strokeWidth="6" strokeLinecap="round" />
        <path d="M386 66 C386 61 390 59 396 59 L406 60 C411 61 412 65 412 70 L411 96 C411 101 408 103 403 103 L392 102 C387 101 386 98 386 93 Z" fill="#161A22" stroke="#4A5263" strokeWidth="1.4" />

        {/* upright nose: lamp, slotted grille, indicator */}
        <path d="M546 116 L558 118 L558 160 L546 158Z" fill="#05070B" />
        {[122, 130, 138, 146, 154].map((y) => (
          <line key={y} x1="548" y1={y} x2="557" y2={y + 1} stroke="#7E899C" strokeWidth="2.4" />
        ))}
        <ellipse cx="549" cy="111" rx="9" ry="7" fill={`url(#${p}-lamp)`} stroke="#8D97A8" strokeWidth="1.4" />
        {/* bonnet latch and tail lamp */}
        <rect x="500" y="104" width="14" height="8" rx="3" fill="#0A0D13" />
        <rect x="68" y="112" width="12" height="42" rx="3" fill={`url(#${p}-tail)`} stroke="#4A0810" strokeWidth="1" />
        <rect x="71" y="138" width="6" height="12" rx="2" fill="#FFD7A0" opacity="0.8" />

        {/* bumpers, side step */}
        <path d="M50 174 L106 174 L110 198 L56 198 C52 198 50 195 50 191 Z" fill="#20242E" stroke="#3B4252" strokeWidth="1.4" />
        <path d="M540 164 L584 164 C590 164 592 168 592 174 L590 190 C589 195 585 198 578 198 L540 198 Z" fill="#20242E" stroke="#3B4252" strokeWidth="1.4" />
        <path d="M548 188 L586 188 L580 198 L548 198Z" fill="#B8C2D2" />
        <rect x="574" y="170" width="11" height="6" rx="2" fill="#FFF1BF" />
        <rect x="232" y="190" width="180" height="12" rx="5" fill="#20242E" stroke="#444C5D" strokeWidth="1.4" />
        <path d="M242 193 L402 193" stroke="#8D97A8" strokeWidth="1.6" strokeDasharray="10 6" />

        {/* wheel wells, then the flat flares over them */}
        {WELLS.map((d) => (
          <path key={d} d={d} fill="#04060A" />
        ))}
        {FLARES.map((d) => (
          <path key={d} d={d} fill="#272C37" stroke="#4A5263" strokeWidth="1.6" strokeLinejoin="round" />
        ))}
        <path d="M526 127 L548 127 C553 127 556 130 556 134 L528 134 Z" fill="#FFAE2B" />

        {/* ---- mud, dust, grime: visible and heavy, and gone after the rinse ---- */}
        <g className="ws-dirt">
          <path d={BODY} fill="#9C8A6D" opacity="0.3" />
          <g clipPath={`url(#${p}-body)`}>
            <path
              d="M60 200 L60 160 C78 150 96 168 120 158 C142 150 158 166 186 160 C206 156 222 146 244 156 C268 166 286 150 312 158 C336 166 354 148 380 156 C406 164 424 150 448 160 C470 170 488 152 514 158 C538 164 550 150 562 156 L562 200 Z"
              fill={`url(#${p}-mud)`}
              opacity="0.92"
            />
            {STREAKS.map((t, i) => (
              <path key={i} d={t.d} fill="none" stroke="#7A5E43" strokeWidth={t.w} strokeLinecap="round" opacity="0.45" />
            ))}
            {SPLATTER.map((m, i) => (
              <circle key={i} cx={m.x} cy={m.y - 14} r={m.r} fill="#7A5A3B" opacity="0.75" />
            ))}
          </g>
          <path d={WIN_REAR} fill="#B9A987" opacity="0.62" />
          <path d={WIN_FRONT} fill="#B9A987" opacity="0.62" />
          {FLARES.map((d) => (
            <path key={d} d={d} fill="#8A7050" opacity="0.55" />
          ))}
          <path d={SPARE} fill="#8A7050" opacity="0.45" />
        </g>

        {/* wheels */}
        {WHEELS.map(([x, y]) => (
          <Wheel key={x} x={x} y={y} p={p} />
        ))}

        {/* foam, clipped to the car, popping up front-to-back and washing away the same way */}
        <g clipPath={`url(#${p}-body)`}>
          <path className="ws-blanket" d={BODY} fill="#fff" fillOpacity="0.5" />
          {FOAM.map((f, i) => (
            <g key={i}>
              <circle className="ws-el ws-pop" cx={f.cx} cy={f.cy} r={f.r} fill="#fff" stroke="#CFE0F3" strokeWidth="1.1" style={vars({ animationDelay: `${f.d}s` })} />
            </g>
          ))}
        </g>

        {/* and over the tyres and the spare */}
        <g clipPath={`url(#${p}-tyres)`}>
          <g className="ws-blanket">
            <path d={SPARE} fill="#fff" fillOpacity="0.55" />
            {WHEELS.map(([x, y]) => (
              <circle key={x} cx={x} cy={y} r={TYRE} fill="#fff" fillOpacity="0.5" />
            ))}
          </g>
          {TYRE_FOAM.map((f, i) => (
            <circle key={i} className="ws-el ws-pop" cx={f.cx} cy={f.cy} r={f.r} fill="#fff" stroke="#CFE0F3" strokeWidth="1.1" style={vars({ animationDelay: `${f.d}s` })} />
          ))}
        </g>

        {/* the glint that runs along clean paint, then a few stars */}
        <g clipPath={`url(#${p}-body)`}>
          <rect className="ws-gloss" x="-90" y="0" width="110" height="240" fill={`url(#${p}-gloss)`} transform="skewX(-22)" />
        </g>
        {SPARKS.map(([x, y, d], i) => (
          <g key={i} transform={`translate(${x} ${y})`}>
            <path className="ws-el ws-star" d={STAR} fill="#fff" stroke="#FFC800" strokeWidth="1.6" style={vars({ animationDelay: `${d}s` })} />
          </g>
        ))}
      </g>

      {/* water running off the sills while it rinses */}
      {RUN.map((r, i) => (
        <circle key={i} className="ws-el ws-run" cx={100 + r.x * 0.5} cy="203" r={r.r} fill="#9CCBFF" style={vars({ animationDelay: `${r.d}s` })} />
      ))}

      {/* ---------------- the pressure washer, with the logo ---------------- */}
      <path d="M473 170 C 486 150 440 174 414 148" fill="none" stroke="#1A2030" strokeWidth="3.2" strokeLinecap="round" />
      <g transform="translate(466 215) scale(1.4)">
        <path d="M2 0 L2 -46 Q2 -50 6 -50 L28 -50 Q32 -50 32 -46 L32 0" fill="none" stroke="#FFC800" strokeWidth="3" strokeLinecap="round" />
        <rect x="4" y="-42" width="26" height="38" rx="4" fill="#16203A" />
        <rect x="4" y="-42" width="26" height="5" rx="2.5" fill="#26376A" />
        <rect x="6.4" y="-31" width="21.2" height="11.5" rx="2" fill="#fff" />
        <image href="/img/logo-black-480.webp" x="7.6" y="-27.6" width="18.8" height="2.45" preserveAspectRatio="xMidYMid meet" />
        <rect x="9" y="-23.6" width="16" height="1.3" rx="0.65" fill="#FFC800" />
        <circle cx="25" cy="-37" r="2.6" fill="#E8EDF4" />
        <circle cx="25" cy="-37" r="1.1" fill="#E5484D" />
        <rect x="8" y="-15.5" width="18" height="4.5" rx="1.6" fill="#0F1626" />
        <circle cx="12" cy="-7.5" r="7.5" fill="#10141E" />
        <circle cx="12" cy="-7.5" r="3.4" fill="#8F9BB0" />
        <rect x="26" y="-7" width="6" height="4" rx="1.6" fill="#10141E" />
      </g>

      {/* ---------------- the captain ---------------- */}
      <g className="ws-captain">
        {/* back arm and legs */}
        <path d="M455 130 L459 147 L453 158" fill="none" stroke="#141A28" strokeWidth="9" strokeLinecap="round" strokeLinejoin="round" />
        <circle cx="452.5" cy="159.5" r="4.2" fill="#0A0E16" />
        <path d="M446 160 L450 215" stroke="#1A2133" strokeWidth="11.5" strokeLinecap="round" />
        <path d="M437 160 L432 215" stroke="#1F283D" strokeWidth="12" strokeLinecap="round" />
        <path d="M424 214 L441 214 Q445 218 444 223 L423 223 Q422 217 424 214Z" fill="#0A0E16" />
        <path d="M444 214 L461 214 Q464 218 463 223 L443 223 Q442 217 444 214Z" fill="#0A0E16" />
        {/* torso, with the real logo on the chest */}
        <path d="M423 129 C423 123 431 121 441 121 C452 121 459 123 459 129 L457 163 L425 163 Z" fill="#141A28" />
        <path d="M425 150 L457 150" stroke="#222B40" strokeWidth="1" />
        <path d="M434 121 L441 128 L448 121Z" fill="#E8EDF4" />
        <image href="/img/logo-white-480.webp" x="431" y="136" width="20" height="2.6" preserveAspectRatio="xMidYMid meet" />
        <rect x="433" y="141" width="16" height="1.4" rx="0.7" fill="#FFC800" />
        {/* head and cap */}
        <rect x="437" y="112" width="8" height="10" rx="3" fill="#B87B45" />
        <circle cx="441" cy="106" r="11" fill="#C98E5B" />
        <circle cx="437" cy="108" r="1.3" fill="#2A1A10" />
        <path d="M430 105 Q441 88 453 105 Z" fill="#141A28" />
        <path d="M430 104 L417 107 Q416 109 419 110 L431 108Z" fill="#141A28" />
        <rect x="437" y="95" width="8" height="2" rx="1" fill="#FFC800" />
        {/* front arm: aims the lance, sweeping slowly while it sprays */}
        <g className="ws-arm">
          <path d="M429 131 L418 149 L405 142" fill="none" stroke="#141A28" strokeWidth="9" strokeLinecap="round" strokeLinejoin="round" />
          <path d="M418 149 L405 142" stroke="#C98E5B" strokeWidth="6" strokeLinecap="round" />
          <circle cx="404" cy="141.5" r="4.6" fill="#0A0E16" />
          <path d="M410 146 L409 154 L404 154 L405 144Z" fill="#232B3C" />
          <path d="M401 139 L392 139 L391 134 L402 134Z" fill="#FFC800" />
          <path d="M392 136.5 L374 133" stroke="#B9C3D3" strokeWidth="3" strokeLinecap="round" />
          <path d="M374 133 L370 132" stroke="#FFC800" strokeWidth="3.6" strokeLinecap="round" />
        </g>
      </g>

      {/* ---------------- the spray ---------------- */}
      <path className="ws-jet ws-jet-foam-soft" d="M369 132 Q348 132 330 156" fill="none" stroke="#DCEBFB" strokeWidth="11" strokeLinecap="round" opacity="0.55" />
      <path className="ws-jet ws-jet-foam" d="M369 132 Q348 132 330 156" fill="none" stroke="#fff" strokeWidth="5.4" strokeLinecap="round" strokeDasharray="9 7" />
      <path className="ws-jet ws-jet-water-soft" d="M369 132 Q346 130 322 154" fill="none" stroke="#BCD9FF" strokeWidth="9" strokeLinecap="round" opacity="0.5" />
      <path className="ws-jet ws-jet-water" d="M369 132 Q346 130 322 154" fill="none" stroke="#6FB1FF" strokeWidth="3.2" strokeLinecap="round" strokeDasharray="8 6" />
      <g className="ws-mist" fill="#fff">
        <ellipse className="ws-el ws-mist-a" cx="329" cy="155" rx="15" ry="9" opacity="0.55" />
        <ellipse className="ws-el ws-mist-b" cx="320" cy="150" rx="10" ry="6" opacity="0.5" />
      </g>
      <g className="ws-drops">
        {DROPS.map((d, i) => (
          <circle
            key={i}
            className="ws-el ws-drop"
            cx="370"
            cy="132"
            r={d.r}
            fill="#fff"
            stroke="#8FBDF0"
            strokeWidth="0.7"
            style={vars({ "--dx": `${d.dx}px`, "--dy": `${d.dy}px`, animationDelay: `${d.d}s` })}
          />
        ))}
      </g>
    </>
  );
}

/** The portrait ground for phones: the drive recedes behind the car to the garden wall. */
function GroundTall({ p }: { p: string }) {
  return (
    <>
      <rect x="-10" y="254" width="420" height="130" fill={`url(#${p}-ground)`} />
      <rect x="-10" y="254" width="420" height="3" fill="#C9D2DF" />
      <g stroke="#CBD4E1" strokeWidth="1.2">
        <line x1="-10" y1="306" x2="410" y2="306" />
        <line x1="-10" y1="346" x2="410" y2="346" />
        <line x1="70" y1="257" x2="14" y2="372" />
        <line x1="170" y1="257" x2="140" y2="372" />
        <line x1="270" y1="257" x2="290" y2="372" />
        <line x1="350" y1="257" x2="404" y2="372" />
      </g>
    </>
  );
}

/**
 * `wide` (tablets, laptops) is the street seen side-on; `tall` (phones) is a taller picture
 * with the same car, captain and washer drawn larger and the house standing behind them.
 */
function Scene({ layout, className }: { layout: "wide" | "tall"; className: string }) {
  const tall = layout === "tall";
  const p = tall ? "t" : "w";
  return (
    <svg
      viewBox={tall ? "0 0 400 372" : "-50 0 570 280"}
      className={`ws-scene ${className}`}
      role="img"
      aria-label="A Blussit captain washing a muddy black 4x4 outside a home: foam, then rinse, then gleaming clean"
      preserveAspectRatio={tall ? "xMidYMax meet" : "xMaxYMax meet"}
    >
      <Defs p={p} />
      {tall ? (
        <>
          <g transform="translate(-118 24)">
            <Sky p={p} />
          </g>
          <g transform="translate(6 80.8) scale(0.78)">
            <Background />
          </g>
          <GroundTall p={p} />
          <g transform="translate(-80 107.5) scale(0.93)">
            <Unit p={p} />
          </g>
        </>
      ) : (
        <>
          <Sky p={p} />
          <Background />
          <GroundWide p={p} />
          <Unit p={p} />
        </>
      )}
    </svg>
  );
}

/** Both pictures are in the page; CSS shows the one for the screen (each has its own gradient ids). */
/**
 * The loop starts once the page has finished loading and the browser is idle, and it
 * stops while the picture is off screen: a scene of ~40 animated shapes competing with
 * hydration and first paint was a big share of the main-thread jank on mid-range phones.
 * Sets `data-ws-run` on <html>; index.css holds every `.ws-scene` animation paused without it.
 */
function useSceneRunning() {
  useEffect(() => {
    const root = document.documentElement;
    let loaded = false;
    let visible = true;
    const sync = () => {
      if (loaded && visible) root.setAttribute("data-ws-run", "1");
      else root.removeAttribute("data-ws-run");
    };
    const ready = () => {
      const idle = (window as Window & { requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number }).requestIdleCallback;
      const go = () => {
        loaded = true;
        sync();
      };
      if (idle) idle(go, { timeout: 2500 });
      else window.setTimeout(go, 1200);
    };
    if (document.readyState === "complete") ready();
    else window.addEventListener("load", ready, { once: true });

    const hero = document.getElementById("hero-title")?.closest("section");
    let io: IntersectionObserver | undefined;
    if (hero && "IntersectionObserver" in window) {
      io = new IntersectionObserver(([entry]) => {
        visible = entry.isIntersecting;
        sync();
      });
      io.observe(hero);
    }
    return () => {
      window.removeEventListener("load", ready);
      io?.disconnect();
      root.removeAttribute("data-ws-run");
    };
  }, []);
}

/**
 * Which of the two pictures fits this screen. Both used to be built and one
 * hidden with CSS — doubling the page's elements (about 2,500 on the home page)
 * and the style work a phone does before it can paint. In the browser only the
 * matching one is built; the build-time prerender (no window) still writes both
 * so the saved page looks right at any width before the script runs.
 */
function useWideScreen(): boolean | null {
  const query = "(min-width: 640px)";
  const [wide, setWide] = useState<boolean | null>(() => (typeof window === "undefined" || !window.matchMedia ? null : window.matchMedia(query).matches));
  useEffect(() => {
    if (!window.matchMedia) return;
    const mq = window.matchMedia(query);
    const sync = () => setWide(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);
  return wide;
}

export function HeroWashScene() {
  useSceneRunning();
  const wide = useWideScreen();
  return (
    <>
      {wide !== true && <Scene layout="tall" className="block h-auto w-full sm:hidden" />}
      {wide !== false && (
        <Scene layout="wide" className="hidden h-auto w-[109.6%] max-w-none -ml-[9.6%] sm:block lg:ml-0 lg:h-full lg:w-full" />
      )}
    </>
  );
}
