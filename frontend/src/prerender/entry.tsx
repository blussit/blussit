import { renderToString } from "react-dom/server";
import { Route, Routes, StaticRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider, dehydrate, type DehydratedState } from "@tanstack/react-query";
import { HelmetProvider } from "react-helmet-async";
import { AuthProvider } from "../context/AuthContext";
import { ToastProvider } from "../context/ToastContext";
import { ConfirmProvider } from "../context/ConfirmContext";
import { PageSeo } from "../components/shared/PageSeo";
import { bookingPolicyApi, catalogApi, contentApi, vehicleTypeApi } from "../api/catalog";
import { subscriptionApi } from "../api/engagement";
import { societyLeadApi } from "../api/society";
import LandingPage from "../pages/public/LandingPage";
import { withPolicyAnswers } from "../data/faqs";
import PlansPage from "../pages/public/seo/PlansPage";
import { Link } from "react-router-dom";
import { Helmet } from "react-helmet-async";
import { PublicNavbar } from "../components/layout/PublicNavbar";
import { PublicFooter } from "../components/layout/PublicFooter";
import { BookHero } from "../components/booking/BookHero";
import { BookIntro } from "../components/booking/BookIntro";
import OffersPublicPage from "../pages/public/OffersPublicPage";
import MonthlyPlansPage from "../pages/public/seo/MonthlyPlansPage";
import SocietyPlansPage from "../pages/public/seo/SocietyPlansPage";
import ServicePolicyPage from "../pages/public/ServicePolicyPage";
import CancellationPolicyPage from "../pages/public/CancellationPolicyPage";
import PrivacyPolicyPage from "../pages/public/PrivacyPolicyPage";
import TermsPage from "../pages/public/TermsPage";

/**
 * Build-time renderer (`vite build --ssr`, driven by scripts/prerender.mjs).
 * Public pages are rendered to real HTML so search engines — and visitors
 * on slow phones — get the content without waiting for JavaScript.
 *
 * "Full" routes render the page body with the API data they show, fetched
 * with the SAME query keys and functions the components use, so the browser
 * can pick that data up (App.tsx) and its first render matches the HTML.
 * Every other route in pages.json gets its head tags only.
 */

const QUERIES = {
  services: { queryKey: ["public-services"], queryFn: () => catalogApi.services({ page_size: 100 }) },
  vehicleTypes: { queryKey: ["vehicle-types"], queryFn: () => vehicleTypeApi.list() },
  plans: { queryKey: ["public-plans"], queryFn: () => subscriptionApi.plans(true) },
  testimonials: { queryKey: ["public-testimonials"], queryFn: contentApi.testimonials },
  // Same key the landing FAQ section reads; empty/missing falls back to src/data/faqs.ts.
  faqs: { queryKey: ["public-faqs"], queryFn: contentApi.faqs },
  societyPitch: { queryKey: ["society-pitch"], queryFn: societyLeadApi.info },
  // The cancellation charges shown on /cancellation-policy.
  policy: { queryKey: ["booking-policy"], queryFn: bookingPolicyApi.get },
} as const;
type QueryName = keyof typeof QUERIES;

const LANDING_DATA: QueryName[] = ["services", "vehicleTypes", "plans", "testimonials", "faqs", "societyPitch"];
const SERVICES_DATA: QueryName[] = ["services"];

/** Keep in step with the public routes in App.tsx. */
const FULL_ROUTES: { pattern: RegExp; data: QueryName[] }[] = [
  { pattern: /^\/$/, data: LANDING_DATA },
  { pattern: /^\/plans$/, data: ["societyPitch"] },
  { pattern: /^\/plans\/monthly$/, data: [] },
  { pattern: /^\/plans\/society$/, data: ["societyPitch"] },
  // Crawlable intro + heading only: the wizard / coupon list / product grid fill in once the app starts.
  { pattern: /^\/(book|offers|products)$/, data: [] },
  // The policies are trust content people (and Google) read in full.
  { pattern: /^\/service-policy$/, data: SERVICES_DATA },
  { pattern: /^\/cancellation-policy$/, data: ["policy"] },
  { pattern: /^\/(privacy-policy|terms)$/, data: [] },
];

/** /book as a crawler sees it: the page's real heading and intro (the wizard itself needs the app). */
function BookPrerender() {
  return (
    <div className="min-h-screen bg-[#F6F8FC]">
      <PageSeo path="/book" />
      <PublicNavbar />
      <main className="w-full">
        <BookHero variant="page" />
        <BookIntro />
      </main>
      <PublicFooter />
    </div>
  );
}

/** /products while the shop is offline says so honestly (and is noindex, like the runtime Coming Soon page);
 *  built with SITEMAP_SHOP_LIVE=true it becomes the plain intro. One flag flips this, the sitemap entry and
 *  the noindex together — see scripts/generate-sitemap.mjs. */
function ProductsPrerender() {
  const live = (globalThis as { __SHOP_LIVE__?: boolean }).__SHOP_LIVE__ === true;
  return (
    <div className="min-h-screen bg-white">
      <PageSeo path="/products" />
      {!live && (
        <Helmet>
          <meta name="robots" content="noindex, follow" />
        </Helmet>
      )}
      <PublicNavbar />
      <main className="container-page flex min-h-[50vh] flex-col items-center justify-center py-16 text-center">
        <h1 className="font-display text-2xl font-bold text-[#0E1A33]">{live ? "Car Care Products" : "Shop Coming Soon"}</h1>
        <p className="mt-1.5 max-w-md text-[15px] text-[#5F6878]">
          {live
            ? "Car shampoo, quick detailer, tyre shine, interior cleaner and microfibre towels from Blussit — delivered anywhere in India, not just Indore."
            : "Our car care products are almost here."}
        </p>
        <Link to="/book" className="mt-5 inline-flex h-12 items-center rounded-full bg-[#FFDA05] px-7 text-[15px] font-bold text-[#0E1A33]">
          Book A Wash
        </Link>
      </main>
      <PublicFooter />
    </div>
  );
}

function PublicPages() {
  return (
    <Routes>
      <Route path="/" element={<LandingPage />} />
      <Route path="/plans" element={<PlansPage />} />
      <Route path="/products" element={<ProductsPrerender />} />
      <Route path="/book" element={<BookPrerender />} />
      <Route path="/offers" element={<OffersPublicPage />} />
      <Route path="/plans/monthly" element={<MonthlyPlansPage />} />
      <Route path="/plans/society" element={<SocietyPlansPage />} />
      <Route path="/service-policy" element={<ServicePolicyPage />} />
      <Route path="/cancellation-policy" element={<CancellationPolicyPage />} />
      <Route path="/privacy-policy" element={<PrivacyPolicyPage />} />
      <Route path="/terms" element={<TermsPage />} />
    </Routes>
  );
}

// One fetch per query for the whole build, however many pages use it.
const fetched = new Map<QueryName, Promise<unknown>>();
function load(name: QueryName): Promise<unknown> {
  if (!fetched.has(name)) {
    const timeout = new Promise((_, reject) => setTimeout(() => reject(new Error("timed out")), 15_000));
    fetched.set(name, Promise.race([QUERIES[name].queryFn(), timeout]));
  }
  return fetched.get(name)!;
}

export interface Rendered {
  /** Everything React rendered: head tags first (React 19 hoists them), then the body. */
  html: string;
  /** API data the page was rendered with, for the browser to start from. */
  state: DehydratedState | null;
  /** Data the page wanted but couldn't get — the build logs these. */
  missing: string[];
  full: boolean;
}

export async function render(path: string): Promise<Rendered> {
  const route = FULL_ROUTES.find((r) => r.pattern.test(path));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  const missing: string[] = [];
  for (const name of route?.data ?? []) {
    try {
      const data = await load(name);
      // The cancellation FAQ always carries the policy page's wording, here too (the page state shipped with the HTML).
      client.setQueryData(QUERIES[name].queryKey, name === "faqs" && Array.isArray(data) ? withPolicyAnswers(data) : data);
    } catch (err) {
      missing.push(`${name} (${err instanceof Error ? err.message : String(err)})`);
    }
  }
  const html = renderToString(
    <HelmetProvider>
      <QueryClientProvider client={client}>
        <StaticRouter location={path}>
          <AuthProvider>
            <ToastProvider>
              <ConfirmProvider>{route ? <PublicPages /> : <PageSeo path={path} />}</ConfirmProvider>
            </ToastProvider>
          </AuthProvider>
        </StaticRouter>
      </QueryClientProvider>
    </HelmetProvider>
  );
  return { html, state: route?.data.length ? dehydrate(client) : null, missing, full: !!route };
}
