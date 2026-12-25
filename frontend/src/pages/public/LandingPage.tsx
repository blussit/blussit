import { useState } from "react";
import { useEffect } from "react";
import { CityPrompt } from "../../components/customer/city/CityPrompt";
import { cityAsked, getLocalCity } from "../../lib/city";
import { useLocation, useNavigate } from "react-router-dom";
import { PublicNavbar } from "../../components/layout/PublicNavbar";
import { PublicFooter } from "../../components/layout/PublicFooter";
import { LandingHero } from "../../components/public/LandingHeroNew";
import { ServicesShowcase } from "../../components/public/landing/ServicesShowcase";
import { TrustedBrands } from "../../components/public/landing/TrustedBrands";
import { ProductsBand } from "../../components/public/landing/ProductsBand";
import { PlansBanners } from "../../components/public/landing/PlansBanners";
import { VideoReviews } from "../../components/public/landing/VideoReviews";
import { ReviewsShowcase } from "../../components/public/landing/ReviewsShowcase";
import { FaqSection } from "../../components/public/landing/FaqSection";
import { AboutBlussit } from "../../components/public/landing/AboutBlussit";
import { LaunchOfferPopup, useActiveOffers, useOffersLoading } from "../../components/public/LaunchOfferPopup";
import { OfferBar } from "../../components/public/landing/OfferBar";
import { PageSeo } from "../../components/shared/PageSeo";
import { useAuth } from "../../context/AuthContext";
import { scrollToSection } from "../../lib/sections";

/**
 * The home page: hero → services → the car makes we serve → the car-care shelf → plans (two banners, each
 * opening its own page) → video reviews → written reviews → FAQ. The navbar jumps to these sections
 * (lib/sections.ts); /services, /plans and the other search-landing pages
 * (pages/public/seo) cover the same ground in depth.
 */
export default function LandingPage() {
  // A first visit is asked for its city before anything else pops up.
  const [askCity, setAskCity] = useState(() => typeof window !== "undefined" && !cityAsked() && !getLocalCity() && !window.location.hash);
  const navigate = useNavigate();
  const location = useLocation();
  const { user } = useAuth();

  // Arriving with /#services, /#plans… (navbar or footer from another page,
  // or an old /services link): jump there once the section has rendered,
  // then once more after the sections above it have finished loading.
  useEffect(() => {
    const id = decodeURIComponent(location.hash.slice(1));
    if (!id) return;
    let tries = 0;
    let settle = 0;
    const timer = window.setInterval(() => {
      if (scrollToSection(id, "auto")) {
        window.clearInterval(timer);
        settle = window.setTimeout(() => scrollToSection(id, "auto"), 700);
      } else if (++tries > 40) {
        window.clearInterval(timer);
      }
    }, 75);
    return () => {
      window.clearInterval(timer);
      window.clearTimeout(settle);
    };
  }, [location.hash]);
  // A logged-in customer already has an account, saved vehicles/addresses —
  // send them straight to the after-login booking page instead of the
  // guest wizard (which exists only to let a not-yet-logged-in visitor
  // book at all). Staff roles never see this landing page's CTA in
  // practice, but the guest wizard remains a safe fallback for them too.
  const bookPath = user?.role === "customer" ? "/app/book" : "/book";
  const bookService = (slug?: string) => navigate(slug ? `${bookPath}?service=${encodeURIComponent(slug)}` : bookPath);
  const offers = useActiveOffers();
  const offersLoading = useOffersLoading();
  const offer = offers[0] ?? null;
  const claimOffer = () => offer && bookService(offer.service.slug);

  return (
    <div className="min-h-dvh bg-white text-[#0E1A33]">
      <PageSeo path="/" />
      <PublicNavbar overlay />
      {/* Not over a visitor headed for a section (/#how-it-works from the
          footer) — the popup locks scrolling, so they'd be stuck at the top. */}
      {offer && !location.hash && !askCity && <LaunchOfferPopup offer={offer} onClaim={claimOffer} />}
      {askCity && <CityPrompt onDone={() => setAskCity(false)} />}
      <main>
      <LandingHero onBook={bookService} offer={<OfferBar offers={offers} loading={offersLoading} onBook={bookService} />} />
      <ServicesShowcase row />
      <TrustedBrands />
      <ProductsBand />
      <PlansBanners />
      <VideoReviews id="reviews" />
      <ReviewsShowcase />
      <FaqSection />
      <AboutBlussit />
      </main>
      <PublicFooter />
    </div>
  );
}
