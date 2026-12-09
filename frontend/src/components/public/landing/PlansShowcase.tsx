import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { ArrowRight, Droplet, Car, CalendarCheck, Users, CalendarClock, FileText } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { subscriptionApi } from "../../../api/engagement";
import { catalogApi, vehicleTypeApi } from "../../../api/catalog";
import { useAuth } from "../../../context/AuthContext";
import { CustomPlanEnquiryModal } from "../../shared/CustomPlanEnquiryModal";
import { bikeTypeIds } from "../../../lib/serviceMix";
import { cheapestMonthlyPassPrice } from "../../../lib/passPricing";
import { SocietyRequestCard } from "./SocietyRequestCard";
import { ProductArt } from "../ProductArt";
import { TOP_PRODUCTS } from "../../../data/products";

const MONTHLY_IMG = "/img/plans-card1-800.webp";
const CUSTOM_IMG = "/img/plans-card2-800.webp";

/**
 * Three cards, always: the monthly pass, housing societies, and a custom plan.
 * A pass is bought for ONE car and covers ONE wash, so the price is only a "from".
 */
export function PlansShowcase({ id = "plans" }: { id?: string; showEmpty?: boolean }) {
  const navigate = useNavigate();
  const { user } = useAuth();
  const [enquiryOpen, setEnquiryOpen] = useState(false);

  const { data: plans, isLoading } = useQuery({ queryKey: ["public-plans"], queryFn: () => subscriptionApi.plans(true) });
  const { data: servicesData } = useQuery({
    queryKey: ["public-services"],
    queryFn: () => catalogApi.services({ page_size: 100 }),
  });
  const { data: vehicleTypes } = useQuery({ queryKey: ["vehicle-types"], queryFn: () => vehicleTypeApi.list() });

  const services = servicesData?.data ?? [];
  const active = (plans ?? []).filter((p) => p.is_active !== false);

  // No monthly pass on sale: the cards will still render (showing fallback pricing if needed),
  // so the user can always see the Monthly Pass and Custom Plan options alongside the Society block.

  const choose = () =>
    user?.role === "customer" ? navigate("/app/subscriptions") : navigate("/login", { state: { from: { pathname: "/app/subscriptions" } } });

  // Bike-only vehicle types are excluded so the headline always reflects a car wash.
  const bikeIds = bikeTypeIds(vehicleTypes);

  // Per MONTH: a quarterly/yearly plan's count (12, 48) isn't a monthly figure.
  const maxWashesAMonth = Math.max(0, ...active.filter((p) => (p.billing_cycle || "monthly") === "monthly").map((p) => p.total_service_count || 0));
  // The real, buyable minimum from the live plans (pre-rendered into the
  // HTML at build time) — never a typed-in figure. No plan on sale: no price.
  const fromPrice = cheapestMonthlyPassPrice(active, services, vehicleTypes, bikeIds);
  const washesLine = maxWashesAMonth > 0 ? `Up to ${maxWashesAMonth} washes a month` : "Washes every month";

  return (
    <section id={id || "plans"} className="bg-white pt-4 pb-4 md:pt-6 md:pb-6 lg:pt-8 lg:pb-8">
      <div className="mx-auto w-full max-w-[1440px] px-4 md:px-6">
        {/* Header */}
        <h2 className="font-display text-[26px] font-extrabold leading-[1.15] text-[#071A3D] sm:text-[30px] lg:text-[34px]">Plans &amp; Products</h2>

        {/* Cards */}
        {/* Three equal columns, equal heights — every button lines up on one row. */}
        <div className="hide-scrollbar -mx-4 mt-5 flex snap-x snap-mandatory items-stretch gap-4 overflow-x-auto px-4 pb-3 sm:mx-0 sm:grid sm:grid-cols-[repeat(auto-fit,minmax(290px,1fr))] sm:gap-5 sm:overflow-visible sm:px-0 sm:pb-0 lg:mt-7 lg:gap-6 [&>*]:w-[84%] [&>*]:shrink-0 [&>*]:snap-start sm:[&>*]:w-auto sm:[&>*]:shrink">
          {isLoading ? (
            <div className="h-[380px] animate-pulse rounded-[22px] lg:h-full border border-[#E4E9F0] bg-white" aria-hidden="true" />
          ) : (
            <div className="group relative flex flex-col overflow-hidden rounded-[22px] border border-[#E4E9F0] bg-white text-[#071A3D] shadow-[0_6px_22px_rgba(15,30,60,0.05)] sm:flex-row lg:h-full lg:flex-col">
              <div className="relative z-10 flex flex-1 flex-col p-5 sm:w-[56%] sm:flex-none sm:p-6 lg:w-full lg:flex-1 lg:p-7">
                <h3 className="font-display text-[22px] font-extrabold leading-tight sm:text-[26px]">Monthly Pass</h3>

                {fromPrice != null && (
                  <div className="mt-1.5 flex items-baseline gap-1.5">
                    <span className="text-[13px] text-[#64748B]">From</span>
                    <span className="font-display text-[36px] font-extrabold leading-none text-[#1677FF] sm:text-[40px]">₹{fromPrice}</span>
                    <span className="text-[13px] text-[#64748B]">/ Month</span>
                  </div>
                )}

                <ul className="my-3 space-y-1.5">
                  <PlanLine Icon={Droplet} title="Choose Your Service" />
                  <PlanLine Icon={Car} title="One Car Per Pass" sub={washesLine} />
                  <PlanLine Icon={CalendarCheck} title="At Your Doorstep" />
                </ul>

                <button
                  type="button"
                  onClick={choose}
                  className="mt-auto inline-flex w-full items-center justify-center gap-2 rounded-full border border-[#1677FF]/50 bg-white py-3 text-[14.5px] font-bold text-[#1677FF] transition-all duration-200 hover:-translate-y-0.5 hover:bg-[#F4F8FF]"
                >
                  Subscribe Now
                  <ArrowRight className="h-4 w-4" strokeWidth={2.5} />
                </button>
              </div>

              <div
                className="relative order-first h-[160px] w-full shrink-0 overflow-hidden [mask-image:linear-gradient(to_bottom,black_55%,transparent)] sm:absolute sm:inset-y-0 sm:right-0 sm:order-none sm:h-auto sm:w-[52%] sm:[mask-image:linear-gradient(to_right,transparent,black_48%)] lg:relative lg:h-[180px] lg:w-full lg:order-first lg:[mask-image:linear-gradient(to_bottom,black_55%,transparent)]"
              >
                {/* An <img>, not a CSS background: it's below the fold, and a
                    background downloads at once — stealing bandwidth from the
                    hero photo on a phone. Lazy, it waits until scrolled near. */}
                <img
                  src={MONTHLY_IMG}
                  alt="Monthly car wash plan card"
                  loading="lazy"
                  decoding="async"
                  className="absolute inset-0 h-full w-full object-cover object-center transition-transform duration-700 group-hover:scale-105"
                />
              </div>
            </div>
          )}

          <SocietyRequestCard />

          {/* Custom plan */}
          <div id="custom-plan" className="group relative flex scroll-mt-24 flex-col overflow-hidden rounded-[22px] border border-[#E4E9F0] bg-white text-[#071A3D] shadow-[0_6px_22px_rgba(15,30,60,0.05)] sm:flex-row lg:h-full lg:flex-col">
            <div className="relative z-10 flex flex-1 flex-col p-5 sm:w-[56%] sm:flex-none sm:p-6 lg:w-full lg:flex-1 lg:p-7">
              <h3 className="font-display text-[22px] font-extrabold leading-tight sm:text-[24px]">Custom Plan</h3>
              <p className="mt-1 text-[13px] leading-snug text-[#64748B]">
                More cars or a fixed schedule? We'll build a plan for you.
              </p>

              <ul className="mb-5 mt-5 space-y-3">
                <PlanLine Icon={Users} title="Any Number Of Vehicles" />
                <PlanLine Icon={CalendarClock} title="Your Own Schedule" />
                <PlanLine Icon={FileText} title="We Call You Back" />
              </ul>

              <button
                type="button"
                onClick={() => setEnquiryOpen(true)}
                className="mt-auto inline-flex w-full items-center justify-center gap-2 rounded-full border border-[#1677FF]/50 bg-white py-3 text-[14.5px] font-bold text-[#1677FF] transition-all duration-200 hover:-translate-y-0.5 hover:bg-[#F4F8FF]"
              >
                Request Custom Plan
                <ArrowRight className="h-4 w-4" strokeWidth={2.5} />
              </button>
            </div>

            <div
                className="relative order-first h-[160px] w-full shrink-0 overflow-hidden [mask-image:linear-gradient(to_bottom,black_55%,transparent)] sm:absolute sm:inset-y-0 sm:right-0 sm:order-none sm:h-auto sm:w-[52%] sm:[mask-image:linear-gradient(to_right,transparent,black_48%)] lg:relative lg:h-[180px] lg:w-full lg:order-first lg:[mask-image:linear-gradient(to_bottom,black_55%,transparent)]"
              >
                {/* An <img>, not a CSS background: it's below the fold, and a
                    background downloads at once — stealing bandwidth from the
                    hero photo on a phone. Lazy, it waits until scrolled near. */}
                <img
                  src={CUSTOM_IMG}
                  alt="Custom multi-car plan card"
                  loading="lazy"
                  decoding="async"
                  className="absolute inset-0 h-full w-full object-cover object-center transition-transform duration-700 group-hover:scale-105"
                />
              </div>
          </div>

          <ProductsTile />
        </div>
      </div>

      <CustomPlanEnquiryModal
        open={enquiryOpen}
        onClose={() => setEnquiryOpen(false)}
        defaultName={user?.full_name}
        defaultPhone={user?.phone}
      />
    </section>
  );
}

function PlanLine({ Icon, title, sub }: { Icon: LucideIcon; title: string; sub?: string }) {
  return (
    <li className="flex items-center gap-3">
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#EEF4FF]">
        <Icon className="h-[18px] w-[18px] text-[#1677FF]" strokeWidth={1.8} />
      </span>
      <span className="min-w-0 leading-tight">
        <span className="block text-[13.5px] font-bold text-[#071A3D]">{title}</span>
        {sub && <span className="mt-0.5 block text-[12px] text-[#64748B]">{sub}</span>}
      </span>
    </li>
  );
}
/** The fourth tile: three top products on ivory, and a link to the Products page. */
function ProductsTile() {
  return (
    <Link
      to="/products"
      className="group relative flex flex-col overflow-hidden rounded-[22px] border border-[#EADFC0] bg-white text-[#071A3D] shadow-[0_6px_22px_rgba(15,30,60,0.05)] transition-shadow hover:shadow-[0_14px_34px_rgba(15,30,60,0.10)] sm:flex-row lg:h-full lg:flex-col"
      aria-label="Car care products - see all products"
    >
      <div className="relative z-10 flex flex-1 flex-col p-5 sm:w-[56%] sm:flex-none sm:p-6 lg:w-full lg:flex-1 lg:p-7">
        <h3 className="font-display text-[22px] font-extrabold leading-tight sm:text-[24px]">Car Care Products</h3>
        <ul className="my-3 divide-y divide-[#F1E8CF]">
          {TOP_PRODUCTS.map((p) => (
            <li key={p.id} className="flex items-baseline justify-between gap-3 py-2 text-[13.5px]">
              <span className="min-w-0 truncate font-semibold text-[#071A3D]">{p.name}</span>
              <span className="shrink-0 text-[#64748B]">₹{p.price}</span>
            </li>
          ))}
        </ul>
        <span className="mt-auto inline-flex w-full items-center justify-center gap-2 rounded-full border border-[#B8902B] bg-white py-3 text-[14.5px] font-bold text-[#071A3D] transition-all duration-200 group-hover:-translate-y-0.5 group-hover:bg-[#FAF6EC]">
          Shop Products
          <ArrowRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
        </span>
      </div>
      <div className="relative order-first flex h-[160px] w-full shrink-0 items-end justify-center gap-1 overflow-hidden bg-[#FAF6EC] px-4 pb-3 sm:absolute sm:inset-y-0 sm:right-0 sm:order-none sm:h-auto sm:w-[44%] lg:relative lg:h-[180px] lg:w-full lg:order-first">
        {TOP_PRODUCTS.map((p, i) => (
          <ProductArt
            key={p.id}
            product={p}
            className={`w-auto transition-transform duration-500 group-hover:-translate-y-1 ${i === 1 ? "z-10 h-[132px]" : "h-[104px] opacity-95"}`}
          />
        ))}
      </div>
    </Link>
  );
}
