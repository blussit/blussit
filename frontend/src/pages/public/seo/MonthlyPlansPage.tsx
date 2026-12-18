import { Link } from "react-router-dom";
import { BuildYourPlan } from "../../../components/plans/BuildYourPlan";
import { CustomPlanStrip, FixedPlansIfOpen, MONTHLY_STEPS, PlanSteps } from "../../../components/public/landing/PlansShowcase";
import { PLANS_FAQS } from "../../../seo/content";
import { BLUE, FaqList, MUTED, PageHero, SeoPage, Section } from "./SeoKit";

/** /plans/monthly - build your own monthly plan: your washes, how many, one price. */
export default function MonthlyPlansPage() {
  return (
    <SeoPage path="/plans/monthly" crumbs={[{ label: "Plans", path: "/plans" }, { label: "Monthly Plans", path: "/plans/monthly" }]}>
      <PageHero eyebrow="Monthly Plans" title="Build Your Own Monthly Car Wash Plan" intro="Pick the washes you need and how many. The more you add, the bigger your discount." />
      <section className="container-page max-w-2xl pb-10 md:pb-14">
        <BuildYourPlan />
      </section>
      <section className="container-page pb-10 md:pb-14">
        <FixedPlansIfOpen />
      </section>
      <Section title="How It Works" tint>
        <PlanSteps steps={MONTHLY_STEPS} />
      </Section>
      <Section title="Need Something Else?">
        <CustomPlanStrip other={{ to: "/plans/society", label: "Society Plans", text: "A captain washes the cars in your housing society every morning." }} />
      </Section>
      <Section title="Plan Questions" tint>
        <FaqList faqs={PLANS_FAQS} />
        <p className="mt-5 text-[15px]" style={{ color: MUTED }}>
          Want a single wash instead?{" "}
          <Link to="/#services" className="font-semibold underline" style={{ color: BLUE }}>
            See All Services And Prices
          </Link>
          .
        </p>
      </Section>
    </SeoPage>
  );
}
