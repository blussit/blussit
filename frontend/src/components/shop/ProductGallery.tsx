import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { ChevronLeft, ChevronRight, Play, X } from "lucide-react";
import { useDialogStack } from "../ui/Modal";
import { useBodyScrollLock } from "../../hooks/useBodyScrollLock";
import { youtubeId, type MediaItem } from "../../api/shop";
import { GOLD, IVORY, NAVY, RULE } from "./tokens";

const reduced = () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const ytThumb = (url: string) => `https://img.youtube.com/vi/${youtubeId(url) ?? ""}/hqdefault.jpg`;

const PlayBadge = ({ size = "md" }: { size?: "sm" | "md" }) => (
  <span className={`absolute left-1/2 top-1/2 flex -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full bg-black/65 text-white ${size === "sm" ? "h-7 w-7" : "h-16 w-16"}`} aria-hidden="true">
    <Play className={size === "sm" ? "h-3.5 w-3.5" : "h-7 w-7"} fill="currentColor" />
  </span>
);

/** A YouTube clip loads only after the customer taps it: no third-party code until then. */
function YouTubeSlide({ url, name, active }: { url: string; name: string; active: boolean }) {
  const [on, setOn] = useState(false);
  useEffect(() => {
    if (!active) setOn(false);
  }, [active]);
  const id = youtubeId(url);
  if (!id) return null;
  return on ? (
    <iframe title={`${name} video`} src={`https://www.youtube-nocookie.com/embed/${id}?autoplay=1&rel=0&playsinline=1`} allow="autoplay; encrypted-media; picture-in-picture; fullscreen" allowFullScreen className="h-full w-full border-0 bg-black" />
  ) : (
    <button type="button" onClick={() => setOn(true)} aria-label={`Play the ${name} video`} className="relative block h-full w-full bg-black focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-3px] focus-visible:outline-[#23408E]">
      <img src={ytThumb(url)} alt="" className="h-full w-full object-cover opacity-90" loading="lazy" decoding="async" />
      <PlayBadge />
    </button>
  );
}

/** Full-screen look at the pictures: arrows, Esc and swipe-free (tap outside) to close. */
function Lightbox({ images, start, name, onClose }: { images: string[]; start: number; name: string; onClose: () => void }) {
  const [i, setI] = useState(start);
  useDialogStack(true, onClose, "product-lightbox");
  useBodyScrollLock(true);
  const step = useCallback((d: number) => setI((n) => (n + d + images.length) % images.length), [images.length]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === "ArrowRight") step(1);
      if (e.key === "ArrowLeft") step(-1);
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [step]);
  return createPortal(
    <div className="fixed inset-0 z-[100000] flex items-center justify-center bg-white/97 p-4 sm:p-10" role="dialog" aria-modal="true" aria-label={`${name} photos`} onClick={onClose}>
      <button type="button" onClick={onClose} aria-label="Close photos" className="absolute right-4 top-4 flex h-11 w-11 items-center justify-center rounded-full border bg-white" style={{ borderColor: RULE }}><X className="h-5 w-5" /></button>
      <img src={images[i]} alt={`${name}, photo ${i + 1} of ${images.length}`} onClick={(e) => e.stopPropagation()} className="max-h-full max-w-full object-contain" />
      {images.length > 1 && (
        <>
          <button type="button" aria-label="Previous photo" onClick={(e) => { e.stopPropagation(); step(-1); }} className="absolute left-3 top-1/2 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full border bg-white sm:left-6" style={{ borderColor: RULE }}><ChevronLeft className="h-5 w-5" /></button>
          <button type="button" aria-label="Next photo" onClick={(e) => { e.stopPropagation(); step(1); }} className="absolute right-3 top-1/2 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full border bg-white sm:right-6" style={{ borderColor: RULE }}><ChevronRight className="h-5 w-5" /></button>
          <p className="absolute bottom-5 left-1/2 -translate-x-1/2 rounded-full border bg-white px-3 py-1 text-[13px] font-semibold tabular-nums" style={{ borderColor: RULE, color: NAVY }}>{i + 1} / {images.length}</p>
        </>
      )}
    </div>,
    document.body,
  );
}

/**
 * The product's pictures and videos in the order the admin set. One horizontal scroll-snap track: a swipe on a phone,
 * arrows and thumbnails on a laptop. Plain scrolling, no animation library; videos pause when you leave their slide.
 */
export function ProductGallery({ media: all, name, fallback, overlay }: { media: MediaItem[]; name: string; fallback: ReactNode; overlay?: ReactNode }) {
  // A photo that won't load leaves the gallery (the drawn product shows if none are left), never a broken-image mark.
  const [broken, setBroken] = useState<string[]>([]);
  const media = all.filter((m) => !(m.type === "image" && broken.includes(m.url)));
  const drop = (url: string) => setBroken((b) => (b.includes(url) ? b : [...b, url]));
  const track = useRef<HTMLDivElement>(null);
  const [idx, setIdx] = useState(0);
  const [zoom, setZoom] = useState<number | null>(null);
  const raf = useRef(0);
  const count = media.length;

  const onScroll = () => {
    cancelAnimationFrame(raf.current);
    raf.current = requestAnimationFrame(() => {
      const el = track.current;
      if (el && el.clientWidth) setIdx(Math.min(count - 1, Math.max(0, Math.round(el.scrollLeft / el.clientWidth))));
    });
  };
  useEffect(() => () => cancelAnimationFrame(raf.current), []);
  const go = (i: number) => {
    const el = track.current;
    if (!el) return;
    const n = Math.min(count - 1, Math.max(0, i));
    el.scrollTo({ left: n * el.clientWidth, behavior: reduced() ? "auto" : "smooth" });
    setIdx(n);
  };
  // A video that is no longer in view stops playing.
  useEffect(() => {
    track.current?.querySelectorAll("video").forEach((v, k) => {
      if (media.filter((m) => m.type === "video")[k] !== media[idx]) v.pause();
    });
  }, [idx, media]);

  if (!count) {
    return (
      <div className="relative flex aspect-square w-full items-end justify-center rounded-xl border p-8" style={{ backgroundColor: IVORY, borderColor: RULE }}>
        {overlay}
        {fallback}
      </div>
    );
  }
  const images = media.filter((m) => m.type === "image").map((m) => m.url);
  return (
    <div className="flex flex-col gap-3 md:flex-row md:items-start md:gap-4">
      <div className="relative min-w-0 flex-1 md:order-2">
        <div className="relative overflow-hidden rounded-xl border bg-white" style={{ borderColor: RULE }}>
          <div ref={track} onScroll={onScroll} className="hide-scrollbar flex aspect-square w-full snap-x snap-mandatory overflow-x-auto overscroll-x-contain" aria-roledescription="carousel" aria-label={`${name} photos and videos`}>
            {media.map((m, i) => (
              <div key={`${m.type}-${m.url}`} className="relative h-full w-full shrink-0 snap-center" role="group" aria-roledescription="slide" aria-label={`${i + 1} of ${count}`}>
                {m.type === "image" ? (
                  <button type="button" onClick={() => setZoom(images.indexOf(m.url))} aria-label={`Enlarge photo ${i + 1}`} tabIndex={i === idx ? 0 : -1} className="flex h-full w-full cursor-zoom-in items-center justify-center">
                    <img src={m.url} alt={`${name}, photo ${i + 1}`} onError={() => drop(m.url)} className="h-full w-full object-contain" loading={i === 0 ? "eager" : "lazy"} decoding="async" draggable={false} />
                  </button>
                ) : m.type === "video" ? (
                  <video src={m.url} controls playsInline preload="metadata" className="h-full w-full bg-black object-contain" aria-label={`${name} video`} />
                ) : (
                  <YouTubeSlide url={m.url} name={name} active={i === idx} />
                )}
              </div>
            ))}
          </div>
          {overlay}
          {count > 1 && (
            <>
              <button type="button" onClick={() => go(idx - 1)} disabled={idx === 0} aria-label="Previous" className="absolute left-3 top-1/2 hidden h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full border bg-white/95 transition-opacity hover:bg-white disabled:opacity-0 md:flex" style={{ borderColor: RULE }}><ChevronLeft className="h-5 w-5" /></button>
              <button type="button" onClick={() => go(idx + 1)} disabled={idx === count - 1} aria-label="Next" className="absolute right-3 top-1/2 hidden h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full border bg-white/95 transition-opacity hover:bg-white disabled:opacity-0 md:flex" style={{ borderColor: RULE }}><ChevronRight className="h-5 w-5" /></button>
              <p className="pointer-events-none absolute bottom-3 left-1/2 flex -translate-x-1/2 gap-1.5 md:hidden" aria-hidden="true">
                {media.map((m, i) => <span key={`${m.url}-dot`} className="h-1.5 rounded-full transition-[width,background-color] duration-200" style={{ width: i === idx ? 18 : 6, backgroundColor: i === idx ? NAVY : "rgba(14,26,51,0.25)" }} />)}
              </p>
            </>
          )}
        </div>
      </div>
      {count > 1 && (
        <ul className="hide-scrollbar flex gap-2 overflow-x-auto md:order-1 md:max-h-[460px] md:w-14 md:shrink-0 md:flex-col md:overflow-y-auto" aria-label="Choose a photo or video">
          {media.map((m, i) => (
            <li key={`${m.type}-${m.url}-t`} className="shrink-0">
              <button type="button" onClick={() => go(i)} aria-label={`Show ${m.type === "image" ? "photo" : "video"} ${i + 1}`} aria-current={i === idx} className="relative block h-14 w-14 overflow-hidden rounded-lg border-2 transition-colors" style={{ backgroundColor: IVORY, borderColor: i === idx ? NAVY : RULE, outlineColor: GOLD }}>
                {m.type === "image" ? <img src={m.url} alt="" className="h-full w-full object-contain" loading="lazy" decoding="async" /> : m.type === "video" ? <><video src={`${m.url}#t=0.1`} preload="metadata" muted playsInline className="pointer-events-none h-full w-full bg-black object-cover" /><PlayBadge size="sm" /></> : <><img src={ytThumb(m.url)} alt="" className="h-full w-full object-cover" loading="lazy" decoding="async" /><PlayBadge size="sm" /></>}
              </button>
            </li>
          ))}
        </ul>
      )}
      {zoom != null && zoom >= 0 && <Lightbox images={images} start={zoom} name={name} onClose={() => setZoom(null)} />}
    </div>
  );
}
