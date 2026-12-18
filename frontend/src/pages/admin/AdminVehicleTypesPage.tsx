import { useCanEdit } from "../../hooks/useCanEdit";
import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Power, Star, Trash2 } from "lucide-react";
import { vehicleTypeApi } from "../../api/catalog";
import { adminVehicleTypeApi, analyticsApi } from "../../api/admin";
import { Badge, Button, DataTable, ErrorState, Input, Modal } from "../../components/ui";
import { useConfirm } from "../../context/ConfirmContext";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { toTitle } from "../../lib/titleCase";
import type { VehicleTypeOption } from "../../types";

const emptyForm = { name: "", display_order: 0, is_active: true };

function Stat({ label, value, tone, icon }: { label: string; value: number | string; tone?: "error"; icon?: ReactNode }) {
  return (
    <div className="rounded-xl bg-gray-50 p-3">
      <p className="text-xs text-[var(--color-text-secondary)]">{label}</p>
      <p className={`mt-0.5 flex items-center gap-1 font-mono-num text-lg font-bold ${tone === "error" ? "text-[var(--color-error)]" : "text-[var(--color-text-primary)]"}`}>
        {icon}
        {value}
      </p>
    </div>
  );
}

export default function AdminVehicleTypesPage() {
  const canEdit = useCanEdit("services");
  const queryClient = useQueryClient();
  const { push: pushToast } = useToast();
  const confirm = useConfirm();
  const { data, isLoading, error: typesError, refetch: refetchTypes } = useQuery({ queryKey: ["admin-vehicle-types"], queryFn: () => vehicleTypeApi.list(false) });
  const breakdownQuery = useQuery({ queryKey: ["vehicle-type-breakdown"], queryFn: () => analyticsApi.vehicleTypeBreakdown() });
  const breakdown = breakdownQuery.data;
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<VehicleTypeOption | null>(null);
  const [form, setForm] = useState(emptyForm);
  const [error, setError] = useState("");
  const [statsFor, setStatsFor] = useState<VehicleTypeOption | null>(null);

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["admin-vehicle-types"] });
    // Every vehicle/service/plan/booking picker across the app reads this
    // same cached list — keep them all in sync with admin's changes.
    queryClient.invalidateQueries({ queryKey: ["vehicle-types"] });
  };
  const closeModal = () => {
    setOpen(false);
    setEditing(null);
    setForm(emptyForm);
    setError("");
  };

  const createMutation = useMutation({
    mutationFn: () => adminVehicleTypeApi.create(form),
    onSuccess: () => {
      invalidate();
      closeModal();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const updateMutation = useMutation({
    mutationFn: () => adminVehicleTypeApi.update(editing!.id, form),
    onSuccess: () => {
      invalidate();
      closeModal();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const toggleActiveMutation = useMutation({
    mutationFn: (t: VehicleTypeOption) => adminVehicleTypeApi.update(t.id, { is_active: !t.is_active }),
    onSuccess: invalidate,
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => adminVehicleTypeApi.remove(id),
    onSuccess: invalidate,
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  const openEdit = (t: VehicleTypeOption) => {
    setEditing(t);
    setForm({ name: t.name, display_order: t.display_order, is_active: t.is_active });
    setOpen(true);
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Vehicle Types</h1>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">
            The body types services, combos, and subscription plans can be restricted to (Hatchback, Sedan, SUV, ...).
          </p>
        </div>
        {canEdit && (
          <Button onClick={() => setOpen(true)}>
            <Plus className="h-4 w-4" /> Add Type
          </Button>
        )}
      </div>

      <DataTable<VehicleTypeOption>
        isLoading={isLoading}
        data={data || []}
        error={typesError}
        onRetry={() => void refetchTypes()}
        emptyTitle="No Vehicle Types Yet"
        onRowClick={(t) => setStatsFor(t)}
        columns={[
          { header: "Name", accessor: (t) => toTitle(t.name) },
          { header: "Order", accessor: (t) => t.display_order },
          { header: "Status", accessor: (t) => <Badge tone={t.is_active ? "success" : "neutral"}>{t.is_active ? "Active" : "Inactive"}</Badge> },
          {
            header: "",
            accessor: (t) => (
              <div className={canEdit ? "flex gap-2" : "hidden"} onClick={(e) => e.stopPropagation()}>
                <Button size="sm" variant="outline" aria-label={`Edit ${toTitle(t.name)}`} title="Edit" onClick={() => openEdit(t)}>
                  <Pencil className="h-3.5 w-3.5" />
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={t.is_active ? `Deactivate ${toTitle(t.name)}` : `Activate ${toTitle(t.name)}`}
                  title={t.is_active ? "Deactivate" : "Activate"}
                  isLoading={toggleActiveMutation.isPending}
                  onClick={async () => {
                    if (t.is_active && !(await confirm({ title: `Deactivate "${toTitle(t.name)}"?`, message: "It disappears from the booking pages until you activate it again.", confirmLabel: "Deactivate", tone: "danger" }))) return;
                    toggleActiveMutation.mutate(t);
                  }}
                >
                  <Power className={`h-3.5 w-3.5 ${t.is_active ? "" : "opacity-40"}`} />
                </Button>
                <Button
                  aria-label={`Delete ${toTitle(t.name)}`}
                  title="Delete"
                  size="sm"
                  variant="ghost"
                  isLoading={deleteMutation.isPending}
                  onClick={async () => {
                    if (await confirm({ title: `Delete "${toTitle(t.name)}"?`, message: "Anything still restricted to it will need to be re-tagged.", tone: "danger" })) deleteMutation.mutate(t.id);
                  }}
                >
                  <Trash2 className="h-3.5 w-3.5 text-[var(--color-error)]" />
                </Button>
              </div>
            ),
          },
        ]}
      />

      <Modal open={!!statsFor} onClose={() => setStatsFor(null)} title={statsFor ? `${toTitle(statsFor.name)} — Bookings` : ""}>
        {statsFor && (() => {
          if (breakdownQuery.isError && !breakdown)
            return (
              <ErrorState
                message="Couldn't load this vehicle type's booking stats."
                onRetry={() => void breakdownQuery.refetch()}
                busy={breakdownQuery.isFetching}
                className="p-4"
              />
            );
          const s = breakdown?.find((b) => b.vehicle_type_id === statsFor.id);
          if (!s) return <p className="text-sm text-[var(--color-text-secondary)]">No bookings for this vehicle type yet.</p>;
          return (
            <div className="grid grid-cols-2 gap-3">
              <Stat label="Total Bookings" value={s.total_bookings} />
              <Stat label="Completed" value={s.completed_bookings} />
              <Stat label="Delayed" value={s.delayed_count} tone={s.delayed_count > 0 ? "error" : undefined} />
              <Stat label="Avg Rating" value={s.avg_rating != null ? s.avg_rating.toFixed(1) : "—"} icon={<Star className="h-3.5 w-3.5 fill-[var(--color-secondary)] text-[var(--color-secondary)]" />} />
              <Stat label="Avg Service Time" value={s.avg_service_minutes != null ? `${s.avg_service_minutes} min` : "—"} />
              <Stat label="Avg Travel Time" value={s.avg_travel_minutes != null ? `${s.avg_travel_minutes} min` : "—"} />
              <Stat label="Avg Total Job Time" value={s.avg_total_minutes != null ? `${s.avg_total_minutes} min` : "—"} />
            </div>
          );
        })()}
      </Modal>

      <Modal open={open} onClose={closeModal} title={editing ? "Edit Vehicle Type" : "Add Vehicle Type"}>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            setError("");
            editing ? updateMutation.mutate() : createMutation.mutate();
          }}
        >
          <Input label="Name" placeholder="e.g. XUV 7-Seater" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
          <Input
            label="Display Order"
            type="number"
            value={form.display_order}
            onChange={(e) => setForm({ ...form, display_order: Number(e.target.value) })}
          />
          {error && <p className="text-sm text-[var(--color-error)]">{error}</p>}
          <Button type="submit" className="w-full" isLoading={createMutation.isPending || updateMutation.isPending}>
            {editing ? "Save Changes" : "Add Vehicle Type"}
          </Button>
        </form>
      </Modal>
    </div>
  );
}
