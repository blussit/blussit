import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Pencil, Power, Trash2 } from "lucide-react";
import { Badge, Button, DataTable, Input, Modal, Select } from "../../../components/ui";
import { ProductPicker } from "../../../components/admin/shop/ProductPicker";
import { getErrorMessage } from "../../../lib/api-client";
import { useConfirm } from "../../../context/ConfirmContext";
import { useToast } from "../../../context/ToastContext";
import { shopAdminApi, type ShopCoupon } from "../../../api/shopAdmin";

const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;
const day = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : null);
const toLocal = (iso?: string | null) => (iso ? new Date(new Date(iso).getTime() - new Date(iso).getTimezoneOffset() * 60000).toISOString().slice(0, 16) : "");

const STATE: Record<ShopCoupon["state"], { label: string; tone: "success" | "neutral" | "warning" | "error" }> = {
  live: { label: "Live", tone: "success" },
  off: { label: "Off", tone: "neutral" },
  scheduled: { label: "Scheduled", tone: "warning" },
  expired: { label: "Expired", tone: "neutral" },
  used_up: { label: "Fully Used", tone: "warning" },
};

function Editor({ coupon, onClose }: { coupon: ShopCoupon | "new"; onClose: () => void }) {
  const isNew = coupon === "new";
  const qc = useQueryClient();
  const [f, setF] = useState(() => ({
    code: isNew ? "" : coupon.code, title: isNew ? "" : coupon.title, kind: isNew ? "percent" : coupon.kind, value: isNew ? "" : String(coupon.value),
    max_discount: isNew || !coupon.max_discount ? "" : String(coupon.max_discount), min_cart_value: isNew ? "0" : String(coupon.min_cart_value),
    scope: isNew ? "all" : coupon.scope, target_ids: isNew ? ([] as string[]) : coupon.target_ids,
    starts_at: isNew ? "" : toLocal(coupon.starts_at), ends_at: isNew ? "" : toLocal(coupon.ends_at),
    total_limit: isNew || !coupon.total_limit ? "" : String(coupon.total_limit), per_user_limit: isNew ? "1" : coupon.per_user_limit ? String(coupon.per_user_limit) : "",
    is_active: isNew ? true : coupon.is_active, is_public: isNew ? false : coupon.is_public,
  }));
  const [err, setErr] = useState("");
  const { data: cats = [] } = useQuery({ queryKey: ["shop-categories"], queryFn: shopAdminApi.categories });
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => setF((c) => ({ ...c, [k]: v }));
  const save = useMutation({
    mutationFn: () => {
      const body = {
        code: f.code.trim().toUpperCase(), title: f.title.trim(), kind: f.kind as "percent" | "flat", value: Number(f.value),
        max_discount: f.kind === "percent" && Number(f.max_discount) > 0 ? Number(f.max_discount) : null, min_cart_value: Number(f.min_cart_value) || 0,
        scope: f.scope as ShopCoupon["scope"], target_ids: f.scope === "all" ? [] : f.target_ids,
        starts_at: f.starts_at ? new Date(f.starts_at).toISOString() : null, ends_at: f.ends_at ? new Date(f.ends_at).toISOString() : null,
        total_limit: Number(f.total_limit) > 0 ? Number(f.total_limit) : null, per_user_limit: Number(f.per_user_limit) > 0 ? Number(f.per_user_limit) : null,
        is_active: f.is_active, is_public: f.is_public,
      };
      return isNew ? shopAdminApi.createCoupon(body) : shopAdminApi.updateCoupon(coupon.id, body);
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["shop-coupons"] }); onClose(); },
    onError: (e) => setErr(getErrorMessage(e)),
  });
  const locked = !isNew && coupon.used_count > 0;
  const ready = /^[A-Za-z0-9_-]{3,20}$/.test(f.code.trim()) && f.title.trim().length >= 2 && Number(f.value) > 0 && (f.scope === "all" || f.target_ids.length > 0);
  return (
    <Modal open onClose={onClose} title={isNew ? "Add Coupon" : "Edit Coupon"} maxWidth="max-w-xl" dismissible={false}>
      <div className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Coupon Code" value={f.code} onChange={(e) => set("code", e.target.value.toUpperCase().replace(/[^A-Z0-9_-]/g, ""))} maxLength={20} placeholder="SAVE100" disabled={locked} hint={locked ? "Already used, so the code is fixed." : "3-20 letters or numbers. Customers type this."} />
          <Input label="Coupon Name" value={f.title} onChange={(e) => set("title", e.target.value)} maxLength={60} placeholder="Welcome Offer" hint="Only you see this." />
        </div>
        <div className="grid gap-3 sm:grid-cols-3">
          <Select label="Discount Type" value={f.kind} onChange={(e) => set("kind", e.target.value as "percent" | "flat")}>
            <option value="percent">Percentage Off</option>
            <option value="flat">Flat Amount Off</option>
          </Select>
          <Input label={f.kind === "percent" ? "Percent (Max 90)" : "Amount (₹)"} type="number" min={1} value={f.value} onChange={(e) => set("value", e.target.value)} />
          {f.kind === "percent" && <Input label="Max Discount (₹)" type="number" min={0} value={f.max_discount} onChange={(e) => set("max_discount", e.target.value)} hint="Empty = no cap." />}
        </div>
        <Input label="Minimum Cart Value (₹)" type="number" min={0} value={f.min_cart_value} onChange={(e) => set("min_cart_value", e.target.value)} hint="Counted on the items after other offers. 0 = no minimum." />
        <Select label="Applies To" value={f.scope} onChange={(e) => set("scope", e.target.value as ShopCoupon["scope"])}>
          <option value="all">Every Item In The Cart</option>
          <option value="category">Chosen Categories</option>
          <option value="product">Chosen Products</option>
        </Select>
        {f.scope === "product" && <ProductPicker value={f.target_ids} onChange={(ids) => set("target_ids", ids)} max={60} />}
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
            <label className="mb-1.5 block text-sm font-medium" htmlFor="cp-start">Starts (Optional)</label>
            <input id="cp-start" type="datetime-local" value={f.starts_at} onChange={(e) => set("starts_at", e.target.value)} className="h-11 w-full rounded-xl border border-[#D5DDEA] px-3 text-sm" />
          </div>
          <div>
            <label className="mb-1.5 block text-sm font-medium" htmlFor="cp-end">Ends (Optional)</label>
            <input id="cp-end" type="datetime-local" value={f.ends_at} onChange={(e) => set("ends_at", e.target.value)} className="h-11 w-full rounded-xl border border-[#D5DDEA] px-3 text-sm" />
          </div>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Total Uses (Optional)" type="number" min={1} value={f.total_limit} onChange={(e) => set("total_limit", e.target.value)} hint="Empty = unlimited." />
          <Input label="Uses Per Customer (Optional)" type="number" min={1} value={f.per_user_limit} onChange={(e) => set("per_user_limit", e.target.value)} hint="Empty = unlimited." />
        </div>
        <label className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-[#E4E9F1] p-3 text-sm">
          <input type="checkbox" className="mt-0.5" checked={f.is_public} onChange={(e) => set("is_public", e.target.checked)} />
          <span><b>Show In Offers And Coupons</b><span className="block text-[var(--color-text-secondary)]">On: customers see this code in the shop. Off: only people you give the code to can use it.</span></span>
        </label>
        <label className="flex cursor-pointer items-center gap-2.5 text-sm"><input type="checkbox" checked={f.is_active} onChange={(e) => set("is_active", e.target.checked)} />Coupon Is On</label>
        {err && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button isLoading={save.isPending} disabled={!ready} onClick={() => save.mutate()}>{isNew ? "Add Coupon" : "Save Changes"}</Button>
        </div>
      </div>
    </Modal>
  );
}

export default function AdminShopCouponsPage() {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const toast = useToast();
  const [editing, setEditing] = useState<ShopCoupon | "new" | null>(null);
  const { data = [], isLoading, error, refetch } = useQuery({ queryKey: ["shop-coupons"], queryFn: shopAdminApi.coupons });
  const refresh = () => qc.invalidateQueries({ queryKey: ["shop-coupons"] });
  const toggle = useMutation({ mutationFn: (c: ShopCoupon) => shopAdminApi.updateCoupon(c.id, { is_active: !c.is_active }), onSuccess: refresh, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  const remove = useMutation({ mutationFn: (id: string) => shopAdminApi.deleteCoupon(id), onSuccess: refresh, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  const copy = (code: string) => navigator.clipboard?.writeText(code).then(() => toast.push({ tone: "success", title: `${code} Copied` })).catch(() => undefined);
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Coupons</h1>
          <p className="text-sm text-[var(--color-text-secondary)]">Promo codes customers type at checkout. A coupon works on top of product offers and the cart offer.</p>
        </div>
        <Button onClick={() => setEditing("new")}>Add Coupon</Button>
      </div>
      <DataTable<ShopCoupon>
        data={data}
        isLoading={isLoading}
        error={error}
        onRetry={refetch}
        onRowClick={(c) => setEditing(c)}
        emptyTitle="No Coupons Yet"
        emptyDescription="Add a code to run a promotion."
        mobileCard={(c) => (
          <div className="space-y-1.5 text-sm">
            <div className="flex items-start justify-between gap-2">
              <div><p className="font-mono text-[14px] font-bold tracking-wide">{c.code}</p><p className="text-xs text-gray-500">{c.title}</p></div>
              <div className="flex gap-1" onClick={(e) => e.stopPropagation()}>
                <Button variant="ghost" size="sm" aria-label={c.is_active ? "Switch off" : "Switch on"} onClick={() => toggle.mutate(c)}><Power className={`h-4 w-4 ${c.is_active ? "" : "opacity-40"}`} /></Button>
                <Button variant="ghost" size="sm" aria-label="Delete" onClick={async () => (await confirm({ title: `Delete ${c.code}?`, message: "Past orders keep their discount. The code stops working right away.", tone: "danger" })) && remove.mutate(c.id)}><Trash2 className="h-4 w-4 text-[var(--color-error)]" /></Button>
              </div>
            </div>
            <p className="text-gray-600">{c.rule_text}</p>
            <div className="flex flex-wrap items-center gap-1.5"><Badge tone={STATE[c.state].tone}>{STATE[c.state].label}</Badge><Badge tone="neutral">{c.is_public ? "Public" : "Private"}</Badge><span className="text-xs text-gray-500">Used {c.used_count}{c.total_limit ? ` of ${c.total_limit}` : ""}</span></div>
          </div>
        )}
        columns={[
          { header: "Code", accessor: (c) => (
            <div>
              <p className="inline-flex items-center gap-1.5 font-mono text-[13px] font-bold tracking-wide">{c.code}
                <button type="button" aria-label={`Copy ${c.code}`} className="rounded p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700" onClick={(e) => { e.stopPropagation(); copy(c.code); }}><Copy className="h-3.5 w-3.5" /></button>
              </p>
              <p className="text-xs text-gray-500">{c.title}</p>
            </div>
          ) },
          { header: "Discount", accessor: (c) => <div><b>{c.kind === "percent" ? `${c.value}%` : INR(c.value)} off{c.max_discount ? <span className="font-normal text-gray-500"> (up to {INR(c.max_discount)})</span> : null}</b>{c.min_cart_value > 0 && <span className="block text-xs text-gray-500">Min cart {INR(c.min_cart_value)}</span>}</div> },
          { header: "Applies To", accessor: (c) => (c.scope === "all" ? "Everything" : `${c.target_ids.length} ${c.scope === "category" ? "categories" : "products"}`) },
          { header: "When", accessor: (c) => (c.starts_at || c.ends_at ? `${day(c.starts_at) ?? "Now"} to ${day(c.ends_at) ?? "No end"}` : "Always") },
          { header: "Used", accessor: (c) => <span>{c.used_count}{c.total_limit ? ` / ${c.total_limit}` : ""}</span> },
          { header: "Status", accessor: (c) => <div className="flex flex-wrap gap-1"><Badge tone={STATE[c.state].tone}>{STATE[c.state].label}</Badge><Badge tone="neutral">{c.is_public ? "Public" : "Private"}</Badge></div> },
          { header: "", className: "text-right", accessor: (c) => (
            <div className="flex justify-end gap-1" onClick={(e) => e.stopPropagation()}>
              <Button variant="ghost" size="sm" aria-label="Edit" onClick={() => setEditing(c)}><Pencil className="h-3.5 w-3.5" /></Button>
              <Button variant="ghost" size="sm" aria-label={c.is_active ? "Switch off" : "Switch on"} onClick={() => toggle.mutate(c)}><Power className={`h-3.5 w-3.5 ${c.is_active ? "" : "opacity-40"}`} /></Button>
              <Button variant="ghost" size="sm" aria-label="Delete" onClick={async () => (await confirm({ title: `Delete ${c.code}?`, message: "Past orders keep their discount. The code stops working right away.", tone: "danger" })) && remove.mutate(c.id)}><Trash2 className="h-3.5 w-3.5 text-[var(--color-error)]" /></Button>
            </div>
          ) },
        ]}
      />
      {editing && <Editor key={editing === "new" ? "new" : editing.id} coupon={editing} onClose={() => setEditing(null)} />}
    </div>
  );
}
