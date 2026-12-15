import { Link } from "react-router-dom";
import { CustomPlanStrip, MONTHLY_STEPS, MonthlyPlanPicker, PlanSteps } from "../../../components/public/landing/PlansShowcase";
import { PLANS_FAQS } from "../../../seo/content";
import { BLUE, FaqList, MUTED, PageHero, SeoPage, Section } from "./SeoKit";

/** /plans/monthly - pick a car type, see one card per plan, subscribe. */
export default function MonthlyPlansPage() {
  return (
    <SeoPage path="/plans/monthly" crumbs={[{ label: "Plans", path: "/plans" }, { label: "Monthly Plans", path: "/plans/monthly" }]}>
      <PageHero eyebrow="Monthly Plans" title="Keep Your Car Clean, Every Month" intro="Pick your car, pick a plan. A set number of doorstep washes every month, at one fixed price." />
      <section className="container-page pb-10 md:pb-14">
        <MonthlyPlanPicker />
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
