/**
 * Build Your Plan — customer / visitor screen (founder 2026-12-18).
 *
 *   Build:    car type → washes and how many of each → live price in the
 *             visitor's CITY (no pincode, no login) → Continue.
 *   Checkout: name · mobile · car number · location → "Verify & Pay". A visitor
 *             is LOGGED IN right there (the normal mobile-code login, in a
 *             popup — a new number becomes an account with the typed name),
 *             then pays in the Razorpay modal on this same page; a signed-in
 *             customer skips name/mobile/code and goes straight to the modal.
 *             When the payment lands: "Plan Active", then the dashboard.
 *
 * The server prices everything (the serving center's city, that city's
 * discount tiers); this screen never works out a rupee.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, Check } from "lucide-react";
import { planBuilderApi, type PlanBuildCheckout, type PlanBuildCreateBody, type PlanBuildQuoteBody } from "../../api/planBuilder";
import { addressApi, vehicleApi } from "../../api/profile";
import { MY_CUSTOM_PLANS_QUERY_KEY } from "../../api/customPlansMe";
import { useAuth } from "../../context/AuthContext";
import { getErrorCode } from "../../lib/api-client";
import { trackInitiateCheckout, trackPurchase } from "../../lib/metaPixel";
import { PaymentCancelled, PaymentFailed, PaymentNeedsAttention, PaymentPendingConfirmation, paymentErrorMessage, payWithCreatedOrder } from "../../lib/razorpay";
import { validateIndianMobile, validateIndianPlate } from "../../lib/validators";
import { useCity } from "../customer/city/useCity";
import { LocationPicker, type LocationValue } from "../shared/LocationPicker";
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
import { PlanLoginModal } from "./PlanLoginModal";

const DRAFT_KEY = "blussit:build-plan";
/** After "Plan Active", how long before the dashboard opens by itself. */
const DASHBOARD_DELAY_MS = 3500;
const NAVY = "#0E1A33";
const MUTED = "#5F6878";
const LABEL = "text-[13px] font-extrabold uppercase tracking-[0.08em]";
const FIELD = "h-12 w-full rounded-[14px] border border-[#D6DEEA] bg-white px-4 text-[16px] font-semibold outline-none focus:border-[#0E1A33]";
const CHIP = "h-11 rounded-full border px-4 text-[14.5px] font-semibold transition-colors";
const chipOn = (on: boolean) => `${CHIP} ${on ? "border-[#0E1A33] bg-[#EEF4FF]" : "border-[#D6DEEA] bg-white hover:border-[#0E1A33]"}`;

interface Draft {
  typeId?: string;
  counts?: Record<string, number>;
  // What the visitor typed at checkout — kept so a refresh or a trip back doesn't lose it.
  name?: string;
  phone?: string;
  plate?: string;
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
  const isStaff = !!user && !isCustomer;
  const root = useRef<HTMLDivElement>(null);

  const draft = useMemo(readDraft, []);
  const [typeId, setTypeId] = useState(draft.typeId || "");
  const [counts, setCounts] = useState<Record<string, number>>(draft.counts || {});
  const [step, setStep] = useState<"build" | "checkout">("build");
  const [firstTotal, setFirstTotal] = useState<number | null>(null);

  // Checkout fields
  const [name, setName] = useState(draft.name || "");
  const [phone, setPhone] = useState(draft.phone || "");
  const [plate, setPlate] = useState(draft.plate || "");
  const [addressId, setAddressId] = useState<string | "new" | null>(null);
  const [carChoice, setCarChoice] = useState("");
  const [pinned, setPinned] = useState<LocationValue | null>(null);
  const [mapsUp, setMapsUp] = useState(true);
  const [pincode, setPincode] = useState("");
  const [otpOpen, setOtpOpen] = useState(false);
  const [note, setNote] = useState("");
  // What the visitor is paying for, frozen when they tapped "Verify & Pay" — the login in between
  // re-renders the whole screen as a customer, and the plan they agreed to must not move under it.
  const pending_ = useRef<{ createBody: PlanBuildCreateBody; name: string; phone: string; pinned: LocationValue | null } | null>(null);
  // The Razorpay order of the last try. A dismissed modal reopens THIS order (same plan, same total)
  // instead of saving a second plan and a second order.
  const openOrder = useRef<{ key: string; created: PlanBuildCheckout } | null>(null);
  const [error, setError] = useState("");
  const [done, setDone] = useState<{ washes: number; total: number } | null>(null);

  // The visitor's city: the one they chose, or the only city we serve. Several served and none chosen = a compact select.
  const cityState = useCity();
  const chosen = cityState.served.find((s) => cityState.same(s, cityState.city));
  const priceCity = chosen ?? (!cityState.city && cityState.served.length === 1 ? cityState.served[0] : "");
  const askCity = cityState.ready && cityState.served.length > 1;

  const types = useBuildTypes();
  const { data: config } = useBuildConfig(priceCity);
  const { data: menu, isLoading: menuLoading } = useBuildMenu(priceCity, true);
  const effectiveType = typeId && types.some((t) => t.id === typeId) ? typeId : types[0]?.id || "";
  const washes = useMemo(() => washesFor(menu, effectiveType), [menu, effectiveType]);

  // Counts only ever hold washes that exist for this car type in this city.
  const valid = useMemo(() => {
    const ids = new Set(washes.map((w) => w.id));
    return Object.fromEntries(Object.entries(counts).filter(([k, n]) => n > 0 && ids.has(k)));
  }, [counts, washes]);
  const items = itemsOf(valid);

  // Signed-in customers: saved addresses and cars.
  const { data: addresses } = useQuery({ queryKey: ["addresses"], queryFn: addressApi.list, enabled: isCustomer });
  const { data: vehicles } = useQuery({ queryKey: ["vehicles"], queryFn: vehicleApi.list, enabled: isCustomer });
  const saved = addresses ?? [];
  const chosenSaved = isCustomer && addressId !== "new" ? saved.find((a) => a.id === addressId) || (addressId === null ? saved.find((a) => a.is_default) || saved[0] : undefined) || null : null;
  const manualPin = /^\d{6}$/.test(pincode.trim()) ? pincode.trim() : "";

  // Where: a saved address, else the pin on the map, else a typed pincode (only when the map can't load).
  const where: Pick<PlanBuildQuoteBody, "address_id" | "address"> | null =
    step !== "checkout"
      ? null
      : chosenSaved
        ? { address_id: chosenSaved.id }
        : pinned
          ? { address: { latitude: pinned.latitude, longitude: pinned.longitude, pincode: pinned.pincode || undefined } }
          : !mapsUp && manualPin
            ? { address: { pincode: manualPin } }
            : null;

  const body: PlanBuildQuoteBody | null = effectiveType && items.length ? { vehicle_type_id: effectiveType, items, ...(where ?? (priceCity ? { city: priceCity } : {})) } : null;
  const { quote, error: quoteError, pending, refetch } = useBuildQuote(body);

  useEffect(() => {
    if (done) return; // a paid plan is never offered again from the draft
    writeDraft({ typeId: effectiveType, counts: valid, name, phone, plate });
  }, [done, effectiveType, valid, name, phone, plate]);

  // A plan with nothing left in it goes back to building.
  useEffect(() => {
    if (step === "checkout" && !items.length) setStep("build");
  }, [step, items.length]);

  const myCars = (vehicles ?? []).filter((v) => v.vehicle_type === effectiveType);
  const carId = isCustomer ? (carChoice && carChoice !== "new" ? carChoice : carChoice === "new" ? "" : myCars[0]?.id || "") : "";
  const plateCanon = validateIndianPlate(plate);
  const mobile = validateIndianMobile(phone);
  const located = !!where;

  const setCount = (serviceId: string, n: number) => {
    setCounts((c) => ({ ...c, [serviceId]: Math.max(0, Math.min(config?.max_per_service ?? 30, n)) }));
    setError("");
  };

  const toCheckout = () => {
    if (!quote) return;
    setFirstTotal(quote.total);
    setError("");
    setStep("checkout");
    root.current?.scrollIntoView({ block: "start", behavior: "smooth" });
  };

  const finished = (washesCount: number, total: number) => {
    void queryClient.invalidateQueries({ queryKey: MY_CUSTOM_PLANS_QUERY_KEY });
    void queryClient.invalidateQueries({ queryKey: ["my-subscriptions"] });
    writeDraft({});
    openOrder.current = null;
    pending_.current = null;
    setDone({ washes: washesCount, total });
  };

  // The plan as the customer agreed to it: the quote's total, the car and the place.
  const buildCreateBody = (): PlanBuildCreateBody | null => {
    if (!body || !quote || !where) return null;
    return { ...body, expected_total: quote.total, ...(carId ? { vehicle_id: carId } : { registration_number: plateCanon || "" }) };
  };

  // The in-page Razorpay modal — for a signed-in customer, and for a visitor right after the login popup.
  const pay = useMutation({
    mutationFn: async (job: { createBody: PlanBuildCreateBody; prefill: { name?: string | null; contact?: string | null } }) => {
      const key = JSON.stringify(job.createBody);
      // Same plan, same total as a try that was closed without paying: reopen ITS order.
      let created = openOrder.current?.key === key ? openOrder.current.created : null;
      if (!created) {
        trackInitiateCheckout({ value: job.createBody.expected_total, contentType: "plan", contentName: "Build Your Plan", numItems: job.createBody.items.reduce((n, i) => n + i.count, 0) });
        created = await planBuilderApi.create(job.createBody);
        openOrder.current = { key, created };
      }
      await payWithCreatedOrder(created, { name: user?.full_name ?? job.prefill.name, email: user?.email, contact: user?.phone ?? job.prefill.contact }, undefined, {
        onConfirming: () => setNote("Payment done — confirming it with the bank…"),
        onFailed: (reason) => setError(`Payment failed — ${reason}`),
      });
      return created;
    },
    onMutate: () => {
      setError("");
      setNote("");
    },
    onSuccess: (created) => {
      trackPurchase({ value: created.quote.total, eventId: `custom_plan:${created.custom_plan_id}`, contentType: "plan", contentName: "Build Your Plan", numItems: created.quote.total_washes });
      finished(created.quote.total_washes, created.quote.total);
    },
    onError: (err) => {
      void queryClient.invalidateQueries({ queryKey: MY_CUSTOM_PLANS_QUERY_KEY });
      // Only a closed or failed modal may reopen the same order; anything else starts fresh.
      if (!(err instanceof PaymentCancelled || err instanceof PaymentFailed)) openOrder.current = null;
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

  const detailsOk = !!quote && !quoteError && !pending && located && !!(carId || plateCanon) && (isCustomer || (name.trim().length >= 2 && !!mobile));
  const submit = () => {
    if (!detailsOk) {
      setError(
        !located ? "Choose where your car is washed." : !carId && !plateCanon ? "Enter your car number, like MP09AB1234." : !isCustomer && name.trim().length < 2 ? "Enter your name." : !isCustomer && !mobile ? "Enter a valid 10-digit mobile number." : "Check your plan first.",
      );
      return;
    }
    const createBody = buildCreateBody();
    if (!createBody) {
      setError("Check your plan first.");
      return;
    }
    if (isCustomer) {
      pay.mutate({ createBody, prefill: {} });
      return;
    }
    // A visitor: log in first (the popup), then pay — with exactly this plan.
    pending_.current = { createBody, name: name.trim(), phone: mobile || "", pinned };
    setError("");
    setOtpOpen(true);
  };

  // The login worked: keep what they typed in charge of the screen (a returning customer's saved car and
  // address must not replace it), leave them a saved address if they have none, and go on to the payment.
  const afterLogin = () => {
    setOtpOpen(false);
    const job = pending_.current;
    if (!job) return;
    setCarChoice("new");
    setAddressId("new");
    void rememberAddress(job.pinned, job.createBody.address?.pincode);
    pay.mutate({ createBody: job.createBody, prefill: { name: job.name, contact: job.phone } });
  };

  // Best effort, never in the way of the payment: a first-time customer gets the place they pinned as a saved address.
  const rememberAddress = async (pin: LocationValue | null, pin6?: string) => {
    if (!pin) return;
    try {
      if ((await addressApi.list()).length) return;
      await addressApi.create({
        label: "Home",
        line1: pin.formatted || [pin.area, pin.city].filter(Boolean).join(", ") || "Pinned location",
        city: pin.city || quote?.display_city || quote?.city || "",
        state: pin.state || "",
        pincode: pin.pincode || pin6 || "",
        latitude: pin.latitude,
        longitude: pin.longitude,
        is_default: true,
      });
      void queryClient.invalidateQueries({ queryKey: ["addresses"] });
    } catch {
      // not saved — the plan is unaffected
    }
  };

  const goLogin = () => {
    writeDraft({ typeId: effectiveType, counts: valid, name, phone, plate });
    navigate("/login", { state: { from: { pathname: "/app/plans/build", search: "" } } });
  };

  // Paid: a moment on "Plan Active", then the dashboard.
  useEffect(() => {
    if (!done) return;
    const t = setTimeout(() => navigate("/app"), DASHBOARD_DELAY_MS);
    return () => clearTimeout(t);
  }, [done, navigate]);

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
        <Link to="/app" className={`${BUILD_GOLD} mt-5`} style={{ color: NAVY }}>
          Go To My Dashboard
        </Link>
      </div>
    );
  }

  const busy = pay.isPending;
  const moved = step === "checkout" && located && firstTotal != null && !pending && quote && quote.total !== firstTotal;

  return (
    <div id={id} ref={root} className="scroll-mt-24 space-y-6">
      {step === "build" ? (
        <>
          {askCity && (
            <section>
              <label className={LABEL} style={{ color: MUTED }} htmlFor={`${id}-city`}>
                Your City
              </label>
              <select
                id={`${id}-city`}
                value={chosen ?? ""}
                disabled={cityState.save.isPending}
                onChange={(e) => e.target.value && cityState.save.mutate(e.target.value)}
                className={`${FIELD} mt-2.5 max-w-[260px]`}
              >
                <option value="">Select City</option>
                {cityState.served.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </section>
          )}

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

          {error && (
            <p role="alert" className="rounded-[14px] bg-[#FEF2F2] px-4 py-3 text-[14px] font-medium text-[#B91C1C]">
              {error}
            </p>
          )}

          {!isStaff && (
            <div className="space-y-2.5">
              <button type="button" className={BUILD_GOLD} style={{ color: NAVY }} disabled={!quote || !!quoteError || pending} onClick={toCheckout} data-testid="plan-continue">
                Continue
              </button>
              {!user && (
                <button type="button" onClick={goLogin} className="block w-full text-center text-[14px] font-semibold underline underline-offset-2" style={{ color: MUTED }}>
                  Already Have An Account? Log In
                </button>
              )}
            </div>
          )}
        </>
      ) : (
        <>
          <button
            type="button"
            onClick={() => {
              setStep("build");
              setError("");
            }}
            className="inline-flex items-center gap-1.5 text-[14.5px] font-semibold"
            style={{ color: MUTED }}
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" /> Edit Plan
          </button>

          <PlanSummary quote={quote} pending={pending} error={quoteError} />
          {moved && quote && (
            <p role="status" className="-mt-3 text-[13.5px] font-semibold" style={{ color: "#B45309" }}>
              {quote.display_city || quote.city ? `Price Updated For ${quote.display_city || quote.city}` : "Price Updated"}: {INR(firstTotal!)} → {INR(quote.total)}
            </p>
          )}

          {!isCustomer && (
            <section className="grid gap-3 sm:grid-cols-2">
              <label className="block">
                <span className={LABEL} style={{ color: MUTED }}>
                  Name
                </span>
                <input value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" maxLength={80} className={`${FIELD} mt-2.5`} />
              </label>
              <label className="block">
                <span className={LABEL} style={{ color: MUTED }}>
                  Mobile Number
                </span>
                <input
                  value={phone}
                  onChange={(e) => {
                    setPhone(e.target.value.replace(/[^\d+ ]/g, "").slice(0, 14));
                  }}
                  inputMode="tel"
                  autoComplete="tel-national"
                  placeholder="10-Digit Number"
                  className={`${FIELD} mt-2.5 tabular-nums`}
                />
              </label>
            </section>
          )}

          <section>
            <p className={LABEL} style={{ color: MUTED }}>
              Car Number
            </p>
            {isCustomer && myCars.length > 0 && (
              <div className="mt-2.5 flex flex-wrap gap-2" role="group" aria-label="Your cars">
                {myCars.map((v) => (
                  <button key={v.id} type="button" aria-pressed={carId === v.id} onClick={() => setCarChoice(v.id)} className={`${chipOn(carId === v.id)} tabular-nums`}>
                    {v.registration_number}
                  </button>
                ))}
                <button type="button" aria-pressed={!carId} onClick={() => setCarChoice("new")} className={chipOn(!carId)}>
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
                className={`${FIELD} mt-2.5 max-w-[260px] uppercase tabular-nums`}
              />
            )}
          </section>

          <section>
            <p className={LABEL} style={{ color: MUTED }}>
              Location
            </p>
            {isCustomer && saved.length > 0 && (
              <div className="mt-2.5 flex flex-wrap gap-2" role="group" aria-label="Saved addresses">
                {saved.map((a) => (
                  <button key={a.id} type="button" aria-pressed={chosenSaved?.id === a.id} onClick={() => setAddressId(a.id)} className={chipOn(chosenSaved?.id === a.id)}>
                    {a.label || "Home"} · {a.pincode}
                  </button>
                ))}
                <button type="button" aria-pressed={!chosenSaved} onClick={() => setAddressId("new")} className={chipOn(!chosenSaved)}>
                  New Address
                </button>
              </div>
            )}
            {!chosenSaved && (
              <div className="mt-2.5 space-y-2.5">
                {mapsUp ? (
                  <LocationPicker value={pinned} onChange={setPinned} onUnavailable={() => setMapsUp(false)} height="13rem" />
                ) : (
                  <input
                    inputMode="numeric"
                    autoComplete="postal-code"
                    maxLength={6}
                    value={pincode}
                    onChange={(e) => setPincode(e.target.value.replace(/\D/g, "").slice(0, 6))}
                    placeholder="Your Pincode"
                    aria-label="Your pincode"
                    className={`${FIELD} max-w-[220px] tabular-nums`}
                  />
                )}
              </div>
            )}
            {located && (quote?.display_city || quote?.city) && (
              <p className="mt-2 text-[14px] font-semibold" style={{ color: MUTED }}>
                {quote?.display_city || quote?.city}
              </p>
            )}
          </section>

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

          <button type="button" className={BUILD_GOLD} style={{ color: NAVY }} disabled={busy || !quote || !!quoteError || pending} onClick={submit} data-testid="plan-pay">
            {busy ? "Opening Payment…" : quote ? `${isCustomer ? "Pay" : "Verify & Pay"} ${INR(quote.total)}` : "Pay"}
          </button>
        </>
      )}

      {!isCustomer && !isStaff && (
        <PlanLoginModal
          open={otpOpen}
          phone={mobile || phone.trim()}
          name={name.trim()}
          onClose={() => setOtpOpen(false)}
          onEditNumber={() => setOtpOpen(false)}
          onLoggedIn={afterLogin}
        />
      )}
    </div>
  );
}
