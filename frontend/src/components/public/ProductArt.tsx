import { useId, useState } from "react";
import type { Product } from "../../data/products";

/**
 * Drawn product renders with depth: cylinders shaded across their width, a gloss streak, ribbed
 * caps with a lit top face, a wrapped label, a contact shadow - and a round podium to stand on.
 * Plain SVG (a few KB, sharp at any size), in the Blussit palette. `Product.image` (a real photo)
 * wins whenever one is set. `ProductArt` draws one product; `ProductScene` is the landing's
 * three-bottle-and-towel group.
 */

type Pal = "black" | "blue" | "yellow" | "green" | "white";

// Edge, mid, light, mid, edge: the shading across a cylinder (light from the upper left).
const STOPS: Record<Pal, [string, string, string, string, string]> = {
  black: ["#04070E", "#16203A", "#3A4D7C", "#1B2848", "#060A14"],
  blue: ["#04235F", "#0A48C4", "#5B9BFF", "#0A52E0", "#031B4C"],
  yellow: ["#9A6A00", "#E0A800", "#FFE470", "#F0B400", "#7E5600"],
  green: ["#064E36", "#0E9566", "#5FE0A8", "#10A36F", "#053A28"],
  white: ["#9FACBF", "#E2E8F1", "#FFFFFF", "#DDE4EE", "#8F9CB0"],
};

/** The gradients every drawing here uses; `u` keeps ids unique when several SVGs share a page. */
function Defs({ u }: { u: string }) {
  return (
    <defs>
      {(Object.keys(STOPS) as Pal[]).map((p) => (
        <linearGradient key={p} id={`${u}-${p}`} x1="0" x2="1" y1="0" y2="0">
          {STOPS[p].map((c, i) => (
            <stop key={i} offset={[0, 0.2, 0.4, 0.72, 1][i]} stopColor={c} />
          ))}
        </linearGradient>
      ))}
      <linearGradient id={`${u}-shade`} x1="0" x2="1" y1="0" y2="0">
        <stop offset="0" stopColor="#000" stopOpacity="0.5" />
        <stop offset="0.3" stopColor="#000" stopOpacity="0" />
        <stop offset="0.7" stopColor="#000" stopOpacity="0.05" />
        <stop offset="1" stopColor="#000" stopOpacity="0.5" />
      </linearGradient>
      <linearGradient id={`${u}-ao`} x1="0" x2="0" y1="0" y2="1">
        <stop offset="0" stopColor="#fff" stopOpacity="0.16" />
        <stop offset="0.35" stopColor="#fff" stopOpacity="0" />
        <stop offset="0.8" stopColor="#000" stopOpacity="0.12" />
        <stop offset="1" stopColor="#000" stopOpacity="0.38" />
      </linearGradient>
      <linearGradient id={`${u}-spec`} x1="0" x2="0" y1="0" y2="1">
        <stop offset="0" stopColor="#fff" stopOpacity="0" />
        <stop offset="0.12" stopColor="#fff" stopOpacity="0.7" />
        <stop offset="0.7" stopColor="#fff" stopOpacity="0.22" />
        <stop offset="1" stopColor="#fff" stopOpacity="0" />
      </linearGradient>
      <radialGradient id={`${u}-contact`} cx="0.5" cy="0.5" r="0.5">
        <stop offset="0" stopColor="#0A1633" stopOpacity="0.55" />
        <stop offset="1" stopColor="#0A1633" stopOpacity="0" />
      </radialGradient>
      <linearGradient id={`${u}-podium`} x1="0" x2="1" y1="0" y2="0">
        <stop offset="0" stopColor="#C5D2E6" />
        <stop offset="0.3" stopColor="#FFFFFF" />
        <stop offset="0.65" stopColor="#E7EEF8" />
        <stop offset="1" stopColor="#B4C3DA" />
      </linearGradient>
      <radialGradient id={`${u}-top`} cx="0.4" cy="0.35" r="0.8">
        <stop offset="0" stopColor="#FFFFFF" />
        <stop offset="1" stopColor="#DCE6F4" />
      </radialGradient>
      <linearGradient id={`${u}-cloth`} x1="0" x2="1" y1="0" y2="1">
        <stop offset="0" stopColor="#4F95FF" />
        <stop offset="1" stopColor="#0A4FD6" />
      </linearGradient>
    </defs>
  );
}

type Cap = "screw" | "trigger" | "pump" | "flip";
type Label = { name: string; size: string; accent?: string; dark?: boolean };

/** A product name as at most two label lines, split where the longer line is shortest. A trailing pack size is dropped (the label states it). */
function labelLines(name: string): string[] {
  const words = name.replace(/\s*\d+(\.\d+)?\s*(ml|l|g|kg)$/i, "").split(" ");
  if (words.length < 2) return words;
  const splits = words.slice(1).map((_, i) => [words.slice(0, i + 1).join(" "), words.slice(i + 1).join(" ")]);
  const longest = (l: string[]) => Math.max(...l.map((x) => x.length));
  return splits.reduce((best, l) => (longest(l) < longest(best) ? l : best));
}

/** One bottle standing with its base centred on (cx, base). */
function Bottle({ u, cx, base, w, h, pal, cap, label, capPal = "black" }: { u: string; cx: number; base: number; w: number; h: number; pal: Pal; cap: Cap; label: Label; capPal?: Pal }) {
  const x = cx - w / 2;
  const top = base - h;
  const capH = cap === "screw" ? h * 0.1 : cap === "flip" ? h * 0.12 : h * 0.2;
  const neckW = w * 0.34;
  const shoulder = h * 0.12;
  const bodyTop = top + capH + h * 0.04 + shoulder; // where the straight part starts
  const r = w * 0.1;
  const body =
    `M${x} ${base - r} L${x} ${bodyTop + w * 0.12} Q${x} ${bodyTop} ${cx - neckW / 2} ${bodyTop - shoulder} L${cx + neckW / 2} ${bodyTop - shoulder} ` +
    `Q${x + w} ${bodyTop} ${x + w} ${bodyTop + w * 0.12} L${x + w} ${base - r} Q${x + w} ${base} ${x + w - r} ${base} L${x + r} ${base} Q${x} ${base} ${x} ${base - r} Z`;
  const ly = bodyTop + (base - bodyTop) * 0.2;
  const lh = (base - bodyTop) * 0.56;
  const lx = x + w * 0.05;
  const lw = w * 0.9;
  const bulge = Math.max(3, w * 0.05);
  const labelPath = `M${lx} ${ly} Q${cx} ${ly + bulge} ${lx + lw} ${ly} L${lx + lw} ${ly + lh} Q${cx} ${ly + lh + bulge} ${lx} ${ly + lh} Z`;
  const ink = label.dark ? "#fff" : "#0E1A33";
  const labelFill = label.dark ? "#10192F" : "#F6F8FC";
  const fs = Math.max(6, w * 0.14);
  const lines = labelLines(label.name);
  const nameSize = Math.min(fs * 0.95, (w * 0.82) / (Math.max(...lines.map((l) => l.length)) * 0.56));
  return (
    <g>
      <ellipse cx={cx + 3} cy={base + 1} rx={w * 0.72} ry={Math.max(4, w * 0.13)} fill={`url(#${u}-contact)`} />
      {/* neck + cap */}
      <rect x={cx - neckW / 2} y={top + capH} width={neckW} height={h * 0.06} fill={`url(#${u}-${capPal})`} />
      {cap === "screw" && (
        <g>
          <rect x={cx - w * 0.3} y={top} width={w * 0.6} height={capH} rx={2} fill={`url(#${u}-${capPal})`} />
          <ellipse cx={cx} cy={top + 1} rx={w * 0.3} ry={2.6} fill="#5A6F9E" opacity="0.7" />
          {Array.from({ length: 9 }, (_, i) => (
            <line key={i} x1={cx - w * 0.28 + i * ((w * 0.56) / 8)} y1={top + 3} x2={cx - w * 0.28 + i * ((w * 0.56) / 8)} y2={top + capH - 1} stroke="#fff" strokeOpacity="0.12" />
          ))}
        </g>
      )}
      {cap === "flip" && (
        <g>
          <rect x={cx - w * 0.36} y={top} width={w * 0.72} height={capH} rx={4} fill={`url(#${u}-${capPal})`} />
          <ellipse cx={cx} cy={top + 1} rx={w * 0.36} ry={3} fill="#5A6F9E" opacity="0.65" />
          <rect x={cx - w * 0.1} y={top + capH * 0.35} width={w * 0.2} height={capH * 0.3} rx={2} fill="#000" opacity="0.4" />
        </g>
      )}
      {cap === "trigger" && (
        <g>
          <rect x={cx - w * 0.2} y={top + capH * 0.55} width={w * 0.4} height={capH * 0.55} fill={`url(#${u}-${capPal})`} />
          <path d={`M${cx - w * 0.36} ${top + capH * 0.12} Q${cx - w * 0.36} ${top} ${cx - w * 0.24} ${top} L${cx + w * 0.34} ${top} L${cx + w * 0.55} ${top + capH * 0.18} L${cx + w * 0.55} ${top + capH * 0.42} L${cx + w * 0.34} ${top + capH * 0.52} L${cx - w * 0.24} ${top + capH * 0.6} Q${cx - w * 0.36} ${top + capH * 0.6} ${cx - w * 0.36} ${top + capH * 0.48} Z`} fill={`url(#${u}-${capPal})`} />
          <path d={`M${cx - w * 0.3} ${top + capH * 0.08} L${cx + w * 0.3} ${top + capH * 0.04}`} stroke="#fff" strokeOpacity="0.3" strokeWidth="1.4" strokeLinecap="round" />
          <path d={`M${cx + w * 0.2} ${top + capH * 0.55} Q${cx + w * 0.3} ${top + capH * 0.9} ${cx + w * 0.12} ${top + capH * 1.1}`} fill="none" stroke={`url(#${u}-${capPal})`} strokeWidth={Math.max(2.4, w * 0.07)} strokeLinecap="round" />
          <circle cx={cx + w * 0.55} cy={top + capH * 0.3} r={1.6} fill="#9FB3D8" />
        </g>
      )}
      {cap === "pump" && (
        <g>
          <rect x={cx - w * 0.05} y={top + capH * 0.35} width={w * 0.1} height={capH * 0.7} fill={`url(#${u}-${capPal})`} />
          <path d={`M${cx - w * 0.26} ${top + capH * 0.05} L${cx + w * 0.42} ${top + capH * 0.05} Q${cx + w * 0.5} ${top + capH * 0.05} ${cx + w * 0.5} ${top + capH * 0.2} L${cx + w * 0.5} ${top + capH * 0.34} L${cx - w * 0.26} ${top + capH * 0.38} Z`} fill={`url(#${u}-${capPal})`} />
          <path d={`M${cx - w * 0.2} ${top + capH * 0.12} L${cx + w * 0.3} ${top + capH * 0.12}`} stroke="#fff" strokeOpacity="0.35" strokeWidth="1.3" strokeLinecap="round" />
        </g>
      )}
      {/* the body, lit from the upper left */}
      <path d={body} fill={`url(#${u}-${pal})`} />
      <path d={body} fill={`url(#${u}-shade)`} opacity="0.55" />
      <path d={body} fill={`url(#${u}-ao)`} />
      <path d={`M${x + w - 1.2} ${bodyTop + w * 0.14} L${x + w - 1.2} ${base - r}`} stroke="#fff" strokeOpacity="0.28" strokeWidth="1.6" strokeLinecap="round" />
      <path d={`M${x + 1} ${base - r} L${x + 1} ${bodyTop + w * 0.12} Q${x + 1} ${bodyTop + 1} ${cx - neckW / 2} ${bodyTop - shoulder + 1}`} fill="none" stroke="#fff" strokeOpacity="0.22" strokeWidth="1.2" />
      {/* the label wraps the bottle */}
      <path d={labelPath} fill={labelFill} />
      <path d={labelPath} fill={`url(#${u}-shade)`} />
      <path d={`M${lx} ${ly + lh - lh * 0.16} Q${cx} ${ly + lh - lh * 0.16 + bulge} ${lx + lw} ${ly + lh - lh * 0.16} L${lx + lw} ${ly + lh} Q${cx} ${ly + lh + bulge} ${lx} ${ly + lh} Z`} fill={label.accent ?? "#FFC800"} />
      <text x={cx} y={ly + lh * 0.3} textAnchor="middle" fontSize={fs * 0.82} fontWeight={800} letterSpacing={fs * 0.06} fill={ink} fontFamily="Sora, Inter, sans-serif">
        BLUSSIT
      </text>
      {lines.map((line, i) => (
        <text key={i} x={cx} y={ly + lh * (0.52 + i * 0.18)} textAnchor="middle" fontSize={nameSize} fontWeight={700} fill={ink} fontFamily="Inter, sans-serif">
          {line}
        </text>
      ))}
      <text x={cx} y={ly + lh * 0.88} textAnchor="middle" fontSize={fs * 0.55} fontWeight={600} fill={ink} fillOpacity="0.7" fontFamily="Inter, sans-serif">
        {label.size}
      </text>
      {/* gloss */}
      <rect x={x + w * 0.13} y={bodyTop - shoulder * 0.4} width={w * 0.09} height={(base - bodyTop) * 0.86} rx={w * 0.045} fill={`url(#${u}-spec)`} />
    </g>
  );
}

/** A thick folded microfibre cloth. */
function Towels({ u, cx, base, w }: { u: string; cx: number; base: number; w: number }) {
  const slab = (i: number, tone: string) => {
    const th = w * 0.17;
    const y = base - th * (i + 1) - 1.5 * i;
    const x = cx - w / 2 + i * (w * 0.03);
    const ww = w - i * (w * 0.06);
    return (
      <g key={i}>
        <path d={`M${x} ${y + th} L${x + w * 0.12} ${y - th * 0.55} L${x + ww + w * 0.12} ${y - th * 0.55} L${x + ww} ${y + th * 0}`} fill="none" />
        <rect x={x} y={y} width={ww} height={th} rx={th * 0.3} fill={tone} />
        <path d={`M${x + th * 0.3} ${y} L${x + w * 0.1} ${y - th * 0.45} L${x + ww + w * 0.08} ${y - th * 0.45} L${x + ww - th * 0.3} ${y} Z`} fill="#fff" opacity="0.28" />
        <path d={`M${x + 4} ${y + th * 0.5} H${x + ww - 4}`} stroke="#fff" strokeOpacity="0.35" strokeWidth="1" strokeDasharray="2 3" />
        <rect x={x} y={y} width={ww} height={th} rx={th * 0.3} fill={`url(#${u}-shade)`} opacity="0.5" />
      </g>
    );
  };
  return (
    <g>
      <ellipse cx={cx + 4} cy={base + 1} rx={w * 0.62} ry={w * 0.09} fill={`url(#${u}-contact)`} />
      {slab(0, `url(#${u}-cloth)`)}
      {slab(1, "#2F7BFF")}
      {slab(2, "#6AA6FF")}
      <rect x={cx + w * 0.18} y={base - w * 0.55} width={w * 0.2} height={w * 0.1} rx={2} fill="#fff" opacity="0.92" />
      <text x={cx + w * 0.28} y={base - w * 0.475} textAnchor="middle" fontSize={w * 0.06} fontWeight={800} fill="#0E1A33" fontFamily="Sora, Inter, sans-serif">
        BLUSSIT
      </text>
    </g>
  );
}

function Podium({ u, cx, top, rx, ry, depth }: { u: string; cx: number; top: number; rx: number; ry: number; depth: number }) {
  return (
    <g>
      <ellipse cx={cx} cy={top + depth + ry * 0.55} rx={rx * 1.05} ry={ry * 0.9} fill="#0A1633" opacity="0.12" />
      <path d={`M${cx - rx} ${top} L${cx - rx} ${top + depth} A${rx} ${ry} 0 0 0 ${cx + rx} ${top + depth} L${cx + rx} ${top} Z`} fill={`url(#${u}-podium)`} />
      <ellipse cx={cx} cy={top} rx={rx} ry={ry} fill={`url(#${u}-top)`} />
      <ellipse cx={cx} cy={top} rx={rx * 0.86} ry={ry * 0.86} fill="none" stroke="#C9D7EC" strokeWidth="1.2" />
      <ellipse cx={cx} cy={top} rx={rx} ry={ry} fill="none" stroke="#fff" strokeWidth="1.4" opacity="0.9" />
    </g>
  );
}

/** The landing's group: a podium with three bottles and a cloth. */
export function ProductScene({ className = "" }: { className?: string }) {
  const u = "ps";
  return (
    <svg viewBox="8 0 464 330" className={className} role="img" aria-label="Blussit Quick Detailer, Car Polish and Scratch Remover bottles with a microfibre cloth">
      <Defs u={u} />
      <Podium u={u} cx={240} top={268} rx={210} ry={34} depth={34} />
      <Bottle u={u} cx={138} base={262} w={74} h={206} pal="black" cap="trigger" label={{ name: "Quick Detailer", size: "500 ml", dark: false }} capPal="black" />
      <Bottle u={u} cx={238} base={258} w={86} h={218} pal="black" cap="screw" label={{ name: "Car Polish", size: "500 ml", dark: false, accent: "#FFC800" }} capPal="black" />
      <Bottle u={u} cx={338} base={276} w={62} h={132} pal="black" cap="flip" label={{ name: "Scratch Remover", size: "250 ml", dark: false }} capPal="black" />
      <Towels u={u} cx={70} base={284} w={104} />
    </svg>
  );
}

const SHORT: Record<string, string> = {
  "foam-shampoo": "Car Shampoo",
  "quick-detailer": "Quick Detailer",
  "car-polish": "Car Polish",
  "scratch-remover": "Scratch Remover",
  "tyre-shine": "Tyre Shine",
  "interior-cleaner": "Interior Cleaner",
  "dashboard-polish": "Dash Polish",
};

/** One product drawing. `product.image` (a real photo) wins when set. */
export function ProductArt({ product, className = "" }: { product: Pick<Product, "id" | "name" | "size" | "art" | "tone" | "image">; className?: string }) {
  // Gradient names must be unique per drawing: a second copy of the same product inside a hidden element would
  // otherwise be the one the browser reads, and the bottle disappears.
  const u = `pa-${useId().replace(/[^a-zA-Z0-9]/g, "")}`;
  // A photo that no longer loads falls back to the drawing, never a broken-image mark.
  const [broken, setBroken] = useState<string | null>(null);
  if (product.image && broken !== product.image) return <img src={product.image} alt={product.name} loading="lazy" decoding="async" onError={() => setBroken(product.image!)} className={`object-contain ${className}`} />;
  const pal: Pal = product.tone === "yellow" ? "yellow" : product.tone === "blue" ? "blue" : product.tone === "green" ? "green" : "black";
  const label: Label = { name: SHORT[product.id] ?? product.name, size: product.size, dark: pal === "black" ? false : false, accent: pal === "yellow" ? "#0A66F0" : "#FFC800" };
  return (
    <svg viewBox="0 0 140 190" className={className} role="img" aria-label={product.name}>
      <Defs u={u} />
      {product.art === "towels" ? (
        <Towels u={u} cx={70} base={170} w={104} />
      ) : (
        <Bottle
          u={u}
          cx={70}
          base={172}
          w={product.art === "small" ? 70 : 78}
          h={product.art === "small" ? 120 : 164}
          pal={pal}
          cap={product.art === "spray" ? "trigger" : product.art === "pump" ? "pump" : product.art === "small" ? "flip" : "screw"}
          label={label}
          capPal={pal === "yellow" ? "black" : "black"}
        />
      )}
    </svg>
  );
}
