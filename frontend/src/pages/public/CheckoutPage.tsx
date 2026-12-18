import { lazy, Suspense, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Helmet } from "react-helmet-async";
import { ArrowLeft, BadgePercent, Banknote, CreditCard, ShieldCheck, Truck } from "lucide-react";
import { deliveryWindow } from "../../lib/shopOrder";
import { CheckoutLogin } from "../../components/shop/checkout/CheckoutLogin";
import { ProductPanel, ProductStrip } from "../../components/shop/checkout/AddMoreProducts";
import { CouponStrip } from "../../components/shop/checkout/CouponStrip";
import { CelebratePill } from "../../components/shop/checkout/CelebratePill";
import { FreeDeliveryBar } from "../../components/shop/checkout/FreeDeliveryBar";
import { DeliverTo } from "../../components/shop/checkout/DeliverTo";
import { PriceDetails, PriceDetailsSkeleton } from "../../components/shop/checkout/PriceDetails";
import { useDeliveryAddress } from "../../components/shop/checkout/useDeliveryAddress";
import { OffersSheet } from "../../components/shop/OffersSheet";
import { ShopProductArt } from "../../components/shop/ShopProductArt";
import { Stepper } from "../../components/shop/ProductCard";
import { useInApp } from "../../components/shop/ShopFrame";
import { MandatoryGates } from "../../components/shared/MandatoryGates";
import { BrandLogo } from "../../components/customer/BrandLogo";
import { INR } from "../../components/public/landing/shared";
import { IVORY, MUTED, NAVY, RULE, SERIF } from "../../components/shop/tokens";
import { useCart } from "../../context/CartContext";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { stockIssueText } from "../../lib/shop";
import { addressFields, isPincode } from "../../lib/shopAddress";
import { getErrorMessage } from "../../lib/api-client";
import { payForShopOrder, ShopPaymentCancelled } from "../../lib/shopPayment";
import { shopApi } from "../../api/shop";

const CustomerShell = lazy(() => import("../../components/customer/CustomerShell").then((m) => ({ default: m.CustomerShell })));
type Method = "online" | "cod";
const COUPON_KEY = "blussit:shop-coupon";
const METHOD_KEY = "blussit:shop-pay";
const read = (key: string) => { try { return localStorage.getItem(key) ?? ""; } catch { return ""; } };
const write = (key: string, value: string) => { try { if (value) localStorage.setItem(key, value); else localStorage.removeItem(key); } catch { /* storage blocked */ } };

/** A cart line's picture or name: opens the product (combos have no page). Coming back keeps everything as it was. */
function ProductLink({ slug, hidden, className, style, children }: { slug?: string; hidden?: boolean; className?: string; style?: React.CSSProperties; children: React.ReactNode }) {
  if (!slug) return <span className={className} style={style}>{children}</span>;
  return <Link to={`/products/${slug}`} className={className} style={style} {...(hidden ? { tabIndex: -1, "aria-hidden": true } : {})}>{children}</Link>;
}

/**
 * /checkout - one screen: where it goes, what is in it, coupons, how to pay and the bill, with more products to add
 * right there (a side panel on a wide screen, a row to swipe on a phone). Everything chosen is remembered.
 */
export default function CheckoutPage() {
  const { lines, quote: cartQuote, qtyOf, setQty, remove, clear, count } = useCart();
  const { user } = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const inApp = useInApp(); // signed in on a phone or tablet: keep the app's bottom bar
  const isCustomer = user?.role === "customer";
  const d = useDeliveryAddress(user);
  const [method, setMethodState] = useState<Method>(() => (read(METHOD_KEY) === "cod" ? "cod" : "online"));
  const [couponCode, setCouponCode] = useState(() => read(COUPON_KEY));
  const [offersOpen, setOffersOpen] = useState(false);
  const [paying, setPaying] = useState(false);
  const [cheer, setCheer] = useState(""); // the code the customer just tapped, until its saving has been shown
  const setMethod = (m: Method) => { setMethodState(m); write(METHOD_KEY, m); };
  const applyCoupon = (code: string) => {
    const c = code.trim().toUpperCase();
    setCouponCode(c);
    setCheer(c);
    write(COUPON_KEY, c);
  };

  const { data: settings } = useQuery({ queryKey: ["shop-settings-public"], queryFn: shopApi.settings, staleTime: 120_000 });
  const pinOk = isPincode(d.active?.pincode ?? "");
  const key = JSON.stringify(lines.map((l) => [l.kind, l.id, l.qty]));
  const { data: quote, isFetching, isPlaceholderData, isError: quoteError, refetch: refetchQuote } = useQuery({
    queryKey: ["shop-checkout-quote", key, d.active?.state ?? "", pinOk ? d.active!.pincode : "", method, couponCode, user?.id ?? ""],
    enabled: lines.length > 0,
    placeholderData: (prev) => prev,
    retry: false,
    queryFn: () => shopApi.quote({ items: lines, payment_method: method, with_coupons: true, ...(couponCode ? { coupon_code: couponCode } : {}), ...(pinOk ? { state: d.active!.state, pincode: d.active!.pincode } : {}) }),
  });
  const q = quote ?? cartQuote;
  // Cash may be switched off, or the courier may not collect it at this pincode.
  useEffect(() => {
    if (method === "cod" && ((settings && !settings.cod_enabled) || quote?.cod_available === false)) setMethodState("online");
  }, [method, settings, quote]);
  // Celebrate only a coupon the customer applied now, once the server has agreed (not one remembered from earlier).
  const won = cheer && !isFetching && quote?.coupon?.code === cheer ? quote.coupon : null;
  useEffect(() => {
    if (cheer && !isFetching && !isPlaceholderData && quote?.coupon_error) setCheer("");
  }, [cheer, isFetching, isPlaceholderData, quote]);
  const codOffered = !!settings?.cod_enabled && q?.cod_available !== false;

  const place = useMutation({
    mutationFn: async () => {
      const to = d.selected!;
      const { order, checkout } = await shopApi.createOrder({ items: lines, address: addressFields(to), payment_method: method, ...(quote?.coupon ? { coupon_code: quote.coupon.code } : {}) });
      if (!checkout) return order;
      setPaying(true);
      try {
        return await payForShopOrder(order.id, checkout, { name: to.name, contact: to.phone });
      } catch (err) {
        if (err instanceof ShopPaymentCancelled) await shopApi.cancelOrder(order.id, "Payment window closed").catch(() => undefined);
        throw err;
      } finally {
        setPaying(false);
      }
    },
    onSuccess: (order) => {
      d.forget();
      clear();
      applyCoupon("");
      navigate(`/app/shop/orders/${order.id}?placed=1`, { replace: true });
    },
    onError: (e) => toast.push({ tone: e instanceof ShopPaymentCancelled ? "warning" : "error", title: e instanceof ShopPaymentCancelled ? "Payment cancelled" : "Couldn't place the order", message: e instanceof ShopPaymentCancelled ? "Nothing was charged. Your cart is still here." : getErrorMessage(e) }),
  });

  const act = () => {
    if (d.formOpen) return void d.save();
    if (q?.can_order && d.selected && lines.length) place.mutate();
  };
  const label = place.isPending ? (paying ? "Waiting For Payment" : "Placing Order") : d.formOpen ? "Save Address" : method === "cod" ? "Place Order" : "Continue To Payment";
  const disabled = d.formOpen ? d.book.save.isPending : place.isPending || isFetching || !q || !q.can_order || !d.selected;
  const blocked = !d.formOpen && q ? q.delivery_error ?? (q.issues[0] ? stockIssueText(q.issues[0].message) : null) : null;
  const items = q?.lines.filter((l) => qtyOf(l.id, l.kind) > 0) ?? [];

  const head = <Helmet><title>Checkout | Blussit</title><meta name="robots" content="noindex" /></Helmet>;
  const title = (
    <div className="mb-4 flex items-center gap-2">
      <button type="button" aria-label="Back to products" onClick={() => navigate("/products")} className="-ml-2 flex h-10 w-10 items-center justify-center rounded-full hover:bg-gray-100"><ArrowLeft className="h-5 w-5" /></button>
      <h1 className="text-[24px] font-semibold" style={{ fontFamily: SERIF }}>Checkout</h1>
      <span className="ml-auto flex items-center gap-1.5 text-[12px] font-semibold" style={{ color: MUTED }}><ShieldCheck className="h-4 w-4 text-[#15803D]" aria-hidden="true" />Secure</span>
    </div>
  );

  // A phone customer stays inside the app; everyone else gets a quiet page with only what checkout needs.
  const shell = (body: React.ReactNode) =>
    inApp ? (
      <Suspense fallback={<div className="min-h-screen bg-white" />}>
        <CustomerShell>
          {head}
          <div className="pb-24 md:pb-4" style={{ color: NAVY }}>{title}{body}</div>
        </CustomerShell>
      </Suspense>
    ) : (
      <div className="min-h-screen" style={{ color: NAVY, backgroundColor: "#F5F6FA" }}>
        {head}
        <header className="sticky top-0 z-30 border-b bg-white" style={{ borderColor: RULE }}>
          <div className="mx-auto flex h-16 max-w-[1320px] items-center gap-5 px-4 sm:px-6">
            <BrandLogo />
            <Link to="/products" className="ml-auto text-[13.5px] font-semibold underline-offset-4 hover:underline">Continue Shopping</Link>
            {isCustomer && <Link to="/app/shop/orders" className="hidden text-[13.5px] font-semibold underline-offset-4 hover:underline sm:block">My Orders</Link>}
            {isCustomer && <Link to="/app" className="hidden rounded-full border px-3.5 py-1.5 text-[13.5px] font-semibold sm:block" style={{ borderColor: RULE }}>Dashboard</Link>}
          </div>
        </header>
        <main className={`mx-auto max-w-[1320px] px-4 pt-5 sm:px-6 md:pb-16 ${isCustomer ? "pb-36" : "pb-12"}`}>
          {isCustomer && <MandatoryGates />}
          {title}
          {body}
        </main>
      </div>
    );

  if (lines.length === 0) {
    return shell(
      <div className="mx-auto max-w-xl space-y-5">
        <div className="rounded-[24px] border bg-white px-6 py-10 text-center" style={{ borderColor: RULE }}>
          <p className="text-[24px] font-semibold" style={{ fontFamily: SERIF }}>Your Bag Is Empty</p>
          <p className="mt-1 text-[14px]" style={{ color: MUTED }}>Add a product below to carry on.</p>
          <Link to="/products" className="shop-gold mt-5 inline-flex h-12 items-center rounded-full px-7 text-[15px] font-bold" style={{ color: NAVY }}>Browse Products</Link>
        </div>
        <ProductStrip />
      </div>,
    );
  }

  const itemList = (
    <section aria-label="Items" className="rounded-[20px] border bg-white p-4" style={{ borderColor: RULE }}>
      <h2 className="text-[15px] font-bold">Your Items</h2>
      <ul className="mt-1 divide-y" style={{ borderColor: RULE }}>
        {items.map((l) => (
          <li key={`${l.kind}-${l.id}`} className="flex items-center gap-3 py-3.5" style={{ borderColor: RULE }}>
            <ProductLink slug={l.slug} hidden className="flex h-[64px] w-[56px] shrink-0 items-end justify-center rounded-lg pb-1" style={{ backgroundColor: IVORY }}><ShopProductArt p={{ id: l.id, name: l.name, size_label: l.size_label, images: l.image ? [l.image] : [], category: null }} className="h-[52px] w-auto" /></ProductLink>
            <div className="min-w-0 flex-1">
              <ProductLink slug={l.slug} className="block rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#23408E]">
                <span className={`line-clamp-2 text-[15px] font-semibold leading-tight underline-offset-4 ${l.slug ? "hover:underline" : ""}`}>{l.name}</span>
                <span className="block text-[12px]" style={{ color: MUTED }}>{[l.kind === "combo" ? "Combo" : "", l.size_label].filter(Boolean).join(", ")}</span>
              </ProductLink>
              <div className="mt-1.5 flex items-center gap-3">
                <Stepper qty={qtyOf(l.id, l.kind)} onChange={(n) => setQty(l.id, n, l.kind)} size="sm" />
                <button type="button" onClick={() => remove(l.id, l.kind)} className="min-h-[32px] text-[12.5px] font-semibold underline underline-offset-4" style={{ color: MUTED }}>Remove</button>
              </div>
            </div>
            <p className="shrink-0 text-right tabular-nums">
              <b className="block text-[15px]">{INR(l.line_total)}</b>
              {l.list_price > l.unit_price && (
                <>
                  <span className="block text-[12.5px] text-[#94A3B8] line-through">{INR(l.list_price * l.qty)}</span>
                  <span className="block text-[11.5px] font-bold text-[#15803D]">{Math.round(((l.list_price - l.unit_price) / l.list_price) * 100)}% Off</span>
                </>
              )}
            </p>
          </li>
        ))}
      </ul>
      {q && q.issues.length > 0 && <p className="mt-1 rounded-lg bg-[#FEF3F2] px-3 py-2 text-[13px] text-[#B42318]" role="alert">{stockIssueText(q.issues[0].message)}</p>}
    </section>
  );

  const payment = (
    <section aria-label="Payment" className="rounded-[20px] border bg-white p-3.5" style={{ borderColor: RULE }}>
      <h2 className="text-[14px] font-bold">Payment Method</h2>
      <div className="mt-2 grid gap-2 sm:grid-cols-2" role="radiogroup" aria-label="Payment method">
        {([["online", "Pay Online", "UPI, cards and netbanking", CreditCard], ...(codOffered ? [["cod", "Cash On Delivery", settings!.cod_fee ? `Pay when it arrives (+${INR(settings!.cod_fee)})` : "Pay when it arrives", Banknote]] : [])] as [Method, string, string, typeof CreditCard][]).map(([m, name, sub, Icon]) => (
          <label key={m} className="flex min-h-[48px] cursor-pointer items-center gap-2.5 rounded-xl border px-3 py-2" style={{ borderColor: method === m ? NAVY : RULE, backgroundColor: method === m ? IVORY : "#fff" }}>
            <input type="radio" name="pay" checked={method === m} onChange={() => setMethod(m)} className="h-3.5 w-3.5 shrink-0 accent-[#0F1A3A]" />
            <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span className="min-w-0 leading-tight"><b className="block text-[13px]">{name}</b><span className="text-[11.5px]" style={{ color: MUTED }}>{sub}</span></span>
          </label>
        ))}
      </div>
      {settings?.cod_enabled && q?.cod_available === false && <p className="mt-2 text-[12px]" style={{ color: MUTED }}>{q.cod_unavailable_reason ?? "Cash on delivery isn't available for this order."}</p>}
      {!q?.delivery_error && (
        <p className="mt-2.5 flex items-center gap-2 text-[12.5px]" data-testid="expected-delivery">
          <Truck className="h-4 w-4 shrink-0 text-[#15803D]" aria-hidden="true" />
          <span>Expected Delivery: <b>{deliveryWindow()}</b> <span style={{ color: MUTED }}>(4–5 Days)</span></span>
        </p>
      )}
    </section>
  );

  return (
    <>
      {shell(
        <div className="grid items-start gap-5 md:grid-cols-[minmax(0,1fr)_320px] xl:grid-cols-[290px_minmax(0,1fr)_340px]">
          <aside className="hidden xl:sticky xl:top-20 xl:block"><ProductPanel /></aside>

          <div className="min-w-0 space-y-4">
            {!q && quoteError && (
              <div className="rounded-2xl bg-[#FEF3F2] px-4 py-4 text-[14px] text-[#B42318]" role="alert">
                <b>Couldn't load your order total.</b> Check your connection. Your items are saved.
                <button type="button" onClick={() => void refetchQuote()} className="ml-3 font-semibold underline underline-offset-4">Try Again</button>
              </div>
            )}
            {isCustomer ? <DeliverTo d={d} error={pinOk ? quote?.delivery_error : null} /> : <CheckoutLogin onDone={() => undefined} />}
            {q && <FreeDeliveryBar q={q} fresh={!isFetching} />}
            {q ? itemList : !quoteError && <div className="shop-panel space-y-3 p-4" aria-hidden="true"><div className="shop-skeleton h-4 w-24" /><div className="shop-skeleton h-16 w-full" /></div>}
            <div className="xl:hidden"><ProductStrip /></div>
            {q && <CouponStrip q={{ ...q, coupons: q.coupons ?? [] }} code={couponCode} busy={isFetching} onApply={applyCoupon} onViewAll={() => setOffersOpen(true)} />}
            {isCustomer && payment}
          </div>

          <div className="space-y-4 md:sticky md:top-20">
            {q ? <PriceDetails q={q} count={count} working={isFetching} /> : !quoteError && <PriceDetailsSkeleton />}
            {isCustomer && <button type="button" onClick={act} disabled={disabled} className="shop-gold hidden min-h-[52px] w-full items-center justify-center rounded-xl text-[16px] font-bold disabled:opacity-60 md:flex" style={{ color: NAVY }}>{label}</button>}
            <p className="mt-2 text-center text-[12.5px] text-[#5F6878]">By Placing This Order You Agree To The <Link to="/terms#shop-products" className="font-semibold underline underline-offset-2">Shop Product Terms</Link></p>
            {isCustomer && blocked && <p className="hidden text-[13px] text-[#B42318] md:block">{blocked}</p>}
            {settings?.returns_note && <p className="text-[12.5px]" style={{ color: MUTED }}>{settings.returns_note}</p>}
            <p className="text-center text-[13px] font-semibold" style={{ color: MUTED }}>We Deliver Love With Care ❤️</p>
          </div>
        </div>,
      )}

      {isCustomer && (
        <div className={`fixed inset-x-0 border-t bg-white px-4 pt-2.5 shadow-[0_-8px_24px_rgba(14,26,51,0.08)] md:hidden ${inApp ? "bottom-[calc(4.65rem+env(safe-area-inset-bottom))] z-[39] pb-2.5" : "bottom-0 z-30 pb-[max(0.75rem,env(safe-area-inset-bottom))]"}`} style={{ borderColor: RULE, color: NAVY }}>
          {blocked && <p className="mb-1.5 text-[12.5px] text-[#B42318]" role="alert">{blocked}</p>}
          <div className="mx-auto flex max-w-md items-center gap-3">
            <div className="min-w-0"><p className="text-[12px] font-semibold" style={{ color: MUTED }}>Total</p><p className="text-[20px] font-bold leading-tight">{q ? INR(q.total) : "..."}</p></div>
            <button type="button" onClick={act} disabled={disabled} className="shop-gold h-12 min-w-0 flex-1 rounded-xl text-[15px] font-bold disabled:opacity-60" style={{ color: NAVY }}>{label}</button>
          </div>
        </div>
      )}
      {won && <CelebratePill key={won.code} icon={BadgePercent} onDone={() => setCheer("")}>{INR(won.discount)} Saved With {won.code}</CelebratePill>}
      {offersOpen && <OffersSheet onClose={() => setOffersOpen(false)} onApply={applyCoupon} appliedCode={q?.coupon?.code} cart={q?.coupons ?? []} />}
    </>
  );
}
