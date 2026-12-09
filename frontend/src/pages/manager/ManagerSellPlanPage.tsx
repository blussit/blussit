import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Banknote, Check, Copy, CreditCard, Gauge, Power, RefreshCw } from "lucide-react";
import { subscriptionApi, type ManagerOfferResult } from "../../api/engagement";
import { catalogApi, vehicleTypeApi } from "../../api/catalog";
import { Badge, Button, EmptyState, Input, Select, Spinner, Switch } from "../../components/ui";
import { VehicleIcon } from "../../components/shared/VehicleIcon";
import { CustomerNamePhoneFields } from "../../components/shared/CustomerNamePhoneFields";
import { useAuth } from "../../context/AuthContext";
import { useConfirm } from "../../context/ConfirmContext";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { baseGroups } from "../../lib/serviceMix";
import { validateIndianMobile } from "../../lib/validators";
import { carAndService, toTitle } from "../../lib/titleCase";
import { passFromPrice } from "../../lib/passPricing";
import type { Service, SubscriptionPlan, VehicleTypeOption } from "../../types";

type DiscountMode = "none" | "amount" | "coupon";

// The link just created survives a refresh (this tab): losing it sent the
// manager back to the form, and a second submit made a second payable link.
const OFFER_KEY = "blussit:manager-sell-plan-offer";
const OFFER_KEEP_MS = 12 * 60 * 60 * 1000;
interface KeptOffer {
  result: ManagerOfferResult;
  soldWhat: string;
  name: string;
  sentOnWhatsApp: boolean;
  at: number;
}
function readKeptOffer(): KeptOffer | null {
  try {
    const kept = JSON.parse(sessionStorage.getItem(OFFER_KEY) || "null") as KeptOffer | null;
    return kept && kept.result && Date.now() - kept.at < OFFER_KEEP_MS ? kept : null;
  } catch {
    return null;
  }
}
function keepOffer(kept: KeptOffer | null) {
  try {
    if (kept) sessionStorage.setItem(OFFER_KEY, JSON.stringify(kept));
    else sessionStorage.removeItem(OFFER_KEY);
  } catch {
    // storage blocked — the card still shows until the page is left
  }
}
/** An unpaid link the server already holds for this customer + plan, if the
 *  preview reports one (the server reuses it instead of minting another). */
/** The server sends the offer's id as `id` (older responses: `order_id`). */
type OpenOffer = { id?: string; order_id?: string; short_url?: string; amount?: number; kind?: ManagerOfferResult["kind"]; recurring?: boolean; coupon_code?: string | null; created_at?: string | null };
function openOfferOf(preview: unknown): OpenOffer | null {
  const p = preview as { open_offer?: OpenOffer | null; existing_offer?: OpenOffer | null } | undefined;
  const raw = p?.open_offer || p?.existing_offer || null;
  if (!raw) return null;
  const offer = { ...raw, order_id: raw.id || raw.order_id };
  return offer.short_url || offer.order_id ? offer : null;
}

/**
 * Manager sells a plan over the phone or at the door: name + phone find or
 * create the customer, plan + vehicle type + service price it exactly like
 * the customer's own purchase sheet would (PassPurchaseSheet). Three ways
 * it can end — a one-time WhatsApp payment link (optionally discounted or
 * coupon'd), a full-rate auto-pay link, or cash collected on the spot — and
 * a small "active plans" list below to stop selling one.
 */
export default function ManagerSellPlanPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { push: pushToast } = useToast();
  const confirm = useConfirm();
  const { user } = useAuth();

  const {
    data: plans,
    isError: plansFailed,
    isFetching: plansFetching,
    refetch: refetchPlans,
  } = useQuery({ queryKey: ["subscription-plans-for-sale"], queryFn: () => subscriptionApi.plans(true) });
  const { data: vehicleTypes } = useQuery({ queryKey: ["vehicle-types"], queryFn: () => vehicleTypeApi.list() });
  const { data: servicesData } = useQuery({ queryKey: ["services-for-manager-offer"], queryFn: () => catalogApi.services({ page_size: 100 }) });

  // Prefilled when arriving from a customer's drawer ("Sell a plan").
  const [searchParams] = useSearchParams();
  const [name, setName] = useState(searchParams.get("name") || "");
  const [phone, setPhone] = useState(searchParams.get("phone") || "");
  const [planId, setPlanId] = useState("");
  const [vehicleType, setVehicleType] = useState<string | null>(null);
  const [serviceId, setServiceId] = useState<string | null>(null);
  const [recurring, setRecurring] = useState(false);
  const [discountMode, setDiscountMode] = useState<DiscountMode>("none");
  const [discountAmount, setDiscountAmount] = useState("");
  const [couponCode, setCouponCode] = useState("");
  const [paymentMethod, setPaymentMethod] = useState<"link" | "cash">("link");
  const [sendWhatsApp, setSendWhatsApp] = useState(true);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [kept] = useState(readKeptOffer);
  const [result, setResult] = useState<ManagerOfferResult | null>(kept?.result ?? null);
  // Restored after a refresh: the plan/type/service pickers are empty, so
  // the card shows what was saved with the link.
  const [keptLabel, setKeptLabel] = useState<{ soldWhat: string; name: string; sentOnWhatsApp: boolean } | null>(
    kept ? { soldWhat: kept.soldWhat, name: kept.name, sentOnWhatsApp: kept.sentOnWhatsApp } : null
  );
  const [copied, setCopied] = useState(false);

  const plan = plans?.find((p) => p.id === planId) || null;

  // The types this plan is sold for (all of them when it doesn't restrict).
  const types = useMemo(() => {
    const all = (vehicleTypes || []).filter((t) => t.is_active !== false).sort((a, b) => a.display_order - b.display_order);
    const allowed = plan?.vehicle_types || [];
    const sold = allowed.length ? all.filter((t) => allowed.includes(t.id)) : all;
    // Hide types none of this plan's washes is offered for (e.g. Bike on a car-wash plan).
    const catalogue = servicesData?.data;
    if (!catalogue) return sold;
    const ids = plan?.included_service_ids || [];
    const onMenu = ids.length ? catalogue.filter((s) => ids.includes(s.id)) : catalogue;
    const withWash = sold.filter((t) => baseGroups(onMenu, t.id).length > 0);
    return withWash.length ? withWash : sold;
  }, [vehicleTypes, plan, servicesData]);

  // The services this pass may cover, narrowed to what's actually offered
  // for the chosen type — same collapsing logic the customer sheet uses.
  const menu = useMemo(() => {
    const all = servicesData?.data || [];
    const allowed = plan?.included_service_ids || [];
    const onMenu = allowed.length ? all.filter((s) => allowed.includes(s.id)) : all;
    if (!vehicleType) return [];
    return baseGroups(onMenu, vehicleType).map((g) => g.primary);
  }, [servicesData, plan, vehicleType]);

  // A clean form whenever a different plan is picked (not on the first
  // render — that would drop a link restored after a refresh).
  const lastPlanId = useRef(planId);
  useEffect(() => {
    if (lastPlanId.current === planId) return;
    lastPlanId.current = planId;
    setVehicleType(null);
    setServiceId(null);
    setResult(null);
  }, [planId]);
  useEffect(() => {
    if (!vehicleType && types.length) setVehicleType(types[0].id);
  }, [types, vehicleType]);
  useEffect(() => {
    if (serviceId && !menu.some((s) => s.id === serviceId)) setServiceId(null);
  }, [menu, serviceId]);
  // A failed attempt's message belongs to that attempt — drop it when the way of paying changes.
  useEffect(() => {
    setError("");
  }, [paymentMethod, recurring]);
  // One wash on the plan: nothing to choose, so it's picked.
  useEffect(() => {
    if (!serviceId && menu.length === 1) setServiceId(menu[0].id);
  }, [menu, serviceId]);
  useEffect(() => {
    if (recurring) setDiscountMode("none");
  }, [recurring]);

  const cleanPhone = validateIndianMobile(phone);

  const { data: preview, isFetching: previewing, error: previewError } = useQuery({
    queryKey: ["manager-offer-preview", planId, vehicleType, serviceId, cleanPhone, recurring, discountMode, discountAmount, couponCode],
    queryFn: () =>
      subscriptionApi.managerOfferPreview({
        plan_id: planId,
        vehicle_type: vehicleType!,
        service_id: serviceId!,
        customer_phone: cleanPhone || undefined,
        recurring,
        discount_amount: discountMode === "amount" ? Number(discountAmount) || 0 : 0,
        coupon_code: discountMode === "coupon" && couponCode.trim() ? couponCode.trim() : undefined,
      }),
    enabled: !!planId && !!vehicleType && !!serviceId,
    retry: false,
    staleTime: 5_000,
  });

  // A whole-rupee discount is capped server-side (managers: half the plan's
  // price) — the preview reports the cap; the server refuses anything over.
  // What was sold, for the confirmation card: "Monthly Shine · Hatchback · Star Wash".
  const soldWhat = [
    toTitle(plan?.name),
    carAndService(types.find((t) => t.id === vehicleType)?.name, menu.find((sv) => sv.id === serviceId)?.name),
  ]
    .filter(Boolean)
    .join(" · ");
  const discountNum = discountMode === "amount" ? Number(discountAmount) || 0 : 0;
  const maxDiscount = preview ? preview.max_discount ?? preview.base_price : null;
  const discountTooBig = discountNum > 0 && maxDiscount !== null && discountNum > maxDiscount;
  const canSubmit =
    name.trim().length >= 2 && !!cleanPhone && !!planId && !!vehicleType && !!serviceId && !preview?.already_has_pass &&
    !previewError && !discountTooBig &&
    (discountMode !== "coupon" || preview?.coupon_valid !== false);
  const [voiding, setVoiding] = useState(false);
  const openOffer = openOfferOf(preview);

  const showOpenOffer = () => {
    if (!openOffer) return;
    const shown: ManagerOfferResult = {
      kind: openOffer.kind || (openOffer.recurring ? "autopay" : "link"),
      recurring: !!openOffer.recurring,
      amount: openOffer.amount ?? preview?.final_price ?? 0,
      short_url: openOffer.short_url,
      order_id: openOffer.order_id,
    };
    setResult(shown);
    setKeptLabel({ soldWhat, name: name.trim(), sentOnWhatsApp: true });
    keepOffer({ result: shown, soldWhat, name: name.trim(), sentOnWhatsApp: true, at: Date.now() });
  };

  const submit = async () => {
    setError("");
    const next: Record<string, string> = {};
    if (name.trim().length < 2) next.name = "Enter the customer's name.";
    if (!cleanPhone) next.phone = "Enter a valid 10-digit mobile number.";
    if (!planId) next.plan = "Pick a plan.";
    if (!vehicleType) next.vehicleType = "Pick a vehicle type.";
    if (!serviceId) next.service = "Pick a service.";
    setFieldErrors(next);
    if (Object.keys(next).length) return;
    if (submitting) return;
    // Cash activates the plan and books the money at once — confirm it.
    if (!recurring && paymentMethod === "cash") {
      const amount = preview?.final_price;
      const ok = await confirm({
        title: "Mark As Paid In Cash?",
        message: `${amount != null ? `₹${amount} ` : ""}collected in cash from ${name.trim() || "the customer"} — the plan starts now and the cash is recorded against you. This can't be undone here.`,
        confirmLabel: "Yes, Activate Plan",
      });
      if (!ok) return;
    }

    setSubmitting(true);
    try {
      const out = await subscriptionApi.managerOfferCreate({
        customer_name: name.trim(),
        customer_phone: cleanPhone!,
        plan_id: planId,
        vehicle_type: vehicleType!,
        service_id: serviceId!,
        recurring,
        payment_method: recurring ? "link" : paymentMethod,
        discount_amount: !recurring && discountMode === "amount" ? Number(discountAmount) || 0 : undefined,
        coupon_code: !recurring && discountMode === "coupon" && couponCode.trim() ? couponCode.trim() : undefined,
        send_whatsapp: sendWhatsApp,
      });
      setResult(out);
      if (out.kind !== "cash") {
        setKeptLabel({ soldWhat, name: name.trim(), sentOnWhatsApp: sendWhatsApp });
        keepOffer({ result: out, soldWhat, name: name.trim(), sentOnWhatsApp: sendWhatsApp, at: Date.now() });
      }
      queryClient.invalidateQueries({ queryKey: ["center-subscription-overview"] });
      if (out.kind === "cash") {
        pushToast({ tone: "success", title: "Plan activated", message: `₹${out.amount} collected in cash.` });
        navigate("/manager/subscribers");
      } else {
        pushToast({
          tone: "success",
          title: out.kind === "autopay" ? "Auto-pay link sent" : "Payment link sent",
          message: sendWhatsApp ? "The customer was messaged on WhatsApp." : "Share the link below with the customer.",
        });
      }
    } catch (err) {
      setError(getErrorMessage(err));
    } finally {
      setSubmitting(false);
    }
  };

  const cancelOffer = async () => {
    if (!result?.order_id) return;
    if (voiding) return;
    if (!(await confirm({ title: "Cancel This Offer?", message: "The link stops working. The customer can no longer pay it.", tone: "danger" }))) return;
    setVoiding(true);
    try {
      await subscriptionApi.managerOfferVoid(result.order_id);
      pushToast({ tone: "success", title: "Offer cancelled" });
      keepOffer(null);
      setKeptLabel(null);
      setResult(null);
    } catch (err) {
      pushToast({ tone: "error", title: "Couldn't cancel", message: getErrorMessage(err) });
    } finally {
      setVoiding(false);
    }
  };

  const copyLink = async () => {
    if (!result?.short_url) return;
    try {
      await navigator.clipboard.writeText(result.short_url);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // clipboard unavailable — the link is still visible to select by hand
    }
  };

  const startAnother = () => {
    keepOffer(null);
    setKeptLabel(null);
    setResult(null);
    setName("");
    setPhone("");
    setDiscountMode("none");
    setDiscountAmount("");
    setCouponCode("");
  };

  // A plan sold/granted by a manager with no center linked has nowhere to
  // attribute the sale to — the backend now refuses it outright (a real
  // incident: a subscription that existed in the database but never
  // appeared on any manager's Subscriptions page). Block the form here too
  // so the manager gets a clear reason up front, not a submit-time error.
  if (!user?.service_center_id) {
    return (
      <EmptyState
        icon={Gauge}
        title="No Service Center Linked"
        description="Your manager account isn't linked to a service center yet — ask an admin to assign one before selling or assigning a plan."
      />
    );
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Sell A Plan</h1>
        <p className="mt-1 text-sm text-[var(--color-text-secondary)]">
          A customer over the phone or at the door — send a payment link on WhatsApp, set up auto-pay, or mark it paid in cash.
        </p>
      </div>

      {result ? (
        <div className="max-w-xl rounded-2xl border border-[#E4E9F1] bg-white p-5">
          {(() => {
            const what = soldWhat || keptLabel?.soldWhat || "";
            const who = name.trim() || keptLabel?.name || "";
            return what ? <p className="mb-2 text-xs font-semibold text-[var(--color-text-secondary)]">{what}{who ? ` · ${who}` : ""}</p> : null;
          })()}
          {result.kind === "cash" ? (
            <>
              <p className="flex items-center gap-2 text-sm font-semibold text-[#0E1A33]">
                <Check className="h-4 w-4 text-[var(--color-success)]" /> Plan activated — ₹{result.amount} recorded as cash.
              </p>
            </>
          ) : (
            <>
              <p className="text-sm font-semibold text-[#0E1A33]">
                {result.kind === "autopay" ? "Auto-Pay Link Ready" : "Payment Link Ready"} — ₹{result.amount}
                {result.kind === "autopay" ? "/month" : ""}
              </p>
              <p className="mt-1 text-xs text-[var(--color-text-secondary)]">
                {(keptLabel ? keptLabel.sentOnWhatsApp : sendWhatsApp) ? "Already sent to the customer on WhatsApp." : "Not sent — copy it and share it yourself."}
              </p>
              <div className="mt-3 flex items-center gap-2 rounded-xl border border-[#E4E9F1] bg-[#F7F9FC] px-3.5 py-2.5">
                <span className="min-w-0 flex-1 truncate font-mono-num text-sm text-[#0E1A33]">{result.short_url}</span>
                <Button size="sm" variant="outline" onClick={copyLink}>
                  <Copy className="h-3.5 w-3.5" /> {copied ? "Copied" : "Copy"}
                </Button>
              </div>
              <p className="mt-3 text-xs text-[var(--color-text-secondary)]">
                The plan activates the moment it's paid — nothing to do here. You can cancel this offer if the customer changed their mind.
              </p>
              <Button size="sm" variant="ghost" className="mt-2" isLoading={voiding} onClick={cancelOffer}>
                Cancel This Offer
              </Button>
            </>
          )}
          <div className="mt-4 flex gap-2">
            <Button variant="outline" onClick={startAnother}>
              Sell Another Plan
            </Button>
            <Button variant="outline" onClick={() => navigate("/manager/subscribers")}>
              Go To Subscriptions
            </Button>
          </div>
        </div>
      ) : (
        <div className="max-w-xl space-y-6 rounded-2xl border border-[#E4E9F1] bg-white p-5">
          <CustomerNamePhoneFields
            name={name}
            phone={phone}
            onChangeName={setName}
            onChangePhone={setPhone}
            nameError={fieldErrors.name}
            phoneError={fieldErrors.phone}
          />

          <Select label="Plan" value={planId} onChange={(e) => setPlanId(e.target.value)} error={fieldErrors.plan}>
            <option value="">Select A Plan</option>
            {(plans || []).map((p) => (
              <option key={p.id} value={p.id}>
                {toTitle(p.name)}
              </option>
            ))}
          </Select>
          {plansFailed && !plans && (
            <p role="alert" className="-mt-4 text-sm text-[var(--color-text-secondary)]">
              Couldn't load the plans.{" "}
              <button type="button" disabled={plansFetching} onClick={() => void refetchPlans()} className="font-semibold text-[#0A66F0] hover:underline disabled:opacity-60">
                {plansFetching ? "Trying…" : "Try Again"}
              </button>
            </p>
          )}

          {plan && (
            <>
              <div>
                <p className="mb-1.5 text-sm font-medium text-[#0E1A33]">Vehicle Type</p>
                <div className="flex flex-wrap gap-2">
                  {types.map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      onClick={() => setVehicleType(t.id)}
                      aria-pressed={vehicleType === t.id}
                      className={`flex items-center gap-2 rounded-xl border px-3.5 py-2.5 text-sm font-medium transition-colors ${
                        vehicleType === t.id ? "border-[#0A66F0] bg-[#E8F0FE] text-[#0E1A33]" : "border-[#E5E7EB] text-gray-700 hover:border-gray-400"
                      }`}
                    >
                      <VehicleIcon vehicleTypeId={t.id} className="h-4 w-4 text-gray-500" />
                      {toTitle(t.name)}
                    </button>
                  ))}
                  {!types.length && <p className="text-xs text-gray-500">This plan has no vehicle types configured.</p>}
                </div>
                {fieldErrors.vehicleType && <p className="mt-1 text-xs text-[var(--color-error)]">{fieldErrors.vehicleType}</p>}
              </div>

              <div>
                <p className="mb-1.5 text-sm font-medium text-[#0E1A33]">Service</p>
                <div className="flex flex-wrap gap-2">
                  {menu.map((s) => (
                    <button
                      key={s.id}
                      type="button"
                      onClick={() => setServiceId(s.id)}
                      aria-pressed={serviceId === s.id}
                      className={`rounded-lg border px-3.5 py-2 text-sm font-medium transition-colors ${
                        serviceId === s.id ? "border-[#0A66F0] bg-[#E8F0FE] text-[#0E1A33]" : "border-[#E5E7EB] text-gray-700 hover:border-gray-400"
                      }`}
                    >
                      {toTitle(s.name)}
                    </button>
                  ))}
                  {!menu.length && <p className="text-xs text-gray-500">{vehicleType ? "No service on this pass fits that vehicle type." : "Pick a vehicle type first."}</p>}
                </div>
                {fieldErrors.service && <p className="mt-1 text-xs text-[var(--color-error)]">{fieldErrors.service}</p>}
              </div>

              <Switch
                checked={recurring}
                onChange={setRecurring}
                label="Auto-Pay"
                description="Renews itself every month at the full price — no discount or coupon. Off = a one-time link for this month only."
              />

              {!recurring && (
                <div>
                  <p className="mb-2 text-sm font-medium text-[#0E1A33]">Give A Discount?</p>
                  <div className="grid grid-cols-3 gap-2">
                    {(
                      [
                        { id: "none", label: "No Discount" },
                        { id: "amount", label: "₹ Off" },
                        { id: "coupon", label: "Coupon Code" },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setDiscountMode(opt.id)}
                        className={`rounded-xl border px-3 py-2 text-xs font-semibold transition-colors ${
                          discountMode === opt.id ? "border-[#0A66F0] bg-[#E8F0FE] text-[#0E1A33]" : "border-gray-200 text-gray-600 hover:border-gray-400"
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                  {discountMode === "amount" && (
                    <Input
                      className="mt-2.5"
                      label="Discount (₹)"
                      inputMode="numeric"
                      value={discountAmount}
                      onChange={(e) => setDiscountAmount(e.target.value.split(".")[0].replace(/\D/g, "").slice(0, 6))}
                      placeholder="0"
                      error={discountTooBig ? `You can give at most ₹${maxDiscount} off this plan.` : undefined}
                      hint={!discountTooBig && maxDiscount !== null ? `Up to ₹${maxDiscount}.` : undefined}
                    />
                  )}
                  {discountMode === "coupon" && (
                    <Input
                      className="mt-2.5"
                      label="Coupon Code"
                      value={couponCode}
                      onChange={(e) => setCouponCode(e.target.value.toUpperCase())}
                      placeholder="E.g. SAVE100"
                      error={preview?.coupon_valid === false ? preview.coupon_error || "Invalid coupon code" : undefined}
                    />
                  )}
                </div>
              )}

              {!recurring && (
                <div>
                  <p className="mb-2 text-sm font-medium text-[#0E1A33]">How Will It Be Paid?</p>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {(
                      [
                        { id: "link", icon: CreditCard, title: "WhatsApp Link", sub: "Customer pays online" },
                        { id: "cash", icon: Banknote, title: "Cash", sub: "Collected by you, right now" },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setPaymentMethod(opt.id)}
                        className={`flex items-start gap-3 rounded-xl border-2 p-3 text-left ${
                          paymentMethod === opt.id ? "border-[#0A66F0] bg-[#E8F0FE]" : "border-gray-200 bg-white"
                        }`}
                      >
                        <opt.icon className="mt-0.5 h-4 w-4 shrink-0 text-[#0E1A33]" />
                        <span>
                          <span className="block text-sm font-semibold text-[#0E1A33]">{opt.title}</span>
                          <span className="block text-xs text-gray-500">{opt.sub}</span>
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <div className="rounded-xl border border-[#E4E9F1] bg-[#F7F9FC] p-4">
                {previewError && !previewing ? (
                  <p className="text-sm text-[var(--color-error)]">{getErrorMessage(previewError)}</p>
                ) : previewing ? (
                  <p className="flex items-center gap-2 text-sm text-gray-500">
                    <Spinner className="h-4 w-4" /> Working out the price…
                  </p>
                ) : preview ? (
                  <>
                    <div className="flex items-baseline justify-between gap-3">
                      <span className="text-sm text-gray-600">
                        {preview.visits} × {toTitle(preview.service_name)}
                      </span>
                      <span className="text-right">
                        {preview.discount > 0 && <span className="mr-1.5 text-xs text-gray-400 line-through">₹{preview.base_price}</span>}
                        <span className="font-mono-num text-xl font-bold text-[#0E1A33]">₹{preview.final_price}</span>
                        {recurring && <span className="text-xs text-gray-500">/mo</span>}
                      </span>
                    </div>
                    {preview.already_has_pass && (
                      <p className="mt-2 text-sm text-[var(--color-error)]">This number already has an active pass for that vehicle type and service.</p>
                    )}
                    {openOffer && !preview.already_has_pass && (
                      <p className="mt-2 text-sm text-[#0E1A33]">
                        An unpaid link for this plan was already sent{openOffer.amount != null ? ` (₹${openOffer.amount})` : ""} — use it instead of sending another.{" "}
                        <button type="button" onClick={showOpenOffer} className="font-semibold text-[#0A66F0] hover:underline">
                          Show Link
                        </button>
                      </p>
                    )}
                  </>
                ) : (
                  <p className="text-sm text-gray-500">Pick a vehicle type and a service to see the price.</p>
                )}
              </div>

              <Switch
                checked={sendWhatsApp}
                onChange={setSendWhatsApp}
                label="Tell The Customer On WhatsApp"
                description={
                  recurring || paymentMethod === "link"
                    ? "Sends the link the moment it's ready. Off = you copy it and share it yourself."
                    : "Sends one message confirming the plan is active."
                }
              />

              {error && <p className="text-sm text-[var(--color-error)]">{error}</p>}

              <Button className="w-full" disabled={!canSubmit || submitting} isLoading={submitting} onClick={submit}>
                {recurring ? "Send Auto-Pay Link" : paymentMethod === "cash" ? "Mark As Paid — Activate Plan" : "Send Payment Link"}
              </Button>
            </>
          )}
        </div>
      )}

      <ActivePlansList plans={plans} services={servicesData?.data || []} vehicleTypes={vehicleTypes} canDiscontinue={user?.role === "admin"} />
    </div>
  );
}

/** The plans on sale right now. "Stop selling" is ADMIN-only (a plan is sold
 * by every center, so the server refuses a manager) — managers just see the
 * list. */
function ActivePlansList({ plans, services, vehicleTypes, canDiscontinue }: { plans: SubscriptionPlan[] | undefined; services: Service[]; vehicleTypes: VehicleTypeOption[] | undefined; canDiscontinue: boolean }) {
  const queryClient = useQueryClient();
  const { push: pushToast } = useToast();
  const confirm = useConfirm();
  const [busyId, setBusyId] = useState<string | null>(null);

  const discontinue = async (planId: string, name: string) => {
    if (!(await confirm({ title: `Stop Selling "${toTitle(name)}"?`, message: "New purchases are refused. Customers who already hold it are unaffected.", tone: "danger" }))) return;
    setBusyId(planId);
    try {
      await subscriptionApi.discontinuePlan(planId);
      pushToast({ tone: "success", title: "Plan discontinued" });
      queryClient.invalidateQueries({ queryKey: ["subscription-plans-for-sale"] });
    } catch (err) {
      pushToast({ tone: "error", title: "Couldn't discontinue", message: getErrorMessage(err) });
    } finally {
      setBusyId(null);
    }
  };

  if (!plans?.length) return null;
  return (
    <div className="max-w-xl">
      <p className="mb-2 text-xs font-semibold text-[var(--color-text-secondary)]">Active Plans</p>
      <div className="divide-y divide-gray-100 rounded-2xl border border-[#E4E9F1] bg-white">
        {plans.map((p) => (
          <div key={p.id} className="flex items-center justify-between gap-3 px-4 py-3">
            <div className="min-w-0">
              <p className="truncate text-sm font-medium text-[#0E1A33]">{toTitle(p.name)}</p>
              {(() => {
                // The real pass price depends on the car and the wash — show the lowest, like the admin list.
                const from = passFromPrice(p, services, vehicleTypes);
                return (
                  <p className="text-xs text-[var(--color-text-secondary)]">
                    {from != null ? `From ₹${from}` : `₹${p.discounted_price ?? p.price}`} · {toTitle(p.billing_cycle)} · {p.total_service_count} {p.total_service_count === 1 ? "Wash" : "Washes"}
                  </p>
                );
              })()}
            </div>
            <div className="flex items-center gap-2">
              <Badge tone="success">Active</Badge>
              {canDiscontinue && (
                <Button size="sm" variant="ghost" isLoading={busyId === p.id} onClick={() => discontinue(p.id, p.name)}>
                  <Power className="h-3.5 w-3.5" /> Stop Selling
                </Button>
              )}
            </div>
          </div>
        ))}
      </div>
      {canDiscontinue ? (
        <p className="mt-1.5 flex items-center gap-1 text-xs text-[var(--color-text-secondary)]">
          <RefreshCw className="h-3 w-3" /> A discontinued plan disappears from this list once you refresh.
        </p>
      ) : (
        <p className="mt-1.5 text-xs text-[var(--color-text-secondary)]">To stop selling a plan, ask an admin.</p>
      )}
    </div>
  );
}
