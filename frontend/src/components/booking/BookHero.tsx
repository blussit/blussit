import { useLocation, useNavigate } from "react-router-dom";
import { ArrowLeft } from "lucide-react";

/**
 * "Book Your / Car Wash" header from the approved booking mockup.
 * `page` (the public /book page): the wide photo of a captain at work, copy
 * on its bright left side. `app` (inside the customer portal shell): the
 * same words, no photo — the shell already frames the page.
 */
export function BookHero({ variant }: { variant: "page" | "app" }) {
  const navigate = useNavigate();
  const location = useLocation();
  if (variant === "app") {
    return (
      <header className="mb-5 flex items-center gap-2">
        <button type="button" aria-label="Back" onClick={() => (location.key !== "default" ? navigate(-1) : navigate("/app"))} className="-ml-2 flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-[#0E1A33] transition-colors hover:bg-[#EEF3FA]">
          <ArrowLeft className="h-5 w-5" />
        </button>
        <h1 className="font-display text-[20px] font-extrabold leading-[1.15] tracking-[-0.02em] text-[#0E1A33] sm:text-[22px]">
          Book Your <span className="text-[#0A66F0]">Car Wash</span>
        </h1>
      </header>
    );
  }
  return (
    <section className="relative overflow-hidden bg-white">
      <picture>
        <source media="(min-width: 1024px)" srcSet="/img/book-hero-1600.webp" />
        <img
          src="/img/book-hero-960.webp"
          srcSet="/img/book-hero-720.webp 720w, /img/book-hero-960.webp 960w"
          sizes="100vw"
          width={960}
          height={320}
          alt="Blussit captain washing a car at the customer's doorstep"
          fetchPriority="high"
          className="absolute inset-0 h-full w-full object-cover object-[72%_center] sm:object-[85%_center] lg:object-right"
        />
      </picture>
      {/* Keeps the copy legible on the photo's bright left side. */}
      <div
        className="pointer-events-none absolute inset-0 sm:hidden"
        style={{ background: "linear-gradient(90deg, #FFFFFF 0%, rgba(255,255,255,0.94) 34%, rgba(255,255,255,0.55) 52%, rgba(255,255,255,0) 68%)" }}
      />
      <div
        className="pointer-events-none absolute inset-0 hidden sm:block"
        style={{ background: "linear-gradient(90deg, #FFFFFF 0%, rgba(255,255,255,0.95) 30%, rgba(255,255,255,0.6) 44%, rgba(255,255,255,0) 58%)" }}
      />
      <div className="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-[#F6F8FC] to-transparent" />

      <div className="relative mx-auto w-full max-w-[1200px] px-4 pb-12 pt-6 sm:px-6 sm:pb-20 sm:pt-12 lg:pb-24 lg:pt-14">
        <h1 className="font-display text-[22px] font-extrabold leading-[1.15] tracking-[-0.02em] text-[#0E1A33] sm:text-[24px]">
          Book Your
          <br />
          <span className="text-[#0A66F0]">Car Wash</span>
        </h1>
      </div>
    </section>
  );
}
