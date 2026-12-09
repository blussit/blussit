import { Link } from "react-router-dom";
import { ArrowUpRight, CalendarCheck, Car, Clock } from "lucide-react";
import { ProductScene } from "../ProductArt";

const NAVY = "#0E1A33";
const MUTED = "#5F6878";
const BLUE = "#0A66F0";

const STEPS = [
  { Icon: CalendarCheck, label: "Book Service" },
  { Icon: Clock, label: "Choose Time Slot" },
  { Icon: Car, label: "We Come To You" },
];

/**
 * Below the services: the car-care products (three bottles and a cloth on a podium, drawn with
 * depth), one line, one button to the Products page - and, beside it, how it works in three
 * steps. A soft sky-to-water backdrop ties it together.
 */
export function ProductsBand() {
  return (
    <section id="products" className="relative overflow-hidden bg-gradient-to-b from-white via-[#F2F8FF] to-[#E4F0FF] pb-10 pt-8 md:pb-14 md:pt-12">
      <svg className="pointer-events-none absolute inset-x-0 bottom-0 h-24 w-full" viewBox="0 0 1200 120" preserveAspectRatio="none" aria-hidden="true">
        <path d="M0 70 C150 30 300 110 450 70 S750 30 900 70 S1100 100 1200 60 L1200 120 L0 120Z" fill="#CFE3FF" opacity="0.55" />
        <path d="M0 90 C180 60 330 120 520 90 S850 60 1000 95 S1150 100 1200 85 L1200 120 L0 120Z" fill="#B7D4FF" opacity="0.5" />
      </svg>

      <div className="container-page relative">
        <div className="grid items-center gap-6 lg:grid-cols-[1.05fr_1fr_0.85fr] lg:gap-8">
          <div className="mx-auto w-full max-w-[420px] lg:max-w-none">
            <ProductScene className="block h-auto w-full" />
          </div>

          <div className="text-center lg:text-left">
            <h2 className="font-display text-[26px] font-extrabold leading-[1.15] tracking-[-0.01em] sm:text-[30px] lg:text-[34px]" style={{ color: NAVY }}>
              Give Your Vehicle The Care It Deserves
            </h2>
            <p className="mx-auto mt-2.5 max-w-[34ch] text-[15px] leading-[1.55] lg:mx-0" style={{ color: MUTED }}>
              Premium car-care products for a clean, protected and lasting shine.
            </p>
            <Link
              to="/products"
              className="mt-5 inline-flex h-12 items-center gap-2 rounded-xl px-6 text-[15px] font-bold text-white shadow-[0_10px_24px_rgba(10,102,240,0.28)] transition-transform hover:-translate-y-0.5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0]"
              style={{ backgroundColor: BLUE }}
            >
              Explore All Products
              <ArrowUpRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
            </Link>
          </div>

          <div id="how-it-works" className="lg:border-l lg:border-[#C9DAF2] lg:pl-8">
            <h3 className="text-center text-[13px] font-bold lg:text-left" style={{ color: NAVY }}>
              How It Works
            </h3>
            <ol className="relative mt-4 grid grid-cols-3 gap-2">
              <span className="pointer-events-none absolute left-[16%] right-[16%] top-[22px] border-t-2 border-dotted border-[#9DBBE8]" aria-hidden="true" />
              {STEPS.map(({ Icon, label }) => (
                <li key={label} className="relative flex flex-col items-center gap-2 text-center">
                  <span className="flex h-11 w-11 items-center justify-center rounded-full bg-white text-[#0A66F0] shadow-[0_4px_14px_rgba(10,102,240,0.18)]">
                    <Icon className="h-5 w-5" strokeWidth={2.2} aria-hidden="true" />
                  </span>
                  <span className="text-[12.5px] font-semibold leading-tight" style={{ color: NAVY }}>
                    {label}
                  </span>
                </li>
              ))}
            </ol>
          </div>
        </div>
      </div>
    </section>
  );
}
