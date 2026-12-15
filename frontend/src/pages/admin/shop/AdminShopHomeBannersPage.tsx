import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Power, Trash2 } from "lucide-react";
import { ImageCropUploader } from "../../../components/admin/ImageCropUploader";
import { Badge, Button, Input, DataTable, Modal, Select } from "../../../components/ui";
import { Switch } from "../../../components/ui/Switch";
import { getErrorMessage } from "../../../lib/api-client";
import { useConfirm } from "../../../context/ConfirmContext";
import { useToast } from "../../../context/ToastContext";
import { Thumb } from "../../../components/admin/shop/Thumb";
import { BANNER_ASPECT } from "../../../components/shop/tokens";
import { shopAdminApi, type ShopHomeBanner } from "../../../api/shopAdmin";

const BUTTON_MISMATCH = "A button needs both its label and the category it opens — set both, or neither.";

function Editor({ item, categories, onClose }: { item: ShopHomeBanner | "new"; categories: { id: string; name: string }[]; onClose: () => void }) {
  const isNew = item === "new";
  const qc = useQueryClient();
  const [f, setF] = useState(() => ({
    image: isNew ? (null as string | null) : item.image,
    heading: isNew ? "" : item.heading,
    subheading: isNew ? "" : item.subheading,
    button_label: isNew ? "" : item.button_label,
    category_id: isNew ? "" : item.category_id ?? "",
    display_order: isNew ? "0" : String(item.display_order),
    is_active: isNew ? true : item.is_active,
  }));
  const [err, setErr] = useState("");
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => setF((c) => ({ ...c, [k]: v }));
  const buttonMismatch = Boolean(f.button_label.trim()) !== Boolean(f.category_id);
  const save = useMutation({
    mutationFn: () => {
      const body = { image: f.image ?? "", heading: f.heading.trim(), subheading: f.subheading.trim(), button_label: f.button_label.trim(), category_id: f.category_id || null, display_order: Number(f.display_order) || 0, is_active: f.is_active };
      return isNew ? shopAdminApi.createHomeBanner(body) : shopAdminApi.updateHomeBanner(item.id, body);
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["shop-home-banners"] }); onClose(); },
    onError: (e) => setErr(getErrorMessage(e)),
  });
  const valid = !!f.image && !buttonMismatch;
  return (
    <Modal open onClose={onClose} title={isNew ? "Add Banner" : "Edit Banner"} maxWidth="max-w-xl" dismissible={false}>
      <div className="space-y-4">
        <ImageCropUploader label="Banner Picture" aspect={BANNER_ASPECT} value={f.image} onChange={(u) => set("image", u)} upload={shopAdminApi.uploadImage} hint="Shown full-width on the shop home page. Crop it to the carousel's shape." />
        <p className="text-xs text-[var(--color-text-secondary)]">Heading, subheading and the button are all optional — leave them blank for a pure offer picture with nothing written on it.</p>
        <div>
          <label className="mb-1.5 block text-sm font-medium" htmlFor="hb-heading">Heading</label>
          <textarea id="hb-heading" rows={2} value={f.heading} onChange={(e) => set("heading", e.target.value)} maxLength={80} placeholder={"Wash Day\nEssentials"} className="w-full resize-none rounded-lg border border-gray-300 px-3 py-2 text-sm focus:border-[var(--color-primary)] focus:outline-none" />
          <p className="mt-1 text-xs text-[var(--color-text-secondary)]">A line break starts a new line on the banner.</p>
        </div>
        <Input label="Subheading" value={f.subheading} onChange={(e) => set("subheading", e.target.value)} maxLength={140} placeholder="Shampoo, towels and more." />
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Button Text" value={f.button_label} onChange={(e) => set("button_label", e.target.value)} maxLength={24} placeholder="Shop Wash Care" />
          <Select label="Opens Category" value={f.category_id} onChange={(e) => set("category_id", e.target.value)}>
            <option value="">No Button</option>
            {categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </Select>
        </div>
        {buttonMismatch && <p className="text-xs text-[var(--color-error)]">{BUTTON_MISMATCH}</p>}
        <Switch label="Visible To Customers" description="Off hides this banner; it stays here to bring back later." checked={f.is_active} onChange={(v) => set("is_active", v)} />
        <Input label="Display Order" type="number" value={f.display_order} onChange={(e) => set("display_order", e.target.value)} hint="Smaller numbers show first." />
        {err && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button isLoading={save.isPending} disabled={!valid} onClick={() => save.mutate()}>{isNew ? "Add Banner" : "Save Changes"}</Button>
        </div>
      </div>
    </Modal>
  );
}

export default function AdminShopHomeBannersPage() {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const toast = useToast();
  const [editing, setEditing] = useState<ShopHomeBanner | "new" | null>(null);
  const { data = [], isLoading, error, refetch } = useQuery({ queryKey: ["shop-home-banners"], queryFn: shopAdminApi.homeBanners });
  const { data: categories = [] } = useQuery({ queryKey: ["shop-categories"], queryFn: shopAdminApi.categories });
  const refresh = () => qc.invalidateQueries({ queryKey: ["shop-home-banners"] });
  const toggle = useMutation({ mutationFn: (b: ShopHomeBanner) => shopAdminApi.updateHomeBanner(b.id, { is_active: !b.is_active }), onSuccess: refresh, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  const remove = useMutation({ mutationFn: (id: string) => shopAdminApi.deleteHomeBanner(id), onSuccess: refresh, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Home Banners</h1>
          <p className="text-sm text-[var(--color-text-secondary)]">The shop home page's top carousel — a photo per slide, with an optional heading, subheading and one button.</p>
        </div>
        <Button onClick={() => setEditing("new")}>Add Banner</Button>
      </div>
      <DataTable<ShopHomeBanner>
        data={data}
        isLoading={isLoading}
        error={error}
        onRetry={refetch}
        onRowClick={(b) => setEditing(b)}
        emptyTitle="No Banners Yet"
        emptyDescription="Add a banner to start the shop home page's carousel."
        mobileCard="auto"
        columns={[
          { header: "Banner", accessor: (b) => <div className="flex items-center gap-3"><Thumb src={b.image} className="h-10 w-16" /><span className="font-medium">{b.heading.split("\n")[0] || <span className="text-[var(--color-text-secondary)]">Untitled</span>}</span></div> },
          { header: "Button", accessor: (b) => (b.button_label ? `${b.button_label} → ${b.category_name}` : "—") },
          { header: "Status", accessor: (b) => <Badge tone={b.is_active ? "success" : "neutral"}>{b.is_active ? "Visible" : "Hidden"}</Badge> },
          { header: "", className: "text-right", accessor: (b) => (
            <div className="flex justify-end gap-1" onClick={(e) => e.stopPropagation()}>
              <Button variant="ghost" size="sm" aria-label="Edit" onClick={() => setEditing(b)}><Pencil className="h-3.5 w-3.5" /></Button>
              <Button variant="ghost" size="sm" aria-label={b.is_active ? "Hide" : "Show"} onClick={() => toggle.mutate(b)}><Power className={`h-3.5 w-3.5 ${b.is_active ? "" : "opacity-40"}`} /></Button>
              <Button variant="ghost" size="sm" aria-label="Delete" onClick={async () => (await confirm({ title: "Delete this banner?", message: "This can't be undone.", tone: "danger" })) && remove.mutate(b.id)}><Trash2 className="h-3.5 w-3.5 text-[var(--color-error)]" /></Button>
            </div>
          ) },
        ]}
      />
      {editing && <Editor key={editing === "new" ? "new" : editing.id} item={editing} categories={categories} onClose={() => setEditing(null)} />}
    </div>
  );
}
