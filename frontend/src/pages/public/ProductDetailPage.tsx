import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Helmet } from "react-helmet-async";
import { ArrowLeft, BadgeCheck, Check, ChevronRight, MessageCircle, RotateCcw, ShoppingBag, Star, Truck, Wallet } from "lucide-react";
import { JsonLd, SITE } from "./seo/SeoKit";
import { ShopFrame, useInApp } from "../../components/shop/ShopFrame";
import { WishlistButton } from "../../components/shop/WishlistButton";
import { ProductCard, PriceBlock, Stepper } from "../../components/shop/ProductCard";
import { ShopProductArt } from "../../components/shop/ShopProductArt";
import { ProductGallery } from "../../components/shop/ProductGallery";
import { parseDescription, parseSteps } from "../../lib/shopText";
import { INR } from "../../components/public/landing/shared";
import { WishlistHeart } from "../../components/shop/WishlistHeart";
import { CartDrawer } from "../../components/shop/CartDrawer";
import { CartButton } from "../../components/shop/CartButton";
import { GOLD, IVORY, MUTED, NAVY, RULE, SERIF } from "../../components/shop/tokens";
import { useCart } from "../../context/CartContext";
import { useAuth } from "../../context/AuthContext";
import { getErrorMessage, getErrorStatus, retryUnlessClientError } from "../../lib/api-client";
import { shopApi, unitPrice, type ShopProduct, type ShopPublicSettings } from "../../api/shop";

const WA = import.meta.env.VITE_WHATSAPP_NUMBER || "918962288774";

const Stars = ({ n, size = 16 }: { n: number; size?: number }) => (
  <span className="inline-flex" aria-label={`${n} out of 5`}>
    {[1, 2, 3, 4, 5].map((i) => <Star key={i} style={{ width: size, height: size }} className={i <= Math.round(n) ? "fill-[#E8A900] text-[#E8A900]" : "text-gray-300"} />)}
  </span>
);

function ReviewForm({ slug }: { slug: string }) {
  const qc = useQueryClient();
  const [rating, setRating] = useState(5);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const send = useMutation({
    mutationFn: () => shopApi.addReview(slug, { rating, title: title.trim(), body: body.trim() }),
    onSuccess: (r) => { setMsg({ ok: true, text: r.message }); setTitle(""); setBody(""); qc.invalidateQueries({ queryKey: ["shop-reviews", slug] }); },
    onError: (e) => setMsg({ ok: false, text: getErrorMessage(e) }),
  });
  if (msg?.ok) return <p className="mt-6 rounded-[16px] px-4 py-3 text-[13.5px] font-semibold text-[#15803D]" style={{ backgroundColor: IVORY }} role="status">{msg.text}</p>;
  return (
    <form onSubmit={(e) => { e.preventDefault(); setMsg(null); send.mutate(); }} className="mt-6 rounded-[20px] border p-5" style={{ borderColor: RULE, backgroundColor: IVORY }}>
      <h3 className="text-[20px] font-semibold" style={{ fontFamily: SERIF }}>Write A Review</h3>
      <p className="text-[13px]" style={{ color: MUTED }}>Only customers who received this product can review it.</p>
      <div className="mt-3 flex gap-1" role="radiogroup" aria-label="Rating">
        {[1, 2, 3, 4, 5].map((i) => <button key={i} type="button" role="radio" aria-checked={rating === i} aria-label={`${i} stars`} onClick={() => setRating(i)}><Star className={`h-7 w-7 ${i <= rating ? "fill-[#E8A900] text-[#E8A900]" : "text-gray-300"}`} /></button>)}
      </div>
      <input aria-label="Review title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={80} placeholder="Title (optional)" className="mt-3 h-11 w-full rounded-xl border bg-white px-3 text-[14px] outline-none" style={{ borderColor: RULE }} />
      <textarea aria-label="Your review" value={body} onChange={(e) => setBody(e.target.value)} maxLength={1500} rows={3} placeholder="How was it?" className="mt-2 w-full rounded-xl border bg-white px-3 py-2.5 text-[14px] outline-none" style={{ borderColor: RULE }} />
      {msg && <p className={`mt-2 text-[13px] ${msg.ok ? "text-[#15803D]" : "text-[#B42318]"}`} role="status">{msg.text}</p>}
      <button type="submit" disabled={send.isPending} className="btn-gold mt-3 h-11 rounded-full px-6 text-[14px] font-bold disabled:opacity-60" style={{ color: NAVY }}>Submit Review</button>
    </form>
  );
}

/** One block of the product "data sheet": a small title on the left, the content on the right (stacked on a phone). */
function SheetRow({ id, title, children }: { id: string; title: string; children: React.ReactNode }) {
  return (
    <section id={id} aria-labelledby={`${id}-h`} className="grid scroll-mt-32 gap-4 border-t py-8 md:grid-cols-[210px_minmax(0,1fr)] md:gap-10 md:py-10" style={{ borderColor: RULE }}>
      <h2 id={`${id}-h`} className="text-[22px] font-semibold md:text-[24px]" style={{ fontFamily: SERIF }}>{title}</h2>
      <div className="min-w-0">{children}</div>
    </section>
  );
}

function Description({ p }: { p: ShopProduct }) {
  const blocks = parseDescription(p.description || p.short_description);
  return (
    <div className="max-w-[68ch] space-y-4 text-[16px] leading-[1.7]" style={{ color: "#3A4456" }}>
      {blocks.map((b, i) =>
        b.type === "p" ? <p key={i}>{b.text}</p> : (
          <ul key={i} className="space-y-2">
            {b.items.map((t) => <li key={t} className="flex gap-2.5"><span className="mt-[11px] h-1.5 w-1.5 shrink-0 rounded-full" style={{ backgroundColor: GOLD }} aria-hidden="true" />{t}</li>)}
          </ul>
        ),
      )}
      {p.highlights.length > 0 && (
        <ul className="grid gap-x-8 gap-y-2.5 pt-1 sm:grid-cols-2">
          {p.highlights.map((h) => (
            <li key={h} className="flex items-start gap-2.5 text-[15px]" style={{ color: NAVY }}>
              <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full" style={{ backgroundColor: IVORY, border: `1px solid ${GOLD}` }}><Check className="h-3 w-3" style={{ color: GOLD }} strokeWidth={3} aria-hidden="true" /></span>
              {h}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Steps({ text }: { text: string }) {
  return (
    <ol className="max-w-[68ch] space-y-4">
      {parseSteps(text).map((t, i) => (
        <li key={t} className="flex gap-4">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border text-[14px] font-bold tabular-nums" style={{ borderColor: GOLD, color: NAVY, backgroundColor: IVORY }}>{i + 1}</span>
          <p className="pt-1 text-[16px] leading-[1.6]" style={{ color: "#3A4456" }}>{t}</p>
        </li>
      ))}
    </ol>
  );
}

function Details({ p }: { p: ShopProduct }) {
  const have = new Set(p.specs.map((s) => s.label.toLowerCase()));
  const rows = [
    ...(p.brand && !have.has("brand") ? [{ label: "Brand", value: p.brand }] : []),
    ...(p.size_label && !have.has("pack size") ? [{ label: "Pack Size", value: p.size_label }] : []),
    ...(p.category && !have.has("category") ? [{ label: "Category", value: p.category.name }] : []),
    ...p.specs,
  ];
  return (
    <dl className="max-w-[68ch] border-b text-[15px]" style={{ borderColor: RULE }}>
      {rows.map((r) => (
        <div key={r.label} className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-4 border-t py-3" style={{ borderColor: RULE }}>
          <dt style={{ color: MUTED }}>{r.label}</dt>
          <dd className="font-medium" style={{ color: NAVY }}>{r.value}</dd>
        </div>
      ))}
    </dl>
  );
}

function DeliveryInfo({ s, name }: { s?: ShopPublicSettings; name: string }) {
  const where = !s ? "" : s.delivery_states.length === 0 ? "We deliver across India." : `We deliver within ${s.delivery_states.length > 3 ? `${s.delivery_states.length} states` : s.delivery_states.join(", ")}.`;
  const fee = !s ? "" : s.shipping_fee <= 0 ? "Delivery is free." : s.free_shipping_above > 0 ? `Delivery is ${INR(s.shipping_fee)}, free on orders above ${INR(s.free_shipping_above)}.` : `Delivery is ${INR(s.shipping_fee)}.`;
  const rows = [
    { icon: Truck, title: "Delivery", text: [where, fee].filter(Boolean).join(" ") || "Delivery charges are shown at checkout." },
    { icon: Wallet, title: "Payment", text: s?.cod_enabled ? `Pay online with UPI, cards or netbanking, or pay cash on delivery${s.cod_fee ? ` (${INR(s.cod_fee)} extra)` : ""}.` : "Pay online with UPI, cards or netbanking." },
    ...(s?.returns_note ? [{ icon: RotateCcw, title: "Returns", text: s.returns_note }] : []),
  ];
  return (
    <div className="max-w-[68ch]">
      <ul className="space-y-4">
        {rows.map(({ icon: Icon, title, text }) => (
          <li key={title} className="flex gap-3.5">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border" style={{ borderColor: RULE, backgroundColor: IVORY }}><Icon className="h-4 w-4" style={{ color: NAVY }} aria-hidden="true" /></span>
            <div><p className="text-[15px] font-semibold" style={{ color: NAVY }}>{title}</p><p className="text-[15px] leading-[1.6]" style={{ color: "#3A4456" }}>{text}</p></div>
          </li>
        ))}
      </ul>
      <a href={`https://wa.me/${WA}?text=${encodeURIComponent(`Hi Blussit, I have a question about ${name}.`)}`} target="_blank" rel="noopener noreferrer" className="mt-6 inline-flex h-11 items-center gap-2 rounded-full border px-5 text-[14.5px] font-semibold transition-colors hover:bg-[#FAF6EC]" style={{ borderColor: GOLD, color: NAVY }}>
        <MessageCircle className="h-4 w-4" aria-hidden="true" />Ask Us On WhatsApp
      </a>
    </div>
  );
}

/** Pack sizes of the same product: tap one to open it. The current one is tinted with a dark border (never solid dark). */
function SizeChoices({ p }: { p: ShopProduct }) {
  if (!p.options || p.options.length < 2) return null;
  return (
    <div className="mt-5" role="group" aria-label="Pack size">
      <p className="text-[13.5px] font-semibold" style={{ color: NAVY }}>Pack Size</p>
      <ul className="mt-2 flex flex-wrap gap-2.5">
        {p.options.map((o) => (
          <li key={o.id}>
            <Link to={`/products/${o.slug}`} replace aria-current={o.current ? "true" : undefined} className={`flex min-h-[52px] min-w-[96px] flex-col justify-center rounded-2xl border-2 px-4 py-1.5 transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#B8902B] ${o.current ? "" : "hover:bg-[#FAF6EC]"}`} style={{ borderColor: o.current ? NAVY : RULE, backgroundColor: o.current ? "#FBF3DC" : "#fff", opacity: o.in_stock || o.current ? 1 : 0.6 }}>
              <span className="text-[14.5px] font-semibold leading-tight" style={{ color: NAVY }}>{o.label}</span>
              <span className="text-[12.5px] leading-tight" style={{ color: MUTED }}>{o.in_stock ? INR(o.price) : "Sold Out"}</span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** /products/:slug - one product: photos and video, price, pack sizes, a data sheet (description, how to use, details, delivery), reviews and suggestions. */
export default function ProductDetailPage() {
  const { slug = "" } = useParams();
  const { data: p, isLoading, isError, error, refetch } = useQuery({ queryKey: ["shop-product", slug], queryFn: () => shopApi.product(slug), retry: retryUnlessClientError(2) });
  const { data: reviews = [] } = useQuery({ queryKey: ["shop-reviews", slug], queryFn: () => shopApi.reviews(slug), enabled: !!p });
  const { data: shopSettings } = useQuery({ queryKey: ["shop-settings"], queryFn: shopApi.settings, staleTime: 5 * 60_000 });
  const isCustomer = useAuth().user?.role === "customer";
  // The review form only appears once this product has been delivered to the customer (the server enforces it too).
  const { data: reviewStatus } = useQuery({ queryKey: ["shop-review-status", slug], queryFn: () => shopApi.reviewStatus(slug), enabled: isCustomer && !!p, staleTime: 30_000 });
  const { qtyOf, add, setQty, setOpen } = useCart();
  const { user } = useAuth();
  const navigate = useNavigate();
  const inApp = useInApp();
  const location = useLocation();
  // Go back inside the site; a page opened straight from a link or search result goes to the shop instead of leaving it.
  const back = () => (location.key !== "default" ? navigate(-1) : navigate("/products"));

  // The buy bar sticks to the bottom of a phone screen once the real buttons have scrolled away.
  const buyRef = useRef<HTMLDivElement>(null);
  const [buyOut, setBuyOut] = useState(false);
  useEffect(() => {
    const el = buyRef.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver(([e]) => setBuyOut(!e.isIntersecting && e.boundingClientRect.top < 0), { threshold: 0 });
    io.observe(el);
    return () => io.disconnect();
  }, [p?.id]);

  // The section links under the product follow the section being read.
  const [section, setSection] = useState("");
  useEffect(() => {
    if (!p || typeof IntersectionObserver === "undefined") return;
    const els = Array.from(document.querySelectorAll<HTMLElement>("[data-sheet]"));
    const io = new IntersectionObserver((entries) => {
      const seen = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
      if (seen) setSection(seen.target.id);
    }, { rootMargin: "-130px 0px -60% 0px" });
    els.forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, [p?.id, reviews.length]);

  // Links like /products/some-product#reviews (from My Orders) scroll to the section once the product has loaded.
  useEffect(() => {
    if (!p || !location.hash) return;
    document.getElementById(location.hash.slice(1))?.scrollIntoView({ block: "start" });
  }, [p, location.hash]);

  const shell = (children: React.ReactNode) => <ShopFrame>{children}</ShopFrame>;
  if (isLoading) return shell(<main className="container-page py-24 text-center text-[14px]" style={{ color: MUTED }}>Loading</main>);
  if (isError || !p) {
    const missing = getErrorStatus(error) === 404;
    return shell(
      <main className="container-page py-24 text-center">
        <h1 className="text-[34px] font-semibold" style={{ color: NAVY, fontFamily: SERIF }}>{missing ? "Product Not Found" : "Couldn't Load This Product"}</h1>
        {!missing && <><p className="mt-2 text-[14.5px]" style={{ color: MUTED }}>Check your connection and try again.</p><button type="button" onClick={() => void refetch()} className="mt-5 inline-flex h-11 items-center rounded-full border px-6 text-[14.5px] font-semibold" style={{ borderColor: GOLD, color: NAVY }}>Try Again</button></>}
        <Link to="/products" className="btn-gold mt-6 inline-flex h-12 items-center rounded-full px-7 text-[15px] font-bold" style={{ color: NAVY }}>Back To Products</Link>
      </main>,
    );
  }

  const qty = qtyOf(p.id);
  const url = `${SITE}/products/${p.slug}`;
  const media = p.media ?? p.images.map((u) => ({ type: "image" as const, url: u }));
  const hasWords = !!(p.description || p.short_description || p.highlights.length);
  const hasSteps = parseSteps(p.how_to_use ?? "").length > 0;
  const tabs = [
    ...(hasWords ? [{ id: "description", label: "Description" }] : []),
    ...(hasSteps ? [{ id: "how-to-use", label: "How To Use" }] : []),
    { id: "details", label: "Details" },
    { id: "delivery", label: "Delivery And Returns" },
    { id: "reviews", label: p.rating_count ? `Reviews (${p.rating_count})` : "Reviews" },
  ];
  const buyNow = () => { add(p.id); navigate("/checkout"); };
  return (
    <ShopFrame>
      <Helmet>
        <title>{`${p.name} ${p.size_label} | Blussit Car Care`}</title>
        <meta name="description" content={`${p.short_description || p.description.slice(0, 140)} Buy ${p.name} from Blussit.`} />
        <link rel="canonical" href={url} />
      </Helmet>
      <JsonLd data={{ "@context": "https://schema.org", "@type": "Product", name: `${p.name} ${p.size_label}`.trim(), description: p.description || p.short_description, image: p.images, brand: { "@type": "Brand", name: p.brand }, ...(p.rating_count ? { aggregateRating: { "@type": "AggregateRating", ratingValue: p.rating_avg, reviewCount: p.rating_count } } : {}), offers: { "@type": "Offer", priceCurrency: "INR", price: unitPrice(p), availability: p.in_stock ? "https://schema.org/InStock" : "https://schema.org/OutOfStock", url } }} />
      <main className={inApp ? "pb-6" : "container-page pb-16 pt-5 md:pt-6"}>
        <div className="flex items-center justify-between gap-3">
          <button type="button" onClick={back} aria-label="Back" className="-ml-2 flex h-10 w-10 shrink-0 items-center justify-center rounded-full hover:bg-gray-100"><ArrowLeft className="h-5 w-5" /></button>
          <nav aria-label="Breadcrumb" className="hidden min-w-0 flex-1 text-[13px] sm:block" style={{ color: MUTED }}>
            <ol className="flex flex-wrap items-center gap-1">
              <li><Link to="/" className="hover:underline">Home</Link></li>
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              <li><Link to="/products" className="hover:underline">Products</Link></li>
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              <li aria-current="page" className="truncate font-semibold" style={{ color: NAVY }}>{p.name}</li>
            </ol>
          </nav>
          <span className="flex-1 sm:hidden" />
          <WishlistButton className="!h-11 !w-11" />
          <CartButton className="!h-11 !w-11" />
        </div>

        <div className="mt-4 grid gap-7 md:mt-7 md:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)] md:gap-12">
          <ProductGallery
            media={media}
            name={p.name}
            fallback={<ShopProductArt p={p} className="h-full w-auto" />}
            overlay={<>
              <WishlistHeart productId={p.id} className="absolute right-4 top-4 !h-11 !w-11" />
              {p.offer_label && <span className="absolute left-4 top-4 rounded-full bg-[#0E1A33] px-3 py-1 text-[12px] font-bold text-white">{p.offer_label}</span>}
            </>}
          />

          <div className="md:sticky md:top-24 md:self-start md:pt-2">
            {p.category && <Link to={`/products?cat=${p.category.slug}`} className="text-[14px] font-semibold underline underline-offset-4" style={{ color: GOLD }}>{p.category.name}</Link>}
            <h1 className="mt-2 text-[32px] font-semibold leading-[1.05] md:text-[44px]" style={{ fontFamily: SERIF }}>{p.name}</h1>
            {!(p.options && p.options.length > 1) && p.size_label && <p className="mt-1 text-[15px]" style={{ color: MUTED }}>{p.size_label}</p>}
            {p.rating_count > 0 && <a href="#reviews" className="mt-2 inline-flex items-center gap-2 text-[13px]" style={{ color: MUTED }}><Stars n={p.rating_avg} /> {p.rating_avg.toFixed(1)} ({p.rating_count} reviews)</a>}
            <div className="mt-5"><PriceBlock p={p} big /></div>
            <p className="mt-1.5 text-[13px]" style={{ color: MUTED }}>{shopSettings ? (shopSettings.shipping_fee <= 0 ? "Free delivery." : shopSettings.free_shipping_above > 0 ? `Free delivery above ${INR(shopSettings.free_shipping_above)}.` : `Delivery ${INR(shopSettings.shipping_fee)}.`) : "Delivery is added at checkout."}</p>
            {p.low_stock != null && <p className="mt-1 text-[13px] font-semibold text-[#B45309]">Only {p.low_stock} left</p>}
            <SizeChoices p={p} />
            {p.short_description && <p className="mt-5 max-w-[48ch] text-[16px] leading-[1.6]" style={{ color: "#3A4456" }}>{p.short_description}</p>}

            <div ref={buyRef} className="mt-7 flex flex-wrap items-center gap-3">
              {!p.in_stock ? (
                <p className="rounded-full border px-5 py-3 text-[14px] font-semibold" style={{ borderColor: RULE, color: MUTED }}>Currently Unavailable</p>
              ) : qty > 0 ? (
                <>
                  <Stepper qty={qty} onChange={(q) => setQty(p.id, q)} />
                  <button type="button" onClick={() => setOpen(true)} className="inline-flex h-12 items-center gap-2 rounded-xl border px-5 text-[15px] font-semibold" style={{ borderColor: GOLD, color: NAVY }}><ShoppingBag className="h-4 w-4" aria-hidden="true" /> View Cart</button>
                  <button type="button" onClick={() => navigate("/checkout")} className="btn-gold h-12 rounded-xl px-7 text-[15px] font-bold" style={{ color: NAVY }}>Checkout</button>
                </>
              ) : (
                <>
                  <button type="button" onClick={() => add(p.id)} className="btn-gold inline-flex h-12 items-center gap-2 rounded-xl px-7 text-[15px] font-bold" style={{ color: NAVY }}><ShoppingBag className="h-4 w-4" strokeWidth={2.4} aria-hidden="true" />Add To Cart</button>
                  <button type="button" onClick={buyNow} className="h-12 rounded-xl border px-6 text-[15px] font-semibold transition-colors hover:bg-[#FAF6EC]" style={{ borderColor: GOLD, color: NAVY }}>Buy Now</button>
                </>
              )}
            </div>
            <a href={`https://wa.me/${WA}?text=${encodeURIComponent(`Hi Blussit, I have a question about ${p.name} ${p.size_label}.`.replace("  ", " "))}`} target="_blank" rel="noopener noreferrer" className="mt-4 inline-flex items-center gap-2 text-[13.5px] font-semibold underline underline-offset-4" style={{ color: NAVY }}><MessageCircle className="h-4 w-4" aria-hidden="true" />Not Sure? Ask Our Team On WhatsApp</a>
          </div>
        </div>

        <nav aria-label="On this page" className={`sticky z-20 -mx-4 mt-12 border-b bg-white/95 px-4 backdrop-blur ${inApp ? "top-14 lg:top-16" : "top-[69px]"} md:mx-0 md:px-0`} style={{ borderColor: RULE }}>
          <ul className="hide-scrollbar flex gap-1 overflow-x-auto">
            {tabs.map((t) => (
              <li key={t.id} className="shrink-0">
                <a href={`#${t.id}`} onClick={(e) => { e.preventDefault(); document.getElementById(t.id)?.scrollIntoView({ block: "start", behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" }); }} aria-current={section === t.id ? "true" : undefined} className="flex h-12 items-center border-b-2 px-3.5 text-[14.5px] font-semibold transition-colors" style={{ borderColor: section === t.id ? GOLD : "transparent", color: section === t.id ? NAVY : MUTED }}>{t.label}</a>
              </li>
            ))}
          </ul>
        </nav>

        <div className="[&>div:first-child>section]:border-t-0">
          {hasWords && <div data-sheet id="description" className="scroll-mt-32"><SheetRow id="description-body" title="Description"><Description p={p} /></SheetRow></div>}
          {hasSteps && <div data-sheet id="how-to-use" className="scroll-mt-32"><SheetRow id="how-to-use-body" title="How To Use"><Steps text={p.how_to_use ?? ""} /></SheetRow></div>}
          <div data-sheet id="details" className="scroll-mt-32"><SheetRow id="details-body" title="Details"><Details p={p} /></SheetRow></div>
          <div data-sheet id="delivery" className="scroll-mt-32"><SheetRow id="delivery-body" title="Delivery And Returns"><DeliveryInfo s={shopSettings} name={`${p.name} ${p.size_label}`.trim()} /></SheetRow></div>

          <div data-sheet id="reviews" className="scroll-mt-32">
            <SheetRow id="reviews-body" title="Customer Reviews">
              {reviews.length === 0 ? <p className="text-[15px]" style={{ color: MUTED }}>No reviews yet.</p> : (
                <ul className="grid gap-4 lg:grid-cols-2">
                  {reviews.map((r) => (
                    <li key={r.id} className="rounded-[20px] border p-5" style={{ borderColor: RULE }}>
                      <div className="flex flex-wrap items-center gap-2"><Stars n={r.rating} /><b className="text-[14px]">{r.name}</b>{r.verified && <span className="inline-flex items-center gap-1 text-[12px] text-[#15803D]"><BadgeCheck className="h-3.5 w-3.5" />Verified Buyer</span>}</div>
                      {r.title && <p className="mt-2 font-semibold">{r.title}</p>}
                      {r.body && <p className="mt-1 text-[14px]" style={{ color: "#3A4456" }}>{r.body}</p>}
                      {r.reply && <p className="mt-3 rounded-xl px-3 py-2 text-[13px]" style={{ backgroundColor: IVORY }}><b>Blussit:</b> {r.reply}</p>}
                    </li>
                  ))}
                </ul>
              )}
              {user?.role === "customer" && (reviewStatus?.can_review ? <ReviewForm slug={p.slug} /> : reviewStatus ? <p className="mt-6 rounded-[16px] px-4 py-3 text-[13.5px]" style={{ backgroundColor: IVORY, color: MUTED }}>{reviewStatus.reason === "already_reviewed" ? "Thanks for your review. It shows here once we approve it." : "You can write a review once this product has been delivered to you."}</p> : null)}
            </SheetRow>
          </div>
        </div>

        {p.related && p.related.length > 0 && (
          <section className="mt-12" aria-label="More products">
            <h2 className="text-[28px] font-semibold md:text-[34px]" style={{ fontFamily: SERIF }}>You May Also Like</h2>
            <span className="mt-3 block h-px w-14" style={{ backgroundColor: GOLD }} aria-hidden="true" />
            <ul className="mt-6 grid grid-cols-2 gap-3 sm:gap-5 lg:grid-cols-4 lg:gap-6">
              {p.related.map((r) => <li key={r.id}><ProductCard p={r} /></li>)}
            </ul>
          </section>
        )}
      </main>

      {p.in_stock && (
        <div className={`fixed inset-x-0 z-30 border-t bg-white/97 px-4 py-2.5 backdrop-blur transition-[transform,opacity] duration-200 md:hidden ${inApp ? "bottom-[calc(3.9rem+env(safe-area-inset-bottom))]" : "bottom-0 pb-[max(0.625rem,env(safe-area-inset-bottom))]"} ${buyOut ? "translate-y-0 opacity-100" : "pointer-events-none translate-y-full opacity-0"}`} style={{ borderColor: RULE }} aria-hidden={!buyOut}>
          <div className="mx-auto flex max-w-xl items-center gap-3">
            <div className="min-w-0 flex-1"><p className="truncate text-[13.5px] font-semibold" style={{ color: NAVY }}>{p.name}</p><p className="text-[13px]" style={{ color: MUTED }}>{[p.size_label, INR(unitPrice(p))].filter(Boolean).join(" · ")}</p></div>
            {qty > 0 ? (
              <button type="button" tabIndex={buyOut ? 0 : -1} onClick={() => navigate("/checkout")} className="btn-gold h-11 shrink-0 rounded-xl px-6 text-[14.5px] font-bold" style={{ color: NAVY }}>Checkout</button>
            ) : (
              <button type="button" tabIndex={buyOut ? 0 : -1} onClick={() => add(p.id)} className="btn-gold inline-flex h-11 shrink-0 items-center gap-2 rounded-xl px-6 text-[14.5px] font-bold" style={{ color: NAVY }}><ShoppingBag className="h-4 w-4" strokeWidth={2.4} aria-hidden="true" />Add To Cart</button>
            )}
          </div>
        </div>
      )}
      <CartDrawer />
    </ShopFrame>
  );
}
