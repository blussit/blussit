import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import { Check, Copy } from "lucide-react";
import { planBuilderApi, type PlanBuildStaffBody, type PlanBuildStaffResult } from "../../api/planBuilder";
import { adminServiceCenterApi } from "../../api/admin";
import { subscriptionApi } from "../../api/engagement";
import { Button, Input, Select, Switch } from "../../components/ui";
import { CustomerNamePhoneFields } from "../../components/shared/CustomerNamePhoneFields";
import { ExtraDiscountFields, extraNumber } from "../../components/plans/ExtraDiscount";
import { CarTypeChips, PlanSummary, TierHint, WashRows, itemsOf, useBuildConfig, useBuildMenu, useBuildQuote, useBuildTypes, washesFor } from "../../components/plans/BuildPlanParts";
import { useAuth } from "../../context/AuthContext";
import { getErrorMessage } from "../../lib/api-client";
import { validateIndianMobile, validateIndianPlate } from "../../lib/validators";
import { INR } from "../../components/public/landing/shared";
import type { User } from "../../types";

const LABEL = "text-[13px] font-extrabold uppercase tracking-[0.08em] text-[#5F6878]";

/**
 * Manager (own center) or admin (picks the center) sells a plan the customer
 * builds: car type, washes and how many, priced at that center's city with the
 * discount tier. Ends as a WhatsApp payment link or cash taken on the spot.
 */
export default function ManagerBuildPlanPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const queryClient = useQueryClient();
  const [params] = useSearchParams();

  const [name, setName] = useState(params.get("name") || "");
  const [phone, setPhone] = useState(params.get("phone") || "");
  const [customer, setCustomer] = useState<User | null>(null);
  const [centerId, setCenterId] = useState("");
  const [typeId, setTypeId] = useState("");
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [plate, setPlate] = useState("");
  const [extraPct, setExtraPct] = useState("");
  const [extraAmt, setExtraAmt] = useState("");
  const [payment, setPayment] = useState<"link" | "cash">("link");
  const [sendWhatsApp, setSendWhatsApp] = useState(true);
  const [error, setError] = useState("");
  const [result, setResult] = useState<PlanBuildStaffResult | null>(null);
  const [copied, setCopied] = useState(false);

  const types = useBuildTypes();
  const { data: config } = useBuildConfig();
  const { data: centerPage } = useQuery({ queryKey: ["booking-centers"], queryFn: () => adminServiceCenterApi.list({ active_only: true, page_size: 100 }), enabled: isAdmin });
  const { data: ownCenter } = useQuery({
    queryKey: ["own-center-city", user?.service_center_id],
    queryFn: () => adminServiceCenterApi.get(user!.service_center_id!),
    enabled: !isAdmin && !!user?.service_center_id,
    staleTime: 5 * 60 * 1000,
  });
  const pickedCenter = isAdmin ? (centerPage?.data || []).find((c) => c.id === centerId) : ownCenter;
  const city = pickedCenter?.location.city || "";
  const centerName = pickedCenter?.name || "";

  // Anyone listing plans for sale (fixed plans are closed unless the admin reopened them).
  const { data: fixedPlans } = useQuery({ queryKey: ["subscription-plans-for-sale"], queryFn: () => subscriptionApi.plans(true), staleTime: 60_000 });

  const { data: menu } = useBuildMenu(city);
  const effectiveType = typeId && types.some((t) => t.id === typeId) ? typeId : types[0]?.id || "";
  const washes = useMemo(() => washesFor(menu, effectiveType), [menu, effectiveType]);
  const valid = useMemo(() => {
    const ids = new Set(washes.map((w) => w.id));
    return Object.fromEntries(Object.entries(counts).filter(([k, n]) => n > 0 && ids.has(k)));
  }, [counts, washes]);
  const items = itemsOf(valid);

  const extraPercent = Math.min(100, extraNumber(extraPct));
  const extraAmount = extraNumber(extraAmt);
  const body = effectiveType && items.length && (!isAdmin || centerId)
    ? {
        vehicle_type_id: effectiveType, items, ...(isAdmin ? { service_center_id: centerId } : {}),
        ...(extraPercent ? { extra_discount_percent: extraPercent } : {}), ...(extraAmount ? { extra_discount_amount: extraAmount } : {}),
      }
    : null;
  const { quote, error: quoteError, pending } = useBuildQuote(body);

  const phoneOk = validateIndianMobile(phone);
  const plateOk = validateIndianPlate(plate);
  const nameOk = name.trim().length >= 2;

  const sell = useMutation({
    mutationFn: () => {
      if (!body || !quote) throw new Error("Pick the washes first.");
      const payload: PlanBuildStaffBody = {
        ...body,
        expected_total: quote.total,
        registration_number: plateOk || "",
        payment,
        send_whatsapp: payment === "link" ? sendWhatsApp : false,
        ...(customer ? { customer_id: customer.id } : { customer_phone: phoneOk || "", customer_name: name.trim() }),
      };
      return planBuilderApi.staff(payload);
    },
    onMutate: () => setError(""),
    onSuccess: (r) => {
      setResult(r);
      void queryClient.invalidateQueries({ queryKey: ["custom-plans"] });
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const ready = !!quote && !quoteError && !pending && extraNumber(extraPct) <= 100 && nameOk && (!!customer || !!phoneOk) && !!plateOk && !sell.isPending;

  const reset = () => {
    setResult(null);
    setCounts({});
    setExtraPct("");
    setExtraAmt("");
    setPlate("");
    setName("");
    setPhone("");
    setCustomer(null);
  };

  if (result) {
    const link = result.short_url && /^https:\/\//.test(result.short_url) ? result.short_url : "";
    return (
      <div className="mx-auto w-full max-w-xl space-y-4">
        <div className="rounded-[20px] border border-[#E4E9F1] bg-white p-6 text-center" data-testid="plan-sold">
          <span className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-[#DCFCE7] text-[#15803D]">
            <Check className="h-6 w-6" strokeWidth={3} aria-hidden="true" />
          </span>
          <p className="mt-3 font-display text-[20px] font-extrabold text-[#0E1A33]">{result.payment === "cash" ? "Plan Active" : "Payment Link Ready"}</p>
          <p className="mt-1 text-[14.5px] text-[#5F6878]">
            {result.quote.total_washes} {result.quote.total_washes === 1 ? "Wash" : "Washes"} · {INR(result.quote.total)}
            {result.payment === "link" && (result.sent ? " · Sent On WhatsApp" : "")}
          </p>
          {link && (
            <div className="mt-4 flex items-center gap-2 rounded-xl bg-[#F6F8FC] p-2 text-left">
              <span className="min-w-0 flex-1 truncate px-2 text-sm tabular-nums text-[#0E1A33]">{link}</span>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  void navigator.clipboard?.writeText(link).then(() => {
                    setCopied(true);
                    window.setTimeout(() => setCopied(false), 1800);
                  });
                }}
              >
                <Copy className="h-4 w-4" /> {copied ? "Copied" : "Copy"}
              </Button>
            </div>
          )}
          <Button className="mt-5 w-full" onClick={reset}>
            Sell Another Plan
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto w-full max-w-xl space-y-6">
      <h1 className="font-display text-[22px] font-bold text-[#0E1A33] lg:text-[26px]">{isAdmin ? "Build A Plan" : "Sell A Plan"}</h1>

      <section className="space-y-3">
        <p className={LABEL}>Customer</p>
        <CustomerNamePhoneFields
          name={name}
          phone={phone}
          onChangeName={(v) => {
            setName(v);
            setCustomer(null);
          }}
          onChangePhone={(v) => {
            setPhone(v);
            setCustomer(null);
          }}
          onPick={(c) => setCustomer(c)}
        />
      </section>

      {isAdmin ? (
        <section>
          <Select label="Service Center" value={centerId} onChange={(e) => setCenterId(e.target.value)}>
            <option value="">Choose A Center</option>
            {(centerPage?.data || []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} ({c.location.city})
              </option>
            ))}
          </Select>
        </section>
      ) : (
        centerName && (
          <p className="text-[14px] font-semibold text-[#5F6878]">
            {centerName} · {city}
          </p>
        )
      )}

      {city && (
        <>
          <section className="space-y-2.5">
            <p className={LABEL}>Car</p>
            <CarTypeChips types={types} typeId={effectiveType} onType={setTypeId} />
          </section>

          <section>
            <p className={LABEL}>Washes</p>
            <div className="mt-2.5">
              {washes.length ? (
                <WashRows washes={washes} counts={valid} onCount={(id, n) => setCounts((c) => ({ ...c, [id]: Math.max(0, Math.min(config?.max_per_service ?? 30, n)) }))} max={config?.max_per_service ?? 30} quote={quote} />
              ) : (
                <p className="rounded-[16px] bg-[#F6F8FC] px-4 py-5 text-[14.5px] text-[#5F6878]">No Washes For This Car Here Yet</p>
              )}
              {!items.length && config && <TierHint tiers={config.tiers} />}
            </div>
          </section>

          <ExtraDiscountFields percent={extraPct} amount={extraAmt} onPercent={setExtraPct} onAmount={setExtraAmt} error={/discount|% off|cost less/i.test(quoteError) ? quoteError : undefined} />

          <PlanSummary quote={quote} pending={pending} error={/discount|% off|cost less/i.test(quoteError) ? "" : quoteError} />

          <section className="space-y-3">
            <Input label="Car Number" value={plate} onChange={(e) => setPlate(e.target.value.toUpperCase())} placeholder="MP09AB1234" error={plate && !plateOk ? "Enter A Valid Car Number" : undefined} />
            <div className="grid grid-cols-2 gap-2" role="group" aria-label="Payment">
              {(["link", "cash"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  aria-pressed={payment === m}
                  onClick={() => setPayment(m)}
                  className={`h-11 rounded-full border text-[14.5px] font-semibold transition-colors ${payment === m ? "border-[#0E1A33] bg-[#EEF4FF]" : "border-[#D6DEEA] bg-white hover:border-[#0E1A33]"}`}
                >
                  {m === "link" ? "Payment Link" : "Cash"}
                </button>
              ))}
            </div>
            {payment === "link" && <Switch checked={sendWhatsApp} onChange={setSendWhatsApp} label="Send On WhatsApp" />}
          </section>
        </>
      )}

      {error && (
        <p role="alert" className="rounded-[14px] bg-[#FEF2F2] px-4 py-3 text-[14px] font-medium text-[#B91C1C]">
          {error}
        </p>
      )}

      <button type="button" className="btn-gold inline-flex h-12 w-full items-center justify-center rounded-full px-6 text-[15px] font-bold text-[#0E1A33] disabled:cursor-not-allowed disabled:opacity-50" disabled={!ready} onClick={() => sell.mutate()} data-testid="plan-sell">
        {sell.isPending ? "Working…" : payment === "link" ? "Send Payment Link" : "Mark Paid In Cash"}
        {quote && !sell.isPending ? ` · ${INR(quote.total)}` : ""}
      </button>

      {!isAdmin && !!fixedPlans?.length && (
        <p className="text-center text-sm">
          <Link to="/manager/sell-fixed-plan" className="font-semibold text-[#0A66F0] underline underline-offset-2">
            Sell A Fixed Plan
          </Link>
        </p>
      )}
    </div>
  );
}
