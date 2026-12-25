import { useState } from "react";
import { streetLine } from "../../lib/shopAddress";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Download, MapPin, RotateCcw, Star, Wallet } from "lucide-react";
import { ErrorState, Skeleton } from "../../components/ui";
import { btn, card, PageHeader } from "../../components/customer/ui";
import { ShopProductArt } from "../../components/shop/ShopProductArt";
import { CartDrawer } from "../../components/shop/CartDrawer";
import { OrderTracker } from "../../components/shop/orders/OrderTracker";
import { OrderHelp } from "../../components/shop/orders/OrderHelp";
import { useCart } from "../../context/CartContext";
import { useConfirm } from "../../context/ConfirmContext";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { INR, orderHeadline, PAYMENT_LABEL, whenIst } from "../../lib/shopOrder";
import { saveBlob, shopApi, type CustomerOrder } from "../../api/shop";
import { ORDER_TONE } from "./ShopOrdersPage";

function ItemRow({ i, delivered }: { i: CustomerOrder["items"][number]; delivered: boolean }) {
  const art = <span className="flex h-16 w-14 shrink-0 items-end justify-center rounded-xl bg-[#F7F4EA] pb-1"><ShopProductArt p={{ id: i.id, name: i.name, size_label: i.size_label, images: i.image ? [i.image] : [], category: null }} className="h-14 w-auto" /></span>;
  const name = i.slug && i.kind === "product" ? <Link to={`/products/${i.slug}`} className="font-semibold text-[#0E1A33] hover:underline">{i.name}</Link> : <span className="font-semibold text-[#0E1A33]">{i.name}</span>;
  return (
    <div className="flex items-center gap-3.5 p-4">
      {art}
      <div className="min-w-0 flex-1">
        <p className="truncate">{name}</p>
        <p className="text-xs text-[#5F6878]">{[i.kind === "combo" ? "Combo" : "", i.size_label, `${INR(i.unit_price)} × ${i.qty}`].filter(Boolean).join(" · ")}</p>
        {delivered && i.kind === "product" && i.slug && <Link to={`/products/${i.slug}#reviews`} className="mt-1 inline-flex items-center gap-1 text-xs font-semibold text-[#0A66F0]"><Star className="h-3.5 w-3.5" />Write A Review</Link>}
      </div>
      <b className="text-[#0E1A33]">{INR(i.line_total)}</b>
    </div>
  );
}

/** One order: where it is now (with the time of every step), the courier and tracking, items, address, the bill, and a way to reach the team. */
export default function ShopOrderDetailPage() {
  const { id = "" } = useParams();
  const [params] = useSearchParams();
  const qc = useQueryClient();
  const confirm = useConfirm();
  const toast = useToast();
  const cart = useCart();
  const [downloading, setDownloading] = useState(false);
  const { data: o, isLoading, error, refetch } = useQuery({ queryKey: ["shop-my-order", id], queryFn: () => shopApi.order(id), refetchInterval: (q) => (q.state.data?.status === "pending_payment" ? 5000 : 30_000) });
  const { data: shopSettings } = useQuery({ queryKey: ["shop-settings"], queryFn: shopApi.settings, staleTime: 5 * 60_000 });
  const cancel = useMutation({
    mutationFn: () => shopApi.cancelOrder(id, "Cancelled by customer"),
    onSuccess: (r) => { qc.setQueryData(["shop-my-order", id], r); qc.invalidateQueries({ queryKey: ["shop-my-orders"] }); toast.push({ tone: "success", title: "Order cancelled", message: r.payment.status === "refunded" ? (r.cancellation_fee ? `₹${r.cancellation_fee} fee kept — ₹${r.refund_amount ?? 0} is on its way back.` : "Your refund is on its way.") : undefined }); },
    onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }),
  });
  const download = async () => {
    setDownloading(true);
    try {
      const { blob, filename } = await shopApi.invoice(id);
      saveBlob(blob, filename);
      qc.invalidateQueries({ queryKey: ["shop-my-order", id] });
    } catch (e) {
      toast.push({ tone: "error", title: "Couldn't download the bill", message: getErrorMessage(e) });
    } finally {
      setDownloading(false);
    }
  };
  if (isLoading)
    return (
      <div className="mx-auto max-w-3xl space-y-4" aria-busy="true">
        <Skeleton className="h-9 w-48 rounded-xl" />
        <Skeleton className="h-32" />
        <Skeleton className="h-48" />
        <Skeleton className="h-28" />
      </div>
    );
  if (error || !o) return <ErrorState message="Couldn't load this order." onRetry={() => void refetch()} />;

  const head = orderHeadline(o);
  const canCancel = o.status === "pending_payment" || o.status === "confirmed";
  const prepaid = o.payment.method === "online" && o.payment.status === "paid";
  const cancelFee = prepaid ? Math.min(shopSettings?.cancel_fee ?? 100, o.total) : 0;
  const cancelMessage = !prepaid
    ? "Nothing has been charged."
    : cancelFee > 0
      ? `₹${cancelFee} Cancellation Fee Applies — You'll Get ₹${o.total - cancelFee} Back`
      : "You will get a full refund to your payment method.";
  const buyAgain = () => {
    o.items.forEach((i) => cart.add(i.id, i.qty, i.kind));
    cart.setOpen(true);
  };
  return (
    <div className="mx-auto max-w-5xl space-y-4">
      <PageHeader back="/app/shop/orders" title={o.order_no} subtitle={`Placed ${whenIst(o.created_at)}`} />
      {params.get("placed") && o.status !== "pending_payment" && (
        <p className="flex items-start gap-2 rounded-2xl bg-green-50 px-4 py-3 text-sm font-semibold text-green-800" role="status"><CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />Thank you! Your order is confirmed. We will pack it soon.</p>
      )}

      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
        <div className="space-y-4">
          <section className={`${card} p-5`} aria-labelledby="order-status-h">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <h2 id="order-status-h" className="font-display text-[22px] font-bold leading-tight text-[#0E1A33]">{head.title}</h2>
                {head.text && <p className="mt-1 text-sm text-[#5F6878]" role={o.status === "pending_payment" ? "status" : undefined}>{head.text}</p>}
              </div>
              <span className={`rounded-full px-3 py-1 text-xs font-semibold ${ORDER_TONE[o.status] ?? "bg-gray-100"}`}>{o.status_label}</span>
            </div>
            <div className="mt-5 border-t border-[#EEF2F7] pt-5"><OrderTracker o={o} /></div>
          </section>

          <section className={`${card} divide-y divide-[#EEF2F7]`} aria-label="Items">
            {o.items.map((i) => <ItemRow key={`${i.kind}-${i.id}`} i={i} delivered={o.status === "delivered"} />)}
            <dl className="space-y-1.5 p-4 text-sm">
              {(o.mrp_total ?? 0) > o.subtotal && (
                <>
                  <div className="flex justify-between"><dt className="text-[#5F6878]">Total MRP</dt><dd className="text-[#8A94A6] line-through">{INR(o.mrp_total!)}</dd></div>
                  <div className="flex justify-between text-green-700"><dt>Discount On MRP</dt><dd>−{INR(o.mrp_total! - o.subtotal)}</dd></div>
                </>
              )}
              <div className="flex justify-between"><dt className="text-[#5F6878]">Subtotal</dt><dd>{INR(o.subtotal)}</dd></div>
              {o.discount > 0 && <div className="flex justify-between text-green-700"><dt>Discount{o.discount_label ? ` (${o.discount_label})` : ""}</dt><dd>−{INR(o.discount)}</dd></div>}
              {!!o.coupon_discount && <div className="flex justify-between text-green-700"><dt>Coupon{o.coupon_code ? ` (${o.coupon_code})` : ""}</dt><dd>−{INR(o.coupon_discount)}</dd></div>}
              <div className="flex justify-between"><dt className="text-[#5F6878]">Delivery</dt><dd>{o.shipping_fee ? INR(o.shipping_fee) : "Free"}</dd></div>
              {o.cod_fee > 0 && <div className="flex justify-between"><dt className="text-[#5F6878]">Cash On Delivery Fee</dt><dd>{INR(o.cod_fee)}</dd></div>}
              <div className="flex justify-between border-t border-[#EEF2F7] pt-2 text-base font-bold text-[#0E1A33]"><dt>Total</dt><dd>{INR(o.total)}</dd></div>
            </dl>
          </section>
        </div>

        <div className="space-y-4">
          <section className={`${card} space-y-4 p-5`} aria-label="Delivery and payment">
            <div className="flex gap-3">
              <MapPin className="mt-0.5 h-[18px] w-[18px] shrink-0 text-[#5F6878]" aria-hidden="true" />
              <div className="text-sm">
                <h2 className="font-display text-sm font-bold text-[#0E1A33]">Delivery Address</h2>
                <p className="mt-1 text-[#3A4456]">{o.address.name} · {o.address.phone}<br />{streetLine(o.address)}<br />{o.address.city}, {o.address.state} {o.address.pincode}</p>
              </div>
            </div>
            <div className="flex gap-3 border-t border-[#EEF2F7] pt-4">
              <Wallet className="mt-0.5 h-[18px] w-[18px] shrink-0 text-[#5F6878]" aria-hidden="true" />
              <div className="text-sm">
                <h2 className="font-display text-sm font-bold text-[#0E1A33]">Payment</h2>
                <p className="mt-1 text-[#3A4456]">{o.payment.method === "cod" ? "Cash On Delivery" : "Online"} · {PAYMENT_LABEL[o.payment.status] ?? o.payment.status}</p>
              </div>
            </div>
          </section>

          <div className="flex flex-wrap gap-2">
            {o.has_invoice ? <button type="button" onClick={download} disabled={downloading} className={btn("primary", "md")}><Download className="h-4 w-4" />{downloading ? "Preparing" : `Download Bill${o.invoice ? ` (${o.invoice.number})` : ""}`}</button> : !["cancelled", "returned"].includes(o.status) && <p className="flex min-h-11 items-center rounded-xl bg-[#F7FAFF] px-4 text-sm text-[#5F6878]">Your bill is available once the order is delivered.</p>}
            <button type="button" onClick={buyAgain} className={btn("outline", "md")}><RotateCcw className="h-4 w-4" />Buy Again</button>
            {(o.status === "packed" || o.status === "shipped") && (
              <a href={`https://wa.me/${import.meta.env.VITE_WHATSAPP_NUMBER || "918962288774"}?text=${encodeURIComponent(`Hi Blussit, I want to cancel order ${o.order_no}.`)}`} target="_blank" rel="noopener noreferrer" className="flex min-h-11 items-center rounded-xl bg-[#F7FAFF] px-4 text-sm font-semibold text-[#0E1A33]">
                Order Is {o.status === "packed" ? "Packed" : "Shipped"} — Contact Us To Cancel
              </a>
            )}
            {canCancel && <button type="button" disabled={cancel.isPending} onClick={async () => (await confirm({ title: "Cancel this order?", message: cancelMessage, confirmLabel: "Cancel Order", cancelLabel: "Keep Order", tone: "danger" })) && cancel.mutate()} className={btn("danger", "md")}>Cancel Order</button>}
          </div>

          <OrderHelp o={o} />
        </div>
      </div>
      <CartDrawer />
    </div>
  );
}
