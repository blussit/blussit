import { Link } from "react-router-dom";
import { ArrowRight } from "lucide-react";

const PLANS = [
  { to: "/plans/monthly", title: "Monthly Plans", image: "/img/home-plan-monthly-800.webp", focus: "object-[center_20%]", testId: "plan-banner-monthly" },
  { to: "/plans/society", title: "Society Plans", image: "/img/home-plan-society-960.webp", focus: "object-[center_30%]", testId: "plan-banner-society" },
];

/** The landing's plans: one photo tile each, opening its own page. The explaining is done there. */
export function PlansBanners({ id = "plans" }: { id?: string }) {
  return (
    <section id={id} className="bg-white py-8 md:py-12">
      <div className="container-page">
        <h2 className="sr-only">Plans</h2>
        <div className="grid gap-4 md:grid-cols-2 md:gap-6">
          {PLANS.map((p) => (
            <Link
              key={p.to}
              to={p.to}
              data-testid={p.testId}
              className="group relative block aspect-[21/10] overflow-hidden rounded-[22px] bg-[#0E1A33] text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0] md:aspect-[5/2]"
            >
              <img src={p.image} alt="" loading="lazy" decoding="async" className={`absolute inset-0 h-full w-full object-cover transition-transform duration-500 group-hover:scale-[1.03] ${p.focus}`} />
              <span className="absolute inset-0 bg-gradient-to-t from-[#0E1A33]/90 via-[#0E1A33]/25 to-transparent" aria-hidden="true" />
              <span className="absolute inset-x-0 bottom-0 flex items-center justify-between gap-3 p-4 md:p-5">
                <span className="font-display text-[21px] font-extrabold leading-tight md:text-[24px]">{p.title}</span>
                <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-white text-[#0E1A33] transition-transform group-hover:translate-x-0.5" aria-hidden="true">
                  <ArrowRight className="h-[18px] w-[18px]" strokeWidth={2.5} />
                </span>
              </span>
            </Link>
          ))}
        </div>
      </div>
    </section>
  );
}
