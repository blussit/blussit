import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Boxes, Eye, IndianRupee, Package, PackageX, Star } from "lucide-react";
import { Link } from "react-router-dom";
import { StatCard, ErrorState, Spinner } from "../../../components/ui";
import { shopAdminApi } from "../../../api/shopAdmin";

const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

export default function AdminShopDashboardPage() {
  const { data, isLoading, error, refetch } = useQuery({ queryKey: ["shop-summary"], queryFn: shopAdminApi.summary });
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
        <p className="mt-1 text-sm text-[var(--color-text-secondary)]">Orders and sales, bills (PDF invoices), courier shipping and tracking.</p>
      </div>
    </div>
  );
}
