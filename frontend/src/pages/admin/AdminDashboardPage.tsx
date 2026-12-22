/**
 * Admin dashboard — the business in one screen, and the same numbers as Finance.
 *
 *   filters  Period · City · Center (one set, drives everything below)
 *   hero     Earned · Money Received · Outstanding Dues · Profit
 *   next     Washes · Completion & Cancellation · On-Time Start · Repeat (60 Days)
 *   small    Slot Use · Unused Plan Washes · Discount Rate · Refunds Due · Rating
 *   then     only-if-needed actions, three charts, the Centers table
 *   folded   "Why Earned And Money Received Differ", "How Profit Is Built" (closed unless someone opens them)
 *
 * Nothing on this page is calculated in the browser: `useDashboardData` reads each figure from the same reader Finance uses.
 */
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { AlertTriangle, BarChart3, Sparkles } from "lucide-react";
import { adminServiceCenterApi } from "../../api/admin";
import { bookingApi } from "../../api/booking";
import { DiscountsGivenPanel } from "../../components/shared/DiscountsGivenPanel";
import { ErrorState, PageLoader } from "../../components/ui";
import { DeltaPill, formatINR } from "../../components/admin/kpi/charts";
import { CaptainsTab, CustomersTab } from "../../components/admin/kpi/sections";
import { KpiListModal } from "../../components/admin/kpi/KpiListModal";
import { RevenueDrillModal } from "../../components/admin/kpi/RevenueDrillModal";
import { KpiExplorer } from "../../components/admin/kpi/KpiExplorer";
import { BookingDetailDrawer } from "../../components/shared/BookingDetailDrawer";
import { StatusBadge } from "../../components/ui";
import { EarnedReceivedBridge } from "../../components/finance/EarnedReceivedBridge";
import { CentersTable } from "../../components/dashboard/CentersTable";
import { ByCenterChart, EarnedByDayChart, WashesByDayChart } from "../../components/dashboard/DashboardCharts";
import { DashboardFilters, type CenterOption, type DashboardFilter } from "../../components/dashboard/DashboardFilters";
import { KpiTile } from "../../components/dashboard/KpiTile";
import { ProfitBridge } from "../../components/dashboard/ProfitBridge";
import { useDashboardData } from "../../hooks/useDashboardData";
import { useAuth } from "../../context/AuthContext";
import { canAccess } from "../../lib/adminAccess";
import { format, formatSlot } from "../../lib/date";
import { EARNED_DEFINITION, RECEIVED_DEFINITION } from "../../lib/moneyDefinitions";
import { bookingCarAndService, toTitle } from "../../lib/titleCase";
import type { Booking } from "../../types";

const MORE = [
  { key: "customers", label: "Customers" },
  { key: "captains", label: "Captains" },
  { key: "marketing", label: "Website Visitors" },
  { key: "discounts", label: "Discounts Given" },
] as const;
type MoreKey = (typeof MORE)[number]["key"];

const pct = (v: number | null | undefined) => (v == null ? "—" : `${v}%`);

export default function AdminDashboardPage() {
  const { user } = useAuth();
  const scope = user?.role === "supervisor" ? user.center_scope ?? null : null;
  const restricted = !!scope && scope.length > 0;
  const canSeeFinance = canAccess(user, "finance", "view");

  const [filter, setFilter] = useState<DashboardFilter>(() => ({ periodKey: "this_month", custom: { start: "", end: "" }, city: "", centerId: restricted ? scope![0] : "" }));
  const [showCustom, setShowCustom] = useState(false);
  const [more, setMore] = useState<MoreKey | null>(null);
  const [explore, setExplore] = useState(false);
  const [earnedDrill, setEarnedDrill] = useState(false);
  const [list, setList] = useState<"washes" | "dues" | null>(null);
  const [openBooking, setOpenBooking] = useState<Booking | null>(null);

  const centersQuery = useQuery({
    queryKey: ["dash", "centers"],
    queryFn: () => adminServiceCenterApi.list({ page: 1, page_size: 100, include_archived: true }),
    staleTime: 5 * 60_000,
  });
  const centers: CenterOption[] = useMemo(
    () =>
      (centersQuery.data?.data ?? [])
        .filter((c) => !restricted || scope!.includes(c.id))
        .map((c) => ({ id: c.id, name: c.name, city: c.location?.city || null, status: (c as { status?: string }).status, is_active: c.is_active })),
    [centersQuery.data, restricted, scope],
  );
  const centerIdsOfCity = useMemo(() => (filter.city ? centers.filter((c) => c.city === filter.city).map((c) => c.id) : []), [centers, filter.city]);

  const d = useDashboardData(filter, { centerIdsOfCity, canSeeFinance });
  const cur = d.overview.data?.current;
  const prev = d.overview.data?.previous;
  const k = cur?.kpis;
  const pk = prev?.kpis;
  const profit = d.profit.data; // null = not live on this server yet
  const profitLive = !!profit && !d.profit.isError;
  // Profit headline: after Head Office / shared costs when the server gives it (all-centers callers); otherwise the centers' total, and say so
  // when shared costs exist but the "after" figure is missing. A scoped supervisor has no shared-costs block at all.
  const unalloc = profit?.unallocated ?? null;
  const profitShown = profitLive ? (unalloc?.profit_after_unallocated ?? profit!.totals.profit) : undefined;
  const profitHint = !profitLive
    ? d.profit.isError ? "Couldn't load" : "Coming With This Release"
    : unalloc?.profit_after_unallocated != null
      ? `After Head Office And Shared Costs ${formatINR(unalloc.center_costs)}`
      : unalloc && unalloc.center_costs > 0
        ? "Before Shared Costs"
        : profit!.totals.margin_pct != null ? `${profit!.totals.margin_pct}% margin · completed-day basis` : "Completed-day basis";
  const bridge = d.bridge.data;
  const picture = d.picture.data;

  if (d.overview.isLoading && !cur) return <PageLoader />;
  if (d.overview.isError && !cur) return <ErrorState message="Couldn't load the dashboard." onRetry={() => void d.overview.refetch()} busy={d.overview.isFetching} />;

  const scopeName = d.effectiveCenterId
    ? toTitle(centers.find((c) => c.id === d.effectiveCenterId)?.name || "This Center")
    : filter.city
      ? `All Centers In ${filter.city}`
      : "All Centers";
  const periodNoun = filter.periodKey === "today" ? "yesterday" : "the previous period";

  // Money tiles. One center or the company: the reconciliation (identical to Finance and the bridge). A whole city: the KPI overview
  // for Earned and the profit totals for money received (bookings only) — said in the hint, never mixed silently.
  const earnedValue = bridge ? bridge.earned_total : cur?.combined_revenue;
  const receivedValue = bridge ? bridge.received_total : d.cityWide && profitLive ? profit!.totals.received : undefined;
  const receivedHint = bridge ? "Cash + online + plan sales" : d.cityWide ? (profitLive ? "Bookings only — pick a center for the full figure" : "Pick a center to see it") : "Cash + online + plan sales";
  const dues = k?.outstanding_dues;
  const refunds = k?.refunds_due;

  const alerts: { key: string; text: string }[] = [
    ...(dues && dues.count > 0 ? [{ key: "dues", text: `${dues.count} completed wash${dues.count === 1 ? "" : "es"} still show payment due — ${formatINR(dues.amount)}` }] : []),
    ...(refunds && refunds.count > 0 ? [{ key: "refunds", text: `${refunds.count} refund${refunds.count === 1 ? "" : "s"} due to customers — ${formatINR(refunds.amount)} waiting for a decision` }] : []),
    ...(d.overview.data?.alerts || []).map((a) => ({ key: a.text, text: a.text })),
  ];

  const selectCenter = (id: string) => {
    setFilter((f) => ({ ...f, centerId: id }));
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  return (
    <div className="space-y-5">
      <header>
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-2xl font-bold text-[#0E1A33]">Dashboard</h1>
            <p className="mt-1 text-sm text-[#5F6878]">
              {scopeName} · compared with {periodNoun}
            </p>
          </div>
          <button
            type="button"
            onClick={() => setExplore((v) => !v)}
            aria-expanded={explore}
            className="inline-flex h-10 items-center gap-1.5 rounded-[10px] border border-[#E4E9F1] bg-white px-3.5 text-sm font-semibold text-[#0E1A33] transition-colors hover:border-[#0E1A33]"
          >
            <BarChart3 className="h-4 w-4" /> {explore ? "Hide Trends" : "Explore Trends"}
          </button>
        </div>
        <div className="mt-3 h-px bg-[#FFDA05]" aria-hidden />
      </header>

      <DashboardFilters value={filter} onChange={setFilter} centers={centers} showCustom={showCustom} onToggleCustom={setShowCustom} allowAll={!restricted} />

      {/* Hero — the four numbers the business is run on. */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiTile
          size="hero"
          label="Earned"
          tip={EARNED_DEFINITION}
          value={formatINR(earnedValue)}
          delta={<DeltaPill current={cur?.combined_revenue} previous={prev?.combined_revenue} />}
          hint="Bookings + plan sales"
          onClick={d.cityWide ? undefined : () => setEarnedDrill(true)}
        />
        <KpiTile
          size="hero"
          label="Money Received"
          tip={RECEIVED_DEFINITION}
          value={receivedValue == null ? "—" : formatINR(receivedValue)}
          tone={receivedValue == null ? "muted" : "default"}
          hint={receivedHint}
        />
        <KpiTile
          size="hero"
          label="Outstanding Dues"
          tip="Completed washes still unpaid, as of now. The captain's cash not yet handed in is in Collections."
          value={dues ? formatINR(dues.amount) : "—"}
          tone={dues && dues.amount > 0 ? "warning" : "default"}
          hint={dues ? `${dues.count} booking${dues.count === 1 ? "" : "s"} · as of now` : undefined}
          onClick={dues && dues.count > 0 ? () => setList("dues") : undefined}
        />
        <KpiTile
          size="hero"
          label="Profit"
          tip="Earned + plan washes − captain pay − franchise share − center costs − refunds, by completed day."
          value={profitLive ? formatINR(profitShown!) : "—"}
          tone={!profitLive ? "muted" : profitShown! < 0 ? "error" : "default"}
          hint={profitHint}
        />
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiTile
          label="Washes Completed"
          value={k ? k.washes : "—"}
          delta={<DeltaPill current={k?.washes} previous={pk?.washes} />}
          hint={k ? `Average ticket ${formatINR(k.avg_ticket)}` : undefined}
          onClick={() => setList("washes")}
        />
        <KpiTile
          label="Completion & Cancellation"
          tip="Of the bookings scheduled in the period that are no longer open: how many were completed, and how many cancelled."
          value={pct(k?.completion_rate)}
          delta={<DeltaPill current={k?.completion_rate} previous={pk?.completion_rate} />}
          hint={k ? `${pct(k.cancellation_rate)} cancelled · ${k.scheduled} scheduled` : undefined}
        />
        <KpiTile
          label="On-Time Start"
          tip="Captains who started on time or early, out of all that started."
          value={pct(k?.on_time_rate)}
          delta={<DeltaPill current={k?.on_time_rate} previous={pk?.on_time_rate} />}
          hint="Of washes started"
        />
        <KpiTile
          label="Repeat (60 Days)"
          tip="Of customers whose first booking was 60+ days ago, the share who booked again within 60 days."
          value={pct(k?.repeat_60d?.rate)}
          hint={k?.repeat_60d ? `${k.repeat_60d.eligible} customers measured` : undefined}
        />
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        <KpiTile
          size="small"
          label="Slot Use"
          tip="Seats booked ÷ seats available, for days up to today."
          value={pct(k?.slot_utilisation.pct)}
          hint={k ? `${k.slot_utilisation.booked} of ${k.slot_utilisation.capacity} seats` : undefined}
        />
        <KpiTile
          size="small"
          label="Unused Plan Washes"
          tip="Prepaid washes customers still hold, valued at what each was sold for. Information only — plan sales stay what was paid."
          value={picture?.plan_unused_washes ? formatINR(picture.plan_unused_washes.value) : "—"}
          hint={picture?.plan_unused_washes ? `${picture.plan_unused_washes.washes} washes` : d.cityWide ? "Pick a center" : undefined}
        />
        <KpiTile size="small" label="Discount Rate" tip="Discounts given ÷ bill before discounts (plan washes left out)." value={pct(k?.discount_rate)} hint={k ? `${formatINR(k.discount_amount)} given` : undefined} />
        <KpiTile
          size="small"
          label="Refunds Due"
          tip="Money customers are owed that an admin has not decided yet."
          value={refunds ? formatINR(refunds.amount) : "—"}
          tone={refunds && refunds.count > 0 ? "warning" : "default"}
          hint={refunds ? `${refunds.count} waiting` : undefined}
        />
        <KpiTile size="small" label="Rating" value={k?.rating.avg != null ? `${k.rating.avg}★` : "—"} hint={k ? `${k.rating.count} review${k.rating.count === 1 ? "" : "s"}` : undefined} />
      </div>

      {alerts.length > 0 ? (
        <section className="rounded-2xl border border-[#F3E5B5] bg-[#FFFCF0] px-4 py-3.5">
          <h2 className="text-sm font-bold text-[#0E1A33]">Action Required</h2>
          <ul className="mt-1.5 space-y-1">
            {alerts.map((a) => (
              <li key={a.key} className="flex items-start gap-2 text-sm text-[#0E1A33]">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#B45309]" /> {a.text}
              </li>
            ))}
          </ul>
        </section>
      ) : (
        <p className="flex items-center gap-1.5 text-xs text-[#9AA3B2]">
          <Sparkles className="h-3.5 w-3.5" /> Nothing needs attention in this period.
        </p>
      )}

      {/* Charts — three, no more. */}
      {d.cityWide ? (
        <p className="rounded-2xl border border-dashed border-[#E4E9F1] px-4 py-5 text-center text-sm text-[#5F6878]">Pick one center to see its daily trends. The table below compares every center in {filter.city}.</p>
      ) : (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
          <EarnedByDayChart data={d.explorer.data} />
          <WashesByDayChart data={d.explorer.data} />
          <ByCenterChart profit={profitLive ? profit : null} explorer={d.explorer.data} onSelect={selectCenter} />
        </div>
      )}

      {/* Centers — who makes the money. */}
      <section className="rounded-2xl border border-[#E4E9F1] bg-white">
        <header className="flex flex-wrap items-baseline justify-between gap-2 border-b border-[#EEF2F7] px-4 py-3.5 sm:px-5">
          <div>
            <h2 className="text-sm font-bold text-[#0E1A33]">Centers</h2>
            <p className="text-xs text-[#5F6878]">Earned and Money Received here are bookings only — plan sales stay in the totals above. Profit is on completed-day basis. Click a center to filter the whole dashboard to it.</p>
          </div>
          {d.profit.isFetching && <span className="text-xs text-[#9AA3B2]">Updating…</span>}
        </header>
        <div className="p-2 sm:p-3">
          {profitLive ? (
            profit!.rows.length ? (
              <CentersTable data={profit!} selectedId={d.effectiveCenterId} onSelect={selectCenter} />
            ) : (
              <p className="px-3 py-6 text-center text-sm text-[#5F6878]">No center activity in this period.</p>
            )
          ) : d.profit.isError ? (
            <p className="px-3 py-6 text-center text-sm text-[#B42318]">Couldn't load the center comparison. Try again in a moment.</p>
          ) : (
            <p className="px-3 py-6 text-center text-sm text-[#5F6878]">Center-wise profit — earned, received, dues, captain pay and profit for each center — arrives with this release.</p>
          )}
        </div>
      </section>

      {/* Reference panels: closed unless someone needs them. */}
      {canSeeFinance && !d.cityWide && <EarnedReceivedBridge from={d.days.from} to={d.days.to} centerId={d.effectiveCenterId || undefined} />}
      {profitLive && <ProfitBridge data={profit!} centerId={d.effectiveCenterId} from={d.days.from} to={d.days.to} />}

      {/* More detail — one at a time. */}
      <section className="space-y-3">
        <div className="flex flex-wrap items-center gap-1.5" role="radiogroup" aria-label="More detail">
          <span className="mr-1 text-sm font-bold text-[#0E1A33]">More Detail</span>
          {MORE.filter((m) => m.key !== "marketing" || (canSeeFinance && !d.effectiveCenterId && !filter.city)).map((m) => (
            <button
              key={m.key}
              type="button"
              role="radio"
              aria-checked={more === m.key}
              onClick={() => setMore(more === m.key ? null : m.key)}
              className={`min-h-9 rounded-full border px-3 text-xs font-semibold transition-colors ${more === m.key ? "border-[#0E1A33] bg-[#FFF4CD] text-[#0E1A33]" : "border-[#E4E9F1] bg-white text-[#5F6878] hover:border-[#0E1A33] hover:text-[#0E1A33]"}`}
            >
              {m.label}
            </button>
          ))}
        </div>
        {more === "customers" && <CustomersTab params={d.kpiParams} />}
        {more === "captains" && <CaptainsTab params={d.kpiParams} />}
        {more === "discounts" && <DiscountsGivenPanel scope="admin" />}
        {more === "marketing" && (
          <div className="rounded-2xl border border-[#E4E9F1] bg-white p-4 sm:p-5">
            <p className="text-sm font-semibold text-[#0E1A33]">Website Visitors</p>
            <p className="mt-1 text-xs text-[#5F6878]">Unique devices on the website each day — a device counts once per day, so a longer period adds the days up.</p>
            <div className="mt-3 flex flex-wrap items-center gap-3">
              <span className="font-mono-num text-2xl font-bold text-[#0E1A33]">{d.visitors.data ? d.visitors.data.total.toLocaleString("en-IN") : "—"}</span>
              {d.visitors.data && <DeltaPill current={d.visitors.data.total} previous={d.visitors.data.previous_total} />}
              {d.visitors.data && <span className="text-xs text-[#5F6878]">{d.visitors.data.today.toLocaleString("en-IN")} today</span>}
            </div>
          </div>
        )}
      </section>

      {explore && <KpiExplorer />}

      <RevenueDrillModal
        open={earnedDrill}
        onClose={() => setEarnedDrill(false)}
        params={d.kpiParams}
        defaultTab="bookings"
        serviceCenterId={d.effectiveCenterId || undefined}
      />
      <KpiListModal<Booking>
        open={list !== null}
        onClose={() => setList(null)}
        title={list === "dues" ? "Completed, Payment Due" : "Completed Washes"}
        footer={
          list === "dues" ? (
            d.effectiveCenterId ? (
              <Link to={`/admin/bookings?center=${encodeURIComponent(d.effectiveCenterId)}&money=due`} className="font-semibold text-black underline underline-offset-2">
                Open In Bookings
              </Link>
            ) : (
              <span className="text-xs text-[#5F6878]">Pick A Center To Open This List In Bookings.</span>
            )
          ) : undefined
        }
        queryKey={["dash-drill", list, d.kpiParams]}
        fetchFn={(page) =>
          bookingApi.all({
            ...d.kpiParams,
            ...(d.effectiveCenterId ? { service_center_id: d.effectiveCenterId } : {}),
            page,
            page_size: 50,
            ...(list === "dues" ? { status: "completed", payment_due: true } : { status: "completed", date_field: "completed" as const }),
          })
        }
        getRowKey={(b) => b.id}
        renderRow={(b) => (
          <button type="button" onClick={() => setOpenBooking(b)} className="flex w-full items-center justify-between gap-3 text-left">
            <div className="min-w-0">
              <p className="truncate text-sm font-medium text-black">{b.customer_name || "—"} · {b.booking_number}</p>
              <p className="truncate text-xs text-gray-600">{bookingCarAndService(b)}</p>
              <p className="text-xs text-gray-500">{format(b.scheduled_date)} · {formatSlot(b.scheduled_slot)}</p>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <span className="font-mono-num text-sm text-black">₹{b.total_amount}</span>
              <StatusBadge status={b.status} />
            </div>
          </button>
        )}
      />
      <BookingDetailDrawer booking={openBooking} onClose={() => setOpenBooking(null)} />
    </div>
  );
}

