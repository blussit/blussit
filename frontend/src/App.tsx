import { lazy, Suspense } from "react";
import { CityPriceSync } from "./components/customer/city/CityPriceSync";
import { RouteFallback } from "./components/shared/RouteFallback";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { ErrorBoundary } from "./components/shared/ErrorBoundary";
import { MutationCache, QueryClient, QueryClientProvider, hydrate, type DehydratedState } from "@tanstack/react-query";
import { getErrorMessage, onApiWrite } from "./lib/api-client";
import { refreshLiveData } from "./hooks/useLiveRefresh";
import { toastBus } from "./context/ToastContext";
import { AuthProvider } from "./context/AuthContext";
import { ToastProvider } from "./context/ToastContext";
import { CartProvider } from "./context/CartContext";
import { ToastContainer } from "./components/shared/ToastContainer";
import { ConfirmProvider } from "./context/ConfirmContext";
import { ConfirmDialog } from "./components/shared/ConfirmDialog";
import { ProtectedRoute, GuestOnlyRoute } from "./routes/ProtectedRoute";
import { StaffBookingRedirect } from "./routes/StaffBookingRedirect";
import { ScrollRestoration } from "./components/shared/ScrollRestoration";
import { VisitBeacon } from "./components/shared/VisitBeacon";
import { HolidayGate } from "./components/public/HolidayGate";

import LandingPage from "./pages/public/LandingPage";
// The search-landing pages are pre-rendered to HTML at build time, so they
// load with the entry bundle: a lazy chunk would swap that HTML for a
// spinner before showing the very same page.
import PlansPage from "./pages/public/seo/PlansPage";
import ProductsPage from "./pages/public/ProductsPage";
import { ShopRoute } from "./components/shop/ShopGate";
const ShopOrdersPage = lazy(() => import("./pages/customer/ShopOrdersPage"));
const ShopOrderDetailPage = lazy(() => import("./pages/customer/ShopOrderDetailPage"));
const ShopAddressesPage = lazy(() => import("./pages/customer/ShopAddressesPage"));
const WishlistPage = lazy(() => import("./pages/customer/WishlistPage"));
const ProductDetailPage = lazy(() => import("./pages/public/ProductDetailPage"));
const CheckoutPage = lazy(() => import("./pages/public/CheckoutPage"));
import MonthlyPlansPage from "./pages/public/seo/MonthlyPlansPage";
import SocietyPlansPage from "./pages/public/seo/SocietyPlansPage";
import ServiceAreasPage from "./pages/public/seo/ServiceAreasPage";
import CityRoute from "./pages/public/seo/CityPage";
import NotFoundPage from "./pages/public/seo/NotFoundPage";
import ServicePolicyPage from "./pages/public/ServicePolicyPage";
import CancellationPolicyPage from "./pages/public/CancellationPolicyPage";
import PrivacyPolicyPage from "./pages/public/PrivacyPolicyPage";
import TermsPage from "./pages/public/TermsPage";
import { loadBookPage, loadLoginPage } from "./routes/prefetch";
import { SocietyGate } from "./components/society/SocietyGate";

// Only the landing page ships in the first download; everything else loads
// on demand (the booking wizard and login are also prefetched while idle —
// see routes/prefetch.ts — so they still open instantly).
const BookPage = lazy(loadBookPage);
const LoginPage = lazy(loadLoginPage);
// Local test setup only — dropped entirely from production builds.
const LocalEnvBadge = import.meta.env.DEV ? lazy(() => import("./components/dev/LocalEnvBadge")) : null;
const ForgotPasswordPage = lazy(() => import("./pages/auth/ForgotPasswordPage"));
const SocietyFormPage = lazy(() => import("./pages/society/SocietyFormPage"));

const CustomerLayout = lazy(() => import("./pages/customer/CustomerLayout"));
const DashboardHomePage = lazy(() => import("./pages/customer/DashboardHomePage"));
const NewBookingPage = lazy(() => import("./pages/customer/NewBookingPage"));
const MyBookingsPage = lazy(() => import("./pages/customer/MyBookingsPage"));
const BookingDetailPage = lazy(() => import("./pages/customer/BookingDetailPage"));
const ThankYouPage = lazy(() => import("./pages/customer/ThankYouPage"));
const SubscriptionsPage = lazy(() => import("./pages/customer/SubscriptionsPage"));
const BuildPlanPage = lazy(() => import("./pages/customer/BuildPlanPage"));
const AddressesPage = lazy(() => import("./pages/customer/AddressesPage"));
const SupportPage = lazy(() => import("./pages/customer/SupportPage"));
const GaragePage = lazy(() => import("./pages/customer/GaragePage"));
const SettingsPage = lazy(() => import("./pages/customer/SettingsPage"));
const OffersPage = lazy(() => import("./pages/customer/OffersPage"));
const OffersPublicPage = lazy(() => import("./pages/public/OffersPublicPage"));
const WalletPage = lazy(() => import("./pages/customer/WalletPage"));

const CaptainLayout = lazy(() => import("./pages/captain/CaptainLayout"));
const CaptainTodayPage = lazy(() => import("./pages/captain/CaptainTodayPage"));
const CaptainJobsPage = lazy(() => import("./pages/captain/CaptainJobsPage"));
const CaptainJobPage = lazy(() => import("./pages/captain/CaptainJobPage"));
const CaptainAttendancePage = lazy(() => import("./pages/captain/CaptainAttendancePage"));
const CaptainEarningsPage = lazy(() => import("./pages/captain/CaptainEarningsPage"));
const CaptainProfilePage = lazy(() => import("./pages/captain/CaptainProfilePage"));
const CaptainSocietiesPage = lazy(() => import("./pages/captain/CaptainSocietiesPage"));

const ManagerLayout = lazy(() => import("./pages/manager/ManagerLayout"));
const ManagerDashboardPage = lazy(() => import("./pages/manager/ManagerDashboardPage"));
const ManagerNewBookingPage = lazy(() => import("./pages/manager/ManagerNewBookingPage"));
const ManagerLogJobPage = lazy(() => import("./pages/manager/ManagerLogJobPage"));
const BookingQueuePage = lazy(() => import("./pages/manager/BookingQueuePage"));
const ManagerCaptainsPage = lazy(() => import("./pages/manager/ManagerCaptainsPage"));
const ManagerSubscribersPage = lazy(() => import("./pages/manager/ManagerSubscribersPage"));
const ManagerSellPlanPage = lazy(() => import("./pages/manager/ManagerSellPlanPage"));
const ManagerBuildPlanPage = lazy(() => import("./pages/manager/ManagerBuildPlanPage"));
const ManagerInventoryPage = lazy(() => import("./pages/manager/ManagerInventoryPage"));
const ManagerComplaintsPage = lazy(() => import("./pages/manager/ManagerComplaintsPage"));
const ManagerReviewsPage = lazy(() => import("./pages/manager/ManagerReviewsPage"));
const ManagerSocietiesPage = lazy(() => import("./pages/manager/ManagerSocietiesPage"));
const ManagerSocietyDetailPage = lazy(() => import("./pages/manager/ManagerSocietyDetailPage"));
const ManagerSocietyPlannerPage = lazy(() => import("./pages/manager/ManagerSocietyPlannerPage"));
const ManagerSocietyScheduleSettingsPage = lazy(() => import("./pages/manager/ManagerSocietyScheduleSettingsPage"));
const ManagerChargesPage = lazy(() => import("./pages/manager/ManagerChargesPage"));
const ManagerCustomPlansPage = lazy(() => import("./pages/manager/ManagerCustomPlansPage"));
const ManagerSalaryPage = lazy(() => import("./pages/manager/ManagerSalaryPage"));

const AdminLayout = lazy(() => import("./pages/admin/AdminLayout"));
const AdminShopLayout = lazy(() => import("./pages/admin/shop/AdminShopLayout"));
const AdminShopDashboardPage = lazy(() => import("./pages/admin/shop/AdminShopDashboardPage"));
const AdminShopHomeBannersPage = lazy(() => import("./pages/admin/shop/AdminShopHomeBannersPage"));
const AdminShopProductsPage = lazy(() => import("./pages/admin/shop/AdminShopProductsPage"));
const AdminShopStockPage = lazy(() => import("./pages/admin/shop/AdminShopStockPage"));
const AdminShopCategoriesPage = lazy(() => import("./pages/admin/shop/AdminShopCategoriesPage"));
const AdminShopGroupsPage = lazy(() => import("./pages/admin/shop/AdminShopGroupsPage"));
const AdminShopCombosPage = lazy(() => import("./pages/admin/shop/AdminShopCombosPage"));
const AdminShopOffersPage = lazy(() => import("./pages/admin/shop/AdminShopOffersPage"));
const AdminShopCouponsPage = lazy(() => import("./pages/admin/shop/AdminShopCouponsPage"));
const AdminShopReviewsPage = lazy(() => import("./pages/admin/shop/AdminShopReviewsPage"));
const AdminShopOrdersPage = lazy(() => import("./pages/admin/shop/AdminShopOrdersPage"));
const AdminShopCartsPage = lazy(() => import("./pages/admin/shop/AdminShopCartsPage"));
const AdminShopSettingsPage = lazy(() => import("./pages/admin/shop/AdminShopSettingsPage"));
const AdminDashboardPage = lazy(() => import("./pages/admin/AdminDashboardPage"));
const AdminBookingsPage = lazy(() => import("./pages/admin/AdminBookingsPage"));
const AdminUsersPage = lazy(() => import("./pages/admin/AdminUsersPage"));
const AdminCaptainsPage = lazy(() => import("./pages/admin/AdminCaptainsPage"));
const AdminServiceCentersPage = lazy(() => import("./pages/admin/AdminServiceCentersPage"));
const AdminServiceZonesPage = lazy(() => import("./pages/admin/AdminServiceZonesPage"));
const AdminSlotCapacityPage = lazy(() => import("./pages/admin/AdminSlotCapacityPage"));
const AdminServicesPage = lazy(() => import("./pages/admin/AdminServicesPage"));
const AdminVehicleTypesPage = lazy(() => import("./pages/admin/AdminVehicleTypesPage"));
const AdminComboOffersPage = lazy(() => import("./pages/admin/AdminComboOffersPage"));
const AdminHomepageSettingsPage = lazy(() => import("./pages/admin/AdminHomepageSettingsPage"));
const AdminCityPagesPage = lazy(() => import("./pages/admin/AdminCityPagesPage"));
const AdminContactMessagesPage = lazy(() => import("./pages/admin/AdminContactMessagesPage"));
const AdminPlanEnquiriesPage = lazy(() => import("./pages/admin/AdminPlanEnquiriesPage"));
const AdminWhatsAppPage = lazy(() => import("./pages/admin/AdminWhatsAppPage"));
const AdminCoverageLeadsPage = lazy(() => import("./pages/admin/AdminCoverageLeadsPage"));
const AdminPricingPage = lazy(() => import("./pages/admin/AdminPricingPage"));
const AdminSubscriptionPlansPage = lazy(() => import("./pages/admin/AdminSubscriptionPlansPage"));
const AdminPurchasedPlansPage = lazy(() => import("./pages/admin/AdminPurchasedPlansPage"));
const AdminCouponsPage = lazy(() => import("./pages/admin/AdminCouponsPage"));
const AdminCouponBundlesPage = lazy(() => import("./pages/admin/AdminCouponBundlesPage"));
const AdminCouponBundleImportPage = lazy(() => import("./pages/admin/AdminCouponBundleImportPage"));
const AdminCouponBundleDetailPage = lazy(() => import("./pages/admin/AdminCouponBundleDetailPage"));
const AdminComplaintsPage = lazy(() => import("./pages/admin/AdminComplaintsPage"));
const AdminReviewsPage = lazy(() => import("./pages/admin/AdminReviewsPage"));
const AdminAuditLogsPage = lazy(() => import("./pages/admin/AdminAuditLogsPage"));
const AdminSocietyRequestsPage = lazy(() => import("./pages/admin/AdminSocietyRequestsPage"));
const AdminSocietiesPage = lazy(() => import("./pages/admin/AdminSocietiesPage"));
const AdminSocietyDetailPage = lazy(() => import("./pages/admin/AdminSocietyDetailPage"));
const AdminSocietyPlansPage = lazy(() => import("./pages/admin/AdminSocietyPlansPage"));
const AdminSocietyPlannerPage = lazy(() => import("./pages/admin/AdminSocietyPlannerPage"));
const AdminSocietyScheduleSettingsPage = lazy(() => import("./pages/admin/AdminSocietyScheduleSettingsPage"));
const AdminContentPage = lazy(() => import("./pages/admin/AdminContentPage"));
const AdminChargesPage = lazy(() => import("./pages/admin/AdminChargesPage"));
const AdminCustomPlansPage = lazy(() => import("./pages/admin/AdminCustomPlansPage"));
const AdminHolidaysPage = lazy(() => import("./pages/admin/AdminHolidaysPage"));
const AdminFinancePage = lazy(() => import("./pages/admin/AdminFinancePage"));
const AdminTaxReportPage = lazy(() => import("./pages/admin/AdminTaxReportPage"));
const AdminSalaryPage = lazy(() => import("./pages/admin/AdminSalaryPage"));
const PayrollInvoicePage = lazy(() => import("./components/payroll/InvoicePage"));
const AdminFranchisePage = lazy(() => import("./pages/admin/AdminFranchisePage"));

const ProfilePage = lazy(() => import("./pages/shared/ProfilePage"));
const CustomerProfilePage = lazy(() => import("./pages/customer/CustomerProfilePage"));
const NotificationsPage = lazy(() => import("./pages/shared/NotificationsPage"));

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 30_000 } },
  mutationCache: new MutationCache({
    // Safety net for every mutation that doesn't handle its own error —
    // roughly a dozen admin/manager actions used to fail in total silence
    // (suspend user, delete coupon, resolve issue, mark-read, ...).
    onError: (error, _variables, _context, mutation) => {
      if (mutation.options.onError) return; // handled locally
      toastBus.emit?.({ tone: "error", title: "That Didn't Save", message: getErrorMessage(error) });
    },
  }),
});

// Whoever just did something (cancelled, rescheduled, paid, assigned, gave a
// discount, bought a plan …) sees every screen it touched update — lists,
// detail, dashboards, wallet, plans — even where an action's own onSuccess
// forgot a key, and after a "changed under you" conflict. Debounced and
// limited to live data (hooks/useLiveRefresh.ts).
onApiWrite(() => refreshLiveData(queryClient));

// A pre-rendered page ships the API data it was rendered with (see
// scripts/prerender.mjs): start from it so the first render matches the HTML,
// then refetch as usual — it's stale by definition.
const prerendered = (window as { __BLUSSIT_QUERIES__?: DehydratedState }).__BLUSSIT_QUERIES__;
if (prerendered) hydrate(queryClient, prerendered);

// A render crash anywhere in the route tree used to take the whole app to
// a blank white page — nothing caught it. This resets automatically on
// every navigation (see ErrorBoundary's resetKey), so leaving the page
// that crashed clears it without needing a hard reload.
function RoutedErrorBoundary({ children }: { children: React.ReactNode }) {
  const location = useLocation();
  return <ErrorBoundary resetKey={location.pathname}>{children}</ErrorBoundary>;
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter useTransitions={false}>
        <AuthProvider>
        <ToastProvider>
        <CartProvider>
        <ConfirmProvider>
          <ScrollRestoration />
          <CityPriceSync />
          <VisitBeacon />
          {/* Holiday popup (public site + customer app); renders nothing until the browser runs. */}
          <HolidayGate />
          {LocalEnvBadge && (
            <Suspense fallback={null}>
              <LocalEnvBadge />
            </Suspense>
          )}
          <ToastContainer />
          <ConfirmDialog />
          <RoutedErrorBoundary>
          <Suspense fallback={<RouteFallback />}>
          <Routes>
            <Route path="/" element={<LandingPage />} />
            {/* Search-landing pages — keep in step with src/prerender/entry.tsx and src/seo/pages.json. */}
            {/* Retired — every wash service now lives on the home page's own Services section
                instead of its own page, so there is one search result for any wash-related query
                rather than several pages splitting it. vercel.json 301s both of these permanently;
                these are only the local-dev/defence-in-depth fallback. */}
            <Route path="/services" element={<Navigate to="/#services" replace />} />
            <Route path="/services/:slug" element={<Navigate to="/#services" replace />} />
            <Route path="/plans" element={<PlansPage />} />
            <Route path="/products" element={<ShopRoute><ProductsPage /></ShopRoute>} />
            <Route path="/products/:slug" element={<ShopRoute><ProductDetailPage /></ShopRoute>} />
            <Route path="/offers" element={<OffersPublicPage />} />
            <Route path="/checkout" element={<ShopRoute><CheckoutPage /></ShopRoute>} />
            <Route path="/plans/monthly" element={<MonthlyPlansPage />} />
            <Route path="/plans/society" element={<SocietyPlansPage />} />
            <Route path="/service-areas" element={<ServiceAreasPage />} />
            {/* Retired — it was duplicating the home page's own "doorstep car wash in Indore" targeting and splitting search relevance between the two. vercel.json 301s this permanently; this is only the local-dev/defence-in-depth fallback. */}
            <Route path="/doorstep-car-wash-indore" element={<Navigate to="/" replace />} />
            <Route path="/cancellation-policy" element={<CancellationPolicyPage />} />
            <Route path="/service-policy" element={<ServicePolicyPage />} />
            <Route path="/privacy-policy" element={<PrivacyPolicyPage />} />
            <Route path="/terms" element={<TermsPage />} />
            <Route path="/book" element={<BookPage />} />
            {/* Society resident form + hub — public, keyed by the society's link token. */}
            <Route path="/society/:token" element={<SocietyGate><SocietyFormPage /></SocietyGate>} />

            <Route element={<GuestOnlyRoute />}>
              <Route path="/login" element={<LoginPage />} />
              <Route path="/forgot-password" element={<ForgotPasswordPage />} />
            </Route>

            {/* Purchase confirmation — deliberately OUTSIDE the protected
                customer portal. A logged-in customer lands here right
                after a booking/subscription the same as before; a
                not-yet-logged-in guest (once guest checkout exists) needs
                to reach this page too, which ProtectedRoute would
                otherwise block with a redirect to /login before they ever
                see it. The page itself checks auth state to show the
                right actions either way. */}
            <Route path="/thank-you" element={<ThankYouPage />} />

            {/* Customer portal */}
            <Route element={<ProtectedRoute allowedRoles={["customer"]} />}>
              <Route path="/app" element={<CustomerLayout />}>
                <Route index element={<DashboardHomePage />} />
                <Route path="book" element={<NewBookingPage />} />
                <Route path="bookings" element={<MyBookingsPage />} />
                <Route path="bookings/:id" element={<BookingDetailPage />} />
                <Route path="subscriptions" element={<SubscriptionsPage />} />
                <Route path="plans/build" element={<BuildPlanPage />} />
                <Route path="society/:token" element={<SocietyGate><SocietyFormPage embedded /></SocietyGate>} />
                <Route path="addresses" element={<AddressesPage />} />
                <Route path="support" element={<SupportPage />} />
                <Route path="profile" element={<CustomerProfilePage />} />
                <Route path="garage" element={<GaragePage />} />
                <Route path="settings" element={<SettingsPage />} />
                <Route path="offers" element={<OffersPage />} />
                <Route path="wallet" element={<WalletPage />} />
                <Route path="shop/orders" element={<ShopOrdersPage />} />
                <Route path="shop/orders/:id" element={<ShopOrderDetailPage />} />
                <Route path="shop/wishlist" element={<ShopRoute><WishlistPage /></ShopRoute>} />
                <Route path="shop/addresses" element={<ShopAddressesPage />} />
                <Route path="notifications" element={<NotificationsPage />} />
              </Route>
            </Route>

            {/* Captain portal */}
            <Route element={<ProtectedRoute allowedRoles={["captain"]} />}>
              <Route path="/captain" element={<CaptainLayout />}>
                <Route index element={<CaptainTodayPage />} />
                <Route path="jobs" element={<CaptainJobsPage />} />
                <Route path="jobs/:id" element={<CaptainJobPage />} />
                <Route path="attendance" element={<CaptainAttendancePage />} />
                <Route path="societies" element={<SocietyGate><CaptainSocietiesPage /></SocietyGate>} />
                <Route path="earnings" element={<CaptainEarningsPage />} />
                <Route path="earnings/invoice/:id" element={<PayrollInvoicePage />} />
                <Route path="profile" element={<CaptainProfilePage />} />
                <Route path="notifications" element={<NotificationsPage />} />
              </Route>
            </Route>

            {/* Manager portal */}
            <Route element={<ProtectedRoute allowedRoles={["manager"]} />}>
              <Route path="/manager" element={<ManagerLayout />}>
                <Route index element={<ManagerDashboardPage />} />
                <Route path="kpi" element={<Navigate to="/manager" replace />} />
                <Route path="new-booking" element={<ManagerNewBookingPage />} />
                <Route path="log-job" element={<ManagerLogJobPage />} />
                <Route path="bookings" element={<BookingQueuePage />} />
                {/* Notification deep-links land here — send staff to their
                    real actionable view (the queue, highlighted), not the
                    customer's read-only detail page. */}
                <Route path="bookings/:id" element={<StaffBookingRedirect base="/manager/bookings" />} />
                <Route path="captains" element={<ManagerCaptainsPage />} />
                <Route path="salary" element={<ManagerSalaryPage />} />
                <Route path="salary/invoice/:id" element={<PayrollInvoicePage />} />
                <Route path="subscribers" element={<ManagerSubscribersPage />} />
                <Route path="sell-plan" element={<ManagerBuildPlanPage />} />
                <Route path="sell-fixed-plan" element={<ManagerSellPlanPage />} />
                <Route path="custom-plans" element={<ManagerCustomPlansPage />} />
                <Route path="inventory" element={<ManagerInventoryPage />} />
                <Route path="complaints" element={<ManagerComplaintsPage />} />
                <Route path="reviews" element={<ManagerReviewsPage />} />
                <Route path="societies" element={<SocietyGate><ManagerSocietiesPage /></SocietyGate>} />
                <Route path="societies/:id" element={<SocietyGate><ManagerSocietyDetailPage /></SocietyGate>} />
                <Route path="society-planner" element={<SocietyGate><ManagerSocietyPlannerPage /></SocietyGate>} />
                <Route path="society-schedule-settings" element={<SocietyGate><ManagerSocietyScheduleSettingsPage /></SocietyGate>} />
                <Route path="charges" element={<ManagerChargesPage />} />
                <Route path="profile" element={<ProfilePage />} />
                <Route path="notifications" element={<NotificationsPage />} />
              </Route>
            </Route>

            {/* Admin portal — a supervisor gets in too; the layouts filter by their sections. */}
            <Route element={<ProtectedRoute allowedRoles={["admin", "supervisor"]} />}>
              {/* The Shop workspace: separate layout and pages from the Bookings admin below. */}
              <Route path="/admin/shop" element={<AdminShopLayout />}>
                <Route index element={<AdminShopDashboardPage />} />
                <Route path="notifications" element={<NotificationsPage />} />
                <Route path="banners" element={<AdminShopHomeBannersPage />} />
                <Route path="orders" element={<AdminShopOrdersPage />} />
                <Route path="carts" element={<AdminShopCartsPage />} />
                <Route path="products" element={<AdminShopProductsPage />} />
                <Route path="stock" element={<AdminShopStockPage />} />
                <Route path="categories" element={<AdminShopCategoriesPage />} />
                <Route path="groups" element={<AdminShopGroupsPage />} />
                <Route path="combos" element={<AdminShopCombosPage />} />
                <Route path="offers" element={<AdminShopOffersPage />} />
                <Route path="coupons" element={<AdminShopCouponsPage />} />
                <Route path="reviews" element={<AdminShopReviewsPage />} />
                <Route path="settings" element={<AdminShopSettingsPage />} />
              </Route>
              <Route path="/admin" element={<AdminLayout />}>
                <Route index element={<AdminDashboardPage />} />
                <Route path="bookings" element={<AdminBookingsPage />} />
                <Route path="new-booking" element={<ManagerNewBookingPage />} />
                <Route path="log-job" element={<ManagerLogJobPage />} />
                <Route path="bookings/:id" element={<StaffBookingRedirect base="/admin/bookings" />} />
                <Route path="users" element={<AdminUsersPage />} />
                <Route path="captains" element={<AdminCaptainsPage />} />
                <Route path="service-centers" element={<AdminServiceCentersPage />} />
                <Route path="service-zones" element={<AdminServiceZonesPage />} />
                <Route path="service-centers/:centerId/capacity" element={<AdminSlotCapacityPage />} />
                <Route path="services" element={<AdminServicesPage />} />
                <Route path="vehicle-types" element={<AdminVehicleTypesPage />} />
                <Route path="combo-offers" element={<AdminComboOffersPage />} />
                <Route path="homepage" element={<AdminHomepageSettingsPage />} />
                <Route path="city-pages" element={<AdminCityPagesPage />} />
                <Route path="whatsapp" element={<AdminWhatsAppPage />} />
                <Route path="contact-messages" element={<AdminContactMessagesPage />} />
                <Route path="plan-enquiries" element={<AdminPlanEnquiriesPage />} />
                <Route path="coverage-requests" element={<AdminCoverageLeadsPage />} />
                <Route path="pricing" element={<AdminPricingPage />} />
                <Route path="build-plan" element={<ManagerBuildPlanPage />} />
                <Route path="subscription-plans" element={<AdminSubscriptionPlansPage />} />
                <Route path="purchased-plans" element={<AdminPurchasedPlansPage />} />
                <Route path="custom-plans" element={<AdminCustomPlansPage />} />
                <Route path="coupons" element={<AdminCouponsPage />} />
                <Route path="coupons/bundles" element={<AdminCouponBundlesPage />} />
                <Route path="coupons/bundles/new" element={<AdminCouponBundleImportPage />} />
                <Route path="coupons/bundles/:id" element={<AdminCouponBundleDetailPage />} />
                <Route path="coupons/bundles/:id/add" element={<AdminCouponBundleImportPage />} />
                <Route path="complaints" element={<AdminComplaintsPage />} />
                <Route path="reviews" element={<AdminReviewsPage />} />
                <Route path="website-content" element={<AdminContentPage />} />
                <Route path="audit-logs" element={<AdminAuditLogsPage />} />
                <Route path="societies" element={<SocietyGate><AdminSocietiesPage /></SocietyGate>} />
                <Route path="societies/:id" element={<SocietyGate><AdminSocietyDetailPage /></SocietyGate>} />
                <Route path="society-plans" element={<SocietyGate><AdminSocietyPlansPage /></SocietyGate>} />
                <Route path="society-planner" element={<SocietyGate><AdminSocietyPlannerPage /></SocietyGate>} />
                <Route path="society-schedule-settings" element={<SocietyGate><AdminSocietyScheduleSettingsPage /></SocietyGate>} />
                <Route path="society-requests" element={<AdminSocietyRequestsPage />} />
                <Route path="charges" element={<AdminChargesPage />} />
                <Route path="holidays" element={<AdminHolidaysPage />} />
                <Route path="finance" element={<AdminFinancePage />} />
                <Route path="tax-report" element={<AdminTaxReportPage />} />
                <Route path="captain-salary" element={<AdminSalaryPage />} />
                <Route path="captain-salary/invoice/:id" element={<PayrollInvoicePage />} />
                <Route path="franchise" element={<AdminFranchisePage />} />
                <Route path="profile" element={<ProfilePage />} />
                <Route path="notifications" element={<NotificationsPage />} />
              </Route>
            </Route>

            {/* "/car-wash-in-<served city>" — the SEO city pages (not linked from the navigation); any other one-segment URL falls through to the not-found page inside CityRoute. */}
            <Route path="/:page" element={<CityRoute />} />
            <Route path="*" element={<NotFoundPage />} />
          </Routes>
          </Suspense>
          </RoutedErrorBoundary>
        </ConfirmProvider>
        </CartProvider>
        </ToastProvider>
        </AuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
