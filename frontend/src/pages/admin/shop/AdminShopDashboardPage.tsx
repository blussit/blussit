import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Boxes, Eye, IndianRupee, Package, PackageCheck, PackageX, ShoppingBag, Star, TrendingUp } from "lucide-react";
import { Link } from "react-router-dom";
import { StatCard, ErrorState, Spinner } from "../../../components/ui";
import { shopAdminApi } from "../../../api/shopAdmin";

const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

export default function AdminShopDashboardPage() {
  const { data, isLoading, error, refetch } = useQuery({ queryKey: ["shop-summary"], queryFn: shopAdminApi.summary });
  const { data: sales } = useQuery({ queryKey: ["shop-sales", 30], queryFn: () => shopAdminApi.sales(30), refetchInterval: 60000 });
  if (isLoading) return <Spinner />;
  if (error || !data) return <ErrorState onRetry={refetch} />;
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Shop</h1>
          <p className="text-sm text-[var(--color-text-secondary)]">Products, stock and everything you sell. Bookings live in the other workspace.</p>
        </div>
        <Link to="/admin/shop/products?new=1" className="inline-flex h-10 items-center rounded-lg bg-[var(--color-primary)] px-4 text-sm font-semibold text-white hover:opacity-90">
          Add Product
        </Link>
      </div>
      {sales && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard label="Sales, Last 30 Days" value={INR(sales.revenue)} hint={`${sales.orders} ${sales.orders === 1 ? "order" : "orders"}`} icon={TrendingUp} to="/admin/shop/orders" linkLabel="Orders" />
            <StatCard label="Average Order" value={INR(sales.avg_order)} icon={ShoppingBag} />
            <StatCard label="To Pack" value={sales.to_pack} hint="Confirmed, not yet packed" icon={PackageCheck} to="/admin/shop/orders?status=confirmed" linkLabel="Pack" />
            <StatCard label="Needs Attention" value={sales.needs_attention} hint="A payment or refund to check" icon={AlertTriangle} to="/admin/shop/orders?status=needs_attention" linkLabel="Check" />
          </div>
          <div className="grid gap-4 lg:grid-cols-3">
            <div className="rounded-xl border border-[#E4E9F1] bg-white p-5 lg:col-span-2">
              <h2 className="font-semibold">Sales By Day</h2>
              {sales.by_day.length === 0 ? <p className="mt-3 text-sm text-[var(--color-text-secondary)]">No sales yet in this period.</p> : (
                <div className="mt-4 flex h-36 items-end gap-1" role="img" aria-label="Daily sales">
                  {sales.by_day.map((d) => {
                    const max = Math.max(...sales.by_day.map((x) => x.revenue), 1);
                    return <div key={d.day} title={`${d.day}: ${INR(d.revenue)}, ${d.orders} orders`} className="min-w-1 max-w-[36px] flex-1 rounded-t bg-[var(--color-primary)]/80 hover:bg-[var(--color-primary)]" style={{ height: `${Math.max(4, (d.revenue / max) * 100)}%` }} />;
                  })}
                </div>
              )}
            </div>
            <div className="rounded-xl border border-[#E4E9F1] bg-white p-5">
              <h2 className="font-semibold">Best Sellers</h2>
              {sales.top_products.length === 0 ? <p className="mt-3 text-sm text-[var(--color-text-secondary)]">Nothing sold yet.</p> : (
                <ol className="mt-3 space-y-2 text-sm">
                  {sales.top_products.map((p) => <li key={p.product_id} className="flex justify-between gap-3"><span className="truncate">{p.name}</span><b>{p.units} sold</b></li>)}
                </ol>
              )}
            </div>
          </div>
        </>
      )}
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        <StatCard label="Products" value={data.products} hint={`${data.active} visible in the shop`} icon={Package} to="/admin/shop/products" />
        <StatCard label="Low Stock" value={data.low_stock} hint="At or below their alert level" icon={AlertTriangle} to="/admin/shop/stock?status=low" linkLabel="Restock" />
        <StatCard label="Out Of Stock" value={data.out_of_stock} hint="Customers cannot buy these" icon={PackageX} to="/admin/shop/stock?status=out" linkLabel="Restock" />
        <StatCard label="Stock Value" value={INR(data.stock_value)} hint="Units in hand at selling price" icon={IndianRupee} to="/admin/shop/stock" />
        <StatCard label="Visible Products" value={data.active} hint={`${data.products - data.active} hidden`} icon={Eye} to="/admin/shop/products?status=active" />
        <StatCard label="Reviews To Approve" value={data.pending_reviews} hint="Waiting for your decision" icon={Star} to="/admin/shop/reviews" />
      </div>
      <div className="rounded-xl border border-[var(--color-border,#E4E9F1)] bg-white p-5">
        <div className="flex items-center gap-2 text-[var(--color-text-primary)]">
          <Boxes className="h-5 w-5" />
          <h2 className="font-semibold">Coming next to this workspace</h2>
        </div>
        <p className="mt-1 text-sm text-[var(--color-text-secondary)]">Bills (PDF invoices) and courier shipping with tracking.</p>
      </div>
    </div>
  );
}
