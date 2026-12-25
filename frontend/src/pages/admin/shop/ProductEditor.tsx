import { useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ProductMediaManager } from "../../../components/admin/shop/ProductMediaManager";
import type { MediaItem } from "../../../api/shop";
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
  media: MediaItem[];
  how_to_use: string;
  specs: { label: string; value: string }[];
  option_group: string;
  price: string;
  mrp: string;
  stock_qty: string;
  track_stock: boolean;
  low_stock_threshold: string;
  weight_grams: string;
  length_cm: string;
  width_cm: string;
  height_cm: string;
  weight_unit: "g" | "kg";
  size_unit: "cm" | "in";
  hsn_code: string;
  return_days: string;
  replace_days: string;
  gst_rate: string;
  is_active: boolean;
  is_featured: boolean;
  cod_allowed: boolean;
  shares_content_from: string;
  related_ids: string[];
  display_order: string;
}

const blank: Form = { name: "", category_id: "", brand: "Blussit", sku: "", size_label: "", short_description: "", description: "", highlights: "", tags: "", media: [], how_to_use: "", specs: [], option_group: "", price: "", mrp: "", stock_qty: "0", track_stock: true, low_stock_threshold: "5", weight_grams: "", length_cm: "", width_cm: "", height_cm: "", weight_unit: "g", size_unit: "cm", hsn_code: "", return_days: "", replace_days: "", gst_rate: "0", is_active: true, is_featured: false, cod_allowed: true, shares_content_from: "", related_ids: [], display_order: "0" };

const fromProduct = (p: ShopProductAdmin): Form => ({
  name: p.name, category_id: p.category_id ?? "", brand: p.brand, sku: p.sku, size_label: p.size_label, short_description: p.short_description, description: p.description,
  highlights: p.highlights.join("\n"), tags: p.tags.join(", "), media: p.media ?? p.images.map((url) => ({ type: "image" as const, url })), how_to_use: p.how_to_use ?? "", specs: (p.specs ?? []).map((r) => ({ ...r })), option_group: p.option_group ?? "", price: String(p.price), mrp: p.mrp ? String(p.mrp) : "", stock_qty: String(p.stock_qty),
  track_stock: p.track_stock, low_stock_threshold: String(p.low_stock_threshold), weight_grams: String(p.weight_grams), length_cm: p.length_cm ? String(p.length_cm) : "",
  width_cm: p.width_cm ? String(p.width_cm) : "", height_cm: p.height_cm ? String(p.height_cm) : "", weight_unit: "g", size_unit: "cm", hsn_code: p.hsn_code ?? "", return_days: p.return_days != null ? String(p.return_days) : "", replace_days: p.replace_days != null ? String(p.replace_days) : "", gst_rate: String(p.gst_rate),
  is_active: p.is_active, is_featured: p.is_featured, cod_allowed: p.cod_allowed, shares_content_from: p.shares_content_from ?? "", related_ids: p.related_ids, display_order: String(p.display_order),
});

/** A new size of `source`: its own identity, price and stock start blank, but everything that's
 *  usually the same across sizes (category, brand, group, tax, COD) is carried over, and content
 *  (photos, description, highlights, specs, how-to-use) is left empty so it shares live from
 *  `source` instead of being retyped — see `shares_content_from`. */
export function newSizeOf(source: ShopProductAdmin): ShopProductAdmin {
  // `source` might itself already share from a root (clicking "+ Add Another Size" works the same
  // from any sibling, not just the root) — always point the new size at the true root, with its
  // already-resolved content, never at an in-between sharer (the backend only allows one hop).
  const rootId = source.shares_content_from || source.id;
  const rootName = source.shares_content_from ? (source.shares_content_from_name ?? source.name) : source.name;
  const content = source.shares_content_from && source.shared_content
    ? source.shared_content
    : { description: source.description, highlights: source.highlights, specs: source.specs ?? [], how_to_use: source.how_to_use ?? "", media: source.media ?? source.images.map((url) => ({ type: "image" as const, url })), images: source.images };
  return {
    ...source, id: "", slug: "", sku: "", name: "", size_label: "", price: 0, mrp: null, stock_qty: 0,
    description: "", short_description: "", highlights: [], specs: [], how_to_use: "", media: [], images: [],
    is_active: false, is_featured: false, rating_avg: 0, rating_count: 0,
    shares_content_from: rootId, shares_content_from_name: rootName, shared_content: content,
    thumbnail: source.thumbnail ?? source.images[0] ?? null, siblings: [],
  };
}

const num = (v: string) => (v.trim() === "" ? undefined : Number(v));
const round = (n: number, places: number) => Math.round(n * 10 ** places) / 10 ** places;
// The form holds what the admin typed in their unit; the shop stores grams and centimetres.
const grams = (v: string, unit: Form["weight_unit"]) => Math.round(Number(v) * (unit === "kg" ? 1000 : 1));
const cm = (v: string, unit: Form["size_unit"]) => (v.trim() === "" ? null : round(Number(v) * (unit === "in" ? 2.54 : 1), 1));
const SIZES = ["length_cm", "width_cm", "height_cm"] as const;

function Units<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: readonly T[]; onChange: (v: T) => void }) {
  return (
    <div className="flex items-center gap-2 text-sm">
      <span className="text-[var(--color-text-secondary)]">{label}</span>
      <div className="flex overflow-hidden rounded-lg border border-[#D5DDEA]" role="radiogroup" aria-label={label}>
        {options.map((o) => <button key={o} type="button" role="radio" aria-checked={value === o} onClick={() => onChange(o)} className={`h-8 min-w-11 px-3 text-[13px] font-semibold ${value === o ? "bg-[var(--color-primary-light)]" : "bg-white hover:bg-gray-50"}`}>{o}</button>)}
      </div>
    </div>
  );
}

/** Shown in place of a content field that's currently empty and sharing from another size: a
 *  read-only look at what will actually display, and one button to stop sharing just this field
 *  and set something different for this size (prefilled from the shared value, not from scratch). */
function SharedBanner({ sourceName, onOverride, children }: { sourceName: string | null; onOverride: () => void; children: React.ReactNode }) {
  return (
    <div className="rounded-xl border border-dashed border-[#C9D3E3] bg-[#F7FAFF] p-3">
      <p className="mb-2 text-xs font-semibold text-[#5F6878]">Shared from "{sourceName ?? "another size"}"</p>
      <div className="text-sm text-[#3A4456]">{children}</div>
      <Button type="button" variant="outline" size="sm" className="mt-2.5" onClick={onOverride}>Use Different Content For This Size</Button>
    </div>
  );
}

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
  const isNew = product === "new" ? true : product.id === "";
  const qc = useQueryClient();
  const [f, setF] = useState<Form>(product === "new" ? blank : fromProduct(product));
  const [err, setErr] = useState("");
  const { data: cats = [] } = useQuery({ queryKey: ["shop-categories"], queryFn: shopAdminApi.categories });
  const { data: others } = useQuery({ queryKey: ["shop-products-pick"], queryFn: () => shopAdminApi.products({ page_size: 100 }) });
  const set = <K extends keyof Form>(k: K, v: Form[K]) => setF((cur) => ({ ...cur, [k]: v }));

  // The preview follows whatever "Share Content From" is set to right now, not just what the
  // product opened with — picking a different size in that dropdown updates it immediately.
  const liveSource = f.shares_content_from ? (others?.data ?? []).find((p) => p.id === f.shares_content_from) : undefined;
  const contentOf = (p: ShopProductAdmin) => (p.shares_content_from ? p.shared_content ?? null : { description: p.description, highlights: p.highlights, specs: p.specs ?? [], how_to_use: p.how_to_use ?? "", media: p.media ?? p.images.map((url) => ({ type: "image" as const, url })), images: p.images });
  const sharedContent = liveSource ? contentOf(liveSource) : product === "new" ? null : product.shared_content ?? null;
  const sharedFromName = liveSource ? liveSource.name : product === "new" ? null : product.shares_content_from_name ?? null;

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
        media: f.media,
        how_to_use: f.how_to_use.trim(),
        specs: f.specs.map((r) => ({ label: r.label.trim(), value: r.value.trim() })).filter((r) => r.label || r.value),
        option_group: f.option_group.trim(),
        shares_content_from: f.shares_content_from || null,
        price: Number(f.price),
        mrp: num(f.mrp) ?? null,
        track_stock: f.track_stock,
        low_stock_threshold: Number(f.low_stock_threshold) || 0,
        weight_grams: grams(f.weight_grams, f.weight_unit),
        length_cm: cm(f.length_cm, f.size_unit),
        width_cm: cm(f.width_cm, f.size_unit),
        height_cm: cm(f.height_cm, f.size_unit),
        hsn_code: f.hsn_code.trim() || null,
        return_days: num(f.return_days) ?? null,
        replace_days: num(f.replace_days) ?? null,
        gst_rate: Number(f.gst_rate) || 0,
        is_active: f.is_active,
        is_featured: f.is_featured,
        cod_allowed: f.cod_allowed,
        related_ids: f.related_ids,
        display_order: Number(f.display_order) || 0,
      };
      return isNew ? shopAdminApi.createProduct({ ...body, stock_qty: Number(f.stock_qty) || 0 } as never) : shopAdminApi.updateProduct((product as ShopProductAdmin).id, body as never);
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
  const mrpBad = f.mrp.trim() !== "" && Number(f.mrp) > 0 && Number(f.mrp) < Number(f.price);
  const weightOk = grams(f.weight_grams, f.weight_unit) >= 1 && grams(f.weight_grams, f.weight_unit) <= 50_000;
  const valid = f.name.trim().length >= 2 && priceOk && !mrpBad && weightOk;
  // Switching units rewrites what is already typed, so nothing changes size by accident.
  const setWeightUnit = (unit: Form["weight_unit"]) => setF((c) => ({ ...c, weight_unit: unit, weight_grams: c.weight_grams.trim() === "" || unit === c.weight_unit ? c.weight_grams : String(round(unit === "kg" ? Number(c.weight_grams) / 1000 : Number(c.weight_grams) * 1000, 3)) }));
  const setSizeUnit = (unit: Form["size_unit"]) => setF((c) => (unit === c.size_unit ? c : { ...c, size_unit: unit, ...Object.fromEntries(SIZES.map((k) => [k, c[k].trim() === "" ? "" : String(round(unit === "in" ? Number(c[k]) / 2.54 : Number(c[k]) * 2.54, 2))])) }));
  const groups = Array.from(new Set((others?.data ?? []).map((p) => (p.option_group ?? "").trim()).filter(Boolean))).sort();
  const selfId = product === "new" ? "" : product.id;
  const pickable = (others?.data ?? []).filter((p) => p.id !== selfId);
  // A size can only share content from a ROOT of its own group (one hop, no chains) — see the
  // backend's _check_content_source. The group must be named first so the list stays short and relevant.
  const groupKey = f.option_group.trim().toLowerCase();
  const shareCandidates = groupKey ? pickable.filter((p) => !p.shares_content_from && (p.option_group ?? "").trim().toLowerCase() === groupKey) : [];

  return (
    <Modal open onClose={onClose} title={isNew ? "Add Product" : "Edit Product"} maxWidth="max-w-3xl" dismissible={false}>
      <div className="space-y-5">
        <Section title="Photos And Videos" hint="Customers see them in this order. The first one is the cover, so start with a clear picture of the product.">
          {sharedContent && f.media.length === 0 ? (
            <SharedBanner sourceName={sharedFromName} onOverride={() => set("media", sharedContent.media.map((m) => ({ ...m })))}>
              <div className="flex flex-wrap gap-2">
                {sharedContent.media.length ? sharedContent.media.filter((m) => m.type === "image").map((m) => <img key={m.url} src={m.url} alt="" loading="lazy" decoding="async" className="h-16 w-16 rounded-lg border border-[#E4E9F1] object-cover" />) : <span>No photos yet.</span>}
                {sharedContent.media.some((m) => m.type !== "image") && <span className="flex items-center text-xs">+ {sharedContent.media.filter((m) => m.type !== "image").length} video(s)</span>}
              </div>
            </SharedBanner>
          ) : (
            <ProductMediaManager value={f.media} onChange={(items) => set("media", items)} uploadImage={shopAdminApi.uploadImage} uploadVideo={shopAdminApi.uploadVideo} />
          )}
        </Section>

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
            {sharedContent && !f.description.trim() ? (
              <SharedBanner sourceName={sharedFromName} onOverride={() => set("description", sharedContent.description)}>
                <p className="whitespace-pre-line">{sharedContent.description || "No description yet."}</p>
              </SharedBanner>
            ) : (
              <>
                <textarea id="pe-desc" rows={8} value={f.description} onChange={(e) => set("description", e.target.value)} maxLength={4000} aria-describedby="pe-desc-hint" className="w-full rounded-xl border border-[#D5DDEA] px-3 py-2.5 text-sm outline-none focus:border-[var(--color-primary)]" />
                <p id="pe-desc-hint" className="mt-1 flex justify-between gap-3 text-xs text-[var(--color-text-secondary)]"><span>Leave a blank line between paragraphs. Start a line with “- ” for a bullet.</span><span className="shrink-0 tabular-nums">{f.description.length} / 4000</span></p>
              </>
            )}
          </div>
          <div>
            <label className="mb-1.5 block text-sm font-medium" htmlFor="pe-hl">Highlights</label>
            {sharedContent && !f.highlights.trim() ? (
              <SharedBanner sourceName={sharedFromName} onOverride={() => set("highlights", sharedContent.highlights.join("\n"))}>
                {sharedContent.highlights.length ? <ul className="list-disc space-y-0.5 pl-5">{sharedContent.highlights.map((hl) => <li key={hl}>{hl}</li>)}</ul> : <span>No highlights yet.</span>}
              </SharedBanner>
            ) : (
              <textarea id="pe-hl" rows={3} value={f.highlights} onChange={(e) => set("highlights", e.target.value)} placeholder={"One per line, up to 8\nSafe on all paint"} className="w-full rounded-xl border border-[#D5DDEA] px-3 py-2.5 text-sm outline-none focus:border-[var(--color-primary)]" />
            )}
          </div>
          <div>
            <label className="mb-1.5 block text-sm font-medium" htmlFor="pe-how">How To Use</label>
            {sharedContent && !f.how_to_use.trim() ? (
              <SharedBanner sourceName={sharedFromName} onOverride={() => set("how_to_use", sharedContent.how_to_use)}>
                <p className="whitespace-pre-line">{sharedContent.how_to_use || "No steps yet."}</p>
              </SharedBanner>
            ) : (
              <>
                <textarea id="pe-how" rows={5} value={f.how_to_use} onChange={(e) => set("how_to_use", e.target.value)} maxLength={2000} placeholder={"Shake well\nSpray on a wet panel\nWipe with a clean microfibre cloth"} className="w-full rounded-xl border border-[#D5DDEA] px-3 py-2.5 text-sm outline-none focus:border-[var(--color-primary)]" />
                <p className="mt-1 flex justify-between gap-3 text-xs text-[var(--color-text-secondary)]"><span>One step per line. Customers see them numbered.</span><span className="shrink-0 tabular-nums">{f.how_to_use.length} / 2000</span></p>
              </>
            )}
          </div>
          <Input label="Tags" value={f.tags} onChange={(e) => set("tags", e.target.value)} hint="Comma separated. They help the shop search find this product." />
        </Section>

        <Section title="Details Table" hint="Short facts shown as a table, for example “Finish — Gloss” or “Shelf Life — 24 months”. Up to 14 rows.">
          {sharedContent && f.specs.length === 0 ? (
            <SharedBanner sourceName={sharedFromName} onOverride={() => set("specs", sharedContent.specs.map((r) => ({ ...r })))}>
              {sharedContent.specs.length ? (
                <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
                  {sharedContent.specs.map((r) => <div key={r.label} className="contents"><dt className="font-medium">{r.label}</dt><dd>{r.value}</dd></div>)}
                </dl>
              ) : <span>No rows yet.</span>}
            </SharedBanner>
          ) : (
            <>
              <div className="space-y-2">
                {f.specs.map((r, i) => (
                  <div key={i} className="flex items-center gap-2 sm:items-start">
                    <div className="grid min-w-0 flex-1 gap-2 sm:grid-cols-[1fr_2fr]">
                      <Input aria-label={`Label, row ${i + 1}`} placeholder="Label" value={r.label} maxLength={40} onChange={(e) => set("specs", f.specs.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)))} />
                      <Input aria-label={`Value, row ${i + 1}`} placeholder="Value" value={r.value} maxLength={160} onChange={(e) => set("specs", f.specs.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))} />
                    </div>
                    <button type="button" aria-label={`Remove Row ${i + 1}`} onClick={() => set("specs", f.specs.filter((_, j) => j !== i))} className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-[#B42318] hover:bg-red-50"><Trash2 className="h-4 w-4" /></button>
                  </div>
                ))}
              </div>
              <Button type="button" variant="outline" size="sm" disabled={f.specs.length >= 14} onClick={() => set("specs", [...f.specs, { label: "", value: "" }])}><Plus className="mr-1.5 h-3.5 w-3.5" />Add Row</Button>
            </>
          )}
        </Section>

        <Section title="Pack Size Options">
          <div>
            <Input label="Product Group Name" list="pe-groups" value={f.option_group} onChange={(e) => set("option_group", e.target.value)} maxLength={60} placeholder="Car Shampoo" hint="Give the same name to each pack size of one product (for example “Car Shampoo” on the 250 ml, 500 ml and 1 L products). Customers then see them as size choices on each other's page. Leave empty if the product has one size." />
            <datalist id="pe-groups">{groups.map((g) => <option key={g} value={g} />)}</datalist>
          </div>
          {!!groupKey && (
            <div>
              <Select label="Share Content From" value={f.shares_content_from} onChange={(e) => set("shares_content_from", e.target.value)}>
                <option value="">Don't Share — Keep Independent</option>
                {shareCandidates.map((p) => <option key={p.id} value={p.id}>{p.name}{p.size_label ? ` (${p.size_label})` : ""}</option>)}
              </Select>
              <p className="mt-1 text-xs text-[var(--color-text-secondary)]">Description, highlights, specs, how-to-use and photos/videos are reused from that size wherever this one's own are left empty. Each can still be set differently just for this size, below.</p>
            </div>
          )}
        </Section>

        <Section title="Pricing">
          <div className="grid gap-3 sm:grid-cols-2">
            <Input label="Selling Price (₹)" type="number" min={1} value={f.price} onChange={(e) => set("price", e.target.value)} />
            <Input label="Original Price / MRP (₹)" type="number" min={0} value={f.mrp} onChange={(e) => set("mrp", e.target.value)} hint="Optional. Shown struck through, with the saving in the price breakup." error={mrpBad ? "MRP cannot be lower than the selling price" : undefined} />
          </div>
        </Section>

        <Section title="Stock" hint={isNew ? "You can change stock any time from the Stock page." : "To add or remove units, use the Stock page so every change is logged."}>
          <div className="grid gap-3 sm:grid-cols-3">
            {isNew && <Input label="Opening Stock" type="number" min={0} value={f.stock_qty} onChange={(e) => set("stock_qty", e.target.value)} />}
            <Input label="Low Stock Alert At" type="number" min={0} value={f.low_stock_threshold} onChange={(e) => set("low_stock_threshold", e.target.value)} />
          </div>
          <Switch label="Track Stock" description="Off means always available, no counting." checked={f.track_stock} onChange={(v) => set("track_stock", v)} />
        </Section>

        <Section title="Shipping" hint="For you and the courier only; customers don't see the box size. Used to book each parcel with Delhivery.">
          <div className="flex flex-wrap gap-x-6 gap-y-2">
            <Units label="Weight in" value={f.weight_unit} options={["g", "kg"] as const} onChange={setWeightUnit} />
            <Units label="Box size in" value={f.size_unit} options={["cm", "in"] as const} onChange={setSizeUnit} />
          </div>
          <div className="grid gap-3 sm:grid-cols-4">
            <Input label={`Packed Weight (${f.weight_unit})`} required type="number" min={0} step="any" value={f.weight_grams} onChange={(e) => set("weight_grams", e.target.value)} error={f.weight_grams.trim() !== "" && !weightOk ? "Between 1 g and 50 kg" : undefined} hint="One packed unit." />
            <Input label={`Length (${f.size_unit})`} type="number" min={0} step="any" value={f.length_cm} onChange={(e) => set("length_cm", e.target.value)} hint="Optional" />
            <Input label={`Width (${f.size_unit})`} type="number" min={0} step="any" value={f.width_cm} onChange={(e) => set("width_cm", e.target.value)} hint="Optional" />
            <Input label={`Height (${f.size_unit})`} type="number" min={0} step="any" value={f.height_cm} onChange={(e) => set("height_cm", e.target.value)} hint="Optional" />
          </div>
          <Switch label="Cash On Delivery" description="Off for products not trusted with COD yet; a cart with even one such product pays online instead." checked={f.cod_allowed} onChange={(v) => set("cod_allowed", v)} />
        </Section>

        <Section title="Returns And Replacement" hint="Leave empty to use the shop's setting. 0 means not allowed.">
          <div className="grid gap-3 sm:grid-cols-2">
            <Input label="Return Window (Days)" type="number" min={0} max={365} value={f.return_days} onChange={(e) => set("return_days", e.target.value)} />
            <Input label="Replacement Window (Days)" type="number" min={0} max={365} value={f.replace_days} onChange={(e) => set("replace_days", e.target.value)} />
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

        <div className="sticky -bottom-5 -mx-5 -mb-5 space-y-2 border-t border-[#E4E9F1] bg-white px-5 pb-5 pt-3 sm:-bottom-6 sm:-mx-6 sm:-mb-6 sm:px-6 sm:pb-6">
          {err && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
          {!valid && !err && <p className="text-xs text-[var(--color-text-secondary)]">{f.name.trim().length < 2 ? "Enter a product name" : !priceOk ? "Enter a selling price" : !weightOk ? "Enter the packed weight under Shipping" : "Fix the MRP to continue"}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={onClose}>Cancel</Button>
            <Button isLoading={save.isPending} disabled={!valid} onClick={() => save.mutate()}>{isNew ? "Add Product" : "Save Changes"}</Button>
          </div>
        </div>
      </div>
    </Modal>
  );
}
