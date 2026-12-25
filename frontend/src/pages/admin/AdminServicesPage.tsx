import { useCanEdit } from "../../hooks/useCanEdit";
import { useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, ImagePlus, MoreHorizontal, Pencil, Plus, Power, Star, Trash2 } from "lucide-react";
import { catalogApi, cityAdminApi, vehicleTypeApi } from "../../api/catalog";
import { adminCatalogApi, analyticsApi } from "../../api/admin";
import { Badge, Button, DataTable, ErrorState, Input, Modal, Select, Spinner, Switch } from "../../components/ui";
import { ImageUploader } from "../../components/admin/ImageUploader";
import { UploadedPicker } from "../../components/admin/UploadedPicker";
import { AddonRulesPicker } from "../../components/admin/AddonRulesPicker";
import { CityPriceDialog } from "../../components/admin/city/CityPriceDialog";
import { CopyCityDialog } from "../../components/admin/city/CopyCityDialog";
import { CityCatalogueList, CitySwitcher, PriceLine } from "../../components/admin/city/CityViews";
import { citiesSelling, sheetOf, useAdminCity } from "../../components/admin/city/cityPrices";
import { ServiceIncludesPicker, tilesFromDescription } from "../../components/admin/ServiceIncludesPicker";
import { getErrorMessage } from "../../lib/api-client";
import { toTitle } from "../../lib/titleCase";
import { useVehicleTypeNames } from "../../lib/vehicleTypeNames";
import { useConfirm } from "../../context/ConfirmContext";
import { useToast } from "../../context/ToastContext";
import type { AddonRule, CityPrice, Service, VehicleType } from "../../types";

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

const emptyForm = {
  category_id: "",
  name: "",
  description: "",
  price: 0,
  discounted_price: "",
  duration_minutes: 30,
  vehicle_types: [] as VehicleType[],
  captain_fee: undefined as number | undefined,
  vehicle_type_prices: {} as Record<string, string>,
  vehicle_type_discounted_prices: {} as Record<string, string>,
  original_price: "",
  vehicle_type_original_prices: {} as Record<string, string>,
  is_addon: false,
  is_waterless: false,
  variant_group: "",
  variant_label: "",
  prepaid_only: false,
  charges_travel: false,
  offer_tag: "",
  image: "",
  include_item_ids: [] as string[],
  exclude_item_ids: [] as string[],
  /** Old description lines no library tile matched: kept so saving never drops them. */
  extra_lines: [] as string[],
  addon_rules: null as AddonRule[] | null,
  primary_listed: true,
};

function toNumberMap(input: Record<string, string>): Record<string, number> {
  const out: Record<string, number> = {};
  for (const [k, v] of Object.entries(input)) {
    if (v.trim() !== "") out[k] = Number(v);
  }
  return out;
}

export default function AdminServicesPage() {
  const canEdit = useCanEdit("services");
  const queryClient = useQueryClient();
  const confirm = useConfirm();
  const { push: pushToast } = useToast();
  const categoriesQuery = useQuery({ queryKey: ["admin-categories"], queryFn: () => catalogApi.categories(false) });
  const categories = categoriesQuery.data;
  // active_only=false: a service switched OFF must stay on this page (with
  // its Inactive badge) so it can be switched back on or edited.
  const { data: services, isLoading, error: servicesError, refetch: refetchServices } = useQuery({
    queryKey: ["admin-services"],
    queryFn: () => catalogApi.services({ page_size: 100, active_only: false }),
  });
  const vehicleTypesQuery = useQuery({ queryKey: ["vehicle-types"], queryFn: () => vehicleTypeApi.list(false) });
  const vehicleTypes = vehicleTypesQuery.data;
  const typeNames = useVehicleTypeNames();
  const vehicleTypeName = (id: string) => typeNames.tagged(id);

  const libraryQuery = useQuery({ queryKey: ["include-items-admin"], queryFn: () => catalogApi.includeItems(false) });
  const library = libraryQuery.data ?? [];
  const activeTypes = (vehicleTypes ?? []).filter((t) => t.is_active !== false);
  const [photoBusy, setPhotoBusy] = useState(false);
  const photoRef = useRef<HTMLInputElement>(null);

  const breakdownQuery = useQuery({ queryKey: ["service-breakdown"], queryFn: () => analyticsApi.serviceBreakdown() });
  const breakdown = breakdownQuery.data;

  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<Service | null>(null);
  const [form, setForm] = useState(emptyForm);
  const [error, setError] = useState("");
  const [statsFor, setStatsFor] = useState<Service | null>(null);
  // Primary, or one city's catalogue.
  const { city, setCity, cities } = useAdminCity();
  const [pricing, setPricing] = useState<Service | null>(null);
  const [copying, setCopying] = useState(false);

  const [catOpen, setCatOpen] = useState(false);
  const [catImage, setCatImage] = useState<string | null>(null);
  const [catName, setCatName] = useState("");
  const [editingCatId, setEditingCatId] = useState<string | null>(null);

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["admin-services"] });
    queryClient.invalidateQueries({ queryKey: ["public-services"] });
  };
  const closeModal = () => {
    setOpen(false);
    setEditing(null);
    setForm(emptyForm);
    setError("");
  };

  // Per-type overrides only for the types still selected — a deselected
  // type's hidden price used to stay live (prices are read by key).
  // (none selected = every type, so every override stays)
  const selectedOnly = (m: Record<string, string>) =>
    toNumberMap(form.vehicle_types.length ? Object.fromEntries(Object.entries(m).filter(([k]) => form.vehicle_types.includes(k as VehicleType))) : m);
  // Optional prices / variant fields go as null when blank: the API only
  // clears a field it receives as null (undefined keys vanish from JSON, so
  // a removed first-time price used to keep undercutting the offer price).
  const descriptionFromPicks = () =>
    [...form.include_item_ids.map((id) => library.find((i) => i.id === id)?.name).filter((n): n is string => !!n), ...form.extra_lines].join("\n");

  const buildPayload = () => ({
    category_id: form.category_id,
    name: form.name,
    // The description is written from the picked tiles (the website's other pages read it).
    description: form.is_addon ? form.description || undefined : descriptionFromPicks() || (editing ? "" : undefined),
    image: form.image || null,
    ...(form.is_addon ? {} : { include_item_ids: form.include_item_ids, exclude_item_ids: form.exclude_item_ids }),
    price: form.price,
    discounted_price: form.discounted_price ? Number(form.discounted_price) : null,
    duration_minutes: form.duration_minutes,
    vehicle_types: form.vehicle_types,
    captain_fee: form.captain_fee ?? null,
    vehicle_type_prices: selectedOnly(form.vehicle_type_prices),
    vehicle_type_discounted_prices: selectedOnly(form.vehicle_type_discounted_prices),
    original_price: form.original_price ? Number(form.original_price) : null,
    vehicle_type_original_prices: selectedOnly(form.vehicle_type_original_prices),
    is_addon: form.is_addon,
    addon_rules: form.is_addon ? form.addon_rules ?? [] : [],
    // A service added from a city's view is sold only there; city prices are edited in that view, never here.
    ...(!editing && city ? { primary_listed: false, city_pricing: { [city]: { available: true } } } : editing ? { primary_listed: form.primary_listed } : {}),
    is_waterless: form.is_waterless,
    variant_group: form.variant_group.trim() || null,
    variant_label: form.variant_label.trim() || null,
    // An add-on never carries either: the visit's wash decides both.
    prepaid_only: form.is_addon ? false : form.prepaid_only,
    charges_travel: form.is_addon ? false : form.charges_travel,
    // "" (not null) so clearing the tag sticks — the update endpoint drops null fields.
    offer_tag: form.offer_tag.trim(),
  });

  const createServiceMutation = useMutation({
    mutationFn: () => adminCatalogApi.createService(buildPayload()),
    onSuccess: () => {
      invalidate();
      closeModal();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const updateServiceMutation = useMutation({
    mutationFn: () => adminCatalogApi.updateService(editing!.id, buildPayload()),
    onSuccess: () => {
      invalidate();
      closeModal();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const toggleActiveMutation = useMutation({
    mutationFn: (s: Service) => adminCatalogApi.updateService(s.id, { is_active: !s.is_active }),
    onSuccess: (s) => {
      invalidate();
      pushToast({ tone: "success", title: s.is_active ? `${s.name} is on sale again` : `${s.name} switched off` });
    },
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  // Washes and add-ons are edited and ordered as two separate lists.
  const [group, setGroup] = useState<"washes" | "addons">("washes");
  const all = services?.data || [];
  const inGroup = (s: Service, g: "washes" | "addons") => (g === "addons" ? !!s.is_addon : !s.is_addon);
  const washCount = all.filter((s) => inGroup(s, "washes")).length;
  const addonCount = all.filter((s) => inGroup(s, "addons")).length;
  const groupList = all.filter((s) => inGroup(s, group)); // already in the order customers see (the API sorts it)

  const reorderMutation = useMutation({
    mutationFn: (ids: string[]) => adminCatalogApi.reorderServices(ids),
    onMutate: async (ids) => {
      await queryClient.cancelQueries({ queryKey: ["admin-services"] });
      const before = queryClient.getQueryData<typeof services>(["admin-services"]);
      if (before) {
        const pos = new Map(ids.map((id, i) => [id, i + 1]));
        const next = before.data.map((s) => (pos.has(s.id) ? { ...s, display_order: pos.get(s.id)! } : s));
        // Same order the server will serve: admin rank, then creation.
        next.sort((a, b) => (a.display_order ?? 0) - (b.display_order ?? 0));
        queryClient.setQueryData(["admin-services"], { ...before, data: next });
      }
      return { before };
    },
    onError: (err, _ids, ctx) => {
      if (ctx?.before) queryClient.setQueryData(["admin-services"], ctx.before);
      pushToast({ tone: "error", title: getErrorMessage(err) });
    },
    onSettled: invalidate,
  });
  const move = (s: Service, by: -1 | 1) => {
    const ids = groupList.map((x) => x.id);
    const i = ids.indexOf(s.id);
    const j = i + by;
    if (i < 0 || j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    reorderMutation.mutate(ids);
  };

  const deleteMutation = useMutation({
    mutationFn: (id: string) => adminCatalogApi.deleteService(id),
    onSuccess: () => {
      invalidate();
      pushToast({ tone: "success", title: "Service deleted" });
    },
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  // One row's switch (Offered / Cash), written onto this city's sheet and nothing else.
  const citySwitch = useMutation({
    mutationFn: ({ s, change }: { s: Service; change: CityPrice; done: string }) =>
      cityAdminApi.setServiceCity(s.id, city, { available: true, ...sheetOf(s, city), ...change }),
    onSuccess: (s, v) => {
      invalidate();
      pushToast({ tone: "success", title: `${toTitle(s.name)} ${v.done} in ${toTitle(city)}` });
    },
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  const createCategoryMutation = useMutation({
    // Categories were create-only — renaming or removing one meant a DB
    // edit. Same modal now edits; delete guarded by a confirm.
    mutationFn: () => (editingCatId ? adminCatalogApi.updateCategory(editingCatId, { name: catName, image: catImage ?? "" }) : adminCatalogApi.createCategory({ name: catName, ...(catImage ? { image: catImage } : {}) })),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin-categories"] });
      setCatOpen(false);
      setCatName("");
      setCatImage(null);
      setEditingCatId(null);
    },
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  const deleteCategoryMutation = useMutation({
    mutationFn: (id: string) => adminCatalogApi.deleteCategory(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["admin-categories"] }),
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  const toggleVehicleType = (vt: VehicleType) => {
    setForm((f) => ({
      ...f,
      vehicle_types: f.vehicle_types.includes(vt) ? f.vehicle_types.filter((v) => v !== vt) : [...f.vehicle_types, vt],
    }));
  };

  const openEdit = (service: Service) => {
    setEditing(service);
    const priceMap: Record<string, string> = {};
    const discMap: Record<string, string> = {};
    for (const [k, v] of Object.entries(service.vehicle_type_prices || {})) priceMap[k] = String(v);
    for (const [k, v] of Object.entries(service.vehicle_type_discounted_prices || {})) discMap[k] = String(v);
    const origMap: Record<string, string> = {};
    for (const [k, v] of Object.entries(service.vehicle_type_original_prices || {})) origMap[k] = String(v);
    setForm({
      category_id: service.category_id,
      name: service.name,
      description: service.description || "",
      price: service.price,
      discounted_price: service.discounted_price != null ? String(service.discounted_price) : "",
      duration_minutes: service.duration_minutes,
      vehicle_types: service.vehicle_types,
      captain_fee: service.captain_fee ?? undefined,
      vehicle_type_prices: priceMap,
      vehicle_type_discounted_prices: discMap,
      original_price: service.original_price != null ? String(service.original_price) : "",
      vehicle_type_original_prices: origMap,
      addon_rules: service.addon_rules?.length ? service.addon_rules : null,
      primary_listed: service.primary_listed !== false,
      is_addon: !!service.is_addon,
      is_waterless: !!service.is_waterless,
      variant_group: service.variant_group || "",
      variant_label: service.variant_label || "",
      prepaid_only: !!service.prepaid_only,
      charges_travel: !!service.charges_travel,
      offer_tag: service.offer_tag || "",
      image: service.image || "",
      ...(Array.isArray(service.include_item_ids)
        ? { include_item_ids: service.include_item_ids, exclude_item_ids: service.exclude_item_ids ?? [], extra_lines: [] }
        : (() => {
            // Never had tiles picked: start from what its description says, so one Save upgrades it.
            const d = tilesFromDescription(service.description, library);
            return { include_item_ids: d.ids, exclude_item_ids: service.exclude_item_ids ?? [], extra_lines: d.extra };
          })()),
    });
    setOpen(true);
  };

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Services</h1>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">Manage the service catalog customers can book.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {city && (
            <Button variant="outline" onClick={() => setCopying(true)}>
              <MoreHorizontal className="h-4 w-4" /> More
            </Button>
          )}
          {canEdit && (
            <>
              <Button variant="outline" className="whitespace-nowrap" onClick={() => setCatOpen(true)}>
                <Plus className="h-4 w-4" /> Add Category
              </Button>
              <Button className="whitespace-nowrap" onClick={() => { setForm({ ...emptyForm, is_addon: group === "addons" }); setOpen(true); }}>
                <Plus className="h-4 w-4" /> {group === "addons" ? "Add Add-On" : "Add Service"}{city ? ` In ${toTitle(city)}` : ""}
              </Button>
            </>
          )}
        </div>
      </div>

      <CitySwitcher city={city} cities={cities} onChange={setCity} />

      <div role="tablist" aria-label="Washes or add-ons" className="inline-grid grid-cols-2 gap-1 rounded-xl bg-gray-100 p-1">
        {(["washes", "addons"] as const).map((g) => (
          <button
            key={g}
            type="button"
            role="tab"
            aria-selected={group === g}
            onClick={() => setGroup(g)}
            className={`min-h-10 rounded-lg px-5 text-sm font-semibold transition-colors ${group === g ? "bg-white text-black shadow-sm" : "text-gray-500"}`}
          >
            {g === "washes" ? "Washes" : "Add-Ons"} <span className="font-mono-num font-medium opacity-70">{g === "washes" ? washCount : addonCount}</span>
          </button>
        ))}
      </div>

      {city ? (
        <div className="space-y-5">
          {isLoading ? (
            <Spinner />
          ) : servicesError && !services ? (
            <ErrorState message="Couldn't load services." onRetry={() => void refetchServices()} />
          ) : (
            <CityCatalogueList<Service>
              items={groupList}
              city={city}
              cities={cities}
              typeIds={activeTypes.map((t) => t.id)}
              typeName={vehicleTypeName}
              busyId={citySwitch.isPending ? citySwitch.variables?.s.id : null}
              onToggle={(s, offered) => citySwitch.mutate({ s, change: { available: offered }, done: offered ? "is offered" : "is no longer offered" })}
              onToggleCash={(s, allowed) => citySwitch.mutate({ s, change: { prepaid_only: !allowed }, done: allowed ? "takes cash on service" : "is paid online only" })}
              onEditPrice={setPricing}
              editLabel="Edit"
              // A service only this city added has its name and photo edited here; shared ones are edited in Primary.
              extraActions={(s) =>
                s.primary_listed === false ? (
                  <Button size="sm" variant="ghost" aria-label={`Edit details of ${toTitle(s.name)}`} title="Edit Details" onClick={() => openEdit(s)}>
                    <Pencil className="h-3.5 w-3.5" />
                  </Button>
                ) : null
              }
              emptyText={`Nothing Is Sold In ${toTitle(city)} Yet`}
            />
          )}
        </div>
      ) : (
      <DataTable<Service>
        isLoading={isLoading}
        data={groupList}
        error={servicesError}
        onRetry={() => void refetchServices()}
        emptyTitle={group === "addons" ? "No Add-Ons Yet" : "No Washes Yet"}
        onRowClick={(s) => setStatsFor(s)}
        columns={[
          ...(canEdit
            ? [
                {
                  header: "Order",
                  accessor: (s: Service) => {
                    const i = groupList.findIndex((x) => x.id === s.id);
                    return (
                      <div className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
                        <span className="w-5 text-center font-mono-num text-xs text-[var(--color-text-secondary)]">{i + 1}</span>
                        <Button size="sm" variant="ghost" aria-label={`Move ${toTitle(s.name)} up`} title="Move Up" disabled={i <= 0 || reorderMutation.isPending} onClick={() => move(s, -1)}>
                          <ArrowUp className="h-3.5 w-3.5" />
                        </Button>
                        <Button size="sm" variant="ghost" aria-label={`Move ${toTitle(s.name)} down`} title="Move Down" disabled={i < 0 || i >= groupList.length - 1 || reorderMutation.isPending} onClick={() => move(s, 1)}>
                          <ArrowDown className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    );
                  },
                },
              ]
            : []),
          {
            header: "Name",
            accessor: (s) => (
              <span>
                {toTitle(s.name)}
                {(s.offer_tag || (!s.is_addon && (s.prepaid_only || s.charges_travel)) || s.primary_listed === false) && (
                  <span className="mt-1 flex flex-wrap gap-1">
                    {s.primary_listed === false && <Badge tone="info" className="px-2 py-0.5 text-[10px]">Only In {citiesSelling(s, cities).map(toTitle).join(", ") || "No City"}</Badge>}
                    {s.offer_tag && <Badge tone="info" className="px-2 py-0.5 text-[10px]">{toTitle(s.offer_tag)}</Badge>}
                    {!s.is_addon && s.prepaid_only && <Badge className="px-2 py-0.5 text-[10px]">Online Payment Only</Badge>}
                    {!s.is_addon && s.charges_travel && <Badge className="px-2 py-0.5 text-[10px]">Distance Charge</Badge>}
                  </span>
                )}
              </span>
            ),
          },
          {
            header: "Price",
            accessor: (s) => (
              <span>
                <PriceLine item={s} city="" typeIds={activeTypes.map((t) => t.id)} typeName={vehicleTypeName} />
                {s.is_addon && <span className="ml-1.5 text-xs text-[var(--color-text-secondary)]">Add-On</span>}
                {s.variant_label && <span className="ml-1.5 text-xs text-[var(--color-text-secondary)]">{toTitle(s.variant_label)}</span>}
              </span>
            ),
          },
          { header: "Duration", accessor: (s) => `${s.duration_minutes} mins` },
          { header: "Vehicle Types", accessor: (s) => (s.vehicle_types.length ? s.vehicle_types.map((v) => toTitle(vehicleTypeName(v))).join(", ") : "All") },
          { header: "Status", accessor: (s) => <Badge tone={s.is_active ? "success" : "neutral"}>{s.is_active ? "Active" : "Inactive"}</Badge> },
          {
            header: "",
            accessor: (s) => (
              <div className={canEdit ? "flex gap-2" : "hidden"} onClick={(e) => e.stopPropagation()}>
                <Button size="sm" variant="outline" aria-label={`Edit ${toTitle(s.name)}`} title="Edit" onClick={() => openEdit(s)}>
                  <Pencil className="h-3.5 w-3.5" />
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={s.is_active ? `Deactivate ${toTitle(s.name)}` : `Activate ${toTitle(s.name)}`}
                  title={s.is_active ? "Deactivate" : "Activate"}
                  isLoading={toggleActiveMutation.isPending}
                  onClick={async () => {
                    if (s.is_active && !(await confirm({ title: `Deactivate "${toTitle(s.name)}"?`, message: "It disappears from the booking pages until you activate it again.", confirmLabel: "Deactivate", tone: "danger" }))) return;
                    toggleActiveMutation.mutate(s);
                  }}
                >
                  <Power className={`h-3.5 w-3.5 ${s.is_active ? "" : "opacity-40"}`} />
                </Button>
                <Button
                  aria-label={`Delete ${toTitle(s.name)}`}
                  title="Delete"
                  size="sm"
                  variant="ghost"
                  isLoading={deleteMutation.isPending}
                  onClick={async () => {
                    if (await confirm({ title: `Delete "${toTitle(s.name)}"?`, tone: "danger" })) deleteMutation.mutate(s.id);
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

      {copying && city && <CopyCityDialog city={city} cities={cities} onClose={() => setCopying(false)} />}

      {pricing && (
        <CityPriceDialog
          item={pricing}
          city={city}
          types={activeTypes.filter((t) => !pricing.vehicle_types.length || pricing.vehicle_types.includes(t.id))}
          typeName={vehicleTypeName}
          includes={pricing.is_addon ? undefined : { library }}
          save={(sheet) => cityAdminApi.setServiceCity(pricing.id, city, sheet)}
          onSaved={() => {
            invalidate();
            setPricing(null);
            pushToast({ tone: "success", title: `Saved for ${toTitle(city)}` });
          }}
          onClose={() => setPricing(null)}
        />
      )}

      <Modal open={!!statsFor} onClose={() => setStatsFor(null)} title={statsFor ? `${toTitle(statsFor.name)} — Bookings` : ""}>
        {statsFor && (() => {
          if (breakdownQuery.isError && !breakdown)
            return (
              <ErrorState
                message="Couldn't load this service's booking stats."
                onRetry={() => void breakdownQuery.refetch()}
                busy={breakdownQuery.isFetching}
                className="p-4"
              />
            );
          const s = breakdown?.find((b) => b.service_id === statsFor.id);
          if (!s) return <p className="text-sm text-[var(--color-text-secondary)]">No bookings have included this service yet.</p>;
          return (
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-3">
                <Stat label="Total Bookings" value={s.total_bookings} />
                <Stat label="Completed" value={s.completed_bookings} />
                <Stat label="Delayed Jobs" value={s.delayed_count} tone={s.delayed_count > 0 ? "error" : undefined} />
                <Stat label="Avg Rating" value={s.avg_rating != null ? s.avg_rating.toFixed(1) : "—"} icon={<Star className="h-3.5 w-3.5 fill-[var(--color-secondary)] text-[var(--color-secondary)]" />} />
                <Stat label="Avg Actual Duration" value={s.avg_actual_minutes != null ? `${s.avg_actual_minutes} min` : "—"} />
                <Stat label="Avg Expected Duration" value={s.avg_expected_minutes != null ? `${s.avg_expected_minutes} min` : "—"} />
                <Stat label="Avg Travel Time" value={s.avg_travel_minutes != null ? `${s.avg_travel_minutes} min` : "—"} />
                <Stat label="Avg Total Job Time" value={s.avg_total_minutes != null ? `${s.avg_total_minutes} min` : "—"} />
              </div>
              <p className="text-xs text-[var(--color-text-secondary)]">
                Duration figures are per booking that included this service — a booking with multiple services counts toward each of them.
              </p>
            </div>
          );
        })()}
      </Modal>

      <Modal open={catOpen} onClose={() => { setCatOpen(false); setEditingCatId(null); setCatName(""); setCatImage(null); }} title={editingCatId ? "Edit Category" : "Add Category"}>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            createCategoryMutation.mutate();
          }}
        >
          <Input label="Category Name" value={catName} onChange={(e) => setCatName(e.target.value)} required />
          <ImageUploader fromUploaded label="Category Picture (Optional)" value={catImage} onChange={setCatImage} upload={adminCatalogApi.uploadImage} />
          <Button type="submit" className="w-full" isLoading={createCategoryMutation.isPending}>
            {editingCatId ? "Save Changes" : "Add Category"}
          </Button>
        </form>
        {!!categories?.length && (
          <div className="mt-5 border-t border-gray-100 pt-4">
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-[var(--color-text-secondary)]">Existing Categories</p>
            <div className="space-y-1.5">
              {categories.map((c) => (
                <div key={c.id} className="flex items-center justify-between gap-3 rounded-lg border border-gray-100 px-3 py-2 text-sm">
                  <span className="flex items-center gap-2">{c.image ? <img src={c.image} alt="" loading="lazy" decoding="async" className="h-8 w-8 rounded-md object-cover" /> : null}{toTitle(c.name)}</span>
                  <span className="flex gap-2">
                    <button type="button" className="text-xs font-medium text-[var(--color-primary)] hover:underline" onClick={() => { setEditingCatId(c.id); setCatName(c.name); setCatImage(c.image ?? null); }}>
                      Edit
                    </button>
                    <button
                      type="button"
                      className="text-xs font-medium text-[var(--color-error)] hover:underline"
                      onClick={async () => {
                        if (await confirm({ title: `Delete "${toTitle(c.name)}"?`, message: "Services in it keep working but lose their category grouping.", tone: "danger" }))
                          deleteCategoryMutation.mutate(c.id);
                      }}
                    >
                      Delete
                    </button>
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}
      </Modal>

      <Modal open={open} onClose={closeModal} title={editing ? "Edit Service" : city ? `Add Service In ${toTitle(city)}` : "Add Service"} maxWidth="max-w-xl">
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            setError("");
            if (!editing && !form.is_addon && !form.image) {
              setError("Add a photo of the service first");
              return;
            }
            if (form.is_addon && form.addon_rules && !form.addon_rules.length) {
              setError("Tick the services this add-on is offered with, or choose All Services.");
              return;
            }
            editing ? updateServiceMutation.mutate() : createServiceMutation.mutate();
          }}
        >
          {!editing && city && (
            <p className="rounded-lg bg-[var(--color-primary-light)] p-2.5 text-xs">Sold only in {toTitle(city)}. Other cities and Primary won't show it.</p>
          )}
          {editing && editing.primary_listed === false && (
            <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm font-medium">
              <input type="checkbox" className="h-4 w-4 rounded border-gray-300" checked={form.primary_listed} onChange={(e) => setForm({ ...form, primary_listed: e.target.checked })} />
              Also Sell In Primary And Other Cities
            </label>
          )}
          <Select label="Category" value={form.category_id} onChange={(e) => setForm({ ...form, category_id: e.target.value })} required>
            <option value="">Choose A Category</option>
            {(categories || []).map((c) => (
              <option key={c.id} value={c.id}>
                {toTitle(c.name)}
              </option>
            ))}
          </Select>
          {categoriesQuery.isError && !categories && (
            <ErrorState message="Couldn't load categories." onRetry={() => void categoriesQuery.refetch()} busy={categoriesQuery.isFetching} className="p-4" />
          )}
          <Input label="Service Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
          {form.is_addon ? (
            <div className="w-full">
              <label htmlFor="service-description" className="mb-1.5 block text-sm font-medium text-[var(--color-text-primary)]">
                What It Adds
              </label>
              <textarea
                id="service-description"
                rows={2}
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
                placeholder="e.g. Normal exterior body polish"
                className="w-full rounded-xl border border-gray-300 bg-white px-3.5 py-2.5 text-sm text-[var(--color-text-primary)] placeholder:text-gray-400 transition-colors focus:border-[var(--color-primary)] focus:outline-none focus:ring-2 focus:ring-[var(--color-primary)]"
              />
            </div>
          ) : (
            <>
              <div>
                <span className="mb-1.5 block text-sm font-medium text-[var(--color-text-primary)]">
                  Service Photo {!editing && <span className="text-[var(--color-error)]">*</span>}
                </span>
                <input
                  ref={photoRef}
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  className="hidden"
                  onChange={async (e) => {
                    const file = e.target.files?.[0];
                    e.target.value = "";
                    if (!file) return;
                    setError("");
                    setPhotoBusy(true);
                    try {
                      const url = await adminCatalogApi.uploadImage(file);
                      setForm((f) => ({ ...f, image: url }));
                    } catch (err) {
                      setError(getErrorMessage(err));
                    } finally {
                      setPhotoBusy(false);
                    }
                  }}
                />
                <button
                  type="button"
                  onClick={() => photoRef.current?.click()}
                  className="flex h-36 w-full items-center justify-center overflow-hidden rounded-xl border border-dashed border-gray-300 bg-[#FAFBFD] text-sm text-[var(--color-text-secondary)] hover:bg-[#F5F8FC]"
                >
                  {photoBusy ? (
                    <Spinner />
                  ) : form.image ? (
                    <img src={form.image} alt="Service" className="h-full w-full object-cover" />
                  ) : (
                    <span className="flex flex-col items-center gap-1">
                      <ImagePlus className="h-6 w-6" />
                      Upload A Photo (JPG, PNG Or WebP, Up To 5 MB)
                    </span>
                  )}
                </button>
                {form.image && <p className="mt-1 text-xs text-[var(--color-text-secondary)]">Click or tap the photo to replace it.</p>}
                <UploadedPicker value={form.image} onPick={(url) => setForm((f) => ({ ...f, image: url }))} />
              </div>
              <ServiceIncludesPicker
                library={library}
                included={form.include_item_ids}
                excluded={form.exclude_item_ids}
                onChange={({ included, excluded }) => setForm((f) => ({ ...f, include_item_ids: included, exclude_item_ids: excluded }))}
              />
              {form.extra_lines.length > 0 && (
                <p className="rounded-lg bg-amber-50 p-2.5 text-xs text-amber-800">
                  Also kept from the old description (no matching item): {form.extra_lines.join(", ")}. Add an item above to replace them.
                </p>
              )}
            </>
          )}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Input label="Selling Price (₹)" type="number" step="any" value={form.price} onChange={(e) => setForm({ ...form, price: Number(e.target.value) })} required />
            <Input
              label="Actual Price (₹)"
              type="number"
              step="any"
              hint="Shown struck through on the website; never charged"
              value={form.original_price}
              onChange={(e) => setForm({ ...form, original_price: e.target.value })}
            />
            <Input
              label="First-Time Price (₹)"
              type="number"
              step="any"
              hint="Only applied if this exact vehicle & phone have no prior booking"
              value={form.discounted_price}
              onChange={(e) => setForm({ ...form, discounted_price: e.target.value })}
            />
            <Input
              label="Duration (Mins)"
              type="number"
              value={form.duration_minutes}
              onChange={(e) => setForm({ ...form, duration_minutes: Number(e.target.value) })}
              required
            />
          </div>
          <Input
            label="Captain Fee Override (₹, Optional)"
            type="number"
            step="any"
            hint="Leave blank to use the platform's default captain fee from Pricing & wallets."
            value={form.captain_fee ?? ""}
            onChange={(e) => setForm({ ...form, captain_fee: e.target.value === "" ? undefined : Number(e.target.value) })}
          />
          <div className="rounded-xl border border-dashed border-gray-300 p-4">
            <label className="flex cursor-pointer items-start gap-3">
              <input
                type="checkbox"
                className="mt-0.5 h-4 w-4 rounded border-gray-300"
                checked={form.is_addon}
                onChange={(e) => setForm({ ...form, is_addon: e.target.checked })}
              />
              <span>
                <span className="block text-sm font-medium text-[var(--color-text-primary)]">Add-On</span>
                <span className="block text-xs text-[var(--color-text-secondary)]">
                  Optional extra offered on top of a main service (e.g. Exterior Polish +₹200). Not shown as its own card on the website.
                </span>
              </span>
            </label>
            {!form.is_addon && (
              <>
            {/* Drives what the customer is told to prepare at booking —
                water and power for a water-based wash, shade for a
                waterless one. Getting this wrong sends a captain to a
                vehicle with no water. */}
            <label className="mt-3 flex cursor-pointer items-start gap-3 border-t border-gray-100 pt-3">
              <input
                type="checkbox"
                className="mt-0.5 h-4 w-4 rounded border-gray-300"
                checked={form.is_waterless}
                onChange={(e) => setForm({ ...form, is_waterless: e.target.checked })}
              />
              <span>
                <span className="block text-sm font-medium text-[var(--color-text-primary)]">Waterless Wash</span>
                <span className="block text-xs text-[var(--color-text-secondary)]">
                  Customer is asked to park in shade and told the inner wheel area isn't cleaned. Leave off for
                  water-based washes, where they're asked to have water and power ready.
                </span>
              </span>
            </label>
            <div className="mt-3 grid grid-cols-2 gap-3">
              <Input
                label="Variant Group"
                placeholder="e.g. bike-wash"
                hint="Services sharing a group show as one card with a chooser"
                value={form.variant_group}
                onChange={(e) => setForm({ ...form, variant_group: e.target.value })}
              />
              <Input
                label="Variant Label"
                placeholder="e.g. 2 bikes"
                value={form.variant_label}
                onChange={(e) => setForm({ ...form, variant_label: e.target.value })}
              />
            </div>
                        </>
            )}
          </div>
          {!form.is_addon && (
          <div className="rounded-xl border border-dashed border-gray-300 p-4">
            <Switch
                label="Cash On Service"
                description={form.prepaid_only ? "Off: a booking with this is paid online before it is confirmed." : "Customers can pay after the wash."}
                checked={!form.prepaid_only}
                onChange={(on) => setForm((f) => ({ ...f, prepaid_only: !on }))}
              />
            <label className="mt-3 flex cursor-pointer items-start gap-3 border-t border-gray-100 pt-3">
              <input
                type="checkbox"
                className="mt-0.5 h-4 w-4 rounded border-gray-300"
                checked={form.charges_travel}
                onChange={(e) => setForm({ ...form, charges_travel: e.target.checked })}
              />
              <span>
                <span className="block text-sm font-medium text-[var(--color-text-primary)]">Charge For Distance</span>
                <span className="block text-xs text-[var(--color-text-secondary)]">
                  Adds the customer distance charge to the visit — free km and ₹ per km are set in Settings & pricing.
                </span>
              </span>
            </label>
            <div className="mt-3 border-t border-gray-100 pt-3">
              <Input
                label="Offer Tag"
                placeholder="e.g. Launch offer"
                maxLength={30}
                hint="Shown on the service card; the first active service with a tag is promoted in the website popup. Leave blank for no offer."
                value={form.offer_tag}
                onChange={(e) => setForm({ ...form, offer_tag: e.target.value })}
              />
            </div>
          </div>
          )}
          <div>
            <p className="mb-1.5 text-sm font-medium text-[var(--color-text-primary)]">Applicable Vehicle Types</p>
            {vehicleTypesQuery.isError && !vehicleTypes && (
              <ErrorState
                message="Couldn't load vehicle types."
                onRetry={() => void vehicleTypesQuery.refetch()}
                busy={vehicleTypesQuery.isFetching}
                className="mb-2 p-4"
              />
            )}
            <div className="flex flex-wrap gap-2">
              {(vehicleTypes || []).map((t) => (
                <button
                  type="button"
                  key={t.id}
                  onClick={() => toggleVehicleType(t.id)}
                  className={`rounded-full px-3 py-1.5 text-xs font-medium ${
                    form.vehicle_types.includes(t.id) ? "bg-[var(--color-primary)] text-white" : "bg-gray-100 text-gray-600"
                  }`}
                >
                  {toTitle(t.name)}
                </button>
              ))}
              {form.vehicle_types.filter((id) => !(vehicleTypes || []).some((t) => t.id === id)).map((id) => (
                <button
                  type="button"
                  key={id}
                  title="This vehicle type was deleted — click to drop it from here"
                  onClick={() => toggleVehicleType(id)}
                  className="rounded-full bg-gray-100 px-3 py-1.5 text-xs font-medium text-gray-400 line-through"
                >
                  {vehicleTypeName(id)}
                </button>
              ))}
            </div>
            <p className="mt-1 text-xs text-[var(--color-text-secondary)]">Leave all unselected to allow every vehicle type.</p>
          </div>

          {(form.vehicle_types.length > 0 || activeTypes.length > 0) && (
            <div className="rounded-xl border border-dashed border-gray-300 p-4">
              <p className="mb-1 text-sm font-medium text-[var(--color-text-primary)]">Price By Car Type (Optional)</p>
              <p className="mb-3 text-xs text-[var(--color-text-secondary)]">
                A hatchback wash and a luxury SUV wash aren't the same job — override the price for any type here; anything left
                blank falls back to the selling / first-time / actual price above. Columns: selling, first-time, actual.
              </p>
              <div className="space-y-2">
                {(form.vehicle_types.length ? form.vehicle_types : activeTypes.map((t) => t.id)).map((vt) => {
                  // A deleted type keeps its saved prices but can't be edited: struck through and locked.
                  const removed = !!vehicleTypes && !vehicleTypes.some((t) => t.id === vt);
                  return (
                  <div key={vt} className={`grid grid-cols-4 items-center gap-2 ${removed ? "opacity-60" : ""}`} title={removed ? "This vehicle type was deleted — its prices can't be changed" : undefined}>
                    <span className={`text-sm font-medium ${removed ? "text-gray-400 line-through" : "text-[var(--color-text-primary)]"}`}>{toTitle(vehicleTypeName(vt))}</span>
                    <Input
                      disabled={removed}
                      className={removed ? "line-through" : undefined}
                      placeholder={`₹${form.price || 0}`}
                      type="number"
                      step="any"
                      value={form.vehicle_type_prices[vt] || ""}
                      onChange={(e) => setForm({ ...form, vehicle_type_prices: { ...form.vehicle_type_prices, [vt]: e.target.value } })}
                    />
                    <Input
                      disabled={removed}
                      className={removed ? "line-through" : undefined}
                      placeholder={form.discounted_price ? `₹${form.discounted_price}` : "First-time"}
                      type="number"
                      value={form.vehicle_type_discounted_prices[vt] || ""}
                      onChange={(e) => setForm({ ...form, vehicle_type_discounted_prices: { ...form.vehicle_type_discounted_prices, [vt]: e.target.value } })}
                    />
                    <Input
                      disabled={removed}
                      className={removed ? "line-through" : undefined}
                      placeholder={form.original_price ? `₹${form.original_price}` : "Actual"}
                      type="number"
                      value={form.vehicle_type_original_prices[vt] || ""}
                      onChange={(e) => setForm({ ...form, vehicle_type_original_prices: { ...form.vehicle_type_original_prices, [vt]: e.target.value } })}
                    />
                  </div>
                  );
                })}
              </div>
            </div>
          )}

          {form.is_addon && (
            <AddonRulesPicker
              services={(services?.data || []).filter((x) => x.id !== editing?.id)}
              types={activeTypes}
              addonTypes={form.vehicle_types}
              value={form.addon_rules}
              onChange={(addon_rules) => setForm((f) => ({ ...f, addon_rules }))}
            />
          )}

          {cities.length > 0 && !(!editing && city) && (
            <p className="text-xs text-[var(--color-text-secondary)]">These are the primary prices. For a city's own prices, pick the city at the top of the page.</p>
          )}

          {error && <p className="text-sm text-[var(--color-error)]">{error}</p>}
          <Button type="submit" className="w-full" isLoading={createServiceMutation.isPending || updateServiceMutation.isPending}>
            {editing ? "Save Changes" : "Add Service"}
          </Button>
        </form>
      </Modal>
    </div>
  );
}
