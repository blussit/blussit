import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { ArrowRight, Building2, CalendarCheck, Check, CarFront, Users } from "lucide-react";
import type { ReactNode } from "react";
import { subscriptionApi } from "../../../api/engagement";
import { vehicleTypeApi, planServicesQuery } from "../../../api/catalog";
import { societyLeadApi } from "../../../api/society";
import { useAuth } from "../../../context/AuthContext";
import { CustomPlanEnquiryModal } from "../../shared/CustomPlanEnquiryModal";
import { baseGroups, bikeTypeIds } from "../../../lib/serviceMix";
import { passPriceFor } from "../../../lib/passPricing";
import type { Service, SubscriptionPlan } from "../../../types";
import { SocietyRequestModal } from "./SocietyRequestCard";
import { INR, parseIncludes, titleCase } from "./shared";

/**
 * The three plan pages (/plans, /plans/monthly, /plans/society) are built from
 * the same few blocks so they look like one family: a car-type picker with one
 * card per plan, three plain steps, and a small "need something else" strip.
 * Every price here is the shop-window figure from lib/passPricing (the server
 * quotes the real one at checkout), never typed in.
 */
const NAVY = "#0E1A33";
const BLUE = "#0A66F0";
const MUTED = "#5F6878";
const FALLBACK_SOCIETY_FROM = 1649;

const CARD = "rounded-[20px] border border-[#E4E9F1] bg-white shadow-[0_6px_22px_rgba(15,30,60,0.05)]";
const GOLD_BTN = "btn-gold inline-flex h-12 w-full items-center justify-center gap-2 rounded-full px-6 text-[15px] font-bold";
const OUTLINE_BTN =
  "inline-flex h-12 w-full items-center justify-center gap-2 rounded-full border border-[#D6DEEA] bg-white px-6 text-[15px] font-semibold transition hover:border-[#0E1A33] sm:w-auto";

/** What one plan costs for one car type: the cheapest of the washes it offers for that type. */
interface PlanOption {
  plan: SubscriptionPlan;
  washes: Service[];
  price: number;
  /** True when the plan offers several washes at different prices. */
  varies: boolean;
}

function useMonthlyPlans() {
  const plansQ = useQuery({ queryKey: ["public-plans"], queryFn: () => subscriptionApi.plans(true) });
  const servicesQ = useQuery(planServicesQuery());
  const typesQ = useQuery({ queryKey: ["vehicle-types"], queryFn: () => vehicleTypeApi.list() });

  return useMemo(() => {
    const services = servicesQ.data?.data ?? [];
    const bikes = bikeTypeIds(typesQ.data);
    const plans = (plansQ.data ?? []).filter((p) => p.is_active !== false && (p.billing_cycle || "monthly") === "monthly");
    const types = (typesQ.data ?? [])
      .filter((t) => t.is_active !== false && !bikes.has(t.id))
      .sort((a, b) => (a.display_order ?? 0) - (b.display_order ?? 0));

    const optionFor = (plan: SubscriptionPlan, typeId: string): PlanOption | null => {
      if (plan.vehicle_types?.length && !plan.vehicle_types.includes(typeId)) return null;
      const ids = plan.included_service_ids ?? [];
      const menu = ids.length ? services.filter((s) => ids.includes(s.id)) : services;
      const washes = baseGroups(menu, typeId).map((g) => g.primary);
      if (!washes.length) return null;
      const prices = washes.map((s) => passPriceFor(plan, s, typeId));
      const price = Math.min(...prices);
      return { plan, washes, price, varies: new Set(prices).size > 1 };
    };

    // Only car types somebody can actually buy a pass for.
    const sellable = types.filter((t) => plans.some((p) => optionFor(p, t.id)));
    return {
      loading: plansQ.isLoading || servicesQ.isLoading || typesQ.isLoading,
      plans,
      types: sellable,
      optionFor,
    };
  }, [plansQ.data, plansQ.isLoading, servicesQ.data, servicesQ.isLoading, typesQ.data, typesQ.isLoading]);
}

/** The cheapest monthly pass for any car, for the "From ₹X" on the /plans overview. */
export function useMonthlyFromPrice(): number | null {
  const { plans, types, optionFor } = useMonthlyPlans();
  const prices = plans.flatMap((p) => types.map((t) => optionFor(p, t.id)?.price).filter((x): x is number => x != null));
  return prices.length ? Math.min(...prices) : null;
}

/** The society plan's starting price per car, from the server. */
function useSocietyFromPrice(): number {
  const info = useQuery({ queryKey: ["society-pitch"], queryFn: societyLeadApi.info, staleTime: 10 * 60 * 1000, retry: false });
  return info.data?.from_price ?? FALLBACK_SOCIETY_FROM;
}

/** The old fixed monthly plans — only when the admin has reopened them (the public list is empty otherwise). */
export function FixedPlansIfOpen() {
  const { data } = useQuery({ queryKey: ["public-plans"], queryFn: () => subscriptionApi.plans(true) });
  if (!data?.some((p) => p.is_active !== false)) return null;
  return <MonthlyPlanPicker id="fixed-plans" />;
}

/** Car-type chips, then one card per monthly plan priced for that car. */
export function MonthlyPlanPicker({ id = "monthly-plans" }: { id?: string }) {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { loading, plans, types, optionFor } = useMonthlyPlans();
  const [picked, setPicked] = useState<string | null>(null);
  const typeId = picked && types.some((t) => t.id === picked) ? picked : types[0]?.id;

  const subscribe = (planId: string) => {
    const target = `/app/subscriptions?plan=${encodeURIComponent(planId)}${typeId ? `&type=${encodeURIComponent(typeId)}` : ""}`;
    if (user?.role === "customer") navigate(target);
    else {
      const [pathname, search] = target.split("?");
      navigate("/login", { state: { from: { pathname, search: `?${search}` } } });
    }
  };

  if (loading) {
    return (
      <div id={id} className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-hidden="true">
        {[0, 1, 2].map((i) => (
          <div key={i} className={`${CARD} h-[320px] animate-pulse`} />
        ))}
      </div>
    );
  }

  if (!plans.length || !types.length || !typeId) {
    return (
      <div id={id} className={`${CARD} p-6 text-center`}>
        <p className="font-display text-[18px] font-extrabold">Monthly Plans Are Not On Sale Right Now</p>
        <p className="mt-1 text-[14.5px]" style={{ color: MUTED }}>
          Ask for a custom plan and we will call you back.
        </p>
      </div>
    );
  }

  const options = plans.map((p) => optionFor(p, typeId)).filter((o): o is PlanOption => !!o);

  return (
    <div id={id}>
      <p className="text-[13px] font-extrabold uppercase tracking-[0.08em]" style={{ color: MUTED }}>
        Your Car
      </p>
      <div role="group" aria-label="Car type" className="mt-2.5 flex flex-wrap gap-2">
        {types.map((t) => {
          const on = t.id === typeId;
          return (
            <button
              key={t.id}
              type="button"
              aria-pressed={on}
              onClick={() => setPicked(t.id)}
              className={`inline-flex h-11 items-center gap-2 rounded-full border px-4 text-[14.5px] font-semibold transition-colors ${
                on ? "border-[#0A66F0] bg-[#EEF4FF] text-[#0E1A33]" : "border-[#D6DEEA] bg-white text-[#3A4660] hover:border-[#0E1A33]"
              }`}
            >
              <CarFront className="h-4 w-4" aria-hidden="true" style={{ color: on ? BLUE : MUTED }} />
              {titleCase(t.name)}
              {on && <Check className="h-4 w-4" style={{ color: BLUE }} aria-hidden="true" />}
            </button>
          );
        })}
      </div>

      <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-3 lg:gap-5">
        {options.map((o) => (
          <PlanCard key={o.plan.id} option={o} onSubscribe={() => subscribe(o.plan.id)} />
        ))}
      </div>
      <p className="mt-4 text-[13.5px]" style={{ color: MUTED }}>
        Paid online when you subscribe. Add-ons are extra. Unused washes do not carry over.
      </p>
    </div>
  );
}

function PlanCard({ option, onSubscribe }: { option: PlanOption; onSubscribe: () => void }) {
  const { plan, washes, price, varies } = option;
  const visits = plan.total_service_count || 1;
  const single = washes.length === 1 ? washes[0] : null;
  const items = single ? parseIncludes(single.description).items.slice(0, 4) : [];
  const summary = single ? parseIncludes(single.description).summary : null;
  return (
    <div className={`${CARD} relative flex flex-col p-5 sm:p-6`} data-testid="monthly-plan-card">
      {plan.is_popular && (
        <span className="absolute right-4 top-4 rounded-full bg-[#FFF3C4] px-2.5 py-1 text-[11px] font-bold" style={{ color: NAVY }}>
          Most Popular
        </span>
      )}
      <h3 className="pr-24 font-display text-[20px] font-extrabold leading-tight">{titleCase(plan.name)}</h3>
      <p className="mt-3 flex items-baseline gap-1.5">
        {varies && (
          <span className="text-[13px]" style={{ color: MUTED }}>
            From
          </span>
        )}
        <span className="font-display text-[34px] font-extrabold leading-none" style={{ color: BLUE }}>
          {INR(price)}
        </span>
        <span className="text-[13px]" style={{ color: MUTED }}>
          / Month
        </span>
      </p>
      <p className="mt-1.5 text-[14px] font-semibold">
        {visits} {visits === 1 ? "Wash" : "Washes"} A Month
        <span className="font-normal" style={{ color: MUTED }}>
          {" "}
          · {INR(price / visits)} Each
        </span>
      </p>

      <div className="mt-4 flex-1 border-t border-[#EDF1F7] pt-4">
        {single ? (
          <>
            <p className="text-[13px] font-bold" style={{ color: MUTED }}>
              Every Wash: {titleCase(single.name)}
            </p>
            {items.length > 0 ? (
              <ul className="mt-2 space-y-1.5">
                {items.map((it) => (
                  <li key={it} className="flex items-start gap-2 text-[14px] leading-snug">
                    <Check className="mt-0.5 h-4 w-4 shrink-0" style={{ color: BLUE }} strokeWidth={2.6} aria-hidden="true" />
                    {it}
                  </li>
                ))}
              </ul>
            ) : (
              summary && (
                <p className="mt-2 text-[14px] leading-snug" style={{ color: MUTED }}>
                  {summary}
                </p>
              )
            )}
          </>
        ) : (
          <>
            <p className="text-[13px] font-bold" style={{ color: MUTED }}>
              Pick One Wash For Every Visit
            </p>
            <ul className="mt-2 space-y-1.5">
              {washes.map((s) => (
                <li key={s.id} className="flex items-start gap-2 text-[14px] leading-snug">
                  <Check className="mt-0.5 h-4 w-4 shrink-0" style={{ color: BLUE }} strokeWidth={2.6} aria-hidden="true" />
                  {titleCase(s.name)}
                </li>
              ))}
            </ul>
          </>
        )}
      </div>

      <button type="button" onClick={onSubscribe} className={`${GOLD_BTN} mt-5`} style={{ color: NAVY }}>
        Subscribe
        <ArrowRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
      </button>
    </div>
  );
}

/** Three short steps; each page passes its own. */
export function PlanSteps({ steps }: { steps: { title: string; text: string }[] }) {
  return (
    <ol className="grid gap-3 sm:grid-cols-3 sm:gap-4">
      {steps.map((s, i) => (
        <li key={s.title} className={`${CARD} flex gap-3.5 p-4 sm:flex-col sm:p-5`}>
          <span
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[#EEF4FF] font-display text-[16px] font-extrabold"
            style={{ color: BLUE }}
            aria-hidden="true"
          >
            {i + 1}
          </span>
          <div>
            <p className="font-display text-[16.5px] font-extrabold leading-tight">{s.title}</p>
            <p className="mt-1 text-[14px] leading-snug" style={{ color: MUTED }}>
              {s.text}
            </p>
          </div>
        </li>
      ))}
    </ol>
  );
}

export const MONTHLY_STEPS = [
  { title: "Pick Your Washes", text: "Choose your car and how many of each wash you need." },
  { title: "See Your Price", text: "The more washes you add, the bigger your discount." },
  { title: "Pay And Book", text: "Pay online, then book each wash for any day you like." },
];

export const SOCIETY_STEPS = [
  { title: "Tell Us About Your Society", text: "Share the name, area and how many cars." },
  { title: "We Call You", text: "We visit, agree a price and set a start date." },
  { title: "Daily Washes Begin", text: "Your captain washes cars every morning." },
];

/** "More cars or a fixed schedule?" — a small strip that opens the enquiry form. */
export function CustomPlanStrip({ other }: { other?: { to: string; label: string; text: string } }) {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <div className={`${CARD} flex flex-col p-5 sm:p-6`}>
        <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#EEF4FF]" aria-hidden="true">
          <Users className="h-5 w-5" style={{ color: BLUE }} />
        </span>
        <h3 className="mt-3 font-display text-[18px] font-extrabold">Custom Plan</h3>
        <p className="mt-1 flex-1 text-[14.5px] leading-snug" style={{ color: MUTED }}>
          More cars or a fixed schedule? Tell us what you need and we will call you back.
        </p>
        <button type="button" onClick={() => setOpen(true)} className={`${OUTLINE_BTN} mt-4`}>
          Request Custom Plan
        </button>
      </div>
      {other && (
        <div className={`${CARD} flex flex-col p-5 sm:p-6`}>
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#EEF4FF]" aria-hidden="true">
            <Building2 className="h-5 w-5" style={{ color: BLUE }} />
          </span>
          <h3 className="mt-3 font-display text-[18px] font-extrabold">{other.label}</h3>
          <p className="mt-1 flex-1 text-[14.5px] leading-snug" style={{ color: MUTED }}>
            {other.text}
          </p>
          <Link to={other.to} className={`${OUTLINE_BTN} mt-4`}>
            See {other.label}
          </Link>
        </div>
      )}
      <CustomPlanEnquiryModal open={open} onClose={() => setOpen(false)} defaultName={user?.full_name} defaultPhone={user?.phone} />
    </div>
  );
}

/** Society Plans: one card with the from-price, three lines and the request form. */
export function SocietyPlanCard() {
  const [open, setOpen] = useState(false);
  const from = useSocietyFromPrice();
  return (
    <div id="society" className={`${CARD} max-w-xl scroll-mt-24 p-5 sm:p-7`} data-testid="society-plan-card">
      <span className="inline-flex items-center gap-1.5 rounded-full bg-[#EEF4FF] px-3 py-1 text-[12px] font-bold uppercase tracking-[0.06em]" style={{ color: BLUE }}>
        <Building2 className="h-3.5 w-3.5" aria-hidden="true" /> For Housing Societies
      </span>
      <p className="mt-4 flex items-baseline gap-1.5">
        <span className="text-[13px]" style={{ color: MUTED }}>
          From
        </span>
        <span className="font-display text-[34px] font-extrabold leading-none" style={{ color: BLUE }}>
          {INR(from)}
        </span>
        <span className="text-[13px]" style={{ color: MUTED }}>
          / Car / Month
        </span>
      </p>
      <ul className="mt-4 space-y-2 border-t border-[#EDF1F7] pt-4">
        {["A dedicated captain washes cars every morning", "Star Wash or Deep Cleaning included each month", "One plan per car, paid monthly"].map((t) => (
          <li key={t} className="flex items-start gap-2 text-[14.5px] leading-snug">
            <Check className="mt-0.5 h-4 w-4 shrink-0" style={{ color: BLUE }} strokeWidth={2.6} aria-hidden="true" />
            {t}
          </li>
        ))}
      </ul>
      <button type="button" onClick={() => setOpen(true)} className={`${GOLD_BTN} mt-6`} style={{ color: NAVY }}>
        Request For Your Society
        <ArrowRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
      </button>
      <SocietyRequestModal open={open} onClose={() => setOpen(false)} />
    </div>
  );
}

/** The /plans overview: three plain options, each with its own button. */
export function PlanOptions() {
  const societyFrom = useSocietyFromPrice();
  const [enquiry, setEnquiry] = useState(false);
  const { user } = useAuth();
  const cards: { title: string; price: ReactNode; text: string; Icon: typeof CarFront; action: ReactNode }[] = [
    {
      title: "Build Your Plan",
      price: null,
      text: "Pick your washes and how many. The more you add, the more you save.",
      Icon: CarFront,
      action: (
        <Link to="/plans/monthly" className={GOLD_BTN} style={{ color: NAVY }}>
          Build Your Plan <ArrowRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
        </Link>
      ),
    },
    {
      title: "Society Plan",
      price: <Price prefix="From" amount={INR(societyFrom)} unit="/ Car / Month" />,
      text: "A captain washes your society's cars every morning.",
      Icon: Building2,
      action: (
        <Link to="/plans/society" className={OUTLINE_BTN.replace("sm:w-auto", "")}>
          See Society Plans
        </Link>
      ),
    },
    {
      title: "Custom Plan",
      price: null,
      text: "More cars or a fixed schedule. We build it around you.",
      Icon: CalendarCheck,
      action: (
        <button type="button" onClick={() => setEnquiry(true)} className={OUTLINE_BTN.replace("sm:w-auto", "")}>
          Request Custom Plan
        </button>
      ),
    },
  ];
  return (
    <>
      <div className="grid gap-4 lg:grid-cols-3 lg:gap-5">
        {cards.map(({ title, price, text, Icon, action }) => (
          <div key={title} className={`${CARD} flex flex-col p-5 sm:p-6`}>
            <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#EEF4FF]" aria-hidden="true">
              <Icon className="h-5 w-5" style={{ color: BLUE }} />
            </span>
            <h3 className="mt-3 font-display text-[20px] font-extrabold leading-tight">{title}</h3>
            {price && <div className="mt-2">{price}</div>}
            <p className="mt-2 flex-1 text-[14.5px] leading-snug" style={{ color: MUTED }}>
              {text}
            </p>
            <div className="mt-5">{action}</div>
          </div>
        ))}
      </div>
      <CustomPlanEnquiryModal open={enquiry} onClose={() => setEnquiry(false)} defaultName={user?.full_name} defaultPhone={user?.phone} />
    </>
  );
}

function Price({ prefix, amount, unit }: { prefix: string; amount: string; unit: string }) {
  return (
    <p className="flex items-baseline gap-1.5">
      <span className="text-[13px]" style={{ color: MUTED }}>
        {prefix}
      </span>
      <span className="font-display text-[28px] font-extrabold leading-none" style={{ color: BLUE }}>
        {amount}
      </span>
      <span className="text-[13px]" style={{ color: MUTED }}>
        {unit}
      </span>
    </p>
  );
}
