import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Helmet } from "react-helmet-async";
import { ArrowLeft, Banknote, CreditCard, LogIn, ShieldCheck } from "lucide-react";
import { PublicNavbar } from "../../components/layout/PublicNavbar";
import { PublicFooter } from "../../components/layout/PublicFooter";
import { ShopProductArt } from "../../components/shop/ShopProductArt";
import { Stepper } from "../../components/shop/ProductCard";
import { INR } from "../../components/public/landing/shared";
import { GOLD, IVORY, MUTED, NAVY, RULE, SERIF } from "../../components/shop/tokens";
import { useCart } from "../../context/CartContext";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { INDIAN_STATES } from "../../lib/indianStates";
import { payForShopOrder, ShopPaymentCancelled } from "../../lib/shopPayment";
import { shopApi, type DeliveryAddress } from "../../api/shop";

const inputCls = "h-12 w-full rounded-xl border bg-white px-4 text-[15px] outline-none transition-shadow placeholder:text-[#94A3B8] focus:shadow-[0_0_0_3px_rgba(184,144,43,0.25)]";
type Method = "online" | "cod";

/** /checkout - sign in, delivery address, payment (Razorpay online, or cash on delivery when switched on), then the order. */
export default function CheckoutPage() {
  const { lines, quote: cartQuote, setQty, remove, clear } = useCart();
  const { user } = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const location = useLocation();
  const isCustomer = user?.role === "customer";
  const [f, setF] = useState<DeliveryAddress>({ name: "", phone: "", line1: "", landmark: "", city: "Indore", state: "Madhya Pradesh", pincode: "" });
  const [method, setMethod] = useState<Method>("online");
  const [tried, setTried] = useState(false);
  const [paying, setPaying] = useState(false);

  const { data: settings } = useQuery({ queryKey: ["shop-settings-public"], queryFn: shopApi.settings, staleTime: 120_000 });
  const { data: last } = useQuery({ queryKey: ["shop-last-address"], queryFn: shopApi.lastAddress, enabled: isCustomer });
  useEffect(() => {
    if (last) setF((cur) => (cur.line1 ? cur : last));
    else if (user) setF((cur) => ({ ...cur, name: cur.name || user.full_name || "", phone: cur.phone || (user.phone ?? "").replace(/\D/g, "").slice(-10) }));
  }, [last, user]);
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

  const set = (k: keyof DeliveryAddress) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
    setF((cur) => ({ ...cur, [k]: k === "phone" || k === "pincode" ? e.target.value.replace(/\D/g, "").slice(0, k === "phone" ? 10 : 6) : e.target.value }));
  const errors: Partial<Record<keyof DeliveryAddress, string>> = {
    name: f.name.trim().length < 2 ? "Enter your full name" : undefined,
    phone: !/^[6-9]\d{9}$/.test(f.phone) ? "Enter a valid 10-digit mobile number" : undefined,
    line1: f.line1.trim().length < 6 ? "Enter your full address" : undefined,
    city: f.city.trim().length < 2 ? "Enter your city" : undefined,
    pincode: !pinOk ? "Enter a 6-digit pincode" : quote?.delivery_error ?? undefined,
  };
  const valid = !Object.values(errors).some(Boolean);

  const place = useMutation({
    mutationFn: async () => {
      const { order, checkout } = await shopApi.createOrder({ items: lines, address: { ...f, name: f.name.trim(), line1: f.line1.trim(), landmark: f.landmark.trim(), city: f.city.trim() }, payment_method: method });
      if (!checkout) return order;
      setPaying(true);
      try {
        return await payForShopOrder(order.id, checkout, { name: f.name, contact: f.phone });
      } catch (err) {
        if (err instanceof ShopPaymentCancelled) await shopApi.cancelOrder(order.id, "Payment window closed").catch(() => undefined); // frees the held stock; the cart stays for a retry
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

  const submit = () => {
    setTried(true);
    if (!valid || !quote?.can_order || lines.length === 0) return;
    place.mutate();
  };
  const field = (k: keyof DeliveryAddress, label: string, node: React.ReactNode) => (
    <div>
      <label className="mb-1.5 block text-[13.5px] font-semibold" style={{ color: NAVY }} htmlFor={`co-${k}`}>{label}</label>
      {node}
      {tried && errors[k] && <p className="mt-1 text-[12.5px] text-[#B42318]" role="alert">{errors[k]}</p>}
    </div>
  );
  const shell = (body: React.ReactNode) => (
    <div className="min-h-screen bg-white" style={{ color: NAVY }}>
      <Helmet><title>Checkout | Blussit</title><meta name="robots" content="noindex" /></Helmet>
      <PublicNavbar />
      <main className="container-page pb-16 pt-6 md:pt-8">
        <Link to="/products" className="inline-flex items-center gap-1.5 text-[14px] font-semibold"><ArrowLeft className="h-4 w-4" aria-hidden="true" /> Keep Shopping</Link>
        <h1 className="mt-4 text-[32px] font-semibold leading-none md:text-[44px]" style={{ fontFamily: SERIF }}>Checkout</h1>
        <span className="mt-3 block h-px w-14" style={{ backgroundColor: GOLD }} aria-hidden="true" />
        {body}
      </main>
      <PublicFooter />
    </div>
  );

  if (lines.length === 0) {
    return shell(
      <div className="mt-8 rounded-[24px] border px-6 py-14 text-center" style={{ borderColor: RULE, backgroundColor: IVORY }}>
        <p className="text-[26px] font-semibold" style={{ fontFamily: SERIF }}>Your Cart Is Empty</p>
        <Link to="/products" className="btn-gold mt-5 inline-flex h-12 items-center rounded-full px-7 text-[15px] font-bold" style={{ color: NAVY }}>Browse Products</Link>
      </div>,
    );
  }
  if (!isCustomer) {
    return shell(
      <div className="mt-8 max-w-xl rounded-[24px] border p-6 md:p-8" style={{ borderColor: RULE, backgroundColor: IVORY }}>
        <LogIn className="h-7 w-7" aria-hidden="true" />
        <h2 className="mt-3 text-[26px] font-semibold" style={{ fontFamily: SERIF }}>Sign In To Place Your Order</h2>
        <p className="mt-1 text-[14.5px]" style={{ color: MUTED }}>{user ? "Please use a customer account to order." : "Your cart is saved. Sign in with your mobile number and we'll bring you back here."} Your orders and bills will be in your account.</p>
        {!user && <button type="button" onClick={() => navigate("/login", { state: { from: { pathname: location.pathname }, notice: "Sign in to place your order." } })} className="btn-gold mt-5 inline-flex h-12 items-center gap-2 rounded-xl px-7 text-[15px] font-bold" style={{ color: NAVY }}>Sign In Or Create Account</button>}
      </div>,
    );
  }

  const q = quote ?? cartQuote;
  const lineSource = q?.lines ?? [];
  return shell(
    <div className="mt-8 grid gap-8 lg:grid-cols-[1fr_400px] lg:gap-12">
      <div className="space-y-8">
        <section aria-label="Delivery address" className="space-y-4">
          <h2 className="text-[22px] font-semibold" style={{ fontFamily: SERIF }}>Delivery Address</h2>
          {field("name", "Full Name", <input id="co-name" value={f.name} onChange={set("name")} autoComplete="name" className={inputCls} style={{ borderColor: RULE }} />)}
          {field("phone", "Mobile Number", <input id="co-phone" value={f.phone} onChange={set("phone")} inputMode="numeric" autoComplete="tel-national" placeholder="10-digit number" className={inputCls} style={{ borderColor: RULE }} />)}
          {field("line1", "Address", <textarea id="co-line1" value={f.line1} onChange={set("line1")} rows={3} autoComplete="street-address" placeholder="House or flat number, street, area" className={`${inputCls.replace("h-12 ", "")} min-h-[88px] py-3`} style={{ borderColor: RULE }} />)}
          <div className="grid gap-4 sm:grid-cols-2">
            {field("landmark", "Landmark (Optional)", <input id="co-landmark" value={f.landmark} onChange={set("landmark")} className={inputCls} style={{ borderColor: RULE }} />)}
            {field("city", "City", <input id="co-city" value={f.city} onChange={set("city")} autoComplete="address-level2" className={inputCls} style={{ borderColor: RULE }} />)}
            {field("state", "State", <select id="co-state" value={f.state} onChange={set("state")} className={inputCls} style={{ borderColor: RULE }}>{INDIAN_STATES.map((s) => <option key={s}>{s}</option>)}</select>)}
            {field("pincode", "Pincode", <input id="co-pincode" value={f.pincode} onChange={set("pincode")} inputMode="numeric" autoComplete="postal-code" className={inputCls} style={{ borderColor: RULE }} />)}
          </div>
          {pinOk && quote?.delivery_error && <p className="rounded-xl bg-[#FEF3F2] px-4 py-3 text-[13.5px] text-[#B42318]" role="alert">{quote.delivery_error}. {quote.allowed_states.length === 1 ? `We deliver only within ${quote.allowed_states[0]} for now.` : ""}</p>}
        </section>

        <section aria-label="Payment" className="space-y-3">
          <h2 className="text-[22px] font-semibold" style={{ fontFamily: SERIF }}>Payment</h2>
          {([["online", "Pay Online", "UPI, cards and netbanking", CreditCard], ...(settings?.cod_enabled ? [["cod", "Cash On Delivery", settings.cod_fee ? `Pay when it arrives (+${INR(settings.cod_fee)})` : "Pay when it arrives", Banknote]] : [])] as [Method, string, string, typeof CreditCard][]).map(([m, title, sub, Icon]) => (
            <label key={m} className={`flex cursor-pointer items-center gap-3 rounded-2xl border-2 p-4 ${method === m ? "bg-[#FAF6EC]" : "bg-white"}`} style={{ borderColor: method === m ? NAVY : RULE }}>
              <input type="radio" name="pay" checked={method === m} onChange={() => setMethod(m)} className="h-4 w-4 accent-[#0E1A33]" />
              <Icon className="h-5 w-5" aria-hidden="true" />
              <span><b className="block text-[15px]">{title}</b><span className="text-[13px]" style={{ color: MUTED }}>{sub}</span></span>
            </label>
          ))}
        </section>
      </div>

      <aside aria-label="Order summary" className="h-fit rounded-[24px] border p-5 md:p-6 lg:sticky lg:top-24" style={{ borderColor: RULE, backgroundColor: IVORY }}>
        <h2 className="text-[22px] font-semibold" style={{ fontFamily: SERIF }}>Order Summary</h2>
        <ul className="mt-3 divide-y" style={{ borderColor: RULE }}>
          {lineSource.map((l) => (
            <li key={`${l.kind}-${l.id}`} className="flex items-center gap-3 py-3.5" style={{ borderColor: RULE }}>
              <span className="flex h-[64px] w-[56px] shrink-0 items-end justify-center rounded-lg bg-white pb-1"><ShopProductArt p={{ id: l.id, name: l.name, size_label: l.size_label, images: l.image ? [l.image] : [], category: null }} className="h-[52px] w-auto" /></span>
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
        {q && (
          <dl className="mt-3 space-y-1.5 border-t pt-4 text-[14px]" style={{ borderColor: RULE }}>
            <div className="flex justify-between"><dt style={{ color: MUTED }}>Subtotal</dt><dd className="font-semibold">{INR(q.subtotal)}</dd></div>
            {q.discount > 0 && <div className="flex justify-between text-[#15803D]"><dt>Discount{q.discount_label ? ` (${q.discount_label})` : ""}</dt><dd className="font-semibold">−{INR(q.discount)}</dd></div>}
            <div className="flex justify-between"><dt style={{ color: MUTED }}>Delivery</dt><dd className="font-semibold">{q.shipping_fee ? INR(q.shipping_fee) : "Free"}</dd></div>
            {q.cod_fee > 0 && <div className="flex justify-between"><dt style={{ color: MUTED }}>Cash On Delivery Fee</dt><dd className="font-semibold">{INR(q.cod_fee)}</dd></div>}
            <div className="flex items-baseline justify-between pt-2 text-[18px]"><dt className="font-semibold">Total</dt><dd className="text-[22px] font-bold">{INR(q.total)}</dd></div>
          </dl>
        )}
        {q && q.issues.length > 0 && <p className="mt-3 rounded-lg bg-[#FEF3F2] px-3 py-2 text-[13px] text-[#B42318]" role="alert">{q.issues[0].message}. Change the quantity to continue.</p>}
        <button type="button" onClick={submit} disabled={place.isPending || paying || isFetching || !q} className="btn-gold mt-5 flex min-h-[52px] w-full items-center justify-center gap-2 rounded-xl text-[16px] font-bold disabled:opacity-60" style={{ color: NAVY }}>
          {place.isPending ? (paying ? "Waiting For Payment" : "Placing Order") : method === "cod" ? "Place Order" : `Pay ${q ? INR(q.total) : ""}`}
        </button>
        <p className="mt-3 flex items-center justify-center gap-1.5 text-center text-[12.5px]" style={{ color: MUTED }}><ShieldCheck className="h-4 w-4" aria-hidden="true" />Secure payment. Your bill is in My Orders after payment.</p>
        {settings?.returns_note && <p className="mt-2 text-center text-[12.5px]" style={{ color: MUTED }}>{settings.returns_note}</p>}
      </aside>
    </div>,
  );
}
