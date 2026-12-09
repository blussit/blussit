import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { History, Minus, Plus, Search } from "lucide-react";
import { Button, DataTable, Input, Modal, Select } from "../../../components/ui";
import { SegmentedTabs } from "../../../components/ui/SegmentedTabs";
import { getErrorMessage } from "../../../lib/api-client";
import { shopAdminApi, type ShopProductAdmin, type StockMove } from "../../../api/shopAdmin";
import { StockBadge } from "./AdminShopProductsPage";

const REASONS: Record<string, string> = { restock: "New Stock Received", adjustment: "Count Correction", damage: "Damaged Or Lost", return: "Customer Return", correction: "Entry Mistake", sale: "Sold In An Order", order_cancel: "Order Cancelled Or Expired" };
const ADD_REASONS = ["restock", "adjustment", "return", "correction"];
const REMOVE_REASONS = ["damage", "adjustment", "correction"];
const when = (iso: string) => new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", hour12: true });

function Adjust({ p, onClose }: { p: ShopProductAdmin; onClose: () => void }) {
  const qc = useQueryClient();
  const [mode, setMode] = useState<"add" | "remove">("add");
  const [qty, setQty] = useState("");
  const [reason, setReason] = useState("restock");
  const [note, setNote] = useState("");
  const [err, setErr] = useState("");
  const n = Math.floor(Number(qty));
  const save = useMutation({
    mutationFn: () => shopAdminApi.adjustStock(p.id, { delta: mode === "add" ? n : -n, reason, note: note.trim() }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["shop-products"] });
      qc.invalidateQueries({ queryKey: ["shop-summary"] });
      onClose();
    },
    onError: (e) => setErr(getErrorMessage(e)),
  });
  return (
    <Modal open onClose={onClose} title={`Update Stock: ${p.name}`}>
      <div className="space-y-4">
        <p className="text-sm text-[var(--color-text-secondary)]">In stock now: <b className="text-[var(--color-text-primary)]">{p.stock_qty}</b></p>
        <div className="grid grid-cols-2 gap-2">
          {([["add", "Add Units", Plus, "restock"], ["remove", "Remove Units", Minus, "damage"]] as const).map(([m, label, Icon, r]) => (
            <button key={m} type="button" aria-pressed={mode === m} onClick={() => { setMode(m); setReason(r); }} className={`flex h-11 items-center justify-center gap-1.5 rounded-xl border-2 text-sm font-semibold ${mode === m ? "border-[#0E1A33] bg-[#EEF3FA]" : "border-gray-200"}`}>
              <Icon className="h-4 w-4" />{label}
            </button>
          ))}
        </div>
        <Input label="How Many Units" type="number" min={1} value={qty} onChange={(e) => setQty(e.target.value)} />
        <Select label="Reason" value={reason} onChange={(e) => setReason(e.target.value)}>
          {Object.entries(REASONS).filter(([k]) => (mode === "add" ? ADD_REASONS : REMOVE_REASONS).includes(k)).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </Select>
        <Input label="Note (Optional)" value={note} onChange={(e) => setNote(e.target.value)} maxLength={200} placeholder="Supplier, PO number, who counted" />
        {mode === "remove" && n > p.stock_qty && <p className="text-sm text-[var(--color-error)]">You only have {p.stock_qty} in stock.</p>}
        {err && <p className="text-sm text-[var(--color-error)]" role="alert">{err}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button isLoading={save.isPending} disabled={!(n >= 1) || (mode === "remove" && n > p.stock_qty)} onClick={() => save.mutate()}>Save</Button>
        </div>
      </div>
    </Modal>
  );
}

function Ledger({ p, onClose }: { p: ShopProductAdmin; onClose: () => void }) {
  const { data = [], isLoading } = useQuery({ queryKey: ["shop-stock-moves", p.id], queryFn: () => shopAdminApi.stockMoves(p.id) });
  return (
    <Modal open onClose={onClose} title={`Stock History: ${p.name}`} maxWidth="max-w-2xl">
      <DataTable<StockMove>
        data={data}
        isLoading={isLoading}
        emptyTitle="No Changes Yet"
        columns={[
          { header: "When", accessor: (m) => when(m.created_at) },
          { header: "Change", accessor: (m) => <b className={m.delta > 0 ? "text-green-700" : "text-red-700"}>{m.delta > 0 ? `+${m.delta}` : m.delta}</b> },
          { header: "Reason", accessor: (m) => <span>{REASONS[m.reason] ?? m.reason}{m.note ? <span className="block text-xs text-gray-500">{m.note}</span> : null}</span> },
          { header: "Left", accessor: (m) => m.qty_after },
        ]}
      />
    </Modal>
  );
}

export default function AdminShopStockPage() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const [adjust, setAdjust] = useState<ShopProductAdmin | null>(null);
  const [ledger, setLedger] = useState<ShopProductAdmin | null>(null);
  const [q, setQ] = useState("");
  const [dq, setDq] = useState("");
  useEffect(() => { const t = setTimeout(() => setDq(q), 300); return () => clearTimeout(t); }, [q]);
  const list = useQuery({ queryKey: ["shop-products", "stock", status, dq], queryFn: () => shopAdminApi.products({ status, q: dq, page_size: 100 }), placeholderData: (prev) => prev });
  const rows = (list.data?.data ?? []).filter((p) => p.track_stock || status === "");
  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-bold">Stock</h1>
        <p className="text-sm text-[var(--color-text-secondary)]">Add or remove units. Every change is logged with a reason.</p>
      </div>
      <SegmentedTabs
        label="Stock filter"
        value={status || "all"}
        onChange={(v) => setParams(v === "all" ? {} : { status: v }, { replace: true })}
        tabs={[{ key: "all", label: "All" }, { key: "low", label: "Low" }, { key: "out", label: "Out" }] as const}
      />
      <div className="relative max-w-md">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400" aria-hidden="true" />
        <Input aria-label="Search products" placeholder="Search name or SKU" value={q} onChange={(e) => setQ(e.target.value)} className="pl-9" />
      </div>
      <DataTable<ShopProductAdmin>
        data={rows}
        mobileCard={(p) => (
          <div className="flex items-center gap-3 text-sm">
            {p.images[0] ? <img src={p.images[0]} alt="" className="h-11 w-11 shrink-0 rounded-lg object-cover" /> : <span className="h-11 w-11 shrink-0 rounded-lg bg-gray-100" />}
            <div className="min-w-0 flex-1"><p className="font-semibold">{p.name}</p><p className="text-xs text-gray-500">{p.sku}</p><div className="mt-1"><StockBadge p={p} /></div></div>
            <div className="flex shrink-0 flex-col items-end gap-1.5" onClick={(e) => e.stopPropagation()}>
              <Button size="sm" disabled={!p.track_stock} onClick={() => setAdjust(p)}>Update</Button>
              <Button size="sm" variant="ghost" aria-label="History" onClick={() => setLedger(p)}><History className="h-4 w-4" /></Button>
            </div>
          </div>
        )}
        isLoading={list.isLoading}
        error={list.error}
        onRetry={list.refetch}
        emptyTitle={status || dq ? "Nothing Here" : "No Products Yet"}
        emptyDescription={dq ? "No product matches that search." : status ? "Every product is above its alert level." : "Add a product first."}
        columns={[
          { header: "Product", accessor: (p) => <div className="flex items-center gap-3">{p.images[0] ? <img src={p.images[0]} alt="" className="h-10 w-10 rounded-lg object-cover" /> : <span className="h-10 w-10 rounded-lg bg-gray-100" />}<div><p className="font-medium">{p.name}</p><p className="text-xs text-gray-500">{p.sku}</p></div></div> },
          { header: "In Stock", accessor: (p) => <span className="font-mono-num text-base font-bold">{p.track_stock ? p.stock_qty : "—"}</span> },
          { header: "Alert At", accessor: (p) => (p.track_stock ? p.low_stock_threshold : "—") },
          { header: "Status", accessor: (p) => <StockBadge p={p} /> },
          { header: "", className: "text-right", accessor: (p) => (
            <div className="flex justify-end gap-1.5">
              <Button size="sm" disabled={!p.track_stock} onClick={() => setAdjust(p)}>Update</Button>
              <Button size="sm" variant="ghost" aria-label="History" onClick={() => setLedger(p)}><History className="h-4 w-4" /></Button>
            </div>
          ) },
        ]}
      />
      {adjust && <Adjust key={adjust.id} p={adjust} onClose={() => setAdjust(null)} />}
      {ledger && <Ledger p={ledger} onClose={() => setLedger(null)} />}
    </div>
  );
}
