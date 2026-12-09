import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Helmet } from "react-helmet-async";
import { ArrowLeft, BadgeCheck, Check, ChevronRight, ShoppingBag, Star } from "lucide-react";
import { JsonLd, SITE } from "./seo/SeoKit";
import { ShopFrame, useInApp } from "../../components/shop/ShopFrame";
import { WishlistButton } from "../../components/shop/WishlistButton";
import { ProductCard, PriceBlock, Stepper } from "../../components/shop/ProductCard";
import { ShopProductArt } from "../../components/shop/ShopProductArt";
import { WishlistHeart } from "../../components/shop/WishlistHeart";
import { CartDrawer } from "../../components/shop/CartDrawer";
import { CartButton } from "../../components/shop/CartButton";
import { GOLD, IVORY, MUTED, NAVY, RULE, SERIF } from "../../components/shop/tokens";
import { useCart } from "../../context/CartContext";
import { useAuth } from "../../context/AuthContext";
import { getErrorMessage, getErrorStatus, retryUnlessClientError } from "../../lib/api-client";
import { shopApi, unitPrice } from "../../api/shop";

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

/** /products/:slug - one product: photos, price, details, add to cart / buy now, reviews and suggestions. */
export default function ProductDetailPage() {
  const { slug = "" } = useParams();
  const { data: p, isLoading, isError, error, refetch } = useQuery({ queryKey: ["shop-product", slug], queryFn: () => shopApi.product(slug), retry: retryUnlessClientError(2) });
  const { data: reviews = [] } = useQuery({ queryKey: ["shop-reviews", slug], queryFn: () => shopApi.reviews(slug), enabled: !!p });
  const isCustomer = useAuth().user?.role === "customer";
  // The review form only appears once this product has been delivered to the customer (the server enforces it too).
  const { data: reviewStatus } = useQuery({ queryKey: ["shop-review-status", slug], queryFn: () => shopApi.reviewStatus(slug), enabled: isCustomer && !!p, staleTime: 30_000 });
  const { qtyOf, add, setQty, setOpen } = useCart();
  const { user } = useAuth();
  const navigate = useNavigate();
  const [photo, setPhoto] = useState(0);

  const inApp = useInApp();
  const shell = (children: React.ReactNode) => <ShopFrame>{children}</ShopFrame>;
  const location = useLocation();
  // Go back inside the site; a page opened straight from a link or search result goes to the shop instead of leaving it.
  const back = () => (location.key !== "default" ? navigate(-1) : navigate("/products"));
  // Links like /products/some-product#reviews (from My Orders) scroll to the section once the product has loaded.
  useEffect(() => {
    if (!p || !location.hash) return;
    document.getElementById(location.hash.slice(1))?.scrollIntoView({ block: "start" });
  }, [p, location.hash]);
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
  const images = p.images.length ? p.images : [];
  return (
    <ShopFrame>
      <Helmet>
        <title>{`${p.name} ${p.size_label} | Blussit Car Care`}</title>
        <meta name="description" content={`${p.short_description || p.description.slice(0, 140)} Buy ${p.name} from Blussit.`} />
        <link rel="canonical" href={url} />
      </Helmet>
      <JsonLd data={{ "@context": "https://schema.org", "@type": "Product", name: `${p.name} ${p.size_label}`.trim(), description: p.description || p.short_description, image: images, brand: { "@type": "Brand", name: p.brand }, ...(p.rating_count ? { aggregateRating: { "@type": "AggregateRating", ratingValue: p.rating_avg, reviewCount: p.rating_count } } : {}), offers: { "@type": "Offer", priceCurrency: "INR", price: unitPrice(p), availability: p.in_stock ? "https://schema.org/InStock" : "https://schema.org/OutOfStock", url } }} />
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

        <div className="mt-5 grid gap-6 md:mt-8 md:grid-cols-2 md:gap-12">
          <div>
            <div className="relative flex h-[300px] items-end justify-center rounded-[24px] border px-6 pb-8 pt-14 sm:h-[380px] md:h-[460px]" style={{ backgroundColor: IVORY, borderColor: RULE }}>
              <WishlistHeart productId={p.id} className="absolute right-4 top-4 !h-11 !w-11" />
              {p.offer_label && <span className="absolute left-4 top-4 rounded-full bg-[#0E1A33] px-3 py-1 text-[12px] font-bold text-white">{p.offer_label}</span>}
              {images.length ? <img src={images[Math.min(photo, images.length - 1)]} alt={p.name} className="h-full w-auto max-w-full object-contain" /> : <ShopProductArt p={p} className="h-full w-auto" />}
            </div>
            {images.length > 1 && (
              <ul className="mt-3 flex gap-2 overflow-x-auto" aria-label="Photos">
                {images.map((src, i) => (
                  <li key={src}><button type="button" onClick={() => setPhoto(i)} aria-label={`Photo ${i + 1}`} aria-current={i === photo} className={`h-16 w-16 overflow-hidden rounded-xl border-2 ${i === photo ? "border-[#0E1A33]" : "border-transparent"}`} style={{ backgroundColor: IVORY }}><img src={src} alt="" className="h-full w-full object-contain" /></button></li>
                ))}
              </ul>
            )}
          </div>

          <div className="md:pt-4">
            {p.category && <Link to={`/products?cat=${p.category.slug}`} className="text-[13px] font-semibold underline underline-offset-4" style={{ color: GOLD }}>{p.category.name}</Link>}
            <h1 className="mt-2 text-[34px] font-semibold leading-[1.05] md:text-[46px]" style={{ fontFamily: SERIF }}>{p.name}</h1>
            {p.size_label && <p className="mt-1 text-[15px]" style={{ color: MUTED }}>{p.size_label}</p>}
            {p.rating_count > 0 && <a href="#reviews" className="mt-2 inline-flex items-center gap-2 text-[13px]" style={{ color: MUTED }}><Stars n={p.rating_avg} /> {p.rating_avg.toFixed(1)} ({p.rating_count} reviews)</a>}
            <span className="mt-4 block h-px w-14" style={{ backgroundColor: GOLD }} aria-hidden="true" />
            <div className="mt-5"><PriceBlock p={p} big /></div>
            <p className="mt-1.5 text-[12.5px]" style={{ color: MUTED }}>Delivery is added at checkout.</p>
            {p.low_stock != null && <p className="mt-1 text-[13px] font-semibold text-[#B45309]">Only {p.low_stock} left</p>}

            {(p.short_description || p.description) && <p className="mt-6 max-w-[52ch] text-[16px] leading-[1.65]" style={{ color: "#3A4456" }}>{p.description || p.short_description}</p>}
            {p.highlights.length > 0 && (
              <ul className="mt-5 space-y-2.5">
                {p.highlights.map((h) => (
                  <li key={h} className="flex items-center gap-2.5 text-[15px]">
                    <span className="flex h-5 w-5 items-center justify-center rounded-full" style={{ backgroundColor: IVORY, border: `1px solid ${GOLD}` }}><Check className="h-3 w-3" style={{ color: GOLD }} strokeWidth={3} aria-hidden="true" /></span>
                    {h}
                  </li>
                ))}
              </ul>
            )}

            <div className="mt-8 flex flex-wrap items-center gap-3">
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
                  <button type="button" onClick={() => { add(p.id); navigate("/checkout"); }} className="h-12 rounded-xl border px-6 text-[15px] font-semibold transition-colors hover:bg-[#FAF6EC]" style={{ borderColor: GOLD, color: NAVY }}>Buy Now</button>
                </>
              )}
            </div>
          </div>
        </div>

        <section id="reviews" className="mt-16 scroll-mt-24" aria-label="Reviews">
          <h2 className="text-[28px] font-semibold md:text-[34px]" style={{ fontFamily: SERIF }}>Customer Reviews</h2>
          <span className="mt-3 block h-px w-14" style={{ backgroundColor: GOLD }} aria-hidden="true" />
          {reviews.length === 0 ? <p className="mt-4 text-[14.5px]" style={{ color: MUTED }}>No reviews yet.</p> : (
            <ul className="mt-5 grid gap-4 md:grid-cols-2">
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
        </section>

        {p.related && p.related.length > 0 && (
          <section className="mt-16" aria-label="More products">
            <h2 className="text-[28px] font-semibold md:text-[34px]" style={{ fontFamily: SERIF }}>You May Also Like</h2>
            <span className="mt-3 block h-px w-14" style={{ backgroundColor: GOLD }} aria-hidden="true" />
            <ul className="mt-6 grid grid-cols-2 gap-3 sm:gap-5 lg:grid-cols-4 lg:gap-6">
              {p.related.map((r) => <li key={r.id}><ProductCard p={r} /></li>)}
            </ul>
          </section>
        )}
      </main>
      <CartDrawer />
    </ShopFrame>
  );
}
