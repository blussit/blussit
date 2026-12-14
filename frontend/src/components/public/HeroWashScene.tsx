import type { CSSProperties } from "react";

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
/* A compact SUV: short overhangs, tall body, floating roof, big wheels. */
const BODY =
  "M54 212 C44 212 40 204 40 194 L38 152 C38 130 42 116 50 104 L90 48 C96 39 104 34 116 31 " +
  "C160 21 230 17 296 18 C340 19 366 25 390 39 L463 97 C508 100 548 107 572 120 C586 128 593 141 593 156 " +
  "L593 188 C593 204 586 212 572 212 Z";
const WIN_REAR = "M92 102 L128 54 C134 46 143 43 154 42 L254 38 L254 104 L150 107 C128 107 108 105 92 102 Z";
const WIN_FRONT = "M268 38 L322 39 C352 40 374 48 392 61 L444 101 C447 104 445 106 440 106 L268 104 Z";
const ROOF =
  "M92 46 C98 38 106 34 116 31 C160 21 230 17 296 18 C340 19 366 25 390 39 L428 69 L412 70 " +
  "C390 50 364 36 326 34 L152 36 C130 37 116 45 96 68 L84 56 Z";
const WHEELS: [number, number][] = [[156, 191], [466, 191]];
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
  const cy = 28 + Math.pow(seq(i, 12), 0.8) * 184;
  return { cx, cy, r: 5 + seq(i, 13) * 9, d: ((1 - cx / 620) * 0.8 + seq(i, 14) * 0.08).toFixed(2) };
});
const TYRE = 49;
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
  [120, 60, 0.0], [236, 40, 0.14], [330, 66, 0.26], [452, 104, 0.4], [560, 144, 0.52], [380, 150, 0.34], [190, 150, 0.1],
];
const STAR = "M0 -11 C1.2 -3.6 3.6 -1.2 11 0 C3.6 1.2 1.2 3.6 0 11 C-1.2 3.6 -3.6 1.2 -11 0 C-3.6 -1.2 -1.2 -3.6 0 -11Z";
const DROPS = Array.from({ length: 16 }, (_, i) => ({
  dx: -(6 + seq(i, 15) * 40), dy: -2 + seq(i, 16) * 26, r: 0.9 + seq(i, 17) * 1.5, d: (seq(i, 18) * 1.1).toFixed(2),
}));
const RUN = Array.from({ length: 8 }, (_, i) => ({ x: 130 + seq(i, 19) * 280, d: (seq(i, 20) * 1.8).toFixed(2), r: 0.9 + seq(i, 21) * 0.9 }));

function Wheel({ x, y, p }: { x: number; y: number; p: string }) {
  return (
    <g transform={`translate(${x} ${y}) scale(1.11)`}>
      <circle r="44" fill="#12161F" />
      <circle r="42" fill="none" stroke="#05070C" strokeWidth="4" />
      <circle r="37.5" fill="none" stroke="#2A3244" strokeWidth="1.4" />
      <circle r="33" fill={`url(#${p}-rim)`} />
      <circle r="29.5" fill="#1A2130" />
      <circle r="23" fill="#2C3446" />
      <path d="M12 -23 A26 26 0 0 1 25 -8 L19 -5 A20 20 0 0 0 10 -17Z" fill="#E5484D" />
      {[0, 72, 144, 216, 288].map((a) => (
        <g key={a} transform={`rotate(${a})`}>
          <path d="M-5.5 -8 L-11 -29 L-5.5 -30 L-1.2 -9Z" fill={`url(#${p}-spoke)`} />
          <path d="M5.5 -8 L11 -29 L5.5 -30 L1.2 -9Z" fill={`url(#${p}-spoke)`} />
          <path d="M-5.5 -8 L-11 -29" stroke="#fff" strokeOpacity="0.7" strokeWidth="0.9" />
        </g>
      ))}
      <circle r="31" fill="none" stroke="#fff" strokeOpacity="0.35" strokeWidth="1" />
      <circle r="9.5" fill="#1A2130" />
      <circle r="6.5" fill="#DDE4EE" />
      <circle r="2.4" fill="#0A66F0" />
      {/* brake dust, gone after the wash */}
      <g className="ws-dirt">
        <circle r="33" fill="#7A5E43" opacity="0.5" />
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
          <stop offset="0" stopColor="#5C9BFF" />
          <stop offset="0.45" stopColor="#1F62D6" />
          <stop offset="0.6" stopColor="#2F74E6" />
          <stop offset="0.78" stopColor="#124199" />
          <stop offset="1" stopColor="#0A2760" />
        </linearGradient>
        <linearGradient id={`${p}-mudpaint`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="#6F85AB" />
          <stop offset="0.55" stopColor="#6C6A66" />
          <stop offset="1" stopColor="#6A5338" />
        </linearGradient>
        <linearGradient id={`${p}-roof`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="#3C475E" />
          <stop offset="0.4" stopColor="#141A28" />
          <stop offset="1" stopColor="#0A0E17" />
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
      <ellipse cx="258" cy="222" rx="164" ry="11" fill={`url(#${p}-shadow)`} />
      <ellipse cx="178" cy="222.5" rx="28" ry="3.4" fill="#0E1A33" opacity="0.35" />
      <ellipse cx="333" cy="222.5" rx="28" ry="3.4" fill="#0E1A33" opacity="0.35" />
      {/* run-off collecting on the drive after the rinse */}
      <ellipse className="ws-el ws-puddle" cx="250" cy="231" rx="140" ry="8" fill="#BFDDFB" opacity="0.8" />
      <ellipse className="ws-el ws-puddle" cx="250" cy="231" rx="90" ry="4" fill="#fff" opacity="0.6" />

      {/* ---------------- the SUV ---------------- */}
      <g transform="translate(100 102) scale(0.5)">
        {/* two coats of paint: muddy underneath, clean fading in over it while the foam hides it */}
        <path d={BODY} fill={`url(#${p}-mudpaint)`} />
        <path d={BODY} fill="none" stroke="#4A3A25" strokeWidth="1.6" strokeLinejoin="round" />
        <g className="ws-clean">
          <path d={BODY} fill={`url(#${p}-paint)`} />
          <path d={BODY} fill="none" stroke="#082150" strokeWidth="1.8" strokeLinejoin="round" />
          <g clipPath={`url(#${p}-body)`}>
            {/* sky caught on the shoulder, the drive caught low on the doors */}
            <path d="M40 126 C160 108 380 108 592 134 L592 142 C380 120 170 120 40 140Z" fill="#fff" opacity="0.55" />
            <path d="M110 150 C220 140 400 140 540 152 L530 166 C400 152 230 152 120 164Z" fill="#9DC8FF" opacity="0.28" />
            <path d="M466 100 C510 103 548 110 572 122 L568 126 C540 115 505 109 468 107Z" fill="#fff" opacity="0.5" />
          </g>
        </g>

        {/* creases */}
        <path d="M44 124 C160 107 380 107 590 134" fill="none" stroke="#fff" strokeOpacity="0.4" strokeWidth="1.4" />
        <path d="M112 182 C220 170 400 170 520 180" fill="none" stroke="#04122E" strokeOpacity="0.45" strokeWidth="2.2" />

        {/* black cladding, silver sill strip and skid plates */}
        <g clipPath={`url(#${p}-body)`}>
          <path d="M38 188 L104 188 L104 214 L38 214Z" fill="#161C29" />
          <path d="M208 192 L414 192 L414 214 L208 214Z" fill="#161C29" />
          <path d="M518 188 L594 188 L594 214 L518 214Z" fill="#161C29" />
          <path d="M210 197 L412 197" stroke="#C3CDDC" strokeWidth="3" strokeLinecap="round" />
          <path d="M548 204 L592 204 L584 213 L552 213Z" fill="#C3CDDC" />
          <path d="M40 204 L70 204 L66 213 L44 213Z" fill="#C3CDDC" />
        </g>

        {/* floating black roof and spoiler */}
        <path d={ROOF} fill={`url(#${p}-roof)`} />
        <path d="M122 30 C180 20 290 17 356 27" fill="none" stroke="#fff" strokeOpacity="0.4" strokeWidth="1.2" />
        <path d="M84 56 L110 34 L128 30 L100 52Z" fill="#0C111C" />

        {/* wheel arches: squared-off SUV cladding */}
        {WHEELS.map(([x]) => (
          <g key={x}>
            <path d={`M${x - 58} 214 L${x - 56} 184 C${x - 50} 148 ${x - 30} 134 ${x} 134 C${x + 30} 134 ${x + 50} 148 ${x + 56} 184 L${x + 58} 214 Z`} fill="#07090F" />
            <path d={`M${x - 64} 213 L${x - 61} 180 C${x - 54} 142 ${x - 32} 127 ${x} 127 C${x + 32} 127 ${x + 54} 142 ${x + 61} 180 L${x + 64} 213`} fill="none" stroke="#1B2231" strokeWidth="13" strokeLinejoin="round" />
            <path d={`M${x - 66} 180 C${x - 58} 138 ${x - 34} 121 ${x} 121 C${x + 34} 121 ${x + 58} 138 ${x + 66} 180`} fill="none" stroke="#fff" strokeOpacity="0.3" strokeWidth="1.2" />
          </g>
        ))}

        {/* glass, pillar, chrome belt line */}
        <path d={WIN_REAR} fill={`url(#${p}-glass)`} stroke="#0C111C" strokeWidth="3" strokeLinejoin="round" />
        <path d={WIN_FRONT} fill={`url(#${p}-glass)`} stroke="#0C111C" strokeWidth="3" strokeLinejoin="round" />
        <path d="M254 37 L268 37 L268 105 L254 105Z" fill="#0C111C" />
        <g clipPath={`url(#${p}-greenhouse)`} opacity="0.38">
          <path d="M112 108 L170 38 L198 38 L140 108Z" fill="#fff" />
          <path d="M276 108 L330 38 L350 38 L296 108Z" fill="#fff" />
          <path d="M360 108 L398 62 L410 66 L378 108Z" fill="#fff" />
        </g>
        <path d="M92 105 C130 110 180 108 254 107 L440 109" fill="none" stroke="#D5DEEB" strokeWidth="2.6" strokeLinecap="round" />

        {/* door lines, flush handles, mirror */}
        <g stroke="#06183A" strokeOpacity="0.6" strokeWidth="1.6" fill="none" strokeLinecap="round">
          <path d="M150 110 C146 128 152 140 170 148" />
          <path d="M261 110 L259 192" />
          <path d="M402 110 C412 132 414 166 408 192" />
        </g>
        <g>
          <rect x="198" y="125" width="38" height="6" rx="3" fill="#C9D4E5" />
          <rect x="198" y="128" width="38" height="3" rx="1.5" fill="#0B1F45" opacity="0.5" />
          <rect x="340" y="126" width="38" height="6" rx="3" fill="#C9D4E5" />
          <rect x="340" y="129" width="38" height="3" rx="1.5" fill="#0B1F45" opacity="0.5" />
        </g>
        <path d="M414 96 C424 89 442 88 452 91 C460 94 459 104 450 107 L424 111 C416 111 412 104 414 96 Z" fill="#161C29" />
        <path d="M416 95 C426 89 442 88 451 91 C456 93 457 98 454 100 L417 103 C414 101 414 97 416 95 Z" fill="#2F74E6" />
        <path d="M420 93 L448 91" stroke="#fff" strokeOpacity="0.6" strokeWidth="1.2" strokeLinecap="round" />

        {/* slim LED lamps, air intake */}
        <path d="M39 116 L92 110 L86 122 L40 132 Z" fill={`url(#${p}-tail)`} stroke="#4A0810" strokeWidth="1" />
        <path d="M42 120 L82 115" stroke="#FFB4B8" strokeWidth="1.8" strokeLinecap="round" />
        <path d="M534 113 C558 116 578 125 589 138 L564 139 C551 134 540 125 534 113 Z" fill="#0C111C" />
        <path d="M542 118 C560 121 574 128 583 136" stroke="#E9F4FF" strokeWidth="3.4" fill="none" strokeLinecap="round" />
        <circle cx="566" cy="131" r="3" fill="#9CCBFF" />
        <path d="M572 150 L593 154 L593 180 L578 184 C570 172 568 160 572 150Z" fill="#0C111C" />
        {[158, 165, 172].map((y) => (
          <line key={y} x1="575" y1={y} x2="592" y2={y + 2} stroke="#5D6B86" strokeWidth="1.2" />
        ))}
        <rect x="570" y="194" width="18" height="5" rx="2.5" fill="#FFF1BF" />

        {/* ---- mud, dust, grime: visible and heavy, and gone after the rinse ---- */}
        <g className="ws-dirt">
          <path d={BODY} fill="#9C8A6D" opacity="0.3" />
          <g clipPath={`url(#${p}-body)`}>
            <path
              d="M16 214 L16 186 C34 176 52 192 76 182 C98 173 112 190 140 184 C160 180 176 168 198 178 C222 188 240 172 266 180 C290 188 308 170 334 176 C360 182 380 168 404 178 C428 188 446 172 470 180 C494 188 512 172 538 178 C562 184 584 170 604 176 L604 214 Z"
              fill={`url(#${p}-mud)`}
              opacity="0.92"
            />
            <path
              d="M16 190 C40 178 60 196 90 186 C120 178 150 196 180 186 C214 176 240 192 274 184 C310 176 340 192 378 184 C410 178 440 192 480 184 C520 176 560 190 604 182"
              fill="none" stroke="#9A7A57" strokeWidth="3" opacity="0.7"
            />
            {STREAKS.map((s, i) => (
              <path key={i} d={s.d} fill="none" stroke="#5E4730" strokeWidth={s.w} strokeLinecap="round" opacity="0.4" />
            ))}
            {SPLATTER.map((p, i) => (
              <circle key={i} cx={p.x} cy={p.y} r={p.r} fill="#4A3624" opacity="0.72" />
            ))}
            <path d="M280 118 q-6 12 -2 26" stroke="#4A3624" strokeWidth="2.4" fill="none" opacity="0.5" strokeLinecap="round" />
          </g>
          <path d={WIN_REAR} fill="#B9A987" opacity="0.62" />
          <path d={WIN_FRONT} fill="#B9A987" opacity="0.62" />
          <g clipPath={`url(#${p}-greenhouse)`} opacity="0.7">
            <path d="M270 112 q10 -30 40 -50" stroke="#EFE6D2" strokeWidth="9" strokeLinecap="round" fill="none" opacity="0.6" />
            <path d="M150 112 q8 -24 26 -44" stroke="#EFE6D2" strokeWidth="8" strokeLinecap="round" fill="none" opacity="0.5" />
          </g>
          <path d="M572 150 L593 154 L593 180 L578 184Z" fill="#6A5238" opacity="0.5" />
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

        {/* and over both tyres */}
        <g clipPath={`url(#${p}-tyres)`}>
          <g className="ws-blanket">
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
          <rect className="ws-gloss" x="-90" y="20" width="110" height="220" fill={`url(#${p}-gloss)`} transform="skewX(-22)" />
        </g>
        {SPARKS.map(([x, y, d], i) => (
          <g key={i} transform={`translate(${x} ${y})`}>
            <path className="ws-el ws-star" d={STAR} fill="#fff" stroke="#FFC800" strokeWidth="1.6" style={vars({ animationDelay: `${d}s` })} />
          </g>
        ))}
      </g>

      {/* water running off the sills while it rinses */}
      {RUN.map((r, i) => (
        <circle key={i} className="ws-el ws-run" cx={100 + r.x * 0.5} cy="208" r={r.r} fill="#9CCBFF" style={vars({ animationDelay: `${r.d}s` })} />
      ))}

      {/* ---------------- the pressure washer, with the logo ---------------- */}
      <path d="M473 170 C 486 150 440 174 414 148" fill="none" stroke="#1A2030" strokeWidth="3.2" strokeLinecap="round" />
      <g transform="translate(466 215) scale(1.4)">
        <path d="M2 0 L2 -46 Q2 -50 6 -50 L28 -50 Q32 -50 32 -46 L32 0" fill="none" stroke="#FFC800" strokeWidth="3" strokeLinecap="round" />
        <rect x="4" y="-42" width="26" height="38" rx="4" fill="#16203A" />
        <rect x="4" y="-42" width="26" height="5" rx="2.5" fill="#26376A" />
        <rect x="6.4" y="-31" width="21.2" height="11.5" rx="2" fill="#fff" />
        <image href="/img/logo-black.png" x="7.6" y="-27.6" width="18.8" height="2.45" preserveAspectRatio="xMidYMid meet" />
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
        <image href="/img/logo-white.png" x="431" y="136" width="20" height="2.6" preserveAspectRatio="xMidYMid meet" />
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
      <path className="ws-jet ws-jet-foam-soft" d="M369 132 Q352 130 338 146" fill="none" stroke="#DCEBFB" strokeWidth="11" strokeLinecap="round" opacity="0.55" />
      <path className="ws-jet ws-jet-foam" d="M369 132 Q352 130 338 146" fill="none" stroke="#fff" strokeWidth="5.4" strokeLinecap="round" strokeDasharray="9 7" />
      <path className="ws-jet ws-jet-water-soft" d="M369 132 Q350 128 330 140" fill="none" stroke="#BCD9FF" strokeWidth="9" strokeLinecap="round" opacity="0.5" />
      <path className="ws-jet ws-jet-water" d="M369 132 Q350 128 330 140" fill="none" stroke="#6FB1FF" strokeWidth="3.2" strokeLinecap="round" strokeDasharray="8 6" />
      <g className="ws-mist" fill="#fff">
        <ellipse className="ws-el ws-mist-a" cx="336" cy="146" rx="15" ry="9" opacity="0.55" />
        <ellipse className="ws-el ws-mist-b" cx="326" cy="142" rx="10" ry="6" opacity="0.5" />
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
      aria-label="A Blussit captain washing a muddy compact SUV outside a home: foam, then rinse, then gleaming clean"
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
export function HeroWashScene() {
  return (
    <>
      <Scene layout="tall" className="block h-auto w-full sm:hidden" />
      <Scene layout="wide" className="hidden h-auto w-[109.6%] max-w-none -ml-[9.6%] sm:block lg:ml-0 lg:h-full lg:w-full" />
    </>
  );
}
