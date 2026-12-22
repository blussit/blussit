import { DiscountsGivenPanel } from "../../components/shared/DiscountsGivenPanel";
import { useMemo, useState, type ReactNode } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  ArrowRight,
  CalendarClock,
  CalendarOff,
  CalendarPlus,
  Car,
  CheckCircle2,
  ClipboardCheck,
  IndianRupee,
  Package,
  Sparkles,
  Timer,
  UserX,
  Users,
  type LucideIcon,
} from "lucide-react";
import { useCenterHolidays } from "../../hooks/useCenterHolidays";
import { kpiApi, type ManagerDashboard } from "../../api/admin";
import { paymentApi } from "../../api/payment";
import { EmptyState, ErrorState } from "../../components/ui";
import { CollectionsReportCard } from "../../components/shared/CollectionsReport";
import { RevenueDrillModal } from "../../components/admin/kpi/RevenueDrillModal";
import { DeltaPill, formatINR } from "../../components/admin/kpi/charts";
import { Fold } from "../../components/dashboard/Fold";
import { KpiTile } from "../../components/dashboard/KpiTile";
import { useAuth } from "../../context/AuthContext";
import { issueLabel } from "../../lib/constants";
import { formatDay } from "../../lib/date";
import { carAndService, toTitle } from "../../lib/titleCase";
import { PERIODS, periodDays } from "../../lib/kpiPeriods";
import { todayIST } from "../../lib/date";
import { EARNED_DEFINITION, RECEIVED_DEFINITION } from "../../lib/moneyDefinitions";

/* v2 staff palette — same values as the shell + booking page. */
const C = {
  navy: "#0E1A33",
  blue: "#0E1A33",
  muted: "#5F6878",
  line: "#E4E9F1",
  tint: "#FFF4CD",
  track: "#EEF3FA",
  green: "#16A34A",
  amber: "#D97706",
  red: "#DC2626",
};

/**
 * The manager's ONE home screen (Dashboard + KPIs merged, 2026-10).
 *
 * Top to bottom, in the order a manager decides things:
 *  1. what needs a decision NOW (needs a captain, late starts, open issues,
 *     complaints, low stock) — quiet when everything is fine;
 *  2. sales for a chosen period, compared with the previous one, with the
 *     same drill-down the admin dashboard uses;
 *  3. what was washed — per service and per car type — and plans sold;
 *  4. today's board: slot load and who is free to take a job;
 *  5. collections per captain and service quality.
 *
 * Every number comes from ONE server aggregation scoped to this manager's
 * center (GET /analytics/manager-dashboard/{center}); nothing is counted
 * from a page of rows in the browser.
 */
export default function ManagerDashboardPage() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const centerId = user?.service_center_id || "";

  const [periodKey, setPeriodKey] = useState<string>("today");
  const [drillOpen, setDrillOpen] = useState(false);
  const [drillTab, setDrillTab] = useState<"bookings" | "plans" | null>(null);
  const params = useMemo(() => ({ period: periodKey }), [periodKey]);
  const days = periodDays(periodKey, todayIST());

  const { data, isLoading, isError, refetch, isFetching } = useQuery({
    queryKey: ["manager-dashboard", centerId, params],
    queryFn: () => kpiApi.managerDashboard(centerId, params),
    enabled: !!centerId,
    placeholderData: keepPreviousData,
    refetchInterval: 60000,
  });
  // Money Received is the Collections report's net collected for the same two days (the same figure Finance's bookings line shows).
  const collections = useQuery({
    queryKey: ["manager-dashboard-collected", centerId, days.from, days.to],
    queryFn: () => paymentApi.centerCollections(centerId, { date_from: days.from, date_to: days.to }),
    enabled: !!centerId,
    placeholderData: keepPreviousData,
    refetchInterval: 60000,
  });

  const { data: holidays } = useCenterHolidays(centerId);

  if (!centerId) {
    return (
      <EmptyState
        icon={Users}
        title="No Service Center Linked"
        description="Your manager account isn't assigned to a center yet — an admin can link it, then this dashboard fills in."
      />
    );
  }

  // A failed read with nothing cached: one error card, and no skeletons
  // left pulsing underneath it as if still loading.
  const failed = isError && !data;
  const periodLabel = PERIODS.find((p) => p.key === periodKey)?.label || "";
  const prevNoun = periodKey === "today" ? "yesterday" : "the previous period";
  const k = data?.kpis?.current;
  const pk = data?.kpis?.previous;
  const cur = data?.sales.current;
  const prev = data?.sales.previous;
  const netCollected = (collections.data?.totals as { net_collected?: number } | undefined)?.net_collected;

  return (
    <div className="space-y-5">
      {/* Header */}
      <header>
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-2xl font-bold text-[#0E1A33]">Dashboard</h1>
            <p data-keep className="mt-1 text-sm text-[#5F6878]">
              {data?.center.name ? `${data.center.name} · ` : ""}
              {formatDay(data?.today.date || "")}
            </p>
          </div>
          <div className="flex w-full flex-wrap gap-2 sm:w-auto">
            <button
              type="button"
              onClick={() => navigate("/manager/new-booking")}
              className="inline-flex h-11 flex-1 items-center justify-center gap-2 rounded-[12px] bg-[#FFDA05] px-4 text-sm font-bold text-[#0E1A33] shadow-sm transition hover:bg-[#F0CC00] sm:flex-none"
            >
              <CalendarPlus className="h-4 w-4" /> New Booking
            </button>
            <button
              type="button"
              onClick={() => navigate("/manager/log-job")}
              className="inline-flex h-11 flex-1 items-center justify-center gap-2 rounded-[12px] border border-[#E4E9F1] bg-white px-4 text-sm font-semibold text-[#0E1A33] transition hover:border-[#0E1A33] sm:flex-none"
            >
              <ClipboardCheck className="h-4 w-4" /> Log A Done Job
            </button>
          </div>
        </div>
        <div className="mt-3 h-px bg-[#FFDA05]" aria-hidden />
      </header>

      {/* Holidays announced for this center: no new bookings in those hours. */}
      {holidays && holidays.length > 0 && (
        <div className="space-y-2" role="status">
          {holidays.map((h) => (
            <div key={h.id} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded-[12px] border border-[#F3E5B5] bg-[#FFFCF0] px-4 py-2.5 text-sm text-[#0E1A33]">
              <CalendarOff className="h-4 w-4 shrink-0" />
              <span className="font-semibold">Holiday: {h.dates_label}</span>
              <span className="text-[#5F6878]">{h.is_active_now ? "Running Now" : "No New Bookings"} · Reopens {h.resume_label}</span>
            </div>
          ))}
        </div>
      )}

      {failed ? <ErrorState message="Couldn't load the dashboard." onRetry={() => void refetch()} busy={isFetching} /> : null}

      {/* 1. Needs a decision now */}
      {failed ? null : isLoading || !data ? <SkeletonRow /> : <AttentionStrip ops={data.ops} today={data.today} dues={k?.outstanding_dues} />}

      {/* 2. The six numbers */}
      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-lg font-bold text-[#0E1A33]">{periodLabel === "Today" ? "Today" : periodLabel}</h2>
          <ChipGroup options={PERIODS.map((p) => ({ key: p.key, label: p.label }))} value={periodKey} onChange={setPeriodKey} busy={isFetching && !isLoading} />
        </div>
        {failed ? null : isLoading || !data ? (
          <SalesSkeleton />
        ) : (
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
            <KpiTile
              size="hero"
              label="Earned"
              tip={EARNED_DEFINITION}
              value={formatINR(cur?.revenue)}
              delta={<DeltaPill current={cur?.revenue} previous={prev?.revenue} />}
              hint={`Washes completed · vs ${prevNoun}`}
              onClick={() => {
                setDrillTab("bookings");
                setDrillOpen(true);
              }}
            />
            <KpiTile
              size="hero"
              label="Money Received"
              tip={RECEIVED_DEFINITION}
              value={netCollected == null ? "—" : formatINR(netCollected)}
              tone={netCollected == null ? "muted" : "default"}
              hint="Cash + online on bookings, after paybacks"
            />
            <KpiTile
              size="hero"
              label="Outstanding Dues"
              tip="Completed washes still unpaid, as of now."
              value={k?.outstanding_dues ? formatINR(k.outstanding_dues.amount) : "—"}
              tone={k?.outstanding_dues && k.outstanding_dues.amount > 0 ? "warning" : "default"}
              hint={k?.outstanding_dues ? `${k.outstanding_dues.count} booking${k.outstanding_dues.count === 1 ? "" : "s"} · as of now` : undefined}
              to="/manager/bookings"
            />
            <KpiTile
              label="Washes Done"
              value={k ? k.washes : cur?.completed ?? "—"}
              delta={<DeltaPill current={k?.washes ?? cur?.completed} previous={pk?.washes ?? prev?.completed} />}
              hint={k ? `Average ticket ${formatINR(k.avg_ticket)}` : undefined}
              onClick={() => {
                setDrillTab("bookings");
                setDrillOpen(true);
              }}
            />
            <KpiTile
              label="On-Time Start"
              tip="Captains who started on time or early, out of all that started."
              value={k?.on_time_rate != null ? `${k.on_time_rate}%` : "—"}
              delta={<DeltaPill current={k?.on_time_rate} previous={pk?.on_time_rate} />}
              hint={data.quality?.avg_travel_minutes != null ? `Average travel ${data.quality.avg_travel_minutes} min` : "Of washes started"}
            />
            <KpiTile
              label="Rating"
              value={k?.rating.avg != null ? `${k.rating.avg}★` : "—"}
              delta={<DeltaPill current={k?.rating.avg} previous={pk?.rating.avg} />}
              hint={k ? `${k.rating.count} review${k.rating.count === 1 ? "" : "s"}` : undefined}
              to="/manager/reviews"
            />
          </div>
        )}
      </section>

      {/* While loading, hold the height of the sections below so the page doesn't jump when data lands. */}
      {failed || data ? null : <BelowFoldSkeleton />}

      {/* 3. Today */}
      {data && (
        <section className="grid grid-cols-1 gap-4 xl:grid-cols-5">
          <Block
            className="xl:col-span-3"
            title="Today's Schedule"
            subtitle={
              data.today.capacity
                ? `${data.today.visits} of ${data.today.capacity} seats booked · ${data.today.cars} car${data.today.cars === 1 ? "" : "s"}`
                : `${data.today.cars} car${data.today.cars === 1 ? "" : "s"} booked`
            }
            icon={CalendarClock}
            right={
              <Link to="/manager/bookings" className="inline-flex items-center gap-1 text-xs font-semibold text-[#0E1A33] underline underline-offset-2">
                Booking Queue <ArrowRight className="h-3 w-3" />
              </Link>
            }
          >
            <SlotBoard today={data.today} />
          </Block>
          <Block
            className="xl:col-span-2"
            title="Captains"
            subtitle={`${data.captains.counts.available} free · ${data.captains.counts.on_job} on a job · ${data.captains.counts.total} on team`}
            icon={Users}
            right={
              <Link to="/manager/captains" className="inline-flex items-center gap-1 text-xs font-semibold text-[#0E1A33] underline underline-offset-2">
                Manage <ArrowRight className="h-3 w-3" />
              </Link>
            }
          >
            <CaptainList captains={data.captains} />
          </Block>
        </section>
      )}

      {/* 4. Money collected, by captain */}
      <CollectionsReportCard
        title="Collections By Captain"
        entityLabel="Captain"
        queryKey={`center-collections-${centerId}`}
        fetcher={(p) => paymentApi.centerCollections(centerId, p)}
      />

      {/* 5. Detail, closed until wanted */}
      {data && (
        <>
          <Fold title="Washes By Service And Car Type" summary={`${data.washes.washes} done · ${periodLabel.toLowerCase()}`} storageKey="mgr-washes">
            <div className="grid grid-cols-1 gap-5 p-1 lg:grid-cols-2">
              <div>
                <p className="mb-2 flex items-center gap-1.5 text-sm font-semibold text-[#0E1A33]"><Sparkles className="h-3.5 w-3.5" /> By Service</p>
                <BarList
                  rows={data.services.map((s) => ({ key: s.service_id, label: toTitle(s.name), tag: s.is_addon ? "Add-On" : undefined, value: s.washes, money: s.revenue }))}
                  empty={`No washes completed ${periodKey === "today" ? "yet today" : "in this period"}.`}
                  color="#0E1A33"
                />
              </div>
              <div>
                <p className="mb-2 flex items-center gap-1.5 text-sm font-semibold text-[#0E1A33]"><Car className="h-3.5 w-3.5" /> By Car Type</p>
                <BarList rows={data.vehicle_types.map((t) => ({ key: t.vehicle_type_id || t.name, label: toTitle(t.name), value: t.washes, money: t.revenue }))} empty="Nothing to break down yet." color="#0E1A33" />
                {data.washes.plan_washes > 0 && (
                  <p className="mt-3 text-xs text-[#5F6878]">{data.washes.plan_washes} of these were plan washes (₹0 here — the plan was paid when sold).</p>
                )}
              </div>
            </div>
          </Fold>

          <Fold title="Plans Sold" summary={`${data.plans.sold} sold · ${formatINR(data.plans.revenue)} · ${periodLabel.toLowerCase()}`} storageKey="mgr-plans">
            <div className="space-y-3 p-1">
              {data.plans.items.length === 0 ? (
                <p className="text-sm text-[#5F6878]">No plans sold {periodKey === "today" ? "today" : "in this period"}.</p>
              ) : (
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                  {data.plans.items.map((p) => (
                    <div key={p.plan_id} className="flex items-center justify-between gap-3 rounded-[12px] bg-[#F7F9FC] px-3.5 py-3">
                      <div className="min-w-0">
                        <p className="truncate text-sm font-semibold text-[#0E1A33]">{toTitle(p.name)}</p>
                        <p className="text-xs text-[#5F6878]">{formatINR(p.revenue)}</p>
                      </div>
                      <span className="font-mono-num text-xl font-bold text-[#0E1A33]">{p.sold}</span>
                    </div>
                  ))}
                </div>
              )}
              <div className="flex flex-wrap gap-4 text-xs font-semibold">
                {data.plans.sold > 0 && (
                  <button type="button" onClick={() => { setDrillTab("plans"); setDrillOpen(true); }} className="inline-flex items-center gap-1 text-[#0E1A33] underline underline-offset-2">
                    See Who Bought <ArrowRight className="h-3 w-3" />
                  </button>
                )}
                <Link to="/manager/sell-plan" className="inline-flex items-center gap-1 text-[#0E1A33] underline underline-offset-2">
                  Sell A Plan <ArrowRight className="h-3 w-3" />
                </Link>
              </div>
            </div>
          </Fold>

          <Fold title="Service Quality" summary={`${periodLabel} · this center's captain jobs`} storageKey="mgr-quality">
            {data.quality && <QualityStrip q={data.quality} />}
          </Fold>
        </>
      )}

      {centerId && (
        <Fold title="Discounts Given" summary="What was waived, by day and by person" storageKey="mgr-discounts">
          <DiscountsGivenPanel scope="center" centerId={centerId} />
        </Fold>
      )}

      <RevenueDrillModal open={drillOpen} onClose={() => setDrillOpen(false)} params={params} defaultTab={drillTab || "bookings"} serviceCenterId={centerId} />
    </div>
  );
}

/* ------------------------------------------------------------------ */

/** One quiet row: the usual "All clear" strip height (alert cards, when there are any, are the exception). */
function SkeletonRow() {
  return <div aria-hidden="true" className="h-[54px] animate-pulse rounded-[14px] border border-[#E4E9F1] bg-[#F7F9FC]" />;
}

/** Same grid + approximate heights as SalesBlock, so nothing jumps on load. */
function SalesSkeleton() {
  const box = "animate-pulse rounded-[16px] border border-[#E4E9F1] bg-[#F7F9FC]";
  return (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4" aria-hidden="true">
      <div className={`${box} col-span-2 min-h-[232px] lg:row-span-2`} />
      <div className={`${box} min-h-[112px] sm:min-h-[120px]`} />
      <div className={`${box} min-h-[112px] sm:min-h-[120px]`} />
      <div className={`${box} min-h-[112px] sm:min-h-[120px]`} />
      <div className={`${box} min-h-[112px] sm:min-h-[120px]`} />
    </div>
  );
}

/** Placeholder for "Washes By ...", "Plans Sold" and "Today" while the first read is in flight. */
function BelowFoldSkeleton() {
  const box = "animate-pulse rounded-[16px] border border-[#E4E9F1] bg-[#F7F9FC]";
  return (
    <div className="space-y-4" aria-hidden="true">
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className={`${box} min-h-[220px]`} />
        <div className={`${box} min-h-[220px]`} />
      </div>
      <div className={`${box} min-h-[140px]`} />
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-5">
        <div className={`${box} min-h-[260px] xl:col-span-3`} />
        <div className={`${box} min-h-[260px] xl:col-span-2`} />
      </div>
    </div>
  );
}

function ChipGroup({
  options,
  value,
  onChange,
  busy,
  small = false,
}: {
  options: { key: string; label: string }[];
  value: string;
  onChange: (key: string) => void;
  busy?: boolean;
  small?: boolean;
}) {
  return (
    <div className={`flex flex-wrap items-center gap-1.5 ${busy ? "opacity-70" : ""}`} role="radiogroup">
      {options.map((o) => {
        const on = o.key === value;
        return (
          <button
            key={o.key}
            type="button"
            role="radio"
            aria-checked={on}
            onClick={() => onChange(o.key)}
            className={`rounded-full border font-semibold transition-colors ${small ? "px-2.5 py-1 text-[11px]" : "px-3 py-1.5 text-xs"} ${
              on ? "border-[#0E1A33] bg-[#FFF4CD] text-[#0E1A33]" : "border-[#E4E9F1] bg-white text-[#5F6878] hover:border-[#0E1A33] hover:text-[#0E1A33]"
            }`}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}

function Block({
  title,
  subtitle,
  icon: Icon,
  right,
  children,
  className = "",
}: {
  title: string;
  subtitle?: string;
  icon?: LucideIcon;
  right?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`min-w-0 rounded-[16px] border border-[#E4E9F1] bg-white ${className}`}>
      <header className="flex flex-wrap items-start justify-between gap-2 border-b border-[#EEF2F7] px-4 py-3.5 sm:px-5">
        <div className="flex min-w-0 items-start gap-2.5">
          {Icon && (
            <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-[#EEF3FA] text-[#0E1A33]">
              <Icon className="h-3.5 w-3.5" />
            </span>
          )}
          <div className="min-w-0">
            <h3 className="font-semibold text-[#0E1A33]">{title}</h3>
            {subtitle && <p className="text-xs text-[#5F6878]">{subtitle}</p>}
          </div>
        </div>
        {right && <div className="shrink-0">{right}</div>}
      </header>
      <div className="p-4 sm:p-5">{children}</div>
    </section>
  );
}

const ALERT_TONE = {
  red: { box: "border-[#FAD4D4] bg-[#FFF5F5]", icon: "bg-[#FDE2E2] text-[#DC2626]", num: "text-[#B42318]" },
  amber: { box: "border-[#F8E2B5] bg-[#FFFAEB]", icon: "bg-[#FDEBC8] text-[#B45309]", num: "text-[#93370D]" },
  navy: { box: "border-[#E4E9F1] bg-[#F7F9FC]", icon: "bg-[#EEF3FA] text-[#0E1A33]", num: "text-[#0E1A33]" },
};

function AttentionStrip({ ops, today, dues }: { ops: ManagerDashboard["ops"]; today: ManagerDashboard["today"]; dues?: { amount: number; count: number } }) {
  const items: { key: string; label: string; hint: string; value: number; icon: LucideIcon; tone: keyof typeof ALERT_TONE; to: string }[] = [
    {
      key: "captain",
      label: "Needs A Captain",
      hint: today.unassigned > 0 ? `${today.unassigned} of them today` : "Assign before the slot starts",
      value: ops.needs_captain,
      icon: UserX,
      tone: "amber",
      to: "/manager/bookings",
    },
    { key: "late", label: "Late To Start", hint: "Captain hasn't left yet", value: ops.late_starts, icon: Timer, tone: "red", to: "/manager/bookings" },
    { key: "issues", label: "Flagged Bookings", hint: "Open issues to resolve", value: ops.open_issues, icon: AlertTriangle, tone: "red", to: "/manager/bookings" },
    { key: "complaints", label: "Open Complaints", hint: "Waiting for a reply", value: ops.open_complaints, icon: AlertTriangle, tone: "amber", to: "/manager/complaints" },
    { key: "dues", label: "Completed, Payment Due", hint: dues ? `${formatINR(dues.amount)} not yet recorded` : "Record the payment", value: dues?.count ?? 0, icon: IndianRupee, tone: "amber", to: "/manager/bookings" },
    { key: "stock", label: "Low Stock", hint: "Reorder soon", value: ops.low_stock, icon: Package, tone: "navy", to: "/manager/inventory" },
  ];
  const live = items.filter((i) => i.value > 0);
  if (!live.length) {
    return (
      <div className="flex items-center gap-3 rounded-[14px] border border-[#CDEBD6] bg-[#F3FBF5] px-4 py-3 text-sm text-[#166534]">
        <CheckCircle2 className="h-5 w-5 shrink-0 text-[#16A34A]" />
        All clear — every booking has a captain and nothing is flagged.
      </div>
    );
  }
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-[repeat(auto-fill,minmax(250px,1fr))]">
        {live.map((i) => {
          const t = ALERT_TONE[i.tone];
          return (
            <Link key={i.key} to={i.to} className={`group flex items-center gap-3 rounded-[14px] border p-3.5 transition hover:shadow-[0_6px_18px_-12px_rgba(14,26,51,0.35)] ${t.box}`}>
              <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] ${t.icon}`}>
                <i.icon className="h-4 w-4" />
              </span>
              <span className="min-w-0 flex-1">
                <span className="block text-[13px] font-semibold text-[#0E1A33]">{i.label}</span>
                <span className="block truncate text-xs text-[#5F6878]">{i.hint}</span>
              </span>
              <span className={`font-mono-num text-2xl font-bold ${t.num}`}>{i.value}</span>
            </Link>
          );
        })}
      </div>
      {ops.issues.length > 0 && (
        <div className="rounded-[14px] border border-[#E4E9F1] bg-white">
          <p className="border-b border-[#EEF2F7] px-4 py-2.5 text-xs font-semibold text-[#5F6878]">Flagged — Soonest First</p>
          <ul className="divide-y divide-[#EEF2F7]">
            {ops.issues.map((b) => (
              <li key={b.id}>
                <Link
                  to={`/manager/bookings?highlight=${b.id}`}
                  className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-sm hover:bg-[#F5F8FC]"
                >
                  <span className="min-w-0 text-[#5F6878]">
                    <span className="font-mono-num font-semibold text-[#0E1A33]">{b.booking_number}</span>
                    {[carAndService(b.vehicle_type_name, b.service_names?.join(", ")), formatDay(b.scheduled_date), b.slot_label]
                      .filter(Boolean)
                      .map((part) => ` · ${part}`)
                      .join("")}
                  </span>
                  <span className="rounded-full bg-[#FFF5F5] px-2.5 py-0.5 text-xs font-semibold text-[#B42318]">
                    {issueLabel(b.issue_flag)}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function BarList({
  rows,
  empty,
  color,
}: {
  rows: { key: string; label: string; tag?: string; value: number; money: number }[];
  empty: string;
  color: string;
}) {
  if (!rows.length) return <p className="py-2 text-sm text-[#5F6878]">{empty}</p>;
  const max = Math.max(...rows.map((r) => r.value), 1);
  return (
    <ul className="space-y-3">
      {rows.map((r) => (
        <li key={r.key} className="min-w-0">
          <div className="flex items-baseline justify-between gap-3 text-sm">
            <span className="flex min-w-0 items-center gap-1.5">
              <span className="truncate font-medium text-[#0E1A33]">{r.label}</span>
              {r.tag && <span className="shrink-0 rounded-full bg-[#EEF3FA] px-1.5 py-px text-[10px] font-semibold text-[#5F6878]">{r.tag}</span>}
            </span>
            <span className="shrink-0 text-xs text-[#5F6878]">
              <span className="font-mono-num text-sm font-bold text-[#0E1A33]">{r.value}</span> · {formatINR(r.money)}
            </span>
          </div>
          <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-[#EEF3FA]">
            <div className="h-full rounded-full" style={{ width: `${Math.max((r.value / max) * 100, 3)}%`, background: color }} />
          </div>
        </li>
      ))}
    </ul>
  );
}

function SlotBoard({ today }: { today: ManagerDashboard["today"] }) {
  if (!today.slots.length) return <p className="text-sm text-[#5F6878]">No slots are set up for today.</p>;
  const legend = [
    { label: "Done", color: C.green },
    { label: "In Progress", color: C.blue },
    { label: "Captain Assigned", color: "#8FA3C4" },
    { label: "Needs A Captain", color: "#F59E0B" },
  ];
  return (
    <div className="space-y-3">
      {today.slots.map((s) => {
        const assigned = Math.max(s.cars - s.completed - s.in_progress - s.unassigned, 0);
        const scale = Math.max(s.capacity || 0, s.cars, 1);
        const seg = (n: number) => `${(n / scale) * 100}%`;
        return (
          <div key={s.key}>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 text-sm">
              <span className="font-medium text-[#0E1A33]">
                {s.label}
                {s.is_closed && <span className="ml-2 rounded-full bg-[#F3F4F6] px-1.5 py-px text-[10px] font-semibold text-[#5F6878]">Closed</span>}
                {!s.is_closed && s.capacity_configured === false && (
                  <span className="ml-2 rounded-full bg-[#FFF6E0] px-1.5 py-px text-[10px] font-semibold text-[#B45309]" title="No seats are set for this slot, so it takes no bookings — set its capacity in Slot Capacity.">
                    Not Set Up
                  </span>
                )}
              </span>
              <span className="text-xs text-[#5F6878]">
                <span className="font-mono-num font-bold text-[#0E1A33]">{s.cars}</span> car{s.cars === 1 ? "" : "s"}
                {s.capacity_configured === false ? (
                  <> · No Seats Set</>
                ) : s.capacity ? (
                  <>
                    {" "}
                    · {s.visits}/{s.capacity} seats
                  </>
                ) : null}
                {s.unassigned > 0 && <span className="font-semibold text-[#B45309]"> · {s.unassigned} need a captain</span>}
              </span>
            </div>
            <div className="mt-1.5 flex h-2.5 overflow-hidden rounded-full bg-[#EEF3FA]">
              <div style={{ width: seg(s.completed), background: C.green }} />
              <div style={{ width: seg(s.in_progress), background: C.blue }} />
              <div style={{ width: seg(assigned), background: "#8FA3C4" }} />
              <div style={{ width: seg(s.unassigned), background: "#F59E0B" }} />
            </div>
          </div>
        );
      })}
      <div className="flex flex-wrap gap-x-4 gap-y-1 pt-1">
        {legend.map((l) => (
          <span key={l.label} className="flex items-center gap-1.5 text-[11px] text-[#5F6878]">
            <span className="h-2 w-2 rounded-full" style={{ background: l.color }} />
            {l.label}
          </span>
        ))}
      </div>
    </div>
  );
}

const CAPTAIN_STATE: Record<string, { label: string; cls: string }> = {
  on_job: { label: "On A Job", cls: "bg-[#FFF4CD] text-[#0E1A33]" },
  available: { label: "Free", cls: "bg-[#E7F6EC] text-[#15803D]" },
  not_checked_in: { label: "Not Checked In", cls: "bg-[#F3F4F6] text-[#5F6878]" },
  checked_out: { label: "Checked Out", cls: "bg-[#F3F4F6] text-[#5F6878]" },
  on_leave: { label: "On Leave", cls: "bg-[#FFF6E0] text-[#B45309]" },
};

function CaptainList({ captains }: { captains: ManagerDashboard["captains"] }) {
  if (!captains.items.length) {
    return (
      <p className="text-sm text-[#5F6878]">
        No captains on this center yet.{" "}
        <Link to="/manager/captains" className="font-semibold text-[#0E1A33] underline underline-offset-2">
          Add One
        </Link>
      </p>
    );
  }
  return (
    <ul className="max-h-[340px] divide-y divide-[#EEF2F7] overflow-y-auto">
      {captains.items.map((c) => {
        const st = CAPTAIN_STATE[c.state] || CAPTAIN_STATE.not_checked_in;
        return (
          <li key={c.id} className="flex items-center gap-3 py-2.5 first:pt-0">
            {c.photo_url ? (
              <img src={c.photo_url} alt="" className="h-9 w-9 shrink-0 rounded-full object-cover" />
            ) : (
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[#EEF3FA] text-sm font-bold text-[#0E1A33]">
                {c.name.charAt(0).toUpperCase()}
              </span>
            )}
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm font-semibold text-[#0E1A33]">{c.name}</span>
              <span className="block truncate text-xs text-[#5F6878]">
                {c.current_booking ? `Now: ${c.current_booking} · ` : ""}
                {c.done_today}/{c.jobs_today} jobs done today
              </span>
            </span>
            <span className={`shrink-0 rounded-full px-2.5 py-1 text-[11px] font-semibold ${st.cls}`}>{st.label}</span>
          </li>
        );
      })}
    </ul>
  );
}

function QualityStrip({ q }: { q: NonNullable<ManagerDashboard["quality"]> }) {
  const items = [
    { label: "Customer Rating", value: q.avg_rating != null ? `${q.avg_rating}★` : "—", to: "/manager/reviews" },
    { label: "On-Time Starts", value: q.on_time_pct != null ? `${q.on_time_pct}%` : "—" },
    { label: "Average Travel", value: q.avg_travel_minutes != null ? `${q.avg_travel_minutes} min` : "—" },
    { label: "Average Wash Time", value: q.avg_service_minutes != null ? `${q.avg_service_minutes} min` : "—" },
    { label: "Complaints", value: String(q.complaints) },
  ];
  return (
    <dl className="grid grid-cols-2 gap-x-6 gap-y-4 p-1 sm:grid-cols-5">
      {items.map((d) => (
        <div key={d.label}>
          <dt className="text-xs text-[#5F6878]">{d.label}</dt>
          <dd className="font-mono-num mt-0.5 text-lg font-bold text-[#0E1A33]">
            {d.to ? (
              <Link to={d.to} className="underline-offset-2 hover:underline">
                {d.value}
              </Link>
            ) : (
              d.value
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}
