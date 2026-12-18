/**
 * Build Your Plan — customer / visitor screen. Where → car type → washes and
 * how many → one total → pay. A visitor can quote with just a pincode and is
 * sent to log in to pay (the cart is kept); a customer pays through the same
 * Razorpay modal as every other purchase. The server prices everything from
 * the serving center's city; this screen never works out a rupee.
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { Check } from "lucide-react";
import { planBuilderApi, type PlanBuildCreateBody, type PlanBuildQuoteBody } from "../../api/planBuilder";
import { serviceCenterApi } from "../../api/catalog";
import { addressApi, vehicleApi } from "../../api/profile";
import { MY_CUSTOM_PLANS_QUERY_KEY } from "../../api/customPlansMe";
import { useAuth } from "../../context/AuthContext";
import { getErrorCode } from "../../lib/api-client";
import { trackInitiateCheckout, trackPurchase } from "../../lib/metaPixel";
import { PaymentCancelled, PaymentFailed, PaymentNeedsAttention, PaymentPendingConfirmation, paymentErrorMessage, payWithCreatedOrder } from "../../lib/razorpay";
import { validateIndianPlate } from "../../lib/validators";
import { INR } from "../public/landing/shared";
import {
  BUILD_CARD,
  BUILD_GOLD,
  CarTypeChips,
  PlanSummary,
  TierHint,
  WashRows,
  itemsOf,
  useBuildConfig,
  useBuildMenu,
  useBuildQuote,
  useBuildTypes,
  washesFor,
} from "./BuildPlanParts";

const DRAFT_KEY = "blussit:build-plan";
const NAVY = "#0E1A33";
const MUTED = "#5F6878";
const LABEL = "text-[13px] font-extrabold uppercase tracking-[0.08em]";

interface Draft {
  typeId?: string;
  counts?: Record<string, number>;
  pincode?: string;
}
const readDraft = (): Draft => {
  try {
    return JSON.parse(sessionStorage.getItem(DRAFT_KEY) || "{}") as Draft;
  } catch {
    return {};
  }
};
const writeDraft = (d: Draft) => {
  try {
    sessionStorage.setItem(DRAFT_KEY, JSON.stringify(d));
  } catch {
    // storage blocked — the plan just isn't remembered across the login
  }
};

export function BuildYourPlan({ id = "build-plan" }: { id?: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const isCustomer = user?.role === "customer";

  const draft = useMemo(readDraft, []);
  const [typeId, setTypeId] = useState(draft.typeId || "");
  const [counts, setCounts] = useState<Record<string, number>>(draft.counts || {});
  const [pincode, setPincode] = useState(draft.pincode || "");
  const [addressId, setAddressId] = useState<string | "other" | null>(null);
  const [carChoice, setCarChoice] = useState<string>("");
  const [plate, setPlate] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState<{ washes: number; total: number } | null>(null);

  const types = useBuildTypes();
  const { data: config } = useBuildConfig();
  const { data: addresses } = useQuery({ queryKey: ["addresses"], queryFn: addressApi.list, enabled: isCustomer });
  const { data: vehicles } = useQuery({ queryKey: ["vehicles"], queryFn: vehicleApi.list, enabled: isCustomer });

  // Where: a saved address (default one first) or just a pincode.
  const saved = addresses ?? [];
  const chosenSaved = addressId === "other" ? null : saved.find((a) => a.id === addressId) || (addressId === null ? saved.find((a) => a.is_default) || saved[0] : undefined) || null;
  const pin = (chosenSaved ? chosenSaved.pincode : pincode).trim();
  const pinOk = /^\d{6}$/.test(pin);
  const { data: centers, isFetching: lookingUp } = useQuery({
    queryKey: ["plan-build-pincode", pin],
    queryFn: () => serviceCenterApi.lookupByPincode(pin),
    enabled: pinOk,
    staleTime: 5 * 60 * 1000,
  });
  const covered = pinOk && !!centers?.length;
  const city = covered ? centers![0].location.city : "";

  const { data: menu, isLoading: menuLoading } = useBuildMenu(city);
  const effectiveType = typeId && types.some((t) => t.id === typeId) ? typeId : types[0]?.id || "";
  const washes = useMemo(() => washesFor(menu, effectiveType), [menu, effectiveType]);

  // Counts only ever hold washes that exist for this car type in this city.
  const valid = useMemo(() => {
    const ids = new Set(washes.map((w) => w.id));
    return Object.fromEntries(Object.entries(counts).filter(([k, n]) => n > 0 && ids.has(k)));
  }, [counts, washes]);
  const items = itemsOf(valid);

  const where: Pick<PlanBuildQuoteBody, "address_id" | "address"> = chosenSaved ? { address_id: chosenSaved.id } : { address: { pincode: pin } };
  const body: PlanBuildQuoteBody | null = covered && effectiveType && items.length ? { vehicle_type_id: effectiveType, items, ...where } : null;
  const { quote, error: quoteError, pending, refetch } = useBuildQuote(body);

  useEffect(() => {
    writeDraft({ typeId: effectiveType, counts: valid, pincode: chosenSaved ? "" : pincode });
  }, [effectiveType, valid, pincode, chosenSaved]);

  // The car: one of theirs of this type, or a number plate.
  const myCars = (vehicles ?? []).filter((v) => v.vehicle_type === effectiveType);
  const carId = carChoice && carChoice !== "new" ? carChoice : carChoice === "new" ? "" : myCars[0]?.id || "";
  const plateCanon = validateIndianPlate(plate);

  const pay = useMutation({
    mutationFn: async () => {
      if (!body || !quote) throw new Error("Pick your washes first.");
      const createBody: PlanBuildCreateBody = { ...body, expected_total: quote.total, ...(carId ? { vehicle_id: carId } : { registration_number: plateCanon || "" }) };
      trackInitiateCheckout({ value: quote.total, contentType: "plan", contentName: "Build Your Plan", numItems: quote.total_washes });
      const created = await planBuilderApi.create(createBody);
      const result = await payWithCreatedOrder(created, { name: user?.full_name, email: user?.email, contact: user?.phone }, undefined, {
        onConfirming: () => setNote("Payment done — confirming it with the bank…"),
        onFailed: (reason) => setError(`Payment failed — ${reason}`),
      });
      return { result, created };
    },
    onMutate: () => {
      setError("");
      setNote("");
    },
    onSuccess: ({ created }) => {
      void queryClient.invalidateQueries({ queryKey: MY_CUSTOM_PLANS_QUERY_KEY });
      void queryClient.invalidateQueries({ queryKey: ["my-subscriptions"] });
      trackPurchase({ value: created.quote.total, eventId: `custom_plan:${created.custom_plan_id}`, contentType: "plan", contentName: "Build Your Plan", numItems: created.quote.total_washes });
      writeDraft({});
      setDone({ washes: created.quote.total_washes, total: created.quote.total });
    },
    onError: (err) => {
      void queryClient.invalidateQueries({ queryKey: MY_CUSTOM_PLANS_QUERY_KEY });
      if (getErrorCode(err) === "PRICE_CHANGED") {
        setError("The price just changed. Please check the total and pay again.");
        void refetch();
        return;
      }
      if (err instanceof PaymentPendingConfirmation || err instanceof PaymentNeedsAttention) {
        setNote(err.message);
        return;
      }
      if (err instanceof PaymentFailed) {
        setError(`Payment failed — ${err.reason} You can try again.`);
        return;
      }
      if (err instanceof PaymentCancelled) {
        setError("Payment wasn't completed, so your plan hasn't started. You can try again.");
        return;
      }
      setError(paymentErrorMessage(err));
    },
  });

  const setCount = (serviceId: string, n: number) => {
    setCounts((c) => ({ ...c, [serviceId]: Math.max(0, Math.min(config?.max_per_service ?? 30, n)) }));
    setError("");
  };

  const goLogin = () => {
    writeDraft({ typeId: effectiveType, counts: valid, pincode: chosenSaved ? "" : pincode });
    navigate("/login", { state: { from: { pathname: "/app/plans/build", search: "" } } });
  };

  if (done) {
    return (
      <div id={id} className={`${BUILD_CARD} p-6 text-center`} data-testid="plan-built">
        <span className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-[#DCFCE7] text-[#15803D]">
          <Check className="h-6 w-6" strokeWidth={3} aria-hidden="true" />
        </span>
        <p className="mt-3 font-display text-[20px] font-extrabold" style={{ color: NAVY }}>
          Plan Active
        </p>
        <p className="mt-1 text-[14.5px]" style={{ color: MUTED }}>
          {done.washes} {done.washes === 1 ? "Wash" : "Washes"} · {INR(done.total)} Paid
        </p>
        <Link to="/app/subscriptions" className={`${BUILD_GOLD} mt-5`} style={{ color: NAVY }}>
          View My Plans
        </Link>
      </div>
    );
  }

  const needCar = isCustomer && !carId && !plateCanon;
  const canPay = !!quote && !quoteError && !pending && !pay.isPending && !needCar;

  return (
    <div id={id} className="space-y-6">
      <section>
        <p className={LABEL} style={{ color: MUTED }}>
          Where
        </p>
        {saved.length > 0 && (
          <div className="mt-2.5 flex flex-wrap gap-2" role="group" aria-label="Saved addresses">
            {saved.map((a) => {
              const on = chosenSaved?.id === a.id;
              return (
                <button
                  key={a.id}
                  type="button"
                  aria-pressed={on}
                  onClick={() => setAddressId(a.id)}
                  className={`h-11 rounded-full border px-4 text-[14.5px] font-semibold transition-colors ${on ? "border-[#0E1A33] bg-[#EEF4FF]" : "border-[#D6DEEA] bg-white hover:border-[#0E1A33]"}`}
                >
                  {a.label || "Home"} · {a.pincode}
                </button>
              );
            })}
            <button
              type="button"
              aria-pressed={!chosenSaved}
              onClick={() => setAddressId("other")}
              className={`h-11 rounded-full border px-4 text-[14.5px] font-semibold transition-colors ${!chosenSaved ? "border-[#0E1A33] bg-[#EEF4FF]" : "border-[#D6DEEA] bg-white hover:border-[#0E1A33]"}`}
            >
              Other Pincode
            </button>
          </div>
        )}
        {!chosenSaved && (
          <div className="mt-2.5">
            <input
              inputMode="numeric"
              autoComplete="postal-code"
              maxLength={6}
              value={pincode}
              onChange={(e) => setPincode(e.target.value.replace(/\D/g, "").slice(0, 6))}
              placeholder="Your Pincode"
              aria-label="Your pincode"
              className="h-12 w-full max-w-[220px] rounded-[14px] border border-[#D6DEEA] bg-white px-4 text-[16px] font-semibold tabular-nums outline-none focus:border-[#0E1A33]"
            />
          </div>
        )}
        {pinOk && !lookingUp && !covered && (
          <p className="mt-2 text-[14px] font-medium text-[#B91C1C]" role="status">
            We Don't Serve This Pincode Yet
          </p>
        )}
        {covered && (
          <p className="mt-2 text-[14px] font-semibold" style={{ color: MUTED }}>
            {city}
          </p>
        )}
      </section>

      {covered && (
        <>
          <section>
            <p className={LABEL} style={{ color: MUTED }}>
              Your Car
            </p>
            <div className="mt-2.5">
              <CarTypeChips types={types} typeId={effectiveType} onType={(t) => setTypeId(t)} />
            </div>
          </section>

          <section>
            <p className={LABEL} style={{ color: MUTED }}>
              Washes
            </p>
            <div className="mt-2.5">
              {menuLoading ? (
                <div className="h-[168px] animate-pulse rounded-[16px] bg-[#EEF1F5]" aria-busy="true" />
              ) : washes.length ? (
                <WashRows washes={washes} counts={valid} onCount={setCount} max={config?.max_per_service ?? 30} quote={quote} />
              ) : (
                <p className="rounded-[16px] bg-[#F6F8FC] px-4 py-5 text-[14.5px]" style={{ color: MUTED }}>
                  No Washes For This Car Here Yet
                </p>
              )}
              {!items.length && config && <TierHint tiers={config.tiers} />}
            </div>
          </section>

          <PlanSummary quote={quote} pending={pending} error={quoteError} />

          {isCustomer && quote && (
            <section>
              <p className={LABEL} style={{ color: MUTED }}>
                Car Number
              </p>
              {myCars.length > 0 && (
                <div className="mt-2.5 flex flex-wrap gap-2" role="group" aria-label="Your cars">
                  {myCars.map((v) => {
                    const on = carId === v.id;
                    return (
                      <button
                        key={v.id}
                        type="button"
                        aria-pressed={on}
                        onClick={() => setCarChoice(v.id)}
                        className={`h-11 rounded-full border px-4 text-[14.5px] font-semibold tabular-nums transition-colors ${on ? "border-[#0E1A33] bg-[#EEF4FF]" : "border-[#D6DEEA] bg-white hover:border-[#0E1A33]"}`}
                      >
                        {v.registration_number}
                      </button>
                    );
                  })}
                  <button
                    type="button"
                    aria-pressed={!carId}
                    onClick={() => setCarChoice("new")}
                    className={`h-11 rounded-full border px-4 text-[14.5px] font-semibold transition-colors ${!carId ? "border-[#0E1A33] bg-[#EEF4FF]" : "border-[#D6DEEA] bg-white hover:border-[#0E1A33]"}`}
                  >
                    Another Car
                  </button>
                </div>
              )}
              {!carId && (
                <input
                  value={plate}
                  onChange={(e) => setPlate(e.target.value.toUpperCase())}
                  placeholder="MP09AB1234"
                  aria-label="Car number plate"
                  autoCapitalize="characters"
                  className="mt-2.5 h-12 w-full max-w-[260px] rounded-[14px] border border-[#D6DEEA] bg-white px-4 text-[16px] font-semibold uppercase tabular-nums outline-none focus:border-[#0E1A33]"
                />
              )}
            </section>
          )}
        </>
      )}

      {note && (
        <p role="status" className="rounded-[14px] bg-[#EEF4FF] px-4 py-3 text-[14px] font-medium" style={{ color: NAVY }}>
          {note}
        </p>
      )}
      {error && (
        <p role="alert" className="rounded-[14px] bg-[#FEF2F2] px-4 py-3 text-[14px] font-medium text-[#B91C1C]">
          {error}
        </p>
      )}

      {isCustomer ? (
        <button type="button" className={BUILD_GOLD} style={{ color: NAVY }} disabled={!canPay} onClick={() => pay.mutate()} data-testid="plan-pay">
          {pay.isPending ? "Opening Payment…" : quote ? `Pay ${INR(quote.total)}` : "Pay"}
        </button>
      ) : user ? null : (
        <button type="button" className={BUILD_GOLD} style={{ color: NAVY }} disabled={!quote || !!quoteError || pending} onClick={goLogin} data-testid="plan-login">
          {quote ? `Log In To Pay ${INR(quote.total)}` : "Log In To Pay"}
        </button>
      )}
    </div>
  );
}
