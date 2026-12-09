import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, Check, EyeOff, MessageSquareReply, Star, Trash2 } from "lucide-react";
import { Badge, Button, EmptyState, Input, Modal, Select, Spinner } from "../../../components/ui";
import { SegmentedTabs } from "../../../components/ui/SegmentedTabs";
import { getErrorMessage } from "../../../lib/api-client";
import { useConfirm } from "../../../context/ConfirmContext";
import { useToast } from "../../../context/ToastContext";
import { shopAdminApi, type ShopReview } from "../../../api/shopAdmin";

const Stars = ({ n }: { n: number }) => (
  <span className="inline-flex" aria-label={`${n} out of 5`}>
    {[1, 2, 3, 4, 5].map((i) => <Star key={i} className={`h-4 w-4 ${i <= n ? "fill-amber-400 text-amber-400" : "text-gray-300"}`} />)}
  </span>
);

function AddReview({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["shop-products-pick"], queryFn: () => shopAdminApi.products({ page_size: 100 }) });
  const [pid, setPid] = useState("");
  const [name, setName] = useState("");
  const [rating, setRating] = useState(5);
  const [body, setBody] = useState("");
  const [err, setErr] = useState("");
  const save = useMutation({ mutationFn: () => shopAdminApi.addReview(pid, { reviewer_name: name.trim(), rating, body: body.trim() }), onSuccess: () => { qc.invalidateQueries({ queryKey: ["shop-reviews"] }); onClose(); }, onError: (e) => setErr(getErrorMessage(e)) });
  return (
    <Modal open onClose={onClose} title="Add A Review">
      <div className="space-y-4">
        <p className="text-sm text-[var(--color-text-secondary)]">For feedback you got on WhatsApp or in person. It is published straight away.</p>
        <Select label="Product" value={pid} onChange={(e) => setPid(e.target.value)}>
          <option value="">Choose A Product</option>
          {(data?.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
        <Input label="Customer Name" value={name} onChange={(e) => setName(e.target.value)} maxLength={60} />
        <div>
          <p className="mb-1.5 text-sm font-medium">Rating</p>
          <div className="flex gap-1">{[1, 2, 3, 4, 5].map((i) => <button key={i} type="button" aria-label={`${i} stars`} onClick={() => setRating(i)}><Star className={`h-7 w-7 ${i <= rating ? "fill-amber-400 text-amber-400" : "text-gray-300"}`} /></button>)}</div>
        </div>
        <div>
          <label className="mb-1.5 block text-sm font-medium" htmlFor="rv-body">Review</label>
          <textarea id="rv-body" rows={3} value={body} onChange={(e) => setBody(e.target.value)} maxLength={1500} className="w-full rounded-xl border border-[#D5DDEA] px-3 py-2.5 text-sm outline-none focus:border-[var(--color-primary)]" />
        </div>
        {err && <p className="text-sm text-[var(--color-error)]" role="alert">{err}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button isLoading={save.isPending} disabled={!pid || name.trim().length < 2} onClick={() => save.mutate()}>Add Review</Button>
        </div>
      </div>
    </Modal>
  );
}

function Reply({ r, onClose }: { r: ShopReview; onClose: () => void }) {
  const qc = useQueryClient();
  const [text, setText] = useState(r.admin_reply ?? "");
  const [err, setErr] = useState("");
  const save = useMutation({ mutationFn: () => shopAdminApi.moderateReview(r.id, { admin_reply: text.trim() }), onSuccess: () => { qc.invalidateQueries({ queryKey: ["shop-reviews"] }); onClose(); }, onError: (e) => setErr(getErrorMessage(e)) });
  return (
    <Modal open onClose={onClose} title={`Reply To ${r.reviewer_name}`}>
      <div className="space-y-4">
        <textarea aria-label="Your reply" rows={4} value={text} onChange={(e) => setText(e.target.value)} maxLength={600} className="w-full rounded-xl border border-[#D5DDEA] px-3 py-2.5 text-sm outline-none focus:border-[var(--color-primary)]" />
        {err && <p className="text-sm text-[var(--color-error)]" role="alert">{err}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button isLoading={save.isPending} disabled={!text.trim()} onClick={() => save.mutate()}>Save Reply</Button>
        </div>
      </div>
    </Modal>
  );
}

export default function AdminShopReviewsPage() {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const toast = useToast();
  const [status, setStatus] = useState<"pending" | "approved" | "hidden" | "all">("pending");
  const [adding, setAdding] = useState(false);
  const [replying, setReplying] = useState<ShopReview | null>(null);
  const [page, setPage] = useState(1);
  const { data, isLoading } = useQuery({ queryKey: ["shop-reviews", status, page], queryFn: () => shopAdminApi.reviews({ status: status === "all" ? "" : status, page, page_size: 20 }), placeholderData: (p) => p });
  const meta = (data as { meta?: { total_pages?: number; total?: number } } | undefined)?.meta;
  const refresh = () => { qc.invalidateQueries({ queryKey: ["shop-reviews"] }); qc.invalidateQueries({ queryKey: ["shop-summary"] }); };
  const decide = useMutation({ mutationFn: (v: { id: string; status: string }) => shopAdminApi.moderateReview(v.id, { status: v.status }), onSuccess: refresh, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  const remove = useMutation({ mutationFn: (id: string) => shopAdminApi.deleteReview(id), onSuccess: refresh, onError: (e) => toast.push({ tone: "error", title: getErrorMessage(e) }) });
  const rows = data?.data ?? [];
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Product Reviews</h1>
          <p className="text-sm text-[var(--color-text-secondary)]">Customers can review a product only after it is delivered. New reviews wait here for your approval.</p>
        </div>
        <Button onClick={() => setAdding(true)}>Add A Review</Button>
      </div>
      <SegmentedTabs label="Review status" value={status} onChange={(v) => { setStatus(v); setPage(1); }} tabs={[{ key: "pending", label: "To Approve" }, { key: "approved", label: "Published" }, { key: "hidden", label: "Hidden" }, { key: "all", label: "All" }] as const} />
      {isLoading ? <Spinner /> : rows.length === 0 ? <EmptyState title="No Reviews Here" description="Nothing to show for this filter." /> : (
        <ul className="space-y-3">
          {rows.map((r) => (
            <li key={r.id} className="rounded-xl border border-[#E4E9F1] bg-white p-4">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <Stars n={r.rating} />
                <span className="font-semibold">{r.reviewer_name}</span>
                {r.verified_purchase && <span className="inline-flex items-center gap-1 text-xs text-green-700"><BadgeCheck className="h-3.5 w-3.5" />Verified Buyer</span>}
                <Badge tone={r.status === "approved" ? "success" : r.status === "pending" ? "warning" : "neutral"}>{r.status === "approved" ? "Published" : r.status === "pending" ? "To Approve" : "Hidden"}</Badge>
                <span className="text-xs text-gray-500">on {r.product_name}</span>
              </div>
              {r.title && <p className="mt-2 font-medium">{r.title}</p>}
              {r.body && <p className="mt-1 text-sm text-gray-700">{r.body}</p>}
              {r.admin_reply && <p className="mt-2 rounded-lg bg-gray-50 px-3 py-2 text-sm"><b>Your reply:</b> {r.admin_reply}</p>}
              <div className="mt-3 flex flex-wrap gap-2">
                {r.status !== "approved" && <Button size="sm" onClick={() => decide.mutate({ id: r.id, status: "approved" })}><Check className="mr-1 h-3.5 w-3.5" />Publish</Button>}
                {r.status !== "hidden" && <Button size="sm" variant="outline" onClick={() => decide.mutate({ id: r.id, status: "hidden" })}><EyeOff className="mr-1 h-3.5 w-3.5" />Hide</Button>}
                <Button size="sm" variant="outline" onClick={() => setReplying(r)}><MessageSquareReply className="mr-1 h-3.5 w-3.5" />{r.admin_reply ? "Edit Reply" : "Reply"}</Button>
                <Button size="sm" variant="ghost" aria-label="Delete review" onClick={async () => (await confirm({ title: "Delete this review?", tone: "danger" })) && remove.mutate(r.id)}><Trash2 className="h-3.5 w-3.5 text-[var(--color-error)]" /></Button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {(meta?.total_pages ?? 1) > 1 && (
        <div className="flex items-center justify-between text-sm">
          <span className="text-[var(--color-text-secondary)]">{meta?.total} reviews</span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
            <Button variant="outline" size="sm" disabled={page >= (meta?.total_pages ?? 1)} onClick={() => setPage(page + 1)}>Next</Button>
          </div>
        </div>
      )}
      {adding && <AddReview onClose={() => setAdding(false)} />}
      {replying && <Reply r={replying} onClose={() => setReplying(null)} />}
    </div>
  );
}
