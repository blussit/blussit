import { useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Power, Trash2 } from "lucide-react";
import { adminCouponApi } from "../../api/admin";
import { Badge, Button, DataTable, Input, Modal, Select, Switch } from "../../components/ui";
import { useConfirm } from "../../context/ConfirmContext";
import { useToast } from "../../context/ToastContext";
import { Pager } from "../../components/shared/ListControls";
import { CouponTabs } from "../../components/admin/CouponTabs";
import { CouponRulesFields, emptyRules, rulesFromRecord, rulesToPayload, type RulesForm } from "../../components/admin/CouponRulesFields";
import { appliesText } from "./AdminCouponBundlesPage";
import { getErrorMessage } from "../../lib/api-client";
import { format } from "../../lib/date";
import type { Coupon, CouponStatus } from "../../types";

// The server derives the status (expired / used up / scheduled / switched
// off / active) — here it only picks a badge tone. Expired and Used Up read
// as "ended" (neutral / warning), Inactive is the admin's own switch.
const STATUS_TONE: Record<CouponStatus, "success" | "neutral" | "warning" | "error" | "info"> = {
  active: "success",
  scheduled: "info",
  inactive: "neutral",
  used_up: "warning",
  expired: "error",
};
const STATUS_FILTERS: { value: "" | CouponStatus; label: string }[] = [
  { value: "", label: "All Statuses" },
  { value: "active", label: "Active" },
  { value: "scheduled", label: "Scheduled" },
  { value: "inactive", label: "Inactive" },
  { value: "used_up", label: "Used Up" },
  { value: "expired", label: "Expired" },
];

const emptyForm = {
  code: "",
  description: "",
  offer_kind: "standard" as "standard" | "free_addon_with_service",
  coupon_type: "flat" as "flat" | "percentage",
  value: 0,
  min_order_value: 0,
  eligible_service_keywords: "",
  free_addon_keywords: "",
  valid_from: "",
  valid_until: "",
  max_discount_amount: "",
  total_usage_limit: "",
  usage_limit_per_user: "1",
  is_public: true,
};

export default function AdminCouponsPage() {
  const queryClient = useQueryClient();
  const confirm = useConfirm();
  const { push: pushToast } = useToast();
  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState<"" | CouponStatus>("");
  const { data, isLoading, isFetching, error: listError, refetch } = useQuery({
    queryKey: ["admin-coupons", page, statusFilter],
    queryFn: () => adminCouponApi.list({ page, page_size: 30, ...(statusFilter ? { status: statusFilter } : {}) }),
    placeholderData: keepPreviousData,
  });
  const [open, setOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState(emptyForm);
  const [rules, setRules] = useState<RulesForm>(emptyRules);
  const [error, setError] = useState("");

  const closeModal = () => {
    setOpen(false);
    setEditingId(null);
    setForm(emptyForm);
    setRules(emptyRules);
    setError("");
  };

  const openCreate = () => {
    setEditingId(null);
    setForm(emptyForm);
    setRules(emptyRules);
    setOpen(true);
  };

  // ISO strings from the API come back with a full timestamp (and whatever
  // offset the DB stored) — the date <input> only ever wants the
  // YYYY-MM-DD part, same convention the create form's own comment below
  // documents for the other direction.
  const openEdit = (c: Coupon) => {
    setEditingId(c.id);
    setForm({
      code: c.code,
      description: c.description || "",
      offer_kind: c.offer_kind || "standard",
      coupon_type: c.coupon_type,
      value: c.value,
      min_order_value: c.min_order_value,
      eligible_service_keywords: (c.eligible_service_keywords || []).join(", "),
      free_addon_keywords: (c.free_addon_keywords || []).join(", "),
      valid_from: c.valid_from.slice(0, 10),
      valid_until: c.valid_until.slice(0, 10),
      max_discount_amount: c.max_discount_amount != null ? String(c.max_discount_amount) : "",
      total_usage_limit: c.total_usage_limit != null ? String(c.total_usage_limit) : "",
      usage_limit_per_user: String(c.usage_limit_per_user ?? 1),
      is_public: !!c.is_public,
    });
    setRules(rulesFromRecord(c));
    setOpen(true);
  };

  const buildPayload = () => ({
    ...(rulesToPayload(rules).fields ?? {}),
    max_discount_amount: form.coupon_type === "percentage" && form.max_discount_amount ? Number(form.max_discount_amount) : null,
    total_usage_limit: form.total_usage_limit ? Number(form.total_usage_limit) : null,
    usage_limit_per_user: Math.max(1, Number(form.usage_limit_per_user) || 1),
    // null (not omitted) so a cleared description actually clears.
    description: form.description.trim() || null,
    is_public: form.is_public,
    offer_kind: form.offer_kind,
    coupon_type: form.coupon_type,
    value: form.offer_kind === "free_addon_with_service" ? 0 : form.value,
    min_order_value: form.min_order_value,
    eligible_service_keywords: form.offer_kind === "free_addon_with_service" ? form.eligible_service_keywords.split(",").map((x) => x.trim()).filter(Boolean) : [],
    free_addon_keywords: form.offer_kind === "free_addon_with_service" ? form.free_addon_keywords.split(",").map((x) => x.trim()).filter(Boolean) : [],
    // Sent as explicit IST-offset strings, not new Date(...).toISOString()
    // — that parses a plain "YYYY-MM-DD" input as UTC midnight, which is
    // 5.5h later than intended for "start of this IST business day".
    // valid_until is end-of-day (23:59:59), not midnight-start, so a
    // coupon stays valid through its entire stated last day.
    valid_from: `${form.valid_from}T00:00:00+05:30`,
    valid_until: `${form.valid_until}T23:59:59+05:30`,
  });

  const createMutation = useMutation({
    mutationFn: () => adminCouponApi.create({ code: form.code, ...buildPayload() }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin-coupons"] });
      closeModal();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const updateMutation = useMutation({
    mutationFn: () => adminCouponApi.update(editingId as string, buildPayload()),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin-coupons"] });
      closeModal();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const toggleActiveMutation = useMutation({
    mutationFn: (c: Coupon) => adminCouponApi.update(c.id, { is_active: !c.is_active }),
    onSuccess: (c) => {
      queryClient.invalidateQueries({ queryKey: ["admin-coupons"] });
      if (!c.is_active) pushToast({ tone: "success", title: `${c.code} switched off` });
      else if (c.status === "expired") pushToast({ tone: "warning", title: `${c.code} is switched on but has expired`, message: "Extend its end date to make it live." });
      else if (c.status === "used_up") pushToast({ tone: "warning", title: `${c.code} is switched on but fully used`, message: "Raise its total uses to make it live." });
      else if (c.status === "scheduled") pushToast({ tone: "info", title: `${c.code} is switched on`, message: "It goes live on its start date." });
      else pushToast({ tone: "success", title: `${c.code} is live` });
    },
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => adminCouponApi.remove(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin-coupons"] });
      pushToast({ tone: "success", title: "Coupon deleted" });
    },
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Coupons</h1>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">Create promotional discounts and offer codes.</p>
        </div>
        <Button onClick={openCreate}>
          <Plus className="h-4 w-4" /> Add Coupon
        </Button>
      </div>
      <CouponTabs />

      <div className="flex flex-wrap items-end gap-3">
        <Select
          compact
          label="Status"
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value as "" | CouponStatus);
            setPage(1);
          }}
          wrapperClassName="w-44"
        >
          {STATUS_FILTERS.map((f) => (
            <option key={f.value} value={f.value}>
              {f.label}
            </option>
          ))}
        </Select>
      </div>

      <DataTable<Coupon>
        isLoading={isLoading}
        data={data?.data || []}
        error={listError}
        onRetry={() => void refetch()}
        emptyTitle={statusFilter ? "No Coupons With This Status" : "No Coupons Yet"}
        columns={[
          { header: "Code", accessor: (c) => <span className="font-mono-num font-semibold">{c.code}</span> },
          { header: "Offer", accessor: (c) => (c.offer_kind === "free_addon_with_service" ? "Free Add-On" : "Standard") },
          { header: "Type", accessor: (c) => <span className="capitalize">{c.coupon_type}</span> },
          { header: "Value", accessor: (c) => (c.offer_kind === "free_addon_with_service" ? "Configured" : c.coupon_type === "percentage" ? `${c.value}%` : `₹${c.value}`) },
          { header: "Min Order", accessor: (c) => `₹${c.min_order_value}` },
          { header: "Applies To", accessor: (c) => appliesText(c.applies_to ?? ["services", "plans", "society"]) },
          {
            header: "Restrictions",
            accessor: (c) => {
              const bits = [
                c.new_customers_only ? "New Customers" : c.first_booking_only ? "First Booking" : "",
                c.applicable_service_ids?.length ? `${c.applicable_service_ids.length} Services` : "",
                c.applicable_vehicle_types?.length ? `${c.applicable_vehicle_types.length} Car Types` : "",
                c.applicable_center_ids?.length ? `${c.applicable_center_ids.length} Centers` : "",
                c.allowed_customer_phones?.length ? `${c.allowed_customer_phones.length} Customers` : "",
                c.allowed_weekdays?.length || c.time_window_start ? "Days / Hours" : "",
              ].filter(Boolean);
              return bits.length ? bits.join(" · ") : "None";
            },
          },
          { header: "Listed", accessor: (c) => (c.is_public ? "Yes" : "No") },
          { header: "Used", accessor: (c) => <span className="font-mono-num">{c.total_used ?? 0}{c.total_usage_limit ? ` / ${c.total_usage_limit}` : ""}</span> },
          { header: "Valid Until", accessor: (c) => <span className="whitespace-nowrap">{format(c.valid_until)}</span> },
          {
            header: "Status",
            accessor: (c) => {
              const status = c.status ?? (c.is_active ? "active" : "inactive");
              return <Badge tone={STATUS_TONE[status]}>{c.status_label ?? (c.is_active ? "Active" : "Inactive")}</Badge>;
            },
          },
          {
            header: "",
            accessor: (c) => (
              <div className="flex gap-2">
                <Button size="sm" variant="ghost" aria-label={`Edit ${c.code}`} title="Edit" onClick={() => openEdit(c)}>
                  <Pencil className="h-3.5 w-3.5" />
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={c.is_active ? `Switch ${c.code} off` : `Switch ${c.code} on`}
                  aria-pressed={c.is_active}
                  title={
                    c.is_active
                      ? c.status && c.status !== "active" && c.status !== "inactive"
                        ? `Switched on — currently ${c.status_label}. Switch off`
                        : "Switch off"
                      : "Switch on"
                  }
                  isLoading={toggleActiveMutation.isPending && toggleActiveMutation.variables?.id === c.id}
                  onClick={() => toggleActiveMutation.mutate(c)}
                >
                  <Power className={`h-3.5 w-3.5 ${c.is_active ? "" : "opacity-40"}`} />
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={`Delete ${c.code}`}
                  title="Delete"
                  isLoading={deleteMutation.isPending && deleteMutation.variables === c.id}
                  onClick={async () => {
                    if (await confirm({ title: `Delete Coupon "${c.code}"?`, tone: "danger" })) deleteMutation.mutate(c.id);
                  }}
                >
                  <Trash2 className="h-3.5 w-3.5 text-[var(--color-error)]" />
                </Button>
              </div>
            ),
          },
        ]}
      />
      {data?.meta && <Pager page={page} totalPages={data.meta.total_pages} total={data.meta.total} onPage={setPage} busy={isFetching} />}

      <Modal open={open} onClose={closeModal} title={editingId ? `Edit ${form.code}` : "Add Coupon"} maxWidth="max-w-2xl">
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            setError("");
            const check = rulesToPayload(rules);
            if (!check.fields) return setError(check.error || "Check the rules.");
            if (editingId) updateMutation.mutate();
            else createMutation.mutate();
          }}
        >
          <Input
            label="Coupon Code"
            value={form.code}
            onChange={(e) => setForm({ ...form, code: e.target.value.toUpperCase().replace(/[^A-Z0-9_-]/g, "") })}
            maxLength={20}
            disabled={!!editingId}
            hint={editingId ? "Code can't be changed after creation." : "3 to 20 characters: letters, numbers, - and _ only."}
            required
          />
          <Input label="Description" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} placeholder="Short line for customers (optional)" hint="Shown on the offers page when the coupon is listed." />
          <Select label="Offer Type" value={form.offer_kind} onChange={(e) => setForm({ ...form, offer_kind: e.target.value as "standard" | "free_addon_with_service" })}>
            <option value="standard">Standard Discount</option>
            <option value="free_addon_with_service">Free Add-On With Selected Service</option>
          </Select>
          {form.offer_kind === "standard" ? (
            <>
              <Select label="Discount Type" value={form.coupon_type} onChange={(e) => setForm({ ...form, coupon_type: e.target.value as "flat" | "percentage" })}>
                <option value="flat">Flat Amount</option>
                <option value="percentage">Percentage</option>
              </Select>
              <div className="grid grid-cols-2 gap-3">
                <Input label="Value" type="number" value={form.value} onChange={(e) => setForm({ ...form, value: Number(e.target.value) })} required />
                <Input
                  label="Min Order Value"
                  type="number"
                  value={form.min_order_value}
                  onChange={(e) => setForm({ ...form, min_order_value: Number(e.target.value) })}
                />
              </div>
            </>
          ) : (
            <div className="space-y-3 rounded-xl border border-[#F3E5B5] bg-[#FFFCF0] p-3">
              <Input
                label="Eligible Service Keywords"
                value={form.eligible_service_keywords}
                onChange={(e) => setForm({ ...form, eligible_service_keywords: e.target.value })}
                placeholder="star, deep cleaning"
                required
              />
              <Input
                label="Free Add-On Keywords"
                value={form.free_addon_keywords}
                onChange={(e) => setForm({ ...form, free_addon_keywords: e.target.value })}
                placeholder="extra bike wash"
                required
              />
            </div>
          )}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            {form.offer_kind === "standard" && form.coupon_type === "percentage" && (
              <Input label="Max Discount (₹)" type="number" min={0} value={form.max_discount_amount} placeholder="No Cap" onChange={(e) => setForm({ ...form, max_discount_amount: e.target.value })} />
            )}
            <Input label="Total Uses (All Customers)" type="number" min={1} value={form.total_usage_limit} placeholder="Unlimited" onChange={(e) => setForm({ ...form, total_usage_limit: e.target.value })} />
            <Input label="Uses Per Customer" type="number" min={1} value={form.usage_limit_per_user} onChange={(e) => setForm({ ...form, usage_limit_per_user: e.target.value })} />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <Input label="Valid From" type="date" value={form.valid_from} onChange={(e) => setForm({ ...form, valid_from: e.target.value })} required />
            <Input label="Valid Until" type="date" value={form.valid_until} onChange={(e) => setForm({ ...form, valid_until: e.target.value })} required />
          </div>
          <Switch
            label="Show On Offers Page"
            description="On: customers and visitors can see this code, its rules and a Copy Code button. Off: only people you give the code to can use it."
            checked={form.is_public}
            onChange={(v) => setForm({ ...form, is_public: v })}
          />
          <CouponRulesFields rules={rules} setRules={setRules} />
          {error && <p className="text-sm text-[var(--color-error)]">{error}</p>}
          <Button type="submit" className="w-full" isLoading={editingId ? updateMutation.isPending : createMutation.isPending}>
            {editingId ? "Save Changes" : "Add Coupon"}
          </Button>
        </form>
      </Modal>
    </div>
  );
}
