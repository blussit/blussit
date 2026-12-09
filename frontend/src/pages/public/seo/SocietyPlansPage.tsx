import { Link } from "react-router-dom";
import { PlanSteps, SOCIETY_STEPS, SocietyPlanCard } from "../../../components/public/landing/PlansShowcase";
import { PLANS_FAQS } from "../../../seo/content";
import { BLUE, FaqList, MUTED, PageHero, SeoPage, Section } from "./SeoKit";

/** /plans/society - Society Plans in detail with the request form. */
export default function SocietyPlansPage() {
  return (
    <SeoPage path="/plans/society" crumbs={[{ label: "Plans", path: "/plans" }, { label: "Society Plans", path: "/plans/society" }]}>
      <PageHero eyebrow="Society Plans" title="Every Car In Your Society, Washed Daily" intro="A dedicated captain washes your society's cars every morning. Tell us about your society and we will call you." />
      <section className="container-page pb-10 md:pb-14">
        <SocietyPlanCard />
      </section>
      <Section title="How It Works" tint>
        <PlanSteps steps={SOCIETY_STEPS} />
      </Section>
      <Section title="Plan Questions">
        <FaqList faqs={PLANS_FAQS} />
        <p className="mt-5 text-[15px]" style={{ color: MUTED }}>
          Just one car?{" "}
          <Link to="/plans/monthly" className="font-semibold underline" style={{ color: BLUE }}>
            See Monthly Plans
          </Link>
          .
        </p>
      </Section>
    </SeoPage>
  );
}
