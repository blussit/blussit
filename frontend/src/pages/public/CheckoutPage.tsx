import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Helmet } from "react-helmet-async";
import { ArrowLeft, Banknote, Check, CreditCard, MapPin, Plus, ShieldCheck, Ticket } from "lucide-react";
import { CheckoutLogin } from "../../components/shop/checkout/CheckoutLogin";
import { ShopAddressCard } from "../../components/shop/address/ShopAddressCard";
import { ShopAddressForm } from "../../components/shop/address/ShopAddressForm";
import { useShopAddresses } from "../../components/shop/address/useShopAddresses";
import { ShopFrame } from "../../components/shop/ShopFrame";
import { ErrorState, Spinner } from "../../components/ui";
import { OffersSheet } from "../../components/shop/OffersSheet";
import { ShopProductArt } from "../../components/shop/ShopProductArt";
import { Stepper } from "../../components/shop/ProductCard";
import { INR } from "../../components/public/landing/shared";
import { IVORY, MUTED, NAVY, RULE, SERIF } from "../../components/shop/tokens";
import { useCart } from "../../context/CartContext";
import { stockIssueText } from "../../lib/shop";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { addressErrors, addressFields, BLANK_ADDRESS, isPincode, streetLine } from "../../lib/shopAddress";
import { payForShopOrder, ShopPaymentCancelled } from "../../lib/shopPayment";
import { shopApi, type DeliveryAddress, type Quote, type SavedAddress } from "../../api/shop";

const inputCls = "h-12 w-full rounded-xl border bg-white px-4 text-[15px] outline-none transition-shadow placeholder:text-[#94A3B8] focus:shadow-[0_0_0_3px_rgba(184,144,43,0.25)]";
const STEPS = ["Login", "Address", "Payment"];
type Method = "online" | "cod";

function PriceDetails({ q, count }: { q: Quote; count: number }) {
  return (
    <section className="rounded-[20px] border bg-white p-5" style={{ borderColor: RULE }} aria-label="Price details">
      <h2 className="text-[13px] font-bold uppercase tracking-wide" style={{ color: MUTED }}>Price Details ({count} {count === 1 ? "item" : "items"})</h2>
      <dl className="mt-3 space-y-2 text-[14px]">
        <div className="flex justify-between"><dt>Items Total</dt><dd>{INR(q.subtotal)}</dd></div>
        {q.discount > 0 && <div className="flex justify-between text-[#15803D]"><dt>Discount{q.discount_label ? ` (${q.discount_label})` : ""}</dt><dd>−{INR(q.discount)}</dd></div>}
        {q.coupon_discount > 0 && <div className="flex justify-between text-[#15803D]"><dt>Coupon{q.coupon ? ` (${q.coupon.code})` : ""}</dt><dd>−{INR(q.coupon_discount)}</dd></div>}
        <div className="flex justify-between"><dt>Delivery</dt><dd className={q.shipping_fee ? "" : "font-semibold text-[#15803D]"}>{q.shipping_fee ? INR(q.shipping_fee) : "Free"}</dd></div>
        {q.cod_fee > 0 && <div className="flex justify-between"><dt>Cash On Delivery Fee</dt><dd>{INR(q.cod_fee)}</dd></div>}
        <div className="flex items-baseline justify-between border-t pt-3 text-[16px] font-bold" style={{ borderColor: RULE }}><dt>Total</dt><dd className="text-[20px]">{INR(q.total)}</dd></div>
      </dl>
      {q.free_shipping_above > 0 && q.shipping_fee > 0 && <p className="mt-3 rounded-lg px-3 py-2 text-[12.5px]" style={{ backgroundColor: IVORY }}>Add {INR(q.free_shipping_above - (q.subtotal - q.discount))} more for free delivery.</p>}
    </section>
  );
}

/** /checkout - three steps in one place: 1 Login (mobile + code), 2 Address, 3 Payment and review. Then Razorpay, then the order. */
export default function CheckoutPage() {
  const { lines, quote: cartQuote, setQty, remove, clear, count } = useCart();
  const { user } = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const isCustomer = user?.role === "customer";
  const book = useShopAddresses(isCustomer ? user?.id : undefined);
  const [f, setF] = useState<DeliveryAddress>(BLANK_ADDRESS); // the address being typed
  const [editing, setEditing] = useState<{ id: string | null } | null>(null); // which one the form is for
  const [makeDefault, setMakeDefault] = useState(false);
  const [picked, setPicked] = useState(""); // the saved address chosen for this order
  const [method, setMethod] = useState<Method>("online");
  const [tried, setTried] = useState(false);
  const [paying, setPaying] = useState(false);
  const [couponCode, setCouponCode] = useState(() => sessionStorage.getItem("blussit:shop-coupon") ?? ""); // the code that is applied (kept for this visit)
  const [couponInput, setCouponInput] = useState("");
  const [offersOpen, setOffersOpen] = useState(false);
  const applyCoupon = (code: string) => {
    const c = code.trim().toUpperCase();
    setCouponCode(c);
    setCouponInput("");
    if (c) sessionStorage.setItem("blussit:shop-coupon", c);
    else sessionStorage.removeItem("blussit:shop-coupon");
  };

  const { data: settings } = useQuery({ queryKey: ["shop-settings-public"], queryFn: shopApi.settings, staleTime: 120_000 });
  // With nothing saved yet, the form opens by itself, filled from the last order or the account.
  const empty = book.fetched && !book.error && book.list.length === 0;
  const formOpen = isCustomer && (!!editing || empty);
  const selected = book.list.find((a) => a.id === picked) ?? book.list.find((a) => a.is_default) ?? book.list[0];
  const { data: last } = useQuery({ queryKey: ["shop-last-address", user?.id ?? ""], queryFn: shopApi.lastAddress, enabled: isCustomer && empty });
  const mine = useCallback(() => ({ name: user?.full_name ?? "", phone: (user?.phone ?? "").replace(/\D/g, "").slice(-10) }), [user]);
  useEffect(() => {
    if (!empty) return;
    setF((cur) => (cur.line1 || cur.pincode ? cur : { ...BLANK_ADDRESS, ...mine(), ...(last ?? {}) }));
  }, [empty, last, mine]);

  // A refresh must not lose the chosen address or a half-typed new one: both are kept for this tab until the order is placed.
  const draftKey = isCustomer && user?.id ? `blussit:shop-addr:${user.id}` : "";
  useEffect(() => {
    if (!draftKey) return;
    try {
      setPicked(sessionStorage.getItem(`${draftKey}:picked`) ?? "");
      const d = JSON.parse(sessionStorage.getItem(draftKey) || "null");
      if (d && typeof d.line2 === "string") {
        setF({ ...BLANK_ADDRESS, ...d });
        setEditing({ id: null });
      }
    } catch { /* no draft */ }
  }, [draftKey]);
  useEffect(() => {
    if (draftKey && formOpen && !editing?.id && (f.line1 || f.pincode)) try { sessionStorage.setItem(draftKey, JSON.stringify(f)); } catch { /* storage blocked */ }
  }, [draftKey, formOpen, editing, f]);
  const pick = (id: string) => {
    setPicked(id);
    try { sessionStorage.setItem(`${draftKey}:picked`, id); } catch { /* storage blocked */ }
  };
  const closeForm = () => {
    setEditing(null);
    setTried(false);
    if (draftKey) sessionStorage.removeItem(draftKey);
  };
  const openForm = (a: SavedAddress | null) => {
    setF(a ? addressFields(a) : { ...BLANK_ADDRESS, ...mine() });
    setMakeDefault(a?.is_default ?? false);
    setTried(false);
    setEditing({ id: a?.id ?? null });
  };

  const active: DeliveryAddress | undefined = formOpen ? f : selected; // what the order total and delivery check are for
  const pinOk = isPincode(active?.pincode ?? "");
  const key = JSON.stringify(lines.map((l) => [l.kind, l.id, l.qty]));
  const { data: quote, isFetching, isError: quoteError, refetch: refetchQuote } = useQuery({
    queryKey: ["shop-checkout-quote", key, active?.state ?? "", pinOk ? active!.pincode : "", method, couponCode, user?.id ?? ""],
    enabled: lines.length > 0,
    placeholderData: (prev) => prev,
    retry: false,
    queryFn: () => shopApi.quote({ items: lines, payment_method: method, ...(couponCode ? { coupon_code: couponCode } : {}), ...(pinOk ? { state: active!.state, pincode: active!.pincode } : {}) }),
  });
  const q = quote ?? cartQuote;
  // The courier may not collect cash at this pincode.
  useEffect(() => { if (method === "cod" && quote && quote.cod_available === false) setMethod("online"); }, [method, quote]);

  // The step lives in the address bar, so the phone's Back button walks back one step. Step 1 whenever nobody is signed in.
  const wanted = Number(params.get("step")) || 2;
  const step = !isCustomer ? 1 : wanted >= 3 && selected && !editing ? 3 : 2;
  const go = (n: number) => setParams(n === 2 ? {} : { step: String(n) });

  const place = useMutation({
    mutationFn: async () => {
      const { order, checkout } = await shopApi.createOrder({ items: lines, address: addressFields(selected!), payment_method: method, ...(quote?.coupon ? { coupon_code: quote.coupon.code } : {}) });
      if (!checkout) return order;
      setPaying(true);
      try {
        return await payForShopOrder(order.id, checkout, { name: selected!.name, contact: selected!.phone });
      } catch (err) {
        if (err instanceof ShopPaymentCancelled) await shopApi.cancelOrder(order.id, "Payment window closed").catch(() => undefined);
        throw err;
      } finally {
        setPaying(false);
      }
    },
    onSuccess: (order) => {
      if (draftKey) [draftKey, `${draftKey}:picked`].forEach((k) => sessionStorage.removeItem(k));
      clear();
      applyCoupon("");
      navigate(`/app/shop/orders/${order.id}?placed=1`, { replace: true });
    },
    onError: (e) => toast.push({ tone: e instanceof ShopPaymentCancelled ? "warning" : "error", title: e instanceof ShopPaymentCancelled ? "Payment cancelled" : "Couldn't place the order", message: e instanceof ShopPaymentCancelled ? "Nothing was charged. Your cart is still here." : getErrorMessage(e) }),
  });

  const onBack = () => (step === 3 ? go(2) : navigate("/products"));
  const tracker = (
    <ol className="flex items-center justify-center gap-1.5 text-[11px] font-bold uppercase tracking-normal sm:gap-2 sm:text-[12px] sm:tracking-wide" aria-label="Checkout steps">
      {STEPS.map((s, i) => {
        const n = i + 1;
        const done = n < step;
        return (
          <li key={s} className="flex items-center gap-1.5 sm:gap-2" aria-current={n === step ? "step" : undefined} style={{ color: n <= step ? NAVY : "#9AA3B2" }}>
            {i > 0 && <span className="h-px w-3 sm:w-12" style={{ backgroundColor: n <= step ? NAVY : RULE }} aria-hidden="true" />}
            <span className="flex h-6 w-6 items-center justify-center rounded-full text-[11px]" style={{ backgroundColor: done ? "#15803D" : n === step ? NAVY : "#EEF0F4", color: n <= step ? "#fff" : "#9AA3B2" }}>{done ? <Check className="h-3.5 w-3.5" strokeWidth={3} /> : n}</span>
            {s}
          </li>
        );
      })}
    </ol>
  );
  const head = <Helmet><title>Checkout | Blussit</title><meta name="robots" content="noindex" /></Helmet>;
  // Signed in: the checkout is a page of the customer app (same bottom bar). Signed out: a focused page with just the steps.
  const shell = (body: React.ReactNode, bar?: React.ReactNode) =>
    isCustomer ? (
      <ShopFrame>
        {head}
        <div className="mx-auto max-w-4xl pb-24 lg:pb-4">
          <div className="mb-3 flex items-center gap-2">
            <button type="button" aria-label="Back" onClick={onBack} className="-ml-2 flex h-10 w-10 items-center justify-center rounded-full hover:bg-gray-100"><ArrowLeft className="h-5 w-5" /></button>
            <span className="text-[17px] font-bold">Checkout</span>
            <span className="ml-auto flex items-center gap-1.5 text-[12px] font-semibold" style={{ color: MUTED }}><ShieldCheck className="h-4 w-4 text-[#15803D]" aria-hidden="true" />100% Secure</span>
          </div>
          <div className="mb-5">{tracker}</div>
          {body}
        </div>
        {bar}
      </ShopFrame>
    ) : (
      <div className="min-h-screen" style={{ color: NAVY, backgroundColor: "#FBFAF6" }}>
        {head}
        <header className="sticky top-0 z-30 border-b bg-white" style={{ borderColor: RULE }}>
          <div className="container-page flex h-14 items-center gap-3">
            <button type="button" aria-label="Back" onClick={onBack} className="-ml-2 flex h-10 w-10 items-center justify-center rounded-full hover:bg-gray-100"><ArrowLeft className="h-5 w-5" /></button>
            <Link to="/" aria-label="Blussit home"><img src="/img/blussit-logo-480.webp" alt="BLUSSIT" className="h-6 w-auto" /></Link>
            <span className="ml-auto flex items-center gap-1.5 text-[12px] font-semibold" style={{ color: MUTED }}><ShieldCheck className="h-4 w-4 text-[#15803D]" aria-hidden="true" />100% Secure</span>
          </div>
          <div className="container-page pb-3">{tracker}</div>
        </header>
        <main className="container-page pb-40 pt-5 md:pb-16 md:pt-8">{body}</main>
        {bar}
      </div>
    );

  if (lines.length === 0) {
    return shell(
      <div className="mx-auto mt-6 max-w-xl rounded-[24px] border bg-white px-6 py-14 text-center" style={{ borderColor: RULE }}>
        <p className="text-[26px] font-semibold" style={{ fontFamily: SERIF }}>Your Bag Is Empty</p>
        <Link to="/products" className="btn-gold mt-5 inline-flex h-12 items-center rounded-full px-7 text-[15px] font-bold" style={{ color: NAVY }}>Browse Products</Link>
      </div>,
    );
  }

  const addresses = book.loading ? <Spinner /> : book.error ? (
    <ErrorState message="Couldn't load your saved addresses." onRetry={() => void book.retry()} />
  ) : formOpen ? (
    <section aria-label="Delivery address" className="rounded-[20px] border bg-white p-5" style={{ borderColor: RULE }}>
      <ShopAddressForm value={f} onChange={setF} showErrors={tried} isDefault={makeDefault || empty} onDefaultChange={setMakeDefault} />
      {!empty && <button type="button" onClick={closeForm} className="mt-4 min-h-[36px] text-[13.5px] font-semibold underline underline-offset-4">Back To Saved Addresses</button>}
    </section>
  ) : (
    <div className="space-y-3">
      <div className="space-y-3" role="radiogroup" aria-label="Saved delivery addresses">
        {book.list.map((a) => <ShopAddressCard key={a.id} a={a} selected={a.id === selected?.id} onSelect={() => pick(a.id)} onEdit={() => openForm(a)} onDelete={() => void book.remove(a)} />)}
      </div>
      <button type="button" onClick={() => openForm(null)} className="flex h-12 w-full items-center justify-center gap-2 rounded-xl border-2 border-dashed text-[14.5px] font-semibold" style={{ borderColor: NAVY, color: NAVY }}><Plus className="h-4 w-4" aria-hidden="true" />Add New Address</button>
    </div>
  );

  const bar = (label: string, onClick: () => void, disabled: boolean) => (
    <div className={`fixed inset-x-0 border-t bg-white px-4 pt-3 shadow-[0_-8px_24px_rgba(14,26,51,0.08)] md:hidden ${isCustomer ? "bottom-[calc(4.1rem+env(safe-area-inset-bottom))] z-[41] pb-3" : "bottom-0 z-30 pb-[max(0.75rem,env(safe-area-inset-bottom))]"}`} style={{ borderColor: RULE }}>
      <div className="mx-auto flex max-w-md items-center gap-3">
        <div className="min-w-0"><p className="text-[11px] font-semibold uppercase" style={{ color: MUTED }}>Total</p><p className="text-[20px] font-bold leading-tight">{q ? INR(q.total) : "..."}</p></div>
        <button type="button" onClick={onClick} disabled={disabled} className="btn-gold h-12 min-w-0 flex-1 rounded-xl text-[15px] font-bold disabled:opacity-60" style={{ color: NAVY }}>{label}</button>
      </div>
    </div>
  );

  const toPayment = async () => {
    if (formOpen) {
      setTried(true);
      if (Object.keys(addressErrors(f)).length || isFetching || quote?.delivery_error) return;
      try {
        const saved = await book.save.mutateAsync({ id: editing?.id ?? null, body: { ...addressFields(f), is_default: makeDefault || empty } });
        pick(saved.id);
      } catch { return; /* the hook has already said why */ }
      closeForm();
    } else if (!selected || isFetching || quote?.delivery_error) return;
    go(3);
  };
  const pay = () => {
    if (!q?.can_order || !selected || lines.length === 0) return;
    place.mutate();
  };
  const payLabel = place.isPending ? (paying ? "Waiting For Payment" : "Placing Order") : method === "cod" ? "Place Order" : `Pay ${q ? INR(q.total) : ""}`;
  const payDisabled = place.isPending || isFetching || !q || !q.can_order;

  const priceCol = q && <div className="space-y-4 lg:sticky lg:top-36 lg:self-start"><PriceDetails q={q} count={count} /></div>;

  return shell(
    <>
      {!q && quoteError && step !== 1 && (
        <div className="mx-auto mb-4 max-w-4xl rounded-2xl bg-[#FEF3F2] px-4 py-4 text-[14px] text-[#B42318]" role="alert">
          <b>Couldn't load your order total.</b> Check your connection. Your items are saved.
          <button type="button" onClick={() => void refetchQuote()} className="ml-3 font-semibold underline underline-offset-4">Try Again</button>
        </div>
      )}
      {step === 1 && (
        <div className="mx-auto grid max-w-4xl gap-6 md:grid-cols-[1fr_340px]">
          <div><CheckoutLogin onDone={() => go(2)} /></div>
          <div className="hidden md:block">{priceCol}</div>
        </div>
      )}

      {step === 2 && (
        <div className="mx-auto grid max-w-4xl gap-6 md:grid-cols-[1fr_340px]">
          <div>
            <h1 className="mb-3 text-[24px] font-semibold" style={{ fontFamily: SERIF }}>Delivery Address</h1>
            {addresses}
            {pinOk && quote?.delivery_error && <p className="mt-3 rounded-xl bg-[#FEF3F2] px-4 py-3 text-[13.5px] text-[#B42318]" role="alert">{quote.delivery_error}.{quote.allowed_states.length === 1 && !quote.delivery_error.includes("only within") ? ` We deliver only within ${quote.allowed_states[0]} for now.` : ""}</p>}
            <button type="button" onClick={() => void toPayment()} disabled={book.loading || book.save.isPending} className="btn-gold mt-5 hidden h-12 w-full items-center justify-center rounded-xl text-[15px] font-bold disabled:opacity-60 md:flex" style={{ color: NAVY }}>{formOpen ? "Save And Continue" : "Deliver To This Address"}</button>
          </div>
          <div className="hidden md:block">{priceCol}</div>
        </div>
      )}

      {step === 3 && q && selected && (
        <div className="mx-auto grid max-w-4xl gap-6 md:grid-cols-[1fr_340px]">
          <div className="space-y-5">
            <section aria-label="Delivering to" className="flex items-start gap-3 rounded-[16px] border bg-white p-4" style={{ borderColor: RULE }}>
              <MapPin className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
              <p className="min-w-0 flex-1 break-words text-[14px] leading-snug"><b>Deliver to {selected.name}</b><br /><span style={{ color: MUTED }}>{streetLine(selected)}, {selected.city}, {selected.state} {selected.pincode}<br />{selected.phone}</span></p>
              <button type="button" onClick={() => go(2)} className="text-[13px] font-semibold underline underline-offset-4">Change</button>
            </section>

            <section aria-label="Items" className="rounded-[20px] border bg-white p-4" style={{ borderColor: RULE }}>
              <h2 className="text-[13px] font-bold uppercase tracking-wide" style={{ color: MUTED }}>Review Items</h2>
              <ul className="mt-2 divide-y" style={{ borderColor: RULE }}>
                {q.lines.map((l) => (
                  <li key={`${l.kind}-${l.id}`} className="flex items-center gap-3 py-3.5" style={{ borderColor: RULE }}>
                    <span className="flex h-[64px] w-[56px] shrink-0 items-end justify-center rounded-lg pb-1" style={{ backgroundColor: IVORY }}><ShopProductArt p={{ id: l.id, name: l.name, size_label: l.size_label, images: l.image ? [l.image] : [], category: null }} className="h-[52px] w-auto" /></span>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-[16px] font-semibold leading-tight" style={{ fontFamily: SERIF }}>{l.name}</p>
                      <p className="text-[12px]" style={{ color: MUTED }}>{[l.kind === "combo" ? "Combo" : "", l.size_label].filter(Boolean).join(" · ")}</p>
                      <div className="mt-1.5 flex items-center gap-3">
                        <Stepper qty={l.qty} onChange={(n) => setQty(l.id, n, l.kind)} size="sm" />
                        <button type="button" onClick={() => remove(l.id, l.kind)} className="text-[12px] font-semibold underline underline-offset-4" style={{ color: MUTED }}>Remove</button>
                      </div>
                    </div>
                    <span className="text-[15px] font-bold">{INR(l.line_total)}</span>
                  </li>
                ))}
              </ul>
              {q.issues.length > 0 && <p className="mt-2 rounded-lg bg-[#FEF3F2] px-3 py-2 text-[13px] text-[#B42318]" role="alert">{stockIssueText(q.issues[0].message)}</p>}
            </section>

            <section aria-label="Coupon" className="rounded-[20px] border bg-white p-4" style={{ borderColor: RULE }}>
              <h2 className="flex items-center gap-2 text-[13px] font-bold uppercase tracking-wide" style={{ color: MUTED }}><Ticket className="h-4 w-4" aria-hidden="true" />Have A Coupon?</h2>
              {couponCode && q.coupon ? (
                <div className="mt-3 flex items-center gap-3 rounded-xl px-3.5 py-3" style={{ backgroundColor: "#F0FAF3" }}>
                  <Check className="h-5 w-5 shrink-0 text-[#15803D]" strokeWidth={3} aria-hidden="true" />
                  <p className="min-w-0 flex-1 text-[14px] leading-tight"><b className="font-mono tracking-wide">{q.coupon.code}</b> applied<span className="block text-[12.5px] text-[#15803D]">You save {INR(q.coupon.discount)}</span></p>
                  <button type="button" onClick={() => applyCoupon("")} className="text-[13px] font-semibold underline underline-offset-4">Remove</button>
                </div>
              ) : (
                <form className="mt-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); if (couponInput.trim()) applyCoupon(couponInput); }}>
                  <input id="co-coupon" aria-label="Coupon code" value={couponInput} onChange={(e) => setCouponInput(e.target.value.toUpperCase().replace(/[^A-Z0-9_-]/g, ""))} maxLength={20} placeholder="Enter Code" autoCapitalize="characters" className={`${inputCls} font-mono uppercase tracking-wide`} style={{ borderColor: RULE }} />
                  <button type="submit" disabled={!couponInput.trim() || isFetching} className="h-12 shrink-0 rounded-xl border-2 px-5 text-[14px] font-bold disabled:opacity-50" style={{ borderColor: NAVY, color: NAVY }}>Apply</button>
                </form>
              )}
              {couponCode && !q.coupon && !isFetching && q.coupon_error && (
                <p className="mt-2 flex items-start justify-between gap-3 rounded-lg bg-[#FEF3F2] px-3 py-2 text-[13px] text-[#B42318]" role="alert"><span><b>{couponCode}</b>: {q.coupon_error}</span><button type="button" onClick={() => applyCoupon("")} className="shrink-0 font-semibold underline underline-offset-4">Clear</button></p>
              )}
              <button type="button" onClick={() => setOffersOpen(true)} className="mt-3 text-[13px] font-semibold underline underline-offset-4" style={{ color: NAVY }}>View Offers And Coupons</button>
            </section>

            <section aria-label="Payment" className="space-y-3">
              <h2 className="text-[13px] font-bold uppercase tracking-wide" style={{ color: MUTED }}>Payment Method</h2>
              {([["online", "Pay Online", "UPI, cards and netbanking through Razorpay", CreditCard], ...(settings?.cod_enabled && q.cod_available !== false ? [["cod", "Cash On Delivery", settings.cod_fee ? `Pay when it arrives (+${INR(settings.cod_fee)})` : "Pay when it arrives", Banknote]] : [])] as [Method, string, string, typeof CreditCard][]).map(([m, title, sub, Icon]) => (
                <label key={m} className="flex cursor-pointer items-center gap-3 rounded-2xl border-2 bg-white p-4" style={{ borderColor: method === m ? NAVY : RULE, backgroundColor: method === m ? IVORY : "#fff" }}>
                  <input type="radio" name="pay" checked={method === m} onChange={() => setMethod(m)} className="h-4 w-4 accent-[#0E1A33]" />
                  <Icon className="h-5 w-5" aria-hidden="true" />
                  <span><b className="block text-[15px]">{title}</b><span className="text-[13px]" style={{ color: MUTED }}>{sub}</span></span>
                </label>
              ))}
            </section>
            {settings?.cod_enabled && q.cod_available === false && <p className="text-[12.5px]" style={{ color: MUTED }}>Cash on delivery isn't available at {selected.pincode}.</p>}
            {settings?.returns_note && <p className="text-[12.5px]" style={{ color: MUTED }}>{settings.returns_note}</p>}
          </div>
          {/* Price and button stick as one block; if only the card stuck, the button would scroll up over it. */}
          <div className="space-y-4 md:sticky md:top-24 md:self-start">
            <PriceDetails q={q} count={count} />
            <button type="button" onClick={pay} disabled={payDisabled} className="btn-gold hidden min-h-[52px] w-full items-center justify-center rounded-xl text-[16px] font-bold disabled:opacity-60 md:flex" style={{ color: NAVY }}>{payLabel}</button>
            <p className="flex items-center justify-center gap-1.5 text-center text-[12.5px]" style={{ color: MUTED }}><ShieldCheck className="h-4 w-4" aria-hidden="true" />Your bill is in My Orders once the order is delivered.</p>
          </div>
        </div>
      )}
    </>,
    <>
      {step === 2 ? bar(formOpen ? "Save And Continue" : "Deliver Here", () => void toPayment(), book.loading || book.save.isPending) : step === 3 ? bar(payLabel, pay, payDisabled) : null}
      {offersOpen && <OffersSheet onClose={() => setOffersOpen(false)} onApply={applyCoupon} appliedCode={q?.coupon?.code} />}
    </>,
  );
}
