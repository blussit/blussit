import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import { ArrowRight, Building2, CalendarClock, Gift, RefreshCw, RotateCcw, Sun } from "lucide-react";
import { subscriptionApi } from "../../api/engagement";
import { vehicleTypeApi, planServicesQuery } from "../../api/catalog";
import { vehicleApi } from "../../api/profile";
import { Badge, Button, Card, EmptyState, ErrorState, Modal, Skeleton } from "../../components/ui";
import { usePassPurchase } from "../../components/customer/usePassPurchase";
import { PassStatusBadge } from "../../components/customer/PassStatusBadge";
import { CustomPlanEnquiryModal } from "../../components/shared/CustomPlanEnquiryModal";
import { useAuth } from "../../context/AuthContext";
import { useConfirm } from "../../context/ConfirmContext";
import { getErrorMessage } from "../../lib/api-client";
import { format } from "../../lib/date";
import { passHeadlinePrice, passPriceFor } from "../../lib/passPricing";
import { useSocietyEnabled } from "../../hooks/useFeatures";
import { buyAgainCandidates, isCustomPlanPass, isSocietyPass, passPlanName, passState, societyPassPath } from "../../lib/passState";
import { customPlansMeApi, MY_CUSTOM_PLANS_QUERY_KEY } from "../../api/customPlansMe";
import { arrangeCustomPlans, CustomPlanCard } from "../../components/customer/CustomPlanCard";
import { lastBookingDay, lastBookingDayText } from "../../components/customer/passDates";
import { carFromPass, isCarBoundPass, PlanWashSheet } from "../../components/customer/PlanWashSheet";
import { NextPremiumWash } from "../../components/society/schedule/ResidentScheduleCard";
import type { UserSubscription } from "../../types";
import { VehicleIcon } from "../../components/shared/VehicleIcon";
import { titleCase } from "../../components/public/landing/shared";
import { useVehicleTypeNames } from "../../lib/vehicleTypeNames";

const PAST_SHOWN = 4;

/**
 * Monthly passes (founder model): a pass belongs to ONE vehicle type and
 * covers ONE service. Running passes sit on top with their actions; ended
 * ones below with "Buy again" (the same choices, prefilled). Anything that
 * doesn't fit — a fleet, a different rhythm — goes through the custom
 * enquiry at the bottom rather than dead-ending.
 */
// A quarterly pass costs ₹X per quarter, not per month — label by its cycle.
const CYCLE_PRICE: Record<string, string> = { monthly: "month", quarterly: "3 months", yearly: "year" };
const CYCLE_WASHES: Record<string, string> = { monthly: "a month", quarterly: "every 3 months", yearly: "a year" };
function washesPerCycle(plan: { total_service_count: number; billing_cycle?: string }): string {
  const n = plan.total_service_count;
  return `${n} wash${n === 1 ? "" : "es"} ${CYCLE_WASHES[plan.billing_cycle || "monthly"] ?? "a month"}`;
}

export default function SubscriptionsPage() {
  // The society hub is hidden while Society Features are off — the pass itself still books normally.
  const societyOn = useSocietyEnabled();
  const passSocietyPath = (sub: Parameters<typeof societyPassPath>[0]) => (societyOn ? societyPassPath(sub) : null);
  const navigate = useNavigate();
  const { user } = useAuth();
  const confirm = useConfirm();
  const queryClient = useQueryClient();
  const purchase = usePassPurchase();

  const {
    data: plans,
    isLoading: plansLoading,
    isError: plansFailed,
    isFetching: plansFetching,
    refetch: refetchPlans,
  } = useQuery({ queryKey: ["public-plans"], queryFn: () => subscriptionApi.plans(true) });
  const {
    data: mySubs,
    isLoading: subsLoading,
    isError: subsFailed,
    refetch: refetchSubs,
  } = useQuery({ queryKey: ["my-subscriptions"], queryFn: subscriptionApi.mySubscriptions });
  const { data: servicesData } = useQuery(planServicesQuery());
  const { data: vehicleTypes } = useQuery({ queryKey: ["vehicle-types"], queryFn: () => vehicleTypeApi.list() });
  const services = servicesData?.data || [];
  const serviceName = (id?: string | null) => titleCase(services.find((s) => s.id === id)?.name);
  // Customers see a removed type's own name, else "Removed Car Type" (never the tag).
  const { name: lookupTypeName } = useVehicleTypeNames();
  const typeNameOf = (id?: string | null) => (id ? titleCase((vehicleTypes || []).find((t) => t.id === id)?.name) || lookupTypeName(id) : "");
  const hasSociety = (mySubs || []).some(isSocietyPass);
  const { data: myVehicles } = useQuery({ queryKey: ["vehicles"], queryFn: vehicleApi.list, enabled: hasSociety });
  const plateOf = (id?: string | null) => (myVehicles || []).find((v) => v.id === id)?.registration_number || "";

  const [upgradingSub, setUpgradingSub] = useState<{ id: string; planId: string; serviceId?: string | null; vehicleType?: string | null } | null>(null);
  const [upgradeError, setUpgradeError] = useState("");
  const [enquiryOpen, setEnquiryOpen] = useState(false);
  const [showAllPast, setShowAllPast] = useState(false);
  // A pass bought for one car books through the car-bound sheet (the server
  // never auto-applies it to a by-type booking). ?book=<id> opens it.
  const [planWashSub, setPlanWashSub] = useState<UserSubscription | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const bookParam = searchParams.get("book");
  useEffect(() => {
    if (!bookParam || !mySubs) return;
    const sub = mySubs.find((s) => s.id === bookParam);
    if (sub && isCarBoundPass(sub) && passState(sub) === "active") setPlanWashSub(sub);
    const next = new URLSearchParams(searchParams);
    next.delete("book");
    setSearchParams(next, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bookParam, mySubs]);
  // /plans/monthly sends buyers here with ?plan=<id>&type=<vehicle type id>:
  // open that plan's purchase sheet with the car type already picked.
  const planParam = searchParams.get("plan");
  const typeParam = searchParams.get("type");
  useEffect(() => {
    if (!planParam || !plans) return;
    const plan = plans.find((p) => p.id === planParam);
    const next = new URLSearchParams(searchParams);
    next.delete("plan");
    next.delete("type");
    setSearchParams(next, { replace: true });
    if (plan) purchase.start(plan, typeParam ? { vehicleType: typeParam } : null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [planParam, plans]);
  // A pass action (cancel, auto-pay off) that failed — shown on that pass's card.
  const [passError, setPassError] = useState<{ id: string; text: string } | null>(null);

  const invalidateSubs = () => queryClient.invalidateQueries({ queryKey: ["my-subscriptions"] });

  const cancelMutation = useMutation({
    mutationFn: subscriptionApi.cancel,
    onMutate: () => setPassError(null),
    onSuccess: invalidateSubs,
    onError: (err, id) => setPassError({ id, text: getErrorMessage(err) }),
  });
  const autoPayOffMutation = useMutation({
    mutationFn: (id: string) => subscriptionApi.setAutoPay(id, false),
    onMutate: () => setPassError(null),
    onSuccess: invalidateSubs,
    onError: (err, id) => setPassError({ id, text: getErrorMessage(err) }),
  });
  const upgradeMutation = useMutation({
    mutationFn: (newPlanId: string) => subscriptionApi.upgrade(upgradingSub!.id, newPlanId),
    onSuccess: () => {
      invalidateSubs();
      setUpgradingSub(null);
      setUpgradeError("");
    },
    onError: (err) => setUpgradeError(getErrorMessage(err)),
  });

  /** Plans this one can move to that are actually on sale right now (the
   *  list holds active plans only) — a stale id alone never offers "Upgrade". */
  const upgradeTargetsFor = (planId: string) => {
    const ids = plans?.find((cp) => cp.id === planId)?.upgrade_to_plan_ids || [];
    return (plans || []).filter((p) => p.id !== planId && p.is_active !== false && ids.includes(p.id));
  };
  const upgradeTargets = upgradingSub ? upgradeTargetsFor(upgradingSub.planId) : [];
  // The server refuses a move to a plan that costs more for this car + wash
  // ("buy it once your current plan ends") — don't offer one as an upgrade.
  const costsMore = (targetId: string): boolean => {
    if (!upgradingSub) return false;
    const current = plans?.find((p) => p.id === upgradingSub.planId);
    const target = plans?.find((p) => p.id === targetId);
    const service = services.find((s) => s.id === upgradingSub.serviceId);
    if (!current || !target || !service || !upgradingSub.vehicleType) return false;
    return passPriceFor(target, service, upgradingSub.vehicleType) > passPriceFor(current, service, upgradingSub.vehicleType);
  };

  // Custom-plan passes are shown per cart (one card for all its cars) from
  // GET /subscriptions/custom-plans/my — never as single passes here.
  const subs = (mySubs || []).filter((s) => !isCustomPlanPass(s));
  const hasCustomPasses = (mySubs || []).some(isCustomPlanPass);
  const customQuery = useQuery({ queryKey: MY_CUSTOM_PLANS_QUERY_KEY, queryFn: customPlansMeApi.my, staleTime: 30_000 });
  const carts = customQuery.data || [];
  // Each live plan carries its upcoming renewal; ended / refunded ones are Past.
  const { live: liveCarts, past: endedCarts } = arrangeCustomPlans(carts);
  const running = subs.filter((s) => passState(s) !== "ended");
  // Society cars are shown together, one card per society (they share one
  // plan, one page and one manager); every other pass keeps its own card.
  const runningPasses = running.filter((s) => !isSocietyPass(s));
  const societyGroups = Array.from(
    running.filter(isSocietyPass).reduce((m, s) => m.set(s.society_id as string, [...(m.get(s.society_id as string) || []), s]), new Map<string, UserSubscription[]>()).values(),
  );
  const past = subs
    .filter((s) => passState(s) === "ended")
    .sort((a, b) => new Date(b.end_date).getTime() - new Date(a.end_date).getTime());
  const rebuyable = new Set(buyAgainCandidates(subs).map((s) => s.id));

  const coversLine = (sub: UserSubscription) => [typeNameOf(sub.vehicle_type), serviceName(sub.service_id)].filter(Boolean).join(" · ");

  const buyAgain = (sub: UserSubscription) => {
    const plan = plans?.find((p) => p.id === sub.plan_id);
    if (!plan) return;
    purchase.start(plan, { vehicleType: sub.vehicle_type, serviceId: sub.service_id, autoPay: true });
  };

  /** One card per society: its cars, premium washes left, next premium
   *  wash, and the way in (the Society tab). Daily washes simply run. */
  const renderSocietyGroup = (cars: UserSubscription[]) => {
    const first = cars[0];
    const path = cars.map(passSocietyPath).find(Boolean) || null;
    const paused = cars.every((c) => passState(c) === "paused");
    // The latest last booking day across the society's cars.
    const latest = [...cars].sort((a, b) => String(a.last_bookable_day || a.end_date).localeCompare(String(b.last_bookable_day || b.end_date))).slice(-1)[0];
    return (
      <Card key={`society-${first.society_id}`} className="p-5" data-testid="society-plan-card">
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[#E8F0FE] text-[#0A66F0]">
              <Building2 className="h-5 w-5" />
            </span>
            <div className="min-w-0">
              <h3 className="font-display font-bold leading-tight text-[#0E1A33]">{titleCase(first.society_name) || "Your Society"}</h3>
              <p className="mt-0.5 text-xs font-semibold text-[#0A66F0]">Society Plan · {titleCase(passPlanName(first, plans))}</p>
            </div>
          </div>
          {paused ? <Badge tone="warning">Paused</Badge> : <Badge tone="success">Active</Badge>}
        </div>

        <p className="mt-4 flex items-center gap-1.5 text-xs text-gray-600">
          <Sun className="h-3.5 w-3.5 text-[#0A66F0]" /> Daily Wash Every Morning · {lastBookingDayText(latest)}
        </p>

        <ul className="mt-3 space-y-2">
          {cars.map((c) => {
            const left = c.remaining_service_count ?? 0;
            return (
              <li key={c.id} className="rounded-xl bg-[#F7F9FC] p-3">
                <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                  <span className="flex min-w-0 items-center gap-2">
                    <VehicleIcon vehicleTypeId={c.vehicle_type} className="h-4 w-4 shrink-0 text-[#5F6878]" />
                    <span className="min-w-0 text-sm font-semibold text-[#0E1A33]">
                      {[plateOf(c.vehicle_id), typeNameOf(c.vehicle_type)].filter(Boolean).join(" · ") || "Car"}
                    </span>
                  </span>
                  <span className="shrink-0 text-xs text-gray-600">
                    <b className="font-mono-num text-sm text-[#0E1A33]">{left}</b> of {c.total_service_count} {serviceName(c.service_id) || "premium washes"} left
                  </span>
                </div>
                {passState(c) === "active" && <NextPremiumWash subscriptionId={c.id} className="mt-1.5" />}
                {c.in_extension && c.last_bookable_day && left > 0 && (
                  <p className="mt-1.5 text-xs font-semibold text-[#0A66F0]" data-testid="plan-extension-note">
                    {lastBookingDayText(c)} · Extended
                  </p>
                )}
              </li>
            );
          })}
        </ul>

        {path ? (
          <Button variant="info" size="sm" className="mt-4" onClick={() => navigate(path)}>
            Open My Society <ArrowRight className="h-4 w-4" />
          </Button>
        ) : (
          <p className="mt-4 text-xs text-gray-500">Your society manager books and renews this plan.</p>
        )}
      </Card>
    );
  };

  const renderRunning = (sub: UserSubscription) => {
    const plan = plans?.find((p) => p.id === sub.plan_id);
    const state = passState(sub);
    const isActive = state === "active";
    // A society pass is run by the society manager: no upgrade, auto-pay or
    // cancel here — it books (a day ahead) and renews on its society page.
    const society = isSocietyPass(sub);
    const societyPath = society ? passSocietyPath(sub) : null;
    const canUpgrade = !society && isActive && !!plan && upgradeTargetsFor(plan.id).length > 0;
    const left = sub.remaining_service_count ?? 0;
    const pct = sub.total_service_count ? Math.round((left / sub.total_service_count) * 100) : 0;
    const covers = coversLine(sub);
    return (
      <Card key={sub.id} className="p-5">
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[#EEF3FA] text-[#0E1A33]">
              <VehicleIcon vehicleTypeId={sub.vehicle_type} className="h-5 w-5" />
            </span>
            <div className="min-w-0">
              <h3 className="truncate font-display font-bold text-[#0E1A33]">{titleCase(passPlanName(sub, plans))}</h3>
              {society && (
                <p className="truncate text-xs font-semibold text-[#0A66F0]">Society Plan{sub.society_name ? ` · ${sub.society_name}` : ""}</p>
              )}
              {covers && <p className="truncate text-xs text-gray-500">{covers}</p>}
            </div>
          </div>
          <PassStatusBadge sub={sub} />
        </div>

        <p className="mt-4 text-sm text-gray-600">
          <span className="font-mono-num text-lg font-bold text-[#0E1A33]">{left}</span> of {sub.total_service_count} {society ? serviceName(sub.service_id) || "premium washes" : "washes"} left
        </p>
        <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-[#EEF3FA]">
          <div className="h-full rounded-full bg-[#0A66F0]" style={{ width: `${pct}%` }} />
        </div>

        <p className="mt-2.5 flex items-center gap-1.5 text-xs text-gray-500">
          {sub.auto_renew ? <RefreshCw className="h-3.5 w-3.5" /> : <CalendarClock className="h-3.5 w-3.5" />}
          {society
            ? state === "used_up"
              ? `Premium washes used · daily washes till ${lastBookingDay(sub)}`
              : `${lastBookingDayText(sub)} · book a day ahead, renew on your society page`
            : state === "renewing"
            ? "Your next month starts once the auto-pay charge goes through."
            : state === "used_up"
              ? sub.auto_renew
                ? `All washes used · renews ${format(sub.end_date)}`
                : `All washes used · ${lastBookingDayText(sub)}`
              : sub.auto_renew
                ? `Renews ${format(sub.end_date)}`
                : lastBookingDayText(sub)}
        </p>

        {society && isActive && <NextPremiumWash subscriptionId={sub.id} className="mt-2" />}
        {state !== "paused" && society && (
          <div className="mt-4 flex flex-wrap gap-2">
            {societyPath ? (
              <Button variant={isActive ? "info" : "outline"} size="sm" onClick={() => navigate(societyPath)}>
                {isActive ? "Book Now" : "Society Page"}
              </Button>
            ) : isActive ? (
              // Society link switched off: the pass still books here (a day ahead, checked by the server).
              <Button variant="info" size="sm" className="btn-gold !text-[#0E1A33]" onClick={() => navigate(`/app/book?subscription=${sub.id}`)}>
                Book Now
              </Button>
            ) : (
              <p className="text-xs text-gray-500">Your society manager renews this plan.</p>
            )}
          </div>
        )}
        {state !== "paused" && !society && (
          <div className="mt-4 flex flex-wrap gap-2">
            {isActive && (
              <Button variant="info" size="sm" className="btn-gold !text-[#0E1A33]" onClick={() => (isCarBoundPass(sub) ? setPlanWashSub(sub) : navigate(`/app/book?subscription=${sub.id}`))}>
                Book Now
              </Button>
            )}
            {canUpgrade && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  setUpgradeError("");
                  setUpgradingSub({ id: sub.id, planId: sub.plan_id, serviceId: sub.service_id, vehicleType: sub.vehicle_type });
                }}
              >
                Upgrade
              </Button>
            )}
            {sub.auto_renew && (
              <Button
                size="sm"
                variant="ghost"
                isLoading={autoPayOffMutation.isPending && autoPayOffMutation.variables === sub.id}
                onClick={async () => {
                  if (
                    await confirm({
                      title: "Turn Off Auto-Pay?",
                      message: left > 0
                        ? `Your ${left} remaining wash${left === 1 ? "" : "es"} stay usable — Last Booking Day: ${lastBookingDay(sub)}. It just won't renew after that.`
                        : state === "renewing"
                          ? "It won't renew again."
                          : `It won't renew on ${format(sub.end_date)}.`,
                    })
                  )
                    autoPayOffMutation.mutate(sub.id);
                }}
              >
                Turn Off Auto-Pay
              </Button>
            )}
            {isActive && (
              <Button
                size="sm"
                variant="ghost"
                isLoading={cancelMutation.isPending && cancelMutation.variables === sub.id}
                disabled={cancelMutation.isPending}
                onClick={async () => {
                  if (
                    await confirm({
                      title: "Cancel This Pass?",
                      message: `${left} unused wash${left === 1 ? "" : "es"} will be lost${sub.auto_renew ? ", and auto-pay stops immediately" : ""} — this can't be undone.`,
                      tone: "danger",
                      confirmLabel: "Cancel Pass",
                      cancelLabel: "Keep Pass",
                    })
                  )
                    cancelMutation.mutate(sub.id);
                }}
              >
                Cancel Pass
              </Button>
            )}
          </div>
        )}
        {passError?.id === sub.id && <p className="mt-2 text-sm text-[var(--color-error)]">{passError.text}</p>}
      </Card>
    );
  };

  const endedLine = (sub: UserSubscription) => {
    if (sub.effective_status === "cancelled") return "Cancelled";
    if (new Date(sub.end_date).getTime() > Date.now()) return `All ${sub.total_service_count} washes used`;
    return `Ended ${lastBookingDay(sub)}`;
  };

  const renderPast = (sub: UserSubscription) => {
    const covers = coversLine(sub);
    const canBuy = rebuyable.has(sub.id) && !!plans?.some((p) => p.id === sub.plan_id);
    return (
      <div key={sub.id} className="flex items-center gap-3 rounded-2xl border border-[#E4E9F1] bg-white px-4 py-3.5">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[#EEF3FA] text-gray-500">
          <VehicleIcon vehicleTypeId={sub.vehicle_type} className="h-4 w-4" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold text-[#0E1A33]">{titleCase(passPlanName(sub, plans))}</p>
          {covers && <p className="truncate text-xs text-gray-500">{covers}</p>}
          <p className="truncate text-xs text-gray-400">{endedLine(sub)}</p>
        </div>
        {canBuy ? (
          <Button variant="info" size="sm" className="shrink-0" disabled={purchase.purchaseHeld} onClick={() => buyAgain(sub)}>
            <RotateCcw className="h-3.5 w-3.5" /> Buy Again
          </Button>
        ) : (
          <PassStatusBadge sub={sub} />
        )}
      </div>
    );
  };

  const pastShown = showAllPast ? past : past.slice(0, PAST_SHOWN);

  return (
    <div className="space-y-8">
      <h1 className="font-display text-[22px] font-bold text-[#0E1A33] lg:text-[26px]">My Plans</h1>

      {purchase.note && (
        <Card className="flex items-start justify-between gap-3 p-4">
          <p className="text-sm text-gray-700">{purchase.note}</p>
          {!purchase.isPaying && (
            <Button size="sm" variant="ghost" onClick={purchase.clearNote}>
              Dismiss
            </Button>
          )}
        </Card>
      )}

      <div>
        <h2 className="mb-4 font-semibold text-[#0E1A33]">Your Passes</h2>
        {subsLoading ? (
          <Skeleton className="h-36" />
        ) : subsFailed && !mySubs ? (
          <Card className="p-6 text-center">
            <p className="text-sm text-[#5F6878]">Couldn't load your passes.</p>
            <Button variant="outline" size="sm" className="mt-3" onClick={() => void refetchSubs()}>
              Try Again
            </Button>
          </Card>
        ) : !subs.length && !carts.length && !hasCustomPasses ? (
          <EmptyState icon={Gift} title="No Passes Yet" description="Pick one below." />
        ) : !running.length && !liveCarts.length ? (
          <p className="text-sm text-gray-500">No active pass right now.</p>
        ) : (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            {liveCarts.map(({ cart, renewal }) => (
              <CustomPlanCard key={cart.id} cart={cart} renewal={renewal} />
            ))}
            {societyGroups.map(renderSocietyGroup)}
            {runningPasses.map(renderRunning)}
          </div>
        )}
        {customQuery.isError && (hasCustomPasses || !mySubs) && (
          <p className="mt-3 text-sm text-[#5F6878]">
            Couldn't load your custom plan.{" "}
            <button type="button" onClick={() => void customQuery.refetch()} className="font-semibold text-[#0A66F0] underline underline-offset-2">
              Try Again
            </button>
          </p>
        )}
      </div>

      {(past.length > 0 || endedCarts.length > 0) && (
        <div>
          <h2 className="mb-4 font-semibold text-[#0E1A33]">Past Passes</h2>
          {endedCarts.length > 0 && (
            <div className="mb-2.5 grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {endedCarts.map((cart) => (
                <CustomPlanCard key={cart.id} cart={cart} />
              ))}
            </div>
          )}
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">{pastShown.map(renderPast)}</div>
          {past.length > PAST_SHOWN && (
            <button type="button" onClick={() => setShowAllPast((v) => !v)} className="mt-3 text-sm font-medium text-gray-600 hover:text-[#0E1A33]">
              {showAllPast ? "Show Less" : `Show All ${past.length}`}
            </button>
          )}
        </div>
      )}

      <div>
        <h2 className="mb-4 font-semibold text-[#0E1A33]">Get A Pass</h2>
        {plansLoading ? (
          <div className="grid gap-4 sm:grid-cols-2" aria-busy="true">
            <Skeleton className="h-56" />
            <Skeleton className="h-56" />
          </div>
        ) : plansFailed && !plans ? (
          <ErrorState message="Couldn't load the passes on sale." busy={plansFetching} onRetry={() => void refetchPlans()} />
        ) : (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <Card className="flex flex-col justify-between p-5">
              <div>
                <h3 className="font-display font-bold text-[#0E1A33]">Build Your Plan</h3>
                <p className="mt-1 text-sm text-gray-600">Pick your washes and how many. More washes, bigger discount.</p>
              </div>
              <Button variant="info" className="mt-4 w-full" onClick={() => navigate("/app/plans/build")}>
                Build Your Plan
              </Button>
            </Card>
            {(plans || []).map((plan) => {
              const from = passHeadlinePrice(plan, services, vehicleTypes);
              const menuNames = (plan.included_service_ids || []).map(serviceName).filter(Boolean);
              return (
                <Card key={plan.id} className="flex flex-col p-5">
                  <h3 className="font-display font-bold text-[#0E1A33]">{titleCase(plan.name)}</h3>
                  {from != null && (
                    <p className="mt-1">
                      <span className="text-xs text-gray-500">from </span>
                      <span className="font-mono-num text-2xl font-bold text-[#0E1A33]">₹{from}</span>
                      <span className="text-xs text-gray-500"> / {CYCLE_PRICE[plan.billing_cycle] ?? "month"}</span>
                    </p>
                  )}
                  <p className="mt-1 text-xs text-gray-500">{washesPerCycle(plan)}</p>
                  {!!menuNames.length && <p className="mt-2 text-xs text-gray-600">Choose from: {menuNames.join(", ")}</p>}
                  <Button variant="info" className="mt-4 w-full" disabled={purchase.purchaseHeld} onClick={() => purchase.start(plan)}>
                    Choose Pass
                  </Button>
                </Card>
              );
            })}

            {/* Anything the standard passes can't serve — a fleet, a
                different rhythm — goes to a human instead of nowhere. */}
            <div className="flex flex-col justify-between rounded-[var(--radius-card)] border border-dashed border-[#E4E9F1] p-5">
              <div>
                <h3 className="font-display font-bold text-[#0E1A33]">Need Something Else?</h3>
                <p className="mt-1 text-sm text-gray-600">More cars or a fixed weekly time — we'll price it for you.</p>
              </div>
              <Button variant="outline" className="mt-4 w-full" onClick={() => setEnquiryOpen(true)}>
                Request A Custom Plan
              </Button>
            </div>
          </div>
        )}
      </div>

      {purchase.sheet}

      <PlanWashSheet
        cars={planWashSub ? [carFromPass(planWashSub, typeNameOf(planWashSub.vehicle_type), serviceName(planWashSub.service_id))] : []}
        open={!!planWashSub}
        onClose={() => setPlanWashSub(null)}
      />

      <CustomPlanEnquiryModal open={enquiryOpen} onClose={() => setEnquiryOpen(false)} defaultName={user?.full_name} defaultPhone={user?.phone} />

      <Modal
        open={!!upgradingSub}
        onClose={() => {
          setUpgradingSub(null);
          setUpgradeError("");
        }}
        title="Upgrade Pass"
      >
        <div className="space-y-3">
          {upgradeTargets.length === 0 ? (
            <p className="text-sm text-gray-600">No upgrade is available from your current pass.</p>
          ) : (
            <>
              <p className="text-xs text-gray-500">
                You switch to the new pass's allowance for this cycle — washes you've already used still count. Auto-pay, if on, stops — turn it on again when you renew.
              </p>
              {upgradeTargets.map((p) => {
                const pricier = costsMore(p.id);
                return (
                  <Card key={p.id} className="flex items-center justify-between gap-3 p-4">
                    <div className="min-w-0">
                      <p className="font-medium text-[#0E1A33]">{titleCase(p.name)}</p>
                      <p className="text-xs text-gray-500">{pricier ? "Costs more — buy it when your current pass ends." : washesPerCycle(p)}</p>
                    </div>
                    <Button
                      variant="info"
                      size="sm"
                      disabled={pricier || upgradeMutation.isPending}
                      isLoading={upgradeMutation.isPending && upgradeMutation.variables === p.id}
                      onClick={() => upgradeMutation.mutate(p.id)}
                    >
                      Upgrade
                    </Button>
                  </Card>
                );
              })}
            </>
          )}
          {upgradeError && <p className="text-sm text-[var(--color-error)]">{upgradeError}</p>}
        </div>
      </Modal>
    </div>
  );
}
