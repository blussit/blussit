import { useEffect } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, MessageCircle } from "lucide-react";
import { SeoPage } from "./seo/SeoKit";
import { ProductArt } from "../../components/public/ProductArt";
import { openBlussitWhatsApp } from "../../components/public/WhatsAppFloatingButton";
import { PRODUCTS } from "../../data/products";
import { INR } from "../../components/public/landing/shared";

// Classic, quiet palette for this page: ivory panels, a gold hairline, navy ink, a serif for names.
const NAVY = "#0E1A33";
const MUTED = "#5F6878";
const GOLD = "#B8902B";
const IVORY = "#FAF6EC";
const RULE = "#EADFC0";
const SERIF = '"Cormorant Garamond", "Iowan Old Style", Georgia, serif';

/** /products - the Blussit care range. Frontend only for now: "Enquire" opens WhatsApp. */
export default function ProductsPage() {
  // The serif is only needed here, so it is fetched only here.
  useEffect(() => {
    if (document.getElementById("serif-font")) return;
    const link = document.createElement("link");
    link.id = "serif-font";
    link.rel = "stylesheet";
    link.href = "https://fonts.googleapis.com/css2?family=Cormorant+Garamond:wght@500;600;700&display=swap";
    document.head.appendChild(link);
  }, []);

  return (
    <SeoPage path="/products" crumbs={[{ label: "Products", path: "/products" }]}>
      <section className="container-page pb-6 pt-10 text-center md:pt-14">
        <h1 className="text-[40px] font-semibold leading-[1.05] tracking-[-0.01em] md:text-[56px]" style={{ color: NAVY, fontFamily: SERIF }}>
          Car Care Products
        </h1>
        <span className="mx-auto mt-4 block h-px w-16" style={{ backgroundColor: GOLD }} aria-hidden="true" />
        <p className="mx-auto mt-4 max-w-[34ch] text-balance text-[16px] leading-[1.6] md:text-[18px]" style={{ color: MUTED }}>
          Professional care for your car, from your garage.
        </p>
      </section>

      <section className="container-page pb-14 pt-6 md:pb-20" aria-label="Products">
        <ul className="grid grid-cols-2 gap-3 sm:gap-5 lg:grid-cols-3 lg:gap-7">
          {PRODUCTS.map((p) => (
            <li key={p.id}>
              <article className="group flex h-full flex-col overflow-hidden rounded-[20px] border bg-white transition-shadow duration-300 hover:shadow-[0_18px_40px_rgba(14,26,51,0.10)]" style={{ borderColor: RULE }}>
                <div className="flex items-end justify-center px-4 pb-4 pt-8 sm:pt-10" style={{ backgroundColor: IVORY }}>
                  <ProductArt product={p} className="h-[150px] w-auto transition-transform duration-500 group-hover:-translate-y-1 sm:h-[210px]" />
                </div>
                <div className="flex flex-1 flex-col border-t p-3.5 sm:p-5" style={{ borderColor: RULE }}>
                  <h2 className="text-[19px] font-semibold leading-tight sm:text-[23px]" style={{ color: NAVY, fontFamily: SERIF }}>
                    {p.name}
                  </h2>
                  <p className="mt-0.5 text-[12.5px] sm:text-[13.5px]" style={{ color: MUTED }}>
                    {p.size}
                  </p>
                  <div className="mt-auto flex flex-wrap items-center justify-between gap-2 pt-3.5">
                    <span className="text-[18px] font-bold sm:text-[20px]" style={{ color: NAVY }}>
                      {INR(p.price)}
                    </span>
                    <button
                      type="button"
                      onClick={() => openBlussitWhatsApp(`Hi Blussit, I would like to order the ${p.name} (${p.size}).`)}
                      className="inline-flex min-h-10 items-center gap-1.5 rounded-full border px-3.5 text-[13px] font-semibold transition-colors hover:bg-[#FAF6EC] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#B8902B]"
                      style={{ borderColor: GOLD, color: NAVY }}
                    >
                      Enquire
                      <ArrowRight className="h-3.5 w-3.5" strokeWidth={2.5} aria-hidden="true" />
                    </button>
                  </div>
                </div>
              </article>
            </li>
          ))}
        </ul>

        <div className="mt-12 rounded-[24px] border px-6 py-9 text-center" style={{ borderColor: RULE, backgroundColor: IVORY }}>
          <h2 className="text-[28px] font-semibold md:text-[34px]" style={{ color: NAVY, fontFamily: SERIF }}>
            Not Sure What You Need?
          </h2>
          <p className="mx-auto mt-2 max-w-[36ch] text-[15px]" style={{ color: MUTED }}>
            Tell us about your car and we will suggest the right products.
          </p>
          <button
            type="button"
            onClick={() => openBlussitWhatsApp("Hi Blussit, can you help me choose car care products?")}
            className="mt-5 inline-flex min-h-12 items-center gap-2 rounded-xl bg-[#FFD21F] px-6 text-[15px] font-bold shadow-[0_8px_20px_rgba(255,200,0,0.28)] transition-transform hover:-translate-y-0.5"
            style={{ color: NAVY }}
          >
            <MessageCircle className="h-5 w-5" aria-hidden="true" />
            Chat On WhatsApp
          </button>
          <p className="mt-5 text-[14px]" style={{ color: MUTED }}>
            Want a wash too?{" "}
            <Link to="/#services" className="font-semibold underline" style={{ color: NAVY }}>
              See Our Services
            </Link>
          </p>
        </div>
      </section>
    </SeoPage>
  );
}
