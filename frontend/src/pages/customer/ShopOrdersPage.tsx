import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, Heart } from "lucide-react";
import { ErrorState, Skeleton } from "../../components/ui";
import { btn, card, PageHeader } from "../../components/customer/ui";
import { ShopProductArt } from "../../components/shop/ShopProductArt";
import { INR, orderGlance, whenIst } from "../../lib/shopOrder";
import { shopApi, type CustomerOrder } from "../../api/shop";

export const ORDER_TONE: Record<string, string> = { pending_payment: "bg-amber-50 text-amber-700", confirmed: "bg-[#E8F0FE] text-[#0A66F0]", packed: "bg-[#E8F0FE] text-[#0A66F0]", shipped: "bg-[#E8F0FE] text-[#0A66F0]", delivered: "bg-green-50 text-green-700", cancelled: "bg-gray-100 text-gray-600", returned: "bg-red-50 text-red-700" };

const ACTIVE = ["pending_payment", "confirmed", "packed", "shipped"];
const TABS = [
  { id: "all", label: "All", test: () => true },
  { id: "active", label: "On The Way", test: (o: CustomerOrder) => ACTIVE.includes(o.status) },
  { id: "delivered", label: "Delivered", test: (o: CustomerOrder) => o.status === "delivered" },
  { id: "closed", label: "Cancelled Or Returned", test: (o: CustomerOrder) => ["cancelled", "returned"].includes(o.status) },
];

function Row({ o }: { o: CustomerOrder }) {
  const glance = orderGlance(o);
  const shown = o.items;
  const needsHelp = o.help.some((h) => h.status === "open");
  return (
    <Link to={`/app/shop/orders/${o.id}`} className={`${card} block p-4 transition-shadow hover:shadow-[0_12px_32px_-16px_rgba(14,26,51,0.28)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#0A66F0]`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="flex items-center gap-2"><b className="text-[15px] text-[#0E1A33]">{o.order_no}</b><span className="text-xs text-[#8A94A6]">{whenIst(o.created_at)}</span></p>
        <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${ORDER_TONE[o.status] ?? "bg-gray-100"}`}>{o.status_label}</span>
      </div>
      <div className="mt-3 flex items-center gap-3">
        <ul className="flex shrink-0 -space-x-3" aria-hidden="true">
          {shown.slice(0, 2).map((i) => (
            <li key={`${i.kind}-${i.id}`} className="flex h-14 w-12 items-end justify-center rounded-xl border-2 border-white bg-[#F7F4EA] pb-1"><ShopProductArt p={{ id: i.id, name: i.name, size_label: i.size_label, images: i.image ? [i.image] : [], category: null }} className="h-12 w-auto" /></li>
          ))}
        </ul>
                <div className="min-w-0 flex-1">
          <p className="line-clamp-2 text-sm text-[#0E1A33]">{o.items.map((i) => `${i.qty > 1 ? `${i.qty} × ` : ""}${i.name}`).join(", ")}</p>
          {glance && <p className="mt-0.5 text-[13px] font-semibold text-[#0A66F0]">{glance}</p>}
          {needsHelp && <p className="mt-0.5 text-xs font-semibold text-amber-700">Our team is looking into your message</p>}
        </div>
        <div className="flex shrink-0 items-center gap-1"><b className="text-[15px] text-[#0E1A33]">{INR(o.total)}</b><ChevronRight className="h-5 w-5 text-[#8A94A6]" aria-hidden="true" /></div>
      </div>
    </Link>
  );
}

/** My Orders: everything bought from the shop, newest first, with where each one is right now. */
export default function ShopOrdersPage() {
  const { data, isLoading, error, refetch } = useQuery({ queryKey: ["shop-my-orders"], queryFn: shopApi.orders, refetchInterval: 30_000 });
  const [tab, setTab] = useState("all");
  const shown = (data ?? []).filter(TABS.find((t) => t.id === tab)!.test);
  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <PageHeader back="/app/profile" title="Shop Orders" right={<Link to="/app/shop/wishlist" className="inline-flex h-9 items-center gap-1.5 rounded-xl px-3 text-[13px] font-semibold text-[#0E1A33] hover:bg-gray-100"><Heart className="h-4 w-4" />Wishlist</Link>} />
      {isLoading ? <div className="space-y-3" aria-busy="true">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-24" />)}</div> : error ? <ErrorState message="Couldn't load your orders." onRetry={() => void refetch()} /> : !data?.length ? (
        <div className="rounded-2xl border border-dashed border-[#CFDCF0] bg-[#F7FAFF] px-6 py-10 text-center">
          <p className="font-display text-base font-bold text-[#0E1A33]">No Orders Yet</p>
          <p className="mt-1 text-sm text-[#5F6878]">Products you buy will show here, with tracking and bills.</p>
          <Link to="/products" className={btn("primary", "md", "mt-4")}>Shop Products</Link>
        </div>
      ) : (
        <>
          {data.length > 3 && (
            <div role="tablist" aria-label="Filter orders" className="hide-scrollbar -mx-1 flex gap-2 overflow-x-auto px-1">
              {TABS.map((t) => (
                <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)} className={`h-10 shrink-0 rounded-full border px-4 text-[13.5px] font-semibold transition-colors ${tab === t.id ? "border-[#0A66F0] bg-[#E8F0FE] text-[#0A66F0]" : "border-[#D5DDEA] bg-white text-[#0E1A33] hover:bg-gray-50"}`}>{t.label}</button>
              ))}
            </div>
          )}
          {shown.length ? <div className="space-y-3">{shown.map((o) => <Row key={o.id} o={o} />)}</div> : <p className="rounded-2xl bg-[#F7FAFF] px-5 py-8 text-center text-sm text-[#5F6878]">No orders here.</p>}
        </>
      )}
    </div>
  );
}
