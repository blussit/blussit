import { useCanEdit } from "../../hooks/useCanEdit";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Power, Trash2 } from "lucide-react";
import { catalogApi, cityAdminApi, vehicleTypeApi } from "../../api/catalog";
import { adminCatalogApi, adminComboOfferApi } from "../../api/admin";
import { ImageUploader } from "../../components/admin/ImageUploader";
import { CityPriceDialog } from "../../components/admin/city/CityPriceDialog";
import { CityCatalogueList, CitySwitcher } from "../../components/admin/city/CityViews";
import { citiesSelling, offeredIn, sheetOf, useAdminCity } from "../../components/admin/city/cityPrices";
import { Badge, Button, DataTable, ErrorState, Input, Modal, Spinner, Switch } from "../../components/ui";
import { useConfirm } from "../../context/ConfirmContext";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import { toTitle } from "../../lib/titleCase";
import { useVehicleTypeNames } from "../../lib/vehicleTypeNames";
import type { CityPrice, ComboOffer } from "../../types";

const emptyForm = {
  name: "",
  description: "",
  service_ids: [] as string[],
  price: 0,
  discounted_price: "",
  captain_fee: "",
  image: "",
  prepaid_only: false,
};

export default function AdminComboOffersPage() {
  const canEdit = useCanEdit("services");
  const queryClient = useQueryClient();
  const { push: pushToast } = useToast();
  const confirm = useConfirm();
  // Every service, with what each city sells: the picker narrows to the view being edited.
  const servicesQuery = useQuery({ queryKey: ["admin-services", "combo-picker"], queryFn: () => catalogApi.services({ page_size: 100, active_only: false }) });
  const { city, setCity, cities } = useAdminCity();
  const [pricing, setPricing] = useState<ComboOffer | null>(null);
  const { data: vehicleTypes } = useQuery({ queryKey: ["vehicle-types"], queryFn: () => vehicleTypeApi.list(false) });
  const activeTypes = (vehicleTypes ?? []).filter((t) => t.is_active !== false);
  const typeNames = useVehicleTypeNames();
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
    // The captain's flat pay for the whole combo; empty = the sum of its services' fees (never more than the price).
    captain_fee: form.captain_fee !== "" ? Number(form.captain_fee) : null,
    image: form.image || (editing ? "" : null), // "" clears a removed picture
    prepaid_only: form.prepaid_only,
    // A combo added from a city's view is sold only there.
    ...(!editing && city ? { primary_listed: false, city_pricing: { [city]: { available: true } } } : {}),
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
      captain_fee: combo.captain_fee != null ? String(combo.captain_fee) : "",
      image: combo.image || "",
      prepaid_only: !!combo.prepaid_only,
    });
    setOpen(true);
  };

  const serviceName = (id: string) => services.find((s) => s.id === id)?.name || id;
  const pickable = services.filter((s) => s.is_active !== false && offeredIn(s, editing && editing.primary_listed === false ? citiesSelling(editing, cities)[0] ?? city : city));

  const citySwitch = useMutation({
    mutationFn: ({ c, change }: { c: ComboOffer; change: CityPrice }) => cityAdminApi.setComboCity(c.id, city, { available: true, ...sheetOf(c, city), ...change }),
    onSuccess: invalidate,
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Combo Offers</h1>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">
            Bundle services into a single sellable item at its own price — e.g. "Exterior + Interior + Wax" at ₹899.
          </p>
        </div>
        {canEdit && (
          <Button onClick={() => setOpen(true)}>
            <Plus className="h-4 w-4" /> Add Combo{city ? ` In ${toTitle(city)}` : ""}
          </Button>
        )}
      </div>

      <CitySwitcher city={city} cities={cities} onChange={setCity} />

      {city ? (
        isLoading ? (
          <Spinner />
        ) : combosError && !combos ? (
          <ErrorState message="Couldn't load combos." onRetry={() => void refetchCombos()} />
        ) : (
          <CityCatalogueList<ComboOffer>
            items={combos || []}
            city={city}
            cities={cities}
            typeIds={activeTypes.map((t) => t.id)}
            typeName={typeNames.name}
            busyId={citySwitch.isPending ? citySwitch.variables?.c.id : null}
            onToggle={(c, offered) => citySwitch.mutate({ c, change: { available: offered } })}
            onToggleCash={(c, allowed) => citySwitch.mutate({ c, change: { prepaid_only: !allowed } })}
            onEditPrice={setPricing}
            extraActions={(c) =>
              c.primary_listed === false ? (
                <Button size="sm" variant="ghost" aria-label={`Edit details of ${toTitle(c.name)}`} title="Edit Details" onClick={() => openEdit(c)}>
                  <Pencil className="h-3.5 w-3.5" />
                </Button>
              ) : null
            }
            emptyText={`No Combo Offers In ${toTitle(city)} Yet`}
          />
        )
      ) : (
      <DataTable<ComboOffer>
        isLoading={isLoading}
        data={combos || []}
        error={combosError}
        onRetry={() => void refetchCombos()}
        emptyTitle="No Combo Offers Yet"
        columns={[
          {
            header: "Name",
            accessor: (c) => (
              <span className="flex flex-wrap items-center gap-1.5">
                {toTitle(c.name)}
                {c.primary_listed === false && <Badge tone="info" className="px-2 py-0.5 text-[10px]">Only In {citiesSelling(c, cities).map(toTitle).join(", ") || "No City"}</Badge>}
              </span>
            ),
          },
          { header: "Includes", accessor: (c) => <span className="text-xs">{c.service_ids.map((id) => toTitle(serviceName(id))).join(", ")}</span> },
          { header: "Price", accessor: (c) => <span className="font-mono-num">₹{c.discounted_price ?? c.price}</span> },
          { header: "Status", accessor: (c) => <Badge tone={c.is_active ? "success" : "neutral"}>{c.is_active ? "Active" : "Inactive"}</Badge> },
          {
            header: "",
            accessor: (c) => (
              <div className={canEdit ? "flex gap-2" : "hidden"}>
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
      )}

      {pricing && (
        <CityPriceDialog
          item={pricing}
          city={city}
          types={activeTypes.filter((t) => !pricing.vehicle_types?.length || pricing.vehicle_types.includes(t.id))}
          typeName={typeNames.name}
          showActual={false}
          save={(sheet) => cityAdminApi.setComboCity(pricing.id, city, sheet)}
          onSaved={() => {
            invalidate();
            setPricing(null);
            pushToast({ tone: "success", title: `Price saved for ${toTitle(city)}` });
          }}
          onClose={() => setPricing(null)}
        />
      )}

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
              {pickable.map((s) => {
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

          <Input
            label="Captain Fee For This Combo (₹, Optional)"
            type="number"
            value={form.captain_fee}
            onChange={(e) => setForm({ ...form, captain_fee: e.target.value })}
            hint="What the captain earns for the whole combo. Leave empty to pay the sum of its services' fees, never more than the price."
          />

          <Switch
            label="Cash On Service"
            description={form.prepaid_only ? "Off: a booking with this is paid online before it is confirmed." : "Customers can pay after the wash."}
            checked={!form.prepaid_only}
            onChange={(on) => setForm((f) => ({ ...f, prepaid_only: !on }))}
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
