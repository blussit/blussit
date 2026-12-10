import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Copy, Printer, RefreshCw } from "lucide-react";
import { Badge, Button, Input } from "../../ui";
import { useConfirm } from "../../../context/ConfirmContext";
import { useToast } from "../../../context/ToastContext";
import { getErrorMessage } from "../../../lib/api-client";
import { asUtcInstant } from "../../../lib/date";
import { shopAdminApi, type Parcel, type ShopOrder } from "../../../api/shopAdmin";
import { saveBlob } from "../../../api/shop";

const when = (iso: string) => new Date(asUtcInstant(iso)).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", hour12: true, timeZone: "Asia/Kolkata" });

const FIELDS: [keyof Parcel, string][] = [["weight_grams", "Weight (g)"], ["length_cm", "Length (cm)"], ["width_cm", "Width (cm)"], ["height_cm", "Height (cm)"]];

/** The box about to be sent, prefilled from the products; the admin changes it if they packed differently. */
function BookForm({ orderId, busy, onBook, onClose }: { orderId: string; busy: boolean; onBook: (p: Partial<Parcel>) => void; onClose: () => void }) {
  const { data, isError } = useQuery({ queryKey: ["shop-parcel", orderId], queryFn: () => shopAdminApi.courierParcel(orderId), staleTime: 0 });
  const [typed, setTyped] = useState<Partial<Record<keyof Parcel, string>>>({});
  if (!data) return <p className="text-sm text-[var(--color-text-secondary)]">{isError ? "Couldn't work out the parcel size." : "Working out the parcel"}</p>;
  const value = (k: keyof Parcel) => typed[k] ?? String(data[k]);
  const bad = FIELDS.some(([k]) => !(Number(value(k)) > 0));
  return (
    <form className="space-y-3 rounded-xl border border-[#E4E9F1] p-3" onSubmit={(e) => { e.preventDefault(); if (!bad) onBook({ weight_grams: Math.round(Number(value("weight_grams"))), length_cm: Number(value("length_cm")), width_cm: Number(value("width_cm")), height_cm: Number(value("height_cm")) }); }}>
      <p className="text-sm text-[var(--color-text-secondary)]">Check the parcel. This books a real shipment on your Delhivery account.</p>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {FIELDS.map(([k, label]) => <Input key={String(k)} label={label} type="number" min={0} step="any" value={value(k)} onChange={(e) => setTyped((c) => ({ ...c, [k]: e.target.value }))} />)}
      </div>
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={bad} isLoading={busy}>Book Parcel</Button>
        <Button type="button" size="sm" variant="ghost" onClick={onClose}>Close</Button>
      </div>
    </form>
  );
}

/** Delhivery on one order: book, watch, print the label, withdraw. */
export function CourierPanel({ order: o, onDone }: { order: ShopOrder; onDone: () => void }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [form, setForm] = useState(false);
  const { data: courier } = useQuery({ queryKey: ["shop-courier"], queryFn: shopAdminApi.courier });
  const b = o.courier_booking;
  const before = o.status === "confirmed" || o.status === "packed";
  const failed = (e: unknown) => { toast.push({ tone: "error", title: "Delhivery", message: getErrorMessage(e) }); onDone(); };
  const book = useMutation({ mutationFn: (p: Partial<Parcel>) => shopAdminApi.courierBook(o.id, p), onSuccess: () => { setForm(false); onDone(); }, onError: failed });
  const refresh = useMutation({ mutationFn: () => shopAdminApi.courierRefresh(o.id), onSuccess: () => { toast.push({ tone: "success", title: "Status Updated" }); onDone(); }, onError: failed });
  const cancel = useMutation({ mutationFn: () => shopAdminApi.courierCancel(o.id), onSuccess: onDone, onError: failed });
  const open = (url: string) => { if (!window.open(url, "_blank")) toast.push({ tone: "warning", title: "Allow Pop-Ups To Open The Label" }); };
  // The tab is opened by the click itself (browsers block one opened later), then given the PDF.
  const label = useMutation({
    mutationFn: ({ size }: { size: "4x6" | "a4"; tab: Window | null }) => shopAdminApi.courierLabel(o.id, size),
    onSuccess: (blob, { tab }) => {
      if (!tab) return saveBlob(blob, `label-${o.order_no}.pdf`);
      const url = URL.createObjectURL(blob);
      tab.location.href = url;
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    },
    onError: (_e, { tab }) => { tab?.close(); failed(new Error("Couldn't make the label. Try again.")); },
  });
  const printLabel = (size: "4x6" | "a4") => label.mutate({ size, tab: window.open("", "_blank") });
  const theirs = useMutation({ mutationFn: () => shopAdminApi.courierTheirLabel(o.id), onSuccess: ({ url }) => open(url), onError: failed });
  const paid = o.payment.method === "cod" || o.payment.status === "paid";
  const manual = !b && !!o.shipment?.tracking_no;
  const canBook = before && paid && !manual && (!b || b.state === "cancelled" || b.state === "failed" || b.state === "queued");
  if (!b && (!canBook || !courier)) return null;
  if (!b && courier && !courier.connected) return <p className="text-sm text-[var(--color-text-secondary)]">Delhivery isn't connected on this server.</p>;

  return (
    <div className="space-y-3">
      {b?.state === "queued" && <p className="rounded-lg bg-blue-50 px-3 py-2 text-sm">Waiting to be booked with Delhivery, usually within a minute.{b.error ? ` Last try: ${b.error}` : ""}</p>}
      {b?.state === "booking" && <p className="rounded-lg bg-blue-50 px-3 py-2 text-sm">Booking with Delhivery now.</p>}
      {b?.state === "failed" && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-[var(--color-error)]" role="alert">{b.error}</p>}
      {b?.state === "cancelled" && <p className="text-sm text-[var(--color-text-secondary)]">The Delhivery booking was cancelled.</p>}
      {(b?.state === "cancel_queued" || b?.state === "cancel_failed") && (
        <div className="space-y-2 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">
          <p>Parcel {b.waybill} is not cancelled at Delhivery yet. {b.error}</p>
          {b.state === "cancel_failed" && <p>Cancel it in the Delhivery portal so it isn't picked up.</p>}
        </div>
      )}

      {b?.state === "booked" && (
        <>
          <div className="rounded-xl border border-[#E4E9F1] p-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={b.status === "Delivered" ? "success" : "info"}>{b.status || "Booked"}</Badge>
              {b.location && <span>{b.location}</span>}
              {b.status_at && <span className="text-xs text-gray-500">{when(b.status_at)}</span>}
            </div>
            <p className="mt-2 flex items-center gap-1.5">Waybill <span className="break-all font-mono-num font-semibold">{b.waybill}</span>
              <button type="button" aria-label="Copy Waybill" onClick={() => void navigator.clipboard?.writeText(b.waybill ?? "")} className="flex h-8 w-8 items-center justify-center rounded-lg border border-[#D5DDEA] hover:bg-gray-50"><Copy className="h-3.5 w-3.5" /></button>
            </p>
            {b.parcel && <p className="text-xs text-gray-500">{b.parcel.weight_grams} g, box {b.parcel.length_cm} × {b.parcel.width_cm} × {b.parcel.height_cm} cm</p>}
            {b.checked_at && <p className="text-xs text-gray-500">Last checked {when(b.checked_at)}</p>}
            {!!b.scans?.length && (
              <details className="mt-2">
                <summary className="cursor-pointer text-[13px] font-semibold">Courier Scans ({b.scans.length})</summary>
                <ol className="mt-2 space-y-1">
                  {[...b.scans].reverse().map((s, i) => <li key={i} className="flex gap-2"><span className="w-32 shrink-0 text-xs text-gray-500">{s.at ? when(s.at) : ""}</span><span>{s.what}{s.where ? `, ${s.where}` : ""}</span></li>)}
                </ol>
              </details>
            )}
          </div>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="outline" isLoading={refresh.isPending} onClick={() => refresh.mutate()}><RefreshCw className="mr-1.5 h-3.5 w-3.5" />Refresh Status</Button>
            <Button size="sm" variant="outline" isLoading={label.isPending && label.variables?.size === "4x6"} onClick={() => printLabel("4x6")}><Printer className="mr-1.5 h-3.5 w-3.5" />Label 4 × 6 in</Button>
            <Button size="sm" variant="outline" isLoading={label.isPending && label.variables?.size === "a4"} onClick={() => printLabel("a4")}><Printer className="mr-1.5 h-3.5 w-3.5" />Label On A4</Button>
            <Button size="sm" variant="ghost" isLoading={theirs.isPending} onClick={() => theirs.mutate()}>Delhivery's Own</Button>
            {before && <Button size="sm" variant="ghost" isLoading={cancel.isPending} onClick={async () => (await confirm({ title: "Cancel the courier booking?", message: "The order stays. You can book it again, for example with a different box.", confirmLabel: "Cancel Booking" })) && cancel.mutate()}>Cancel Booking</Button>}
          </div>
        </>
      )}

      {canBook && !form && <Button size="sm" onClick={() => setForm(true)}>{b?.state === "failed" ? "Try Booking Again" : b?.state === "queued" ? "Book Now" : "Book With Delhivery"}</Button>}
      {canBook && form && <BookForm orderId={o.id} busy={book.isPending} onBook={(p) => book.mutate(p)} onClose={() => setForm(false)} />}
    </div>
  );
}
