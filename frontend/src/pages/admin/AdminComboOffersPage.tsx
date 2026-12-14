import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Power, Trash2 } from "lucide-react";
import { catalogApi } from "../../api/catalog";
import { adminCatalogApi, adminComboOfferApi } from "../../api/admin";
import { ImageUploader } from "../../components/admin/ImageUploader";
import { CityPricingEditor } from "../../components/admin/CityPricingEditor";
import { Badge, Button, DataTable, ErrorState, Input, Modal } from "../../components/ui";
import { useConfirm } from "../../context/ConfirmContext";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { toTitle } from "../../lib/titleCase";
import type { CityPrice, ComboOffer } from "../../types";

const emptyForm = {
  name: "",
  description: "",
  service_ids: [] as string[],
  price: 0,
  discounted_price: "",
  image: "",
  city_pricing: {} as Record<string, CityPrice>,
};

export default function AdminComboOffersPage() {
  const queryClient = useQueryClient();
  const { push: pushToast } = useToast();
  const confirm = useConfirm();
  const servicesQuery = useQuery({ queryKey: ["admin-services-for-combo"], queryFn: () => catalogApi.services({ page_size: 100 }) });
  const servicesData = servicesQuery.data;
  const { data: combos, isLoading, error: combosError, refetch: refetchCombos } = useQuery({ queryKey: ["admin-combos"], queryFn: () => adminComboOfferApi.list() });

  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<ComboOffer | null>(null);
  const [form, setForm] = useState(emptyForm);
  const [error, setError] = useState("");

  const services = servicesData?.data || [];
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["admin-combos"] });
  const closeModal = () => {
    setOpen(false);
    setEditing(null);
    setForm(emptyForm);
    setError("");
  };

  const buildPayload = () => ({
    name: form.name,
    description: form.description.trim() || null,
    service_ids: form.service_ids,
    price: form.price,
    // null clears a removed first-time price (undefined would be dropped).
    discounted_price: form.discounted_price ? Number(form.discounted_price) : null,
    image: form.image || (editing ? "" : null), // "" clears a removed picture
    city_pricing: form.city_pricing,
  });

  const createMutation = useMutation({
    mutationFn: () => adminComboOfferApi.create(buildPayload()),
    onSuccess: () => {
      invalidate();
      closeModal();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const updateMutation = useMutation({
    mutationFn: () => adminComboOfferApi.update(editing!.id, buildPayload()),
    onSuccess: () => {
      invalidate();
      closeModal();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const toggleActiveMutation = useMutation({
    mutationFn: (c: ComboOffer) => adminComboOfferApi.update(c.id, { is_active: !c.is_active }),
    onSuccess: invalidate,
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => adminComboOfferApi.remove(id),
    onSuccess: invalidate,
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  const toggleServiceInForm = (id: string) =>
    setForm((f) => ({ ...f, service_ids: f.service_ids.includes(id) ? f.service_ids.filter((s) => s !== id) : [...f.service_ids, id] }));

  const openEdit = (combo: ComboOffer) => {
    setEditing(combo);
    setForm({
      name: combo.name,
      description: combo.description || "",
      service_ids: combo.service_ids,
      price: combo.price,
      discounted_price: combo.discounted_price != null ? String(combo.discounted_price) : "",
      image: combo.image || "",
      city_pricing: combo.city_pricing ?? {},
    });
    setOpen(true);
  };

  const serviceName = (id: string) => services.find((s) => s.id === id)?.name || id;

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Combo Offers</h1>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">
            Bundle services into a single sellable item at its own price — e.g. "Exterior + Interior + Wax" at ₹899.
          </p>
        </div>
        <Button onClick={() => setOpen(true)}>
          <Plus className="h-4 w-4" /> Add Combo
        </Button>
      </div>

      <DataTable<ComboOffer>
        isLoading={isLoading}
        data={combos || []}
        error={combosError}
        onRetry={() => void refetchCombos()}
        emptyTitle="No Combo Offers Yet"
        columns={[
          { header: "Name", accessor: (c) => toTitle(c.name) },
          { header: "Includes", accessor: (c) => <span className="text-xs">{c.service_ids.map((id) => toTitle(serviceName(id))).join(", ")}</span> },
          { header: "Price", accessor: (c) => <span className="font-mono-num">₹{c.discounted_price ?? c.price}</span> },
          { header: "Status", accessor: (c) => <Badge tone={c.is_active ? "success" : "neutral"}>{c.is_active ? "Active" : "Inactive"}</Badge> },
          {
            header: "",
            accessor: (c) => (
              <div className="flex gap-2">
                <Button size="sm" variant="outline" aria-label={`Edit ${toTitle(c.name)}`} title="Edit" onClick={() => openEdit(c)}>
                  <Pencil className="h-3.5 w-3.5" />
                </Button>
                <Button size="sm" variant="ghost" aria-label={c.is_active ? `Turn Off ${toTitle(c.name)}` : `Turn On ${toTitle(c.name)}`} title={c.is_active ? "Turn Off" : "Turn On"} isLoading={toggleActiveMutation.isPending} onClick={() => toggleActiveMutation.mutate(c)}>
                  <Power className={`h-3.5 w-3.5 ${c.is_active ? "" : "opacity-40"}`} />
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={`Delete ${toTitle(c.name)}`}
                  title="Delete"
                  isLoading={deleteMutation.isPending}
                  onClick={async () => {
                    if (await confirm({ title: `Delete "${toTitle(c.name)}"?`, tone: "danger" })) deleteMutation.mutate(c.id);
                  }}
                >
                  <Trash2 className="h-3.5 w-3.5 text-[var(--color-error)]" />
                </Button>
              </div>
            ),
          },
        ]}
      />

      <Modal open={open} onClose={closeModal} title={editing ? "Edit Combo Offer" : "Add Combo Offer"} maxWidth="max-w-xl">
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            setError("");
            editing ? updateMutation.mutate() : createMutation.mutate();
          }}
        >
          <Input label="Combo Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
          <Input label="Description (Optional)" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
          <ImageUploader fromUploaded label="Combo Picture (Optional)" value={form.image || null} onChange={(u) => setForm((f) => ({ ...f, image: u ?? "" }))} upload={adminCatalogApi.uploadImage} />

          <div>
            <p className="mb-2 text-sm font-medium text-[var(--color-text-primary)]">Services Included (Pick At Least 2)</p>
            {servicesQuery.isError && !servicesData && (
              <ErrorState
                message="Couldn't load services."
                onRetry={() => void servicesQuery.refetch()}
                busy={servicesQuery.isFetching}
                className="p-4"
              />
            )}
            <div className="flex flex-wrap gap-2">
              {services.map((s) => {
                const selected = form.service_ids.includes(s.id);
                return (
                  <button
                    key={s.id}
                    type="button"
                    onClick={() => toggleServiceInForm(s.id)}
                    className={`rounded-full border px-3 py-1.5 text-xs font-medium ${
                      selected ? "border-[var(--color-primary)] bg-[var(--color-primary)] text-white" : "border-gray-200 text-gray-600"
                    }`}
                  >
                    {toTitle(s.name)}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <Input label="Combo Price (₹)" type="number" value={form.price} onChange={(e) => setForm({ ...form, price: Number(e.target.value) })} required />
            <Input
              label="First-Time Price (₹, Optional)"
              type="number"
              value={form.discounted_price}
              onChange={(e) => setForm({ ...form, discounted_price: e.target.value })}
            />
          </div>

          <CityPricingEditor
            value={form.city_pricing}
            onChange={(city_pricing) => setForm((f) => ({ ...f, city_pricing }))}
            types={[]}
            primary={{ price: Number(form.price) || null, discounted_price: form.discounted_price ? Number(form.discounted_price) : null, vehicle_type_prices: editing?.vehicle_type_prices ?? {}, vehicle_type_discounted_prices: editing?.vehicle_type_discounted_prices ?? {} }}
          />

          {error && <p className="text-sm text-[var(--color-error)]">{error}</p>}
          <Button type="submit" className="w-full" disabled={form.service_ids.length < 2} isLoading={createMutation.isPending || updateMutation.isPending}>
            {editing ? "Save Changes" : "Add Combo Offer"}
          </Button>
        </form>
      </Modal>
    </div>
  );
}
