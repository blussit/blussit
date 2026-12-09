import { Link } from "react-router-dom";
import { ArrowRight, Building2, CalendarDays, type LucideIcon } from "lucide-react";

type Banner = { to: string; title: string; line: string; Icon: LucideIcon; image: string; dark: boolean; testId: string };

const BANNERS: Banner[] = [
  { to: "/plans/monthly", title: "Monthly Plans", line: "Keep your vehicle clean, every month.", Icon: CalendarDays, image: "/img/plans-card1-800.webp", dark: true, testId: "plan-banner-monthly" },
  { to: "/plans/society", title: "Society Plans", line: "Vehicle-care solutions for your society.", Icon: Building2, image: "/img/plans-card3-800.webp", dark: false, testId: "plan-banner-society" },
];

/** The landing's plans: two banners, each opening its own detailed page. */
export function PlansBanners({ id = "plans" }: { id?: string }) {
  return (
    <section id={id} className="bg-white py-8 md:py-12">
      <div className="container-page">
        <h2 className="sr-only">Plans</h2>
        <div className="grid gap-4 md:grid-cols-2 md:gap-5">
          {BANNERS.map(({ to, title, line, Icon, image, dark, testId }) => (
            <Link
              key={to}
              to={to}
              data-testid={testId}
              className={`group relative flex min-h-[116px] items-center overflow-hidden rounded-[22px] p-5 transition-transform duration-300 hover:-translate-y-0.5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0A66F0] md:min-h-[132px] md:p-6 ${
                dark ? "bg-gradient-to-r from-[#08226B] via-[#0A3FA8] to-[#0B56D8] text-white shadow-[0_14px_34px_rgba(8,34,107,0.28)]" : "bg-gradient-to-r from-[#DCEBFF] to-[#EEF5FF] text-[#0E1A33] shadow-[0_10px_28px_rgba(10,102,240,0.14)]"
              }`}
            >
              <img
                src={image}
                alt=""
                loading="lazy"
                decoding="async"
                className={`pointer-events-none absolute inset-y-0 right-0 h-full w-[58%] object-cover [mask-image:linear-gradient(to_right,transparent,#000_55%)] transition-transform duration-700 group-hover:scale-105 ${dark ? "opacity-45 mix-blend-luminosity" : "opacity-80"}`}
              />
              <span className="relative z-10 flex min-w-0 items-center gap-4">
                <span className={`flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl ${dark ? "bg-white/15 ring-1 ring-white/25" : "bg-white shadow-[0_4px_14px_rgba(10,102,240,0.16)]"}`}>
                  <Icon className={`h-7 w-7 ${dark ? "text-white" : "text-[#0A66F0]"}`} strokeWidth={1.9} aria-hidden="true" />
                </span>
                <span className="min-w-0">
                  <span className="block font-display text-[21px] font-extrabold leading-tight md:text-[24px]">{title}</span>
                  <span className={`mt-1 block text-[13.5px] leading-snug md:text-[14.5px] ${dark ? "text-white/80" : "text-[#4A5873]"}`}>{line}</span>
                </span>
              </span>
              <span className={`relative z-10 ml-auto flex h-10 w-10 shrink-0 items-center justify-center rounded-full transition-transform group-hover:translate-x-0.5 ${dark ? "bg-white text-[#0A3FA8]" : "bg-[#0A66F0] text-white"}`} aria-hidden="true">
                <ArrowRight className="h-[18px] w-[18px]" strokeWidth={2.5} />
              </span>
            </Link>
          ))}
        </div>
      </div>
    </section>
  );
}
