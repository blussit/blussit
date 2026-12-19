import { useEffect, useState } from "react";
import { streetLine } from "../../../lib/shopAddress";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Copy, Download, ExternalLink, LifeBuoy, Printer, Search } from "lucide-react";
import { Badge, Button, DataTable, Input, Modal, Select } from "../../../components/ui";
import { SegmentedTabs } from "../../../components/ui/SegmentedTabs";
import { getErrorMessage } from "../../../lib/api-client";
import { useConfirm } from "../../../context/ConfirmContext";
import { useAuth } from "../../../context/AuthContext";
import { useToast } from "../../../context/ToastContext";
import { Thumb } from "../../../components/admin/shop/Thumb";
import { saveBlob, shopApi } from "../../../api/shop";
import { asUtcInstant } from "../../../lib/date";
import { printPackingSlip } from "./packingSlip";
import { shopAdminApi, type OrderStatus, type ShopOrder } from "../../../api/shopAdmin";
import type { OrderHelp } from "../../../api/shop";
import { ShipmentDialog, type ShipmentValues } from "../../../components/admin/shop/ShipmentDialog";
import { CourierPanel } from "../../../components/admin/shop/CourierPanel";
import { CourierToolbar } from "../../../components/admin/shop/CourierToolbar";

const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;
/** "10 Dec, 3:30 PM" in IST. The server sends some times without a zone (that means UTC), so read those as UTC. */
const when = (iso: string) => {
  const d = new Date(asUtcInstant(iso));
  const opts = { timeZone: "Asia/Kolkata" } as const;
  return `${d.toLocaleDateString("en-IN", { day: "numeric", month: "short", ...opts })}, ${d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", hour12: true, ...opts })}`;
};
const TONE: Record<OrderStatus, "warning" | "info" | "primary" | "success" | "neutral" | "error"> = { pending_payment: "warning", confirmed: "info", packed: "primary", shipped: "primary", delivered: "success", cancelled: "neutral", returned: "error" };
const STATUS_LABEL: Record<string, string> = { pending_payment: "Waiting For Payment", confirmed: "Confirmed", packed: "Packed", shipped: "Shipped", delivered: "Delivered", cancelled: "Cancelled", returned: "Returned" };
const PAY_LABEL: Record<string, string> = { pending: "Awaiting Payment", paid: "Paid", cod_pending: "Cash On Delivery", cod_collected: "Cash Collected", refunded: "Refunded" };
const NEXT: Partial<Record<OrderStatus, { status: string; label: string }[]>> = {
  confirmed: [{ status: "packed", label: "Mark Packed" }, { status: "shipped", label: "Mark Shipped" }],
  packed: [{ status: "shipped", label: "Mark Shipped" }],
  shipped: [{ status: "delivered", label: "Mark Delivered" }, { status: "returned", label: "Mark Returned" }],
  delivered: [{ status: "returned", label: "Mark Returned" }],
};

/** The courier's word on an order, for the list: where the parcel is, or what is stuck. */
const courierLine = (o: ShopOrder) => {
  const b = o.courier_booking;
  if (!b || b.state === "cancelled") return null;
  if (b.state === "booked") return `Delhivery: ${b.status || "Booked"}`;
  return { queued: "Delhivery: Booking Soon", booking: "Delhivery: Booking", failed: "Delhivery: Booking Failed", cancel_queued: "Delhivery: Cancelling", cancel_failed: "Delhivery: Not Cancelled" }[b.state];
};

/** "2026-12-14" as "14 Dec 2026" (a plain calendar day, never shifted by time zones). */
const dayOnly = (d: string) => new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });

/** One customer question with the team's reply; an open one gets a reply box. */
function HelpItem({ orderId, h, onDone }: { orderId: string; h: OrderHelp; onDone: () => void }) {
  const [text, setText] = useState("");
  const [err, setErr] = useState("");
  const send = useMutation({ mutationFn: (b: { message: string; resolve: boolean }) => shopAdminApi.replyToHelp(orderId, h.id, b), onSuccess: () => { setText(""); setErr(""); onDone(); }, onError: (e) => setErr(getErrorMessage(e)) });
  const msg = text.trim();
  const busy = (resolve: boolean, empty = false) => send.isPending && send.variables?.resolve === resolve && (send.variables?.message === "") === empty;
  return (
    <li className="space-y-2 rounded-xl border border-[#E4E9F1] p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <b>{h.topic_label}</b>
        <Badge tone={h.status === "open" ? "warning" : "success"}>{h.status === "open" ? "Open" : "Resolved"}</Badge>
        <span className="text-xs text-gray-500">{when(h.at)}</span>
      </div>
      <p className="whitespace-pre-wrap break-words rounded-lg bg-gray-50 px-3 py-2">{h.message}</p>
      {h.reply && <p className="whitespace-pre-wrap break-words rounded-lg bg-[#EEF6FF] px-3 py-2"><span className="block text-xs text-gray-500">Our reply{h.replied_at ? ` · ${when(h.replied_at)}` : ""}</span>{h.reply}</p>}
      {h.status === "open" && (
        <div className="space-y-2">
          <textarea aria-label={`Reply to ${h.topic_label}`} rows={3} maxLength={600} value={text} onChange={(e) => setText(e.target.value)} placeholder="Write a reply. The customer sees it on their order." className="w-full rounded-xl border border-[#D5DDEA] px-3 py-2.5 text-sm outline-none focus:border-[var(--color-primary)]" />
          {err && <p className="text-sm text-[var(--color-error)]" role="alert">{err}</p>}
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={!msg || send.isPending} isLoading={busy(true)} onClick={() => send.mutate({ message: msg, resolve: true })}>Reply And Resolve</Button>
            <Button size="sm" variant="outline" disabled={!msg || send.isPending} isLoading={busy(false)} onClick={() => send.mutate({ message: msg, resolve: false })}>Reply Only</Button>
            <Button size="sm" variant="ghost" disabled={send.isPending} isLoading={busy(true, true)} onClick={() => send.mutate({ message: "", resolve: true })}>Mark Resolved</Button>
          </div>
        </div>
      )}
    </li>
  );
}

function Detail({ id, onClose }: { id: string; onClose: () => void }) {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const { user } = useAuth();
  const { data: o } = useQuery({ queryKey: ["shop-order", id], queryFn: () => shopAdminApi.order(id), refetchInterval: (q) => (["queued", "booking"].includes(q.state.data?.courier_booking?.state ?? "") ? 8000 : false) });
  const [err, setErr] = useState("");
  const [note, setNote] = useState("");
  const [restock, setRestock] = useState(true);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [ship, setShip] = useState<"ship" | "edit" | null>(null);
  const toast = useToast();
  const copy = (t: string) => navigator.clipboard?.writeText(t).then(() => toast.push({ tone: "success", title: "Copied" }), () => toast.push({ tone: "warning", title: "Could Not Copy" }));
  const addNote = useMutation({ mutationFn: () => shopAdminApi.addOrderNote(id, text.trim()), onSuccess: () => { setText(""); done(); }, onError: (e) => setErr(getErrorMessage(e)) });
  const bill = async () => {
    setBusy(true);
    try { const { blob, filename } = await shopAdminApi.orderInvoice(id); saveBlob(blob, filename); } catch (e) { setErr(getErrorMessage(e)); } finally { setBusy(false); }
  };
  const done = () => { qc.invalidateQueries({ queryKey: ["shop-order", id] }); qc.invalidateQueries({ queryKey: ["shop-orders"] }); qc.invalidateQueries({ queryKey: ["shop-sales"] }); qc.invalidateQueries({ queryKey: ["shop-summary"] }); qc.invalidateQueries({ queryKey: ["shop-courier"] }); setErr(""); };
  const move = useMutation({ mutationFn: (status: string) => shopAdminApi.setOrderStatus(id, { status, note: note.trim(), restock: status === "returned" ? restock : false }), onSuccess: () => { setNote(""); done(); }, onError: (e) => setErr(getErrorMessage(e)) });
  const moveToShipped = (v: ShipmentValues) => shopAdminApi.setOrderStatus(id, { status: "shipped", note: v.note, courier: v.courier, tracking_no: v.tracking_no, tracking_url: v.tracking_url, ...(v.expected_delivery ? { expected_delivery: v.expected_delivery } : {}) }).then(() => { setShip(null); setNote(""); done(); });
  const saveShipment = (v: ShipmentValues) => shopAdminApi.setShipment(id, { courier: v.courier, tracking_no: v.tracking_no, tracking_url: v.tracking_url, expected_delivery: v.expected_delivery || null }).then(() => { setShip(null); done(); });
  const [feeOpen, setFeeOpen] = useState<null | { reason: string }>(null);
  const [fee, setFee] = useState("");
  const { data: shopCfg } = useQuery({ queryKey: ["shop-settings"], queryFn: shopApi.settings, staleTime: 5 * 60_000 });
  const cancel = useMutation({ mutationFn: (v: { reason: string; fee?: number }) => shopAdminApi.cancelOrder(id, v.reason, v.fee), onSuccess: () => { setFeeOpen(null); setFee(""); done(); }, onError: (e) => setErr(getErrorMessage(e)) });
  const returnStock = useMutation({ mutationFn: () => shopAdminApi.returnStock(id), onSuccess: done, onError: (e) => setErr(getErrorMessage(e)) });
  const refund = useMutation({ mutationFn: () => shopAdminApi.refundOrder(id), onSuccess: done, onError: (e) => setErr(getErrorMessage(e)) });
  return (
    <Modal open onClose={onClose} title={o ? `Order ${o.order_no}` : "Order"} maxWidth="max-w-2xl">
      {!o ? <p className="py-8 text-center text-sm text-gray-500">Loading</p> : (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={TONE[o.status]}>{o.status_label}</Badge>
            <Badge tone={o.payment.status === "paid" || o.payment.status === "cod_collected" ? "success" : "neutral"}>{o.payment.method === "cod" ? "COD" : "Online"}: {PAY_LABEL[o.payment.status] ?? o.payment.status}</Badge>
            <span className="text-xs text-gray-500">Placed {when(o.created_at)}</span>
            <span className="ml-auto flex gap-2">
              <Button size="sm" variant="outline" onClick={() => !printPackingSlip(o) && toast.push({ tone: "warning", title: "Allow Pop-Ups To Print" })}><Printer className="mr-1.5 h-3.5 w-3.5" />Packing Slip</Button>
              {o.has_invoice && <Button size="sm" variant="outline" isLoading={busy} onClick={bill}><Download className="mr-1.5 h-3.5 w-3.5" />Bill</Button>}
            </span>
          </div>
          {o.needs_attention && !(o.courier_booking?.state === "failed" && o.needs_attention.startsWith("Courier booking failed")) && <p className="flex items-start gap-2 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800"><AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />{o.needs_attention}</p>}
          {o.needs_rto && <p className="flex items-start gap-2 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800"><AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />Return To Origin Needed — the parcel is already with the courier. When it is back, use Return Stock.</p>}
          {!!o.help?.length && (
            <section>
              <h3 className="mb-2 flex items-center gap-1.5 text-sm font-bold"><LifeBuoy className="h-4 w-4" />Help Requests{(o.help_open ?? 0) > 0 && <Badge tone="warning">{`${o.help_open} Open`}</Badge>}</h3>
              <ul className="space-y-2">{o.help.map((h) => <HelpItem key={h.id} orderId={id} h={h} onDone={done} />)}</ul>
            </section>
          )}
          {(o.shipment || ["confirmed", "packed", "shipped"].includes(o.status)) && (
            <section>
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-bold">Delivery</h3>
                {["confirmed", "packed", "shipped"].includes(o.status) && o.courier_booking?.state !== "booked" && <Button size="sm" variant="outline" onClick={() => setShip("edit")}>Edit Delivery Details</Button>}
              </div>
              <div className="mb-3 empty:hidden"><CourierPanel order={o} onDone={done} /></div>
              {(() => {
                const s = o.shipment;
                const shippedAt = s?.shipped_at ?? o.timeline.find((e) => e.status === "shipped")?.at;
                if (!s || (!s.courier && !s.tracking_no && !s.tracking_url && !s.expected_delivery && !shippedAt)) return o.courier_booking ? null : <p className="text-sm text-[var(--color-text-secondary)]">No delivery details yet.</p>;
                return (
                  <dl className="grid grid-cols-[8.5rem_1fr] items-center gap-x-3 gap-y-1.5 rounded-xl border border-[#E4E9F1] p-3 text-sm">
                    <dt className="text-gray-500">Courier</dt><dd>{s.courier || "Not Given"}</dd>
                    <dt className="text-gray-500">Tracking Number</dt>
                    <dd className="flex min-w-0 items-center gap-1.5">{s.tracking_no ? <><span className="break-all font-mono-num">{s.tracking_no}</span><button type="button" aria-label="Copy Tracking Number" title="Copy" onClick={() => copy(s.tracking_no)} className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[#D5DDEA] hover:bg-gray-50"><Copy className="h-3.5 w-3.5" /></button></> : "Not Given"}</dd>
                    <dt className="text-gray-500">Tracking Link</dt>
                    <dd className="min-w-0">{s.tracking_url ? <a href={s.tracking_url} target="_blank" rel="noopener noreferrer" className="inline-flex max-w-full items-center gap-1 font-semibold text-[var(--color-primary)] hover:underline"><span className="truncate">{s.tracking_url}</span><ExternalLink className="h-3.5 w-3.5 shrink-0" /></a> : "Not Given"}</dd>
                    <dt className="text-gray-500">Expected Delivery</dt><dd>{s.expected_delivery ? dayOnly(s.expected_delivery) : "Not Given"}</dd>
                    {shippedAt && <><dt className="text-gray-500">Shipped</dt><dd>{when(shippedAt)}</dd></>}
                  </dl>
                );
              })()}
            </section>
          )}
          <section>
            <h3 className="mb-2 text-sm font-bold">Items</h3>
            <ul className="divide-y divide-[#E4E9F1] rounded-xl border border-[#E4E9F1]">
              {o.items.map((it, i) => (
                <li key={i} className="flex items-center gap-3 p-3 text-sm">
                  <Thumb src={it.image} className="h-11 w-11" />
                  <div className="min-w-0 flex-1"><p className="truncate font-medium">{it.name}</p><p className="text-xs text-gray-500">{[it.size_label, it.kind === "combo" ? "Combo" : "", `${INR(it.unit_price)} × ${it.qty}`].filter(Boolean).join(" · ")}</p></div>
                  <b>{INR(it.line_total)}</b>
                </li>
              ))}
            </ul>
            <dl className="mt-3 space-y-1 text-sm">
              <div className="flex justify-between"><dt className="text-gray-500">Subtotal</dt><dd>{INR(o.subtotal)}</dd></div>
              {o.discount > 0 && <div className="flex justify-between"><dt className="text-gray-500">Discount{o.discount_label ? ` (${o.discount_label})` : ""}</dt><dd>−{INR(o.discount)}</dd></div>}
              {!!o.coupon_discount && <div className="flex justify-between"><dt className="text-gray-500">Coupon{o.coupon_code ? ` (${o.coupon_code})` : ""}</dt><dd>−{INR(o.coupon_discount)}</dd></div>}
              <div className="flex justify-between"><dt className="text-gray-500">Shipping</dt><dd>{o.shipping_fee ? INR(o.shipping_fee) : "Free"}</dd></div>
              {o.cod_fee > 0 && <div className="flex justify-between"><dt className="text-gray-500">COD Fee</dt><dd>{INR(o.cod_fee)}</dd></div>}
              <div className="flex justify-between border-t border-[#E4E9F1] pt-1.5 text-base font-bold"><dt>Total</dt><dd>{INR(o.total)}</dd></div>
            </dl>
          </section>
          <section>
            <h3 className="mb-1 text-sm font-bold">Deliver To</h3>
            <p className="text-sm">{o.address.name} · {[o.address.phone, o.address.alt_phone].filter(Boolean).join(", ")}<br />{streetLine(o.address)}<br />{o.address.city}, {o.address.state} {o.address.pincode}</p>
          </section>
          <section>
            <h3 className="mb-2 text-sm font-bold">Notes (Only You See These)</h3>
            {(o.admin_notes ?? []).length > 0 && (
              <ul className="mb-2 space-y-1.5 text-sm">
                {(o.admin_notes ?? []).map((n, i) => <li key={i} className="rounded-lg bg-amber-50 px-3 py-2"><span className="block text-xs text-gray-500">{when(n.at)}{n.by ? ` · ${n.by}` : ""}</span>{n.text}</li>)}
              </ul>
            )}
            <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (text.trim()) addNote.mutate(); }}>
              <Input aria-label="Add a note" placeholder="Courier, tracking number, what the customer said" value={text} onChange={(e) => setText(e.target.value)} maxLength={500} />
              <Button type="submit" variant="outline" isLoading={addNote.isPending} disabled={!text.trim()}>Add</Button>
            </form>
          </section>
          <section>
            <h3 className="mb-2 text-sm font-bold">History</h3>
            <ol className="space-y-1.5 text-sm">
              {o.timeline.map((e, i) => <li key={i} className="flex gap-2"><span className="w-32 shrink-0 text-xs text-gray-500">{when(e.at)}</span><span><b>{STATUS_LABEL[e.status] ?? e.status}</b>{e.note ? ` · ${e.note}` : ""}</span></li>)}
            </ol>
          </section>
          {err && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
          {(NEXT[o.status] || ["pending_payment", "confirmed", "packed"].includes(o.status) || o.stock_pending_return || (["returned", "cancelled"].includes(o.status) && o.payment.status === "paid")) && (
            <section className="space-y-3 border-t border-[#E4E9F1] pt-4">
              {(o.status === "shipped" || o.status === "delivered") && (
                <label className="flex cursor-pointer items-center gap-2 text-sm"><input type="checkbox" checked={restock} onChange={(e) => setRestock(e.target.checked)} /> If returned, put the units back into stock</label>
              )}
              {NEXT[o.status] && <Input aria-label="Note" placeholder="Note: courier, tracking number — or the reason when cancelling a packed or shipped order" value={note} onChange={(e) => setNote(e.target.value)} maxLength={300} />}
              <div className="flex flex-wrap gap-2">
                {(NEXT[o.status] ?? []).map((n) => <Button key={n.status} size="sm" variant={n.status === "returned" ? "outline" : "primary"} isLoading={move.isPending && move.variables === n.status} onClick={() => (n.status === "shipped" ? setShip("ship") : move.mutate(n.status))}>{n.label}</Button>)}
                {(["pending_payment", "confirmed", "packed"].includes(o.status) || (o.status === "shipped" && user?.role === "admin")) && (
                  <Button size="sm" variant="danger" onClick={async () => {
                    const late = o.status === "packed" || o.status === "shipped";
                    if (late && note.trim().length < 3) { setErr("Type the reason for cancelling in the note box first."); return; }
                    const reason = late ? note.trim() : "Cancelled by Blussit";
                    if (o.payment.method === "online" && o.payment.status === "paid" && user?.role === "admin") { setFee(""); setErr(""); setFeeOpen({ reason }); return; }
                    const ok = await confirm({ title: "Cancel this order?", message: o.status === "shipped" ? "The parcel is already on the road. Stock only goes back once you press Return Stock after it is back." : o.payment.status === "paid" ? "The stock goes back and the customer is refunded the full amount." : "The stock goes back.", confirmLabel: "Cancel Order", tone: "danger" });
                    if (ok) cancel.mutate({ reason });
                  }}>Cancel Order</Button>
                )}
                {o.stock_pending_return && <Button size="sm" variant="outline" isLoading={returnStock.isPending} onClick={async () => (await confirm({ title: "Parcel is back?", message: "The items go back into stock. This can only be done once.", confirmLabel: "Return Stock" })) && returnStock.mutate()}>Return Stock</Button>}
                {["returned", "cancelled"].includes(o.status) && o.payment.status === "paid" && <Button size="sm" isLoading={refund.isPending} onClick={async () => (await confirm({ title: `Refund ${INR(o.total)}?`, message: "The full amount goes back to the customer's payment method.", confirmLabel: "Refund" })) && refund.mutate()}>Refund {INR(o.total)}</Button>}
              </div>
            </section>
          )}
        </div>
      )}
      {feeOpen && o && (() => {
        const paid = Math.round(o.total);
        const n = fee.trim() === "" ? 0 : Number(fee);
        const bad = !Number.isInteger(n) || n < 0 || n > paid;
        const standard = Math.min(Math.round(shopCfg?.cancel_fee ?? 100), paid);
        return (
          <Modal open onClose={() => setFeeOpen(null)} title="Cancel And Refund" maxWidth="max-w-md">
            <div className="space-y-4">
              <p className="text-sm text-[var(--color-text-secondary)]">The customer paid {INR(paid)} online. Choose what Blussit keeps; the rest goes back to their payment method.{o.status === "shipped" ? " The parcel is on the road: stock returns only when you press Return Stock." : ""}</p>
              <Input label="Cancellation Fee (₹)" inputMode="numeric" placeholder="0" value={fee} onChange={(e) => setFee(e.target.value.replace(/[^\d]/g, ""))} error={bad ? `Enter 0 to ${paid}` : undefined} />
              <div className="flex flex-wrap items-center gap-2">
                <Button size="sm" variant="outline" onClick={() => setFee(String(standard))}>Apply Standard {INR(standard)}</Button>
                <Button size="sm" variant="outline" onClick={() => setFee("")}>No Fee</Button>
              </div>
              <p className="rounded-lg bg-[#F7FAFF] px-3 py-2 text-sm font-semibold text-[#0E1A33]">{bad ? "—" : `Refund ${INR(paid - n)} · Blussit Keeps ${INR(n)}`}</p>
              <div className="flex justify-end gap-2">
                <Button variant="outline" onClick={() => setFeeOpen(null)}>Keep Order</Button>
                <Button variant="danger" disabled={bad} isLoading={cancel.isPending} onClick={() => cancel.mutate({ reason: feeOpen.reason, fee: n })}>Cancel Order</Button>
              </div>
            </div>
          </Modal>
        );
      })()}
      {o && ship && <ShipmentDialog mode={ship} initial={o.shipment} initialNote={note} onSubmit={ship === "ship" ? moveToShipped : saveShipment} onClose={() => setShip(null)} />}
    </Modal>
  );
}

type Tab = "all" | "needs_attention" | "help" | OrderStatus;

const STATUS_TABS: readonly { key: string; label: string }[] = [{ key: "all", label: "All" }, { key: "confirmed", label: "To Pack" }, { key: "packed", label: "Packed" }, { key: "shipped", label: "Shipped" }, { key: "delivered", label: "Delivered" }, { key: "pending_payment", label: "Unpaid" }, { key: "cancelled", label: "Cancelled" }, { key: "returned", label: "Returned" }, { key: "needs_attention", label: "Needs Attention" }, { key: "help", label: "Help Requests" }];

export default function AdminShopOrdersPage() {
  const [params, setParams] = useSearchParams();
  const tab = (params.get("status") ?? "all") as Tab;
  const [q, setQ] = useState("");
  const [dq, setDq] = useState("");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => { const t = setTimeout(() => { setDq(q); setPage(1); }, 300); return () => clearTimeout(t); }, [q]);
  const list = useQuery({ queryKey: ["shop-orders", tab, dq, page], queryFn: () => shopAdminApi.orders({ status: tab === "all" ? "" : tab, q: dq, page, page_size: 15 }), placeholderData: (p) => p, refetchInterval: 30000 });
  const meta = (list.data as { meta?: { total_pages?: number; total?: number } } | undefined)?.meta;
  const toast = useToast();
  const [exporting, setExporting] = useState(false);
  const pickTab = (v: string) => { setParams(v === "all" ? {} : { status: v }, { replace: true }); setPage(1); };
  const exportCsv = async () => {
    setExporting(true);
    try { saveBlob(await shopAdminApi.exportOrders({ status: tab === "all" ? "" : tab, q: dq }), `blussit-orders-${new Date().toLocaleDateString("en-CA")}.csv`); } catch (e) { toast.push({ tone: "error", title: getErrorMessage(e) }); } finally { setExporting(false); }
  };
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Orders</h1>
          <p className="text-sm text-[var(--color-text-secondary)]">Pack, ship and deliver what customers ordered. Cancelling or returning puts the stock back.</p>
        </div>
        <Button variant="outline" isLoading={exporting} onClick={exportCsv}><Download className="mr-1.5 h-4 w-4" />Export CSV</Button>
      </div>
      <CourierToolbar />
      {/* Ten statuses: a dropdown on a phone, tabs where there's room. */}
      <Select aria-label="Order status" wrapperClassName="w-full sm:hidden" value={tab} onChange={(e) => pickTab(e.target.value)}>
        {STATUS_TABS.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}
      </Select>
      <div className="hidden sm:block">
        <SegmentedTabs label="Order status" value={tab} onChange={pickTab} tabs={STATUS_TABS} />
      </div>
      <div className="relative max-w-md">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400" aria-hidden="true" />
        <Input aria-label="Search orders" placeholder="Order number, name or phone" value={q} onChange={(e) => setQ(e.target.value)} className="pl-9" />
      </div>
      <DataTable<ShopOrder>
        data={list.data?.data ?? []}
        isLoading={list.isLoading}
        error={list.error}
        onRetry={list.refetch}
        onRowClick={(o) => setOpen(o.id)}
        emptyTitle={dq || tab !== "all" ? "No Orders Match" : "No Orders Yet"}
        emptyDescription={dq || tab !== "all" ? "Try another status or search." : "Orders show up the moment a customer places one."}
        mobileCard={(o) => (
          <div className="space-y-1.5 text-sm">
            <div className="flex items-start justify-between gap-2"><div><p className="font-semibold">{o.order_no}</p><p className="text-xs text-gray-500">{when(o.created_at)}</p></div><b>{INR(o.total)}</b></div>
            <p>{o.address.name} · <span className="text-gray-500">{o.address.phone}</span></p>
            <p className="line-clamp-2 text-gray-600">{o.items.map((i) => `${i.qty > 1 ? `${i.qty} × ` : ""}${i.name}`).join(", ")}</p>
            <div className="flex flex-wrap items-center gap-2 pt-0.5"><Badge tone={TONE[o.status]}>{o.status_label}</Badge><span className="text-xs text-gray-500">{o.payment.method === "cod" ? "COD" : "Online"} · {PAY_LABEL[o.payment.status] ?? o.payment.status}</span>{o.needs_attention && <AlertTriangle className="h-4 w-4 text-amber-600" aria-label="Needs attention" />}{(o.help_open ?? 0) > 0 && <Badge tone="warning">Help</Badge>}</div>
            {courierLine(o) && <p className="text-xs text-gray-500">{courierLine(o)}</p>}
          </div>
        )}
        columns={[
          { header: "Order", accessor: (o) => <div><p className="font-medium">{o.order_no}</p><p className="text-xs text-gray-500">{when(o.created_at)}</p></div> },
          { header: "Customer", accessor: (o) => <div><p>{o.address.name}</p><p className="text-xs text-gray-500">{o.address.phone} · {o.address.city}</p></div> },
          { header: "Items", accessor: (o) => <span className="text-sm">{o.items.map((i) => `${i.qty > 1 ? `${i.qty} × ` : ""}${i.name}`).join(", ")}</span> },
          { header: "Total", accessor: (o) => <b className="font-mono-num">{INR(o.total)}</b> },
          { header: "Payment", accessor: (o) => <span className="text-xs">{o.payment.method === "cod" ? "COD" : "Online"} · {PAY_LABEL[o.payment.status] ?? o.payment.status}</span> },
          { header: "Status", accessor: (o) => <span className="flex items-center gap-1.5"><Badge tone={TONE[o.status]}>{o.status_label}</Badge>{o.needs_attention && <AlertTriangle className="h-4 w-4 text-amber-600" aria-label="Needs attention" />}{(o.help_open ?? 0) > 0 && <Badge tone="warning">Help</Badge>}</span> },
          { header: "Courier", accessor: (o) => <span className="text-xs text-gray-600">{courierLine(o)?.replace("Delhivery: ", "") ?? ""}</span> },
        ]}
      />
      {(meta?.total_pages ?? 1) > 1 && (
        <div className="flex items-center justify-between text-sm">
          <span className="text-[var(--color-text-secondary)]">{meta?.total} orders</span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
            <Button variant="outline" size="sm" disabled={page >= (meta?.total_pages ?? 1)} onClick={() => setPage(page + 1)}>Next</Button>
          </div>
        </div>
      )}
      {open && <Detail key={open} id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
