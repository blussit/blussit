import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Circle, Download, RotateCcw, Star } from "lucide-react";
import { ErrorState, Spinner } from "../../components/ui";
import { card, PageHeader } from "../../components/customer/ui";
import { ShopProductArt } from "../../components/shop/ShopProductArt";
import { CartDrawer } from "../../components/shop/CartDrawer";
import { useCart } from "../../context/CartContext";
import { useConfirm } from "../../context/ConfirmContext";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { saveBlob, shopApi } from "../../api/shop";
import { ORDER_TONE } from "./ShopOrdersPage";

const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;
const when = (iso: string) => new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", hour12: true });
const STEPS = ["confirmed", "packed", "shipped", "delivered"];
const PAY: Record<string, string> = { pending: "Waiting for payment", paid: "Paid online", cod_pending: "Pay cash on delivery", cod_collected: "Cash paid", refunded: "Refunded" };

/** One order: progress, items, address, payment, the bill to download, cancel (before it ships), buy again, and review links once delivered. */
export default function ShopOrderDetailPage() {
  const { id = "" } = useParams();
  const [params] = useSearchParams();
  const qc = useQueryClient();
  const confirm = useConfirm();
  const toast = useToast();
  const cart = useCart();
  const [downloading, setDownloading] = useState(false);
  const { data: o, isLoading, error, refetch } = useQuery({ queryKey: ["shop-my-order", id], queryFn: () => shopApi.order(id), refetchInterval: (q) => (q.state.data?.status === "pending_payment" ? 5000 : 30_000) });
  const cancel = useMutation({
    mutationFn: () => shopApi.cancelOrder(id, "Cancelled by customer"),
    onSuccess: (r) => { qc.setQueryData(["shop-my-order", id], r); qc.invalidateQueries({ queryKey: ["shop-my-orders"] }); toast.push({ tone: "success", title: "Order cancelled", message: r.payment.status === "refunded" ? "Your refund is on its way." : undefined }); },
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
  if (isLoading) return <Spinner />;
  if (error || !o) return <ErrorState message="Couldn't load this order." onRetry={() => void refetch()} />;

  const reached = new Set(o.timeline.map((t) => t.status));
  const canCancel = o.status === "pending_payment" || o.status === "confirmed";
  const buyAgain = () => {
    o.items.forEach((i) => cart.add(i.id, i.qty, i.kind));
    cart.setOpen(true);
  };
  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <PageHeader back="/app/shop/orders" title={o.order_no} subtitle={`Placed ${when(o.created_at)}`} />
      {params.get("placed") && o.status !== "pending_payment" && (
        <p className="flex items-start gap-2 rounded-2xl bg-green-50 px-4 py-3 text-sm font-semibold text-green-800" role="status"><CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />Thank you! Your order is confirmed. We will pack it soon.</p>
      )}
      {o.status === "pending_payment" && <p className="rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-800" role="status">We are confirming your payment. This page updates by itself. If money was deducted, please don't pay again.</p>}

      <section className={`${card} p-5`}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className={`rounded-full px-3 py-1 text-sm font-semibold ${ORDER_TONE[o.status] ?? "bg-gray-100"}`}>{o.status_label}</span>
          <span className="text-sm text-[#5F6878]">{PAY[o.payment.status] ?? o.payment.status}</span>
        </div>
        {!["cancelled", "returned", "pending_payment"].includes(o.status) && (
          <ol className="mt-5 grid grid-cols-4 gap-1 text-center">
            {STEPS.map((s) => {
              const on = reached.has(s);
              return (
                <li key={s} className="flex flex-col items-center gap-1.5 text-[11.5px] font-semibold" style={{ color: on ? "#0E1A33" : "#8A94A6" }}>
                  {on ? <CheckCircle2 className="h-5 w-5 text-[#16A34A]" /> : <Circle className="h-5 w-5" />}
                  {s === "confirmed" ? "Confirmed" : s === "packed" ? "Packed" : s === "shipped" ? "Shipped" : "Delivered"}
                </li>
              );
            })}
          </ol>
        )}
      </section>

      <section className={`${card} divide-y divide-[#EEF2F7]`}>
        {o.items.map((i) => (
          <div key={`${i.kind}-${i.id}`} className="flex items-center gap-3 p-4">
            <span className="flex h-14 w-12 shrink-0 items-end justify-center rounded-lg bg-[#F7F4EA] pb-1"><ShopProductArt p={{ id: i.id, name: i.name, size_label: i.size_label, images: i.image ? [i.image] : [], category: null }} className="h-12 w-auto" /></span>
            <div className="min-w-0 flex-1">
              <p className="truncate font-semibold text-[#0E1A33]">{i.name}</p>
              <p className="text-xs text-[#5F6878]">{[i.kind === "combo" ? "Combo" : "", i.size_label, `${INR(i.unit_price)} × ${i.qty}`].filter(Boolean).join(" · ")}</p>
              {o.status === "delivered" && i.kind === "product" && i.slug && <Link to={`/products/${i.slug}#reviews`} className="mt-1 inline-flex items-center gap-1 text-xs font-semibold text-[#0A66F0]"><Star className="h-3.5 w-3.5" />Write A Review</Link>}
            </div>
            <b className="text-[#0E1A33]">{INR(i.line_total)}</b>
          </div>
        ))}
        <dl className="space-y-1.5 p-4 text-sm">
          <div className="flex justify-between"><dt className="text-[#5F6878]">Subtotal</dt><dd>{INR(o.subtotal)}</dd></div>
          {o.discount > 0 && <div className="flex justify-between text-green-700"><dt>Discount{o.discount_label ? ` (${o.discount_label})` : ""}</dt><dd>−{INR(o.discount)}</dd></div>}
          {!!o.coupon_discount && <div className="flex justify-between text-green-700"><dt>Coupon{o.coupon_code ? ` (${o.coupon_code})` : ""}</dt><dd>−{INR(o.coupon_discount)}</dd></div>}
          <div className="flex justify-between"><dt className="text-[#5F6878]">Delivery</dt><dd>{o.shipping_fee ? INR(o.shipping_fee) : "Free"}</dd></div>
          {o.cod_fee > 0 && <div className="flex justify-between"><dt className="text-[#5F6878]">Cash On Delivery Fee</dt><dd>{INR(o.cod_fee)}</dd></div>}
          <div className="flex justify-between border-t border-[#EEF2F7] pt-2 text-base font-bold text-[#0E1A33]"><dt>Total</dt><dd>{INR(o.total)}</dd></div>
        </dl>
      </section>

      <section className={`${card} p-5`}>
        <h2 className="font-display text-sm font-bold text-[#0E1A33]">Delivery Address</h2>
        <p className="mt-1.5 text-sm text-[#3A4456]">{o.address.name} · {o.address.phone}<br />{o.address.line1}{o.address.landmark ? `, ${o.address.landmark}` : ""}<br />{o.address.city}, {o.address.state} {o.address.pincode}</p>
      </section>

      <div className="flex flex-wrap gap-2">
        {o.has_invoice ? <button type="button" onClick={download} disabled={downloading} className="inline-flex h-11 items-center gap-2 rounded-xl bg-[#0A66F0] px-4 text-sm font-semibold text-white disabled:opacity-60"><Download className="h-4 w-4" />{downloading ? "Preparing" : `Download Bill${o.invoice ? ` (${o.invoice.number})` : ""}`}</button> : !["cancelled", "returned"].includes(o.status) && <p className="flex h-11 items-center rounded-xl bg-[#F7FAFF] px-4 text-sm text-[#5F6878]">Your bill is available once the order is delivered.</p>}
        <button type="button" onClick={buyAgain} className="inline-flex h-11 items-center gap-2 rounded-xl border border-[#CFDCF0] bg-white px-4 text-sm font-semibold text-[#0E1A33]"><RotateCcw className="h-4 w-4" />Buy Again</button>
        {canCancel && <button type="button" disabled={cancel.isPending} onClick={async () => (await confirm({ title: "Cancel this order?", message: o.payment.status === "paid" ? "You will get a full refund to your payment method." : "Nothing has been charged.", confirmLabel: "Cancel Order", cancelLabel: "Keep Order", tone: "danger" })) && cancel.mutate()} className="inline-flex h-11 items-center rounded-xl px-4 text-sm font-semibold text-[#B42318] hover:bg-red-50">Cancel Order</button>}
      </div>
      <CartDrawer />
    </div>
  );
}
