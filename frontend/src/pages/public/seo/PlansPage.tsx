import { MONTHLY_STEPS, PlanOptions, PlanSteps } from "../../../components/public/landing/PlansShowcase";
import { PLANS_FAQS } from "../../../seo/content";
import { FaqList, PageHero, SeoPage, Section } from "./SeoKit";

/** /plans — the three kinds of plan side by side, each opening its own page. */
export default function PlansPage() {
  return (
    <SeoPage path="/plans" crumbs={[{ label: "Plans", path: "/plans" }]}>
      <PageHero eyebrow="Plans" title="Monthly Car Wash Plans In Indore" intro="Keep your car clean all month without booking and paying for every wash. Pick the plan that fits." />
      <section className="container-page pb-10 md:pb-14">
        <PlanOptions />
      </section>
      <Section title="How A Monthly Plan Works" tint>
        <PlanSteps steps={MONTHLY_STEPS} />
      </Section>
      <Section title="Plan Questions">
        <FaqList faqs={PLANS_FAQS} />
      </Section>
    </SeoPage>
  );
}
