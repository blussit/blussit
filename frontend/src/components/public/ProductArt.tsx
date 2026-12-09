import type { Product, ProductArtKind } from "../../data/products";

/**
 * Drawn product shots (pump bottle, spray, towels, tin) in the Blussit palette, so the
 * Products page and the landing tile look finished before real photos exist. Each is a
 * plain SVG; `tone` picks the colour way. Swap in photos via `Product.image`.
 */
const TONES = {
  blue: { body: "#0A66F0", dark: "#0848B0", label: "#FFFFFF", ink: "#0E1A33", accent: "#FFD21F" },
  yellow: { body: "#FFD21F", dark: "#E5AE00", label: "#FFFFFF", ink: "#0E1A33", accent: "#0A66F0" },
  black: { body: "#1B2336", dark: "#0E1424", label: "#F6E7B4", ink: "#0E1A33", accent: "#FFD21F" },
  green: { body: "#16A36A", dark: "#0E7C50", label: "#FFFFFF", ink: "#0E1A33", accent: "#FFD21F" },
} as const;

type Tone = (typeof TONES)[keyof typeof TONES];

function Label({ x, y, w, h, t, name }: { x: number; y: number; w: number; h: number; t: Tone; name: string }) {
  return (
    <g>
      <rect x={x} y={y} width={w} height={h} rx="5" fill={t.label} />
      <text x={x + w / 2} y={y + 13} textAnchor="middle" fontSize="6.2" fontWeight="800" letterSpacing="0.5" fill={t.ink} fontFamily="Sora, Inter, sans-serif">
        BLUSSIT
      </text>
      <rect x={x + w / 2 - 9} y={y + 17} width="18" height="2" rx="1" fill={t.accent} />
      <text x={x + w / 2} y={y + h - 8} textAnchor="middle" fontSize="5.4" fontWeight="700" letterSpacing="0.3" fill={t.ink} fontFamily="Inter, sans-serif">
        {name}
      </text>
    </g>
  );
}

function Shampoo({ t, tag }: { t: Tone; tag: string }) {
  return (
    <g>
      <ellipse cx="60" cy="134" rx="34" ry="4" fill="#0E1A33" opacity="0.12" />
      <rect x="48" y="22" width="28" height="9" rx="3" fill={t.dark} />
      <rect x="73" y="22" width="14" height="5" rx="2" fill={t.dark} />
      <rect x="57" y="30" width="10" height="14" fill={t.dark} />
      <path d="M40 60 Q40 44 54 44 L70 44 Q84 44 84 60 L84 126 Q84 132 78 132 L46 132 Q40 132 40 126Z" fill={t.body} />
      <path d="M46 62 Q46 50 54 50" fill="none" stroke="#fff" strokeOpacity="0.45" strokeWidth="3" strokeLinecap="round" />
      <Label x={46} y={74} w={32} h={46} t={t} name={tag} />
    </g>
  );
}

function Spray({ t, tag }: { t: Tone; tag: string }) {
  return (
    <g>
      <ellipse cx="60" cy="134" rx="32" ry="4" fill="#0E1A33" opacity="0.12" />
      <rect x="53" y="40" width="14" height="12" fill={t.dark} />
      <path d="M40 24 L74 24 Q80 24 80 30 L80 38 Q80 42 74 42 L40 42Z" fill={t.dark} />
      <rect x="80" y="28" width="12" height="5" rx="2" fill={t.dark} />
      <path d="M66 42 Q74 44 72 54 L66 52Z" fill="#fff" opacity="0.85" />
      <path d="M38 70 Q38 52 54 52 L66 52 Q82 52 82 70 L82 126 Q82 132 76 132 L44 132 Q38 132 38 126Z" fill={t.body} />
      <path d="M44 68 Q44 58 52 57" fill="none" stroke="#fff" strokeOpacity="0.45" strokeWidth="3" strokeLinecap="round" />
      <Label x={44} y={76} w={32} h={44} t={t} name={tag} />
    </g>
  );
}

function Towels({ t }: { t: Tone }) {
  const rows = [
    { y: 96, c: t.body, s: t.dark },
    { y: 76, c: "#FFFFFF", s: "#D8E2F0" },
    { y: 56, c: t.accent, s: "#E5AE00" },
  ];
  return (
    <g>
      <ellipse cx="60" cy="122" rx="44" ry="4" fill="#0E1A33" opacity="0.12" />
      {rows.map((r, i) => (
        <g key={i}>
          <rect x={18 + i * 4} y={r.y} width={84 - i * 8} height="22" rx="4" fill={r.c} stroke={r.s} strokeWidth="1.4" />
          <path d={`M${24 + i * 4} ${r.y + 6} H${96 - i * 4} M${24 + i * 4} ${r.y + 12} H${96 - i * 4}`} stroke={r.s} strokeWidth="1" strokeDasharray="2 3" />
        </g>
      ))}
      <rect x="40" y="38" width="40" height="14" rx="3" fill="#fff" stroke="#D8E2F0" />
      <text x="60" y="48" textAnchor="middle" fontSize="7" fontWeight="800" letterSpacing="0.8" fill="#0E1A33" fontFamily="Sora, Inter, sans-serif">BLUSSIT</text>
    </g>
  );
}

function Tin({ t, tag }: { t: Tone; tag: string }) {
  return (
    <g>
      <ellipse cx="60" cy="124" rx="42" ry="5" fill="#0E1A33" opacity="0.12" />
      <path d="M24 66 L24 112 Q24 122 60 122 Q96 122 96 112 L96 66Z" fill={t.body} />
      <ellipse cx="60" cy="66" rx="36" ry="10" fill={t.dark} />
      <ellipse cx="60" cy="63" rx="36" ry="10" fill={t.body} />
      <ellipse cx="60" cy="63" rx="28" ry="7" fill={t.dark} opacity="0.5" />
      <rect x="24" y="84" width="72" height="26" fill={t.label} />
      <rect x="24" y="84" width="72" height="3" fill={t.accent} />
      <text x="60" y="97" textAnchor="middle" fontSize="8" fontWeight="800" letterSpacing="0.8" fill={t.ink} fontFamily="Sora, Inter, sans-serif">BLUSSIT</text>
      <text x="60" y="106" textAnchor="middle" fontSize="6" fontWeight="600" fill={t.ink} fontFamily="Inter, sans-serif">{tag}</text>
    </g>
  );
}

const SHORT: Record<string, string> = {
  "foam-shampoo": "SHAMPOO",
  "quick-detailer": "DETAILER",
  "interior-cleaner": "INTERIOR",
  "tyre-shine": "TYRE SHINE",
  "dashboard-polish": "POLISH",
};

/** One product drawing. `product.image` (a real photo) wins when set. */
export function ProductArt({ product, className = "" }: { product: Pick<Product, "id" | "name" | "art" | "tone" | "image">; className?: string }) {
  if (product.image) return <img src={product.image} alt={product.name} loading="lazy" decoding="async" className={`object-contain ${className}`} />;
  const t = TONES[product.tone];
  const tag = SHORT[product.id] ?? product.name.toUpperCase();
  const art: ProductArtKind = product.art;
  return (
    <svg viewBox="0 0 120 140" className={className} role="img" aria-label={product.name}>
      {art === "shampoo" && <Shampoo t={t} tag={tag} />}
      {art === "spray" && <Spray t={t} tag={tag} />}
      {art === "towels" && <Towels t={t} />}
      {art === "tin" && <Tin t={t} tag={tag} />}
    </svg>
  );
}
