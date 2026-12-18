import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ErrorState, Input, Spinner, Button } from "../../../components/ui";
import { Switch } from "../../../components/ui/Switch";
import { getErrorMessage } from "../../../lib/api-client";
import { useToast } from "../../../context/ToastContext";
import { shopAdminApi, type ShopSettings } from "../../../api/shopAdmin";
import { INDIAN_STATES } from "../../../lib/indianStates";

function Card({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="space-y-4 rounded-xl border border-[#E4E9F1] bg-white p-5">
      <div>
        <h2 className="font-bold">{title}</h2>
        {hint && <p className="text-sm text-[var(--color-text-secondary)]">{hint}</p>}
      </div>
      {children}
    </section>
  );
}

export default function AdminShopSettingsPage() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isLoading, error, refetch } = useQuery({ queryKey: ["shop-settings"], queryFn: shopAdminApi.settings });
  const [f, setF] = useState<ShopSettings | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { if (data) setF(data); }, [data]);
  const { data: courier } = useQuery({ queryKey: ["shop-courier"], queryFn: shopAdminApi.courier });
  const save = useMutation({
    mutationFn: () => shopAdminApi.saveSettings({ ...f!, gstin: (f!.gstin ?? "").trim() || null, shipping_fee: Number(f!.shipping_fee) || 0, free_shipping_above: Number(f!.free_shipping_above) || 0, cod_fee: Number(f!.cod_fee) || 0, cancel_fee: Math.max(0, Math.round(Number(f!.cancel_fee ?? 100) || 0)), default_low_stock_threshold: Number(f!.default_low_stock_threshold) || 0, pickup_location_name: f!.pickup_location_name.trim(), courier_auto_book: f!.courier_auto_book && !!f!.pickup_location_name.trim(), default_box_length_cm: Number(f!.default_box_length_cm) || 15, default_box_width_cm: Number(f!.default_box_width_cm) || 10, default_box_height_cm: Number(f!.default_box_height_cm) || 10 }),
    onSuccess: (s) => { qc.setQueryData(["shop-settings"], s); void qc.invalidateQueries({ queryKey: ["shop-courier"] }); setErr(""); toast.push({ tone: "success", title: "Shop Settings Saved" }); },
    onError: (e) => setErr(getErrorMessage(e)),
  });
  if (isLoading || !f) return error ? <ErrorState onRetry={refetch} /> : <Spinner />;
  const set = <K extends keyof ShopSettings>(k: K, v: ShopSettings[K]) => setF((c) => (c ? { ...c, [k]: v } : c));
  const hasGstin = !!(f.gstin ?? "").trim();
  const gstinBad = hasGstin && !/^\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d]$/.test((f.gstin ?? "").trim());
  const taxInvoice = hasGstin && !gstinBad; // a half-typed GSTIN does not switch the page to tax mode
  const emailBad = !!f.email.trim() && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(f.email.trim());
  const phoneBad = !!f.phone.trim() && f.phone.replace(/\D/g, "").length < 10;
  const blocked = gstinBad || emailBad || phoneBad || f.legal_name.trim().length < 2;
  return (
    <div className="max-w-3xl space-y-5">
      <div>
        <h1 className="text-2xl font-bold">Shop Settings</h1>
        <p className="text-sm text-[var(--color-text-secondary)]">Business details on customer bills, and the shipping and payment rules at checkout.</p>
      </div>
      <Card title="Business Details" hint="Printed at the top of every bill.">
        <Input label="Business Name" value={f.legal_name} onChange={(e) => set("legal_name", e.target.value)} maxLength={120} error={f.legal_name.trim().length < 2 ? "Enter the business name" : undefined} />
        <Input label="Address" value={f.address} onChange={(e) => set("address", e.target.value)} maxLength={300} />
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Phone" value={f.phone} onChange={(e) => set("phone", e.target.value)} maxLength={20} error={phoneBad ? "Enter a 10-digit phone number" : undefined} />
          <Input label="Email" type="email" value={f.email} onChange={(e) => set("email", e.target.value)} maxLength={120} error={emailBad ? "Enter a valid email address" : undefined} />
        </div>
      </Card>
      <Card title="Bills And Tax" hint={taxInvoice ? "A GSTIN is saved, so bills are issued as tax invoices." : "No GSTIN yet, so bills are issued as plain invoices without tax lines. Add the GSTIN when you register."}>
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="GSTIN (Optional)" value={f.gstin ?? ""} onChange={(e) => set("gstin", e.target.value.toUpperCase())} maxLength={15} placeholder="Leave empty for now" error={gstinBad ? "A GSTIN has 15 characters, like 23ABCDE1234F1Z5" : undefined} />
          <Input label="Invoice Number Prefix" value={f.invoice_prefix} onChange={(e) => set("invoice_prefix", e.target.value.toUpperCase())} maxLength={8} hint="Bills read like BLS-0001." />
        </div>
      </Card>
      <Card title="Shipping" hint="Parcels go by courier.">
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Shipping Fee (₹)" type="number" min={0} value={f.shipping_fee} onChange={(e) => set("shipping_fee", Number(e.target.value))} />
          <Input label="Free Shipping Above (₹)" type="number" min={0} value={f.free_shipping_above} onChange={(e) => set("free_shipping_above", Number(e.target.value))} hint="0 means shipping is never free." />
        </div>
      </Card>
      <Card title="Delhivery Courier" hint="Books parcels, follows them and prints labels without opening the Delhivery portal.">
        {courier && !courier.connected && <p className="rounded-xl bg-amber-50 px-3 py-2.5 text-sm text-amber-800">Delhivery isn't connected on this server: the API token is missing.</p>}
        <Input label="Pickup Location Name" value={f.pickup_location_name} onChange={(e) => set("pickup_location_name", e.target.value)} maxLength={100} hint="Copy it exactly from Delhivery, under Pickup Locations. Capital letters and spaces matter." />
        <Switch label="Book Every New Order Automatically" description={f.pickup_location_name.trim() ? "Each confirmed order is booked as a real shipment on your Delhivery account." : "Add the pickup location name first."} checked={f.courier_auto_book && !!f.pickup_location_name.trim()} onChange={(v) => set("courier_auto_book", v && !!f.pickup_location_name.trim())} />
        <div>
          <p className="mb-1.5 text-sm font-medium">Usual Box Size In cm (Length, Width, Height)</p>
          <div className="grid grid-cols-3 gap-3">
            <Input aria-label="Box length in cm" type="number" min={1} value={f.default_box_length_cm} onChange={(e) => set("default_box_length_cm", Number(e.target.value))} />
            <Input aria-label="Box width in cm" type="number" min={1} value={f.default_box_width_cm} onChange={(e) => set("default_box_width_cm", Number(e.target.value))} />
            <Input aria-label="Box height in cm" type="number" min={1} value={f.default_box_height_cm} onChange={(e) => set("default_box_height_cm", Number(e.target.value))} />
          </div>
          <p className="mt-1 text-xs text-[var(--color-text-secondary)]">Used when a product has no box size of its own.</p>
        </div>
      </Card>
      <Card title="Where We Deliver" hint="All of India. Tick states only if you want to limit delivery to them.">
        <div className="grid max-h-60 gap-x-4 overflow-y-auto rounded-xl border border-[#E4E9F1] p-3 sm:grid-cols-2 lg:grid-cols-3">
          {INDIAN_STATES.map((st) => (
            <label key={st} className="flex min-h-9 cursor-pointer items-center gap-2 text-sm">
              <input type="checkbox" checked={(f.delivery_states ?? []).includes(st)} onChange={() => set("delivery_states", (f.delivery_states ?? []).includes(st) ? (f.delivery_states ?? []).filter((x) => x !== st) : [...(f.delivery_states ?? []), st])} />
              {st}
            </label>
          ))}
        </div>
        <p className="text-sm text-[var(--color-text-secondary)]">{(f.delivery_states ?? []).length ? `Delivering to ${(f.delivery_states ?? []).length} ticked ${(f.delivery_states ?? []).length === 1 ? "state" : "states"}.` : "Delivering across India."}</p>
      </Card>
      <Card title="Payment" hint="Online payment is always on.">
        <Switch label="Cash On Delivery" description="Let customers pay when the parcel arrives." checked={f.cod_enabled} onChange={(v) => set("cod_enabled", v)} />
        {f.cod_enabled && <Input label="COD Fee (₹)" type="number" min={0} value={f.cod_fee} onChange={(e) => set("cod_fee", Number(e.target.value))} />}
      </Card>
      <Card title="Cancellation" hint="Customers can cancel until the order is packed.">
        <Input label="Prepaid Cancellation Fee (₹)" type="number" min={0} value={f.cancel_fee ?? 100} onChange={(e) => set("cancel_fee", Number(e.target.value))} hint="Kept when a customer cancels a prepaid order. Cash on delivery, unpaid and store-side cancellations have no fee." />
      </Card>
      <Card title="Stock And Returns">
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Return Window (Days)" type="number" min={0} max={365} value={f.return_days ?? ""} onChange={(e) => set("return_days", e.target.value === "" ? null : Number(e.target.value))} hint="Empty: say nothing about returns. 0: not returnable." />
          <Input label="Replacement Window (Days)" type="number" min={0} max={365} value={f.replace_days ?? ""} onChange={(e) => set("replace_days", e.target.value === "" ? null : Number(e.target.value))} hint="Empty or 0: no replacement shown." />
        </div>
        <Input label="Default Low Stock Alert" type="number" min={0} value={f.default_low_stock_threshold} onChange={(e) => set("default_low_stock_threshold", Number(e.target.value))} hint="Starting value for new products." />
        <div>
          <label className="mb-1.5 block text-sm font-medium" htmlFor="st-ret">Returns Note</label>
          <textarea id="st-ret" rows={3} value={f.returns_note} onChange={(e) => set("returns_note", e.target.value)} maxLength={600} placeholder="Shown at checkout and on the product page" className="w-full rounded-xl border border-[#D5DDEA] px-3 py-2.5 text-sm outline-none focus:border-[var(--color-primary)]" />
        </div>
      </Card>
      {err && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
      <div className="sticky bottom-0 -mx-1 flex justify-end border-t border-[#E4E9F1] bg-white/95 px-1 py-3"><Button isLoading={save.isPending} disabled={blocked} onClick={() => save.mutate()}>Save Settings</Button></div>
    </div>
  );
}
