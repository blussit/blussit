import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Eye, LifeBuoy, IndianRupee, Package, PackageCheck, PackageX, ShoppingBag, Star, TrendingUp } from "lucide-react";
import { Link } from "react-router-dom";
import { Badge, StatCard, ErrorState, Spinner } from "../../../components/ui";
import { SegmentedTabs } from "../../../components/ui/SegmentedTabs";
import { shopAdminApi } from "../../../api/shopAdmin";

const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

const dayLabel = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short" });

export default function AdminShopDashboardPage() {
  const [days, setDays] = useState<"7" | "30" | "90">("30");
  const { data, isLoading, error, refetch } = useQuery({ queryKey: ["shop-summary"], queryFn: shopAdminApi.summary });
  const { data: sales } = useQuery({ queryKey: ["shop-sales", Number(days)], queryFn: () => shopAdminApi.sales(Number(days)), refetchInterval: 60000, placeholderData: (p) => p });
  const { data: restock } = useQuery({ queryKey: ["shop-products", "restock-panel"], queryFn: async () => { const [low, out] = await Promise.all([shopAdminApi.products({ status: "low", page_size: 6 }), shopAdminApi.products({ status: "out", page_size: 6 })]); return [...out.data, ...low.data].slice(0, 6); }, refetchInterval: 60000 });
  const { data: recent } = useQuery({ queryKey: ["shop-orders", "recent-panel"], queryFn: () => shopAdminApi.orders({ page: 1, page_size: 5 }), refetchInterval: 30000 });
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
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-lg font-bold">Sales</h2>
            <SegmentedTabs label="Period" value={days} onChange={setDays} tabs={[{ key: "7", label: "7 Days" }, { key: "30", label: "30 Days" }, { key: "90", label: "90 Days" }] as const} />
          </div>
          <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-5">
            <StatCard label={`Sales, Last ${days} Days`} value={INR(sales.revenue)} hint={`${sales.orders} ${sales.orders === 1 ? "order" : "orders"}`} icon={TrendingUp} to="/admin/shop/orders" linkLabel="Orders" />
            <StatCard label="Average Order" value={INR(sales.avg_order)} icon={ShoppingBag} />
            <StatCard label="To Pack" value={sales.to_pack} hint="Confirmed, not yet packed" icon={PackageCheck} to="/admin/shop/orders?status=confirmed" linkLabel="Pack" />
            <StatCard label="Needs Attention" value={sales.needs_attention} hint="A payment or refund to check" icon={AlertTriangle} to="/admin/shop/orders?status=needs_attention" linkLabel="Check" />
            <StatCard label="Customers Asking For Help" value={sales.help_open ?? 0} hint="Questions waiting for a reply" icon={LifeBuoy} to="/admin/shop/orders?status=help" linkLabel="Reply" />
          </div>
          <div className="grid gap-4 lg:grid-cols-3">
            <div className="rounded-xl border border-[#E4E9F1] bg-white p-5 lg:col-span-2">
              <h2 className="font-semibold">Sales By Day</h2>
              {sales.by_day.length === 0 ? <p className="mt-3 text-sm text-[var(--color-text-secondary)]">No sales yet in this period.</p> : (
                <>
                <div className="mt-4 flex h-36 items-end gap-1" role="img" aria-label="Daily sales">
                  {sales.by_day.map((d) => {
                    const max = Math.max(...sales.by_day.map((x) => x.revenue), 1);
                    return <div key={d.day} title={`${d.day}: ${INR(d.revenue)}, ${d.orders} orders`} className="min-w-1 max-w-[36px] flex-1 rounded-t bg-[var(--color-primary)]/80 hover:bg-[var(--color-primary)]" style={{ height: `${Math.max(4, (d.revenue / max) * 100)}%` }} />;
                  })}
                </div>
                <div className="mt-1.5 flex justify-between text-xs text-[var(--color-text-secondary)]"><span>{dayLabel(sales.by_day[0].day)}</span><span>Best day {INR(Math.max(...sales.by_day.map((x) => x.revenue)))}</span><span>{dayLabel(sales.by_day[sales.by_day.length - 1].day)}</span></div>
                </>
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
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="rounded-xl border border-[#E4E9F1] bg-white p-5">
          <div className="flex items-center justify-between"><h2 className="font-semibold">Needs Restocking</h2><Link to="/admin/shop/stock?status=low" className="text-sm font-semibold text-[var(--color-primary)]">Open Stock</Link></div>
          {!restock ? <p className="mt-3 text-sm text-[var(--color-text-secondary)]">Loading</p> : restock.length === 0 ? <p className="mt-3 text-sm text-[var(--color-text-secondary)]">Every product is well stocked.</p> : (
            <ul className="mt-3 divide-y divide-[#EEF2F7]">
              {restock.map((p) => <li key={p.id} className="flex items-center justify-between gap-3 py-2 text-sm"><span className="min-w-0 break-words font-medium">{p.name}<span className="ml-1.5 whitespace-nowrap text-xs font-normal text-gray-500">{p.size_label}</span></span><span className="shrink-0 whitespace-nowrap">{p.stock_qty <= 0 ? <Badge tone="error">Out Of Stock</Badge> : <Badge tone="warning">{p.stock_qty} Left</Badge>}</span></li>)}
            </ul>
          )}
        </div>
        <div className="rounded-xl border border-[#E4E9F1] bg-white p-5">
          <div className="flex items-center justify-between"><h2 className="font-semibold">Latest Orders</h2><Link to="/admin/shop/orders" className="text-sm font-semibold text-[var(--color-primary)]">All Orders</Link></div>
          {!recent ? <p className="mt-3 text-sm text-[var(--color-text-secondary)]">Loading</p> : recent.data.length === 0 ? <p className="mt-3 text-sm text-[var(--color-text-secondary)]">No orders yet.</p> : (
            <ul className="mt-3 divide-y divide-[#EEF2F7]">
              {recent.data.map((o) => <li key={o.id} className="flex items-center justify-between gap-3 py-2 text-sm"><span className="min-w-0"><b>{o.order_no}</b><span className="ml-1.5 text-gray-500">{o.address.name}</span></span><span className="flex shrink-0 items-center gap-2"><b className="font-mono-num">{INR(o.total)}</b><Badge tone={o.status === "delivered" ? "success" : o.status === "cancelled" || o.status === "returned" ? "neutral" : "info"}>{o.status_label}</Badge></span></li>)}
            </ul>
          )}
        </div>
      </div>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        <StatCard label="Products" value={data.products} hint={`${data.active} visible in the shop`} icon={Package} to="/admin/shop/products" />
        <StatCard label="Low Stock" value={data.low_stock} hint="At or below their alert level" icon={AlertTriangle} to="/admin/shop/stock?status=low" linkLabel="Restock" />
        <StatCard label="Out Of Stock" value={data.out_of_stock} hint="Customers cannot buy these" icon={PackageX} to="/admin/shop/stock?status=out" linkLabel="Restock" />
        <StatCard label="Stock Value" value={INR(data.stock_value)} hint="Units in hand at selling price" icon={IndianRupee} to="/admin/shop/stock" />
        <StatCard label="Visible Products" value={data.active} hint={`${data.products - data.active} hidden`} icon={Eye} to="/admin/shop/products?status=active" />
        <StatCard label="Reviews To Approve" value={data.pending_reviews} hint="Waiting for your decision" icon={Star} to="/admin/shop/reviews" />
      </div>
    </div>
  );
}
