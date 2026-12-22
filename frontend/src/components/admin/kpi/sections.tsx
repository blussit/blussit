/**
 * KPI dashboard tab content. Each tab fetches exactly one
 * /analytics/kpis/<section> payload for the globally selected period and
 * lays it out PRIMARY -> SECONDARY -> DETAIL, so no tab ever shows
 * everything at once.
 */
import { Fragment, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Card, CardBody, CardHeader, ErrorState, Spinner } from "../../ui";
import { kpiApi, adminUserApi, type KpiPeriodParams } from "../../../api/admin";
import { Donut, HBars, MiniStat, formatINR } from "./charts";
import { KpiListModal } from "./KpiListModal";
import { KpiBriefModal } from "./KpiBriefModal";
import { CustomerDetailDrawer } from "../../shared/CustomerDetailDrawer";
import type { User } from "../../../types";

function useSection<T>(section: string, params: KpiPeriodParams) {
  return useQuery({
    queryKey: ["kpi", section, params],
    queryFn: () => kpiApi.section<T>(section, params),
  });
}

function Loading() {
  return (
    <div className="flex justify-center py-16">
      <Spinner />
    </div>
  );
}

/** Still loading — or the read failed: say so with a retry instead of a
 *  spinner that never ends. */
function Pending({ failed, busy, retry }: { failed: boolean; busy: boolean; retry: () => void }) {
  return failed ? <ErrorState className="my-6" message="Couldn't load this section." busy={busy} onRetry={retry} /> : <Loading />;
}

const pct = (v: number | null | undefined) => (v == null ? "—" : `${v}%`);
const num = (v: number | null | undefined, unit = "") => (v == null ? "—" : `${v}${unit}`);

/** A definition + breakdown popup for a ratio/computed KPI — no list of
 *  records exists for something like "churn rate". Local to whichever tab
 *  renders it (each tab's own numbers, already loaded, feed the breakdown). */
function useBriefDrill() {
  const [drill, setDrill] = useState<{ title: string; value: ReactNode; tip: string; breakdown?: { label: string; value: ReactNode }[] } | null>(null);
  const modal = drill && (
    <KpiBriefModal open={!!drill} onClose={() => setDrill(null)} title={drill.title} value={drill.value} tip={drill.tip} breakdown={drill.breakdown} />
  );
  return { open: setDrill, modal };
}

/** Same idea, for a customer-count tile (new customers in period, or every
 *  customer ever). Row click opens the full customer-360 view. */
function useCustomerDrill(params: KpiPeriodParams) {
  const [open, setOpen] = useState<{ title: string; allTime?: boolean } | null>(null);
  const [openCustomerId, setOpenCustomerId] = useState<string | null>(null);
  const modal = (
    <>
      <KpiListModal<User>
        open={!!open}
        onClose={() => setOpen(null)}
        title={open?.title || "Customers"}
        queryKey={["kpi-drill-customers", open, params]}
        fetchFn={(page) => adminUserApi.list({ ...(open?.allTime ? {} : params), role: "customer", page, page_size: 50 })}
        getRowKey={(u) => u.id}
        renderRow={(u) => (
          <button type="button" onClick={() => setOpenCustomerId(u.id)} className="flex w-full items-center justify-between gap-3 text-left">
            <span className="text-sm font-medium text-black">{u.full_name}</span>
            <span className="text-xs text-gray-500">{u.phone}</span>
          </button>
        )}
      />
      <CustomerDetailDrawer customerId={openCustomerId} onClose={() => setOpenCustomerId(null)} />
    </>
  );
  return { open: setOpen, modal };
}

/* ------------------------------------------------------------------ */
/* Customers                                                           */
/* ------------------------------------------------------------------ */
type CustomersData = {
  total_customers: number; new_customers: number; new_customers_growth: number | null;
  repeat_customers: number; repeat_rate: number | null; second_wash_rate: number | null;
  retention: { d30: number | null; d60: number | null; d90: number | null };
  avg_washes_per_customer: number; avg_days_between_washes: number | null;
  churn_rate: number | null; clv: number;
  new_vs_repeat_revenue: { new: number; repeat: number; repeat_pct: number | null };
};

export function CustomersTab({ params }: { params: KpiPeriodParams }) {
  const { data, isLoading, isError, isFetching, refetch } = useSection<CustomersData>("customers", params);
  const customerDrill = useCustomerDrill(params);
  const briefDrill = useBriefDrill();
  if (isLoading || !data) return <Pending failed={isError} busy={isFetching} retry={() => void refetch()} />;
  const r = data.retention;
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <MiniStat label="New Customers" value={data.new_customers} tip="Customer accounts created in the period" onClick={() => customerDrill.open({ title: "New Customers" })} />
        <MiniStat
          label="Repeat Rate" value={pct(data.repeat_rate)} tip="Customers with more than one lifetime booking"
          onClick={() => briefDrill.open({ title: "Repeat Rate", value: pct(data.repeat_rate), tip: "Customers with more than one lifetime booking", breakdown: [{ label: "Repeat Customers", value: data.repeat_customers }] })}
        />
        <MiniStat
          label="Second Wash Rate" value={pct(data.second_wash_rate)} tip="Of customers whose first wash was 30+ days ago, how many came back for a second"
          onClick={() => briefDrill.open({ title: "Second Wash Rate", value: pct(data.second_wash_rate), tip: "Of customers whose first wash was 30+ days ago, how many came back for a second" })}
        />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <h3 className="text-sm font-semibold text-[var(--color-text-primary)]">Retention — Booked Again Within…</h3>
          </CardHeader>
          <CardBody>
            <HBars
              rows={[
                { label: "30 Days Of First Wash", value: r.d30 ?? 0, sub: r.d30 == null ? "(no matured cohort yet)" : "" },
                { label: "60 Days Of First Wash", value: r.d60 ?? 0, sub: r.d60 == null ? "(no matured cohort yet)" : "" },
                { label: "90 Days Of First Wash", value: r.d90 ?? 0, sub: r.d90 == null ? "(no matured cohort yet)" : "" },
              ]}
              valueLabel={(v) => `${v}%`}
            />
            <p className="mt-3 text-[11px] leading-relaxed text-[var(--color-text-secondary)]">
              Each row only counts customers whose first wash is old enough to be judged fairly.
            </p>
          </CardBody>
        </Card>
        <Card>
          <CardHeader>
            <h3 className="text-sm font-semibold text-[var(--color-text-primary)]">New Vs Repeat Revenue (This Period)</h3>
          </CardHeader>
          <CardBody>
            <Donut
              items={[
                { name: "New Customers", value: data.new_vs_repeat_revenue.new },
                { name: "Repeat Customers", value: data.new_vs_repeat_revenue.repeat },
              ]}
              valueLabel={formatINR}
            />
            <p className="mt-3 text-[11px] leading-relaxed text-[var(--color-text-secondary)]">
              A rising repeat share means BLUSSIT is becoming a habit, not a one-time purchase.
            </p>
          </CardBody>
        </Card>
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        <MiniStat label="Total Customers" value={data.total_customers} onClick={() => customerDrill.open({ title: "All Customers", allTime: true })} />
        <MiniStat
          label="Avg Washes / Customer" value={num(data.avg_washes_per_customer)}
          onClick={() => briefDrill.open({ title: "Average Washes Per Customer", value: num(data.avg_washes_per_customer), tip: "Total completed washes ÷ customers who've booked, all time" })}
        />
        <MiniStat
          label="Avg Days Between Washes" value={num(data.avg_days_between_washes)}
          onClick={() => briefDrill.open({ title: "Average Days Between Washes", value: num(data.avg_days_between_washes), tip: "How often a repeat customer typically comes back" })}
        />
        <MiniStat
          label="Churn" value={pct(data.churn_rate)} tip="Customers whose last wash was more than 60 days ago"
          onClick={() => briefDrill.open({ title: "Churn", value: pct(data.churn_rate), tip: "Customers whose last wash was more than 60 days ago" })}
        />
        <MiniStat
          label="Lifetime Value" value={formatINR(data.clv)} tip="Average completed revenue per booking customer, all time"
          onClick={() => briefDrill.open({ title: "Lifetime Value", value: formatINR(data.clv), tip: "Average completed revenue per booking customer, all time" })}
        />
      </div>
      {customerDrill.modal}
      {briefDrill.modal}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Captains                                                            */
/* ------------------------------------------------------------------ */
type CaptainsData = {
  days_in_period: number;
  target_washes_per_captain_per_day: number;
  fleet_washes_per_captain_per_day: number;
  captains: { captain_id: string; name: string; jobs: number; washes_per_day: number; revenue: number; pay?: number; earned?: number; pay_per_wash?: number | null; avg_job_minutes: number | null; avg_travel_minutes: number | null; on_time_pct: number | null; rating: number | null; complaints: number; cancellations: number; utilisation_pct: number | null }[];
};

export function CaptainsTab({ params }: { params: KpiPeriodParams }) {
  const { data, isLoading, isError, isFetching, refetch } = useSection<CaptainsData>("captains", params);
  const [openId, setOpenId] = useState<string | null>(null);
  const briefDrill = useBriefDrill();
  if (isLoading || !data) return <Pending failed={isError} busy={isFetching} retry={() => void refetch()} />;
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <MiniStat
          label="Washes / Captain / Day" value={num(data.fleet_washes_per_captain_per_day)} tip="THE core operational KPI — fleet average for the period"
          onClick={() =>
            briefDrill.open({
              title: "Washes Per Captain Per Day", value: num(data.fleet_washes_per_captain_per_day), tip: "THE core operational KPI — fleet average for the period",
              breakdown: [{ label: "Target", value: `${data.target_washes_per_captain_per_day}/day` }, { label: "Active Captains", value: data.captains.length }, { label: "Days In Period", value: data.days_in_period }],
            })
          }
        >
          <p className="mt-1 text-[10px] text-[var(--color-text-secondary)]">Target: {data.target_washes_per_captain_per_day}/day</p>
        </MiniStat>
        {/* Active captains / days in period aren't clickable — the full
            per-captain breakdown is already the table directly below. */}
        <MiniStat label="Active Captains" value={data.captains.length} />
        <MiniStat label="Days In Period" value={data.days_in_period} />
      </div>

      <Card>
        <CardHeader>
          <h3 className="text-sm font-semibold text-[var(--color-text-primary)]">Captain Comparison</h3>
        </CardHeader>
        <CardBody className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-left text-sm">
            <thead className="text-xs text-[var(--color-text-secondary)]">
              <tr>
                <th className="py-2 pr-3 font-medium">Captain</th>
                <th className="py-2 pr-3 font-medium">Jobs</th>
                <th className="py-2 pr-3 font-medium">/day</th>
                <th className="py-2 pr-3 font-medium" title="What the captain was paid for the washes completed in the period">Captain Pay</th>
                <th className="py-2 pr-3 font-medium">Rating</th>
                <th className="py-2 pr-3 font-medium">On-Time</th>
                <th className="py-2 pr-3 font-medium">Utilisation</th>
              </tr>
            </thead>
            <tbody className="text-[var(--color-text-primary)]">
              {data.captains.map((c) => (
                <Fragment key={c.captain_id}>
                  <tr className="cursor-pointer border-t border-gray-50 hover:bg-[var(--color-surface)]" onClick={() => setOpenId(openId === c.captain_id ? null : c.captain_id)}>
                    <td className="py-2.5 pr-3 font-medium">{c.name}</td>
                    <td className="py-2.5 pr-3 font-mono-num">{c.jobs}</td>
                    <td className="py-2.5 pr-3 font-mono-num font-semibold">{c.washes_per_day}</td>
                    <td className="py-2.5 pr-3 font-mono-num">{formatINR(c.pay ?? c.revenue)}</td>
                    <td className="py-2.5 pr-3 font-mono-num">{c.rating ? `${c.rating}★` : "—"}</td>
                    <td className="py-2.5 pr-3 font-mono-num">{pct(c.on_time_pct)}</td>
                    <td className="py-2.5 pr-3">
                      <div className="flex items-center gap-2">
                        <div className="h-1.5 w-16 rounded-full bg-black/[0.08]">
                          <div className={`h-1.5 rounded-full ${(c.utilisation_pct ?? 0) >= 80 ? "bg-[var(--color-success)]" : "bg-amber-400"}`} style={{ width: `${Math.min(c.utilisation_pct ?? 0, 100)}%` }} />
                        </div>
                        <span className="font-mono-num text-xs">{pct(c.utilisation_pct)}</span>
                      </div>
                    </td>
                  </tr>
                  {openId === c.captain_id && (
                    <tr className="border-t border-gray-50 bg-[var(--color-surface)]">
                      <td colSpan={7} className="px-3 py-3">
                        <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
                          <span>Avg Job: <b className="font-mono-num">{num(c.avg_job_minutes, " min")}</b></span>
                          <span>Avg Travel: <b className="font-mono-num">{num(c.avg_travel_minutes, " min")}</b></span>
                          <span>Complaints: <b className="font-mono-num">{c.complaints}</b></span>
                          <span>Cancellations: <b className="font-mono-num">{c.cancellations}</b></span>
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
          {!data.captains.length && <p className="py-6 text-center text-sm text-[var(--color-text-secondary)]">No captains yet.</p>}
        </CardBody>
      </Card>
      {briefDrill.modal}
    </div>
  );
}
