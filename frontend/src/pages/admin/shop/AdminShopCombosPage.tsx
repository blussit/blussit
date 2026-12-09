import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ImagePlus, Pencil, Plus, Power, Trash2, X } from "lucide-react";
import { Badge, Button, DataTable, Input, Modal, Select } from "../../../components/ui";
import { Switch } from "../../../components/ui/Switch";
import { getErrorMessage } from "../../../lib/api-client";
import { useConfirm } from "../../../context/ConfirmContext";
import { useToast } from "../../../context/ToastContext";
import { shopAdminApi, type ComboItemInput, type ShopCombo } from "../../../api/shopAdmin";

const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

function Editor({ combo, onClose }: { combo: ShopCombo | "new"; onClose: () => void }) {
  const isNew = combo === "new";
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["shop-products-pick"], queryFn: () => shopAdminApi.products({ page_size: 100 }) });
  const products = data?.data ?? [];
  const [f, setF] = useState(() => ({ title: isNew ? "" : combo.title, description: isNew ? "" : combo.description, image: isNew ? null : combo.image ?? null, items: (isNew ? [{ product_id: "", qty: 1 }, { product_id: "", qty: 1 }] : combo.raw_items) as ComboItemInput[], price: isNew ? "" : String(combo.price), is_active: isNew ? true : combo.is_active, display_order: isNew ? "0" : String(combo.display_order) }));
  const [err, setErr] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => setF((c) => ({ ...c, [k]: v }));
  const setItem = (i: number, patch: Partial<ComboItemInput>) => set("items", f.items.map((it, n) => (n === i ? { ...it, ...patch } : it)));
  const regular = f.items.reduce((sum, it) => sum + (products.find((p) => p.id === it.product_id)?.price ?? 0) * (it.qty || 0), 0);
  const price = Number(f.price) || 0;
  const filled = f.items.filter((i) => i.product_id);
  const dup = new Set(filled.map((i) => i.product_id)).size !== filled.length;
  const save = useMutation({
    mutationFn: () => {
      const body = { title: f.title.trim(), description: f.description.trim(), image: f.image, items: filled, price, is_active: f.is_active, display_order: Number(f.display_order) || 0 };
      return isNew ? shopAdminApi.createCombo(body) : shopAdminApi.updateCombo(combo.id, body);
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["shop-combos"] }); onClose(); },
    onError: (e) => setErr(getErrorMessage(e)),
  });
  const upload = async (file?: File) => {
    if (!file) return;
    try { set("image", await shopAdminApi.uploadImage(file)); } catch (e) { setErr(getErrorMessage(e)); }
  };
  return (
    <Modal open onClose={onClose} title={isNew ? "Add Combo" : "Edit Combo"} maxWidth="max-w-xl" dismissible={false}>
      <div className="space-y-4">
        <Input label="Combo Name" value={f.title} onChange={(e) => set("title", e.target.value)} maxLength={80} placeholder="Wash Kit" />
        <Input label="Short Description (Optional)" value={f.description} onChange={(e) => set("description", e.target.value)} maxLength={600} />
        <div>
          <p className="mb-1.5 text-sm font-medium">Picture (Optional)</p>
          <div className="flex items-center gap-3">
            {f.image ? <img src={f.image} alt="" className="h-16 w-16 rounded-xl object-cover" /> : <span className="flex h-16 w-16 items-center justify-center rounded-xl bg-gray-100 text-gray-400"><ImagePlus className="h-5 w-5" /></span>}
            <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" className="hidden" onChange={(e) => upload(e.target.files?.[0])} />
            <Button variant="outline" size="sm" onClick={() => fileRef.current?.click()}>{f.image ? "Change" : "Upload"}</Button>
            {f.image && <Button variant="ghost" size="sm" onClick={() => set("image", null)}>Remove</Button>}
          </div>
        </div>
        <div>
          <p className="mb-1.5 text-sm font-medium">What’s In The Combo</p>
          <div className="space-y-2">
            {f.items.map((it, i) => (
              <div key={i} className="flex items-center gap-2">
                <Select aria-label={`Product ${i + 1}`} compact wrapperClassName="min-w-0 flex-1" value={it.product_id} onChange={(e) => setItem(i, { product_id: e.target.value })}>
                  <option value="">Choose A Product</option>
                  {products.map((p) => <option key={p.id} value={p.id}>{p.name} {p.size_label} ({INR(p.price)})</option>)}
                </Select>
                <input aria-label={`Quantity ${i + 1}`} type="number" min={1} max={20} value={it.qty} onChange={(e) => setItem(i, { qty: Math.max(1, Math.min(20, Number(e.target.value) || 1)) })} className="h-10 w-16 rounded-xl border border-[#D5DDEA] px-2 text-center text-sm" />
                {f.items.length > 2 && <button type="button" aria-label="Remove product" onClick={() => set("items", f.items.filter((_, n) => n !== i))} className="flex h-9 w-9 items-center justify-center rounded-full text-gray-500 hover:bg-gray-100"><X className="h-4 w-4" /></button>}
              </div>
            ))}
          </div>
          {f.items.length < 12 && <button type="button" onClick={() => set("items", [...f.items, { product_id: "", qty: 1 }])} className="mt-2 inline-flex items-center gap-1 text-sm font-semibold text-[var(--color-primary)]"><Plus className="h-4 w-4" />Add Another Product</button>}
          {dup && <p className="mt-1 text-sm text-[var(--color-error)]">A product can be in the combo only once. Raise its quantity instead.</p>}
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Combo Price (₹)" type="number" min={1} value={f.price} onChange={(e) => set("price", e.target.value)} />
          <div className="rounded-xl bg-gray-50 px-3 py-2.5 text-sm">
            <p className="text-xs text-[var(--color-text-secondary)]">Items bought separately</p>
            <p className="font-bold">{INR(regular)}{price > 0 && regular >= price ? <span className="ml-2 text-xs font-semibold text-green-700">Customer saves {INR(regular - price)}</span> : null}</p>
            {price > regular && regular > 0 && <p className="text-xs text-[var(--color-error)]">The combo price cannot be above this.</p>}
          </div>
        </div>
        <Switch label="Visible To Customers" description="Off hides the combo from the shop." checked={f.is_active} onChange={(v) => set("is_active", v)} />
        <Input label="Display Order" type="number" value={f.display_order} onChange={(e) => set("display_order", e.target.value)} hint="Smaller numbers show first." />
        {err && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button isLoading={save.isPending} disabled={f.title.trim().length < 2 || filled.length < 2 || dup || price <= 0 || (regular > 0 && price > regular)} onClick={() => save.mutate()}>{isNew ? "Add Combo" : "Save Changes"}</Button>
        </div>
      </div>
    </Modal>
  );
}

export default function AdminShopCombosPage() {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const toast = useToast();
  const [editing, setEditing] = useState<ShopCombo | "new" | null>(null);
  const { data = [], isLoading, error, refetch } = useQuery({ queryKey: ["shop-combos"], queryFn: shopAdminApi.combos });
  const refresh = () => qc.invalidateQueries({ queryKey: ["shop-combos"] });
  const toggle = useMutation({ mutationFn: (c: ShopCombo) => shopAdminApi.updateCombo(c.id, { is_active: !c.is_active }), onSuccess: refresh, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  const remove = useMutation({ mutationFn: (id: string) => shopAdminApi.deleteCombo(id), onSuccess: refresh, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Combos</h1>
          <p className="text-sm text-[var(--color-text-secondary)]">Sell several products together at one price. Stock comes from the products themselves.</p>
        </div>
        <Button onClick={() => setEditing("new")}>Add Combo</Button>
      </div>
      <DataTable<ShopCombo>
        data={data}
        isLoading={isLoading}
        error={error}
        onRetry={refetch}
        onRowClick={(c) => setEditing(c)}
        emptyTitle="No Combos Yet"
        emptyDescription="Bundle two or more products at a special price."
        columns={[
          { header: "Combo", accessor: (c) => <div><p className="font-medium">{c.title}</p><p className="text-xs text-gray-500">{c.items.map((i) => `${i.qty > 1 ? `${i.qty} × ` : ""}${i.name}`).join(", ")}</p></div> },
          { header: "Price", accessor: (c) => <span className="font-mono-num"><b>{INR(c.price)}</b><span className="ml-1.5 text-xs text-gray-400 line-through">{INR(c.regular_total)}</span></span> },
          { header: "Saves", accessor: (c) => INR(c.savings) },
          { header: "Can Make", accessor: (c) => (c.can_make == null ? "—" : c.can_make) },
          { header: "Status", accessor: (c) => (!c.complete ? <Badge tone="error">Product Missing</Badge> : <Badge tone={c.is_active ? "success" : "neutral"}>{c.is_active ? "Visible" : "Hidden"}</Badge>) },
          { header: "", className: "text-right", accessor: (c) => (
            <div className="flex justify-end gap-1" onClick={(e) => e.stopPropagation()}>
              <Button variant="ghost" size="sm" aria-label="Edit" onClick={() => setEditing(c)}><Pencil className="h-3.5 w-3.5" /></Button>
              <Button variant="ghost" size="sm" aria-label={c.is_active ? "Hide" : "Show"} onClick={() => toggle.mutate(c)}><Power className={`h-3.5 w-3.5 ${c.is_active ? "" : "opacity-40"}`} /></Button>
              <Button variant="ghost" size="sm" aria-label="Delete" onClick={async () => (await confirm({ title: `Delete "${c.title}"?`, tone: "danger" })) && remove.mutate(c.id)}><Trash2 className="h-3.5 w-3.5 text-[var(--color-error)]" /></Button>
            </div>
          ) },
        ]}
      />
      {editing && <Editor key={editing === "new" ? "new" : editing.id} combo={editing} onClose={() => setEditing(null)} />}
    </div>
  );
}
