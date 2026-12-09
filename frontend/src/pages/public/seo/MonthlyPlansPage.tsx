import { Link } from "react-router-dom";
import { PlansShowcase } from "../../../components/public/landing/PlansShowcase";
import { PLANS_FAQS } from "../../../seo/content";
import { BLUE, CtaBand, FaqList, MUTED, PageHero, SeoPage, Section, useBookHref } from "./SeoKit";

/** /plans/monthly - the Monthly Pass in detail (and a custom plan for more cars), opened from the landing's Monthly Plans banner. */
export default function MonthlyPlansPage() {
  const bookHref = useBookHref();
  return (
    <SeoPage path="/plans/monthly" crumbs={[{ label: "Plans", path: "/plans" }, { label: "Monthly Plans", path: "/plans/monthly" }]}>
      <PageHero
        eyebrow="Monthly Plans"
        title="Keep Your Car Clean, Every Month"
        intro="A Monthly Pass covers one car with a set number of doorstep washes, so you don't book and pay for every wash. Need more cars or a fixed schedule? Ask for a custom plan."
      />
      <PlansShowcase only={["monthly", "custom"]} />
      <Section title="Plan Questions" tint>
        <FaqList faqs={PLANS_FAQS} />
        <p className="mt-5 text-[15px]" style={{ color: MUTED }}>
          Looking for daily washes in your housing society?{" "}
          <Link to="/plans/society" className="font-semibold underline" style={{ color: BLUE }}>
            See Society Plans
          </Link>
          .
        </p>
      </Section>
      <CtaBand bookHref={bookHref} />
    </SeoPage>
  );
}
