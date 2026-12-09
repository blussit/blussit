import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Power, Trash2 } from "lucide-react";
import { Badge, Button, DataTable, Input, Modal, Select } from "../../../components/ui";
import { ProductPicker } from "../../../components/admin/shop/ProductPicker";
import { getErrorMessage } from "../../../lib/api-client";
import { useConfirm } from "../../../context/ConfirmContext";
import { useToast } from "../../../context/ToastContext";
import { shopAdminApi, type ShopOffer } from "../../../api/shopAdmin";

const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;
const day = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : null);
const toLocal = (iso?: string | null) => (iso ? new Date(new Date(iso).getTime() - new Date(iso).getTimezoneOffset() * 60000).toISOString().slice(0, 16) : "");

function state(o: ShopOffer): { label: string; tone: "success" | "neutral" | "warning" } {
  if (!o.is_active) return { label: "Off", tone: "neutral" };
  if (o.is_live) return { label: "Live", tone: "success" };
  return { label: o.starts_at && new Date(o.starts_at) > new Date() ? "Scheduled" : "Ended", tone: "warning" };
}

function Editor({ offer, onClose }: { offer: ShopOffer | "new"; onClose: () => void }) {
  const isNew = offer === "new";
  const qc = useQueryClient();
  const [f, setF] = useState(() => ({
    title: isNew ? "" : offer.title, badge_text: isNew ? "" : offer.badge_text, kind: isNew ? "percent" : offer.kind, value: isNew ? "" : String(offer.value),
    scope: isNew ? "all" : offer.scope, target_ids: isNew ? ([] as string[]) : offer.target_ids, min_cart_value: isNew ? "0" : String(offer.min_cart_value),
    starts_at: isNew ? "" : toLocal(offer.starts_at), ends_at: isNew ? "" : toLocal(offer.ends_at), is_active: isNew ? true : offer.is_active,
  }));
  const [err, setErr] = useState("");
  const { data: cats = [] } = useQuery({ queryKey: ["shop-categories"], queryFn: shopAdminApi.categories });
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => setF((c) => ({ ...c, [k]: v }));
  const save = useMutation({
    mutationFn: () => {
      const body = { title: f.title.trim(), badge_text: f.badge_text.trim(), kind: f.kind as "percent" | "flat", value: Number(f.value), scope: f.scope as ShopOffer["scope"], target_ids: f.scope === "all" ? [] : f.target_ids, min_cart_value: Number(f.min_cart_value) || 0, starts_at: f.starts_at ? new Date(f.starts_at).toISOString() : null, ends_at: f.ends_at ? new Date(f.ends_at).toISOString() : null, is_active: f.is_active };
      return isNew ? shopAdminApi.createOffer(body) : shopAdminApi.updateOffer(offer.id, body);
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["shop-offers"] }); onClose(); },
    onError: (e) => setErr(getErrorMessage(e)),
  });
  return (
    <Modal open onClose={onClose} title={isNew ? "Add Offer" : "Edit Offer"} maxWidth="max-w-xl" dismissible={false}>
      <div className="space-y-4">
        <Input label="Offer Name" value={f.title} onChange={(e) => set("title", e.target.value)} maxLength={60} placeholder="Monsoon Sale" />
        <Input label="Badge On Products" value={f.badge_text} onChange={(e) => set("badge_text", e.target.value)} maxLength={24} placeholder="20% Off" hint="Short text customers see on the product." />
        <div className="grid gap-3 sm:grid-cols-2">
          <Select label="Discount Type" value={f.kind} onChange={(e) => set("kind", e.target.value as "percent" | "flat")}>
            <option value="percent">Percentage Off</option>
            <option value="flat">Flat Amount Off</option>
          </Select>
          <Input label={f.kind === "percent" ? "Percent (Max 90)" : "Amount (₹)"} type="number" min={1} value={f.value} onChange={(e) => set("value", e.target.value)} />
        </div>
        <Select label="Applies To" value={f.scope} onChange={(e) => set("scope", e.target.value as ShopOffer["scope"])}>
          <option value="all">Every Product</option>
          <option value="category">Chosen Categories</option>
          <option value="product">Chosen Products</option>
        </Select>
        {f.scope === "product" && <ProductPicker value={f.target_ids} onChange={(ids) => set("target_ids", ids)} />}
        {f.scope === "category" && (
          <div className="max-h-40 space-y-0.5 overflow-y-auto rounded-xl border border-[#E4E9F1] p-1.5">
            {cats.map((c) => (
              <label key={c.id} className="flex min-h-9 cursor-pointer items-center gap-2.5 rounded-lg px-2 text-sm hover:bg-gray-50">
                <input type="checkbox" checked={f.target_ids.includes(c.id)} onChange={() => set("target_ids", f.target_ids.includes(c.id) ? f.target_ids.filter((x) => x !== c.id) : [...f.target_ids, c.id])} />
                {c.name}
              </label>
            ))}
          </div>
        )}
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label className="mb-1.5 block text-sm font-medium" htmlFor="of-start">Starts (Optional)</label>
            <input id="of-start" type="datetime-local" value={f.starts_at} onChange={(e) => set("starts_at", e.target.value)} className="h-11 w-full rounded-xl border border-[#D5DDEA] px-3 text-sm" />
          </div>
          <div>
            <label className="mb-1.5 block text-sm font-medium" htmlFor="of-end">Ends (Optional)</label>
            <input id="of-end" type="datetime-local" value={f.ends_at} onChange={(e) => set("ends_at", e.target.value)} className="h-11 w-full rounded-xl border border-[#D5DDEA] px-3 text-sm" />
          </div>
        </div>
        <Input label="Minimum Cart Value (₹)" type="number" min={0} value={f.min_cart_value} onChange={(e) => set("min_cart_value", e.target.value)} hint="0 shows the discount on the product. Above 0 it applies only at checkout, once the cart reaches this amount." />
        {err && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button isLoading={save.isPending} disabled={f.title.trim().length < 2 || !(Number(f.value) > 0)} onClick={() => save.mutate()}>{isNew ? "Add Offer" : "Save Changes"}</Button>
        </div>
      </div>
    </Modal>
  );
}

export default function AdminShopOffersPage() {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const toast = useToast();
  const [editing, setEditing] = useState<ShopOffer | "new" | null>(null);
  const { data = [], isLoading, error, refetch } = useQuery({ queryKey: ["shop-offers"], queryFn: shopAdminApi.offers });
  const refresh = () => qc.invalidateQueries({ queryKey: ["shop-offers"] });
  const toggle = useMutation({ mutationFn: (o: ShopOffer) => shopAdminApi.updateOffer(o.id, { is_active: !o.is_active }), onSuccess: refresh, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  const remove = useMutation({ mutationFn: (id: string) => shopAdminApi.deleteOffer(id), onSuccess: refresh, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  const scopeText = (o: ShopOffer) => (o.scope === "all" ? "Every product" : `${o.target_ids.length} ${o.scope === "category" ? "categories" : "products"}`);
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Offers</h1>
          <p className="text-sm text-[var(--color-text-secondary)]">Percentage or flat discounts. If several apply to a product, the lowest price wins.</p>
        </div>
        <Button onClick={() => setEditing("new")}>Add Offer</Button>
      </div>
      <DataTable<ShopOffer>
        data={data}
        isLoading={isLoading}
        error={error}
        onRetry={refetch}
        onRowClick={(o) => setEditing(o)}
        emptyTitle="No Offers Yet"
        emptyDescription="Add one to run a sale."
        mobileCard="auto"
        columns={[
          { header: "Offer", accessor: (o) => <div><p className="font-medium">{o.title}</p>{o.badge_text && <p className="text-xs text-gray-500">Badge: {o.badge_text}</p>}</div> },
          { header: "Discount", accessor: (o) => <b>{o.kind === "percent" ? `${o.value}%` : INR(o.value)} off{o.min_cart_value > 0 ? <span className="block text-xs font-normal text-gray-500">on carts of {INR(o.min_cart_value)}+</span> : null}</b> },
          { header: "Applies To", accessor: scopeText },
          { header: "When", accessor: (o) => (o.starts_at || o.ends_at ? `${day(o.starts_at) ?? "Now"} to ${day(o.ends_at) ?? "No end"}` : "Always") },
          { header: "Status", accessor: (o) => { const s = state(o); return <Badge tone={s.tone}>{s.label}</Badge>; } },
          { header: "", className: "text-right", accessor: (o) => (
            <div className="flex justify-end gap-1" onClick={(e) => e.stopPropagation()}>
              <Button variant="ghost" size="sm" aria-label="Edit" onClick={() => setEditing(o)}><Pencil className="h-3.5 w-3.5" /></Button>
              <Button variant="ghost" size="sm" aria-label={o.is_active ? "Switch off" : "Switch on"} onClick={() => toggle.mutate(o)}><Power className={`h-3.5 w-3.5 ${o.is_active ? "" : "opacity-40"}`} /></Button>
              <Button variant="ghost" size="sm" aria-label="Delete" onClick={async () => (await confirm({ title: `Delete "${o.title}"?`, tone: "danger" })) && remove.mutate(o.id)}><Trash2 className="h-3.5 w-3.5 text-[var(--color-error)]" /></Button>
            </div>
          ) },
        ]}
      />
      {editing && <Editor key={editing === "new" ? "new" : editing.id} offer={editing} onClose={() => setEditing(null)} />}
    </div>
  );
}
