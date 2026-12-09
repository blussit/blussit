import { Helmet } from "react-helmet-async";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Tag } from "lucide-react";
import { catalogApi } from "../../api/catalog";
import { usePublicCoupons } from "../../api/coupons";
import { COUPON_HOW_TO, CouponCard } from "../../components/shared/CouponCard";
import { useActiveOffers } from "../../components/public/LaunchOfferPopup";
import { serviceImage, titleCase } from "../../components/public/landing/shared";
import { BookButtons, MUTED, NAVY, PageHero, Section, SeoPage, useBookHref } from "./seo/SeoKit";

/** /offers - every live offer and coupon code, for visitors with no login. */
export default function OffersPublicPage() {
  const bookHref = useBookHref();
  const coupons = usePublicCoupons();
  const offers = useActiveOffers();
  const services = useQuery({ queryKey: ["public-services"], queryFn: () => catalogApi.services({ page_size: 100 }) });
  const loading = (coupons.isLoading || services.isLoading) && !coupons.data;
  const nothing = !loading && !coupons.data?.length && !offers.length;

  return (
    <SeoPage path="/offers" crumbs={[{ label: "Offers", path: "/offers" }]}>
      <Helmet>
        <title>Offers And Coupon Codes | Blussit</title>
        <meta name="description" content="Current Blussit car and bike wash offers and coupon codes for doorstep washes in Indore." />
      </Helmet>
      <PageHero eyebrow="Offers" title="Offers And Coupon Codes" intro="Every live offer in one place. Copy a code and use it when you book.">
        <BookButtons bookHref={bookHref} />
      </PageHero>

      {coupons.isError && !coupons.data && (
        <Section title="Coupon Codes">
          <p className="text-[15px]" style={{ color: MUTED }}>
            Couldn&apos;t load the coupon codes.{" "}
            <button type="button" className="font-semibold underline" onClick={() => void coupons.refetch()}>
              Try Again
            </button>
          </p>
        </Section>
      )}

      {!!coupons.data?.length && (
        <Section title="Coupon Codes" intro={COUPON_HOW_TO} tint>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {coupons.data.map((c) => (
              <CouponCard key={c.id} coupon={c} action={<Link to={bookHref} className="inline-flex h-10 items-center gap-1.5 rounded-full btn-gold px-5 text-[14px] font-bold" style={{ color: NAVY }}>Book Now <ArrowRight className="h-4 w-4" /></Link>} />
            ))}
          </div>
        </Section>
      )}

      {!!offers.length && (
        <Section title="Service Offers" intro="Special prices on selected washes. The price shown is what you pay.">
          <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {offers.map((o, i) => (
              <li key={o.service.id} className="overflow-hidden rounded-2xl border border-[#E4E9F1] bg-white">
                <div className="relative h-36 bg-[#EEF3FA]">
                  <img src={serviceImage(o.service, i)} alt="" loading="lazy" className="h-full w-full object-cover" />
                  <span className="absolute left-3 top-3 inline-flex items-center gap-1 rounded-full bg-[#FFD21F] px-2.5 py-1 text-xs font-bold" style={{ color: NAVY }}>
                    <Tag className="h-3.5 w-3.5" /> {o.tag}
                  </span>
                </div>
                <div className="flex items-end justify-between gap-3 p-4">
                  <div className="min-w-0">
                    <p className="truncate font-display text-[17px] font-bold">{titleCase(o.service.name)}</p>
                    <p className="mt-0.5 text-sm" style={{ color: MUTED }}>
                      {o.samePriceForAllCars ? "" : "From "}
                      <span className="tabular-nums text-lg font-bold" style={{ color: NAVY }}>₹{Math.round(o.price)}</span>
                      {o.original != null && <span className="ml-1.5 tabular-nums text-[#8A94A6] line-through">₹{Math.round(o.original)}</span>}
                    </p>
                  </div>
                  <Link to={`${bookHref}?service=${encodeURIComponent(o.service.slug || o.service.id)}`} className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-full btn-gold px-5 text-[14px] font-bold" style={{ color: NAVY }}>
                    Book <ArrowRight className="h-4 w-4" />
                  </Link>
                </div>
              </li>
            ))}
          </ul>
        </Section>
      )}

      {nothing && (
        <Section title="No Offers Right Now">
          <p className="text-[15px]" style={{ color: MUTED }}>New offers show up here first. You can still book a wash at the regular price.</p>
        </Section>
      )}
    </SeoPage>
  );
}
