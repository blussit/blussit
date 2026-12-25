import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ErrorState, Skeleton } from "../../components/ui";
import { PageHeader } from "../../components/customer/ui";
import { ProductCard } from "../../components/shop/ProductCard";
import { CartDrawer } from "../../components/shop/CartDrawer";
import { shopApi } from "../../api/shop";

/** The products a customer has hearted. */
export default function WishlistPage() {
  const { data, isLoading, error, refetch } = useQuery({ queryKey: ["shop-wishlist"], queryFn: shopApi.wishlist });
  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <PageHeader back="/products" title="Wishlist" />
      {isLoading ? <div className="grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-3" aria-busy="true">{[0, 1, 2, 3, 4, 5].map((i) => <Skeleton key={i} className="aspect-[4/5]" />)}</div> : error ? <ErrorState message="Couldn't load your wishlist." onRetry={() => void refetch()} /> : !data?.products.length ? (
        <div className="rounded-2xl border border-dashed border-[#CFDCF0] bg-[#F7FAFF] px-6 py-10 text-center">
          <p className="font-display text-base font-bold text-[#0E1A33]">Nothing Saved Yet</p>
          <p className="mt-1 text-sm text-[#5F6878]">Tap the heart on a product to keep it here.</p>
          <Link to="/products" className="mt-4 inline-flex h-11 items-center rounded-xl bg-[#0A66F0] px-5 text-sm font-semibold text-white">Browse Products</Link>
        </div>
      ) : (
        <ul className="grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-3">{data.products.map((p) => <li key={p.id}><ProductCard p={p} /></li>)}</ul>
      )}
      <CartDrawer />
    </div>
  );
}
