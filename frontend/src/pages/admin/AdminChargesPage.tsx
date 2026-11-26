import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { adminServiceCenterApi } from "../../api/admin";
import { ChargesList } from "../../components/shared/CancellationCharges";
import { PaybacksList } from "../../components/shared/CustomerWalletPanel";
import { CustomerDetailDrawer } from "../../components/shared/CustomerDetailDrawer";
import { centerLabel } from "../../lib/centerLabel";
import { SegmentedTabs } from "../../components/ui";

const TABS = [
  { key: "charges", label: "Charges" },
  { key: "payouts", label: "Paybacks" },
] as const;

/** Every late-cancellation charge across centers (with its full history),
 *  and every payback managers recorded (MONEY-2). */
export default function AdminChargesPage() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "payouts" ? "payouts" : "charges";
  const [customerId, setCustomerId] = useState<string | null>(null);
  const { data: centers } = useQuery({ queryKey: ["service-centers-history"], queryFn: () => adminServiceCenterApi.list({ page: 1, page_size: 100, include_archived: true }) });
  const centerNames = useMemo(() => Object.fromEntries((centers?.data ?? []).map((c) => [c.id, centerLabel(c)])), [centers]);
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">{tab === "payouts" ? "Paybacks" : "Cancellation Charges"}</h1>
          <p className="mt-1 max-w-3xl text-sm text-[var(--color-text-secondary)]">
            {tab === "payouts"
              ? "Money managers paid back for cancelled, delayed or problem bookings — from the wallet first, the rest paid by the manager."
              : "Late cancellations across every center — charged to the customer's wallet, and what was reduced or waived, by whom."}
          </p>
        </div>
        <SegmentedTabs label="Sections" tabs={TABS} value={tab} onChange={(k) => setParams(k === "charges" ? {} : { tab: k })} />
      </div>
      {tab === "payouts" ? <PaybacksList onOpenCustomer={setCustomerId} /> : <ChargesList centerNames={centerNames} />}
      <CustomerDetailDrawer customerId={customerId} onClose={() => setCustomerId(null)} />
    </div>
  );
}
