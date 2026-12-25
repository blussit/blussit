import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, ChevronLeft, ChevronRight } from "lucide-react";
import { shopApi } from "../../api/shop";
import { SERIF } from "./tokens";

/** The shop's hero: horizontally swipeable admin-uploaded banners (CSS scroll-snap, no animation
 *  library) with dots, arrows and a slow autoplay. Heading, subheading and the button are each
 *  only shown when the admin set them — a banner can be a plain offer photo with nothing on it.
 *  Renders nothing while there are no banners to show. */
export function ShopHero({ onPickCategory }: { onPickCategory: (slug: string) => void }) {
  const track = useRef<HTMLDivElement>(null);
  const [active, setActive] = useState(0);
  const paused = useRef(false);
  const { data: slides = [], isPending } = useQuery({ queryKey: ["shop-home-banners"], queryFn: shopApi.homeBanners });

  const go = useCallback((i: number) => {
    const el = track.current;
    if (!el || !slides.length) return;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    // Past the last real slide: glide into the clone tacked on after it (see the track below)
    // instead of wrapping straight to 0 — the clone is pixel-identical to slide 1, so continuing
    // to scroll forward into it reads as one unbroken loop rather than a stop-and-restart.
    if (i === slides.length && slides.length > 1 && !reduced) {
      el.scrollTo({ left: slides.length * el.clientWidth, behavior: "smooth" });
      return;
    }
    const n = (i + slides.length) % slides.length;
    el.scrollTo({ left: n * el.clientWidth, behavior: reduced ? "auto" : "smooth" });
  }, [slides.length]);

  useEffect(() => {
    const el = track.current;
    if (!el) return;
    const n = slides.length || 1;
    let raf = 0;
    let settle = 0;
    const onScroll = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => setActive(Math.round(el.scrollLeft / Math.max(el.clientWidth, 1)) % n));
      // Once scrolling has actually stopped (not mid-glide — reacting then would cut the motion
      // short right as it crosses into the clone), sitting on the clone means snapping back to the
      // real first slide underneath it: same picture, so the snap is invisible.
      window.clearTimeout(settle);
      settle = window.setTimeout(() => {
        if (Math.round(el.scrollLeft / Math.max(el.clientWidth, 1)) >= n) el.scrollTo({ left: 0, behavior: "auto" });
      }, 120);
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      el.removeEventListener("scroll", onScroll);
      cancelAnimationFrame(raf);
      window.clearTimeout(settle);
    };
  }, [slides.length]);

  useEffect(() => {
    if (slides.length < 2 || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const t = window.setInterval(() => {
      if (!paused.current && !document.hidden) go(active + 1);
    }, 5500);
    return () => window.clearInterval(t);
  }, [active, go, slides.length]);

  const hold = (v: boolean) => () => {
    paused.current = v;
  };

  // Hold the banner's box while it loads (same aspect ratios as the slides) so the grid below doesn't jump.
  if (!slides.length) return isPending ? <div aria-hidden="true" className="skeleton aspect-[2.7/1] w-full rounded-2xl md:aspect-[4.6/1]" /> : null;

  return (
    <section aria-roledescription="carousel" aria-label="Featured" className="relative" onPointerEnter={hold(true)} onPointerLeave={hold(false)} onFocus={hold(true)} onBlur={hold(false)}>
      <div ref={track} className="flex snap-x snap-mandatory overflow-x-auto rounded-2xl [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        {/* A clone of the first slide tacked on after the last one, purely so the last slide has
            somewhere forward to glide into — see `looping` above. Hidden from assistive tech: it's
            a duplicate, not new content. */}
        {(slides.length > 1 ? [...slides, slides[0]] : slides).map((s, i) => {
          const isClone = i === slides.length;
          const hasText = !!(s.heading || s.subheading || (s.button_label && s.category_slug));
          // aspect-[2.7/1] / md:aspect-[4.6/1] must match BANNER_ASPECT_MOBILE / BANNER_ASPECT in ./tokens (Tailwind needs the literal class, not the constant)
          return (
            <div key={isClone ? `${s.id}__loop` : s.id} role="group" aria-roledescription="slide" aria-label={`${(i % slides.length) + 1} of ${slides.length}`} aria-hidden={isClone || undefined} className="relative aspect-[2.7/1] w-full shrink-0 snap-center overflow-hidden bg-[#0F1A3A] md:aspect-[4.6/1]">
              <img src={s.image} alt="" loading={i === 0 ? "eager" : "lazy"} fetchPriority={i === 0 ? "high" : "auto"} decoding="async" className="absolute inset-0 h-full w-full object-cover" />
              {hasText && <div className="absolute inset-0 bg-gradient-to-r from-black/60 via-black/25 to-transparent" aria-hidden="true" />}
              {hasText && (
                <div className="relative z-10 flex h-full max-w-[70%] flex-col justify-center px-5 text-white sm:max-w-[60%] md:px-12">
                  {s.heading && (
                    <h2 className="whitespace-pre-line text-[18px] font-semibold leading-[1.1] sm:text-[25px] md:text-[32px]" style={{ fontFamily: SERIF }}>
                      {s.heading}
                    </h2>
                  )}
                  {s.subheading && <p className="mt-1.5 text-[12px] opacity-90 sm:text-[14px]">{s.subheading}</p>}
                  {s.button_label && s.category_slug && (
                    <button type="button" onClick={() => onPickCategory(s.category_slug as string)} className="shop-gold mt-3 inline-flex h-9 w-fit items-center gap-2 rounded-[10px] px-4 text-[13px] font-bold">
                      {s.button_label}
                      <ArrowRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
                    </button>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {slides.length > 1 && (
        <>
          <button type="button" aria-label="Previous slide" onClick={() => go(active - 1)} className="absolute left-3 top-1/2 hidden h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full bg-white/90 text-[#0F1A3A] shadow-md transition-colors hover:bg-white md:flex">
            <ChevronLeft className="h-5 w-5" />
          </button>
          <button type="button" aria-label="Next slide" onClick={() => go(active + 1)} className="absolute right-3 top-1/2 hidden h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full bg-white/90 text-[#0F1A3A] shadow-md transition-colors hover:bg-white md:flex">
            <ChevronRight className="h-5 w-5" />
          </button>
          <div className="absolute bottom-1.5 left-5 z-20 flex gap-1.5 md:left-12" role="tablist" aria-label="Choose slide">
            {slides.map((s, i) => (
              <button key={s.id} type="button" role="tab" aria-selected={i === active} aria-label={`Slide ${i + 1}`} onClick={() => go(i)} className="flex h-4 items-center">
                <span className={`block h-1.5 rounded-full transition-all duration-300 ${i === active ? "w-6 bg-[#D4AF4A]" : "w-1.5 bg-white/60"}`} />
              </button>
            ))}
          </div>
        </>
      )}
    </section>
  );
}
