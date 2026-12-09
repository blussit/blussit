import { Link } from "react-router-dom";
import { ArrowUpRight } from "lucide-react";
import { ProductScene } from "../ProductArt";

const NAVY = "#0E1A33";
const MUTED = "#5F6878";
const BLUE = "#0A66F0";

/**
 * Below the services: one short tile for the car-care products. The three bottles (and a cloth)
 * stand on their podium inside the tile and rise out of its top edge; beside them a line and
 * one button open the Products page. Real photos can replace the drawing later (data/products.ts).
 */
export function ProductsBand() {
  return (
    <section id="products" className="bg-white pb-2 pt-14 md:pt-[72px]">
      <div className="container-page">
        <div className="relative flex min-h-[132px] items-center rounded-[26px] border border-[#D6E5FB] bg-gradient-to-r from-[#E6F0FF] via-[#F0F6FF] to-[#F8FBFF] pl-[196px] pr-4 max-[359px]:pl-[142px] max-[359px]:pr-3 shadow-[0_8px_26px_rgba(10,102,240,0.08)] md:min-h-[158px] md:pl-[350px] md:pr-8">
          <div className="pointer-events-none absolute bottom-[-6px] left-[-16px] w-[214px] max-[359px]:left-[-12px] max-[359px]:w-[158px] md:bottom-[-8px] md:left-3 md:w-[330px]">
            <ProductScene className="block h-auto w-full drop-shadow-[0_14px_14px_rgba(10,26,60,0.12)]" />
          </div>
          <div className="flex w-full flex-col items-start gap-3 py-4 md:flex-row md:items-center md:justify-between md:gap-8">
            <div className="min-w-0">
              <h2 className="font-display text-[18px] font-extrabold leading-[1.2] tracking-[-0.01em] md:text-[26px]" style={{ color: NAVY }}>
                Car Care Products
              </h2>
              <p className="mt-1 hidden text-[14px] leading-snug sm:block md:text-[15px]" style={{ color: MUTED }}>
                For a clean, protected and lasting shine.
              </p>
            </div>
            <Link
              to="/products"
              className="inline-flex h-10 shrink-0 items-center gap-1 whitespace-nowrap rounded-xl px-3.5 max-[359px]:px-2.5 max-[359px]:text-[12px] text-[13px] font-bold text-white shadow-[0_8px_20px_rgba(10,102,240,0.26)] transition-transform hover:-translate-y-0.5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0] md:h-12 md:gap-1.5 md:px-6 md:text-[15px]"
              style={{ backgroundColor: BLUE }}
            >
              Explore Products
              <ArrowUpRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
            </Link>
          </div>
        </div>
      </div>
    </section>
  );
}
