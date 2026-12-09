import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ImagePlus, Star, X } from "lucide-react";
import { Button, Input, Modal, Select } from "../../../components/ui";
import { Switch } from "../../../components/ui/Switch";
import { getErrorMessage } from "../../../lib/api-client";
import { shopAdminApi, type ShopProductAdmin } from "../../../api/shopAdmin";

interface Form {
  name: string;
  category_id: string;
  brand: string;
  sku: string;
  size_label: string;
  short_description: string;
  description: string;
  highlights: string;
  tags: string;
  images: string[];
  price: string;
  mrp: string;
  stock_qty: string;
  track_stock: boolean;
  low_stock_threshold: string;
  weight_grams: string;
  length_cm: string;
  width_cm: string;
  height_cm: string;
  hsn_code: string;
  gst_rate: string;
  is_active: boolean;
  is_featured: boolean;
  related_ids: string[];
  display_order: string;
}

const blank: Form = { name: "", category_id: "", brand: "Blussit", sku: "", size_label: "", short_description: "", description: "", highlights: "", tags: "", images: [], price: "", mrp: "", stock_qty: "0", track_stock: true, low_stock_threshold: "5", weight_grams: "500", length_cm: "", width_cm: "", height_cm: "", hsn_code: "", gst_rate: "0", is_active: true, is_featured: false, related_ids: [], display_order: "0" };

const fromProduct = (p: ShopProductAdmin): Form => ({
  name: p.name, category_id: p.category_id ?? "", brand: p.brand, sku: p.sku, size_label: p.size_label, short_description: p.short_description, description: p.description,
  highlights: p.highlights.join("\n"), tags: p.tags.join(", "), images: p.images, price: String(p.price), mrp: p.mrp ? String(p.mrp) : "", stock_qty: String(p.stock_qty),
  track_stock: p.track_stock, low_stock_threshold: String(p.low_stock_threshold), weight_grams: String(p.weight_grams), length_cm: p.length_cm ? String(p.length_cm) : "",
  width_cm: p.width_cm ? String(p.width_cm) : "", height_cm: p.height_cm ? String(p.height_cm) : "", hsn_code: p.hsn_code ?? "", gst_rate: String(p.gst_rate),
  is_active: p.is_active, is_featured: p.is_featured, related_ids: p.related_ids, display_order: String(p.display_order),
});

const num = (v: string) => (v.trim() === "" ? undefined : Number(v));

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="space-y-3 border-t border-[#E4E9F1] pt-5 first:border-t-0 first:pt-0">
      <div>
        <h3 className="text-sm font-bold text-[var(--color-text-primary)]">{title}</h3>
        {hint && <p className="text-xs text-[var(--color-text-secondary)]">{hint}</p>}
      </div>
      {children}
    </section>
  );
}

/** Add or edit one product: everything the shop shows, plus pricing, stock, courier size, tax and suggestions. */
export function ProductEditor({ product, onClose }: { product: ShopProductAdmin | "new"; onClose: () => void }) {
  const isNew = product === "new";
  const qc = useQueryClient();
  const [f, setF] = useState<Form>(isNew ? blank : fromProduct(product));
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const { data: cats = [] } = useQuery({ queryKey: ["shop-categories"], queryFn: shopAdminApi.categories });
  const { data: others } = useQuery({ queryKey: ["shop-products-pick"], queryFn: () => shopAdminApi.products({ page_size: 100 }) });
  const set = <K extends keyof Form>(k: K, v: Form[K]) => setF((cur) => ({ ...cur, [k]: v }));

  const upload = async (files: FileList | null) => {
    if (!files?.length) return;
    setBusy(true);
    setErr("");
    try {
      const urls: string[] = [];
      for (const file of Array.from(files).slice(0, 8 - f.images.length)) urls.push(await shopAdminApi.uploadImage(file));
      set("images", [...f.images, ...urls]);
    } catch (e) {
      setErr(getErrorMessage(e));
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const save = useMutation({
    mutationFn: () => {
      const body = {
        name: f.name.trim(),
        category_id: f.category_id || null,
        brand: f.brand.trim() || "Blussit",
        sku: f.sku.trim() || undefined,
        size_label: f.size_label.trim(),
        short_description: f.short_description.trim(),
        description: f.description.trim(),
        highlights: f.highlights.split("\n").map((s) => s.trim()).filter(Boolean),
        tags: f.tags.split(",").map((s) => s.trim()).filter(Boolean),
        images: f.images,
        price: Number(f.price),
        mrp: num(f.mrp) ?? null,
        track_stock: f.track_stock,
        low_stock_threshold: Number(f.low_stock_threshold) || 0,
        weight_grams: Number(f.weight_grams) || 500,
        length_cm: num(f.length_cm) ?? null,
        width_cm: num(f.width_cm) ?? null,
        height_cm: num(f.height_cm) ?? null,
        hsn_code: f.hsn_code.trim() || null,
        gst_rate: Number(f.gst_rate) || 0,
        is_active: f.is_active,
        is_featured: f.is_featured,
        related_ids: f.related_ids,
        display_order: Number(f.display_order) || 0,
      };
      return isNew ? shopAdminApi.createProduct({ ...body, stock_qty: Number(f.stock_qty) || 0 } as never) : shopAdminApi.updateProduct(product.id, body as never);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["shop-products"] });
      qc.invalidateQueries({ queryKey: ["shop-summary"] });
      qc.invalidateQueries({ queryKey: ["shop-products-pick"] });
      onClose();
    },
    onError: (e) => setErr(getErrorMessage(e)),
  });

  const priceOk = Number(f.price) > 0;
  const valid = f.name.trim().length >= 2 && priceOk;
  const pickable = (others?.data ?? []).filter((p) => isNew || p.id !== product.id);

  return (
    <Modal open onClose={onClose} title={isNew ? "Add Product" : "Edit Product"} maxWidth="max-w-3xl" dismissible={false}>
      <div className="space-y-5">
        <Section title="Basics">
          <Input label="Product Name" value={f.name} onChange={(e) => set("name", e.target.value)} maxLength={120} />
          <div className="grid gap-3 sm:grid-cols-2">
            <Select label="Category" value={f.category_id} onChange={(e) => set("category_id", e.target.value)}>
              <option value="">No Category</option>
              {cats.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </Select>
            <Input label="Pack Size" value={f.size_label} onChange={(e) => set("size_label", e.target.value)} placeholder="500 ml" maxLength={40} />
            <Input label="Brand" value={f.brand} onChange={(e) => set("brand", e.target.value)} maxLength={60} />
            <Input label="SKU" value={f.sku} onChange={(e) => set("sku", e.target.value)} placeholder="Auto if empty" hint="Your own stock code." maxLength={40} />
          </div>
          <Input label="Short Line" value={f.short_description} onChange={(e) => set("short_description", e.target.value)} maxLength={200} hint="One line shown on the product card." />
          <div>
            <label className="mb-1.5 block text-sm font-medium" htmlFor="pe-desc">Description</label>
            <textarea id="pe-desc" rows={4} value={f.description} onChange={(e) => set("description", e.target.value)} maxLength={4000} className="w-full rounded-xl border border-[#D5DDEA] px-3 py-2.5 text-sm outline-none focus:border-[var(--color-primary)]" />
          </div>
          <div>
            <label className="mb-1.5 block text-sm font-medium" htmlFor="pe-hl">Highlights</label>
            <textarea id="pe-hl" rows={3} value={f.highlights} onChange={(e) => set("highlights", e.target.value)} placeholder={"One per line, up to 8\nSafe on all paint"} className="w-full rounded-xl border border-[#D5DDEA] px-3 py-2.5 text-sm outline-none focus:border-[var(--color-primary)]" />
          </div>
          <Input label="Tags" value={f.tags} onChange={(e) => set("tags", e.target.value)} hint="Comma separated. They help the shop search find this product." />
        </Section>

        <Section title="Photos" hint="Up to 8. The first photo is the main one.">
          <div className="flex flex-wrap gap-3">
            {f.images.map((u, i) => (
              <div key={u} className="relative">
                <img src={u} alt="" className="h-24 w-24 rounded-xl border border-[#E4E9F1] object-cover" />
                {i === 0 ? <span className="absolute bottom-1 left-1 rounded-full bg-[#0E1A33] px-1.5 py-0.5 text-[10px] font-bold text-white">Main</span> : (
                  <button type="button" aria-label="Make main photo" title="Make main" onClick={() => set("images", [u, ...f.images.filter((x) => x !== u)])} className="absolute bottom-1 left-1 flex h-6 w-6 items-center justify-center rounded-full bg-white/90 text-[#0E1A33] shadow"><Star className="h-3.5 w-3.5" /></button>
                )}
                <button type="button" aria-label="Remove photo" onClick={() => set("images", f.images.filter((x) => x !== u))} className="absolute -right-1.5 -top-1.5 flex h-6 w-6 items-center justify-center rounded-full bg-white text-[#B42318] shadow ring-1 ring-[#E4E9F1]"><X className="h-3.5 w-3.5" /></button>
              </div>
            ))}
            {f.images.length < 8 && (
              <button type="button" disabled={busy} onClick={() => fileRef.current?.click()} className="flex h-24 w-24 flex-col items-center justify-center gap-1 rounded-xl border-2 border-dashed border-[#C9D3E3] text-xs font-semibold text-[#5F6878] hover:bg-[#F5F8FC] disabled:opacity-50">
                <ImagePlus className="h-5 w-5" /> {busy ? "Uploading" : "Add Photo"}
              </button>
            )}
            <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" multiple className="hidden" onChange={(e) => upload(e.target.files)} />
          </div>
        </Section>

        <Section title="Pricing">
          <div className="grid gap-3 sm:grid-cols-2">
            <Input label="Selling Price (₹)" type="number" min={1} value={f.price} onChange={(e) => set("price", e.target.value)} />
            <Input label="MRP (₹, Optional)" type="number" min={0} value={f.mrp} onChange={(e) => set("mrp", e.target.value)} hint="Shown struck through. Must not be below the selling price." />
          </div>
        </Section>

        <Section title="Stock" hint={isNew ? "You can change stock any time from the Stock page." : "To add or remove units, use the Stock page so every change is logged."}>
          <div className="grid gap-3 sm:grid-cols-3">
            {isNew && <Input label="Opening Stock" type="number" min={0} value={f.stock_qty} onChange={(e) => set("stock_qty", e.target.value)} />}
            <Input label="Low Stock Alert At" type="number" min={0} value={f.low_stock_threshold} onChange={(e) => set("low_stock_threshold", e.target.value)} />
          </div>
          <Switch label="Track Stock" description="Off means always available, no counting." checked={f.track_stock} onChange={(v) => set("track_stock", v)} />
        </Section>

        <Section title="Shipping" hint="Used to book the courier and price the parcel.">
          <div className="grid gap-3 sm:grid-cols-4">
            <Input label="Weight (g)" type="number" min={1} value={f.weight_grams} onChange={(e) => set("weight_grams", e.target.value)} />
            <Input label="Length (cm)" type="number" min={0} value={f.length_cm} onChange={(e) => set("length_cm", e.target.value)} />
            <Input label="Width (cm)" type="number" min={0} value={f.width_cm} onChange={(e) => set("width_cm", e.target.value)} />
            <Input label="Height (cm)" type="number" min={0} value={f.height_cm} onChange={(e) => set("height_cm", e.target.value)} />
          </div>
        </Section>

        <Section title="Tax" hint="Leave GST at 0 until the business has a GSTIN.">
          <div className="grid gap-3 sm:grid-cols-2">
            <Input label="HSN Code" value={f.hsn_code} onChange={(e) => set("hsn_code", e.target.value)} maxLength={12} />
            <Input label="GST Included In Price (%)" type="number" min={0} max={28} value={f.gst_rate} onChange={(e) => set("gst_rate", e.target.value)} />
          </div>
        </Section>

        <Section title="Suggestions" hint="Products shown under this one as “You may also like”. If you pick none, the shop shows others from the same category.">
          <div className="max-h-40 space-y-1 overflow-y-auto rounded-xl border border-[#E4E9F1] p-2">
            {pickable.length === 0 && <p className="p-2 text-sm text-[var(--color-text-secondary)]">No other products yet.</p>}
            {pickable.map((p) => {
              const on = f.related_ids.includes(p.id);
              return (
                <label key={p.id} className="flex min-h-9 cursor-pointer items-center gap-2.5 rounded-lg px-2 text-sm hover:bg-gray-50">
                  <input type="checkbox" checked={on} disabled={!on && f.related_ids.length >= 8} onChange={() => set("related_ids", on ? f.related_ids.filter((x) => x !== p.id) : [...f.related_ids, p.id])} />
                  {p.name} <span className="text-xs text-[var(--color-text-secondary)]">{p.size_label}</span>
                </label>
              );
            })}
          </div>
        </Section>

        <Section title="Visibility">
          <Switch label="Show In The Shop" description="Hidden products stay here but customers cannot see them." checked={f.is_active} onChange={(v) => set("is_active", v)} />
          <Switch label="Featured" description="Featured products come first." checked={f.is_featured} onChange={(v) => set("is_featured", v)} />
          <Input label="Display Order" type="number" value={f.display_order} onChange={(e) => set("display_order", e.target.value)} hint="Smaller numbers show first." />
        </Section>

        {err && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
        <div className="sticky bottom-0 -mx-1 flex justify-end gap-2 bg-white/95 px-1 pb-1 pt-3 backdrop-blur-0">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button isLoading={save.isPending} disabled={!valid || busy} onClick={() => save.mutate()}>{isNew ? "Add Product" : "Save Changes"}</Button>
        </div>
      </div>
    </Modal>
  );
}
