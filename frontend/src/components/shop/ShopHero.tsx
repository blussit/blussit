import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, ChevronLeft, ChevronRight } from "lucide-react";
import { ProductArt } from "../public/ProductArt";
import { getProduct, type CategoryId, type Product } from "../../data/products";
import { SERIF } from "./tokens";

interface Slide {
  title: string;
  line: string;
  cta: string;
  category: CategoryId | "all";
  bg: string;
  ink: string;
  products: string[];
}

// Copy makes no price or delivery promises: that stays in the catalogue and checkout.
const SLIDES: Slide[] = [
  { title: "Showroom Shine,\nAt Home", line: "Professional polish for your car.", cta: "Shop Polish", category: "polish", bg: "linear-gradient(115deg,#0E1A33 0%,#16294F 55%,#1F3A6E 100%)", ink: "#FFFFFF", products: ["car-polish", "quick-detailer"] },
  { title: "Wash Day\nEssentials", line: "Shampoo, towels and more.", cta: "Shop Wash Care", category: "wash", bg: "linear-gradient(115deg,#FAF6EC 0%,#F3E5B5 100%)", ink: "#0E1A33", products: ["foam-shampoo", "microfibre-towels"] },
  { title: "Fresh Inside\nOut", line: "Care for seats, dash and glass.", cta: "Shop Interior", category: "interior", bg: "linear-gradient(115deg,#14301F 0%,#1D4A31 100%)", ink: "#FFFFFF", products: ["leather-conditioner", "interior-cleaner"] },
];

/** The shop's hero: horizontally swipeable slides (CSS scroll-snap, no animation library) with dots, arrows and a slow autoplay. */
export function ShopHero({ onPick }: { onPick: (c: CategoryId | "all") => void }) {
  const track = useRef<HTMLDivElement>(null);
  const [active, setActive] = useState(0);
  const paused = useRef(false);

  const go = useCallback((i: number) => {
    const el = track.current;
    if (!el) return;
    const n = (i + SLIDES.length) % SLIDES.length;
    el.scrollTo({ left: n * el.clientWidth, behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }, []);

  useEffect(() => {
    const el = track.current;
    if (!el) return;
    let raf = 0;
    const onScroll = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => setActive(Math.round(el.scrollLeft / Math.max(el.clientWidth, 1))));
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      el.removeEventListener("scroll", onScroll);
      cancelAnimationFrame(raf);
    };
  }, []);

  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const t = window.setInterval(() => {
      if (!paused.current && !document.hidden) go(active + 1);
    }, 5500);
    return () => window.clearInterval(t);
  }, [active, go]);

  const hold = (v: boolean) => () => {
    paused.current = v;
  };

  return (
    <section aria-roledescription="carousel" aria-label="Featured" className="relative" onPointerEnter={hold(true)} onPointerLeave={hold(false)} onFocus={hold(true)} onBlur={hold(false)}>
      <div ref={track} className="flex snap-x snap-mandatory overflow-x-auto rounded-[22px] [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden md:rounded-[28px]">
        {SLIDES.map((s, i) => (
          <div key={s.title} role="group" aria-roledescription="slide" aria-label={`${i + 1} of ${SLIDES.length}`} className="relative flex min-h-[210px] w-full shrink-0 snap-center items-center overflow-hidden px-6 py-7 sm:min-h-[260px] md:min-h-[320px] md:px-14" style={{ background: s.bg, color: s.ink }}>
            <span className="pointer-events-none absolute -right-10 -top-16 h-56 w-56 rounded-full opacity-[0.12] md:h-80 md:w-80" style={{ background: "radial-gradient(circle,#FFD21F 0%,transparent 70%)" }} aria-hidden="true" />
            <div className="relative z-10 max-w-[52%]">
              <h2 className="whitespace-pre-line text-[30px] font-semibold leading-[1.04] sm:text-[40px] md:text-[56px]" style={{ fontFamily: SERIF }}>
                {s.title}
              </h2>
              <span className="mt-3 block h-px w-12" style={{ backgroundColor: "#D4AF4A" }} aria-hidden="true" />
              <p className="mt-3 text-[13.5px] opacity-85 sm:text-[16px]">{s.line}</p>
              <button type="button" onClick={() => onPick(s.category)} className="btn-gold mt-4 inline-flex h-10 items-center gap-2 rounded-full px-5 text-[13.5px] font-bold sm:h-11 sm:text-[14.5px]" style={{ color: "#0E1A33" }}>
                {s.cta}
                <ArrowRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
              </button>
            </div>
            <div className="pointer-events-none absolute bottom-0 right-3 z-10 flex items-end gap-1 sm:right-10 md:gap-3" aria-hidden="true">
              {s.products.map((id, k) => {
                const p = getProduct(id) as Product;
                return <ProductArt key={id} product={p} className={`w-auto drop-shadow-[0_10px_14px_rgba(0,0,0,0.25)] ${k === 0 ? "h-[130px] sm:h-[190px] md:h-[250px]" : "h-[100px] sm:h-[150px] md:h-[200px]"}`} />;
              })}
            </div>
          </div>
        ))}
      </div>

      <button type="button" aria-label="Previous slide" onClick={() => go(active - 1)} className="absolute left-3 top-1/2 hidden h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full bg-white/90 text-[#0E1A33] shadow-md transition-colors hover:bg-white md:flex">
        <ChevronLeft className="h-5 w-5" />
      </button>
      <button type="button" aria-label="Next slide" onClick={() => go(active + 1)} className="absolute right-3 top-1/2 hidden h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full bg-white/90 text-[#0E1A33] shadow-md transition-colors hover:bg-white md:flex">
        <ChevronRight className="h-5 w-5" />
      </button>
      <div className="absolute bottom-3 left-6 z-20 flex gap-1.5 md:left-14" role="tablist" aria-label="Choose slide">
        {SLIDES.map((s, i) => (
          <button key={s.title} type="button" role="tab" aria-selected={i === active} aria-label={`Slide ${i + 1}`} onClick={() => go(i)} className="flex h-4 items-center" >
            <span className={`block h-1.5 rounded-full transition-all duration-300 ${i === active ? "w-6 bg-[#D4AF4A]" : "w-1.5 bg-white/60"}`} />
          </button>
        ))}
      </div>
    </section>
  );
}
