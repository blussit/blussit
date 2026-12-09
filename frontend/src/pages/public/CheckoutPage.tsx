import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Helmet } from "react-helmet-async";
import { ArrowLeft, MessageCircle } from "lucide-react";
import { PublicNavbar } from "../../components/layout/PublicNavbar";
import { PublicFooter } from "../../components/layout/PublicFooter";
import { ProductArt } from "../../components/public/ProductArt";
import { openBlussitWhatsApp } from "../../components/public/WhatsAppFloatingButton";
import { INR } from "../../components/public/landing/shared";
import { Stepper } from "../../components/shop/ProductCard";
import { GOLD, IVORY, MUTED, NAVY, RULE, SERIF, ensureSerifFont } from "../../components/shop/tokens";
import { useCart } from "../../context/CartContext";
import { useAuth } from "../../context/AuthContext";

interface Form {
  name: string;
  phone: string;
  address: string;
  landmark: string;
  pincode: string;
}

const inputCls = "h-12 w-full rounded-xl border bg-white px-4 text-[15px] outline-none transition-shadow placeholder:text-[#94A3B8] focus:shadow-[0_0_0_3px_rgba(184,144,43,0.25)]";

/** /checkout - delivery details and the order summary.
 *  Until the shop backend (orders + online payment) ships, "Place Order" sends the full order to Blussit on WhatsApp. */
export default function CheckoutPage() {
  const { lines, subtotal, setQty, remove } = useCart();
  const { user } = useAuth();
  const [f, setF] = useState<Form>({ name: "", phone: "", address: "", landmark: "", pincode: "" });
  const [tried, setTried] = useState(false);
  useEffect(ensureSerifFont, []);
  useEffect(() => {
    if (user) setF((cur) => ({ ...cur, name: cur.name || user.full_name || "", phone: cur.phone || (user.phone ?? "").replace(/\D/g, "").slice(-10) }));
  }, [user]);

  const set = (k: keyof Form) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF((cur) => ({ ...cur, [k]: k === "phone" || k === "pincode" ? e.target.value.replace(/\D/g, "").slice(0, k === "phone" ? 10 : 6) : e.target.value }));
  const errors: Partial<Record<keyof Form, string>> = {
    name: f.name.trim().length < 2 ? "Enter your full name" : undefined,
    phone: !/^[6-9]\d{9}$/.test(f.phone) ? "Enter a valid 10-digit mobile number" : undefined,
    address: f.address.trim().length < 8 ? "Enter your full address" : undefined,
    pincode: !/^\d{6}$/.test(f.pincode) ? "Enter a 6-digit pincode" : undefined,
  };
  const valid = !Object.values(errors).some(Boolean);

  const place = () => {
    setTried(true);
    if (!valid || lines.length === 0) return;
    const items = lines.map(({ product: p, qty }) => `- ${p.name} (${p.size}) x ${qty} = ${INR(p.price * qty)}`).join("\n");
    openBlussitWhatsApp(`Hi Blussit, I would like to order:\n${items}\nSubtotal: ${INR(subtotal)}\n\nName: ${f.name.trim()}\nPhone: ${f.phone}\nAddress: ${f.address.trim()}${f.landmark.trim() ? `, ${f.landmark.trim()}` : ""} - ${f.pincode}`);
  };

  const field = (k: keyof Form, label: string, node: React.ReactNode) => (
    <div>
      <label className="mb-1.5 block text-[13.5px] font-semibold" style={{ color: NAVY }} htmlFor={`co-${k}`}>{label}</label>
      {node}
      {tried && errors[k] && <p className="mt-1 text-[12.5px] text-[#B42318]" role="alert">{errors[k]}</p>}
    </div>
  );

  return (
    <div className="min-h-screen bg-white" style={{ color: NAVY }}>
      <Helmet>
        <title>Checkout | Blussit</title>
        <meta name="robots" content="noindex" />
      </Helmet>
      <PublicNavbar />
      <main className="container-page pb-16 pt-6 md:pt-8">
        <Link to="/products" className="inline-flex items-center gap-1.5 text-[14px] font-semibold" style={{ color: NAVY }}>
          <ArrowLeft className="h-4 w-4" aria-hidden="true" /> Keep Shopping
        </Link>
        <h1 className="mt-4 text-[34px] font-semibold leading-none md:text-[44px]" style={{ fontFamily: SERIF }}>Checkout</h1>
        <span className="mt-3 block h-px w-14" style={{ backgroundColor: GOLD }} aria-hidden="true" />

        {lines.length === 0 ? (
          <div className="mt-8 rounded-[24px] border px-6 py-14 text-center" style={{ borderColor: RULE, backgroundColor: IVORY }}>
            <p className="text-[26px] font-semibold" style={{ fontFamily: SERIF }}>Your Cart Is Empty</p>
            <Link to="/products" className="btn-gold mt-5 inline-flex h-12 items-center rounded-full px-7 text-[15px] font-bold" style={{ color: NAVY }}>Browse Products</Link>
          </div>
        ) : (
          <div className="mt-8 grid gap-8 lg:grid-cols-[1fr_400px] lg:gap-12">
            <section aria-label="Delivery details" className="space-y-4">
              <h2 className="text-[22px] font-semibold" style={{ fontFamily: SERIF }}>Delivery Details</h2>
              {field("name", "Full Name", <input id="co-name" value={f.name} onChange={set("name")} autoComplete="name" className={inputCls} style={{ borderColor: RULE }} />)}
              {field("phone", "Mobile Number", <input id="co-phone" value={f.phone} onChange={set("phone")} inputMode="numeric" autoComplete="tel-national" placeholder="10-digit number" className={inputCls} style={{ borderColor: RULE }} />)}
              {field("address", "Address", <textarea id="co-address" value={f.address} onChange={set("address")} rows={3} autoComplete="street-address" placeholder="House or flat number, street, area" className={`${inputCls} h-auto py-3`} style={{ borderColor: RULE }} />)}
              <div className="grid gap-4 sm:grid-cols-2">
                {field("landmark", "Landmark (Optional)", <input id="co-landmark" value={f.landmark} onChange={set("landmark")} className={inputCls} style={{ borderColor: RULE }} />)}
                {field("pincode", "Pincode", <input id="co-pincode" value={f.pincode} onChange={set("pincode")} inputMode="numeric" autoComplete="postal-code" className={inputCls} style={{ borderColor: RULE }} />)}
              </div>
            </section>

            <aside aria-label="Order summary" className="h-fit rounded-[24px] border p-5 md:p-6" style={{ borderColor: RULE, backgroundColor: IVORY }}>
              <h2 className="text-[22px] font-semibold" style={{ fontFamily: SERIF }}>Order Summary</h2>
              <ul className="mt-3 divide-y" style={{ borderColor: RULE }}>
                {lines.map(({ product: p, qty }) => (
                  <li key={p.id} className="flex items-center gap-3 py-3.5" style={{ borderColor: RULE }}>
                    <span className="flex h-[64px] w-[56px] shrink-0 items-end justify-center rounded-lg bg-white pb-1"><ProductArt product={p} className="h-[52px] w-auto" /></span>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-[16px] font-semibold leading-tight" style={{ fontFamily: SERIF }}>{p.name}</p>
                      <p className="text-[12px]" style={{ color: MUTED }}>{p.size}</p>
                      <div className="mt-1.5 flex items-center gap-3">
                        <Stepper qty={qty} onChange={(q) => setQty(p.id, q)} size="sm" />
                        <button type="button" onClick={() => remove(p.id)} className="text-[12px] font-semibold underline underline-offset-4" style={{ color: MUTED }}>Remove</button>
                      </div>
                    </div>
                    <span className="text-[15px] font-bold">{INR(p.price * qty)}</span>
                  </li>
                ))}
              </ul>
              <dl className="mt-3 space-y-1.5 border-t pt-4 text-[14px]" style={{ borderColor: RULE }}>
                <div className="flex justify-between"><dt style={{ color: MUTED }}>Subtotal</dt><dd className="font-semibold">{INR(subtotal)}</dd></div>
                <div className="flex justify-between"><dt style={{ color: MUTED }}>Delivery</dt><dd style={{ color: MUTED }}>Confirmed on WhatsApp</dd></div>
                <div className="flex items-baseline justify-between pt-2 text-[18px]"><dt className="font-semibold">Total</dt><dd className="text-[22px] font-bold">{INR(subtotal)}</dd></div>
              </dl>
              <button type="button" onClick={place} className="btn-gold mt-5 flex h-13 min-h-[52px] w-full items-center justify-center gap-2 rounded-xl text-[16px] font-bold" style={{ color: NAVY }}>
                <MessageCircle className="h-5 w-5" aria-hidden="true" />
                Place Order On WhatsApp
              </button>
              <p className="mt-3 text-center text-[12.5px]" style={{ color: MUTED }}>We confirm delivery and payment with you on WhatsApp. Online payment is coming soon.</p>
            </aside>
          </div>
        )}
      </main>
      <PublicFooter />
    </div>
  );
}
