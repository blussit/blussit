import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Helmet } from "react-helmet-async";
import { ArrowLeft, Banknote, Check, CreditCard, Heart, LogOut, MapPin, Package, Pencil, ShieldCheck, User } from "lucide-react";
import { CheckoutLogin } from "../../components/shop/checkout/CheckoutLogin";
import { ShopProductArt } from "../../components/shop/ShopProductArt";
import { Stepper } from "../../components/shop/ProductCard";
import { INR } from "../../components/public/landing/shared";
import { IVORY, MUTED, NAVY, RULE, SERIF } from "../../components/shop/tokens";
import { useCart } from "../../context/CartContext";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { INDIAN_STATES } from "../../lib/indianStates";
import { payForShopOrder, ShopPaymentCancelled } from "../../lib/shopPayment";
import { shopApi, type DeliveryAddress, type Quote } from "../../api/shop";

const inputCls = "h-12 w-full rounded-xl border bg-white px-4 text-[15px] outline-none transition-shadow placeholder:text-[#94A3B8] focus:shadow-[0_0_0_3px_rgba(184,144,43,0.25)]";
const STEPS = ["Login", "Address", "Payment"];
type Method = "online" | "cod";
const BLANK: DeliveryAddress = { name: "", phone: "", line1: "", landmark: "", city: "Indore", state: "Madhya Pradesh", pincode: "" };

function PriceDetails({ q, count }: { q: Quote; count: number }) {
  return (
    <section className="rounded-[20px] border bg-white p-5" style={{ borderColor: RULE }} aria-label="Price details">
      <h2 className="text-[13px] font-bold uppercase tracking-wide" style={{ color: MUTED }}>Price Details ({count} {count === 1 ? "item" : "items"})</h2>
      <dl className="mt-3 space-y-2 text-[14px]">
        <div className="flex justify-between"><dt>Items Total</dt><dd>{INR(q.subtotal)}</dd></div>
        {q.discount > 0 && <div className="flex justify-between text-[#15803D]"><dt>Discount{q.discount_label ? ` (${q.discount_label})` : ""}</dt><dd>−{INR(q.discount)}</dd></div>}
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
  const { user, logout } = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const isCustomer = user?.role === "customer";
  const [f, setF] = useState<DeliveryAddress>(BLANK);
  const [method, setMethod] = useState<Method>("online");
  const [editing, setEditing] = useState(false);
  const [saved, setSaved] = useState(false); // true once the address is a saved/confirmed one (shown as a card, not a form)
  const [tried, setTried] = useState(false);
  const [paying, setPaying] = useState(false);

  const { data: settings } = useQuery({ queryKey: ["shop-settings-public"], queryFn: shopApi.settings, staleTime: 120_000 });
  const { data: last, isFetched: lastFetched } = useQuery({ queryKey: ["shop-last-address"], queryFn: shopApi.lastAddress, enabled: isCustomer });
  useEffect(() => {
    if (!isCustomer) return;
    if (last) {
      setF((cur) => (cur.line1 ? cur : last));
      setSaved(true);
    }
    else if (lastFetched) setF((cur) => ({ ...cur, name: cur.name || user?.full_name || "", phone: cur.phone || (user?.phone ?? "").replace(/\D/g, "").slice(-10) }));
  }, [last, lastFetched, isCustomer, user]);
  useEffect(() => { if (method === "cod" && settings && !settings.cod_enabled) setMethod("online"); }, [method, settings]);

  const pinOk = /^[1-9]\d{5}$/.test(f.pincode);
  const key = JSON.stringify(lines.map((l) => [l.kind, l.id, l.qty]));
  const { data: quote, isFetching } = useQuery({
    queryKey: ["shop-checkout-quote", key, f.state, pinOk ? f.pincode : "", method],
    enabled: lines.length > 0,
    placeholderData: (prev) => prev,
    retry: false,
    queryFn: () => shopApi.quote({ items: lines, payment_method: method, ...(pinOk ? { state: f.state, pincode: f.pincode } : {}) }),
  });
  const q = quote ?? cartQuote;

  const errors: Partial<Record<keyof DeliveryAddress, string>> = {
    name: f.name.trim().length < 2 ? "Enter your full name" : undefined,
    phone: !/^[6-9]\d{9}$/.test(f.phone) ? "Enter a valid 10-digit mobile number" : undefined,
    line1: f.line1.trim().length < 6 ? "Enter your full address" : undefined,
    city: f.city.trim().length < 2 ? "Enter your city" : undefined,
    pincode: !pinOk ? "Enter a 6-digit pincode" : quote?.delivery_error ?? undefined,
  };
  const addressValid = !Object.values(errors).some(Boolean);
  const hasAddress = !!f.line1 && addressValid;
  const showCard = saved && hasAddress && !editing;

  // The step lives in the address bar, so the phone's Back button walks back one step. Step 1 whenever nobody is signed in.
  const wanted = Number(params.get("step")) || 2;
  const step = !isCustomer ? 1 : wanted >= 3 && addressValid ? 3 : 2;
  const go = (n: number) => setParams(n === 2 ? {} : { step: String(n) });

  const set = (k: keyof DeliveryAddress) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
    setF((cur) => ({ ...cur, [k]: k === "phone" || k === "pincode" ? e.target.value.replace(/\D/g, "").slice(0, k === "phone" ? 10 : 6) : e.target.value }));

  const place = useMutation({
    mutationFn: async () => {
      const { order, checkout } = await shopApi.createOrder({ items: lines, address: { ...f, name: f.name.trim(), line1: f.line1.trim(), landmark: f.landmark.trim(), city: f.city.trim() }, payment_method: method });
      if (!checkout) return order;
      setPaying(true);
      try {
        return await payForShopOrder(order.id, checkout, { name: f.name, contact: f.phone });
      } catch (err) {
        if (err instanceof ShopPaymentCancelled) await shopApi.cancelOrder(order.id, "Payment window closed").catch(() => undefined);
        throw err;
      } finally {
        setPaying(false);
      }
    },
    onSuccess: (order) => {
      clear();
      navigate(`/app/shop/orders/${order.id}?placed=1`, { replace: true });
    },
    onError: (e) => toast.push({ tone: e instanceof ShopPaymentCancelled ? "warning" : "error", title: e instanceof ShopPaymentCancelled ? "Payment cancelled" : "Couldn't place the order", message: e instanceof ShopPaymentCancelled ? "Nothing was charged. Your cart is still here." : getErrorMessage(e) }),
  });

  const field = (k: keyof DeliveryAddress, label: string, node: React.ReactNode) => (
    <div>
      <label className="mb-1.5 block text-[13.5px] font-semibold" style={{ color: NAVY }} htmlFor={`co-${k}`}>{label}</label>
      {node}
      {tried && errors[k] && <p className="mt-1 text-[12.5px] text-[#B42318]" role="alert">{errors[k]}</p>}
    </div>
  );

  const shell = (body: React.ReactNode, bar?: React.ReactNode) => (
    <div className="min-h-screen" style={{ color: NAVY, backgroundColor: "#FBFAF6" }}>
      <Helmet><title>Checkout | Blussit</title><meta name="robots" content="noindex" /></Helmet>
      <header className="sticky top-0 z-30 border-b bg-white" style={{ borderColor: RULE }}>
        <div className="container-page flex h-14 items-center gap-3">
          <button type="button" aria-label="Back" onClick={() => (step > 1 && isCustomer ? (step === 3 ? go(2) : navigate("/products")) : navigate("/products"))} className="-ml-2 flex h-10 w-10 items-center justify-center rounded-full hover:bg-gray-100"><ArrowLeft className="h-5 w-5" /></button>
          <Link to="/" aria-label="Blussit home"><img src="/img/blussit-logo-480.webp" alt="BLUSSIT" className="h-6 w-auto" /></Link>
          <span className="ml-auto flex items-center gap-1.5 text-[12px] font-semibold" style={{ color: MUTED }}><ShieldCheck className="h-4 w-4 text-[#15803D]" aria-hidden="true" />100% Secure</span>
        </div>
        <ol className="container-page flex items-center justify-center gap-2 pb-3 text-[12px] font-bold uppercase tracking-wide" aria-label="Checkout steps">
          {STEPS.map((s, i) => {
            const n = i + 1;
            const done = n < step;
            return (
              <li key={s} className="flex items-center gap-2" aria-current={n === step ? "step" : undefined} style={{ color: n <= step ? NAVY : "#9AA3B2" }}>
                {i > 0 && <span className="h-px w-6 sm:w-12" style={{ backgroundColor: n <= step ? NAVY : RULE }} aria-hidden="true" />}
                <span className="flex h-6 w-6 items-center justify-center rounded-full text-[11px]" style={{ backgroundColor: done ? "#15803D" : n === step ? NAVY : "#EEF0F4", color: n <= step ? "#fff" : "#9AA3B2" }}>{done ? <Check className="h-3.5 w-3.5" strokeWidth={3} /> : n}</span>
                {s}
              </li>
            );
          })}
        </ol>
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

  const account = isCustomer && (
    <div className="mb-5 flex flex-wrap items-center gap-x-4 gap-y-2 rounded-[16px] border bg-white px-4 py-3" style={{ borderColor: RULE }}>
      <span className="flex h-9 w-9 items-center justify-center rounded-full text-[14px] font-bold text-white" style={{ backgroundColor: NAVY }}>{(user?.full_name || "U").charAt(0).toUpperCase()}</span>
      <span className="min-w-0 flex-1 text-[14px]"><b className="block truncate">Hi, {(user?.full_name || "there").split(" ")[0]}</b><span className="text-[12px]" style={{ color: MUTED }}>Logged in{user?.phone ? ` as +91 ${user.phone.replace(/\D/g, "").slice(-10)}` : ""}</span></span>
      <nav className="flex flex-wrap items-center gap-1.5 text-[12.5px] font-semibold" aria-label="Your account">
        <Link to="/app/shop/orders" className="inline-flex h-8 items-center gap-1 rounded-full border px-3" style={{ borderColor: RULE }}><Package className="h-3.5 w-3.5" />Orders</Link>
        <Link to="/app/shop/wishlist" className="inline-flex h-8 items-center gap-1 rounded-full border px-3" style={{ borderColor: RULE }}><Heart className="h-3.5 w-3.5" />Wishlist</Link>
        <Link to="/app/profile" className="inline-flex h-8 items-center gap-1 rounded-full border px-3" style={{ borderColor: RULE }}><User className="h-3.5 w-3.5" />Profile</Link>
        <button type="button" onClick={() => void logout()} className="inline-flex h-8 items-center gap-1 rounded-full px-2" style={{ color: MUTED }}><LogOut className="h-3.5 w-3.5" />Log Out</button>
      </nav>
    </div>
  );

  const addressCard = (
    <div className="rounded-[20px] border-2 bg-white p-4" style={{ borderColor: NAVY }}>
      <div className="flex items-start gap-3">
        <MapPin className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
        <div className="min-w-0 flex-1 text-[14.5px] leading-snug">
          <b>{f.name}</b> <span style={{ color: MUTED }}>· {f.phone}</span>
          <p className="mt-1">{f.line1}{f.landmark ? `, ${f.landmark}` : ""}<br />{f.city}, {f.state} {f.pincode}</p>
        </div>
        <button type="button" onClick={() => { setEditing(true); setTried(false); }} className="inline-flex h-8 items-center gap-1 rounded-full border px-3 text-[12.5px] font-semibold" style={{ borderColor: RULE }}><Pencil className="h-3.5 w-3.5" />Edit</button>
      </div>
    </div>
  );

  const addressForm = (
    <section aria-label="Delivery address" className="space-y-4 rounded-[20px] border bg-white p-5" style={{ borderColor: RULE }}>
      {field("name", "Full Name", <input id="co-name" value={f.name} onChange={set("name")} autoComplete="name" className={inputCls} style={{ borderColor: RULE }} />)}
      {field("phone", "Mobile Number", <input id="co-phone" value={f.phone} onChange={set("phone")} inputMode="numeric" autoComplete="tel-national" placeholder="10-digit number" className={inputCls} style={{ borderColor: RULE }} />)}
      {field("line1", "Address", <textarea id="co-line1" value={f.line1} onChange={set("line1")} rows={3} autoComplete="street-address" placeholder="House or flat number, street, area" className={`${inputCls.replace("h-12 ", "")} min-h-[88px] py-3`} style={{ borderColor: RULE }} />)}
      <div className="grid gap-4 sm:grid-cols-2">
        {field("pincode", "Pincode", <input id="co-pincode" value={f.pincode} onChange={set("pincode")} inputMode="numeric" autoComplete="postal-code" className={inputCls} style={{ borderColor: RULE }} />)}
        {field("city", "City", <input id="co-city" value={f.city} onChange={set("city")} autoComplete="address-level2" className={inputCls} style={{ borderColor: RULE }} />)}
        {field("state", "State", <select id="co-state" value={f.state} onChange={set("state")} className={inputCls} style={{ borderColor: RULE }}>{INDIAN_STATES.map((s) => <option key={s}>{s}</option>)}</select>)}
        {field("landmark", "Landmark (Optional)", <input id="co-landmark" value={f.landmark} onChange={set("landmark")} className={inputCls} style={{ borderColor: RULE }} />)}
      </div>
    </section>
  );

  const bar = (label: string, onClick: () => void, disabled: boolean) => (
    <div className="fixed inset-x-0 bottom-0 z-30 border-t bg-white px-4 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-3 shadow-[0_-8px_24px_rgba(14,26,51,0.08)] md:hidden" style={{ borderColor: RULE }}>
      <div className="mx-auto flex max-w-md items-center gap-3">
        <div className="min-w-0"><p className="text-[11px] font-semibold uppercase" style={{ color: MUTED }}>Total</p><p className="text-[20px] font-bold leading-tight">{q ? INR(q.total) : "..."}</p></div>
        <button type="button" onClick={onClick} disabled={disabled} className="btn-gold h-12 min-w-0 flex-1 rounded-xl text-[15px] font-bold disabled:opacity-60" style={{ color: NAVY }}>{label}</button>
      </div>
    </div>
  );

  const toPayment = () => {
    setTried(true);
    if (!addressValid || quote?.delivery_error) return;
    setEditing(false);
    setSaved(true);
    go(3);
  };
  const pay = () => {
    if (!q?.can_order || lines.length === 0) return;
    place.mutate();
  };
  const payLabel = place.isPending ? (paying ? "Waiting For Payment" : "Placing Order") : method === "cod" ? "Place Order" : `Pay ${q ? INR(q.total) : ""}`;
  const payDisabled = place.isPending || isFetching || !q || !q.can_order;

  const priceCol = q && <div className="space-y-4 lg:sticky lg:top-36 lg:self-start"><PriceDetails q={q} count={count} /></div>;

  return shell(
    <>
      {step === 1 && (
        <div className="mx-auto grid max-w-4xl gap-6 md:grid-cols-[1fr_340px]">
          <div><CheckoutLogin onDone={() => go(2)} /></div>
          <div className="hidden md:block">{priceCol}</div>
        </div>
      )}

      {step === 2 && (
        <div className="mx-auto grid max-w-4xl gap-6 md:grid-cols-[1fr_340px]">
          <div>
            {account}
            <h1 className="mb-3 text-[24px] font-semibold" style={{ fontFamily: SERIF }}>Delivery Address</h1>
            {showCard ? addressCard : addressForm}
            {pinOk && quote?.delivery_error && <p className="mt-3 rounded-xl bg-[#FEF3F2] px-4 py-3 text-[13.5px] text-[#B42318]" role="alert">{quote.delivery_error}.{quote.allowed_states.length === 1 ? ` We deliver only within ${quote.allowed_states[0]} for now.` : ""}</p>}
            <button type="button" onClick={toPayment} className="btn-gold mt-5 hidden h-12 w-full items-center justify-center rounded-xl text-[15px] font-bold md:flex" style={{ color: NAVY }}>{showCard ? "Deliver To This Address" : "Save And Continue"}</button>
          </div>
          <div className="hidden md:block">{priceCol}</div>
        </div>
      )}

      {step === 3 && q && (
        <div className="mx-auto grid max-w-4xl gap-6 md:grid-cols-[1fr_340px]">
          <div className="space-y-5">
            {account}
            <section aria-label="Delivering to" className="flex items-start gap-3 rounded-[16px] border bg-white p-4" style={{ borderColor: RULE }}>
              <MapPin className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
              <p className="min-w-0 flex-1 text-[14px] leading-snug"><b>Deliver to {f.name}</b><br /><span style={{ color: MUTED }}>{f.line1}, {f.city}, {f.state} {f.pincode}</span></p>
              <button type="button" onClick={() => { go(2); setEditing(false); }} className="text-[13px] font-semibold underline underline-offset-4">Change</button>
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
              {q.issues.length > 0 && <p className="mt-2 rounded-lg bg-[#FEF3F2] px-3 py-2 text-[13px] text-[#B42318]" role="alert">{q.issues[0].message}. Change the quantity to continue.</p>}
            </section>

            <section aria-label="Payment" className="space-y-3">
              <h2 className="text-[13px] font-bold uppercase tracking-wide" style={{ color: MUTED }}>Payment Method</h2>
              {([["online", "Pay Online", "UPI, cards and netbanking through Razorpay", CreditCard], ...(settings?.cod_enabled ? [["cod", "Cash On Delivery", settings.cod_fee ? `Pay when it arrives (+${INR(settings.cod_fee)})` : "Pay when it arrives", Banknote]] : [])] as [Method, string, string, typeof CreditCard][]).map(([m, title, sub, Icon]) => (
                <label key={m} className="flex cursor-pointer items-center gap-3 rounded-2xl border-2 bg-white p-4" style={{ borderColor: method === m ? NAVY : RULE, backgroundColor: method === m ? IVORY : "#fff" }}>
                  <input type="radio" name="pay" checked={method === m} onChange={() => setMethod(m)} className="h-4 w-4 accent-[#0E1A33]" />
                  <Icon className="h-5 w-5" aria-hidden="true" />
                  <span><b className="block text-[15px]">{title}</b><span className="text-[13px]" style={{ color: MUTED }}>{sub}</span></span>
                </label>
              ))}
            </section>
            {settings?.returns_note && <p className="text-[12.5px]" style={{ color: MUTED }}>{settings.returns_note}</p>}
          </div>
          <div className="space-y-4">
            {priceCol}
            <button type="button" onClick={pay} disabled={payDisabled} className="btn-gold hidden min-h-[52px] w-full items-center justify-center rounded-xl text-[16px] font-bold disabled:opacity-60 md:flex" style={{ color: NAVY }}>{payLabel}</button>
            <p className="flex items-center justify-center gap-1.5 text-center text-[12.5px]" style={{ color: MUTED }}><ShieldCheck className="h-4 w-4" aria-hidden="true" />Your bill is in My Orders after payment.</p>
          </div>
        </div>
      )}
    </>,
    step === 2 ? bar(showCard ? "Deliver Here" : "Save And Continue", toPayment, false) : step === 3 ? bar(payLabel, pay, payDisabled) : undefined,
  );
}
