import { AvailableCoupons } from "./AvailableCoupons";
import { useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import {
  ArrowLeft,
  ArrowRight,
  BadgeCheck,
  Banknote,
  Bike,
  CalendarDays,
  Car,
  CheckCircle2,
  Copy,
  CreditCard,
  Gift,
  Info,
  MapPin,
  Plus,
  ShieldCheck,
  SprayCan,
  Trash2,
  UserRound,
} from "lucide-react";
import { bookingPolicyApi, publicServicesQuery, coverageApi, serviceCenterApi, vehicleTypeApi, getSlotHolderKey } from "../../api/catalog";
import { bookingApi, type BookingQuotePayload, type ManagerLogPayload, type PhoneProof, type QuickBookingLine, type QuickBookingPayload } from "../../api/booking";
import { TIP_METHOD_LABELS, type TipMethod } from "../../api/staffBookings";
import { addressApi } from "../../api/profile";
import { adminServiceCenterApi } from "../../api/admin";
import { Button, DiscountBadge, Input, Modal, OfferTag, Select, Spinner, Switch, discountPercent } from "../ui";
import { Img } from "../ui/Img";
import { DiscountField, discountValue } from "../shared/DiscountField";
import { PaymentOutcomeField, emptyPaymentChoice, paymentChoiceProblem, type PaymentChoice } from "../shared/PaymentOutcomeField";
import { LocationPicker, INDORE_CENTER, type LocationValue } from "../shared/LocationPicker";
import { nextSlotCenter, previewSlotCenter } from "../../lib/slotCenter";
import { useCity } from "../customer/city/useCity";
import { useCityFromLink } from "../customer/city/useCityFromLink";
import { WizardShell, WizardStepHeader } from "../shared/WizardShell";
import { ServicePrepNotice } from "../shared/ServicePrepNotice";
import { needsWaterPower } from "../../lib/waterNotice";
import { UtilitiesAck } from "./UtilitiesAck";
import { QtyStepper } from "../shared/QtyStepper";
import { CustomerNamePhoneFields } from "../shared/CustomerNamePhoneFields";
import { TipMethodToggle } from "../shared/TipModal";
import { BookingOtpModal } from "./BookingOtpModal";
import { BookHero } from "./BookHero";
import { PickerField, PickerOption } from "./PickerField";
import { ServiceIncludesPopup, WhatsIncludedButton } from "./ServiceIncludesPopup";
import { SlotBoard } from "./SlotBoard";
import { useSlotHold } from "./useSlotHold";
import { CARD, CTA, FIELD, dayParts, vehicleLabel, vehicleMeta } from "./bookingTheme";
import { CoverageLeadInline } from "../public/CoverageLeadInline";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { getErrorCode, getErrorMessage, getErrorStatus, retryUnlessClientError } from "../../lib/api-client";
import { scrollToTopNow } from "../../lib/scroll";
import { stashThankYouToken } from "../../lib/thankYou";
import { bookingEventId, trackInitiateCheckout, trackPurchase } from "../../lib/metaPixel";
import { ensureGoogleMaps } from "../../lib/googleMaps";
import { daysAgoIST, format as formatDay, formatSlot, formatTime12, nowTimeIST, todayIST } from "../../lib/date";
import { PaymentCancelled, PaymentFailed, PaymentNeedsAttention, PaymentPendingConfirmation, paymentErrorMessage, payWithTicket, preloadCheckout } from "../../lib/razorpay";
import { PayOrCashDialog } from "./PayOrCashDialog";
import { ticketPayApi } from "../../api/payment";
import { validateIndianMobile, cleanMobileInput } from "../../lib/validators";
import { addonAllowed, addonKit, baseGroups, bikeTypeIds, eligibleFor, offeredAddons, variantCount, type BaseGroup } from "../../lib/serviceMix";
import { INR, parseIncludes, priceForType, priceView, titleCase } from "../public/landing/shared";
import { subscriptionApi } from "../../api/engagement";
import { CommissionFields, commissionError, commissionPayload, emptyCommissionDraft, useCenterPayCaptains, useCommissionEnabled, type CommissionDraft } from "../payroll/CommissionFields";
import type { WalletQuoteLines, WalletResultLines } from "../customer/money";
import type { Address, Service, TravelQuote, UserSubscription, VehicleTypeOption } from "../../types";
import { useDisplayCity, usePriceCity } from "../../hooks/usePublicServices";

/**
 * THE booking flow (2026-09 quick-booking model) — two steps, no account;
 * anonymous bookings end with a one-time-code popup (BookingOtpModal).
 *
 * Customers (public + customer modes) get the v2 page from the approved
 * mockup (figmav2bookingpage.jpeg):
 *   1. Book Your Car Wash — Car Type · Service · Date & Time pickers, the
 *      day strip + slot cards, and a Booking Summary with the server's
 *      price → Continue. Slots show before any address: they are the slots
 *      of the center serving central Indore (or the customer's saved
 *      address), and the seat is held from the moment it's picked.
 *   2. Confirm — address (saved one preselected, else the pin), name +
 *      phone for a guest, how to pay when there's a choice → Book
 *      (→ OTP popup for a guest). The address's own coverage check decides
 *      the center; if that moves the visit to a center where the picked
 *      time isn't open, the slots come back on this step to re-pick.
 * Managers keep the two-step wizard (vehicles → who/where/when/pay).
 *
 * One component, four seats:
 *   - "public":   anyone on /book — a profile is created silently from the
 *                 phone; login stays optional (OTP) for viewing history.
 *   - "customer": the same flow on /app/book, with name/phone/saved
 *                 addresses prefilled and a "use my plan" switch for every
 *                 vehicle a live plan covers (on by default).
 *   - "manager":  the same flow on a customer's behalf (phone-in bookings);
 *                 picking an existing customer brings their saved
 *                 addresses and plans.
 *
 * Deep links: ?service=<slug|id> preselects a service, ?subscription=<id>
 * (customer) opens the confirm step straight away with that plan's vehicle
 * type + service and the slots on it, ?repeat=<id> replays a past visit,
 * ?type=<vehicleTypeId> preselects that car type (active types only).
 *
 * Bikes keep the catalogue's per-bike pricing (base wash + N extra bikes
 * on ONE booking); every car of a type is its own booking on the visit —
 * exactly what the backend's group model expects.
 */
/** "manager-log": a job the manager already did himself — same vehicle/service
 *  picker, then who/where/when as it HAPPENED, saved directly as done. */
type Mode = "public" | "customer" | "manager" | "manager-log";

/** The v2 palette for shared pieces that read theme variables (spinners,
 *  the OTP popup, the coverage lead form) inside the customer flow. */
const V2_THEME = {
  "--color-primary": "#0A66F0",
  "--color-primary-dark": "#0852C4",
  "--color-primary-light": "#E8F0FE",
  "--color-secondary": "#FFDA05",
  "--color-secondary-light": "#FFF6D6",
  "--color-text-primary": "#0E1A33",
  "--color-text-secondary": "#5F6878",
} as CSSProperties;

/** One vehicle line as the customer builds it: type, how many, which
 *  base service (group key) and which add-ons. */
interface Draft {
  typeId: string;
  count: number;
  base: string | null;
  addons: string[];
}
const EMPTY_DRAFT: Draft = { typeId: "", count: 1, base: null, addons: [] };

// "error" = the check itself failed (network/server) — never shown as "not in your area".
type Coverage = "idle" | "checking" | "covered" | "uncovered" | "error";

const STEPS = ["What Are We Washing?", "Where And When?"];
const LOG_STEPS = ["What Was Washed?", "Who, Where And When?"];

// Manager / log wizard only (the customer flows use the v2 page below).
/** The wizard's one key action — the v2 yellow CTA (navy text). */
const MGR_CTA =
  "inline-flex h-11 min-w-[150px] items-center justify-center gap-2 rounded-[12px] bg-[#FFDA05] px-5 text-sm font-bold text-[#0E1A33] shadow-sm transition hover:bg-[#F0CC00] disabled:cursor-not-allowed disabled:opacity-50 disabled:shadow-none";
const SECTION_LABEL = "mb-2 text-sm font-semibold text-[#0E1A33]";

/** Every pickable box and chip in the manager wizard — the v2 booking look:
 *  blue border + light blue tint when chosen, a quiet hairline otherwise. */
function choiceClass(on: boolean): string {
  return `border transition-colors ${
    on ? "border-[#0A66F0] bg-[#E8F0FE] text-[#0E1A33] ring-1 ring-[#0A66F0]" : "border-[#E4E9F1] bg-white text-[#0E1A33] hover:border-[#C9D6EA]"
  }`;
}

/** The latest value once it has stopped changing for `ms` — a string, so an
 *  equal payload rebuilt on every render never restarts the timer. */
function useSettled(value: string, ms: number): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), ms);
    return () => window.clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

function priceFor(s: Service, vt: string): number {
  return s.vehicle_type_prices?.[vt] ?? s.price;
}
function firstWashPriceFor(s: Service, vt: string): number | null {
  return s.vehicle_type_discounted_prices?.[vt] ?? s.discounted_price ?? null;
}

/** The area check itself failed (network/server) — say so, never "not in your area". */
function CoverageFailed({ onRetry }: { onRetry: () => void }) {
  return (
    <p className="text-[13px] text-[#5F6878]" role="alert">
      Couldn't check your area —{" "}
      <button type="button" onClick={onRetry} className="font-semibold text-[#0A66F0] hover:underline">
        Try Again
      </button>
    </p>
  );
}

/** A catalogue read that failed — a muted line with a retry, instead of a
 *  "Loading…" that never ends or an empty list that looks like a fact. */
function LoadFailed({ what, busy, onRetry, className = "" }: { what: string; busy: boolean; onRetry: () => void; className?: string }) {
  return (
    <p className={`text-[13px] text-[#5F6878] ${className}`} role="alert">
      Couldn't load {what}.{" "}
      <button type="button" onClick={onRetry} disabled={busy} className="font-semibold text-[#0A66F0] hover:underline disabled:opacity-60">
        {busy ? "Trying…" : "Try Again"}
      </button>
    </p>
  );
}

/** What the pay-right-after-booking step needs to carry between attempts. */
interface PayContext {
  ticket: string;
  name: string;
  phone: string;
  total: number;
  eventId: string;
  label: string;
  cars: number;
  slotLabel: string;
  /** The /thank-you router state for this booking, as booked (awaiting payment). */
  base: Record<string, unknown>;
}

export function QuickBookFlow({ mode, layout }: { mode: Mode; layout?: "page" | "app" }) {
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const { user } = useAuth();
  useCityFromLink();
  const { push: pushToast } = useToast();
  const queryClient = useQueryClient();
  const isCustomer = mode === "customer";
  const isLog = mode === "manager-log";
  const isManager = mode === "manager" || isLog;
  const queuePath = user?.role === "admin" ? "/admin/bookings" : "/manager/bookings";
  // Whether the first-wash price applies is the server's call (by phone,
  // platform-wide) — it arrives with the quote below. Until then a guest is
  // assumed new and everyone else isn't.
  const [firstWashKnown, setFirstWashKnown] = useState<boolean | null>(null);
  const showFirstWash = firstWashKnown ?? (mode === "public" && !user);

  const {
    data: vehicleTypes,
    isError: typesFailed,
    isFetching: typesFetching,
    refetch: refetchTypes,
  } = useQuery({ queryKey: ["vehicle-types"], queryFn: () => vehicleTypeApi.list(), staleTime: 5 * 60 * 1000 });
  const { data: policy } = useQuery({ queryKey: ["booking-policy"], queryFn: bookingPolicyApi.get, staleTime: 5 * 60 * 1000 });
  const { data: myAddresses, isError: addressesFailed } = useQuery({ queryKey: ["addresses"], queryFn: addressApi.list, enabled: isCustomer });
  const { data: myPasses, isError: passesFailed } = useQuery({ queryKey: ["my-subscriptions"], queryFn: subscriptionApi.mySubscriptions, enabled: isCustomer });

  const types: VehicleTypeOption[] = useMemo(
    () => (vehicleTypes || []).filter((t) => t.is_active !== false).sort((a, b) => a.display_order - b.display_order),
    [vehicleTypes]
  );
  const bikeIds = useMemo(() => bikeTypeIds(types), [types]);
  const maxVehicles = policy?.max_vehicles_per_booking || 5;

  // ---- step 1 state ------------------------------------------------------
  const [step, setStep] = useState(0);
  // Vehicles already added to the visit, plus the one being edited now.
  const [added, setAdded] = useState<Draft[]>([]);
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  // Customer "Book now" on a pass (?subscription=): the pass it came from,
  // shown as a summary on the address step — or why it couldn't be used.
  const [planIntro, setPlanIntro] = useState<string | null>(null);
  const [planIssue, setPlanIssue] = useState("");
  // Customer flows: the slots also show on the confirm step — when it was
  // opened without one (a plan's "Book now") or the address moved the
  // visit to a center where the picked time isn't open.
  const [confirmSlots, setConfirmSlots] = useState(false);

  // ---- step 2 state ------------------------------------------------------
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  // Manager modes only: set when an existing customer is picked from the
  // typeahead, so their saved addresses and active passes can be offered.
  const [pickedCustomerId, setPickedCustomerId] = useState<string | null>(null);
  // Per-line (index into `lines`) override of whether a matched pass is
  // actually used — absent = default to true (use it). Reset whenever the
  // line list is reshuffled, so an index always means the same line.
  const [subscriptionOverride, setSubscriptionOverride] = useState<Record<number, boolean>>({});
  // Which pass a line was told to use (id) when the customer has more than one
  // that fits — absent = the server's deterministic default.
  const [passPick, setPassPick] = useState<Record<number, string>>({});
  useEffect(() => {
    setSubscriptionOverride({});
    setPassPick({});
  }, [pickedCustomerId]);
  // Whether line i uses the customer's pass. Booking: on unless switched
  // off. Log A Done Job: OFF unless ticked — a pass is only used when the
  // manager says so (the server only draws on one when use_subscription is true).
  const planOn = (i: number) => (isLog ? subscriptionOverride[i] === true : subscriptionOverride[i] !== false);
  // null = nothing chosen yet (a default may be preselected), "" = "New address".
  const [savedAddressId, setSavedAddressId] = useState<string | null>(null);
  const [pinned, setPinned] = useState<LocationValue | null>(null);
  const [mapsUp, setMapsUp] = useState(true);
  const [typedAddress, setTypedAddress] = useState(false); // manager: type instead of pin
  const [line1, setLine1] = useState("");
  const [pincode, setPincode] = useState("");
  const [coverage, setCoverage] = useState<Coverage>("idle");
  const [checkedPincode, setCheckedPincode] = useState("");
  const [centerId, setCenterId] = useState("");
  const [centerCity, setCenterCity] = useState("");
  // The city the customer is told (their pick, or the pin's own city when it is in another city) — never the center's own name.
  const [displayCity, setDisplayCity] = useState("");
  const [centerState, setCenterState] = useState("");
  // An admin books (or logs a done job) into a center they pick; everyone else gets the one serving the address.
  const isAdmin = isManager && user?.role === "admin";
  const [staffCenter, setStaffCenter] = useState("");
  const { data: centerPage } = useQuery({ queryKey: ["booking-centers"], queryFn: () => adminServiceCenterApi.list({ active_only: true, page_size: 100 }), enabled: isAdmin });
  const centerOptions = centerPage?.data || [];
  const picked = centerOptions.find((c) => c.id === staffCenter);
  // A manager books at their own center, so its city's catalogue shows before any address is entered.
  const { data: ownCenter, isPending: ownCenterPending, fetchStatus: ownCenterFetch } = useQuery({
    queryKey: ["own-center-city", user?.service_center_id],
    queryFn: () => adminServiceCenterApi.get(user!.service_center_id!),
    enabled: isManager && !isAdmin && !!user?.service_center_id,
    staleTime: 5 * 60 * 1000,
  });
  // Prices follow the city of the center doing the job; until it is known, the app-wide chosen city.
  // A logged job is priced by the center logging it — never by whichever center the customer's saved address falls under.
  const flowCity = picked ? picked.location.city : isLog ? ownCenter?.location.city || "" : coverage === "covered" ? centerCity : ownCenter?.location.city || "";
  const appliedCity = usePriceCity();
  const previewCity = useDisplayCity();
  // Staff booking for a customer price by the center (appliedCity stays empty for them); anyone else, including an
  // admin previewing the public booking page, by the city picked in the header.
  const priceCity = isManager ? appliedCity : previewCity;
  // A customer's prices follow the city they CHOSE (the header picker) the moment they change it — never the center of a
  // saved address from before. Staff price by the center doing the job. With no city chosen the address decides.
  const askCity = isManager ? flowCity || priceCity : priceCity || flowCity;
  // (a failed read lets it fall back to the list rather than wait forever)
  const waitingForCenter = isManager && !isAdmin && !!user?.service_center_id && ownCenterPending && ownCenterFetch !== "idle";
  const {
    data: catalogue,
    isLoading: servicesAsking,
    isError: servicesFailed,
    isFetching: servicesFetching,
    refetch: refetchServices,
  } = useQuery({
    ...publicServicesQuery(askCity),
    // A manager's own center is known first, so the primary list is never fetched (and shown) in its place.
    enabled: !waitingForCenter,
    staleTime: 5 * 60 * 1000,
  });
  const servicesLoading = servicesAsking || waitingForCenter;
  // With no city to ask for, staff get the editor's list, which carries city-only services: they wait for the center.
  const unscoped = !flowCity && !priceCity && (user?.role === "admin" || user?.role === "manager");
  const services = useMemo(() => (catalogue?.data || []).filter((s) => s.is_active !== false && (!unscoped || s.primary_listed !== false)), [catalogue, unscoped]);
  // Distance quote from the coverage check that resolved the current address.
  const [travel, setTravel] = useState<TravelQuote | null>(null);
  const [date, setDate] = useState(todayIST());
  const [slot, setSlot] = useState("");
  const [paymentMethod, setPaymentMethod] = useState<"cash" | "online">("cash");
  // Log A Done Job: the same "How Was It Paid?" answer as Mark As Done (Cash / Online / Not Paid Yet). Defaults to Cash.
  const [logPay, setLogPay] = useState<PaymentChoice>(() => ({ ...emptyPaymentChoice(), outcome: "paid_cash" }));
  // The coupon the customer APPLIED (sent with the quote and the booking) and
  // the text they are still typing — so half-typed codes are never quoted.
  const [couponCode, setCouponCode] = useState("");
  const [couponDraft, setCouponDraft] = useState("");
  const [moreOpen, setMoreOpen] = useState(false);
  const [notes, setNotes] = useState("");
  // "I will provide Electricity & Water" — required to book (not for a waterless-only visit).
  const [utilitiesAck, setUtilitiesAck] = useState(false);
  const [ackError, setAckError] = useState(false);
  const [altName, setAltName] = useState("");
  const [altPhone, setAltPhone] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  // "You already have a booking…" — usually a retry after a lost response.
  const [duplicateBooking, setDuplicateBooking] = useState<{ id: string; number?: string } | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  // A different number: whatever the server said about the old one is stale.
  useEffect(() => {
    setFieldErrors((prev) => {
      if (!prev.phone) return prev;
      const next = { ...prev };
      delete next.phone;
      return next;
    });
  }, [phone]);
  const [otpOpen, setOtpOpen] = useState(false);
  // Online payment right after booking: the checkout opens at once; if it isn't completed the customer is offered
  // "Try Again" or "Pay On Delivery" (PayOrCashDialog) — never a dead end, never a page of its own.
  const [opening, setOpening] = useState(false);
  const [payFlow, setPayFlow] = useState<{ ctx: PayContext; reason?: string | null; info?: string | null } | null>(null);
  // Kept for a retry on the same number: a widget token stays reusable, and
  // the server only spends a classic code once the booking has passed its
  // checks (a spent one comes back "Invalid or expired code" → the popup).
  const [verified, setVerified] = useState<{ phone: string; proof: PhoneProof } | null>(null);
  const [otpError, setOtpError] = useState("");
  const [forceOtp, setForceOtp] = useState(false);
  // manager-log only: the clock time of the job, and the WhatsApp switch.
  const [logTime, setLogTime] = useState("");
  // Log mode: who washed it and their commission (optional).
  const [commission, setCommission] = useState<CommissionDraft>(emptyCommissionDraft);
  const commissionOn = useCommissionEnabled(isLog);
  useEffect(() => {
    if (isLog && (logPay.outcome === "paid_cash" || logPay.outcome === "paid_online")) setPaymentMethod(logPay.outcome === "paid_online" ? "online" : "cash");
  }, [isLog, logPay.outcome]);
  const payCaptains = useCenterPayCaptains(isLog && commissionOn);
  const [sendWhatsApp, setSendWhatsApp] = useState(true);
  const [discount, setDiscount] = useState("");
  // manager (not log) only: a variable amount for a request that isn't on the price list, and what it is for.
  const [extraAmount, setExtraAmount] = useState("");
  const [extraNote, setExtraNote] = useState("");
  // "Discount (If Any)" on a NEW staff booking (admin + manager): taken off right after it is booked, through the one discount writer.
  const [staffDiscount, setStaffDiscount] = useState("");
  const [staffDiscountReason, setStaffDiscountReason] = useState("");
  // Log mode: the tip the customer gave — added to the job's total and revenue.
  const [tip, setTip] = useState("");
  // How the tip itself was handed over (MONEY-2) — independent of the job's payment.
  const [tipMethod, setTipMethod] = useState<TipMethod>("cash");
  // Manager booking of a prepaid service: the pay link the customer was sent.
  const [sentLink, setSentLink] = useState<{ numbers: string; link: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const phoneRef = useRef<HTMLInputElement>(null);

  // ---- keep an unfinished booking for THIS browser tab ---------------------
  // Back button, a tap on the logo, a refresh — the customer comes back to
  // exactly where they were. sessionStorage on purpose: this tab only,
  // gone when it closes, never days-old state resurfacing.
  // Per signed-in person: on a shared device the next login must never see
  // the previous person's pin, phone or notes (logout also wipes these).
  const storageKey = `blussit:quickbook:${mode}:${user?.id || "guest"}`;
  const repeatId = searchParams.get("repeat");
  const serviceParam = searchParams.get("service") || searchParams.get("serviceId");
  const subscriptionParam = isCustomer ? searchParams.get("subscription") : null;
  // ?type=<vehicleTypeId> (garage "Book wash", home "Clean again"): that car type preselected.
  const typeParam = isManager ? null : searchParams.get("type");
  // ?date=YYYY-MM-DD (the holiday popup's "Book For 3 Oct"): open on that day.
  const dateParam = isManager ? null : searchParams.get("date");
  const [restored, setRestored] = useState(false);
  const restoreAddressRef = useRef<null | { pinned: LocationValue | null; savedAddressId: string | null; pincode: string; typed: boolean; slot: string }>(null);
  const skipAutoDateRef = useRef(false);
  useEffect(() => {
    // A deep link starts a fresh booking instead of resuming the last one.
    if (repeatId || serviceParam || subscriptionParam || typeParam) {
      setRestored(true);
      return;
    }
    try {
      const raw = sessionStorage.getItem(storageKey);
      const saved = raw ? JSON.parse(raw) : null;
      if (saved && Date.now() - (saved.at || 0) < 3 * 60 * 60 * 1000) {
        setStep(saved.step === 1 ? 1 : 0);
        setAdded(Array.isArray(saved.added) ? saved.added : []);
        setDraft(saved.draft && typeof saved.draft === "object" ? { ...EMPTY_DRAFT, ...saved.draft } : EMPTY_DRAFT);
        if (isCustomer && typeof saved.planIntro === "string") setPlanIntro(saved.planIntro);
        if (!isCustomer) {
          setName(saved.name || "");
          setPhone(saved.phone || "");
          setPickedCustomerId(typeof saved.pickedCustomerId === "string" ? saved.pickedCustomerId : null);
        }
        // A manager's saved address only means something with its customer.
        const savedAddr: string | null = isCustomer || saved.pickedCustomerId ? saved.savedAddressId ?? null : null;
        setSavedAddressId(savedAddr);
        setPinned(saved.pinned || null);
        setTypedAddress(!!saved.typedAddress);
        setLine1(saved.line1 || "");
        setPincode(saved.pincode || "");
        if (saved.date) setDate(saved.date);
        setSlot(saved.slot || "");
        setConfirmSlots(!!saved.confirmSlots);
        setPaymentMethod(saved.paymentMethod === "online" ? "online" : "cash");
        if (saved.paymentMethod === "online") setLogPay({ ...emptyPaymentChoice(), outcome: "paid_online" });
        setCouponCode(saved.couponCode || "");
        setNotes(saved.notes || "");
        setLogTime(typeof saved.logTime === "string" ? saved.logTime : "");
        setSendWhatsApp(saved.sendWhatsApp !== false);
        setDiscount(typeof saved.discount === "string" ? saved.discount : "");
        setExtraAmount(typeof saved.extraAmount === "string" ? saved.extraAmount : "");
        setExtraNote(typeof saved.extraNote === "string" ? saved.extraNote : "");
        setTip(typeof saved.tip === "string" ? saved.tip : "");
        setTipMethod(saved.tipMethod === "online" ? "online" : "cash");
        setAltName(saved.altName || "");
        setAltPhone(saved.altPhone || "");
        setMoreOpen(!!(saved.notes || saved.altName || saved.altPhone));
        restoreAddressRef.current = {
          pinned: saved.pinned || null,
          savedAddressId: savedAddr,
          pincode: saved.pincode || "",
          typed: !!saved.typedAddress,
          // Customer flows keep their slot through an address change; the
          // console wizard clears it with the address and puts it back after.
          slot: isManager ? saved.slot || "" : "",
        };
        if (saved.slot) skipAutoDateRef.current = true;
      }
    } catch {
      // ignore a corrupt/blocked store — start fresh
    }
    setRestored(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    if (!restored || repeatId) return;
    try {
      sessionStorage.setItem(
        storageKey,
        JSON.stringify({ at: Date.now(), step, added, draft, planIntro, name, phone, pickedCustomerId, savedAddressId, pinned, typedAddress, line1, pincode, date, slot, confirmSlots, paymentMethod, couponCode, notes, altName, altPhone, logTime, sendWhatsApp, discount, tip, tipMethod })
      );
    } catch {
      // storage unavailable — nothing to keep
    }
  }, [restored, repeatId, storageKey, step, added, draft, planIntro, name, phone, pickedCustomerId, savedAddressId, pinned, typedAddress, line1, pincode, date, slot, confirmSlots, paymentMethod, couponCode, notes, altName, altPhone, logTime, sendWhatsApp, discount, tip, tipMethod, extraAmount, extraNote]);

  useEffect(() => {
    if (!restored || !dateParam || !/^\d{4}-\d{2}-\d{2}$/.test(dateParam) || dateParam < todayIST()) return;
    setDate(dateParam);
    setSlot("");
  }, [restored, dateParam]);

  useEffect(() => {
    scrollToTopNow();
  }, [step]);

  // The address step needs Google Maps (config call + ~300 KB script + its
  // libraries). Start that while the customer is still choosing their
  // vehicle and service, so step 2 opens with the map already there instead
  // of a spinner. Loads once; a no-op when maps aren't configured.
  useEffect(() => {
    if (isLog) return;
    const timer = window.setTimeout(() => void ensureGoogleMaps(), 800);
    return () => window.clearTimeout(timer);
  }, [isLog]);

  // A signed-in customer books as themselves — name/phone come from the
  // account, and their default address is preselected.
  useEffect(() => {
    if (isCustomer && user) {
      setName(user.full_name || "");
      setPhone(user.phone || "");
    }
  }, [isCustomer, user]);
  // Saved addresses on offer: the customer's own, or (manager) the picked
  // customer's — so a repeat customer's visit reuses the address on file.
  const { data: customerAddresses } = useQuery({
    queryKey: ["customer-addresses", pickedCustomerId],
    // 404 = a customer new to this center: no saved addresses, not an error.
    queryFn: () => addressApi.forCustomer(pickedCustomerId as string).catch((e) => (getErrorStatus(e) === 404 ? [] : Promise.reject(e))),
    enabled: isManager && !!pickedCustomerId,
  });
  const savedAddresses = isCustomer ? myAddresses : isManager && pickedCustomerId ? customerAddresses : undefined;
  useEffect(() => {
    if (!savedAddresses?.length || savedAddressId !== null) return;
    const def = savedAddresses.find((a) => a.is_default) || savedAddresses[0];
    // A job already done needs no coverage check — just remember the address.
    if (isLog) setSavedAddressId(def.id);
    else void chooseSavedAddress(def);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [savedAddresses, savedAddressId]);
  /** Manager: a different (or no) customer — their saved address no longer applies. */
  const pickCustomer = (id: string | null) => {
    setPickedCustomerId(id);
    if (savedAddressId) resetCoverage();
    if (savedAddressId !== null) setSavedAddressId(null);
  };

  // "Book again" — replay a previous booking's vehicles/services/address.
  const { data: repeatBooking } = useQuery({
    queryKey: ["booking", repeatId],
    queryFn: () => bookingApi.get(repeatId!),
    enabled: isCustomer && !!repeatId,
  });
  const { data: repeatGroup } = useQuery({
    queryKey: ["booking-group", repeatBooking?.booking_group_id],
    queryFn: () => bookingApi.getGroup(repeatBooking!.booking_group_id!),
    enabled: isCustomer && !!repeatBooking?.booking_group_id,
  });
  // Each half applies ONCE — a later refetch (window focus) must never
  // overwrite what the customer has changed since.
  const repeatLinesDone = useRef(false);
  const repeatAddressDone = useRef(false);
  useEffect(() => {
    if (!repeatBooking || !services.length || !types.length) return;
    if (repeatBooking.booking_group_id && !repeatGroup) return;
    if (!repeatLinesDone.current) {
    repeatLinesDone.current = true;
    const cars = repeatGroup || [repeatBooking];
    const drafts: Draft[] = [];
    for (const car of cars) {
      const vt = car.vehicle_type || car.vehicle_snapshot?.vehicle_type;
      if (!vt) continue;
      const svc = (car.service_ids || []).map((id) => services.find((s) => s.id === id)).filter(Boolean) as Service[];
      const base = svc.find((s) => !s.is_addon);
      if (!base) continue;
      const addons = svc.filter((s) => s.is_addon && !isBikeLine(s)).map((s) => s.id);
      const extraBikes = svc.filter((s) => s.is_addon && isBikeLine(s)).reduce((n, s) => n + (car.service_quantities?.[s.id] || 1), 0);
      const key = base.variant_group || base.id;
      // Identical cars collapse into one line with a higher count.
      const same = drafts.find((d) => d.typeId === vt && d.base === key && d.addons.join(",") === addons.join(","));
      if (same && !bikeIds.has(vt)) same.count += 1;
      else drafts.push({ typeId: vt, count: bikeIds.has(vt) ? variantCount(base) + extraBikes : 1, base: key, addons });
    }
    if (drafts.length) {
      // The last vehicle sits in the editor (its pickers show it), the rest
      // as added lines — a one-car repeat looks exactly like a fresh pick.
      setAdded(drafts.slice(0, -1));
      setDraft(drafts[drafts.length - 1]);
    }
    }
    // Wins over the default address even when the default's coverage check
    // is still in flight — chooseSavedAddress is latest-wins.
    if (!repeatAddressDone.current && isCustomer && myAddresses) {
      repeatAddressDone.current = true;
      const addr = myAddresses.find((a) => a.id === repeatBooking.address_id);
      if (addr) void chooseSavedAddress(addr);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repeatBooking, repeatGroup, services, types, myAddresses]);

  // ?service= / ?subscription= deep links — applied once the catalogue (and,
  // for a plan, the customer's plans) are in, then dropped from the URL so a
  // refresh resumes the booking instead of starting it over.
  const [preferredBase, setPreferredBase] = useState<string | null>(null);
  const deepLinkDone = useRef(false);
  useEffect(() => {
    if (deepLinkDone.current || (!serviceParam && !subscriptionParam && !typeParam) || !services.length || !types.length) return;
    // A failed plans call must not leave the deep link waiting forever.
    if (subscriptionParam && !myPasses && !passesFailed) return;
    deepLinkDone.current = true;
    if (subscriptionParam) {
      // "Book now" on a pass: when its vehicle type and service are both on
      // sale, the "what" is already answered — straight to where & when.
      // Otherwise say so and let the customer pick; never guess a service
      // (a wrong one would silently skip the pass and charge full price).
      const sub = myPasses?.find((p) => p.id === subscriptionParam);
      // A pass bought for ONE car is never applied to a by-type booking —
      // it books on the plans page's car-bound sheet instead.
      if (sub && sub.vehicle_id && sub.service_id && !sub.society_id) {
        navigate(`/app/subscriptions?book=${sub.id}`, { replace: true });
        return;
      }
      const typeId = sub?.vehicle_type && types.some((t) => t.id === sub.vehicle_type) ? sub.vehicle_type : "";
      const svc = sub?.service_id ? services.find((s) => s.id === sub.service_id && !s.is_addon) : undefined;
      const usable = !!sub && sub.effective_status === "active" && (sub.remaining_service_count ?? 0) > 0;
      let resolved = false;
      if (sub && usable && typeId && svc) {
        // A bike pass covers one exact bike-count variant — book that count.
        const fromPass: Draft = { typeId, count: bikeIds.has(typeId) ? variantCount(svc) : 1, base: svc.variant_group || svc.id, addons: [] };
        if (lineFor(fromPass)?.payload?.service_ids.includes(svc.id)) {
          setAdded([]);
          setDraft(fromPass);
          setPlanIntro(sub.id);
          setPlanIssue("");
          setConfirmSlots(true);
          setStep(1);
          resolved = true;
        }
      }
      if (!resolved) {
        setPlanIntro(null);
        setDraft(typeId ? { typeId, count: 1, base: null, addons: [] } : EMPTY_DRAFT);
        setPlanIssue(
          sub?.renewal_pending
            ? "Your pass is renewing — pick a service to book as usual."
            : sub && sub.effective_status !== "active"
            ? "This pass has ended — pick a service to book as usual."
            : sub && !usable
              ? "This pass has no washes left right now — pick a service to book as usual."
              : "We couldn't load your pass — pick your service and we'll apply it if it matches."
        );
      }
    } else {
      const mains = services.filter((s) => !s.is_addon);
      // Slug first; older shared links carry the id.
      const svc = serviceParam ? mains.find((s) => s.slug === serviceParam) || mains.find((s) => s.id === serviceParam) : undefined;
      const key = svc ? svc.variant_group || svc.id : null;
      if (key) setPreferredBase(key);
      // Only an active vehicle type counts (`types` holds just those); anything else is ignored.
      const linkedType = typeParam && types.some((t) => t.id === typeParam) ? typeParam : "";
      if (linkedType) {
        const sold = !!key && baseGroups(services, linkedType).some((g) => g.key === key);
        setDraft({ typeId: linkedType, count: 1, base: sold ? key : null, addons: [] });
      } else if (svc && key) {
        const eligible = types.filter((t) => eligibleFor(svc, t.id));
        if (eligible.length === 1) setDraft({ typeId: eligible[0].id, count: 1, base: key, addons: [] });
      }
    }
    const next = new URLSearchParams(searchParams);
    ["service", "serviceId", "subscription", "type"].forEach((k) => next.delete(k));
    setSearchParams(next, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [serviceParam, subscriptionParam, typeParam, services, types, myPasses, passesFailed]);

  function isBikeLine(s: Service): boolean {
    return !!s.is_addon && /bike|scooter|two.?wheeler/i.test(s.name) && !/polish/i.test(s.name);
  }

  // ---- lines ---------------------------------------------------------------
  const draftReady = !!draft.typeId && !!draft.base;
  // The visit = every added vehicle + the one being edited (once it's
  // complete) — "Continue" never forces an empty editor to be filled.
  const drafts: Draft[] = draftReady ? [...added, draft] : added;
  const totalVehicles = drafts.reduce((n, d) => n + d.count, 0);

  interface Line {
    draft: Draft;
    type: VehicleTypeOption;
    count: number;
    isBike: boolean;
    groups: BaseGroup[];
    base: Service | null;
    kit: ReturnType<typeof addonKit>;
    addons: Service[];
    subtotal: number;
    regularSubtotal: number;
    baseUnitPrice: number;
    payload: QuickBookingLine | null;
    services: Service[];
  }

  const unit = (s: Service, vt: string) => {
    const regular = priceFor(s, vt);
    if (!showFirstWash) return regular;
    const first = firstWashPriceFor(s, vt);
    return first != null && first < regular ? first : regular;
  };
  const lineFor = (d: Draft): Line | null => {
    const t = types.find((x) => x.id === d.typeId);
    if (!t) return null;
    const count = d.count;
    const isBike = bikeIds.has(t.id);
    const groups = baseGroups(services, t.id);
    const c = d;
    const group = groups.find((g) => g.key === c.base) || null;
    return (() => {
        // Bikes: the count IS the bike count — base wash + (count-1) extra
        // bikes on one booking (the catalogue's per-bike pricing), or the
        // exact variant when the group sells one for that count.
        const exact = group && isBike ? group.variants.find((v) => variantCount(v) === count) : undefined;
        const base: Service | null = group ? exact || group.primary : null;
        const kit = addonKit(services, t.id, bikeIds, base ? [base.id] : undefined);
        const extraBikes = base && isBike && !exact && kit.addBike ? Math.max(0, count - variantCount(base)) : 0;
        const addons = (c.addons.map((id) => services.find((s) => s.id === id)).filter(Boolean) as Service[]).filter((a) => !base || addonAllowed(a, [base.id], t.id));
        const perUnit = (s: Service) => unit(s, t.id);
        const perUnitRegular = (s: Service) => priceFor(s, t.id);
        // No per-bike extra sold with this wash (and no variant for the count): each bike is its own wash.
        const bikesApart = isBike && !!base && !exact && !kit.addBike && count > variantCount(base);
        let subtotal = 0;
        let regularSubtotal = 0;
        const serviceIds: string[] = [];
        const quantities: Record<string, number> = {};
        if (base) {
          serviceIds.push(base.id);
          subtotal += perUnit(base);
          regularSubtotal += perUnitRegular(base);
          if (extraBikes > 0 && kit.addBike) {
            serviceIds.push(kit.addBike.id);
            quantities[kit.addBike.id] = extraBikes;
            subtotal += perUnit(kit.addBike) * extraBikes;
            regularSubtotal += perUnitRegular(kit.addBike) * extraBikes;
          }
          for (const a of addons) {
            serviceIds.push(a.id);
            // Bike polish is per bike; every other add-on is one per vehicle.
            const qty = isBike && kit.bikePolish && a.id === kit.bikePolish.id && !bikesApart ? count : 1;
            if (qty > 1) quantities[a.id] = qty;
            subtotal += perUnit(a) * qty;
            regularSubtotal += perUnitRegular(a) * qty;
          }
        }
        // Cars: every car of this type is its own booking with the same service.
        const quantity = isBike && !bikesApart ? 1 : count;
        const lineServices = base ? [base, ...(extraBikes > 0 && kit.addBike ? [kit.addBike] : []), ...addons] : [];
        return {
          draft: d,
          type: t,
          count,
          isBike,
          groups,
          base,
          kit,
          addons,
          subtotal: subtotal * quantity,
          regularSubtotal: regularSubtotal * quantity,
          // What ONE matching pass actually waives on this line — the base
          // service's own per-unit price, same figure the backend's
          // _subscription_discount computes (add-ons/extra-bikes never
          // waived). Used to price the "use the plan" switch.
          baseUnitPrice: base ? perUnit(base) : 0,
          payload: base ? { vehicle_type: t.id, quantity, service_ids: serviceIds, service_quantities: quantities } : null,
          services: lineServices,
        };
    })();
  };

  // eslint-disable-next-line react-hooks/exhaustive-deps
  const lines: Line[] = useMemo(() => drafts.map(lineFor).filter(Boolean) as Line[], [drafts, types, services, bikeIds, showFirstWash]);

  const summary = lines.map((l) => `${l.count} ${titleCase(l.type.name)}${l.base ? ` · ${titleCase(l.base.name)}` : ""}`).join("  +  ");
  const lineLabel = (l: Line) => `${l.count > 1 ? `${l.count} × ` : ""}${titleCase(l.type.name)}${l.base ? ` · ${titleCase(l.base.name)}` : ""}`;

  // The plans that can pay for this visit: the signed-in customer's own, or
  // (manager) the picked customer's.
  const { data: customerPasses } = useQuery({
    queryKey: ["customer-active-passes", pickedCustomerId],
    // 404 = a customer new to this center: no plans here, not an error.
    queryFn: () => subscriptionApi.forCustomer(pickedCustomerId as string).catch((e) => (getErrorStatus(e) === 404 ? [] : Promise.reject(e))),
    enabled: isManager && !!pickedCustomerId,
  });
  const passes = isCustomer ? myPasses : isManager && pickedCustomerId ? customerPasses : undefined;
  // EVERY pass that can pay for a wash right now — standard, custom and
  // society (the server marks the ones that can't with `usable: false` and
  // a reason, which the manager sees under "Other Plans").
  const usablePasses = useMemo(
    () =>
      (passes || []).filter(
        (p) => p.usable !== false && p.effective_status === "active" && (p.remaining_service_count ?? 0) > 0 && (!!p.service_id || (p.covers?.length ?? 0) > 0)
      ),
    [passes]
  );
  // Auto-matching mirrors the server's: standard passes only — a custom or
  // society pass is never applied on its own (SOC-4), only when chosen.
  const passFor = (typeId: string, serviceIds: string[], taken: Set<string>) =>
    usablePasses.find((p) => !taken.has(p.id) && !p.explicit_only && p.vehicle_type === typeId && serviceIds.includes(p.service_id as string));
  /** Does this pass still have a wash of any of these services? */
  const passCovers = (p: UserSubscription, serviceIds: string[]) =>
    p.covers?.length ? p.covers.some((c) => c.remaining > 0 && serviceIds.includes(c.service_id)) : serviceIds.includes(p.service_id as string);
  // The plans a line can choose between: one car at a time (a named car + pass
  // is exactly one booking), every usable pass of the line's type that covers
  // one of its services.
  const passCandidates = (line: Line): UserSubscription[] =>
    line.payload && line.payload.quantity === 1
      ? usablePasses.filter((p) => p.vehicle_type === line.type.id && passCovers(p, line.payload!.service_ids))
      : [];
  interface LineMatch {
    /** The passes this line would use, one per car. */
    subs: UserSubscription[];
    /** Units of the payload (a bike line is ONE booking however many bikes) a pass covers. */
    coveredCount: number;
    /** The "use the plan" switch — a line switched off claims no pass. */
    on: boolean;
  }
  // Mirrors the backend's _cars_for_lines exactly: lines in order, each car
  // takes the first unused pass for its vehicle type whose service is on the
  // line, and one pass covers one car per booking.
  const lineMatches: (LineMatch | null)[] = lines.map(() => null);
  {
    const taken = new Set<string>();
    lines.forEach((line, i) => {
      if (!line.payload) return;
      const picked = passPick[i] ? passCandidates(line).find((p) => p.id === passPick[i] && !taken.has(p.id)) : undefined;
      const on = picked ? subscriptionOverride[i] !== false : planOn(i);
      const mine = new Set(taken);
      const subs: UserSubscription[] = [];
      if (picked) subs.push(picked);
      else
        for (let n = 0; n < line.payload.quantity; n++) {
          const sub = passFor(line.type.id, line.payload.service_ids, mine);
          if (!sub) break;
          mine.add(sub.id);
          subs.push(sub);
        }
      if (on) subs.forEach((sub) => taken.add(sub.id));
      if (subs.length) lineMatches[i] = { subs, coveredCount: subs.length, on };
    });
  }
  /** Cars on each line the plan actually pays for. */
  const coveredUnits = lineMatches.map((m) => (m?.on ? m.coveredCount : 0));
  const lineCost = (i: number) => lines[i].subtotal - coveredUnits[i] * lines[i].baseUnitPrice;
  // What one pass waives is the base service's own price — add-ons and extra
  // bikes are always paid (same figure as the backend's _subscription_discount).
  const passSavings = lines.reduce((sum, line, i) => sum + coveredUnits[i] * line.baseUnitPrice, 0);
  /** Services still on the bill — a base service every car of which is plan-covered isn't. */
  const billed = lines.flatMap((line, i) =>
    line.services.filter((s) => s.id !== line.base?.id || coveredUnits[i] < (line.payload?.quantity ?? 1))
  );
  // Plans that exist but can't pay for this visit — with the reason, so the
  // manager never wonders where a plan went.
  const otherPasses = isManager
    ? (passes || []).filter((p) => p.unusable_reason !== "Cancelled" && p.unusable_reason !== "Refunded" && !lineMatches.some((m) => m?.subs.some((x) => x.id === p.id)) && !lines.some((l) => passCandidates(l).some((c) => c.id === p.id)))
    : [];
  const passTitle = (p: UserSubscription) => `${titleCase(p.plan_name) || "Plan"}${p.registration_number ? ` · ${p.registration_number}` : ""}`;
  const passNote = (p: UserSubscription) => {
    const covers = (p.covers || []).filter((c) => c.remaining > 0).map((c) => `${titleCase(c.service_name)} ${c.remaining}`).join(", ");
    const last = p.last_booking_day_label ? ` · Last Booking Day: ${p.last_booking_day_label}` : "";
    return `${covers || titleCase(p.service_name) || "Wash"} Left${last}${p.in_extension ? " · Extended" : ""}`;
  };
  /** The plans this one car can use: every usable pass of its type, with what
   *  it covers, washes left and Last Booking Day — and "No Plan". */
  const passList = (i: number, line: Line, cands: UserSubscription[], match: LineMatch | null) => (
    <div key={i} role="radiogroup" aria-label={`Plan for ${lineLabel(line)}`} className="space-y-2" data-testid="pass-picker">
      {lines.length > 1 && <p className="text-xs font-semibold text-[#5F6878]">{lineLabel(line)}</p>}
      {cands.map((p) => {
        const on = !!match?.on && match.subs[0]?.id === p.id;
        return (
          <button
            key={p.id}
            type="button"
            role="radio"
            aria-checked={on}
            onClick={() => {
              setPassPick((prev) => ({ ...prev, [i]: p.id }));
              setSubscriptionOverride((prev) => ({ ...prev, [i]: true }));
            }}
            className={`flex w-full items-center gap-3 rounded-[12px] p-3 text-left ${choiceClass(on)}`}
          >
            <span aria-hidden className={`flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-full border-2 ${on ? "border-[#0A66F0]" : "border-[#C3CBD8]"}`}>
              {on && <span className="h-2 w-2 rounded-full bg-[#0A66F0]" />}
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-semibold">{passTitle(p)}</span>
              <span className="block text-xs text-[#5F6878]">{passNote(p)}</span>
            </span>
          </button>
        );
      })}
      <button
        type="button"
        role="radio"
        aria-checked={!match?.on}
        onClick={() => setSubscriptionOverride((prev) => ({ ...prev, [i]: false }))}
        className={`flex w-full items-center gap-3 rounded-[12px] p-3 text-left ${choiceClass(!match?.on)}`}
      >
        <span aria-hidden className={`flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-full border-2 ${!match?.on ? "border-[#0A66F0]" : "border-[#C3CBD8]"}`}>
          {!match?.on && <span className="h-2 w-2 rounded-full bg-[#0A66F0]" />}
        </span>
        <span className="text-sm font-semibold">{isCustomer ? "Pay For This Wash" : "No Plan — Charge This Wash"}</span>
      </button>
    </div>
  );

  const planTogglesNode =
    lineMatches.some(Boolean) || lines.some((l) => passCandidates(l).length > 0) || otherPasses.length > 0 ? (
      <div className="space-y-3" data-testid="plan-picker">
        {lines.map((line, i) => {
          const match = lineMatches[i];
          const cands = passCandidates(line);
          if (cands.length > 0) return <div key={i}><p className={SECTION_LABEL}>Plan For This Wash</p>{passList(i, line, cands, match)}</div>;
          if (!match) return null;
          const plan = titleCase(match.subs[0].plan_name) || "Plan";
          const left = match.subs[0].remaining_service_count;
          const units = line.payload?.quantity ?? 1;
          return (
            <Switch
              key={i}
              checked={match.on}
              onChange={(next) => setSubscriptionOverride((prev) => ({ ...prev, [i]: next }))}
              label={`${isCustomer ? "Use My" : "Use Their"} ${plan} — ${left} Wash${left === 1 ? "" : "es"} Left`}
              description={`${lineLabel(line)}${match.coveredCount < units ? ` · covers ${match.coveredCount} of ${units}` : ""}`}
            />
          );
        })}
        {otherPasses.length > 0 && (
          <div className="space-y-1 text-xs text-[#5F6878]" data-testid="other-plans">
            <p className="font-semibold">Other Plans — Not For This Wash</p>
            {otherPasses.slice(0, 6).map((p) => (
              <p key={p.id}>
                {passTitle(p)} — {p.unusable_reason || (p.vehicle_type && lines.every((l) => l.type.id !== p.vehicle_type) ? "Different car type" : "Covers a different service")}
                {p.last_booking_day_label && p.usable !== false ? ` · Last Booking Day: ${p.last_booking_day_label}` : ""}
              </p>
            ))}
          </div>
        )}
      </div>
    ) : null;

  // Arrived from a pass's "Book now": the summary that replaces step 1 —
  // shown while that pass still covers what's on the visit.
  const introSub = planIntro ? (myPasses || []).find((p) => p.id === planIntro) : undefined;
  const introIndex = introSub ? lineMatches.findIndex((m) => !!m?.on && m.subs.some((x) => x.id === introSub.id)) : -1;
  const { data: introPlans } = useQuery({
    queryKey: ["public-plans"],
    queryFn: () => subscriptionApi.plans(true),
    enabled: isCustomer && !!introSub && !introSub.plan_name,
    staleTime: 5 * 60 * 1000,
  });
  const introLine = introIndex >= 0 ? lines[introIndex] : null;
  const introPlanName = introSub ? introSub.plan_name || introPlans?.find((p) => p.id === introSub.plan_id)?.name : undefined;
  const introLeft = introSub?.remaining_service_count ?? 0;
  // The editor's own line (may be incomplete — used for the chips/prices).
  const editing = draft.typeId ? lineFor({ ...draft, base: draft.base }) : null;
  const editingGroups = draft.typeId ? baseGroups(services, draft.typeId) : [];
  const editingMains = editing?.base ? [editing.base.id] : undefined;
  const editingKit = draft.typeId ? addonKit(services, draft.typeId, bikeIds, editingMains) : null;
  const editingIsBike = bikeIds.has(draft.typeId);
  // The add-on chips — the same filter every other add-on picker uses.
  const editingAddons = draft.typeId ? offeredAddons(services, draft.typeId, bikeIds, editingMains) : [];

  // use_subscription defaults true (server auto-applies a matching pass) —
  // false only for a line whose "use the plan" switch was turned off.
  const linesForPayload = (): QuickBookingLine[] =>
    lines
      .map((l, i) => {
        if (!l.payload) return null;
        const match = lineMatches[i];
        const use = match ? match.on : planOn(i);
        const sub = match?.on && passPick[i] && match.subs[0]?.id === passPick[i] ? match.subs[0] : undefined;
        // A chosen pass is named together with its car (the server books
        // exactly that pass on exactly that car).
        return { ...l.payload, use_subscription: use, ...(sub ? { subscription_id: sub.id, ...(sub.vehicle_id ? { vehicle_id: sub.vehicle_id } : {}) } : {}) };
      })
      .filter(Boolean) as QuickBookingLine[];

  // ---- the bill, from the server --------------------------------------------
  // POST /bookings/quote runs the same pricing code the booking will
  // (first-wash price by phone, plans, coupon, distance charge, prepaid), so
  // what this screen shows is what gets charged, in every mode. The local
  // maths below is only the placeholder until the first quote lands.
  const extraNum = isManager && !isLog ? Math.min(100000, Math.round(Number(extraAmount) || 0)) : 0;
  const staffDiscountNum = isManager && !isLog ? discountValue(staffDiscount) : 0;
  const quoteLines = lines.length > 0 && lines.every((l) => !!l.payload) ? linesForPayload() : [];
  const quotePhone = isCustomer ? undefined : validateIndianMobile(phone) || undefined;
  const quoteAddress: Pick<BookingQuotePayload, "address_id" | "address"> =
    isLog || coverage !== "covered"
      ? {}
      : savedAddressId
        ? { address_id: savedAddressId }
        : pinned
          ? { address: { latitude: pinned.latitude, longitude: pinned.longitude, pincode: pinned.pincode || checkedPincode || undefined } }
          : checkedPincode
            ? { address: { pincode: checkedPincode } }
            : {};
  const quoteRequest: BookingQuotePayload | null = quoteLines.length
    ? {
        lines: quoteLines,
        customer_phone: quotePhone,
        ...quoteAddress,
        ...(staffCenter ? { service_center_id: staffCenter } : {}),
        ...(coverage !== "covered" && (ownCenter?.location.city || priceCity) ? { city: ownCenter?.location.city || priceCity } : {}),
        coupon_code: !isLog && couponCode.trim() ? couponCode.trim().toUpperCase() : undefined,
        ...(isManager && !isLog && extraNum > 0 ? { extra_charge: extraNum } : {}),
        ...(isLog ? { mode: "log" as const, scheduled_date: date, service_time: logTime || undefined } : {}),
      }
    : null;
  // Customer flows: as soon as the vehicles are picked (the summary shows
  // the server's price from the first screen). Console: on step 2.
  const quoteWanted = !!quoteRequest && (step === 1 || !isManager);
  const settledQuoteKey = useSettled(quoteWanted ? JSON.stringify(quoteRequest) : "", 450);
  const {
    data: quote,
    error: quoteFailure,
    isFetching: quoting,
    refetch: refetchQuote,
  } = useQuery({
    queryKey: ["booking-quote", mode, settledQuoteKey],
    queryFn: () => bookingApi.quote(JSON.parse(settledQuoteKey) as BookingQuotePayload),
    enabled: !!settledQuoteKey,
    // One quiet retry on a blip; a refusal (4xx) is the answer.
    retry: retryUnlessClientError(1),
    staleTime: 15_000,
  });
  // Only a quote for exactly what is on screen right now counts.
  const currentQuoteKey = quoteWanted ? JSON.stringify(quoteRequest) : "";
  const quoteIsCurrent = quoteWanted && settledQuoteKey === currentQuoteKey;
  const liveQuote = quoteIsCurrent ? quote : undefined;
  useEffect(() => {
    if (quote) setFirstWashKnown(quote.first_time_eligible);
  }, [quote]);
  // A refusal the booking would also hit (e.g. a plan that can't be used)
  // is shown as such; a network blip, timeout, 5xx or rate limit means the
  // price simply isn't confirmed — never a local estimate on the Book button.
  const quoteStatus = (quoteFailure as { response?: { status?: number } } | null)?.response?.status;
  const quoteError = quoteIsCurrent && quoteFailure && quoteStatus && quoteStatus < 500 && quoteStatus !== 429 ? getErrorMessage(quoteFailure) : "";
  const quoteUnavailable = quoteIsCurrent && !quote && !!quoteFailure && !quoteError;
  // The server re-priced the booking (409 PRICE_CHANGED — e.g. the first-wash
  // price doesn't apply to this number): that figure, for exactly this
  // selection + number, is what the next tap confirms.
  const [repriced, setRepriced] = useState<{ key: string; total: number; charge?: number } | null>(null);
  const repriceKey = `${currentQuoteKey}|${validateIndianMobile(phone) || ""}`;
  const repricedTotal = repriced && repriced.key === repriceKey && liveQuote ? repriced.total : null;
  // The customer's wallet on this quote (spec 2026-10-07 §1.1) — display
  // only: a negative balance is carried INTO total_amount ("Previous
  // Balance Due"), credit is used on it ("Wallet Credit"). Older servers
  // sent the late-cancellation charge as cancellation_charge instead.
  const walletQuote = liveQuote as (typeof liveQuote & WalletQuoteLines) | undefined;
  const walletDueField = walletQuote?.previous_balance_due ?? walletQuote?.wallet_due_carried;
  /** A previous balance (or, on an older server, a late-cancellation charge) riding on this visit (in the total). */
  const carriedCharge =
    repricedTotal != null && repriced?.charge ? repriced.charge : liveQuote && !isLog ? (walletDueField ?? liveQuote.cancellation_charge) || 0 : 0;
  const carriedLabel = walletDueField != null || (repricedTotal != null && !!repriced?.charge) ? "Previous Balance Due" : "Previous Cancellation Charge";
  /** Wallet credit the server will use on this booking (never on a re-priced or logged one). */
  const walletApplied = liveQuote && !isLog && repricedTotal == null ? Math.max(0, walletQuote?.wallet_applied || 0) : 0;

  const total = liveQuote ? liveQuote.subtotal : lines.reduce((n, l) => n + l.subtotal, 0);
  const regularTotal = liveQuote ? liveQuote.regular_subtotal : lines.reduce((n, l) => n + l.regularSubtotal, 0);
  const planSavings = liveQuote ? liveQuote.plan_discount : passSavings;
  const couponSavings = liveQuote ? liveQuote.coupon_discount : 0;
  const displayTotal = Math.max(0, total - planSavings - couponSavings);
  // Distance charge: once per visit, only when a billed service charges
  // travel — the amount is the server's quote for this address.
  const travelQuote = liveQuote ? liveQuote.travel : travel;
  const travelDue = !isLog && !!travelQuote && (liveQuote ? true : billed.some((s) => s.charges_travel));
  const travelCharge = travelDue && travelQuote ? travelQuote.charge : 0;
  const payable = liveQuote && !isLog ? (repricedTotal ?? liveQuote.total_amount) : displayTotal + travelCharge;
  /** What the customer actually pays now — the total less wallet credit (display only; the booking still sends `payable`). */
  const amountToPay =
    liveQuote && !isLog && repricedTotal == null && typeof walletQuote?.amount_payable === "number"
      ? Math.max(0, walletQuote.amount_payable)
      : Math.max(0, Math.round((payable - walletApplied) * 100) / 100);
  /** Book is live only with a server price for exactly what is on screen. */
  const priceConfirmed = isLog || (!!liveQuote && !quoteError);
  // Online only: a billed prepaid service, or (self-serve) extras on a plan
  // wash — the server parks both until paid.
  const prepaidName = isLog ? undefined : liveQuote ? liveQuote.prepaid_service || undefined : billed.find((s) => s.prepaid_only && !s.is_addon)?.name;
  const planExtrasOnline = !isManager && lines.some((l, i) => coveredUnits[i] > 0 && l.subtotal / (l.payload?.quantity || 1) > l.baseUnitPrice);
  const onlineOnly = liveQuote && !isLog ? liveQuote.online_only : payable > 0 && (!!prepaidName || planExtrasOnline);
  const payMethod: "cash" | "online" = onlineOnly ? "online" : paymentMethod;
  const onlineReason = prepaidName
    ? `${titleCase(prepaidName)}: pay online — cash on service isn't available for it${isManager ? ". The customer gets a payment link on WhatsApp." : "."}`
    : "Extras on a plan wash are paid online.";
  const payOptions = [
    { id: "cash", icon: Banknote, title: isManager ? "Cash" : "Pay After The Wash", sub: isManager ? "Received at the visit" : "Cash or UPI to the captain" },
    { id: "online", icon: CreditCard, title: isManager ? "Online" : "Pay Online Now", sub: isManager ? "Customer pays online" : "UPI, card or netbanking" },
  ] as const;
  // Log mode only: rupees the manager took off the bill. What the customer
  // actually paid (finalTotal) drives the footer, the payment choice and the save.
  const discountNum = isLog ? Math.round(Number(discount) || 0) : 0;
  const tipNum = isLog ? Math.round(Number(tip) || 0) : 0;
  const afterDiscount = Math.max(0, displayTotal - discountNum);
  const finalTotal = afterDiscount + tipNum;
  const allServices = lines.flatMap((l) => l.services);
  const needsAck = !isManager && allServices.length > 0 && needsWaterPower(allServices);
  const ackMissing = needsAck && !utilitiesAck;
  const step1Ready = lines.length > 0 && lines.every((l) => !!l.base) && (!draft.typeId || draftReady) && (!isAdmin || !!staffCenter);

  // The picked center wins over whatever the address check found: its slots, its city's prices.
  useEffect(() => {
    if (!picked || (coverage !== "covered" && coverage !== "uncovered") || centerId === picked.id) return;
    setCenterId(picked.id);
    setCenterCity(picked.location.city);
    setCenterState(picked.location.state);
    setCoverage("covered");
    setSlot("");
  }, [picked, coverage, centerId]);

  const otherVehicles = added.reduce((n, d) => n + d.count, 0);
  /** A new vehicle type keeps the chosen service when it's sold for that
   *  type (else the deep-linked one); the console wizard falls back to the
   *  first service so its dropdown pick is already a bookable line. Returns
   *  the service it landed on. */
  const pickType = (typeId: string): string | null => {
    const groups = baseGroups(services, typeId);
    const keep = draft.base ?? preferredBase;
    const base = (groups.find((g) => g.key === keep) || (isManager ? groups[0] : undefined))?.key ?? null;
    const sameType = draft.typeId === typeId;
    setDraft({ typeId, count: sameType ? draft.count : 1, base, addons: sameType && base === draft.base ? draft.addons : [] });
    return base;
  };
  const setCount = (next: number) => {
    const clamped = Math.max(1, Math.min(10, next));
    if (otherVehicles + clamped > maxVehicles) {
      pushToast({ tone: "error", title: `Up To ${maxVehicles} Vehicles On One Visit`, message: "Book the rest as a second visit." });
      return;
    }
    setDraft((d) => ({ ...d, count: clamped }));
  };
  const pickBase = (key: string) => setDraft((d) => ({ ...d, base: key, addons: [] }));
  const toggleAddon = (id: string) =>
    setDraft((d) => ({ ...d, addons: d.addons.includes(id) ? d.addons.filter((x) => x !== id) : [...d.addons, id] }));
  /** "Add another vehicle": bank the editor as a line and open a fresh one. */
  const addAnother = () => {
    if (!draftReady) return;
    if (otherVehicles + draft.count >= maxVehicles) {
      pushToast({ tone: "error", title: `Up To ${maxVehicles} Vehicles On One Visit`, message: "Book the rest as a second visit." });
      return;
    }
    setAdded((a) => [...a, draft]);
    setDraft(EMPTY_DRAFT);
    scrollToTopNow();
  };
  const removeAdded = (index: number) => {
    setAdded((a) => a.filter((_, i) => i !== index));
    setSubscriptionOverride({});
  };
  const editAdded = (index: number) => {
    const d = added[index];
    if (!d) return;
    // Anything half-typed in the editor is kept as its own line.
    setAdded((a) => [...a.filter((_, i) => i !== index), ...(draftReady ? [draft] : [])]);
    setSubscriptionOverride({});
    setDraft(d);
    scrollToTopNow();
  };

  // ---- address / coverage --------------------------------------------------
  // Latest wins: every address pick bumps this, and a coverage answer for an
  // older pick (a default address still checking when "Book again" or the
  // customer picks another) is dropped instead of overwriting the newer one.
  const addressSeq = useRef(0);
  // The console wizard picks the slot AFTER the address, so a new address
  // clears it; customer flows pick it first and keep it (the slot hold
  // re-checks it against whichever center the address resolves to).
  const clearSlotForAddress = () => {
    if (isManager) setSlot("");
  };
  const resetCoverage = () => {
    addressSeq.current += 1;
    setCoverage("idle");
    setCheckedPincode("");
    setCenterId("");
    clearSlotForAddress();
    setTravel(null);
  };

  // Re-runs the last coverage check after a failed one ("Try Again").
  const retryCoverage = useRef<(() => void) | null>(null);

  async function chooseSavedAddress(a: Address) {
    const seq = ++addressSeq.current;
    retryCoverage.current = () => void chooseSavedAddress(a);
    setSavedAddressId(a.id);
    setPinned(null);
    setCoverage("checking");
    setCheckedPincode(a.pincode);
    setCenterId("");
    clearSlotForAddress();
    setTravel(null);
    try {
      const result = await coverageApi.check({ latitude: a.latitude ?? undefined, longitude: a.longitude ?? undefined, pincode: a.pincode, ...(priceCity ? { city: priceCity } : {}), address_city: a.city || undefined });
      if (seq !== addressSeq.current) return;
      if (result.covered && result.center) {
        setCenterId(result.center.id);
        setCenterCity(result.center.city || a.city);
        setDisplayCity(result.display_city || "");
        setCenterState(result.center.state || a.state);
        setTravel(result.travel ?? null);
        setCoverage("covered");
      } else {
        setCoverage("uncovered");
      }
    } catch {
      if (seq === addressSeq.current) setCoverage("error");
    }
  }

  async function onPin(v: LocationValue) {
    const seq = ++addressSeq.current;
    retryCoverage.current = () => void onPin(v);
    setPinned(v);
    if (v.pincode) setPincode(v.pincode);
    setCoverage("checking");
    // A reverse-geocode can come back without a postal code — the pin
    // alone decides coverage, so never invent a placeholder here.
    setCheckedPincode(v.pincode || "");
    setCenterId("");
    clearSlotForAddress();
    setTravel(null);
    try {
      const result = await coverageApi.check({ latitude: v.latitude, longitude: v.longitude, pincode: v.pincode, ...(priceCity ? { city: priceCity } : {}), address_city: v.city || undefined });
      if (seq !== addressSeq.current) return;
      if (result.covered && result.center) {
        setCenterId(result.center.id);
        setCenterCity(result.center.city || v.city);
        setDisplayCity(result.display_city || "");
        setCenterState(result.center.state || v.state);
        setTravel(result.travel ?? null);
        setCoverage("covered");
      } else {
        setCoverage("uncovered");
      }
    } catch {
      if (seq === addressSeq.current) setCoverage("error");
    }
  }

  const latestPincode = useRef("");
  // Customer typed a pincode, but the service area is drawn as zones: only
  // a map pin can be verified (the server refuses a pinless customer
  // booking — PIN_REQUIRED), so say so instead of a dead-end "covered".
  const [pinRequired, setPinRequired] = useState(false);
  async function checkPincode(pin: string) {
    const seq = ++addressSeq.current;
    retryCoverage.current = () => void checkPincode(pin);
    latestPincode.current = pin;
    setCoverage("checking");
    setCheckedPincode(pin);
    setCenterId("");
    setPinRequired(false);
    clearSlotForAddress();
    setTravel(null);
    if (!isManager) {
      try {
        const result = (await coverageApi.check({ pincode: pin, ...(priceCity ? { city: priceCity } : {}) })) as Awaited<ReturnType<typeof coverageApi.check>> & { pin_required?: boolean };
        if (latestPincode.current !== pin || seq !== addressSeq.current) return;
        if (result.covered && result.center) {
          setCenterId(result.center.id);
          setCenterCity(result.center.city || "");
          setDisplayCity(result.display_city || "");
          setCenterState(result.center.state || "");
          setCoverage("covered");
        } else {
          setPinRequired(!!result.pin_required);
          setCoverage("uncovered");
        }
      } catch {
        if (latestPincode.current === pin && seq === addressSeq.current) setCoverage("error");
      }
      return;
    }
    try {
      const centers = await serviceCenterApi.lookupByPincode(pin);
      // The customer kept typing while this was in flight — a newer check owns the screen.
      if (latestPincode.current !== pin || seq !== addressSeq.current) return;
      if (centers.length) {
        setCenterId(centers[0].id);
        setCenterCity(centers[0].location.city);
        setCenterState(centers[0].location.state);
        setCoverage("covered");
      } else {
        setCoverage("uncovered");
      }
    } catch {
      if (latestPincode.current === pin && seq === addressSeq.current) setCoverage("error");
    }
  }

  // A day that's already fully booked (or past its cutoff — e.g. booking
  // at night) shouldn't greet the customer with a wall of "Fully booked":
  // move the date to the first day that actually has an open slot, once
  // per center, and leave any date the customer picks themselves alone.
  const [autoDatedFor, setAutoDatedFor] = useState("");
  useEffect(() => {
    if (!isManager || coverage !== "covered" || !centerId || autoDatedFor === centerId) return;
    setAutoDatedFor(centerId);
    if (skipAutoDateRef.current) {
      skipAutoDateRef.current = false; // a restored booking keeps its own date/slot
      return;
    }
    let cancelled = false;
    (async () => {
      const start = new Date(`${todayIST()}T00:00:00`);
      const horizon = Math.max(1, Math.min(policy?.max_advance_days || 7, 14));
      for (let i = 0; i < horizon; i++) {
        const d = new Date(start);
        d.setDate(start.getDate() + i);
        // Local date parts — toISOString() would shift an IST midnight
        // back to the previous UTC day.
        const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
        try {
          // Same cache key the slot picker reads — the day we land on is then
          // already loaded when the picker draws it (no second request).
          const slots = await queryClient.fetchQuery({
            queryKey: ["available-slots", centerId, iso],
            queryFn: () => serviceCenterApi.availableSlots(centerId, iso),
            staleTime: 15_000,
          });
          if (slots.some((x) => x.status !== "full")) {
            if (!cancelled && iso !== date) {
              setDate(iso);
              setSlot("");
            }
            return;
          }
        } catch {
          return;
        }
      }
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [coverage, centerId]);

  // A restored address needs its coverage/center re-resolved (that lives
  // in memory only) before the slot picker can show; the saved slot is
  // put back once that's done.
  useEffect(() => {
    const r = restoreAddressRef.current;
    if (!restored || !r) return;
    const finish = async (run: () => Promise<void>) => {
      restoreAddressRef.current = null;
      await run();
      if (r.slot) setSlot(r.slot);
    };
    if (r.pinned) {
      void finish(() => onPin(r.pinned!));
      return;
    }
    if (r.savedAddressId) {
      if (!savedAddresses) return; // wait for the list
      const a = savedAddresses.find((x) => x.id === r.savedAddressId);
      void finish(async () => {
        if (a) await chooseSavedAddress(a);
        else setSavedAddressId(null); // gone since — fall back to the default
      });
      return;
    }
    if (r.typed && r.pincode.trim().length >= 6) {
      void finish(() => checkPincode(r.pincode.trim()));
      return;
    }
    restoreAddressRef.current = null;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [restored, savedAddresses]);

  const usingPin = !savedAddressId && mapsUp && !typedAddress;
  const addressReady = savedAddressId ? true : usingPin ? !!pinned : line1.trim().length >= 3 && pincode.trim().length >= 6;
  const oldestLogDate = daysAgoIST(89);
  // Bound the 12-hour picker to the center's working hours (and, for today,
  // to now) so a job can't be filed at a time that can't be accepted; that
  // also keeps AM/PM honest — the list runs in chronological order.
  const { data: logCenter } = useQuery({
    queryKey: ["center-detail-for-log", user?.service_center_id],
    queryFn: () => adminServiceCenterApi.get(user!.service_center_id!),
    enabled: isLog && !!user?.service_center_id,
    staleTime: 5 * 60 * 1000,
  });
  const logOpens = logCenter?.working_hours_start;
  const logCloses = logCenter?.working_hours_end;
  const logLatest = logCloses && date === todayIST() && nowTimeIST() < logCloses ? nowTimeIST() : logCloses;
  const logRangeOk = !!logOpens && !!logLatest && logOpens < logLatest;
  const logTimeError = (): string => {
    if (!logTime) return "Enter the time of the job.";
    if (date === todayIST() && logTime > nowTimeIST()) return "That time hasn't happened yet — pick a time that has passed.";
    return "";
  };
  // The button stays live once the fields are filled; a time that hasn't
  // happened yet (or a date past the limit) is explained inline on tap.
  const logAddressOk = savedAddressId ? true : usingPin ? !!pinned : line1.trim().length >= 3;
  const logReady = name.trim().length >= 2 && !!validateIndianMobile(phone) && logAddressOk && !!date && date <= todayIST() && !!logTime;
  const step2Ready = isLog
    ? logReady
    : coverage === "covered" && !!date && !!slot && addressReady && name.trim().length >= 2 && !!validateIndianMobile(phone);

  const validateStep2 = (): boolean => {
    const next: Record<string, string> = {};
    if (isLog) {
      if (name.trim().length < 2) next.name = "Enter the customer's name.";
      if (!validateIndianMobile(phone)) next.phone = "Enter a valid 10-digit mobile number.";
      if (!logAddressOk) {
        if (usingPin) next.location = "Drop the pin on where the job was done.";
        else next.address = "Enter where the job was done.";
      }
      if (!date) next.date = "Choose the date.";
      else if (date > todayIST()) next.date = "Pick today or an earlier date.";
      else if (date < oldestLogDate) next.date = "Jobs older than 90 days can't be logged.";
      const timeError = logTimeError();
      if (timeError) next.time = timeError;
      if (discountNum > displayTotal) next.discount = `The discount can't be more than the bill (₹${displayTotal}).`;
      if (finalTotal > 0) {
        const payProblem = paymentChoiceProblem(logPay, finalTotal);
        if (payProblem) next.payment = payProblem;
        if (logPay.outcome === "not_paid" && tipNum > 0) next.payment = "A tip means money was received — choose Cash or Online.";
      }
      setFieldErrors(next);
      return Object.keys(next).length === 0;
    }
    if (name.trim().length < 2) next.name = "Enter the name.";
    if (!validateIndianMobile(phone)) next.phone = "Enter a valid 10-digit mobile number.";
    if (!savedAddressId && usingPin && !pinned) next.location = "Drop the pin on the service address.";
    if (!savedAddressId && !usingPin && line1.trim().length < 3) next.address = "Enter the address.";
    if (!savedAddressId && !usingPin && pincode.trim().length < 6) next.pincode = "Enter the pincode.";
    if (coverage !== "covered") next.location = next.location || "We need a serviceable address to continue.";
    if (!date) next.date = "Choose a date.";
    if (!slot) next.slot = "Choose a time slot.";
    if (couponCode.trim().length > 32) next.couponCode = "Coupon code can be up to 32 characters.";
    if (altPhone.trim() && !validateIndianMobile(altPhone)) next.altPhone = "Enter a valid 10-digit mobile number.";
    setFieldErrors(next);
    return Object.keys(next).length === 0;
  };

  // Anonymous website bookings prove the phone with an OTP as the last step;
  // signed-in customers already did (OTP login) and managers book on behalf.
  // A signed-in customer with NO phone yet (Google sign-in) proves the number
  // they type too — the server refuses to attach an unproven number.
  const needsOtp = !isManager && (!user || user.role !== "customer" || !user.phone || forceOtp);

  // Razorpay's script is fetched while the customer is still filling the form, so the window opens the moment the booking exists.
  useEffect(() => {
    if (!isManager && payMethod === "online") preloadCheckout();
  }, [isManager, payMethod]);

  const submitLog = async () => {
    setError("");
    const commissionProblem = commissionOn ? commissionError(commission, payCaptains.data, afterDiscount) : "";
    if (commissionProblem) {
      setError(commissionProblem);
      return;
    }
    setSubmitting(true);
    try {
      const logPayload: ManagerLogPayload & { tip_method?: TipMethod } = {
        customer_name: name.trim(),
        customer_phone: validateIndianMobile(phone) || phone.trim(),
        lines: linesForPayload(),
        scheduled_date: date,
        service_time: logTime,
        ...(savedAddressId
          ? { address_id: savedAddressId }
          : pinned && usingPin
            ? {
                address: {
                  line1: pinned.formatted || [pinned.area, pinned.city].filter(Boolean).join(", ") || "Pinned location",
                  city: pinned.city || undefined,
                  state: pinned.state || undefined,
                  pincode: pinned.pincode || undefined,
                  latitude: pinned.latitude,
                  longitude: pinned.longitude,
                },
              }
            : pincode.trim().length >= 4
              ? { address: { line1: line1.trim(), pincode: pincode.trim() } }
              : { address_line: line1.trim() }),
        customer_notes: notes.trim() || undefined,
        payment_method: finalTotal > 0 && logPay.outcome === "paid_online" ? "online" : "cash",
        ...(finalTotal > 0 && (logPay.outcome === "paid_cash" || logPay.outcome === "paid_online" || logPay.outcome === "not_paid")
          ? { payment_outcome: logPay.outcome, ...(logPay.outcome === "not_paid" ? { unpaid_reason: logPay.reason.trim() } : {}) }
          : {}),
        discount_amount: discountNum > 0 ? discountNum : undefined,
        tip_amount: tipNum || undefined,
        tip_method: tipNum > 0 ? tipMethod : undefined,
        send_whatsapp: sendWhatsApp,
        ...(commissionOn ? commissionPayload(commission, payCaptains.data) : {}),
        ...(staffCenter ? { service_center_id: staffCenter } : {}),
      };
      const result = await bookingApi.managerLogCompleted(logPayload);
      try {
        sessionStorage.removeItem(storageKey);
      } catch {
        // ignore
      }
      queryClient.invalidateQueries({
        predicate: (q) => typeof q.queryKey[0] === "string" && /^(center-bookings|manager-kpi|manager-dashboard|center-captains)/.test(q.queryKey[0]),
      });
      pushToast({
        tone: "success",
        title: "Job Logged As Done",
        message: `${result.booking_numbers.join(" + ")} · ₹${result.total_amount}${sendWhatsApp ? " · customer notified on WhatsApp" : ""}`,
      });
      navigate(queuePath);
    } catch (err) {
      const message = getErrorMessage(err);
      if (getErrorCode(err) === "ACCOUNT_INACTIVE" || getErrorCode(err) === "STAFF_ACCOUNT_PHONE") setFieldErrors((prev) => ({ ...prev, phone: message }));
      setError(message);
    } finally {
      setSubmitting(false);
    }
  };

  const submit = async (freshProof?: PhoneProof) => {
    if (!validateStep2()) return;
    if (isLog) {
      await submitLog();
      return;
    }
    const canonicalPhone = validateIndianMobile(phone) || phone.trim();
    // Never book on a price the customer wasn't shown by the server.
    if (!liveQuote || quoteError) {
      setError(quoteError || "Couldn't confirm the price — try again.");
      if (!quoteError) void refetchQuote();
      return;
    }
    const expectedTotal = repricedTotal ?? liveQuote.total_amount;
    const proof: PhoneProof | undefined = freshProof ?? (verified?.phone === canonicalPhone ? verified.proof : undefined);
    if (needsOtp && !proof) {
      setOtpError("");
      setOtpOpen(true);
      return;
    }
    setError("");
    setDuplicateBooking(null);
    setSubmitting(true);
    try {
      const payload: QuickBookingPayload = {
        customer_name: name.trim(),
        customer_phone: canonicalPhone,
        ...(needsOtp ? proof : {}),
        lines: linesForPayload(),
        scheduled_date: date,
        scheduled_slot: slot,
        // Online even when wallet credit covers it: the server takes no "cash" for these.
        payment_method: prepaidName ? "online" : payable > 0 ? payMethod : "cash",
        coupon_code: !isLog && couponCode.trim() ? couponCode.trim().toUpperCase() : undefined,
        customer_notes: notes.trim() || undefined,
        alternate_contact_name: altName.trim() || undefined,
        alternate_contact_phone: altPhone.trim() ? validateIndianMobile(altPhone) || undefined : undefined,
        hold_key: getSlotHolderKey(),
        expected_total: expectedTotal,
        ...(needsAck && utilitiesAck ? { utilities_ack: true } : {}),
        // The city they picked: names the city in confirmation messages (a pin in another city is corrected by the server).
        ...(!isManager && priceCity ? { city: priceCity } : {}),
        ...(extraNum > 0 ? { extra_charge: extraNum, extra_charge_note: extraNote.trim() || undefined } : {}),
        ...(staffDiscountNum > 0 ? { discount_amount: staffDiscountNum, discount_reason: staffDiscountReason.trim() || undefined } : {}),
      };
      if (savedAddressId) payload.address_id = savedAddressId;
      else
        payload.address = {
          line1: pinned ? pinned.formatted || [pinned.area, pinned.city].filter(Boolean).join(", ") : line1.trim(),
          city: pinned?.city || displayCity || centerCity || undefined,
          state: pinned?.state || centerState || undefined,
          // Optional with a pin: the backend falls back to the covering
          // center's pincode when the pin's geocode had none.
          pincode: (pinned?.pincode || pincode.trim() || checkedPincode).trim() || undefined,
          latitude: pinned?.latitude ?? null,
          longitude: pinned?.longitude ?? null,
        };
      if (staffCenter) payload.service_center_id = staffCenter;
      const result = isManager ? await bookingApi.managerQuick(payload) : await bookingApi.quick(payload);
      try {
        sessionStorage.removeItem(storageKey);
      } catch {
        // ignore
      }
      if (isManager) {
        if (result.payment_link) {
          setSentLink({ numbers: result.booking_numbers.join(" + "), link: result.payment_link });
          return;
        }
        // Prepaid but no link came back (e.g. the gateway was down): say so.
        const linkMissing = payMethod === "online" && !!prepaidName && !!result.awaiting_payment;
        if (result.discount_error) {
          pushToast({ tone: "warning", title: "Booked, But Discount Not Applied", message: result.discount_error });
        }
        pushToast({
          tone: linkMissing ? "warning" : "success",
          title: "Booking Created",
          message: linkMissing
            ? `${result.booking_numbers.join(" + ")} · the payment link couldn't be sent.`
            : `${result.booking_numbers.join(" + ")} · service code ${result.service_code || "—"}`,
        });
        navigate(queuePath);
        return;
      }
      if (isCustomer) {
        queryClient.invalidateQueries({ queryKey: ["my-subscriptions"] });
        queryClient.invalidateQueries({ queryKey: ["addresses"] });
        queryClient.invalidateQueries({ queryKey: ["my-bookings"] });
        // Wallet credit was used / a previous balance was carried in.
        queryClient.invalidateQueries({ queryKey: ["my-wallet"] });
      }
      // The slot just booked (or held) is no longer free for the next visitor on this tab.
      queryClient.invalidateQueries({ queryKey: ["available-slots"] });
      // A pay-online booking isn't real until it's paid — that Purchase
      // comes from the payment instead. A ₹0 visit fully covered by a plan
      // was already counted when the plan was bought.
      if (!result.awaiting_payment && result.total_amount > 0 && result.bookings[0]) {
        trackPurchase({
          value: result.total_amount,
          eventId: bookingEventId(result.booking_group_id, result.bookings[0].id),
          contentType: "booking",
          contentName: lines.map(lineLabel).join(" + "),
          numItems: result.vehicle_count,
        });
      }
      if (result.confirmation_token) stashThankYouToken(result.confirmation_token);
      const thankYouState = {
        token: result.confirmation_token,
        type: "booking",
        booking_number: result.booking_numbers.join(" + "),
        scheduled_date: date,
        scheduled_slot: slot,
        service_label: lines.map(lineLabel).join(" + "),
        service_code: result.service_code,
        payment_link: result.payment_link,
        awaiting_payment: result.awaiting_payment,
        total_amount: result.total_amount,
        payment_method: result.total_amount > 0 ? payload.payment_method : undefined,
        cancellation_charge: result.cancellation_charge || 0,
        wallet_applied: (result as typeof result & WalletResultLines).wallet_applied || 0,
        wallet_due_carried: (result as typeof result & WalletResultLines).wallet_due_carried || 0,
        amount_due: (result as typeof result & WalletResultLines).amount_due,
      };
      // Pay online: straight into the payment window (no page in between). Without a ticket the old route still works.
      if (result.awaiting_payment && result.confirmation_token && result.bookings[0]) {
        void runPayment({
          ticket: result.confirmation_token,
          name: name.trim(),
          phone: canonicalPhone,
          total: result.total_amount,
          eventId: bookingEventId(result.booking_group_id, result.bookings[0].id),
          label: lines.map(lineLabel).join(" + "),
          cars: result.vehicle_count,
          slotLabel: `${formatDay(date)} · ${formatSlot(slot)}`,
          base: thankYouState,
        });
        return;
      }
      // Replaces the confirm step: Back from the confirmation must not land
      // on a booking form (with a stale #confirm) that was already used.
      navigate("/thank-you", { replace: true, state: thankYouState });
    } catch (err) {
      const message = getErrorMessage(err);
      if (getErrorCode(err) === "PRICE_CHANGED") {
        // The server's price moved since the quote (or differs for this
        // number): show the new one and wait for a fresh tap — never book
        // it silently.
        const details = ((err as { response?: { data?: { details?: Record<string, unknown> } } }).response?.data?.details || {}) as Record<string, unknown>;
        const fresh = [details.total_amount, details.new_total, details.current_total, details.total].find((v) => typeof v === "number") as number | undefined;
        // A late-cancellation charge on the customer's account only shows
        // up once the number is proven (after the OTP) — say that's why.
        const carriedRaw = typeof details.previous_balance_due === "number" ? details.previous_balance_due : details.cancellation_charge;
        const carried = typeof carriedRaw === "number" ? carriedRaw : 0;
        const chargeCaused = carried > 0 && !((walletDueField ?? liveQuote?.cancellation_charge ?? 0) > 0);
        if (fresh != null) setRepriced({ key: repriceKey, total: fresh, charge: chargeCaused ? carried : 0 });
        setError(
          fresh != null && chargeCaused
            ? `Your total is now ${INR(fresh)} — it includes ${INR(carried)} previous balance due on your Blussit wallet. Tap the button again to confirm.`
            : fresh != null
              ? `The price for this booking is now ${INR(fresh)}. Check the total and tap the button again to confirm.`
              : "The price for this booking has changed. Check the new total and tap the button again to confirm."
        );
        void queryClient.invalidateQueries({ queryKey: ["booking-quote"] });
        return;
      }
      if (getErrorCode(err) === "DUPLICATE_BOOKING" || /already have (a )?booking/i.test(message)) {
        // Usually a retry after a lost response: the first attempt went
        // through. Point at it instead of a bare refusal.
        const details = ((err as { response?: { data?: { details?: Record<string, unknown> } } }).response?.data?.details || {}) as Record<string, unknown>;
        setDuplicateBooking({ id: typeof details.booking_id === "string" ? details.booking_id : "", number: typeof details.booking_number === "string" ? details.booking_number : "" });
        setError(message);
        return;
      }
      // A suspended customer, or a staff member's own number: said right
      // at the phone field, not as a booking failure.
      if (getErrorCode(err) === "ACCOUNT_INACTIVE" || getErrorCode(err) === "STAFF_ACCOUNT_PHONE") {
        setFieldErrors((prev) => ({ ...prev, phone: message }));
        setError(message);
        return;
      }
      // The backend rejected the code (wrong/expired) — back to the popup.
      // A signed-in customer whose session lapsed mid-wizard reaches the
      // server as a guest — same answer: verify the number, then retry.
      if (!isManager && /^(Invalid or expired code|Please verify your mobile number)/.test(message)) {
        setForceOtp(true);
        setVerified(null);
        setError("");
        // A REUSED code (kept from an earlier attempt that the server
        // refused after spending it — e.g. the slot filled) isn't the
        // customer's mistake: reopen with no error so a fresh code is sent.
        setOtpError(!freshProof && /^Invalid or expired code/.test(message) ? "" : message);
        setOtpOpen(true);
      } else {
        setError(message);
        // The time itself went (filled up, closed, past its cutoff): drop
        // it and show the slots again right here, fresh from the server.
        if (/fully booked|no longer available|closed for booking|pick another slot/i.test(message)) {
          setSlot("");
          if (!isManager) setConfirmSlots(true);
          queryClient.invalidateQueries({ queryKey: ["available-slots"] });
        }
      }
    } finally {
      setSubmitting(false);
    }
  };

  const toThankYou = (ctx: PayContext, over: Record<string, unknown> = {}) =>
    navigate("/thank-you", { replace: true, state: { ...ctx.base, ...over } });

  const runPayment = async (ctx: PayContext) => {
    setPayFlow(null);
    setOpening(true);
    try {
      await payWithTicket(ctx.ticket, { name: ctx.name, contact: ctx.phone }, undefined, () => setOpening(false));
      // Paid — this is the booking's Purchase (an online booking isn't counted before this).
      if (ctx.total > 0) trackPurchase({ value: ctx.total, eventId: ctx.eventId, contentType: "booking", contentName: ctx.label, numItems: ctx.cars });
      toThankYou(ctx, { awaiting_payment: false, payment_method: "online", payment_link: null });
    } catch (err) {
      setOpening(false);
      if (err instanceof PaymentPendingConfirmation || err instanceof PaymentNeedsAttention) setPayFlow({ ctx, info: err.message });
      else if (err instanceof PaymentFailed) setPayFlow({ ctx, reason: err.reason });
      else if (err instanceof PaymentCancelled) setPayFlow({ ctx });
      else setPayFlow({ ctx, reason: paymentErrorMessage(err) });
    }
  };

  const copyLink = async () => {
    if (!sentLink) return;
    try {
      await navigator.clipboard.writeText(sentLink.link);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // clipboard unavailable — the link is still visible to select by hand
    }
  };

  // ---- render --------------------------------------------------------------
  // Only what moves the total gets its own row; otherwise the summary alone.
  const travelBeyondKm = travelQuote ? Math.max(0, Math.round((travelQuote.distance_km - travelQuote.free_km) * 10) / 10) : 0;
  const billRows: { label: string; value: string }[] = [];
  if (planSavings > 0) billRows.push({ label: isCustomer ? "Covered By Your Plan" : "Covered By Plan", value: `−₹${planSavings}` });
  if (couponSavings > 0) billRows.push({ label: `Coupon ${liveQuote?.coupon_code || ""}`.trim(), value: `−₹${couponSavings}` });
  if (travelDue && travelQuote)
    billRows.push(
      travelQuote.charge > 0
        ? { label: `Distance Charge · ${travelBeyondKm} km`, value: `₹${travelQuote.charge}` }
        : { label: "Distance Charge", value: `Free — within ${travelQuote.free_km} km` }
    );
  if (extraNum > 0 && liveQuote) billRows.push({ label: extraNote.trim() ? `Extra · ${extraNote.trim()}` : "Extra Charge", value: `₹${extraNum}` });
  if (carriedCharge > 0) billRows.push({ label: carriedLabel, value: `₹${Math.round(carriedCharge)}` });
  if (walletApplied > 0) billRows.push({ label: "Wallet Credit", value: `−₹${Math.round(walletApplied)}` });
  if (discountNum > 0 && discountNum <= displayTotal) billRows.push({ label: "Discount", value: `−₹${discountNum}` });
  if (tipNum > 0) billRows.push({ label: `Tip From Customer (${TIP_METHOD_LABELS[tipMethod]})`, value: `+₹${tipNum}` });
  if (staffDiscountNum > 0 && staffDiscountNum <= amountToPay) billRows.push({ label: "Discount", value: `−₹${staffDiscountNum}` });
  const shownTotal = isLog ? finalTotal : staffDiscountNum > 0 && staffDiscountNum <= amountToPay ? amountToPay - staffDiscountNum : amountToPay;
  // The first-wash price struck against what a returning customer pays.
  const struckTotal = showFirstWash && regularTotal > total ? shownTotal + (regularTotal - total) : null;

  const footer = (
    <div className="space-y-3">
      {billRows.length > 0 && (
        <div className="space-y-1 text-sm text-[#5F6878]">
          <div className="flex justify-between gap-3">
            <span className="min-w-0 truncate">{summary}</span>
            <span className="font-mono-num shrink-0">₹{total}</span>
          </div>
          {billRows.map((r) => (
            <div key={r.label} className="flex justify-between gap-3">
              <span>{r.label}</span>
              <span className="font-mono-num shrink-0">{r.value}</span>
            </div>
          ))}
        </div>
      )}
      <div className="flex items-end justify-between gap-2">
        <span className="min-w-0 flex-1 truncate text-sm text-[#5F6878]">{billRows.length ? "Total" : summary || "Pick Your Vehicle"}</span>
        <span className="text-right">
          {struckTotal != null && <span className="mr-1.5 text-xs text-[#9AA3B2] line-through">₹{struckTotal}</span>}
          {!isLog && step === 1 && !liveQuote ? (
            quoteUnavailable ? (
              <span className="text-sm font-medium text-[#5F6878]">Price Not Confirmed</span>
            ) : (
              <span className="inline-block h-6 w-16 animate-pulse rounded-[6px] bg-[#EEF1F5] align-bottom" aria-label="Checking the price" />
            )
          ) : (
            <span className="font-mono-num text-xl font-bold text-[#0E1A33]">₹{shownTotal}</span>
          )}
        </span>
      </div>
      {!isLog && (liveQuote?.travel_pending || (!liveQuote && coverage !== "covered" && billed.some((x) => x.charges_travel)) || quoteUnavailable) && (
        <p className="flex items-center gap-1.5 text-xs text-[#5F6878]">
          <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-[#16A34A]" aria-hidden="true" />
          {quoteUnavailable ? "Couldn't confirm the price." : "Distance charge shows after you add the address."}
          {quoteUnavailable && (
            <button type="button" onClick={() => void refetchQuote()} disabled={quoting} className="font-semibold text-[#0A66F0] hover:underline disabled:opacity-60">
              {quoting ? "Trying…" : "Try Again"}
            </button>
          )}
        </p>
      )}
      {quote?.center_warning && <p className="text-right text-xs font-medium text-amber-700">{quote.center_warning}</p>}
      {(error || quoteError) && <p className="text-right text-xs font-medium text-[var(--color-error)]">{error || quoteError}</p>}
      <div className="flex items-center justify-between gap-3">
        <Button variant="outline" className="rounded-[12px]" disabled={submitting} onClick={() => (step > 0 ? setStep(0) : navigate(-1))}>
          Back
        </Button>
        {step === 0 ? (
          <button
            type="button"
            className={MGR_CTA}
            disabled={!step1Ready}
            onClick={() => {
              setPlanIssue("");
              setStep(1);
            }}
          >
            Continue
          </button>
        ) : (
          <button type="button" className={MGR_CTA} disabled={!step2Ready || submitting || !priceConfirmed || (isLog && commissionOn && !!commissionError(commission, payCaptains.data, afterDiscount))} aria-busy={submitting} onClick={() => void submit()}>
            {submitting && <Spinner className="h-4 w-4" />}
            {isLog ? "Save As Done" : !isManager && amountToPay > 0 && payMethod === "online" ? "Book And Pay" : "Book Now"}
          </button>
        )}
      </div>
      {step === 0 && !step1Ready && (draft.typeId || added.length > 0) && (
        <p className="text-right text-xs text-[var(--color-error)]">Pick a service to continue.</p>
      )}
    </div>
  );

  // ---- customer flows: the v2 page -------------------------------------------
  const pageLayout = (layout ?? (mode === "public" ? "page" : "app")) === "page";
  const [openPicker, setOpenPicker] = useState<"type" | "service" | null>(null);
  // The service whose What's Included popup is open.
  const [infoService, setInfoService] = useState<Service | null>(null);
  const [slotNotice, setSlotNotice] = useState("");
  const [slotCenter, setSlotCenter] = useState("");
  const slotsRef = useRef<HTMLDivElement>(null);
  const stepRef = useRef(step);
  stepRef.current = step;

  // Slots before any address: the center that serves the city the visitor picked (each city belongs to one center
  // — its hours, slot length and capacity); only a visitor with no city sees the central-Indore center. A customer's
  // saved address (or a pin) replaces it with their own center as soon as its coverage check answers.
  // Nobody picked yet and only one city is served: that one (the same rule that picks the prices).
  const { city: chosenCity, served: servedCities } = useCity();
  const pickedCity = chosenCity || (servedCities.length === 1 ? servedCities[0] : "");
  const { data: cityCenter, isFetched: cityFetched } = useQuery({
    queryKey: ["city-center", pickedCity],
    queryFn: () => serviceCenterApi.centerOfCity(pickedCity),
    enabled: !isManager && !!pickedCity,
    staleTime: 5 * 60 * 1000,
    retry: 1,
  });
  const { data: previewCenter, isFetched: previewFetched } = useQuery({
    queryKey: ["preview-center"],
    queryFn: async () => {
      const r = await coverageApi.check({ latitude: INDORE_CENTER.lat, longitude: INDORE_CENTER.lng });
      return r.covered && r.center ? r.center.id : "";
    },
    enabled: !isManager,
    staleTime: 30 * 60 * 1000,
    retry: 1,
  });
  // A signed-in customer's saved address is about to answer — wait for it
  // instead of flashing another center's slots first.
  const savedPending =
    isCustomer &&
    (myAddresses === undefined ? !addressesFailed : myAddresses.length > 0 && savedAddressId !== "" && (coverage === "idle" || coverage === "checking"));
  // null = still deciding (skeleton, never another city's slots); "" = no center found.
  const preview = previewSlotCenter({
    city: pickedCity,
    cityFetched,
    cityCenterId: cityCenter?.center_id || "",
    fallbackFetched: previewFetched,
    fallbackCenterId: previewCenter || "",
  });
  const slotFromPreview = useRef(true);
  useEffect(() => {
    if (isManager) return;
    const next = nextSlotCenter({
      coveredCenterId: coverage === "covered" && centerId ? centerId : "",
      current: { center: slotCenter, fromPreview: slotFromPreview.current },
      savedPending,
      preview,
    });
    if (!next) return;
    slotFromPreview.current = next.fromPreview;
    setSlotCenter(next.center);
  }, [isManager, coverage, centerId, slotCenter, savedPending, preview]);
  const slotsNeedAddress = !isManager && !slotCenter && !savedPending && preview === "";

  const hold = useSlotHold({
    centerId: slotCenter,
    date,
    slot,
    enabled: !isManager,
    onLost: (message) => {
      setSlot("");
      setSlotNotice(message);
      if (stepRef.current === 1) setConfirmSlots(true);
    },
  });
  // The manager wizard holds its slot the same way (it used to sit inside
  // the old SlotPicker; the v2 SlotBoard leaves holding to the flow).
  const [mgrSlotNotice, setMgrSlotNotice] = useState("");
  const mgrHold = useSlotHold({
    centerId,
    date,
    slot,
    enabled: mode === "manager" && coverage === "covered" && !!centerId,
    onLost: (message) => {
      setSlot("");
      setMgrSlotNotice(message);
    },
  });
  const pickMgrSlot = (key: string) => {
    if (key === slot) {
      mgrHold.reclaim();
      return;
    }
    setSlot(key);
    setMgrSlotNotice("");
    setFieldErrors((prev) => {
      const next = { ...prev };
      delete next.slot;
      return next;
    });
  };
  const pickSlot = (key: string) => {
    if (key === slot) {
      hold.reclaim();
      return;
    }
    setSlot(key);
    setSlotNotice("");
    setFieldErrors((prev) => {
      const next = { ...prev };
      delete next.slot;
      return next;
    });
  };

  // The confirm step is its own history entry (#confirm), so a phone's Back
  // button returns to the slots instead of leaving the page.
  const CONFIRM_HASH = "#confirm";
  const pushedConfirm = useRef(false);
  const prevHash = useRef(location.hash);
  const canConfirm = useRef(false);
  canConfirm.current = step1Ready && !!slot;
  useEffect(() => {
    const was = prevHash.current;
    prevHash.current = location.hash;
    if (isManager || was === location.hash) return;
    if (was === CONFIRM_HASH && stepRef.current === 1) {
      // Back
      pushedConfirm.current = false;
      setStep(0);
      setConfirmSlots(false);
    } else if (location.hash === CONFIRM_HASH && stepRef.current === 0 && canConfirm.current) {
      // Forward again
      pushedConfirm.current = true;
      setStep(1);
    }
  }, [location.hash, isManager]);

  const scrollToFirstError = () =>
    requestAnimationFrame(() => document.querySelector('[data-field-error="true"]')?.scrollIntoView({ behavior: "smooth", block: "center" }));
  const jumpToSlots = () => slotsRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });

  const goConfirm = () => {
    if (!draft.typeId && !added.length) return setOpenPicker("type");
    if (draft.typeId && !draft.base) return setOpenPicker("service");
    if (!step1Ready) return;
    if (!slot) {
      setFieldErrors((prev) => ({ ...prev, slot: slotsNeedAddress ? "Add your location to see the open times." : "Pick a time slot." }));
      jumpToSlots();
      return;
    }
    setPlanIssue("");
    setConfirmSlots(false);
    setFieldErrors({});
    setStep(1);
    if (!isManager) {
      trackInitiateCheckout({
        value: liveQuote ? payable : undefined,
        contentType: "booking",
        contentName: lines.map(lineLabel).join(" + "),
        numItems: lines.reduce((n, l) => n + l.count, 0),
      });
    }
    if (location.hash !== CONFIRM_HASH) {
      pushedConfirm.current = true;
      navigate({ search: location.search, hash: CONFIRM_HASH });
    }
  };
  const goBack = () => {
    if (pushedConfirm.current && location.hash === CONFIRM_HASH) {
      navigate(-1);
      return;
    }
    setStep(0);
    setConfirmSlots(false);
    if (location.hash === CONFIRM_HASH) navigate({ search: location.search, hash: "" }, { replace: true });
  };
  const confirmBooking = () => {
    if (ackMissing) setAckError(true);
    if (!validateStep2()) {
      if (!slot) setConfirmSlots(true);
      scrollToFirstError();
      return;
    }
    if (ackMissing) {
      // Show the visible copy of the box (the phone and wide layouts each render one).
      const box = Array.from(document.querySelectorAll<HTMLElement>("[data-utilities-ack]")).find((el) => el.offsetParent !== null);
      box?.scrollIntoView({ block: "center", behavior: "smooth" });
      box?.querySelector<HTMLInputElement>("input")?.focus({ preventScroll: true });
      return;
    }
    void submit();
  };

  // Every service sold, variants collapsed — for a service picked before the car type.
  const allGroups = useMemo(() => {
    const seen = new Map<string, BaseGroup>();
    const out: BaseGroup[] = [];
    for (const s of services) {
      if (s.is_addon) continue;
      const key = s.variant_group || s.id;
      const existing = seen.get(key);
      if (existing) {
        existing.variants.push(s);
        continue;
      }
      const g: BaseGroup = { key, label: s.variant_group ? s.name.split("(")[0].trim() : s.name, primary: s, variants: [s] };
      seen.set(key, g);
      out.push(g);
    }
    for (const g of out) {
      g.variants.sort((a, b) => variantCount(a) - variantCount(b));
      g.primary = g.variants[0];
    }
    return out;
  }, [services]);

  const pickService = (key: string) => {
    setPreferredBase(key);
    if (draft.typeId) setDraft((d) => ({ ...d, base: key, addons: [] }));
  };

  // ---- shared bits of the v2 page -------------------------------------------
  const editingType = types.find((t) => t.id === draft.typeId) || null;
  const firstType = lines[0]?.type || editingType;
  const heroVehicle = vehicleMeta(firstType);
  const serviceGroupLabel = (key: string | null) => {
    const g = (draft.typeId ? editingGroups : allGroups).find((x) => x.key === key) || allGroups.find((x) => x.key === key);
    return g ? titleCase(g.label) : "";
  };
  const shownServiceKey = draft.base ?? (!draft.typeId ? preferredBase : null);
  const today = todayIST();
  const dayText = (() => {
    const { top, bottom } = dayParts(date, today);
    return `${top}, ${bottom}`;
  })();
  const whenText = slot ? `${dayText} · ${formatSlot(slot)}` : "";
  const savedAddress = savedAddressId && savedAddresses ? savedAddresses.find((a) => a.id === savedAddressId) : undefined;
  const addressText = savedAddress
    ? `${savedAddress.label} · ${savedAddress.line1}`
    : pinned
      ? pinned.formatted || [pinned.area, pinned.city].filter(Boolean).join(", ")
      : !mapsUp && line1.trim()
        ? `${line1.trim()}${pincode.trim() ? `, ${pincode.trim()}` : ""}`
        : "";
  // Per-vehicle figures come from the live quote too ("—" until it lands).
  const lineTotal = (i: number): number | null => (liveQuote ? (liveQuote.lines.find((l) => l.line_index === i)?.total ?? lineCost(i)) : null);
  const lineTotalText = (i: number) => {
    const t = lineTotal(i);
    return t == null ? "—" : coveredUnits[i] > 0 && t === 0 ? "Covered" : INR(t);
  };
  const lineService = (l: Line) => (l.base ? `${titleCase(l.isBike ? l.groups.find((g) => g.key === l.draft.base)?.label || l.base.name : l.base.name)}${l.addons.length ? ` + ${l.addons.map((a) => titleCase(a.name)).join(", ")}` : ""}` : "");
  // Only the server's price is ever shown as THE price: while it loads a
  // placeholder, when it can't be fetched a retry — never a local estimate.
  const pricePending = lines.length > 0 && !liveQuote && !quoteUnavailable && !quoteError;
  // A guest's first-wash price depends on their number: until the quote
  // was made WITH it, the price isn't final (a returning number pays the
  // regular price). Signed-in customers are always quoted as themselves.
  const quotedPhone = !!quoteRequest?.customer_phone;
  const priceDependsOnNumber =
    mode === "public" && !!liveQuote && liveQuote.first_time_savings > 0 && (!quotedPhone || liveQuote.first_time_confirmed === false);
  // Only what the customer needs to act on — a final price says nothing.
  const priceNote = !lines.length
    ? ""
    : liveQuote?.travel_pending
      ? "Distance charge shows after you add the address."
      : repricedTotal != null
        ? "Price updated for your number."
        : liveQuote && priceDependsOnNumber
          ? "First-wash price — confirmed for your number."
          : "";
  const bookLabel = !liveQuote
    ? quoteUnavailable || quoteError
      ? "Price Not Confirmed"
      : "Checking Price…"
    : amountToPay > 0 && payMethod === "online"
      ? `Book & Pay ${INR(amountToPay)}`
      : "Confirm Booking";

  const billBlock = (
    <div className="space-y-2">
      {lines.length > 0 && billRows.length > 0 && liveQuote && repricedTotal == null && (
        <div className="space-y-1.5 text-[13px] text-[#5F6878]">
          <div className="flex justify-between gap-3">
            <span>{lines.length > 1 ? "Services" : "Service"}</span>
            <span className="font-medium text-[#0E1A33]">{INR(total)}</span>
          </div>
          {billRows.map((r) => (
            <div key={r.label} className="flex justify-between gap-3">
              <span className="min-w-0">{r.label}</span>
              <span className="shrink-0 font-medium text-[#0E1A33]">{r.value}</span>
            </div>
          ))}
        </div>
      )}
      <div className="flex items-end justify-between gap-3">
        <span className="pb-1 text-[14px] font-semibold text-[#0E1A33]">{step === 1 ? "Total" : "Price"}</span>
        <span className="text-right">
          {liveQuote && repricedTotal == null && struckTotal != null && <span className="mr-2 text-[14px] text-[#9AA3B2] line-through">{INR(struckTotal)}</span>}
          {pricePending ? (
            <span className="inline-block h-8 w-20 animate-pulse rounded-[8px] bg-[#EEF1F5] align-bottom" aria-label="Checking the price" />
          ) : (
            <span className={`font-display text-[20px] font-extrabold leading-none tracking-[-0.01em] ${liveQuote ? "text-[#0E1A33]" : "text-[#C3CBD8]"}`}>{liveQuote ? INR(shownTotal) : "—"}</span>
          )}
        </span>
      </div>
      {repricedTotal != null && carriedCharge > 0 && (
        <p className="text-[12px] text-[#5F6878]" data-testid="carried-charge-note">
          Includes {INR(carriedCharge)} {carriedLabel === "Previous Balance Due" ? "previous balance due" : "previous cancellation charge"}.
        </p>
      )}
      {quoteUnavailable ? (
        <p role="alert" className="text-[12px] font-medium text-[#5F6878]">
          Couldn't confirm the price —{" "}
          <button type="button" onClick={() => void refetchQuote()} disabled={quoting} className="font-semibold text-[#0A66F0] hover:underline disabled:opacity-60">
            {quoting ? "Trying…" : "Try Again"}
          </button>
        </p>
      ) : (
        priceNote && (
          <p className="flex items-start gap-1.5 text-[12px] text-[#5F6878]">
            <ShieldCheck className="mt-px h-3.5 w-3.5 shrink-0 text-[#12A150]" aria-hidden="true" />
            {priceNote}
          </p>
        )
      )}
      {(error || quoteError) && <p className="text-[12px] font-medium text-[var(--color-error)]">{error || quoteError}</p>}
      {duplicateBooking && isManager && duplicateBooking.id && (
        <p className="text-[12px]">
          <a
            href={`${queuePath}?highlight=${duplicateBooking.id}`}
            onClick={(e) => {
              e.preventDefault();
              navigate(`${queuePath}?highlight=${duplicateBooking.id}`);
            }}
            className="font-semibold text-[#0A66F0] hover:underline"
          >
            Open {duplicateBooking.number || "The Existing Booking"}
          </a>
        </p>
      )}
      {duplicateBooking && !isManager && (
        <p className="text-[12px]">
          <a
            href={user?.role === "customer" ? (duplicateBooking.id ? `/app/bookings/${duplicateBooking.id}` : "/app/bookings") : "/login"}
            onClick={(e) => {
              e.preventDefault();
              const target = duplicateBooking.id ? `/app/bookings/${duplicateBooking.id}` : "/app/bookings";
              if (user?.role === "customer") navigate(target);
              else navigate("/login", { state: { from: { pathname: target } } });
            }}
            className="font-semibold text-[#0A66F0] hover:underline"
          >
            {user?.role === "customer" ? (duplicateBooking.id ? `Open ${duplicateBooking.number || "Your Booking"}` : "See My Bookings") : "Log In To See Your Booking"}
          </a>
        </p>
      )}
    </div>
  );

  const ctaButton =
    step === 0 ? (
      <button type="button" className={CTA} onClick={goConfirm}>
        Continue <ArrowRight className="h-5 w-5" />
      </button>
    ) : (
      <div className="space-y-3">
        {needsAck && (
          <UtilitiesAck
            checked={utilitiesAck}
            onChange={(v) => {
              setUtilitiesAck(v);
              if (v) setAckError(false);
            }}
            showError={ackError}
          />
        )}
        <button
          type="button"
          className={`${CTA} ${ackMissing ? "opacity-60" : ""}`}
          disabled={submitting || !priceConfirmed}
          aria-disabled={ackMissing || undefined}
          aria-busy={submitting}
          onClick={confirmBooking}
        >
          {submitting ? <Spinner className="h-5 w-5" /> : null}
          {bookLabel} {!submitting && priceConfirmed && <ArrowRight className="h-5 w-5" />}
        </button>
      </div>
    );

  const summaryRow = (icon: ReactNode, label: string, value: ReactNode, muted = false) => (
    <div className="flex items-start gap-3">
      <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px] bg-[#EEF3FA] text-[#0A66F0]">{icon}</span>
      <div className="min-w-0 flex-1">
        <p className="text-[12px] text-[#5F6878]">{label}</p>
        <div className={`text-[14px] font-semibold leading-snug ${muted ? "text-[#667085]" : "text-[#0E1A33]"}`}>{value}</div>
      </div>
    </div>
  );

  const summaryCard = (
    <aside className={`${CARD} p-5`}>
      <h2 className="font-display text-[17px] font-bold text-[#0E1A33]">Booking Summary</h2>
      <div className="mt-4 flex h-[128px] items-center justify-center overflow-hidden rounded-[14px] bg-gradient-to-b from-[#F5F8FF] to-[#E6EEFC]">
        <Img eager src={heroVehicle.image} alt={firstType?.name || "Your vehicle"} className={`max-h-[108px] max-w-[84%] object-contain drop-shadow-[0_10px_12px_rgba(14,26,51,0.18)] ${firstType ? "" : "opacity-40 grayscale"}`} />
      </div>
      <div className="mt-4 space-y-3.5">
        {lines.length > 1 ? (
          summaryRow(
            <Car className="h-4 w-4" />,
            `Vehicles · ${totalVehicles}`,
            <ul className="space-y-1">
              {lines.map((l, i) => (
                <li key={i} className="flex justify-between gap-2">
                  <span className="min-w-0">
                    {lineLabel(l).split(" · ")[0]}
                    <span className="block text-[12px] font-normal text-[#5F6878]">{lineService(l)}</span>
                  </span>
                  <span className="shrink-0">{lineTotalText(i)}</span>
                </li>
              ))}
            </ul>
          )
        ) : (
          <>
            {summaryRow(
              firstType && vehicleMeta(firstType).bike ? <BikeIcon className="h-4 w-4" /> : <Car className="h-4 w-4" />,
              "Car Type",
              firstType ? `${lines[0]?.count > 1 ? `${lines[0].count} × ` : ""}${vehicleLabel(firstType)}` : "Not Selected",
              !firstType
            )}
            {summaryRow(<SprayCan className="h-4 w-4" />, "Service", lines[0] ? lineService(lines[0]) : serviceGroupLabel(shownServiceKey) || "Not Selected", !lines[0])}
          </>
        )}
        {summaryRow(<CalendarDays className="h-4 w-4" />, "Date & Time", whenText || "Not Selected", !whenText)}
        {step === 1 && summaryRow(<MapPin className="h-4 w-4" />, "Address", addressText || "Add Your Address", !addressText)}
      </div>
      <div className="my-4 h-px bg-[#EEF1F5]" />
      {billBlock}
      <div className="mt-4">{ctaButton}</div>
    </aside>
  );

  // Where — saved address chips (preselected), else the pin.
  const addressBlock = (
    <div className="space-y-3">
      {!!savedAddresses?.length && (
        <div className="grid grid-cols-1 gap-2 @lg:grid-cols-2">
          {savedAddresses.map((a) => {
            const on = savedAddressId === a.id;
            return (
              <button
                key={a.id}
                type="button"
                onClick={() => void chooseSavedAddress(a)}
                aria-pressed={on}
                className={`flex min-w-0 items-start gap-3 rounded-[14px] border p-3 text-left transition ${on ? "border-[#0A66F0] bg-[#F3F7FF] ring-1 ring-[#0A66F0]" : "border-[#E4E9F1] bg-white hover:border-[#0A66F0]/50"}`}
              >
                <MapPin className={`mt-0.5 h-4 w-4 shrink-0 ${on ? "text-[#0A66F0]" : "text-[#9AA3B2]"}`} />
                <span className="min-w-0">
                  <span className="block text-[14px] font-semibold text-[#0E1A33]">{a.label}</span>
                  <span className="block truncate text-[12px] text-[#5F6878]">
                    {a.line1} · {a.pincode}
                  </span>
                </span>
              </button>
            );
          })}
          <button
            type="button"
            onClick={() => {
              setSavedAddressId("");
              setPinned(null);
              resetCoverage();
            }}
            aria-pressed={savedAddressId === ""}
            className={`flex items-center gap-2 rounded-[14px] border border-dashed p-3 text-[14px] font-semibold transition ${savedAddressId === "" ? "border-[#0A66F0] bg-[#F3F7FF] text-[#0A66F0]" : "border-[#C9D3E2] text-[#0A66F0] hover:bg-[#F6F8FC]"}`}
          >
            <Plus className="h-4 w-4" /> New Address
          </button>
        </div>
      )}
      {!savedAddressId && usingPin && <LocationPicker value={pinned} onUnavailable={() => setMapsUp(false)} onChange={(v) => void onPin(v)} height="11rem" />}
      {!savedAddressId && !mapsUp && (
        <div className="grid grid-cols-1 gap-3 @lg:grid-cols-[1fr_150px]">
          <label className="block">
            <span className="mb-1.5 block text-[12px] font-medium text-[#5F6878]">Address</span>
            <input className={FIELD} value={line1} onChange={(e) => setLine1(e.target.value)} placeholder="House / flat, street, area" />
            {fieldErrors.address && (
              <span data-field-error="true" className="mt-1 block text-[12px] font-medium text-[var(--color-error)]">
                {fieldErrors.address}
              </span>
            )}
          </label>
          <label className="block">
            <span className="mb-1.5 block text-[12px] font-medium text-[#5F6878]">Pincode</span>
            <input
              className={FIELD}
              value={pincode}
              maxLength={6}
              inputMode="numeric"
              placeholder="452001"
              onChange={(e) => {
                const value = e.target.value.replace(/\D/g, "");
                setPincode(value);
                setCoverage("idle");
                latestPincode.current = "";
                if (/^\d{6}$/.test(value)) void checkPincode(value);
              }}
            />
            {fieldErrors.pincode && (
              <span data-field-error="true" className="mt-1 block text-[12px] font-medium text-[var(--color-error)]">
                {fieldErrors.pincode}
              </span>
            )}
          </label>
        </div>
      )}
      {coverage === "checking" && (
        <p className="flex items-center gap-2 text-[13px] text-[#5F6878]">
          <Spinner className="h-4 w-4" /> Checking your area…
        </p>
      )}
      {coverage === "covered" && !savedAddress && (
        <p className="flex items-start gap-1.5 text-[13px] text-[#12804A]">
          <BadgeCheck className="mt-px h-4 w-4 shrink-0" />
          <span>
            <span className="font-semibold">We come here.</span>
            {pinned && <span className="text-[#5F6878]"> {pinned.formatted || [pinned.area, pinned.city].filter(Boolean).join(", ")}</span>}
          </span>
        </p>
      )}
      {coverage === "uncovered" && pinRequired && (
        <p data-field-error="true" className="text-[12px] font-medium text-[var(--color-error)]">
          Please pin your exact location on the map — we can't confirm the area from a pincode alone.
        </p>
      )}
      {coverage === "uncovered" && !pinRequired && (
        <CoverageLeadInline pincode={checkedPincode} prefillName={name} prefillPhone={phone} serviceInterest={allServices.map((s) => s.name).join(", ") || undefined} />
      )}
      {coverage === "error" && <CoverageFailed onRetry={() => retryCoverage.current?.()} />}
      {fieldErrors.location && (
        <p data-field-error="true" className="text-[12px] font-medium text-[var(--color-error)]">
          {fieldErrors.location}
        </p>
      )}
    </div>
  );

  const slotsBlock = (
    <>
      {slotsNeedAddress ? (
        <div className="rounded-[14px] border border-dashed border-[#C9D3E2] p-4">
          <p className="text-[14px] font-semibold text-[#0E1A33]">Where Should We Come?</p>
          <p className="mb-3 text-[13px] text-[#5F6878]">Set your location to see the open times near you.</p>
          {addressBlock}
        </div>
      ) : slotCenter ? (
        <SlotBoard
          centerId={slotCenter}
          date={date}
          onDateChange={setDate}
          value={slot}
          onChange={pickSlot}
          maxAdvanceDays={policy?.max_advance_days}
          heldSeconds={hold.secondsLeft}
          notice={slotNotice}
          onStaleValue={() => setSlotNotice("The open times are different at your location — please pick a time again.")}
          holidayPopup={coverage === "covered" && slotCenter === centerId}
          bookPath={isCustomer ? "/app/book" : "/book"}
        />
      ) : (
        <div className="space-y-3">
          {/* Clipped, never scrolled: five day tiles are wider than a phone. */}
          <div className="flex gap-2 overflow-hidden">
            {[0, 1, 2, 3, 4].map((i) => (
              <div key={i} className="h-[58px] w-[76px] shrink-0 animate-pulse rounded-[12px] bg-[#F1F4F9]" />
            ))}
          </div>
          <div className="h-[54px] animate-pulse rounded-[14px] bg-[#F1F4F9]" />
        </div>
      )}
      {fieldErrors.slot && (
        <p data-field-error="true" className="mt-2 text-[12px] font-medium text-[var(--color-error)]">
          {fieldErrors.slot}
        </p>
      )}
    </>
  );

  // Coupon box: customer (page 2, after the details) and console share it.
  const couponNode =
      !isLog && (payable > 0 || !!couponCode) ? (
        <div className="max-w-sm" data-testid="coupon-box">
          <p className={SECTION_LABEL}>Have A Coupon Code?</p>
          {couponCode ? (
            <div className={`rounded-xl border p-3 ${liveQuote?.coupon_error ? "border-[#F6D3D3] bg-[#FFF5F5]" : "border-[#F3E5B5] bg-[#FFFCF0]"}`}>
              <div className="flex items-center justify-between gap-3">
                <span className="font-mono-num text-sm font-semibold text-[#0E1A33]">{couponCode}</span>
                <button
                  type="button"
                  onClick={() => {
                    setCouponCode("");
                    setCouponDraft("");
                  }}
                  className="text-xs font-semibold text-[#5F6878] underline underline-offset-2 hover:text-[#0E1A33]"
                >
                  {liveQuote?.coupon_error ? "Try Another Code" : "Remove Coupon"}
                </button>
              </div>
              {liveQuote?.coupon_error ? (
                <p className="mt-1 text-xs font-semibold text-[var(--color-error)]" role="alert">{liveQuote.coupon_error} — Not Applied</p>
              ) : liveQuote && liveQuote.coupon_discount > 0 ? (
                <p className="mt-1 text-xs font-semibold text-[var(--color-success)]">You Save ₹{liveQuote.coupon_discount} With This Coupon</p>
              ) : (
                <p className="mt-1 text-xs text-[#5F6878]">Checking This Coupon…</p>
              )}
            </div>
          ) : (
            <form
              className="flex items-start gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                const code = couponDraft.replace(/\s/g, "").toUpperCase();
                if (code) setCouponCode(code);
              }}
            >
              <div className="min-w-0 flex-1">
                <Input
                  aria-label="Coupon Code"
                  value={couponDraft}
                  maxLength={32}
                  placeholder="Enter Coupon Code"
                  autoCapitalize="characters"
                  autoComplete="off"
                  onChange={(e) => setCouponDraft(e.target.value.toUpperCase().replace(/\s/g, ""))}
                  error={fieldErrors.couponCode || undefined}
                />
              </div>
              <Button type="submit" variant="outline" disabled={!couponDraft.trim()}>
                Apply
              </Button>
            </form>
          )}
          {!couponCode && <AvailableCoupons onPick={(code) => setCouponCode(code)} />}
        </div>
      ) : null;
  // ---- console wizard (manager + log) -----------------------------------------
  if (isManager) {
    return (
      <>
        <WizardShell
          title={isLog ? "Log A Completed Job" : "New Booking"}
          steps={isLog ? LOG_STEPS : STEPS}
          current={step}
          onStepClick={(i) => i < step && setStep(i)}
          footer={footer}
        >
          {/* ---------------- STEP 1 ---------------- */}
          {step === 0 && (
            <div className="space-y-5">
              <WizardStepHeader title={(isLog ? LOG_STEPS : STEPS)[0]} />

              {isAdmin && (
                <div>
                  <Select label="Service Center" required value={staffCenter} onChange={(e) => { setStaffCenter(e.target.value); setSlot(""); }}>
                    <option value="">Choose A Center</option>
                    {centerOptions.map((c) => <option key={c.id} value={c.id}>{c.name} ({c.location.city})</option>)}
                  </Select>
                  <span className="mt-1 block text-xs text-[var(--color-text-secondary)]">Prices and time slots are this center's.</span>
                </div>
              )}

              {/* Vehicles already on the visit */}
              {added.length > 0 && (
                <div className="rounded-xl border border-[#E4E9F1] p-3.5">
                  <p className="text-sm font-medium text-[#5F6878]">
                    On This Visit · {totalVehicles} Of {maxVehicles}
                  </p>
                  <div className="mt-2 space-y-1.5">
                    {added.map((d, i) => {
                      const li = lines.findIndex((x) => x.draft === d);
                      const l = lines[li];
                      if (!l) return null;
                      const cost = lineCost(li);
                      return (
                        <div key={`${d.typeId}-${i}`} className="flex items-center gap-2 text-sm">
                          <span className="min-w-0 flex-1 truncate text-[#5F6878]">
                            <span className="font-medium text-[#0E1A33]">{lineLabel(l)}</span>
                            {l.addons.length ? ` + ${l.addons.map((x) => titleCase(x.name)).join(", ")}` : ""}
                          </span>
                          <span className="font-mono-num shrink-0 text-[#5F6878]">{coveredUnits[li] > 0 && cost === 0 ? "Covered" : `₹${cost}`}</span>
                          <button type="button" onClick={() => editAdded(i)} className="shrink-0 text-xs font-semibold text-[#5F6878] underline underline-offset-2 hover:text-[#0A66F0]">
                            Edit
                          </button>
                          <button type="button" onClick={() => removeAdded(i)} aria-label="Remove this vehicle" className="shrink-0 text-[#9AA3B2] hover:text-[#0A66F0]">
                            <Trash2 className="h-4 w-4" />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* The editor: one vehicle at a time */}
              <div className="space-y-5">
                {added.length > 0 && (
                  <p className="text-sm font-medium text-[#0E1A33]">
                    Vehicle {added.length + 1}
                    {!draft.typeId && <span className="font-normal text-[#5F6878]"> · Optional</span>}
                  </p>
                )}
                <div>
                  <p className={SECTION_LABEL}>Vehicle Type</p>
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                    {types.map((t) => {
                      const meta = vehicleMeta(t);
                      const on = draft.typeId === t.id;
                      return (
                        <button
                          key={t.id}
                          type="button"
                          onClick={() => pickType(t.id)}
                          aria-pressed={on}
                          className={`flex min-w-0 items-center gap-2 rounded-[12px] p-2 text-left sm:gap-2.5 sm:p-2.5 ${choiceClass(on)}`}
                        >
                          <span className="flex h-10 w-11 shrink-0 items-center justify-center rounded-[9px] bg-[#EEF3FA] sm:w-[54px]">
                            <Img eager src={meta.image} alt="" className="max-h-8 max-w-[48px] object-contain" />
                          </span>
                          <span className="min-w-0">
                            <span className="block text-[13px] font-semibold leading-tight text-[#0E1A33] sm:text-sm">{titleCase(t.name)}</span>
                            {meta.examples && <span className="block truncate text-[12px] text-[#5F6878]">{meta.examples}</span>}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                  {draft.typeId && (
                    <div className="mt-3 flex items-center justify-between gap-3 rounded-[12px] border border-[#E4E9F1] bg-white px-3.5 py-2.5 sm:max-w-xs">
                      <span className="text-sm text-[#5F6878]">How Many?</span>
                      <QtyStepper value={draft.count} min={1} max={10} onChange={setCount} />
                    </div>
                  )}
                </div>

                {draft.typeId &&
                  editing &&
                  (servicesLoading ? (
                    <p className="text-sm text-[#5F6878]">Loading services…</p>
                  ) : servicesFailed && !catalogue ? (
                    <LoadFailed what="services" busy={servicesFetching} onRetry={() => void refetchServices()} />
                  ) : editingGroups.length === 0 ? (
                    <p className="text-sm text-[#5F6878]">No services for this vehicle yet.</p>
                  ) : (
                    <>
                      <div>
                        <p className={SECTION_LABEL}>Service</p>
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                          {editingGroups.map((g) => {
                            const selected = draft.base === g.key;
                            const shown = unit(g.primary, draft.typeId);
                            const { price, original } = priceForType(g.primary, draft.typeId);
                            // A first-wash price is struck against the regular one, else against the MRP.
                            const struck = shown < price ? price : original;
                            const pct = discountPercent(shown, struck);
                            const offerTag = g.variants.find((v) => v.offer_tag?.trim())?.offer_tag;
                            const cardLine = lineFor({ ...draft, base: g.key, addons: [] });
                            const inPlan = !!cardLine?.payload && !!passFor(draft.typeId, cardLine.payload.service_ids, new Set());
                            const inc = parseIncludes(g.primary.description);
                            // Staff already know what each service covers: name and price only.
                            const items = isManager ? [] : inc.items.length ? inc.items.map(titleCase) : inc.summary ? [inc.summary] : [];
                            return (
                              <button
                                key={g.key}
                                type="button"
                                onClick={() => pickBase(g.key)}
                                aria-pressed={selected}
                                className={`rounded-xl px-3.5 py-3 text-left ${choiceClass(selected)}`}
                              >
                                <span className="flex items-start justify-between gap-3">
                                  <span className="text-sm font-semibold text-[#0E1A33]">{titleCase(g.label)}</span>
                                  <span className="shrink-0 text-right">
                                    {!isManager && struck != null && <span className="mr-1 text-xs text-[#9AA3B2] line-through">₹{struck}</span>}
                                    <span className="font-mono-num text-sm font-bold text-[#0E1A33]">₹{shown}</span>
                                  </span>
                                </span>
                                {((!isManager && (pct != null || offerTag)) || inPlan || shown < price) && (
                                  <span className="mt-1.5 flex flex-wrap items-center gap-1.5">
                                    {!isManager && <DiscountBadge percent={pct} />}
                                    {!isManager && <OfferTag label={offerTag} />}
                                    {shown < price && <span className="text-[12px] text-[#5F6878]">First Wash</span>}
                                    {inPlan && (
                                      <span className="inline-flex items-center gap-1 text-[12px] font-semibold text-[#0E1A33]">
                                        <BadgeCheck className="h-3 w-3" /> In Their Plan
                                      </span>
                                    )}
                                  </span>
                                )}
                                {items.length > 0 && (
                                  <ul className="mt-2 space-y-0.5">
                                    {items.map((it) => (
                                      <li key={it} className="flex items-start gap-1.5 text-xs text-[#5F6878]">
                                        <CheckCircle2 className="mt-0.5 h-3 w-3 shrink-0 text-[#0A66F0]" />
                                        <span>{it}</span>
                                      </li>
                                    ))}
                                  </ul>
                                )}
                              </button>
                            );
                          })}
                        </div>
                      </div>

                      {editing.base && editingKit && editingAddons.length > 0 && (
                        <div>
                          <p className={SECTION_LABEL}>Add-ons</p>
                          <div className="flex flex-wrap gap-2">
                            {editingAddons.map((a) => {
                              const on = draft.addons.includes(a.id);
                              const per = unit(a, draft.typeId);
                              const perBike = editingIsBike && editingKit.bikePolish && a.id === editingKit.bikePolish.id;
                              return (
                                <button
                                  key={a.id}
                                  type="button"
                                  onClick={() => toggleAddon(a.id)}
                                  aria-pressed={on}
                                  className={`rounded-full px-3 py-1.5 text-xs font-medium ${choiceClass(on)}`}
                                >
                                  + {titleCase(a.name)} · ₹{per}
                                  {perBike ? "/bike" : ""}
                                </button>
                              );
                            })}
                          </div>
                        </div>
                      )}
                    </>
                  ))}

                {/* A different type on the same visit */}
                {totalVehicles < maxVehicles && (
                  <Button type="button" variant="outline" className="w-full" disabled={!draftReady} onClick={addAnother}>
                    <Plus className="h-4 w-4" /> Add Another Vehicle
                  </Button>
                )}
                {!types.length &&
                  (typesFailed && !vehicleTypes ? (
                    <LoadFailed what="vehicle types" busy={typesFetching} onRetry={() => void refetchTypes()} />
                  ) : (
                    <p className="text-sm text-[#5F6878]">Loading vehicle types…</p>
                  ))}
              </div>
            </div>
          )}

          {/* ---------------- STEP 2 ---------------- */}
          {step === 1 && (
            <div className="space-y-6">
              <WizardStepHeader title={(isLog ? LOG_STEPS : STEPS)[1]} description={isLog ? "Saved as done — no captain or photos needed." : undefined} />

              <CustomerNamePhoneFields
                name={name}
                phone={phone}
                onChangeName={(v) => {
                  setName(v);
                  pickCustomer(null);
                }}
                onChangePhone={(v) => {
                  setPhone(v);
                  pickCustomer(null);
                }}
                onPick={(c) => pickCustomer(c.id)}
                nameError={fieldErrors.name}
                phoneError={fieldErrors.phone}
                phoneInputRef={phoneRef}
              />

              {isLog && (
                <div className="space-y-6">
                  <div className="space-y-3">
                    <p className={`${SECTION_LABEL} flex items-center gap-1.5`}>
                      <MapPin className="h-3.5 w-3.5" /> Where Was It Done?
                    </p>
                    {!!savedAddresses?.length && (
                      <div className="flex flex-wrap gap-2">
                        {savedAddresses.map((a) => (
                          <button
                            key={a.id}
                            type="button"
                            onClick={() => setSavedAddressId(a.id)}
                            aria-pressed={savedAddressId === a.id}
                            className={`max-w-full rounded-xl px-3.5 py-2 text-left text-sm ${choiceClass(savedAddressId === a.id)}`}
                          >
                            <span className="block font-semibold text-[#0E1A33]">{a.label}</span>
                            <span className="block truncate text-xs text-[#5F6878]">
                              {a.line1} · {a.pincode}
                            </span>
                          </button>
                        ))}
                        <button
                          type="button"
                          onClick={() => {
                            setSavedAddressId("");
                            setPinned(null);
                          }}
                          aria-pressed={savedAddressId === ""}
                          className={`rounded-xl px-3.5 py-2 text-sm font-medium ${choiceClass(savedAddressId === "")}`}
                        >
                          + New Address
                        </button>
                      </div>
                    )}
                    {!savedAddressId && usingPin && (
                      <LocationPicker value={pinned} onUnavailable={() => setMapsUp(false)} onChange={(v) => setPinned(v)} />
                    )}
                    {fieldErrors.location && <p className="text-xs font-medium text-red-600">{fieldErrors.location}</p>}
                    {!savedAddressId && mapsUp && (
                      <button
                        type="button"
                        onClick={() => {
                          setTypedAddress((v) => !v);
                          setPinned(null);
                        }}
                        className="text-xs font-semibold text-[#5F6878] underline underline-offset-2 hover:text-[#0A66F0]"
                      >
                        {typedAddress ? "Pin On The Map Instead" : "Type The Address Instead"}
                      </button>
                    )}
                    {!savedAddressId && !usingPin && (
                      <>
                        <Input
                          label="Address"
                          maxLength={300}
                          value={line1}
                          onChange={(e) => setLine1(e.target.value)}
                          error={fieldErrors.address}
                          placeholder="House / flat, street, area"
                          hint={!mapsUp ? "Maps are unavailable — type the address." : undefined}
                        />
                        <Input label="Pincode (Optional)" value={pincode} maxLength={10} inputMode="numeric" onChange={(e) => setPincode(e.target.value.replace(/\D/g, ""))} placeholder="E.g. 452001" />
                      </>
                    )}
                  </div>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <Input type="date" label="Date" value={date} min={oldestLogDate} max={todayIST()} onChange={(e) => setDate(e.target.value)} error={fieldErrors.date} />
                    <Input type="time" label="Time" min={logRangeOk ? logOpens : undefined} max={logRangeOk ? logLatest : undefined} value={logTime} onChange={(e) => setLogTime(e.target.value)} error={fieldErrors.time} />
                  </div>

                  <DiscountField
                    amount={discount}
                    onAmount={setDiscount}
                    reason=""
                    onReason={() => {}}
                    billRupees={displayTotal}
                    error={fieldErrors.discount}
                    withReason={false}
                    testId="log-discount"
                  />

                  <Input
                    label="Tip Amount (₹)"
                    inputMode="numeric"
                    value={tip}
                    onChange={(e) => setTip(e.target.value.replace(/\D/g, "").slice(0, 6))}
                    placeholder="0"
                    hint={tipNum > 0 ? `Added to the total — ₹${finalTotal} with the tip, counted in revenue.` : "If the customer tipped, it's added to the total and revenue. You can also add it later from the booking."}
                  />
                  {tipNum > 0 && (
                    <div className="-mt-3">
                      <p className={SECTION_LABEL}>Tip Paid By</p>
                      <TipMethodToggle value={tipMethod} onChange={setTipMethod} />
                    </div>
                  )}

                  {planTogglesNode}

                  {finalTotal > 0 && (
                    <PaymentOutcomeField
                      due={finalTotal}
                      value={logPay}
                      onChange={setLogPay}
                      allowPart={false}
                      notPaidBlocked={tipNum > 0 ? "A tip means money was received — Not Paid Yet is off." : undefined}
                      testId="log-payment"
                    />
                  )}
                  {fieldErrors.payment && <p className="-mt-3 text-xs font-medium text-[var(--color-error)]">{fieldErrors.payment}</p>}

                  <Input label="Note (Optional)" maxLength={500} value={notes} onChange={(e) => setNotes(e.target.value)} />

                  <CommissionFields value={commission} onChange={setCommission} baseRupees={afterDiscount} vehicles={Math.max(1, lines.length)} />

                  <Switch checked={sendWhatsApp} onChange={setSendWhatsApp} label="Tell The Customer On WhatsApp" description="One message saying the service is done." />
                </div>
              )}

              {!isLog && (
                <>
                  {/* Where */}
                  <div className="space-y-3">
                    <p className={`${SECTION_LABEL} flex items-center gap-1.5`}>
                      <MapPin className="h-3.5 w-3.5" /> Address
                    </p>
                    {!!savedAddresses?.length && (
                      <div className="flex flex-wrap gap-2">
                        {savedAddresses.map((a) => (
                          <button
                            key={a.id}
                            type="button"
                            onClick={() => void chooseSavedAddress(a)}
                            aria-pressed={savedAddressId === a.id}
                            className={`max-w-full rounded-xl px-3.5 py-2 text-left text-sm ${choiceClass(savedAddressId === a.id)}`}
                          >
                            <span className="block font-semibold text-[#0E1A33]">{a.label}</span>
                            <span className="block truncate text-xs text-[#5F6878]">
                              {a.line1} · {a.pincode}
                            </span>
                          </button>
                        ))}
                        <button
                          type="button"
                          onClick={() => {
                            setSavedAddressId("");
                            setPinned(null);
                            resetCoverage();
                          }}
                          aria-pressed={savedAddressId === ""}
                          className={`rounded-xl px-3.5 py-2 text-sm font-medium ${choiceClass(savedAddressId === "")}`}
                        >
                          + New Address
                        </button>
                      </div>
                    )}

                    {!savedAddressId && usingPin && <LocationPicker value={pinned} onUnavailable={() => setMapsUp(false)} onChange={(v) => void onPin(v)} />}
                    {!savedAddressId && (
                      <div className="space-y-3">
                        {mapsUp && (
                          <button
                            type="button"
                            onClick={() => {
                              setTypedAddress((v) => !v);
                              setPinned(null);
                              resetCoverage();
                            }}
                            className="text-xs font-semibold text-[#5F6878] underline underline-offset-2 hover:text-[#0A66F0]"
                          >
                            {typedAddress ? "Pin On The Map Instead" : "Type The Address Instead"}
                          </button>
                        )}
                        {!usingPin && (
                          <>
                            <Input
                              label="Address"
                              value={line1}
                              onChange={(e) => setLine1(e.target.value)}
                              error={fieldErrors.address}
                              placeholder="House / flat, street, area"
                              hint={!mapsUp ? "Maps are unavailable — type the address." : undefined}
                            />
                            <Input
                              label="Pincode"
                              value={pincode}
                              maxLength={10}
                              inputMode="numeric"
                              onChange={(e) => {
                                const value = e.target.value;
                                setPincode(value);
                                setCoverage("idle");
                                latestPincode.current = "";
                                // A full pincode is checked the moment it is typed — no
                                // need to tap away first; the slots open right under it.
                                if (/^\d{6}$/.test(value.trim())) void checkPincode(value.trim());
                              }}
                              onBlur={() => pincode.trim().length >= 6 && checkedPincode !== pincode.trim() && void checkPincode(pincode.trim())}
                              error={fieldErrors.pincode}
                              placeholder="E.g. 452001"
                            />
                          </>
                        )}
                      </div>
                    )}

                    {coverage === "checking" && (
                      <p className="flex items-center gap-1.5 text-xs text-[#5F6878]">
                        <Spinner className="h-3.5 w-3.5" /> Checking the area…
                      </p>
                    )}
                    {coverage === "covered" && (
                      <p className="flex items-start gap-1.5 text-xs text-[#5F6878]">
                        <BadgeCheck className="mt-px h-3.5 w-3.5 shrink-0 text-[#16A34A]" />
                        <span>
                          <span className="font-medium text-[#0E1A33]">We serve this area.</span>
                          {pinned && <> {pinned.formatted || [pinned.area, pinned.city].filter(Boolean).join(", ")} — drag the pin if this isn't the exact gate.</>}
                        </span>
                      </p>
                    )}
                    {coverage === "uncovered" && pinRequired && (
                      <p className="text-xs font-medium text-[var(--color-error)]">Please pin your exact location on the map — we can't confirm the area from a pincode alone.</p>
                    )}
                    {coverage === "uncovered" && !pinRequired && (
                      <CoverageLeadInline pincode={checkedPincode} prefillName={name} prefillPhone={phone} serviceInterest={allServices.map((s) => s.name).join(", ") || undefined} />
                    )}
                    {coverage === "error" && <CoverageFailed onRetry={() => retryCoverage.current?.()} />}
                    {fieldErrors.location && <p className="text-xs font-medium text-[var(--color-error)]">{fieldErrors.location}</p>}
                  </div>

                  {/* When */}
                  {coverage === "covered" && (
                    <div className="space-y-2">
                      <p className={`${SECTION_LABEL} flex items-center gap-1.5`}>
                        <CalendarDays className="h-3.5 w-3.5" /> Date &amp; Time
                      </p>
                      <SlotBoard
                        centerId={centerId}
                        date={date}
                        onDateChange={setDate}
                        value={slot}
                        onChange={pickMgrSlot}
                        maxAdvanceDays={policy?.max_advance_days}
                        heldSeconds={mgrHold.secondsLeft}
                        notice={mgrSlotNotice}
                      />
                      {(fieldErrors.date || fieldErrors.slot) && <p className="text-xs font-medium text-[var(--color-error)]">{fieldErrors.date || fieldErrors.slot}</p>}
                    </div>
                  )}

                  {planTogglesNode}

                  {/* How to pay */}
                  {amountToPay > 0 && (
                    <div>
                      <p className={SECTION_LABEL}>How Will It Be Paid?</p>
                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                        {payOptions
                          .filter((opt) => !onlineOnly || opt.id === "online")
                          .map((opt) => (
                            <button
                              key={opt.id}
                              type="button"
                              onClick={() => setPaymentMethod(opt.id)}
                              aria-pressed={payMethod === opt.id}
                              className={`flex items-start gap-3 rounded-xl p-3 text-left ${choiceClass(payMethod === opt.id)}`}
                            >
                              <opt.icon className="mt-0.5 h-4 w-4 shrink-0 text-[#0A66F0]" />
                              <span>
                                <span className="block text-sm font-semibold text-[#0E1A33]">{opt.title}</span>
                                <span className="block text-xs text-[#5F6878]">{opt.sub}</span>
                              </span>
                            </button>
                          ))}
                      </div>
                      {onlineOnly && <p className="mt-2 text-xs text-[#5F6878]">{onlineReason}</p>}
                    </div>
                  )}

                  {couponNode}

                  {isManager && !isLog && (
                    <div className="space-y-3" data-testid="extra-amount">
                      <Input
                        label="Extra Charge (₹)"
                        inputMode="numeric"
                        value={extraAmount}
                        onChange={(e) => setExtraAmount(e.target.value.split(".")[0].replace(/\D/g, "").slice(0, 6))}
                        placeholder="0"
                        hint="For a special request that isn't on the price list. It is added to the bill."
                      />
                      {extraNum > 0 && (
                        <Input label="What Is It For? (Optional)" maxLength={120} value={extraNote} onChange={(e) => setExtraNote(e.target.value)} placeholder="Engine bay cleaning" hint="Shown to the customer on the bill." />
                      )}
                    </div>
                  )}

                  {isManager && !isLog && (
                    <DiscountField
                      amount={staffDiscount}
                      onAmount={setStaffDiscount}
                      reason={staffDiscountReason}
                      onReason={setStaffDiscountReason}
                      billRupees={amountToPay}
                      testId="new-booking-discount"
                    />
                  )}

                  {/* Optional extras */}
                  <div>
                    <button type="button" onClick={() => setMoreOpen((v) => !v)} className="text-xs font-semibold text-[#5F6878] underline underline-offset-2 hover:text-[#0A66F0]">
                      {moreOpen ? "Hide Note And Second Contact" : "Add A Note Or Second Contact"}
                    </button>
                    {moreOpen && (
                      <div className="mt-3 space-y-3">
                        <Input label="Note For The Captain" value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="E.g. basement parking, gate B" />
                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                          <Input label="Second Contact Name" value={altName} onChange={(e) => setAltName(e.target.value)} />
                          <Input label="Second Contact Number" value={altPhone} inputMode="numeric" onChange={(e) => setAltPhone(cleanMobileInput(e.target.value))} error={fieldErrors.altPhone} />
                        </div>
                      </div>
                    )}
                  </div>

                  {!isManager && <ServicePrepNotice services={allServices} />}
                </>
              )}
            </div>
          )}
        </WizardShell>
        <Modal open={!!sentLink} onClose={() => navigate(queuePath)} title="Booking Created" maxWidth="max-w-md">
          {sentLink && (
            <div className="space-y-4">
              <p className="text-sm text-[#5F6878]">{sentLink.numbers} · payment link sent to the customer on WhatsApp. It confirms once paid.</p>
              <div className="flex items-center gap-2 rounded-xl border border-[#E4E9F1] bg-[#F7F9FC] px-3.5 py-2.5">
                <span className="font-mono-num min-w-0 flex-1 truncate text-sm text-[#0E1A33]">{sentLink.link}</span>
                <Button size="sm" variant="outline" onClick={() => void copyLink()}>
                  <Copy className="h-3.5 w-3.5" /> {copied ? "Copied" : "Copy"}
                </Button>
              </div>
              <Button className="w-full font-semibold" onClick={() => navigate(queuePath)}>
                Done
              </Button>
            </div>
          )}
        </Modal>
      </>
    );
  }

  // ---- customer flows: render ---------------------------------------------------
  const sectionTitle = (icon: ReactNode, title: string, aside?: ReactNode) => (
    <div className="mb-3 flex items-center justify-between gap-3">
      <h2 className="flex items-center gap-2 font-display text-[16px] font-bold text-[#0E1A33]">
        <span className="flex h-7 w-7 items-center justify-center rounded-[9px] bg-[#EEF3FA] text-[#0A66F0]">{icon}</span>
        {title}
      </h2>
      {aside}
    </div>
  );
  const divider = <div className="my-5 h-px bg-[#EEF1F5]" />;
  // "How would you like to pay?" — shown the moment a plan matches the car
  // and wash picked, so ₹0 never appears without the reason next to it. Using
  // the plan stays the default (it's what a plan holder usually wants), and
  // paying instead is one tap. Same state as the server's use_subscription.
  const passLabel = (sub: UserSubscription) =>
    sub.society_id ? "Society Plan" : `${titleCase(sub.plan_name) || "Monthly"} Pass`.replace(/ Pass Pass$/, " Pass");
  const planChoice = lineMatches.some(Boolean) || lines.some((l) => passCandidates(l).length > 0) ? (
    <div className="mt-5" data-testid="plan-choice">
      <h3 className="mb-2.5 font-display text-[16px] font-bold text-[#0E1A33]">How Would You Like To Pay?</h3>
      <div className="space-y-3">
        {lines.map((line, i) => {
          const match = lineMatches[i];
          const cands = passCandidates(line);
          // Only a custom / society plan fits: nothing is applied on its own,
          // so offer it to pick.
          if (!match) return cands.length ? <div key={i}>{passList(i, line, cands, null)}</div> : null;
          const sub = match.subs[0];
          const left = sub.remaining_service_count ?? 0;
          const total = sub.total_service_count ?? 0;
          const units = line.payload?.quantity ?? 1;
          const service = line.base ? titleCase(line.base.name) : "Wash";
          const withPlan = line.subtotal - match.coveredCount * line.baseUnitPrice;
          const where = sub.society_id && sub.society_name ? `${titleCase(sub.society_name)} · ` : "";
          const option = (usePlan: boolean, title: string, note: string, price: string) => {
            const on = match.on === usePlan;
            return (
              <button
                type="button"
                role="radio"
                aria-checked={on}
                onClick={() => setSubscriptionOverride((prev) => ({ ...prev, [i]: usePlan }))}
                className={`flex w-full items-center gap-3 rounded-[14px] border p-3.5 text-left transition ${on ? "border-[#0A66F0] bg-[#F3F7FF] ring-1 ring-[#0A66F0]" : "border-[#E4E9F1] bg-white hover:border-[#0A66F0]/50"}`}
              >
                <span aria-hidden className={`flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-full border-2 ${on ? "border-[#0A66F0]" : "border-[#C3CBD8]"}`}>
                  {on && <span className="h-2 w-2 rounded-full bg-[#0A66F0]" />}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[14px] font-semibold text-[#0E1A33]">{title}</span>
                  <span className="block text-[12px] text-[#5F6878]">{note}</span>
                </span>
                <span className={`shrink-0 text-[15px] font-bold ${usePlan ? "text-[#0A66F0]" : "text-[#0E1A33]"}`}>{price}</span>
              </button>
            );
          };
          return (
            <div key={i} role="radiogroup" aria-label={`How to pay for ${lineLabel(line)}`}>
              {lines.length > 1 && <p className="mb-1.5 text-[12px] font-semibold text-[#5F6878]">{lineLabel(line)}</p>}
              <div className="grid gap-2 @lg:grid-cols-2">
                {option(
                  true,
                  `${isCustomer ? "Use My" : "Use Their"} ${passLabel(sub)}`,
                  `${where}${service} · ${left} of ${total} left${match.coveredCount < units ? ` · covers ${match.coveredCount} of ${units}` : ""}`,
                  (match.on && liveQuote?.lines[i] ? liveQuote.lines[i].plan_extras_total ?? 0 : withPlan) > 0
                    ? `${INR(match.on && liveQuote?.lines[i] ? liveQuote.lines[i].plan_extras_total ?? 0 : withPlan)}`
                    : "Covered",
                )}
                {option(false, "Pay For This Wash", isCustomer ? "Keep your plan wash for later" : "Keep the plan wash for later", INR(line.subtotal))}
              </div>
              {match.on && (
                <div className="mt-2 rounded-[12px] bg-[#F6F8FB] p-3 text-[13px]" data-testid="plan-breakdown">
                  {(() => {
                    // The server's split of this line (plan part vs paid add-ons).
                    const row = liveQuote?.lines[i];
                    const covers = (row?.plan_covers || []).map((c) => titleCase(c.name)).join(", ") || service;
                    const extras = row?.plan_extras || [];
                    const extrasTotal = row ? row.plan_extras_total ?? 0 : Math.max(0, withPlan);
                    return (
                      <>
                        <div className="flex justify-between gap-3">
                          <span className="min-w-0 text-[#0E1A33]">Plan Covers · {covers}</span>
                          <span className="shrink-0 font-semibold text-[#15803D]">₹0</span>
                        </div>
                        {extras.map((e) => (
                          <div key={e.service_id} className="mt-1 flex justify-between gap-3 text-[#5F6878]">
                            <span className="min-w-0">Add-On (Paid) · {titleCase(e.name)}{e.qty > 1 ? ` × ${e.qty}` : ""}</span>
                            <span className="shrink-0 tabular-nums">{INR(e.amount)}</span>
                          </div>
                        ))}
                        {extrasTotal > 0 ? (
                          <div className="mt-1.5 flex justify-between gap-3 border-t border-[#E4E9F1] pt-1.5 font-semibold text-[#0E1A33]">
                            <span>Add-Ons To Pay</span>
                            <span className="tabular-nums">{INR(extrasTotal)}</span>
                          </div>
                        ) : (
                          <p className="mt-1 text-[12px] text-[#5F6878]">Want extras? Add them above — they're paid on top of your plan.</p>
                        )}
                      </>
                    );
                  })()}
                </div>
              )}
              {cands.length > 1 && (
                <div className="mt-3">
                  <p className="mb-1.5 text-[12px] font-semibold text-[#5F6878]">Which Plan?</p>
                  {passList(i, line, cands, match)}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  ) : null;
  // A plan exists but covers another car type / wash: the server says which
  // (never to a guest — a quote must not reveal anyone's plans).
  const planNotes = !isLog && liveQuote ? Array.from(new Set(liveQuote.lines.map((l) => l.plan_note).filter((n): n is string => !!n))) : [];
  const planNoteNode =
    planNotes.length > 0 ? (
      <div className="mt-4 space-y-1.5" data-testid="plan-note">
        {planNotes.map((n) => (
          <p key={n} className="flex items-start gap-2 rounded-[12px] bg-[#F6F8FB] px-3 py-2 text-[12px] text-[#5F6878]">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#0A66F0]" aria-hidden="true" />
            <span>{n}</span>
          </p>
        ))}
      </div>
    ) : mode === "public" && !user ? (
      <p className="mt-4 text-[12px] text-[#5F6878]" data-testid="plan-guest-hint">
        Have a plan? Log in first to use it — a booking without logging in is charged at the normal price.
      </p>
    ) : null;
  const introSummary =
    isCustomer && introSub && introLine ? (
      <div className="flex items-center gap-3 rounded-[16px] border border-[#CFE0FD] bg-[#F3F7FF] p-3.5">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[12px] bg-white text-[#0A66F0]">
          <Gift className="h-5 w-5" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-[14px] font-semibold text-[#0E1A33]">Using Your {introPlanName ? `${titleCase(introPlanName)} Pass` : "Pass"}</p>
          <p className="text-[12px] text-[#5F6878]">
            {titleCase(introLine.type.name)}
            {introLine.base ? ` · ${titleCase(introLine.base.name)}` : ""} · {introLeft} wash{introLeft === 1 ? "" : "es"} left
          </p>
        </div>
        <button type="button" onClick={goBack} className="shrink-0 text-[13px] font-semibold text-[#0A66F0] hover:underline">
          Change
        </button>
      </div>
    ) : null;

  const typePanel = (close: () => void) => (
    <div className="space-y-1">
      {!types.length &&
        (typesFailed && !vehicleTypes ? (
          <LoadFailed what="vehicle types" busy={typesFetching} onRetry={() => void refetchTypes()} className="px-3 py-4" />
        ) : (
          <p className="px-3 py-4 text-[13px] text-[#5F6878]">Loading…</p>
        ))}
      {types.map((t) => {
        const meta = vehicleMeta(t);
        const on = draft.typeId === t.id;
        return (
          <PickerOption
            key={t.id}
            selected={on}
            onSelect={() => {
              const base = pickType(t.id);
              close();
              if (!base) window.setTimeout(() => setOpenPicker("service"), 200);
            }}
          >
            <span className="flex h-11 w-[70px] shrink-0 items-center justify-center rounded-[10px] bg-[#EEF3FA]">
              <Img eager src={meta.image} alt="" className="max-h-9 max-w-[62px] object-contain" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-[14px] font-semibold text-[#0E1A33]">{titleCase(t.name)}</span>
              {meta.examples && <span className="block text-[12px] text-[#5F6878]">{meta.examples}</span>}
            </span>
            {on && <CheckCircle2 className="h-5 w-5 shrink-0 text-[#0A66F0]" />}
          </PickerOption>
        );
      })}
    </div>
  );

  const servicePanel = (close: () => void) => {
    const groups = draft.typeId ? editingGroups : allGroups;
    return (
      <div className="space-y-1">
        {servicesLoading && <p className="px-3 py-4 text-[13px] text-[#5F6878]">Loading services…</p>}
        {!servicesLoading && servicesFailed && !catalogue && (
          <LoadFailed what="services" busy={servicesFetching} onRetry={() => void refetchServices()} className="px-3 py-4" />
        )}
        {!servicesLoading && !(servicesFailed && !catalogue) && !groups.length && (
          <p className="px-3 py-4 text-[13px] text-[#5F6878]">No services for this vehicle yet.</p>
        )}
        {groups.map((g) => {
          const on = shownServiceKey === g.key;
          const offerTag = g.variants.find((v) => v.offer_tag?.trim())?.offer_tag?.trim();
          let shown: number;
          let struck: number | null;
          let from = false;
          let inPlan = false;
          if (draft.typeId) {
            shown = unit(g.primary, draft.typeId);
            const { price, original } = priceForType(g.primary, draft.typeId);
            struck = shown < price ? price : original;
            const cardLine = lineFor({ ...draft, base: g.key, addons: [] });
            inPlan = !!cardLine?.payload && !!passFor(draft.typeId, cardLine.payload.service_ids, new Set());
          } else {
            const pv = priceView(g.primary);
            shown = pv.final;
            struck = pv.original;
            from = pv.varies;
          }
          return (
            <PickerOption
              key={g.key}
              selected={on}
              onSelect={() => {
                pickService(g.key);
                close();
                if (!draft.typeId) window.setTimeout(() => setOpenPicker("type"), 200);
              }}
            >
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                  <span className="text-[14px] font-semibold text-[#0E1A33]">{titleCase(g.label)}</span>
                  {(g.primary.duration_minutes || g.variants.some((v) => v.prepaid_only)) && (
                    <span className="text-[12px] text-[#8A93A3]">
                      {g.primary.duration_minutes ? `${g.primary.duration_minutes} mins` : ""}
                      {g.variants.some((v) => v.prepaid_only) ? `${g.primary.duration_minutes ? " · " : ""}Pay Online` : ""}
                    </span>
                  )}
                  {offerTag && <span className="rounded-full bg-[#FFDA05] px-2 py-0.5 text-[12px] font-bold uppercase tracking-wide text-[#0E1A33]">{offerTag}</span>}
                  {inPlan && (
                    <span className="inline-flex items-center gap-1 rounded-full bg-[#E8F0FE] px-2 py-0.5 text-[12px] font-bold text-[#0A66F0]">
                      <BadgeCheck className="h-3 w-3" /> In Your Plan
                    </span>
                  )}
                </span>
                <WhatsIncludedButton onOpen={() => setInfoService(g.primary)} />
              </span>
              <span className="shrink-0 text-right">
                {struck != null && struck > shown && <span className="block text-[12px] text-[#9AA3B2] line-through">{INR(struck)}</span>}
                <span className="font-display text-[15px] font-bold text-[#0E1A33]">
                  {from ? <span className="mr-0.5 text-[12px] font-medium text-[#5F6878]">from</span> : null}
                  {INR(shown)}
                </span>
              </span>
            </PickerOption>
          );
        })}
      </div>
    );
  };

  const addonList = editingAddons;
  const extrasRow =
    editing?.base ? (
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <span className="inline-flex h-9 items-center gap-2 rounded-full border border-[#E4E9F1] bg-white pl-3 pr-1">
          <span className="text-[13px] text-[#5F6878]">{editingIsBike ? "Bikes" : "Cars"}</span>
          <button type="button" aria-label="One less" disabled={draft.count <= 1} onClick={() => setCount(draft.count - 1)} className="flex h-7 w-7 items-center justify-center rounded-full bg-[#F1F4F9] text-[15px] font-bold text-[#0E1A33] disabled:opacity-35">
            −
          </button>
          <span className="w-4 text-center text-[14px] font-semibold text-[#0E1A33]">{draft.count}</span>
          <button type="button" aria-label="One more" disabled={draft.count >= 10} onClick={() => setCount(draft.count + 1)} className="flex h-7 w-7 items-center justify-center rounded-full bg-[#F1F4F9] text-[15px] font-bold text-[#0E1A33] disabled:opacity-35">
            +
          </button>
        </span>
        {totalVehicles < maxVehicles && (
          <button type="button" onClick={addAnother} className="inline-flex h-9 items-center gap-1 px-1 text-[13px] font-semibold text-[#0A66F0] hover:underline">
            <Plus className="h-3.5 w-3.5" /> Add Another Vehicle
          </button>
        )}
      </div>
    ) : null;

  // Extras sit under the time slots (founder call): pick the wash, then the
  // time, then anything extra.
  const addonsRow =
    editing?.base && addonList.length > 0 ? (
      <div className="mt-5">
        <p className="mb-2 text-[13px] font-semibold text-[#0E1A33]">
          Add Extras <span className="font-normal text-[#5F6878]">· Optional</span>
        </p>
        <div className="flex flex-wrap items-center gap-2">
          {addonList.map((a) => {
            const on = draft.addons.includes(a.id);
            const perBike = editingIsBike && editingKit?.bikePolish && a.id === editingKit.bikePolish.id;
            return (
              <button
                key={a.id}
                type="button"
                onClick={() => toggleAddon(a.id)}
                aria-pressed={on}
                className={`inline-flex h-9 items-center gap-1 rounded-full border px-3 text-[13px] font-medium transition ${on ? "border-[#0A66F0] bg-[#F3F7FF] text-[#0A66F0]" : "border-[#E4E9F1] bg-white text-[#0E1A33] hover:border-[#0A66F0]/50"}`}
              >
                {on ? <CheckCircle2 className="h-3.5 w-3.5" /> : <Plus className="h-3.5 w-3.5" />}
                {titleCase(a.name)} · {INR(unit(a, draft.typeId))}
                {perBike ? "/bike" : ""}
              </button>
            );
          })}
        </div>
      </div>
    ) : null;

  const addedList =
    added.length > 0 ? (
      <div className="mb-4 space-y-2">
        {added.map((d, i) => {
          const li = lines.findIndex((x) => x.draft === d);
          const l = lines[li];
          if (!l) return null;
          return (
            <div key={`${d.typeId}-${i}`} className="flex items-center gap-3 rounded-[14px] border border-[#E4E9F1] bg-[#FAFBFD] p-2.5">
              <span className="flex h-9 w-[54px] shrink-0 items-center justify-center rounded-[10px] bg-[#EEF3FA]">
                <Img eager src={vehicleMeta(l.type).image} alt="" className="max-h-7 max-w-[48px] object-contain" />
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[14px] font-semibold text-[#0E1A33]">{lineLabel(l).split(" · ")[0]}</span>
                <span className="block truncate text-[12px] text-[#5F6878]">{lineService(l)}</span>
              </span>
              <span className="shrink-0 text-[14px] font-semibold text-[#0E1A33]">{lineTotalText(li)}</span>
              <button type="button" onClick={() => editAdded(i)} className="shrink-0 text-[13px] font-semibold text-[#0A66F0] hover:underline">
                Edit
              </button>
              <button type="button" onClick={() => removeAdded(i)} aria-label="Remove this vehicle" className="shrink-0 text-[#9AA3B2] hover:text-[var(--color-error)]">
                <Trash2 className="h-4 w-4" />
              </button>
            </div>
          );
        })}
      </div>
    ) : null;

  return (
    <>
      {needsOtp && (
        <BookingOtpModal
          open={otpOpen}
          phone={validateIndianMobile(phone) || phone.trim()}
          initialError={otpError}
          onClose={() => setOtpOpen(false)}
          onEditNumber={() => {
            setOtpOpen(false);
            setTimeout(() => phoneRef.current?.focus(), 0);
          }}
          onVerified={(proof) => {
            setVerified({ phone: validateIndianMobile(phone) || phone.trim(), proof });
            setOtpOpen(false);
            void submit(proof);
          }}
        />
      )}

      {opening && (
        <div role="status" aria-live="polite" className="fixed inset-0 z-[70] flex flex-col items-center justify-center gap-3 bg-white/90">
          <Spinner className="h-8 w-8" />
          <p className="text-sm font-medium text-[#0E1A33]">Opening Payment…</p>
        </div>
      )}
      {payFlow && (
        <PayOrCashDialog
          api={{ key: payFlow.ctx.ticket, state: () => ticketPayApi(payFlow.ctx.ticket).state(), switchToCash: () => ticketPayApi(payFlow.ctx.ticket).switchToCash() }}
          reason={payFlow.reason}
          info={payFlow.info}
          slotLabel={payFlow.ctx.slotLabel}
          onRetry={() => void runPayment(payFlow.ctx)}
          onCashDone={() => toThankYou(payFlow.ctx, { awaiting_payment: false, payment_method: "cash", payment_link: null })}
          onAlreadySettled={() => toThankYou(payFlow.ctx, { awaiting_payment: false, payment_link: null })}
          onClose={() => toThankYou(payFlow.ctx)}
        />
      )}

      <ServiceIncludesPopup service={infoService} all={services} onClose={() => setInfoService(null)} />

      <div className={pageLayout ? "min-h-dvh bg-[#F6F8FC] pb-16 font-sans" : "font-sans"} style={V2_THEME}>
        {step === 0 && <BookHero variant={pageLayout ? "page" : "app"} />}

        <div className={pageLayout ? `relative mx-auto w-full max-w-[1200px] px-4 sm:px-6 ${step === 0 ? "-mt-6 sm:-mt-12" : "pt-5 sm:pt-8"}` : ""}>
          {step === 1 && (
            <div className="mb-4 flex items-center gap-3">
              <button type="button" onClick={goBack} aria-label="Back to the slots" className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full border border-[#E4E9F1] bg-white text-[#0E1A33] transition hover:border-[#0A66F0]">
                <ArrowLeft className="h-5 w-5" />
              </button>
              <div className="min-w-0">
                <p className="text-[12px] font-semibold uppercase tracking-[0.14em] text-[#0A66F0]">Step 2 of 2</p>
                <h1 className="font-display text-[20px] font-extrabold leading-tight tracking-[-0.01em] text-[#0E1A33] sm:text-[22px]">Confirm &amp; Book</h1>
              </div>
            </div>
          )}

          <div className="@container/book">
            <div className="grid grid-cols-1 items-start gap-5 @4xl/book:grid-cols-[minmax(0,1fr)_340px]">
              {/* LEFT */}
              <div className="min-w-0 space-y-4">
                {step === 0 ? (
                  <>
                    <div className={`${CARD} @container p-4 sm:p-5`}>
                      {planIssue && (
                        <p role="status" className="mb-4 flex items-start gap-2 rounded-[12px] bg-[#F3F7FF] px-3 py-2.5 text-[13px] text-[#0E1A33]">
                          <Info className="mt-0.5 h-4 w-4 shrink-0 text-[#0A66F0]" />
                          <span>{planIssue}</span>
                        </p>
                      )}
                      {addedList}
                      {added.length > 0 && (
                        <div className="mb-2 flex items-center justify-between gap-3">
                          <p className="text-[13px] font-semibold text-[#0E1A33]">
                            Vehicle {added.length + 1}
                            {!draftReady && <span className="font-normal text-[#5F6878]"> · Optional</span>}
                          </p>
                          {draft.typeId && !draftReady && (
                            <button type="button" onClick={() => setDraft(EMPTY_DRAFT)} className="text-[12px] font-semibold text-[#5F6878] hover:text-[#0E1A33]">
                              Cancel
                            </button>
                          )}
                        </div>
                      )}

                      <div className="grid grid-cols-1 gap-3 @2xl:grid-cols-3">
                        <PickerField
                          icon={editingIsBike ? <BikeIcon /> : <Car className="h-5 w-5" />}
                          label="Car Type"
                          value={editingType ? keepTogether(vehicleLabel(editingType), "(") : ""}
                          placeholder="Select Car Type"
                          sheetTitle="Choose Your Vehicle"
                          open={openPicker === "type"}
                          onOpenChange={(o) => setOpenPicker(o ? "type" : null)}
                        >
                          {typePanel}
                        </PickerField>
                        <PickerField
                          icon={<SprayCan className="h-5 w-5" />}
                          label="Service"
                          value={serviceGroupLabel(shownServiceKey)}
                          placeholder="Select Service"
                          sheetTitle={editingType ? `Services For ${titleCase(editingType.name)}` : "Choose A Service"}
                          open={openPicker === "service"}
                          onOpenChange={(o) => setOpenPicker(o ? "service" : null)}
                        >
                          {servicePanel}
                        </PickerField>
                        <PickerField
                          icon={<CalendarDays className="h-5 w-5" />}
                          label="Date & Time"
                          value={slot ? `${dayText.replace(/ /g, NBSP)} · ${formatTime12(slot.split("-")[0]).replace(" ", NBSP)}` : ""}
                          placeholder="Pick A Slot Below"
                          open={false}
                          onOpenChange={() => undefined}
                          onClick={jumpToSlots}
                          invalid={!!fieldErrors.slot}
                        />
                      </div>
                      {extrasRow}

                      <div ref={slotsRef} className="mt-6 scroll-mt-24">
                        <div className="mb-3 flex items-center justify-between gap-3">
                          <h2 className="font-display text-[18px] font-bold text-[#0E1A33]">Available Slots</h2>
                        </div>
                        {slotsBlock}
                      </div>
                      {addonsRow}
                      {isCustomer && planChoice}
                      {isCustomer && planNoteNode}
                    </div>

                    {/* Phone / narrow: price + Continue right under the slots */}
                    <div className="space-y-3 @4xl/book:hidden">
                      {lines.length > 0 && <div className={`${CARD} p-4`}>{billBlock}</div>}
                      {ctaButton}
                    </div>
                  </>
                ) : (
                  <>
                    {/* Phone / narrow: what's being booked, with a way back */}
                    <div className={`${CARD} flex items-center gap-3 p-3 @4xl/book:hidden`}>
                      <span className="flex h-12 w-[72px] shrink-0 items-center justify-center rounded-[12px] bg-[#EEF3FA]">
                        <Img eager src={heroVehicle.image} alt="" className="max-h-10 max-w-[64px] object-contain" />
                      </span>
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-[14px] font-semibold text-[#0E1A33]">{lines.map((l) => `${lineLabel(l).split(" · ")[0]} · ${lineService(l)}`).join(" + ")}</p>
                        <p className="truncate text-[12px] text-[#5F6878]">{whenText || "Pick A Time Below"}</p>
                      </div>
                      <button type="button" onClick={goBack} className="shrink-0 text-[13px] font-semibold text-[#0A66F0]">
                        Edit
                      </button>
                    </div>

                    {introSummary}

                    <div className={`${CARD} @container p-4 sm:p-5`}>
                      {confirmSlots && (
                        <>
                          {sectionTitle(<CalendarDays className="h-4 w-4" />, "When Should We Come?")}
                          {slotsBlock}
                          {divider}
                        </>
                      )}

                      {sectionTitle(<MapPin className="h-4 w-4" />, "Where Should We Come?")}
                      {addressBlock}

                      {divider}
                      {sectionTitle(<UserRound className="h-4 w-4" />, "Your Details")}
                      {isCustomer && user && user.phone ? (
                        <p className="text-[14px] text-[#5F6878]">
                          Booking as <span className="font-semibold text-[#0E1A33]">{user.full_name}</span> · +91 {user.phone}
                        </p>
                      ) : (
                        <div className="grid grid-cols-1 gap-3 @lg:grid-cols-2">
                          <label className="block">
                            <span className="mb-1.5 block text-[12px] font-medium text-[#5F6878]">Your Name</span>
                            <input className={FIELD} maxLength={100} value={name} onChange={(e) => setName(e.target.value)} placeholder="E.g. Rahul Sharma" autoComplete="name" />
                            {fieldErrors.name && (
                              <span data-field-error="true" className="mt-1 block text-[12px] font-medium text-[var(--color-error)]">
                                {fieldErrors.name}
                              </span>
                            )}
                          </label>
                          <label className="block">
                            <span className="mb-1.5 block text-[12px] font-medium text-[#5F6878]">Mobile Number</span>
                            <span className="relative block">
                              <span className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-[15px] text-[#5F6878]">+91</span>
                              <input
                                ref={phoneRef}
                                className={`${FIELD} pl-12`}
                                value={phone}
                                inputMode="numeric"
                                autoComplete="tel-national"
                                onChange={(e) => setPhone(cleanMobileInput(e.target.value))}
                                placeholder="10-digit mobile"
                              />
                            </span>
                            {fieldErrors.phone ? (
                              <span data-field-error="true" className="mt-1 block text-[12px] font-medium text-[var(--color-error)]">
                                {fieldErrors.phone}
                              </span>
                            ) : (
                              <span className="mt-1 block text-[12px] text-[#8A93A3]">Booking updates come on WhatsApp.</span>
                            )}
                          </label>
                        </div>
                      )}

                      {introSummary && lines.length === 1 && addonsRow}
                      {!(introSummary && lines.length === 1) && planChoice}
                      {planNoteNode}

                      {couponNode && (
                        <>
                          {divider}
                          {couponNode}
                        </>
                      )}

                      {amountToPay > 0 && (
                        <>
                          {divider}
                          {sectionTitle(<CreditCard className="h-4 w-4" />, "How Would You Like To Pay?")}
                          <div className="grid grid-cols-1 gap-2 @lg:grid-cols-2">
                            {payOptions
                              .filter((opt) => !onlineOnly || opt.id === "online")
                              .map((opt) => {
                                const on = payMethod === opt.id;
                                return (
                                  <button
                                    key={opt.id}
                                    type="button"
                                    onClick={() => setPaymentMethod(opt.id)}
                                    aria-pressed={on}
                                    className={`flex items-center gap-3 rounded-[14px] border p-3 text-left transition ${on ? "border-[#0A66F0] bg-[#F3F7FF] ring-1 ring-[#0A66F0]" : "border-[#E4E9F1] bg-white hover:border-[#0A66F0]/50"}`}
                                  >
                                    <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] ${on ? "bg-[#0A66F0] text-white" : "bg-[#EEF3FA] text-[#0A66F0]"}`}>
                                      <opt.icon className="h-4 w-4" />
                                    </span>
                                    <span className="min-w-0 flex-1">
                                      <span className="block text-[14px] font-semibold text-[#0E1A33]">{opt.title}</span>
                                      <span className="block text-[12px] text-[#5F6878]">{opt.sub}</span>
                                    </span>
                                    <span aria-hidden className={`flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-full border-2 ${on ? "border-[#0A66F0]" : "border-[#C3CBD8]"}`}>
                                      {on && <span className="h-2 w-2 rounded-full bg-[#0A66F0]" />}
                                    </span>
                                  </button>
                                );
                              })}
                          </div>
                          {onlineOnly && <p className="mt-2 text-[12px] text-[#5F6878]">{onlineReason}</p>}
                        </>
                      )}

                      <div className="mt-5">
                        <button type="button" onClick={() => setMoreOpen((v) => !v)} className="text-[13px] font-semibold text-[#0A66F0] hover:underline">
                          {moreOpen ? "Hide Note And Second Contact" : "+ Add A Note Or Second Contact"}
                        </button>
                        {moreOpen && (
                          <div className="mt-3 grid grid-cols-1 gap-3 @lg:grid-cols-2">
                            <label className="block @lg:col-span-2">
                              <span className="mb-1.5 block text-[12px] font-medium text-[#5F6878]">Note For The Captain</span>
                              <input className={FIELD} maxLength={500} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="E.g. flat 302, basement parking, gate B" />
                            </label>
                            <label className="block">
                              <span className="mb-1.5 block text-[12px] font-medium text-[#5F6878]">Second Contact Name</span>
                              <input className={FIELD} maxLength={100} value={altName} onChange={(e) => setAltName(e.target.value)} />
                            </label>
                            <label className="block">
                              <span className="mb-1.5 block text-[12px] font-medium text-[#5F6878]">Second Contact Number</span>
                              <input className={FIELD} value={altPhone} inputMode="numeric" onChange={(e) => setAltPhone(cleanMobileInput(e.target.value))} />
                              {fieldErrors.altPhone && (
                                <span data-field-error="true" className="mt-1 block text-[12px] font-medium text-[var(--color-error)]">
                                  {fieldErrors.altPhone}
                                </span>
                              )}
                            </label>
                          </div>
                        )}
                      </div>

                    </div>

                    {/* Phone / narrow: the bill and Book */}
                    <div className="space-y-3 @4xl/book:hidden">
                      <div className={`${CARD} p-4`}>{billBlock}</div>
                      {ctaButton}
                    </div>
                  </>
                )}
              </div>

              {/* RIGHT: Booking Summary (wide screens) */}
              <div className="hidden @4xl/book:sticky @4xl/book:top-24 @4xl/book:block">{summaryCard}</div>
            </div>
          </div>
        </div>
      </div>
    </>
  );
}

const NBSP = "\u00A0";
/** Glues the part from `from` on into one unbreakable phrase ("(i10, Swift etc.)"). */
function keepTogether(text: string, from: string): string {
  const i = text.indexOf(from);
  return i < 0 ? text : text.slice(0, i) + text.slice(i).replace(/ /g, NBSP);
}

function BikeIcon({ className = "h-5 w-5" }: { className?: string }) {
  return <Bike className={className} />;
}
