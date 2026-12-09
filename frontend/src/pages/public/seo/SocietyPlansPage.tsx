import { Link } from "react-router-dom";
import { PlansShowcase } from "../../../components/public/landing/PlansShowcase";
import { PLANS_FAQS } from "../../../seo/content";
import { BLUE, CtaBand, FaqList, MUTED, PageHero, SeoPage, Section, useBookHref } from "./SeoKit";

/** /plans/society - Society Plans in detail with the request form, opened from the landing's Society Plans banner. */
export default function SocietyPlansPage() {
  const bookHref = useBookHref();
  return (
    <SeoPage path="/plans/society" crumbs={[{ label: "Plans", path: "/plans" }, { label: "Society Plans", path: "/plans/society" }]}>
      <PageHero
        eyebrow="Society Plans"
        title="Every Car In Your Society, Washed Daily"
        intro="A dedicated Blussit captain washes the cars of a housing society every morning on a monthly plan per car. Tell us about your society and we will get back to you."
      />
      <PlansShowcase only={["society"]} />
      <Section title="Plan Questions" tint>
        <FaqList faqs={PLANS_FAQS} />
        <p className="mt-5 text-[15px]" style={{ color: MUTED }}>
          Just one car?{" "}
          <Link to="/plans/monthly" className="font-semibold underline" style={{ color: BLUE }}>
            See Monthly Plans
          </Link>
          .
        </p>
      </Section>
      <CtaBand bookHref={bookHref} />
    </SeoPage>
  );
}
