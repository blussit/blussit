import { useEffect } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Helmet } from "react-helmet-async";
import { Check, ChevronRight, ShoppingBag } from "lucide-react";
import { JsonLd, SITE } from "./seo/SeoKit";
import { PublicNavbar } from "../../components/layout/PublicNavbar";
import { PublicFooter } from "../../components/layout/PublicFooter";
import { ProductArt } from "../../components/public/ProductArt";
import { ProductCard, PriceBlock, Stepper } from "../../components/shop/ProductCard";
import { CartDrawer } from "../../components/shop/CartDrawer";
import { CartButton } from "../../components/shop/CartButton";
import { GOLD, IVORY, MUTED, NAVY, RULE, SERIF, ensureSerifFont } from "../../components/shop/tokens";
import { useCart } from "../../context/CartContext";
import { CATEGORIES, PRODUCTS, getProduct } from "../../data/products";

/** /products/:slug - one product: big art, price, details, add to cart / buy now, and more from the same category. */
export default function ProductDetailPage() {
  const { slug = "" } = useParams();
  const p = getProduct(slug);
  const { qtyOf, add, setQty, setOpen } = useCart();
  const navigate = useNavigate();
  useEffect(ensureSerifFont, []);
  useEffect(() => window.scrollTo(0, 0), [slug]);

  if (!p) {
    return (
      <div className="min-h-screen bg-white">
        <PublicNavbar />
        <main className="container-page py-24 text-center">
          <h1 className="text-[34px] font-semibold" style={{ color: NAVY, fontFamily: SERIF }}>
            Product Not Found
          </h1>
          <Link to="/products" className="btn-gold mt-6 inline-flex h-12 items-center rounded-full px-7 text-[15px] font-bold" style={{ color: NAVY }}>
            Back To Products
          </Link>
        </main>
        <PublicFooter />
      </div>
    );
  }

  const qty = qtyOf(p.id);
  const cat = CATEGORIES.find((c) => c.id === p.category);
  const related = PRODUCTS.filter((x) => x.category === p.category && x.id !== p.id).concat(PRODUCTS.filter((x) => x.category !== p.category && x.id !== p.id)).slice(0, 4);
  const url = `${SITE}/products/${p.id}`;

  return (
    <div className="min-h-screen bg-white" style={{ color: NAVY }}>
      <Helmet>
        <title>{`${p.name} ${p.size} | Blussit Car Care`}</title>
        <meta name="description" content={`${p.description} Buy ${p.name} (${p.size}) from Blussit.`} />
        <link rel="canonical" href={url} />
      </Helmet>
      <JsonLd data={{ "@context": "https://schema.org", "@type": "Product", name: `${p.name} ${p.size}`, description: p.description, brand: { "@type": "Brand", name: "Blussit" }, offers: { "@type": "Offer", priceCurrency: "INR", price: p.price, availability: p.inStock ? "https://schema.org/InStock" : "https://schema.org/OutOfStock", url } }} />
      <PublicNavbar />
      <main className="container-page pb-16 pt-5 md:pt-6">
        <div className="flex items-center justify-between gap-3">
          <nav aria-label="Breadcrumb" className="min-w-0 text-[13px]" style={{ color: MUTED }}>
            <ol className="flex flex-wrap items-center gap-1">
              <li><Link to="/" className="hover:underline">Home</Link></li>
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              <li><Link to="/products" className="hover:underline">Products</Link></li>
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              <li aria-current="page" className="truncate font-semibold" style={{ color: NAVY }}>{p.name}</li>
            </ol>
          </nav>
          <CartButton className="!h-11 !w-11" />
        </div>

        <div className="mt-5 grid gap-6 md:mt-8 md:grid-cols-2 md:gap-12">
          <div className="flex items-end justify-center rounded-[24px] border px-6 pb-8 pt-14 md:pt-20" style={{ backgroundColor: IVORY, borderColor: RULE }}>
            <ProductArt product={p} className="h-[250px] w-auto sm:h-[320px] md:h-[400px]" />
          </div>

          <div className="md:pt-4">
            {cat && (
              <Link to={`/products?cat=${cat.id}`} className="text-[13px] font-semibold underline underline-offset-4" style={{ color: GOLD }}>
                {cat.label}
              </Link>
            )}
            <h1 className="mt-2 text-[36px] font-semibold leading-[1.05] md:text-[48px]" style={{ fontFamily: SERIF }}>{p.name}</h1>
            <p className="mt-1 text-[15px]" style={{ color: MUTED }}>{p.size}</p>
            <span className="mt-4 block h-px w-14" style={{ backgroundColor: GOLD }} aria-hidden="true" />
            <div className="mt-5"><PriceBlock p={p} big /></div>
            <p className="mt-1.5 text-[12.5px]" style={{ color: MUTED }}>Inclusive of taxes. Delivery is confirmed at checkout.</p>

            <p className="mt-6 max-w-[52ch] text-[16px] leading-[1.65]" style={{ color: "#3A4456" }}>{p.description}</p>
            <ul className="mt-5 space-y-2.5">
              {p.highlights.map((h) => (
                <li key={h} className="flex items-center gap-2.5 text-[15px]">
                  <span className="flex h-5 w-5 items-center justify-center rounded-full" style={{ backgroundColor: IVORY, border: `1px solid ${GOLD}` }}>
                    <Check className="h-3 w-3" style={{ color: GOLD }} strokeWidth={3} aria-hidden="true" />
                  </span>
                  {h}
                </li>
              ))}
            </ul>

            <div className="mt-8 flex flex-wrap items-center gap-3">
              {!p.inStock ? (
                <p className="rounded-full border px-5 py-3 text-[14px] font-semibold" style={{ borderColor: RULE, color: MUTED }}>Currently Unavailable</p>
              ) : qty > 0 ? (
                <>
                  <Stepper qty={qty} onChange={(q) => setQty(p.id, q)} />
                  <button type="button" onClick={() => setOpen(true)} className="inline-flex h-12 items-center gap-2 rounded-xl border px-5 text-[15px] font-semibold" style={{ borderColor: GOLD, color: NAVY }}>
                    <ShoppingBag className="h-4 w-4" aria-hidden="true" /> View Cart
                  </button>
                  <button type="button" onClick={() => navigate("/checkout")} className="btn-gold h-12 rounded-xl px-7 text-[15px] font-bold" style={{ color: NAVY }}>
                    Checkout
                  </button>
                </>
              ) : (
                <>
                  <button type="button" onClick={() => add(p.id)} className="btn-gold inline-flex h-12 items-center gap-2 rounded-xl px-7 text-[15px] font-bold" style={{ color: NAVY }}>
                    <ShoppingBag className="h-4 w-4" strokeWidth={2.4} aria-hidden="true" />
                    Add To Cart
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      add(p.id);
                      navigate("/checkout");
                    }}
                    className="h-12 rounded-xl border px-6 text-[15px] font-semibold transition-colors hover:bg-[#FAF6EC]"
                    style={{ borderColor: GOLD, color: NAVY }}
                  >
                    Buy Now
                  </button>
                </>
              )}
            </div>
          </div>
        </div>

        <section className="mt-16" aria-label="More products">
          <h2 className="text-[28px] font-semibold md:text-[34px]" style={{ fontFamily: SERIF }}>You May Also Like</h2>
          <span className="mt-3 block h-px w-14" style={{ backgroundColor: GOLD }} aria-hidden="true" />
          <ul className="mt-6 grid grid-cols-2 gap-3 sm:gap-5 lg:grid-cols-4 lg:gap-6">
            {related.map((r) => (
              <li key={r.id}><ProductCard p={r} /></li>
            ))}
          </ul>
        </section>
      </main>
      <PublicFooter />
      <CartDrawer />
    </div>
  );
}
