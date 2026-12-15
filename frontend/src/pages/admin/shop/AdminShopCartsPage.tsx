import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MessageCircle, Phone, Send } from "lucide-react";
import { Badge, Button, DataTable } from "../../../components/ui";
import { getErrorMessage } from "../../../lib/api-client";
import { useToast } from "../../../context/ToastContext";
import { Thumb } from "../../../components/admin/shop/Thumb";
import { shopAdminApi, type AbandonedCart } from "../../../api/shopAdmin";

const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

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
  const list = useQuery({ queryKey: ["shop-carts", page], queryFn: () => shopAdminApi.carts({ page, page_size: 20 }), placeholderData: (prev) => prev });
  const meta = (list.data as { meta?: { total_pages?: number; total?: number } } | undefined)?.meta;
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
        emptyTitle="No Carts Waiting"
        emptyDescription="Everyone signed in has either checked out or has an empty cart."
        mobileCard={(row) => (
          <div className="space-y-2 text-sm">
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">
                <p className="truncate font-semibold">{row.customer_name}</p>
                <p className="text-xs text-gray-500">{row.phone} · {timeAgo(row.updated_at)}</p>
              </div>
              <span className="shrink-0 font-mono-num font-semibold">{INR(row.cart_value)}</span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {row.items.map((i) => <Thumb key={i.id} src={i.image} className="h-9 w-9" />)}
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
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
              <p className="truncate font-medium">{row.customer_name}</p>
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
    </div>
  );
}
