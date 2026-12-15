import { Filters } from "../../../components/shared/Filters";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Download, Eye, EyeOff, Layers, Pencil, Plus, Star, Trash2 } from "lucide-react";
import { Badge, Button, DataTable, Select } from "../../../components/ui";
import { getErrorMessage } from "../../../lib/api-client";
import { useConfirm } from "../../../context/ConfirmContext";
import { useToast } from "../../../context/ToastContext";
import { Thumb } from "../../../components/admin/shop/Thumb";
import { shopAdminApi, type ShopProductAdmin } from "../../../api/shopAdmin";
import { saveBlob } from "../../../api/shop";
import { newSizeOf, ProductEditor } from "./ProductEditor";

const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

export function StockBadge({ p }: { p: Pick<ShopProductAdmin, "track_stock" | "stock_qty" | "low_stock_threshold"> }) {
  if (!p.track_stock) return <Badge tone="neutral">Not Tracked</Badge>;
  if (p.stock_qty <= 0) return <Badge tone="error">Out Of Stock</Badge>;
  if (p.stock_qty <= p.low_stock_threshold) return <Badge tone="warning">{p.stock_qty} Left</Badge>;
  return <Badge tone="success">{p.stock_qty} In Stock</Badge>;
}

export default function AdminShopProductsPage() {
  const [params, setParams] = useSearchParams();
  const qc = useQueryClient();
  const confirm = useConfirm();
  const toast = useToast();
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [category, setCategory] = useState("");
  const [status, setStatus] = useState(params.get("status") ?? "");
  const [page, setPage] = useState(1);
  const [picked, setPicked] = useState<string[]>([]);
  const [exporting, setExporting] = useState(false);
  const [editing, setEditing] = useState<ShopProductAdmin | "new" | null>(params.get("new") ? "new" : null);
  useEffect(() => {
    const t = setTimeout(() => {
      setDebounced(q);
      setPage(1);
    }, 300);
    return () => clearTimeout(t);
  }, [q]);

  const { data: cats = [] } = useQuery({ queryKey: ["shop-categories"], queryFn: shopAdminApi.categories });
  const list = useQuery({ queryKey: ["shop-products", debounced, category, status, page], queryFn: () => shopAdminApi.products({ q: debounced, category_id: category, status, page, page_size: 15 }), placeholderData: (prev) => prev });
  const catName = (id?: string | null) => cats.find((c) => c.id === id)?.name ?? "—";
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["shop-products"] });
    qc.invalidateQueries({ queryKey: ["shop-summary"] });
  };
  const toggle = useMutation({ mutationFn: (p: ShopProductAdmin) => shopAdminApi.updateProduct(p.id, { is_active: !p.is_active }), onSuccess: refresh, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  const remove = useMutation({ mutationFn: (id: string) => shopAdminApi.deleteProduct(id), onSuccess: refresh, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  const bulk = useMutation({
    mutationFn: (action: "show" | "hide" | "delete") => shopAdminApi.bulkProducts(picked, action),
    onSuccess: (r) => { setPicked([]); refresh(); toast.push({ tone: "success", title: `${r.changed} Product${r.changed === 1 ? "" : "s"} Updated` }); },
    onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }),
  });
  const duplicate = useMutation({
    mutationFn: (id: string) => shopAdminApi.duplicateProduct(id),
    onSuccess: (p) => { refresh(); toast.push({ tone: "success", title: "Copy Added", message: "It is hidden and has no stock. Edit it, then show it." }); setEditing(p); },
    onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }),
  });
  const exportCsv = async () => {
    setExporting(true);
    try { saveBlob(await shopAdminApi.exportProducts(), `blussit-products-${new Date().toLocaleDateString("en-CA")}.csv`); } catch (e) { toast.push({ tone: "error", title: getErrorMessage(e) }); } finally { setExporting(false); }
  };
  const tick = (id: string) => setPicked((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]));
  const close = () => {
    setEditing(null);
    if (params.get("new")) setParams({}, { replace: true });
  };
  const meta = (list.data as { meta?: { total_pages?: number; total?: number } } | undefined)?.meta;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Products</h1>
          <p className="text-sm text-[var(--color-text-secondary)]">Everything you sell. Click a row to edit it.</p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" isLoading={exporting} onClick={exportCsv}><Download className="mr-1.5 h-4 w-4" />Export CSV</Button>
          <Button onClick={() => setEditing("new")}><Plus className="mr-1.5 h-4 w-4" />Add Product</Button>
        </div>
      </div>
      {picked.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-xl border border-[#D5DDEA] bg-[#F4F7FB] px-4 py-2.5 text-sm" role="region" aria-label="Selected products">
          <b>{picked.length} Selected</b>
          <Button size="sm" variant="outline" isLoading={bulk.isPending && bulk.variables === "show"} onClick={() => bulk.mutate("show")}>Show In Shop</Button>
          <Button size="sm" variant="outline" isLoading={bulk.isPending && bulk.variables === "hide"} onClick={() => bulk.mutate("hide")}>Hide From Shop</Button>
          <Button size="sm" variant="danger" onClick={async () => (await confirm({ title: `Delete ${picked.length} product${picked.length === 1 ? "" : "s"}?`, message: "They disappear from the shop. Past orders keep their copy.", confirmLabel: "Delete", tone: "danger" })) && bulk.mutate("delete")}>Delete</Button>
          <button type="button" onClick={() => setPicked([])} className="ml-auto text-sm font-semibold underline underline-offset-4">Clear</button>
        </div>
      )}

      <Filters
        search={q}
        onSearch={setQ}
        placeholder="Search name or SKU"
        active={[category, status].filter(Boolean).length}
        onClear={() => { setCategory(""); setStatus(""); setPage(1); }}
      >
        <Select label="Category" compact value={category} onChange={(e) => { setCategory(e.target.value); setPage(1); }}>
          <option value="">All Categories</option>
          {cats.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </Select>
        <Select label="Status" compact value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
          <option value="">Any Status</option>
          <option value="active">Visible</option>
          <option value="hidden">Hidden</option>
          <option value="low">Low Stock</option>
          <option value="out">Out Of Stock</option>
        </Select>
      </Filters>

      <DataTable<ShopProductAdmin>
        data={list.data?.data ?? []}
        isLoading={list.isLoading}
        error={list.error}
        onRetry={list.refetch}
        onRowClick={(p) => setEditing(p)}
        emptyTitle="No Products Found"
        emptyDescription="Add your first product, or change the filters."
        mobileCard={(p) => (
          <div className="flex items-start gap-3 text-sm">
            <input type="checkbox" aria-label={`Select ${p.name}`} checked={picked.includes(p.id)} onClick={(e) => e.stopPropagation()} onChange={() => tick(p.id)} className="mt-3.5 h-4 w-4" />
            <Thumb src={p.thumbnail ?? p.images[0]} className="h-12 w-12" />
            <div className="min-w-0 flex-1">
              <p className="flex items-center gap-1 font-semibold">{p.name}{p.is_featured && <Star className="h-3.5 w-3.5 fill-amber-400 text-amber-400" aria-label="Featured" />}</p>
              <p className="text-xs text-gray-500">{p.sku}{p.size_label ? ` · ${p.size_label}` : ""} · {catName(p.category_id)}</p>
              {!!p.siblings?.length && <p className="text-xs text-gray-500">Also: {p.siblings.map((s) => s.size_label || s.name).join(", ")}</p>}
              <p className="mt-1 font-mono-num font-semibold">{INR(p.price)}{p.mrp ? <span className="ml-1.5 text-xs font-normal text-gray-400 line-through">{INR(p.mrp)}</span> : null}</p>
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5"><StockBadge p={p} /><Badge tone={p.is_active ? "success" : "neutral"}>{p.is_active ? "Visible" : "Hidden"}</Badge></div>
            </div>
          </div>
        )}
        columns={[
          { header: "Select", className: "w-10", accessor: (p) => <input type="checkbox" aria-label={`Select ${p.name}`} checked={picked.includes(p.id)} onClick={(e) => e.stopPropagation()} onChange={() => tick(p.id)} className="h-4 w-4" /> },
          { header: "Product", accessor: (p) => (
            <div className="flex items-center gap-3">
              <Thumb src={p.thumbnail ?? p.images[0]} className="h-11 w-11" />
              <div className="min-w-0">
                <p className="flex items-center gap-1 truncate font-medium">{p.name}{p.is_featured && <Star className="h-3.5 w-3.5 fill-amber-400 text-amber-400" aria-label="Featured" />}</p>
                <p className="text-xs text-[var(--color-text-secondary)]">{p.sku}{p.size_label ? ` · ${p.size_label}` : ""}</p>
                {!!p.siblings?.length && (
                  <p className="truncate text-xs text-[var(--color-text-secondary)]">
                    Also comes in:{" "}
                    {p.siblings.map((s, i) => (
                      <span key={s.id}>
                        {i > 0 && ", "}
                        <button type="button" onClick={(e) => { e.stopPropagation(); setQ(s.name); }} className="underline underline-offset-2 hover:text-[var(--color-primary)]">{s.size_label || s.name}</button>
                      </span>
                    ))}
                  </p>
                )}
              </div>
            </div>
          ) },
          { header: "Category", accessor: (p) => catName(p.category_id) },
          { header: "Price", accessor: (p) => <span className="font-mono-num">{INR(p.price)}{p.mrp ? <span className="ml-1.5 text-xs text-gray-400 line-through">{INR(p.mrp)}</span> : null}</span> },
          { header: "Stock", accessor: (p) => <StockBadge p={p} /> },
          { header: "Status", accessor: (p) => <Badge tone={p.is_active ? "success" : "neutral"}>{p.is_active ? "Visible" : "Hidden"}</Badge> },
          { header: "", className: "text-right", accessor: (p) => (
            <div className="flex justify-end gap-1" onClick={(e) => e.stopPropagation()}>
              <Button variant="ghost" size="sm" aria-label="Edit" onClick={() => setEditing(p)}><Pencil className="h-3.5 w-3.5" /></Button>
              <Button variant="ghost" size="sm" aria-label="Add another size of this product" title="Add Another Size" onClick={() => setEditing(newSizeOf(p))}><Layers className="h-3.5 w-3.5" /></Button>
              <Button variant="ghost" size="sm" aria-label="Duplicate" onClick={() => duplicate.mutate(p.id)}><Copy className="h-3.5 w-3.5" /></Button>
              <Button variant="ghost" size="sm" aria-label={p.is_active ? "Hide from shop" : "Show in shop"} onClick={() => toggle.mutate(p)}>{p.is_active ? <Eye className="h-3.5 w-3.5" /> : <EyeOff className="h-3.5 w-3.5 opacity-50" />}</Button>
              <Button variant="ghost" size="sm" aria-label="Delete" onClick={async () => (await confirm({ title: `Delete "${p.name}"?`, message: "It disappears from the shop. Past orders keep their copy.", tone: "danger" })) && remove.mutate(p.id)}><Trash2 className="h-3.5 w-3.5 text-[var(--color-error)]" /></Button>
            </div>
          ) },
        ]}
      />

      {(meta?.total_pages ?? 1) > 1 && (
        <div className="flex items-center justify-between text-sm">
          <span className="text-[var(--color-text-secondary)]">{meta?.total} products</span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
            <Button variant="outline" size="sm" disabled={page >= (meta?.total_pages ?? 1)} onClick={() => setPage(page + 1)}>Next</Button>
          </div>
        </div>
      )}

      {editing && <ProductEditor key={editing === "new" ? "new" : editing.id} product={editing} onClose={close} />}
    </div>
  );
}
