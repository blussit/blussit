import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, MessageCircle, Phone, Send } from "lucide-react";
import { Badge, Button, DataTable, Modal } from "../../../components/ui";
import { getErrorMessage } from "../../../lib/api-client";
import { useToast } from "../../../context/ToastContext";
import { Thumb } from "../../../components/admin/shop/Thumb";
import { shopAdminApi, type AbandonedCart } from "../../../api/shopAdmin";

const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

// Per-browser "have I looked at this one" — this list is checked by one or two admins at a time,
// so a shared read receipt isn't worth a server round-trip; last-seen-per-customer in localStorage
// is enough to stop a recovered cart from looking new forever once someone's actually opened it.
const SEEN_KEY = "blussit:cart-recovery-seen";
function loadSeen(): Record<string, string> {
  try {
    return JSON.parse(localStorage.getItem(SEEN_KEY) || "{}");
  } catch {
    return {};
  }
}

/** "3h ago", "2d ago" — coarse on purpose, this list is about "recently or a while back", not the minute. */
function timeAgo(iso: string): string {
  const mins = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  if (mins < 1) return "Just now";
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return `${Math.round(hrs / 24)}d ago`;
}

/** wa.me link for an Indian 10-digit mobile number, to open a chat manually (not the templated reminder). */
function waLink(phone: string): string {
  const digits = phone.replace(/\D/g, "");
  return `https://wa.me/${digits.length === 10 ? `91${digits}` : digits}`;
}

export default function AdminShopCartsPage() {
  const qc = useQueryClient();
  const toast = useToast();
  const [page, setPage] = useState(1);
  const [seen, setSeen] = useState<Record<string, string>>(loadSeen);
  const [viewing, setViewing] = useState<AbandonedCart | null>(null);
  const list = useQuery({ queryKey: ["shop-carts", page], queryFn: () => shopAdminApi.carts({ page, page_size: 20 }), placeholderData: (prev) => prev });
  const meta = (list.data as { meta?: { total_pages?: number; total?: number } } | undefined)?.meta;
  const isUnread = (row: AbandonedCart) => !seen[row.customer_id] || new Date(row.updated_at) > new Date(seen[row.customer_id]);
  const openCart = (row: AbandonedCart) => {
    setSeen((cur) => {
      const next = { ...cur, [row.customer_id]: new Date().toISOString() };
      try {
        localStorage.setItem(SEEN_KEY, JSON.stringify(next));
      } catch {
        /* storage blocked: this cart just looks "new" again next visit, nothing breaks */
      }
      return next;
    });
    setViewing(row);
  };
  const remind = useMutation({
    mutationFn: (customerId: string) => shopAdminApi.remindCart(customerId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["shop-carts"] });
      toast.push({ tone: "success", title: "Reminder Sent", message: "They'll see it on WhatsApp." });
    },
    onError: (e) => toast.push({ tone: "error", title: "Couldn't Send The Reminder", message: getErrorMessage(e) }),
  });

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-bold">Cart Recovery</h1>
        <p className="text-sm text-[var(--color-text-secondary)]">Signed-in customers with something still sitting in their cart. Nudge them on WhatsApp, or call them yourself.</p>
      </div>

      <DataTable<AbandonedCart>
        data={list.data?.data ?? []}
        isLoading={list.isLoading}
        error={list.error}
        onRetry={list.refetch}
        onRowClick={openCart}
        emptyTitle="No Carts Waiting"
        emptyDescription="Everyone signed in has either checked out or has an empty cart."
        mobileCard={(row) => (
          <div className="space-y-2 text-sm">
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">
                <p className="flex items-center gap-1.5 truncate font-semibold">
                  {isUnread(row) && <span className="h-2 w-2 shrink-0 rounded-full bg-red-500" aria-label="New" />}
                  {row.customer_name}
                </p>
                <p className="text-xs text-gray-500">{row.phone} · {timeAgo(row.updated_at)}</p>
              </div>
              <span className="shrink-0 font-mono-num font-semibold">{INR(row.cart_value)}</span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {row.items.map((i) => <Thumb key={i.id} src={i.image} className="h-9 w-9" />)}
            </div>
            <div className="flex flex-wrap items-center gap-1.5" onClick={(e) => e.stopPropagation()}>
              <Button size="sm" variant="outline" onClick={() => window.open(`tel:${row.phone}`)}><Phone className="mr-1.5 h-3.5 w-3.5" />Call</Button>
              <Button size="sm" variant="outline" onClick={() => window.open(waLink(row.phone), "_blank", "noopener,noreferrer")}><MessageCircle className="mr-1.5 h-3.5 w-3.5" />Chat</Button>
              <Button size="sm" isLoading={remind.isPending && remind.variables === row.customer_id} disabled={row.marketing_opt_out} onClick={() => remind.mutate(row.customer_id)}><Send className="mr-1.5 h-3.5 w-3.5" />Remind</Button>
            </div>
            {row.last_reminded_at && <p className="text-xs text-gray-500">Last reminded {timeAgo(row.last_reminded_at)}</p>}
          </div>
        )}
        columns={[
          { header: "Customer", accessor: (row) => (
            <div className="min-w-0">
              <p className="flex items-center gap-1.5 truncate font-medium">
                {isUnread(row) && <span className="h-2 w-2 shrink-0 rounded-full bg-red-500" aria-label="New" />}
                {row.customer_name}
              </p>
              <p className="text-xs text-[var(--color-text-secondary)]">{row.phone}</p>
              {row.marketing_opt_out && <Badge tone="neutral">Opted Out Of Reminders</Badge>}
            </div>
          ) },
          { header: "In Their Cart", accessor: (row) => (
            <div className="flex items-center gap-2">
              <div className="flex -space-x-2">
                {row.items.slice(0, 4).map((i) => <Thumb key={i.id} src={i.image} className="h-9 w-9 border-2 border-white" />)}
              </div>
              <span className="text-xs text-[var(--color-text-secondary)]">{row.item_count} item{row.item_count === 1 ? "" : "s"}{row.items.length > 4 ? ` (+${row.items.length - 4} more)` : ""}</span>
            </div>
          ) },
          { header: "Cart Value", accessor: (row) => <span className="font-mono-num font-semibold">{INR(row.cart_value)}</span> },
          { header: "Last Active", accessor: (row) => timeAgo(row.updated_at) },
          { header: "Last Reminded", accessor: (row) => (row.last_reminded_at ? timeAgo(row.last_reminded_at) : <span className="text-[var(--color-text-secondary)]">Never</span>) },
          { header: "", className: "text-right", accessor: (row) => (
            <div className="flex justify-end gap-1" onClick={(e) => e.stopPropagation()}>
              <Button variant="ghost" size="sm" aria-label="Call" title="Call" onClick={() => window.open(`tel:${row.phone}`)}><Phone className="h-3.5 w-3.5" /></Button>
              <Button variant="ghost" size="sm" aria-label="Open WhatsApp chat" title="Open WhatsApp chat" onClick={() => window.open(waLink(row.phone), "_blank", "noopener,noreferrer")}><MessageCircle className="h-3.5 w-3.5" /></Button>
              <Button size="sm" isLoading={remind.isPending && remind.variables === row.customer_id} disabled={row.marketing_opt_out} title={row.marketing_opt_out ? "They've opted out of WhatsApp reminders" : "Send a WhatsApp reminder"} onClick={() => remind.mutate(row.customer_id)}><Send className="mr-1.5 h-3.5 w-3.5" />Remind</Button>
            </div>
          ) },
        ]}
      />

      {(meta?.total_pages ?? 1) > 1 && (
        <div className="flex items-center justify-between text-sm">
          <span className="text-[var(--color-text-secondary)]">{meta?.total} carts</span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
            <Button variant="outline" size="sm" disabled={page >= (meta?.total_pages ?? 1)} onClick={() => setPage(page + 1)}>Next</Button>
          </div>
        </div>
      )}

      {viewing && (
        <Modal open onClose={() => setViewing(null)} title={`${viewing.customer_name}'s Cart`} maxWidth="max-w-lg">
          <div className="space-y-3">
            {viewing.items.map((i) => (
              <div key={i.id} className="flex items-center gap-3 rounded-xl border border-[#E4E9F1] p-2.5">
                <Thumb src={i.image} className="h-14 w-14" />
                <div className="min-w-0 flex-1">
                  <p className="truncate font-medium">{i.name}</p>
                  <p className="text-sm text-[var(--color-text-secondary)]">Qty {i.qty} · {INR(i.price)} each</p>
                </div>
                <a href={i.url} target="_blank" rel="noopener noreferrer" className="flex shrink-0 items-center gap-1 text-sm font-semibold text-[var(--color-primary)] underline underline-offset-4">
                  View<ExternalLink className="h-3.5 w-3.5" />
                </a>
              </div>
            ))}
            <div className="flex justify-between border-t border-[#E4E9F1] pt-3 text-sm font-semibold">
              <span>Cart Value</span><span>{INR(viewing.cart_value)}</span>
            </div>
            <div className="flex justify-end">
              <Button variant="outline" onClick={() => setViewing(null)}>Close</Button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}
