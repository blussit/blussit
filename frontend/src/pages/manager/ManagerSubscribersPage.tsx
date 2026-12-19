import { PlanDiscountLine } from "../../components/shared/PlanDiscountLine";
import { useMemo, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { AlarmClock, BadgeCheck, CalendarPlus, CircleOff, CreditCard, Gauge, Gift, Phone, Search } from "lucide-react";
import { subscriptionApi, type CenterSubscriptionRow as BaseRow } from "../../api/engagement";
import type { StaffPassExtras } from "../../api/customPlans";
import { ExtendPassDialog, extensionLine, type ExtendTarget } from "../../components/society/PassExtension";
import { useAuth } from "../../context/AuthContext";
import { Badge, Button, Card, EmptyState, ErrorState, Input, PageLoader } from "../../components/ui";
import { CustomerDetailDrawer } from "../../components/shared/CustomerDetailDrawer";
import { normalisePhoneSearch, Pager, useDebouncedValue } from "../../components/shared/ListControls";
import { PlanUsageModal } from "../../components/shared/PlanUsageModal";
import { format } from "../../lib/date";
import { carAndService, toTitle } from "../../lib/titleCase";

type Filter = "all" | "active" | "expiring" | "expired";
type CenterSubscriptionRow = BaseRow & StaffPassExtras;
const PAGE_SIZE = 24;

const FILTER_EMPTY: Record<Filter, string> = {
  all: "No customer of this center holds a plan yet — sell one from \"Sell A Plan\", or pitch a plan at the door.",
  active: "No active plans right now.",
  expiring: "Nothing expires in the next 14 days.",
  expired: "No expired plans.",
};

/** What to show for the price — always what was actually CHARGED, never
 *  just the plan's list price (a discounted manager sale showing the full
 *  list price here is exactly the kind of gap that makes the register not
 *  match what the screen says). No `?? purchased_price` fallback here on
 *  purpose — the backend (center_overview) already backfills amount_paid
 *  for a genuine self-serve purchase; leaving it out here too means a
 *  TRUE free grant (amount_paid genuinely absent) reads as "—", never as
 *  if the full list price had been paid. */
function paidText(r: CenterSubscriptionRow): string {
  const paid = r.amount_paid;
  if (paid == null) return "";
  if (r.discount_amount) return `₹${paid} (was ₹${paid + r.discount_amount})`;
  return `₹${paid}`;
}

export default function ManagerSubscribersPage() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const centerId = user?.service_center_id || "";
  const [filter, setFilter] = useState<Filter>("all");
  const [planFilter, setPlanFilter] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [usageSubscriptionId, setUsageSubscriptionId] = useState<string | null>(null);
  const [customerId, setCustomerId] = useState<string | null>(null);
  const [extendFor, setExtendFor] = useState<ExtendTarget | null>(null);
  const [page, setPage] = useState(1);
  const debouncedSearch = useDebouncedValue(normalisePhoneSearch(search), 300);

  // KPI tiles and the plan breakdown cover every plan; the list below is
  // one server-filtered page.
  const { data, isLoading, isFetching, isError, refetch } = useQuery({
    queryKey: ["center-subscription-overview", centerId, filter, planFilter, debouncedSearch, page],
    queryFn: () =>
      subscriptionApi.centerOverview(centerId, {
        page,
        page_size: PAGE_SIZE,
        status: filter === "all" ? "" : filter,
        plan_id: planFilter || undefined,
        search: debouncedSearch || undefined,
      }),
    enabled: !!centerId,
    placeholderData: keepPreviousData,
  });

  const rows = (data?.rows || []) as CenterSubscriptionRow[];
  const planIdByName = useMemo(() => new Map((data?.plans || []).map((p) => [p.plan_name, p.plan_id])), [data]);

  if (!centerId) {
    return (
      <EmptyState
        icon={Gauge}
        title="No Service Center Linked"
        description="Your manager account isn't linked to a service center yet — ask an admin to assign one, then plans held by this center's customers show up here."
      />
    );
  }

  const kpis = data?.kpis;
  const tiles: { key: Filter; label: string; value: number | string; icon: typeof Gift; accent?: string }[] = [
    { key: "all", label: "Plans Held", value: kpis?.total ?? "—", icon: Gift },
    { key: "active", label: "Active", value: kpis?.active ?? "—", icon: BadgeCheck, accent: "text-green-600" },
    { key: "expiring", label: "Expiring In 14 Days", value: kpis?.expiring_soon ?? "—", icon: AlarmClock, accent: "text-amber-600" },
    { key: "expired", label: "Expired", value: kpis?.expired ?? "—", icon: CircleOff, accent: "text-gray-400" },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Subscriptions</h1>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">
            Every plan held by a customer this center serves — who's covered, what they bought, and who to call before it lapses.
          </p>
        </div>
        <Button onClick={() => navigate("/manager/sell-plan")}>
          <CreditCard className="h-4 w-4" /> Sell A Plan
        </Button>
      </div>

      {/* Clickable KPI tiles — each one IS the filter for the list below. */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {tiles.map((t) => (
          <button
            key={t.key}
            onClick={() => {
              setFilter(t.key);
              setPage(1);
            }}
            className={`rounded-2xl border bg-white p-4 text-left transition-colors ${
              filter === t.key ? "border-2 border-[#0A66F0] bg-[#E8F0FE]" : "border-gray-100 hover:border-gray-300"
            }`}
          >
            <t.icon className={`h-4 w-4 ${t.accent || "text-[var(--color-text-secondary)]"}`} />
            <p className="mt-2 font-mono-num text-2xl font-bold text-[var(--color-text-primary)]">{t.value}</p>
            <p className="mt-0.5 text-xs text-[var(--color-text-secondary)]">{t.label}</p>
          </button>
        ))}
      </div>

      {/* Which plan types are actually selling here. */}
      {!!data?.plan_breakdown.length && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-semibold text-[var(--color-text-secondary)]">Active By Plan:</span>
          {data.plan_breakdown.map((p) => {
            const planId = planIdByName.get(p.plan_name);
            return (
              <button
                key={p.plan_name}
                disabled={!planId}
                onClick={() => {
                  setPlanFilter((prev) => (prev === planId ? null : planId || null));
                  setPage(1);
                }}
                className={`rounded-full border px-3 py-1 text-xs font-medium disabled:cursor-default ${
                  planId && planFilter === planId ? "border-2 border-[#0A66F0] bg-[#E8F0FE]" : "border-gray-200 text-[var(--color-text-secondary)] hover:border-gray-300"
                }`}
              >
                {toTitle(p.plan_name)} · {p.active_count}
              </button>
            );
          })}
        </div>
      )}

      <div className="relative max-w-sm">
        <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400" />
        <Input
          className="pl-10"
          placeholder="Search name, phone, or plan…"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setPage(1);
          }}
        />
      </div>

      {isLoading ? (
        <PageLoader />
      ) : isError && !data ? (
        <ErrorState message="Couldn't load subscriptions." onRetry={() => void refetch()} busy={isFetching} />
      ) : !rows.length ? (
        <EmptyState icon={Gift} title="Nothing Here" description={FILTER_EMPTY[filter]} />
      ) : (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
          {rows.map((r) => {
            const expiringSoon = r.status === "active" && r.days_left != null && r.days_left <= 14;
            const usedCount =
              r.total_service_count != null && r.remaining_service_count != null ? r.total_service_count - r.remaining_service_count : null;
            const pct =
              r.total_service_count && r.remaining_service_count != null
                ? Math.round((r.remaining_service_count / r.total_service_count) * 100)
                : null;
            return (
              <Card
                key={r.subscription_id}
                onClick={() => setUsageSubscriptionId(r.subscription_id)}
                className={`cursor-pointer p-4 transition-shadow hover:shadow-[var(--shadow-lifted)] ${expiringSoon ? "border-amber-200" : ""}`}
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0">
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        setCustomerId(r.customer_id);
                      }}
                      className="block max-w-full truncate text-left font-semibold text-[#0E1A33] underline decoration-[#C9D6EA] decoration-2 underline-offset-2 hover:decoration-[#0A66F0]"
                      title="Bookings and plans for this customer"
                    >
                      {r.customer_name}
                    </button>
                    <p className="mt-0.5 text-sm font-medium text-[#0E1A33]">
                      {toTitle(r.plan_name)}
                      {carAndService(r.vehicle_type_name, r.service_name) ? ` · ${carAndService(r.vehicle_type_name, r.service_name)}` : ""}
                    </p>
                    {paidText(r) && <p className="mt-0.5 text-xs text-[var(--color-text-secondary)]">{paidText(r)}</p>}
                    <PlanDiscountLine
                      list_price={r.list_price ?? r.purchased_price}
                      paid={r.amount_paid}
                      tier_discount={r.tier_discount_share}
                      extra_discount={r.extra_discount_share}
                      extra_percent={r.extra_discount_percent}
                      by_name={r.discount_by_name}
                      by_role={r.discount_by_role}
                    />
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    {r.status && (
                      <Badge tone={r.status === "active" ? "success" : r.status === "expired" ? "warning" : "neutral"}>{toTitle(r.status)}</Badge>
                    )}
                    {r.customer_phone && (
                      <a
                        href={`tel:${r.customer_phone}`}
                        onClick={(e) => e.stopPropagation()}
                        className="flex h-8 w-8 items-center justify-center rounded-full border border-gray-200 text-[var(--color-text-secondary)] hover:border-[#0A66F0] hover:text-[#0A66F0]"
                        title={`Call ${r.customer_name}`}
                      >
                        <Phone className="h-3.5 w-3.5" />
                      </a>
                    )}
                  </div>
                </div>

                {r.registration_number && <p className="mt-1 font-mono-num text-xs text-[var(--color-text-secondary)]">{r.registration_number}</p>}
                {(r.extension_days ?? 0) > 0 && (
                  <p className="mt-2 text-xs text-[#0E1A33]" data-testid="pass-extension-line">
                    <span className="font-semibold">{extensionLine(r.extension_days, r.extended_until)}</span>
                    {r.extensions?.length ? ` · last by ${r.extensions[r.extensions.length - 1].by_name || "staff"}` : ""}
                  </p>
                )}
                {r.can_extend && (
                  <Button
                    size="sm"
                    variant="outline"
                    className="mt-2 min-h-11 sm:min-h-0"
                    onClick={(e) => {
                      e.stopPropagation();
                      setExtendFor({
                        societyId: r.society_id,
                        subscriptionId: r.subscription_id,
                        plate: r.registration_number || carAndService(r.vehicle_type_name, r.service_name) || "This pass",
                        planName: toTitle(r.plan_name),
                        remaining: r.remaining_service_count ?? 0,
                        endDate: r.end_date,
                        daysUsed: r.extension_days ?? 0,
                        daysLeft: r.extension_days_left ?? 10 - (r.extension_days ?? 0),
                        extensions: r.extensions,
                      });
                    }}
                  >
                    <CalendarPlus className="h-3.5 w-3.5" /> Extend Pass
                  </Button>
                )}
                {pct != null && (
                  <div className="mt-3">
                    <div className="flex items-center justify-between text-xs text-[var(--color-text-secondary)]">
                      <span>
                        {r.remaining_service_count}/{r.total_service_count} washes left
                        {usedCount != null && usedCount > 0 ? ` · ${usedCount} used` : ""}
                      </span>
                      {r.end_date && (
                        <span className={expiringSoon ? "font-semibold text-amber-600" : ""}>
                          {r.status === "active" && r.days_left != null
                            ? r.days_left <= 0
                              ? "expires today"
                              : `${r.days_left} day${r.days_left === 1 ? "" : "s"} left`
                            : `ended ${format(r.end_date)}`}
                        </span>
                      )}
                    </div>
                    <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-gray-100">
                      <div
                        className={`h-full rounded-full ${expiringSoon ? "bg-amber-400" : "bg-[#0A66F0]"}`}
                        style={{ width: `${Math.max(pct, 4)}%` }}
                      />
                    </div>
                  </div>
                )}
              </Card>
            );
          })}
        </div>
      )}

      {data?.meta && <Pager page={page} totalPages={data.meta.total_pages} total={data.meta.total} onPage={setPage} busy={isFetching} />}

      <PlanUsageModal subscriptionId={usageSubscriptionId} onClose={() => setUsageSubscriptionId(null)} />
      <CustomerDetailDrawer customerId={customerId} onClose={() => setCustomerId(null)} />
      <ExtendPassDialog target={extendFor} onClose={() => setExtendFor(null)} />
    </div>
  );
}
