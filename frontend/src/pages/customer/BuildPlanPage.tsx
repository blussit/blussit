import { BuildYourPlan } from "../../components/plans/BuildYourPlan";

/** /app/plans/build — Build Your Plan inside the customer app. */
export default function BuildPlanPage() {
  return (
    <div className="mx-auto w-full max-w-2xl space-y-5">
      <h1 className="font-display text-[22px] font-bold text-[#0E1A33] lg:text-[26px]">Build Your Plan</h1>
      <BuildYourPlan />
    </div>
  );
}
