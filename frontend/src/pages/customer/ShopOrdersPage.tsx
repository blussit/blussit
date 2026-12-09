import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, Heart, Package } from "lucide-react";
import { ErrorState, Spinner } from "../../components/ui";
import { card, PageHeader } from "../../components/customer/ui";
import { shopApi, type CustomerOrder } from "../../api/shop";

const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;
const day = (iso: string) => new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
export const ORDER_TONE: Record<string, string> = { pending_payment: "bg-amber-50 text-amber-700", confirmed: "bg-[#E8F0FE] text-[#0A66F0]", packed: "bg-[#E8F0FE] text-[#0A66F0]", shipped: "bg-[#E8F0FE] text-[#0A66F0]", delivered: "bg-green-50 text-green-700", cancelled: "bg-gray-100 text-gray-600", returned: "bg-red-50 text-red-700" };

function Row({ o }: { o: CustomerOrder }) {
  const names = o.items.map((i) => `${i.qty > 1 ? `${i.qty} × ` : ""}${i.name}`).join(", ");
  return (
    <Link to={`/app/shop/orders/${o.id}`} className={`${card} flex items-center gap-3.5 p-4 transition-shadow hover:shadow-[0_12px_32px_-16px_rgba(14,26,51,0.28)]`}>
      <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-[#EEF3FA] text-[#0E1A33]"><Package className="h-5 w-5" /></span>
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-2"><b className="text-[15px] text-[#0E1A33]">{o.order_no}</b><span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${ORDER_TONE[o.status] ?? "bg-gray-100"}`}>{o.status_label}</span></span>
        <span className="mt-0.5 block truncate text-sm text-[#5F6878]">{names}</span>
        <span className="mt-0.5 block text-xs text-[#8A94A6]">{day(o.created_at)} · {INR(o.total)}</span>
      </span>
      <ChevronRight className="h-5 w-5 shrink-0 text-[#8A94A6]" />
    </Link>
  );
}

/** My Orders: everything bought from the shop, newest first, each with its bill. */
export default function ShopOrdersPage() {
  const { data, isLoading, error, refetch } = useQuery({ queryKey: ["shop-my-orders"], queryFn: shopApi.orders, refetchInterval: 30_000 });
  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <PageHeader back="/app/profile" title="Shop Orders" right={<Link to="/app/shop/wishlist" className="inline-flex h-9 items-center gap-1.5 rounded-xl px-3 text-[13px] font-semibold text-[#0E1A33] hover:bg-gray-100"><Heart className="h-4 w-4" />Wishlist</Link>} />
      {isLoading ? <Spinner /> : error ? <ErrorState message="Couldn't load your orders." onRetry={() => void refetch()} /> : !data?.length ? (
        <div className="rounded-2xl border border-dashed border-[#CFDCF0] bg-[#F7FAFF] px-6 py-10 text-center">
          <p className="font-display text-base font-bold text-[#0E1A33]">No Orders Yet</p>
          <p className="mt-1 text-sm text-[#5F6878]">Products you buy will show here with their bills.</p>
          <Link to="/products" className="mt-4 inline-flex h-11 items-center rounded-xl bg-[#0A66F0] px-5 text-sm font-semibold text-white">Shop Products</Link>
        </div>
      ) : <div className="space-y-3">{data.map((o) => <Row key={o.id} o={o} />)}</div>}
    </div>
  );
}
