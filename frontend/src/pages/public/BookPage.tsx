import { useEffect } from "react";
import { PublicNavbar } from "../../components/layout/PublicNavbar";
import { PublicFooter } from "../../components/layout/PublicFooter";
import { PageSeo } from "../../components/shared/PageSeo";
import { QuickBookFlow } from "../../components/booking/QuickBookFlow";
import { BookIntro } from "../../components/booking/BookIntro";
import { BookHero } from "../../components/booking/BookHero";
import { useAuth } from "../../context/AuthContext";
import { trackViewContent } from "../../lib/metaPixel";

/**
 * Holds the page's shape while a saved session is being checked. It carries
 * the real hero (the page's <h1>) so a crawler that renders the page before the
 * session check finishes still sees the heading — Bing reported "H1 missing"
 * when this was only grey boxes — and the hero photo starts loading at once.
 */
function BookSkeleton() {
  return (
    <div aria-busy="true">
      <BookHero variant="page" />
      <div className="mx-auto w-full max-w-[1200px] space-y-4 px-4 sm:px-6">
        <div className="h-[120px] animate-pulse rounded-[18px] bg-[#EEF1F5]" />
        <div className="h-[220px] animate-pulse rounded-[18px] bg-[#EEF1F5]" />
      </div>
    </div>
  );
}

/**
 * /book — the public booking page (approved v2 mockup). No login wall: a
 * guest books from a name and phone number and confirms with an OTP; a
 * signed-in customer gets the same page with their details, saved
 * addresses and plans already in.
 */
export default function BookPage() {
  const { user, isLoading } = useAuth();
  useEffect(() => trackViewContent("Booking page"), []);
  const mode = user?.role === "customer" ? "customer" : "public";
  return (
    <div className="min-h-screen bg-[#F6F8FC]">
      <PageSeo path="/book" />
      <PublicNavbar />
      <main className="w-full">
        {/* The flow restores the unfinished booking for whoever is signed
            in — mounting it before the saved session is checked restored
            the guest's (empty) draft and then overwrote the customer's. It
            remounts (key) if the person changes. */}
        {isLoading ? <BookSkeleton /> : <QuickBookFlow key={mode} mode={mode} layout="page" />}
        <BookIntro />
      </main>
      <PublicFooter />
    </div>
  );
}
