import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ImagePlus, Pencil, Power, Trash2 } from "lucide-react";
import { Badge, Button, DataTable, Input, Modal } from "../../../components/ui";
import { Switch } from "../../../components/ui/Switch";
import { ProductPicker } from "../../../components/admin/shop/ProductPicker";
import { getErrorMessage } from "../../../lib/api-client";
import { useConfirm } from "../../../context/ConfirmContext";
import { useToast } from "../../../context/ToastContext";
import { shopAdminApi, type ShopCollection } from "../../../api/shopAdmin";

function Editor({ item, onClose }: { item: ShopCollection | "new"; onClose: () => void }) {
  const isNew = item === "new";
  const qc = useQueryClient();
  const [f, setF] = useState(() => ({ title: isNew ? "" : item.title, description: isNew ? "" : item.description, image: isNew ? null : item.image ?? null, product_ids: isNew ? ([] as string[]) : item.product_ids, show_on_home: isNew ? false : item.show_on_home, is_active: isNew ? true : item.is_active, display_order: isNew ? "0" : String(item.display_order) }));
  const [err, setErr] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => setF((c) => ({ ...c, [k]: v }));
  const save = useMutation({
    mutationFn: () => {
      const body = { title: f.title.trim(), description: f.description.trim(), image: f.image, product_ids: f.product_ids, show_on_home: f.show_on_home, is_active: f.is_active, display_order: Number(f.display_order) || 0 };
      return isNew ? shopAdminApi.createCollection(body) : shopAdminApi.updateCollection(item.id, body);
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["shop-groups"] }); onClose(); },
    onError: (e) => setErr(getErrorMessage(e)),
  });
  const upload = async (file?: File) => {
    if (!file) return;
    try { set("image", await shopAdminApi.uploadImage(file)); } catch (e) { setErr(getErrorMessage(e)); }
  };
  return (
    <Modal open onClose={onClose} title={isNew ? "Add Group" : "Edit Group"} maxWidth="max-w-xl" dismissible={false}>
      <div className="space-y-4">
        <Input label="Group Name" value={f.title} onChange={(e) => set("title", e.target.value)} maxLength={80} placeholder="Wash Day Essentials" />
        <Input label="Short Description (Optional)" value={f.description} onChange={(e) => set("description", e.target.value)} maxLength={400} />
        <div>
          <p className="mb-1.5 text-sm font-medium">Banner Picture (Optional)</p>
          <div className="flex items-center gap-3">
            {f.image ? <img src={f.image} alt="" className="h-16 w-24 rounded-xl object-cover" /> : <span className="flex h-16 w-24 items-center justify-center rounded-xl bg-gray-100 text-gray-400"><ImagePlus className="h-5 w-5" /></span>}
            <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" className="hidden" onChange={(e) => upload(e.target.files?.[0])} />
            <Button variant="outline" size="sm" onClick={() => fileRef.current?.click()}>{f.image ? "Change" : "Upload"}</Button>
            {f.image && <Button variant="ghost" size="sm" onClick={() => set("image", null)}>Remove</Button>}
          </div>
        </div>
        <div>
          <p className="mb-1.5 text-sm font-medium">Products In This Group</p>
          <ProductPicker value={f.product_ids} onChange={(ids) => set("product_ids", ids)} />
          <p className="mt-1 text-xs text-[var(--color-text-secondary)]">They show in the order you tick them.</p>
        </div>
        <Switch label="Show On The Shop Home" description="Feature this group as its own section on the products page." checked={f.show_on_home} onChange={(v) => set("show_on_home", v)} />
        <Switch label="Visible To Customers" description="Off hides the group; its products stay in the shop." checked={f.is_active} onChange={(v) => set("is_active", v)} />
        <Input label="Display Order" type="number" value={f.display_order} onChange={(e) => set("display_order", e.target.value)} hint="Smaller numbers show first." />
        {err && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button isLoading={save.isPending} disabled={f.title.trim().length < 2} onClick={() => save.mutate()}>{isNew ? "Add Group" : "Save Changes"}</Button>
        </div>
      </div>
    </Modal>
  );
}

export default function AdminShopGroupsPage() {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const toast = useToast();
  const [editing, setEditing] = useState<ShopCollection | "new" | null>(null);
  const { data = [], isLoading, error, refetch } = useQuery({ queryKey: ["shop-groups"], queryFn: shopAdminApi.collections });
  const refresh = () => qc.invalidateQueries({ queryKey: ["shop-groups"] });
  const toggle = useMutation({ mutationFn: (g: ShopCollection) => shopAdminApi.updateCollection(g.id, { is_active: !g.is_active }), onSuccess: refresh, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  const remove = useMutation({ mutationFn: (id: string) => shopAdminApi.deleteCollection(id), onSuccess: refresh, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Product Groups</h1>
          <p className="text-sm text-[var(--color-text-secondary)]">Hand-picked sets such as “Wash Day Essentials” or “Interior Care”, shown as their own sections.</p>
        </div>
        <Button onClick={() => setEditing("new")}>Add Group</Button>
      </div>
      <DataTable<ShopCollection>
        data={data}
        isLoading={isLoading}
        error={error}
        onRetry={refetch}
        onRowClick={(g) => setEditing(g)}
        emptyTitle="No Groups Yet"
        emptyDescription="Add a group and pick its products."
        columns={[
          { header: "Group", accessor: (g) => <div className="flex items-center gap-3">{g.image ? <img src={g.image} alt="" className="h-10 w-14 rounded-lg object-cover" /> : <span className="h-10 w-14 rounded-lg bg-gray-100" />}<span className="font-medium">{g.title}</span></div> },
          { header: "Products", accessor: (g) => g.product_ids.length },
          { header: "On Shop Home", accessor: (g) => (g.show_on_home ? "Yes" : "No") },
          { header: "Status", accessor: (g) => <Badge tone={g.is_active ? "success" : "neutral"}>{g.is_active ? "Visible" : "Hidden"}</Badge> },
          { header: "", className: "text-right", accessor: (g) => (
            <div className="flex justify-end gap-1" onClick={(e) => e.stopPropagation()}>
              <Button variant="ghost" size="sm" aria-label="Edit" onClick={() => setEditing(g)}><Pencil className="h-3.5 w-3.5" /></Button>
              <Button variant="ghost" size="sm" aria-label={g.is_active ? "Hide" : "Show"} onClick={() => toggle.mutate(g)}><Power className={`h-3.5 w-3.5 ${g.is_active ? "" : "opacity-40"}`} /></Button>
              <Button variant="ghost" size="sm" aria-label="Delete" onClick={async () => (await confirm({ title: `Delete "${g.title}"?`, message: "The products stay in the shop.", tone: "danger" })) && remove.mutate(g.id)}><Trash2 className="h-3.5 w-3.5 text-[var(--color-error)]" /></Button>
            </div>
          ) },
        ]}
      />
      {editing && <Editor key={editing === "new" ? "new" : editing.id} item={editing} onClose={() => setEditing(null)} />}
    </div>
  );
}
