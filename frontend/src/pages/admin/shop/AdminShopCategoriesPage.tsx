import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ImagePlus, Pencil, Power, Trash2 } from "lucide-react";
import { Badge, Button, DataTable, Input, Modal } from "../../../components/ui";
import { getErrorMessage } from "../../../lib/api-client";
import { useConfirm } from "../../../context/ConfirmContext";
import { useToast } from "../../../context/ToastContext";
import { shopAdminApi, type ShopCategory } from "../../../api/shopAdmin";

export default function AdminShopCategoriesPage() {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const toast = useToast();
  const { data = [], isLoading, error, refetch } = useQuery({ queryKey: ["shop-categories"], queryFn: shopAdminApi.categories });
  const [editing, setEditing] = useState<ShopCategory | "new" | null>(null);
  const [name, setName] = useState("");
  const [image, setImage] = useState<string | null>(null);
  const [order, setOrder] = useState("0");
  const [err, setErr] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const done = () => {
    qc.invalidateQueries({ queryKey: ["shop-categories"] });
    qc.invalidateQueries({ queryKey: ["shop-summary"] });
    setEditing(null);
  };
  const open = (c: ShopCategory | "new") => {
    setEditing(c);
    setErr("");
    setName(c === "new" ? "" : c.name);
    setImage(c === "new" ? null : c.image ?? null);
    setOrder(c === "new" ? String(data.length) : String(c.display_order));
  };
  const save = useMutation({
    mutationFn: () => {
      const body = { name: name.trim(), image, display_order: Number(order) || 0 };
      return editing === "new" ? shopAdminApi.createCategory(body) : shopAdminApi.updateCategory((editing as ShopCategory).id, body);
    },
    onSuccess: done,
    onError: (e) => setErr(getErrorMessage(e)),
  });
  const toggle = useMutation({ mutationFn: (c: ShopCategory) => shopAdminApi.updateCategory(c.id, { is_active: !c.is_active }), onSuccess: done, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  const remove = useMutation({ mutationFn: (id: string) => shopAdminApi.deleteCategory(id), onSuccess: done, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  const upload = async (f?: File) => {
    if (!f) return;
    try {
      setImage(await shopAdminApi.uploadImage(f));
    } catch (e) {
      setErr(getErrorMessage(e));
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Categories</h1>
          <p className="text-sm text-[var(--color-text-secondary)]">How products are grouped in the shop.</p>
        </div>
        <Button onClick={() => open("new")}>Add Category</Button>
      </div>
      <DataTable<ShopCategory>
        data={data}
        isLoading={isLoading}
        error={error}
        onRetry={refetch}
        emptyTitle="No Categories Yet"
        emptyDescription="Add one, then put products in it."
        columns={[
          { header: "Category", accessor: (c) => <div className="flex items-center gap-3">{c.image ? <img src={c.image} alt="" className="h-10 w-10 rounded-lg object-cover" /> : <span className="h-10 w-10 rounded-lg bg-gray-100" />}<span className="font-medium">{c.name}</span></div> },
          { header: "Order", accessor: (c) => c.display_order },
          { header: "Status", accessor: (c) => <Badge tone={c.is_active ? "success" : "neutral"}>{c.is_active ? "Visible" : "Hidden"}</Badge> },
          {
            header: "",
            className: "text-right",
            accessor: (c) => (
              <div className="flex justify-end gap-1">
                <Button variant="ghost" size="sm" aria-label="Edit" onClick={() => open(c)}><Pencil className="h-3.5 w-3.5" /></Button>
                <Button variant="ghost" size="sm" aria-label={c.is_active ? "Hide" : "Show"} onClick={() => toggle.mutate(c)}><Power className={`h-3.5 w-3.5 ${c.is_active ? "" : "opacity-40"}`} /></Button>
                <Button variant="ghost" size="sm" aria-label="Delete" onClick={async () => (await confirm({ title: `Delete "${c.name}"?`, message: "Only possible when no product uses it.", tone: "danger" })) && remove.mutate(c.id)}><Trash2 className="h-3.5 w-3.5 text-[var(--color-error)]" /></Button>
              </div>
            ),
          },
        ]}
      />
      <Modal open={!!editing} onClose={() => setEditing(null)} title={editing === "new" ? "Add Category" : "Edit Category"}>
        <div className="space-y-4">
          <Input label="Name" value={name} onChange={(e) => setName(e.target.value)} maxLength={60} />
          <Input label="Display Order" type="number" value={order} onChange={(e) => setOrder(e.target.value)} hint="Smaller numbers show first." />
          <div>
            <p className="mb-1.5 text-sm font-medium">Picture (Optional)</p>
            <div className="flex items-center gap-3">
              {image ? <img src={image} alt="" className="h-16 w-16 rounded-xl object-cover" /> : <span className="flex h-16 w-16 items-center justify-center rounded-xl bg-gray-100 text-gray-400"><ImagePlus className="h-5 w-5" /></span>}
              <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" className="hidden" onChange={(e) => upload(e.target.files?.[0])} />
              <Button variant="outline" size="sm" onClick={() => fileRef.current?.click()}>{image ? "Change" : "Upload"}</Button>
              {image && <Button variant="ghost" size="sm" onClick={() => setImage(null)}>Remove</Button>}
            </div>
          </div>
          {err && <p className="text-sm text-[var(--color-error)]" role="alert">{err}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setEditing(null)}>Cancel</Button>
            <Button isLoading={save.isPending} disabled={name.trim().length < 2} onClick={() => save.mutate()}>Save</Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
