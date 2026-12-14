import { Link } from "react-router-dom";
import { ArrowRight } from "lucide-react";
import { useMonthlyFromPrice, useSocietyFromPrice } from "./PlansShowcase";
import { INR } from "./shared";

type Plan = { to: string; title: string; who: string; text: string; image: string; alt: string; from: number | null; unit: string; action: string; testId: string };

/** The landing's plans: two photo cards that say who each plan is for, what it gives and what it starts at. */
export function PlansBanners({ id = "plans" }: { id?: string }) {
  const monthlyFrom = useMonthlyFromPrice();
  const societyFrom = useSocietyFromPrice();
  const plans: Plan[] = [
    {
      to: "/plans/monthly",
      title: "Monthly Plans",
      who: "For your own car",
      text: "A set number of washes every month, done at your doorstep at one fixed price.",
      image: "/img/home-plan-monthly-800.webp",
      alt: "A Blussit captain jet washing a car outside a home",
      from: monthlyFrom,
      unit: "/ Month",
      action: "See Monthly Plans",
      testId: "plan-banner-monthly",
    },
    {
      to: "/plans/society",
      title: "Society Plans",
      who: "For housing societies",
      text: "A dedicated captain washes residents' cars in your parking every morning.",
      image: "/img/home-plan-society-960.webp",
      alt: "A Blussit captain washing cars in an apartment parking area",
      from: societyFrom,
      unit: "/ Car / Month",
      action: "See Society Plans",
      testId: "plan-banner-society",
    },
  ];

  return (
    <section id={id} className="bg-white py-12 md:py-[72px]">
      <div className="container-page">
        <h2 className="font-display text-[24px] font-extrabold leading-tight tracking-[-0.01em] text-[#0E1A33] md:text-[32px]">Wash Plans</h2>
        <p className="mt-1.5 text-[14px] leading-snug text-[#5F6878] md:text-[16px]">Wash regularly without booking every time.</p>
        <div className="mt-5 grid gap-5 md:mt-7 md:grid-cols-2 md:gap-6">
          {plans.map((p) => (
            <Link
              key={p.to}
              to={p.to}
              data-testid={p.testId}
              className="group flex flex-col overflow-hidden rounded-[24px] border border-[#E4E9F1] bg-white text-[#0E1A33] shadow-[0_6px_22px_rgba(15,30,60,0.06)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0]"
            >
              <span className="block aspect-[16/9] overflow-hidden bg-[#F1F4F9]">
                <img src={p.image} alt={p.alt} loading="lazy" decoding="async" className="h-full w-full object-cover transition-transform duration-500 group-hover:scale-[1.03]" />
              </span>
              <span className="flex flex-1 flex-col p-5 md:p-6">
                <span className="font-display text-[21px] font-extrabold leading-tight md:text-[24px]">{p.title}</span>
                <span className="mt-1 text-[13.5px] font-semibold text-[#0A66F0] md:text-[14.5px]">{p.who}</span>
                <span className="mt-2 flex-1 text-[14.5px] leading-relaxed text-[#5F6878] md:text-[15.5px]">{p.text}</span>
                <span className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-[#EDF1F7] pt-4">
                  <span className="min-h-[2.5rem] leading-tight">
                    {p.from != null && (
                      <>
                        <span className="block text-[12.5px] text-[#5F6878]">From</span>
                        <b className="font-display text-[22px]">{INR(p.from)}</b> <span className="text-[13px] text-[#5F6878]">{p.unit}</span>
                      </>
                    )}
                  </span>
                  <span className="inline-flex h-11 items-center gap-2 rounded-full border border-[#0E1A33] px-5 text-[14px] font-bold transition-colors group-hover:bg-[#0E1A33] group-hover:text-white w-full justify-center lg:w-auto">
                    {p.action}
                    <ArrowRight className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
                  </span>
                </span>
              </span>
            </Link>
          ))}
        </div>
      </div>
    </section>
  );
}
