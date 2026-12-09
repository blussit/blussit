import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Download, Printer, Search } from "lucide-react";
import { Badge, Button, DataTable, Input, Modal } from "../../../components/ui";
import { SegmentedTabs } from "../../../components/ui/SegmentedTabs";
import { getErrorMessage } from "../../../lib/api-client";
import { useConfirm } from "../../../context/ConfirmContext";
import { useToast } from "../../../context/ToastContext";
import { saveBlob } from "../../../api/shop";
import { printPackingSlip } from "./packingSlip";
import { shopAdminApi, type OrderStatus, type ShopOrder } from "../../../api/shopAdmin";

const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;
const when = (iso: string) => new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", hour12: true });
const TONE: Record<OrderStatus, "warning" | "info" | "primary" | "success" | "neutral" | "error"> = { pending_payment: "warning", confirmed: "info", packed: "primary", shipped: "primary", delivered: "success", cancelled: "neutral", returned: "error" };
const STATUS_LABEL: Record<string, string> = { pending_payment: "Waiting For Payment", confirmed: "Confirmed", packed: "Packed", shipped: "Shipped", delivered: "Delivered", cancelled: "Cancelled", returned: "Returned" };
const PAY_LABEL: Record<string, string> = { pending: "Awaiting Payment", paid: "Paid", cod_pending: "Cash On Delivery", cod_collected: "Cash Collected", refunded: "Refunded" };
const NEXT: Partial<Record<OrderStatus, { status: string; label: string }[]>> = {
  confirmed: [{ status: "packed", label: "Mark Packed" }, { status: "shipped", label: "Mark Shipped" }],
  packed: [{ status: "shipped", label: "Mark Shipped" }],
  shipped: [{ status: "delivered", label: "Mark Delivered" }, { status: "returned", label: "Mark Returned" }],
  delivered: [{ status: "returned", label: "Mark Returned" }],
};

function Detail({ id, onClose }: { id: string; onClose: () => void }) {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const { data: o } = useQuery({ queryKey: ["shop-order", id], queryFn: () => shopAdminApi.order(id) });
  const [err, setErr] = useState("");
  const [note, setNote] = useState("");
  const [restock, setRestock] = useState(true);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const addNote = useMutation({ mutationFn: () => shopAdminApi.addOrderNote(id, text.trim()), onSuccess: () => { setText(""); done(); }, onError: (e) => setErr(getErrorMessage(e)) });
  const bill = async () => {
    setBusy(true);
    try { const { blob, filename } = await shopAdminApi.orderInvoice(id); saveBlob(blob, filename); } catch (e) { setErr(getErrorMessage(e)); } finally { setBusy(false); }
  };
  const done = () => { qc.invalidateQueries({ queryKey: ["shop-order", id] }); qc.invalidateQueries({ queryKey: ["shop-orders"] }); qc.invalidateQueries({ queryKey: ["shop-sales"] }); qc.invalidateQueries({ queryKey: ["shop-summary"] }); setErr(""); };
  const move = useMutation({ mutationFn: (status: string) => shopAdminApi.setOrderStatus(id, { status, note: note.trim(), restock: status === "returned" ? restock : false }), onSuccess: () => { setNote(""); done(); }, onError: (e) => setErr(getErrorMessage(e)) });
  const cancel = useMutation({ mutationFn: (reason: string) => shopAdminApi.cancelOrder(id, reason), onSuccess: done, onError: (e) => setErr(getErrorMessage(e)) });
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
          {o.needs_attention && <p className="flex items-start gap-2 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800"><AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />{o.needs_attention}</p>}
          <section>
            <h3 className="mb-2 text-sm font-bold">Items</h3>
            <ul className="divide-y divide-[#E4E9F1] rounded-xl border border-[#E4E9F1]">
              {o.items.map((it, i) => (
                <li key={i} className="flex items-center gap-3 p-3 text-sm">
                  {it.image ? <img src={it.image} alt="" className="h-11 w-11 rounded-lg object-cover" /> : <span className="h-11 w-11 rounded-lg bg-gray-100" />}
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
            <p className="text-sm">{o.address.name} · {o.address.phone}<br />{o.address.line1}{o.address.landmark ? `, ${o.address.landmark}` : ""}<br />{o.address.city}, {o.address.state} {o.address.pincode}</p>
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
          {(NEXT[o.status] || ["pending_payment", "confirmed", "packed"].includes(o.status) || (["returned", "cancelled"].includes(o.status) && o.payment.status === "paid")) && (
            <section className="space-y-3 border-t border-[#E4E9F1] pt-4">
              {(o.status === "shipped" || o.status === "delivered") && (
                <label className="flex cursor-pointer items-center gap-2 text-sm"><input type="checkbox" checked={restock} onChange={(e) => setRestock(e.target.checked)} /> If returned, put the units back into stock</label>
              )}
              {NEXT[o.status] && <Input aria-label="Note" placeholder="Note (optional): courier, tracking number, reason" value={note} onChange={(e) => setNote(e.target.value)} maxLength={300} />}
              <div className="flex flex-wrap gap-2">
                {(NEXT[o.status] ?? []).map((n) => <Button key={n.status} size="sm" variant={n.status === "returned" ? "outline" : "primary"} isLoading={move.isPending && move.variables === n.status} onClick={() => move.mutate(n.status)}>{n.label}</Button>)}
                {["pending_payment", "confirmed", "packed"].includes(o.status) && (
                  <Button size="sm" variant="danger" onClick={async () => (await confirm({ title: "Cancel this order?", message: o.payment.status === "paid" ? "The stock goes back and the customer is refunded the full amount." : "The stock goes back.", confirmLabel: "Cancel Order", tone: "danger" })) && cancel.mutate("Cancelled by Blussit")}>Cancel Order</Button>
                )}
                {["returned", "cancelled"].includes(o.status) && o.payment.status === "paid" && <Button size="sm" isLoading={refund.isPending} onClick={async () => (await confirm({ title: `Refund ${INR(o.total)}?`, message: "The full amount goes back to the customer's payment method.", confirmLabel: "Refund" })) && refund.mutate()}>Refund {INR(o.total)}</Button>}
              </div>
            </section>
          )}
        </div>
      )}
    </Modal>
  );
}

type Tab = "all" | "needs_attention" | OrderStatus;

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
      <div className="overflow-x-auto">
        <SegmentedTabs label="Order status" value={tab} onChange={(v) => { setParams(v === "all" ? {} : { status: v }, { replace: true }); setPage(1); }} tabs={[{ key: "all", label: "All" }, { key: "confirmed", label: "To Pack" }, { key: "packed", label: "Packed" }, { key: "shipped", label: "Shipped" }, { key: "delivered", label: "Delivered" }, { key: "pending_payment", label: "Unpaid" }, { key: "cancelled", label: "Cancelled" }, { key: "returned", label: "Returned" }, { key: "needs_attention", label: "Needs Attention" }] as const} />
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
            <div className="flex flex-wrap items-center gap-2 pt-0.5"><Badge tone={TONE[o.status]}>{o.status_label}</Badge><span className="text-xs text-gray-500">{o.payment.method === "cod" ? "COD" : "Online"} · {PAY_LABEL[o.payment.status] ?? o.payment.status}</span>{o.needs_attention && <AlertTriangle className="h-4 w-4 text-amber-600" aria-label="Needs attention" />}</div>
          </div>
        )}
        columns={[
          { header: "Order", accessor: (o) => <div><p className="font-medium">{o.order_no}</p><p className="text-xs text-gray-500">{when(o.created_at)}</p></div> },
          { header: "Customer", accessor: (o) => <div><p>{o.address.name}</p><p className="text-xs text-gray-500">{o.address.phone} · {o.address.city}</p></div> },
          { header: "Items", accessor: (o) => <span className="text-sm">{o.items.map((i) => `${i.qty > 1 ? `${i.qty} × ` : ""}${i.name}`).join(", ")}</span> },
          { header: "Total", accessor: (o) => <b className="font-mono-num">{INR(o.total)}</b> },
          { header: "Payment", accessor: (o) => <span className="text-xs">{o.payment.method === "cod" ? "COD" : "Online"} · {PAY_LABEL[o.payment.status] ?? o.payment.status}</span> },
          { header: "Status", accessor: (o) => <span className="flex items-center gap-1.5"><Badge tone={TONE[o.status]}>{o.status_label}</Badge>{o.needs_attention && <AlertTriangle className="h-4 w-4 text-amber-600" aria-label="Needs attention" />}</span> },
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
