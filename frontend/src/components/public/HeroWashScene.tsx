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
const BODY =
  "M24 212 C18 212 16 204 16 196 L20 150 C22 128 30 112 44 98 C60 82 72 66 92 52 C104 44 120 40 140 38 " +
  "C190 34 290 30 350 34 C378 36 394 44 410 58 C430 76 452 98 476 110 C520 116 556 122 582 134 " +
  "C596 142 604 156 604 172 L604 202 C604 210 598 214 590 214 Z";
const WIN_REAR = "M108 112 L120 82 C126 66 134 58 152 56 L236 54 L236 112 Z";
const WIN_FRONT = "M250 54 L338 54 C364 55 384 66 404 82 L438 112 L250 112 Z";
const WHEELS: [number, number][] = [[152, 196], [472, 196]];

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
  const cy = 40 + Math.pow(seq(i, 12), 0.8) * 172;
  return { cx, cy, r: 5 + seq(i, 13) * 9, d: ((1 - cx / 620) * 0.8 + seq(i, 14) * 0.08).toFixed(2) };
});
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
    <g transform={`translate(${x} ${y})`}>
      <circle r="44" fill="#141925" />
      <circle r="44" fill="none" stroke="#0A0D15" strokeWidth="5" />
      <circle r="37" fill="none" stroke="#222A3A" strokeWidth="1.5" />
      <circle r="31" fill={`url(#${p}-rim)`} />
      <circle r="26" fill="#C9D2DF" />
      <circle r="23" fill="#4B5568" />
      <path d="M13 -25 A28 28 0 0 1 27 -9 L21 -6 A22 22 0 0 0 11 -19Z" fill="#E5484D" />
      {[0, 60, 120, 180, 240, 300].map((a) => (
        <g key={a} transform={`rotate(${a})`}>
          <path d="M-3.4 -9 L3.4 -9 L5.6 -27 Q0 -29 -5.6 -27 Z" fill={`url(#${p}-spoke)`} />
          <path d="M-3.4 -9 L-5.6 -27" stroke="#fff" strokeOpacity="0.55" strokeWidth="1" />
        </g>
      ))}
      <circle r="9" fill="#6B778C" />
      <circle r="5.5" fill="#E8EDF4" />
      <circle r="2" fill="#FFC800" />
      {/* brake dust, gone after the wash */}
      <g className="ws-dirt">
        <circle r="31" fill="#7A5E43" opacity="0.5" />
        <path d="M-44 8 A44 44 0 0 0 44 8 Q30 30 0 34 Q-30 30 -44 8Z" fill="#5A4430" opacity="0.8" />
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
          <stop offset="0" stopColor="#FFFFFF" />
          <stop offset="0.38" stopColor="#F5F8FC" />
          <stop offset="0.72" stopColor="#E1E9F3" />
          <stop offset="1" stopColor="#B9C7D9" />
        </linearGradient>
        <linearGradient id={`${p}-mudpaint`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="#D6C9B0" />
          <stop offset="0.55" stopColor="#B9A887" />
          <stop offset="1" stopColor="#8A7556" />
        </linearGradient>
        <linearGradient id={`${p}-mud`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="#7A5A3B" />
          <stop offset="1" stopColor="#3F2E1E" />
        </linearGradient>
        <linearGradient id={`${p}-glass`} x1="0" x2="1" y1="0" y2="1">
          <stop offset="0" stopColor="#7FA9D6" />
          <stop offset="0.55" stopColor="#BFD8F0" />
          <stop offset="1" stopColor="#E7F1FC" />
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
      <ellipse cx="255" cy="222" rx="170" ry="11" fill={`url(#${p}-shadow)`} />
      <ellipse cx="177" cy="222.5" rx="25" ry="3.2" fill="#0E1A33" opacity="0.35" />
      <ellipse cx="337" cy="222.5" rx="25" ry="3.2" fill="#0E1A33" opacity="0.35" />
      {/* run-off collecting on the drive after the rinse */}
      <ellipse className="ws-el ws-puddle" cx="250" cy="231" rx="140" ry="8" fill="#BFDDFB" opacity="0.8" />
      <ellipse className="ws-el ws-puddle" cx="250" cy="231" rx="90" ry="4" fill="#fff" opacity="0.6" />

      {/* ---------------- the SUV ---------------- */}
      <g transform="translate(100 102) scale(0.5)">
        {/* two coats of paint: muddy underneath, clean fading in over it while the foam hides it */}
        <path d={BODY} fill={`url(#${p}-mudpaint)`} />
        <path d={BODY} fill="none" stroke="#6F5C42" strokeWidth="1.6" strokeLinejoin="round" />
        <g className="ws-clean">
          <path d={BODY} fill={`url(#${p}-paint)`} />
          <path d={BODY} fill="none" stroke="#8C9DB6" strokeWidth="1.6" strokeLinejoin="round" />
          <g clipPath={`url(#${p}-body)`}>
            <path d="M22 156 C160 124 360 118 580 142 L580 154 C360 132 160 138 22 168Z" fill="#fff" opacity="0.85" />
            <path d="M150 190 L520 192 L520 210 L150 210Z" fill="#8FA3BF" opacity="0.22" />
            <path d="M40 214 C200 205 420 205 600 214" stroke="#fff" strokeOpacity="0.5" strokeWidth="2" fill="none" />
          </g>
        </g>

        {/* the dark plastic that frames a real car */}
        <g clipPath={`url(#${p}-body)`}>
          <path d="M206 192 L418 192 L418 216 L206 216Z" fill="#202837" />
          <path d="M206 192 L418 192" stroke="#8793A8" strokeWidth="1.5" />
          <path d="M540 196 L604 196 L604 216 L540 216Z" fill="#202837" />
          <path d="M16 192 L98 192 L98 216 L16 216Z" fill="#202837" />
        </g>
        <path d="M44 100 C60 84 72 68 92 54" fill="none" stroke="#C9D2DF" strokeWidth="1.2" />
        {/* roof rails, antenna fin, spoiler */}
        <path d="M134 26 C194 22 292 20 352 24" stroke="#2A3347" strokeWidth="5" strokeLinecap="round" fill="none" />
        <rect x="150" y="20" width="6" height="8" rx="2" fill="#2A3347" />
        <rect x="334" y="22" width="6" height="8" rx="2" fill="#2A3347" />
        <path d="M118 36 L154 33 L154 41 L120 44Z" fill="#232B3C" />
        <path d="M232 26 L246 26 L241 34 L229 34Z" fill="#232B3C" />

        {/* wheel arches */}
        {WHEELS.map(([x, y]) => (
          <g key={x}>
            <path d={`M${x - 54} 216 L${x - 54} ${y} A54 54 0 0 1 ${x + 54} ${y} L${x + 54} 216 Z`} fill="#0D111B" />
            <path d={`M${x - 58} 216 L${x - 58} ${y} A58 58 0 0 1 ${x + 58} ${y} L${x + 58} 216`} fill="none" stroke="#232B3C" strokeWidth="8" />
            <path d={`M${x - 62} 200 A62 62 0 0 1 ${x - 20} ${y - 58}`} fill="none" stroke="#fff" strokeOpacity="0.35" strokeWidth="1.4" />
          </g>
        ))}

        {/* glass */}
        <path d={WIN_REAR} fill={`url(#${p}-glass)`} />
        <path d={WIN_FRONT} fill={`url(#${p}-glass)`} />
        <g clipPath={`url(#${p}-greenhouse)`} opacity="0.4">
          <path d="M120 112 L168 54 L196 54 L148 112Z" fill="#fff" />
          <path d="M262 112 L312 54 L330 54 L280 112Z" fill="#fff" />
          <path d="M340 112 L380 66 L392 70 L360 112Z" fill="#fff" />
        </g>
        <path d="M104 116 L440 118" stroke="#C4CEDC" strokeWidth="2.4" />
        <path d="M106 112 L120 82 C126 66 134 58 152 56" fill="none" stroke="#1B2336" strokeWidth="2" />
        <path d="M252 54 L336 54 C362 55 382 66 402 82" fill="none" stroke="#1B2336" strokeWidth="2" />

        {/* door lines, handles, mirror */}
        <g stroke="#7B889E" strokeWidth="1.5" fill="none" strokeLinecap="round">
          <path d="M114 116 L110 152" />
          <path d="M243 112 L241 208" />
          <path d="M394 116 L402 206" />
          <path d="M40 152 C170 132 350 128 560 150" strokeOpacity="0.5" />
        </g>
        <g>
          <rect x="188" y="126" width="34" height="7" rx="3.5" fill="#6E7A90" />
          <rect x="188" y="126" width="34" height="2.4" rx="1.2" fill="#D9E1EC" />
          <rect x="332" y="128" width="34" height="7" rx="3.5" fill="#6E7A90" />
          <rect x="332" y="128" width="34" height="2.4" rx="1.2" fill="#D9E1EC" />
        </g>
        <path d="M404 106 L434 101 Q446 103 443 115 L412 122 Q403 120 404 106 Z" fill="#F4F7FB" stroke="#9AA6BA" strokeWidth="1.2" />
        <path d="M412 108 L434 104 Q440 106 438 112 L414 117Z" fill={`url(#${p}-glass)`} />

        {/* lamps and grille */}
        <path d="M18 124 L32 122 L34 154 L20 156 Z" fill={`url(#${p}-tail)`} stroke="#6E0C14" strokeWidth="1" />
        <path d="M22 130 L28 129 L29 148 L23 149Z" fill="#fff" opacity="0.35" />
        <rect x="19" y="184" width="22" height="6" rx="2" fill="#C8202A" />
        <path d="M546 126 C570 130 594 140 603 152 C605 158 603 164 597 166 L556 154 C547 150 544 138 546 126 Z" fill={`url(#${p}-lamp)`} stroke="#9AA6BA" strokeWidth="1.2" />
        <path d="M556 134 C574 138 590 146 598 154" stroke="#7DB7FF" strokeWidth="2.4" fill="none" strokeLinecap="round" />
        <circle cx="574" cy="148" r="4.5" fill="#1B2336" />
        <circle cx="574" cy="148" r="2" fill="#6EA8E8" />
        <path d="M588 168 L604 172 L604 198 L586 198 Z" fill="#161C2A" />
        {[174, 181, 188, 194].map((y) => (
          <line key={y} x1="588" y1={y} x2="603" y2={y + 2} stroke="#8E9BB0" strokeWidth="1.2" />
        ))}
        <rect x="556" y="200" width="44" height="10" rx="4" fill="#0F1420" />
        <circle cx="574" cy="205" r="3" fill="#FFE9A6" />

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
            <path d="M268 118 q-6 12 -2 26" stroke="#4A3624" strokeWidth="2.4" fill="none" opacity="0.5" strokeLinecap="round" />
          </g>
          <path d={WIN_REAR} fill="#B9A987" opacity="0.62" />
          <path d={WIN_FRONT} fill="#B9A987" opacity="0.62" />
          <g clipPath={`url(#${p}-greenhouse)`} opacity="0.7">
            <path d="M270 112 q10 -30 40 -50" stroke="#EFE6D2" strokeWidth="9" strokeLinecap="round" fill="none" opacity="0.6" />
            <path d="M150 112 q8 -24 26 -44" stroke="#EFE6D2" strokeWidth="8" strokeLinecap="round" fill="none" opacity="0.5" />
          </g>
          <path d="M586 168 L604 172 L604 198 L586 198 Z" fill="#6A5238" opacity="0.5" />
        </g>

        {/* wheels */}
        {WHEELS.map(([x, y]) => (
          <Wheel key={x} x={x} y={y} p={p} />
        ))}

        {/* foam, clipped to the car, popping up front-to-back and washing away the same way */}
        <g clipPath={`url(#${p}-body)`}>
          <path className="ws-blanket" d={BODY} fill="#fff" />
          {FOAM.map((f, i) => (
            <g key={i}>
              <circle className="ws-el ws-pop" cx={f.cx} cy={f.cy} r={f.r} fill="#fff" stroke="#CFE0F3" strokeWidth="1.1" style={vars({ animationDelay: `${f.d}s` })} />
            </g>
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
      aria-label="A Blussit captain washing a muddy SUV outside a home: foam, then rinse, then gleaming clean"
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
