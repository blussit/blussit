import { useCanEdit } from "../../hooks/useCanEdit";
import { useAuth } from "../../context/AuthContext";
import { validateIndianMobile } from "../../lib/validators";
import { AddManagerDialog, ManagerCredentialsDialog } from "../../components/admin/CenterManagerDialogs";
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Archive, CalendarClock, KeyRound, LocateFixed, Pencil, Plus, Power, RotateCcw, UserPlus } from "lucide-react";
import { adminServiceCenterApi, adminUserApi, type CenterManagerCredentials } from "../../api/admin";
import { Badge, Button, DataTable, Input, Modal, Select } from "../../components/ui";
import {
  CenterOperationFields,
  buildOperationPayload,
  emptyOperation,
  operationFromCenter,
  operationLabel,
  validateOperation,
  type OperationForm,
} from "../../components/franchise/CenterOperationFields";
import { MapPicker } from "../../components/shared/MapPicker";
import { getErrorMessage } from "../../lib/api-client";
import { useToast } from "../../context/ToastContext";
import { useConfirm } from "../../context/ConfirmContext";
import { toTitle } from "../../lib/titleCase";
import { centerState } from "../../lib/centerLabel";
import type { ServiceCenter } from "../../types";
import { catalogApi, serviceCenterApi } from "../../api/catalog";
import { CopyCityDialog } from "../../components/admin/city/CopyCityDialog";
import { cityKey } from "../../components/admin/city/cityPrices";

const emptyForm = {
  name: "",
  address: "",
  city: "",
  state: "",
  pincode: "",
  latitude: "",
  longitude: "",
  radius_km: "6",
  service_pincodes: "",
  contact_phone: "",
  contact_email: "",
  manager_id: "",
  working_hours_start: "07:00",
  working_hours_end: "19:00",
  slot_duration_minutes: "",
};

type ManagerMode = "new" | "existing" | "later";
const emptyNewManager = { full_name: "", phone: "", email: "" };

export default function AdminServiceCentersPage() {
  const canEdit = useCanEdit("service_centers");
  // Creating a login is admin-only on the server (a supervisor never gets it).
  const isAdmin = useAuth().user?.role === "admin";
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { push: pushToast } = useToast();
  const confirm = useConfirm();
  // Archived centers are kept (every record stays) — hidden here unless asked for.
  const [showArchived, setShowArchived] = useState(false);
  const [city, setCity] = useState("");
  const { data, isLoading, error: centersError, refetch: refetchCenters } = useQuery({
    queryKey: ["admin-centers", showArchived, city],
    queryFn: () => adminServiceCenterApi.list({ page: 1, page_size: 50, include_archived: showArchived, ...(city ? { city } : {}) }),
  });
  // The dropdown lists every city the page can show (paused and, when shown, archived centers too), so it is
  // built from the unfiltered list — narrowing to one city must not shrink the choices.
  const { data: allCenters } = useQuery({
    queryKey: ["admin-centers", "city-options", showArchived],
    queryFn: () => adminServiceCenterApi.list({ page: 1, page_size: 100, include_archived: showArchived }),
    staleTime: 60_000,
  });
  const cityOptions = useMemo(() => {
    const seen = new Map<string, string>();
    for (const c of allCenters?.data || []) {
      const name = (c.location.city || "").replace(/\s+/g, " ").trim();
      const key = name.replace(/\./g, " ").replace(/\s+/g, " ").trim().toLowerCase();
      if (key && !seen.has(key)) seen.set(key, name);
    }
    return Array.from(seen.values()).sort((a, b) => a.localeCompare(b));
  }, [allCenters]);
  const { data: managers } = useQuery({ queryKey: ["admin-managers"], queryFn: () => adminUserApi.list({ role: "manager", page: 1, page_size: 100 }) });

  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<ServiceCenter | null>(null);
  const [form, setForm] = useState(emptyForm);
  const [op, setOp] = useState<OperationForm>(emptyOperation);
  const [error, setError] = useState("");
  const [locating, setLocating] = useState(false);
  // A brand-new center gets its manager in the same step (or later, from its row).
  const [managerMode, setManagerMode] = useState<ManagerMode>("new");
  const [newManager, setNewManager] = useState(emptyNewManager);
  // The login to hand over (shown once), and a center that was saved without the manager it was given.
  const [credentials, setCredentials] = useState<{ data: CenterManagerCredentials; centerName: string; heading: string } | null>(null);
  const [managerMissed, setManagerMissed] = useState<{ center: ServiceCenter; error: string } | null>(null);
  const [addFor, setAddFor] = useState<ServiceCenter | null>(null);
  // A center in a city that has no prices of its own yet: offer to copy the catalogue for it.
  const [copyFor, setCopyFor] = useState<{ city: string; cities: string[] } | null>(null);
  const offerCopy = async (typed: string) => {
    const key = cityKey(typed);
    if ((data?.data || []).some((c) => cityKey(c.location.city) === key)) return; // the city is already running
    try {
      const [services, cities] = await Promise.all([catalogApi.services({ page_size: 100, active_only: false }), serviceCenterApi.cities()]);
      if (!services.data.some((s) => s.city_pricing?.[key])) setCopyFor({ city: typed.trim(), cities });
    } catch {
      // Services → the city → More does the same copy any time.
    }
  };

  const buildPayload = () => ({
    name: form.name,
    location: {
      address: form.address,
      city: form.city,
      state: form.state,
      pincode: form.pincode,
      latitude: form.latitude ? Number(form.latitude) : undefined,
      longitude: form.longitude ? Number(form.longitude) : undefined,
      radius_km: Number(form.radius_km) || 6,
      service_pincodes: form.service_pincodes.split(",").map((p) => p.trim()).filter(Boolean),
    },
    // null (not undefined, which JSON drops) so a cleared contact or an
    // unassigned manager actually clears on save.
    contact_phone: form.contact_phone.trim() || null,
    contact_email: form.contact_email.trim() || null,
    manager_id: editing || !isAdmin || managerMode === "existing" ? form.manager_id || null : null,
    ...(!editing && isAdmin && managerMode === "new"
      ? {
          manager: {
            full_name: newManager.full_name.trim(),
            phone: validateIndianMobile(newManager.phone) || newManager.phone.trim(),
            ...(newManager.email.trim() ? { email: newManager.email.trim() } : {}),
          },
        }
      : {}),
    working_hours_start: form.working_hours_start,
    working_hours_end: form.working_hours_end,
    slot_duration_minutes: form.slot_duration_minutes ? Number(form.slot_duration_minutes) : null,
    operation: buildOperationPayload(op, !!editing, editing?.operation),
  });

  const createMutation = useMutation({
    mutationFn: () => adminServiceCenterApi.create(buildPayload()),
    onSuccess: (created) => {
      queryClient.invalidateQueries({ queryKey: ["admin-centers"] });
      queryClient.invalidateQueries({ queryKey: ["franchise-centers"] });
      queryClient.invalidateQueries({ queryKey: ["admin-managers"] });
      pushToast({ tone: "success", title: "Service Center Added" });
      const setup = created.manager_setup;
      if (setup?.ok) setCredentials({ data: setup, centerName: created.name, heading: "Center And Manager Created" });
      else if (setup) setManagerMissed({ center: created, error: setup.error });
      void offerCopy(form.city);
      closeModal();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const updateMutation = useMutation({
    mutationFn: () => adminServiceCenterApi.update(editing!.id, buildPayload()),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin-centers"] });
      queryClient.invalidateQueries({ queryKey: ["franchise-centers"] });
      pushToast({ tone: "success", title: "Service Center Saved" });
      closeModal();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const toggleActiveMutation = useMutation({
    mutationFn: (center: ServiceCenter) => adminServiceCenterApi.update(center.id, { is_active: !center.is_active }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["admin-centers"] }),
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  const afterArchiveChange = () => {
    for (const key of ["admin-centers", "franchise-centers", "admin-center-summaries", "admin-centers-lite", "service-centers-all"]) {
      queryClient.invalidateQueries({ queryKey: [key] });
    }
  };
  const archiveMutation = useMutation({
    mutationFn: (center: ServiceCenter) => adminServiceCenterApi.archive(center.id),
    onSuccess: (_r, center) => {
      afterArchiveChange();
      pushToast({ tone: "success", title: `${toTitle(center.name)} Archived`, message: "All its records are kept." });
    },
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });
  const restoreMutation = useMutation({
    mutationFn: (center: ServiceCenter) => adminServiceCenterApi.restore(center.id),
    onSuccess: (_r, center) => {
      afterArchiveChange();
      pushToast({ tone: "success", title: `${toTitle(center.name)} Restored`, message: "It is paused — switch it on when it is ready." });
    },
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });

  const closeModal = () => {
    setOpen(false);
    setEditing(null);
    setForm(emptyForm);
    setOp(emptyOperation);
    setManagerMode("new");
    setNewManager(emptyNewManager);
    setError("");
  };

  const resetPasswordMutation = useMutation({
    mutationFn: (center: ServiceCenter) => adminServiceCenterApi.resetManagerPassword(center.id),
    onSuccess: (data, center) => setCredentials({ data, centerName: center.name, heading: "New Temporary Password" }),
    onError: (err) => pushToast({ tone: "error", title: getErrorMessage(err) }),
  });
  const afterManagerAdded = (data: CenterManagerCredentials, center: ServiceCenter) => {
    queryClient.invalidateQueries({ queryKey: ["admin-centers"] });
    queryClient.invalidateQueries({ queryKey: ["admin-managers"] });
    setAddFor(null);
    setManagerMissed(null);
    setCredentials({ data, centerName: center.name, heading: "Manager Created" });
  };

  const openEdit = (center: ServiceCenter) => {
    setEditing(center);
    setForm({
      name: center.name,
      address: center.location.address,
      city: center.location.city,
      state: center.location.state,
      pincode: center.location.pincode,
      latitude: center.location.latitude != null ? String(center.location.latitude) : "",
      longitude: center.location.longitude != null ? String(center.location.longitude) : "",
      radius_km: String(center.location.radius_km ?? 6),
      service_pincodes: center.location.service_pincodes.join(", "),
      contact_phone: center.contact_phone || "",
      contact_email: center.contact_email || "",
      manager_id: center.manager_id || "",
      working_hours_start: center.working_hours_start || "07:00",
      working_hours_end: center.working_hours_end || "19:00",
      slot_duration_minutes: center.slot_duration_minutes != null ? String(center.slot_duration_minutes) : "",
    });
    setOp(operationFromCenter(center.operation));
    setOpen(true);
  };

  const useMyLocation = () => {
    if (!navigator.geolocation) {
      setError("Geolocation isn't supported on this device.");
      return;
    }
    setLocating(true);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setLocating(false);
        setForm((f) => ({ ...f, latitude: String(pos.coords.latitude), longitude: String(pos.coords.longitude) }));
      },
      (err) => {
        setLocating(false);
        setError(err.message || "Couldn't get your location.");
      },
      { enableHighAccuracy: true, timeout: 15000 }
    );
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Service Centers</h1>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">
            Manage regional hubs — coordinates and radius drive automatic booking dispatch.
          </p>
        </div>
        {canEdit && (
          <Button onClick={() => setOpen(true)}>
            <Plus className="h-4 w-4" /> Add Service Center
          </Button>
        )}
      </div>
      <div className="flex flex-wrap items-end gap-x-4 gap-y-3">
        <div className="w-full sm:w-56">
          <Select label="City" value={city} onChange={(e) => setCity(e.target.value)}>
            <option value="">All Cities</option>
            {cityOptions.map((name) => (
              <option key={name} value={name}>
                {toTitle(name)}
              </option>
            ))}
          </Select>
        </div>
        <label className="flex w-fit cursor-pointer items-center gap-2 pb-2.5 text-sm text-[var(--color-text-secondary)]">
          <input type="checkbox" className="h-4 w-4 accent-[var(--color-primary)]" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />
          Show Archived Centers
        </label>
        {data?.meta && <p className="pb-2.5 text-sm text-[var(--color-text-secondary)]">{data.meta.total} {data.meta.total === 1 ? "Center" : "Centers"}{city ? ` In ${toTitle(city)}` : ""}</p>}
      </div>

      <DataTable<ServiceCenter>
        isLoading={isLoading}
        error={centersError}
        onRetry={() => void refetchCenters()}
        data={data?.data || []}
        emptyTitle={city ? `No Service Centers In ${toTitle(city)}` : "No Service Centers Yet"}
        columns={[
          { header: "Name", accessor: (c) => toTitle(c.name) },
          { header: "Code", accessor: (c) => <span className="font-mono-num">{c.code}</span> },
          { header: "City", accessor: (c) => toTitle(c.location.city) },
          {
            header: "Manager",
            accessor: (c) =>
              c.manager ? (
                <span>{toTitle(c.manager.full_name || "Manager")}</span>
              ) : (
                <div className="space-y-1">
                  <Badge tone="warning">No Manager Yet</Badge>
                  {isAdmin && centerState(c) !== "archived" && (
                    <div>
                      <Button size="sm" variant="outline" onClick={() => setAddFor(c)}>
                        <UserPlus className="h-3.5 w-3.5" /> Add Manager
                      </Button>
                    </div>
                  )}
                </div>
              ),
          },
          {
            header: "Coverage",
            accessor: (c) =>
              c.location.latitude != null ? (
                <span className="font-mono-num text-xs">
                  {c.location.latitude.toFixed(3)}, {c.location.longitude?.toFixed(3)} · {c.location.radius_km}km
                </span>
              ) : (
                <span className="text-xs text-[var(--color-text-secondary)]">Pincode Only</span>
              ),
          },
          {
            header: "Operation",
            accessor: (c) => (
              <div className="space-y-0.5">
                <Badge tone={c.operation?.type === "franchise" ? "info" : "neutral"}>{operationLabel(c.operation)}</Badge>
                {c.operation?.type === "franchise" && c.operation.partner?.name && (
                  <p className="text-xs text-[var(--color-text-secondary)]">
                    {toTitle(c.operation.partner.name)} · {c.operation.revenue_share_percent ?? 70}%
                  </p>
                )}
              </div>
            ),
          },
          {
            header: "Status",
            accessor: (c) => {
              const state = centerState(c);
              return (
                <Badge tone={state === "active" ? "success" : state === "paused" ? "warning" : "neutral"}>
                  {state === "active" ? "Active" : state === "paused" ? "Paused" : "Archived"}
                </Badge>
              );
            },
          },
          {
            header: "",
            accessor: (c) =>
              !canEdit ? null : centerState(c) === "archived" ? (
                <Button
                  size="sm"
                  variant="outline"
                  aria-label={`Restore ${c.name}`}
                  isLoading={restoreMutation.isPending && restoreMutation.variables?.id === c.id}
                  onClick={async () => {
                    const ok = await confirm({
                      title: `Restore ${toTitle(c.name)}?`,
                      message: "It comes back paused, with every record as it was. Switch it on when it is ready to take bookings.",
                      confirmLabel: "Restore",
                    });
                    if (ok) restoreMutation.mutate(c);
                  }}
                >
                  <RotateCcw className="h-3.5 w-3.5" /> Restore
                </Button>
              ) : (
              <div className="flex gap-2">
                <Button size="sm" variant="outline" aria-label={`Edit ${c.name}`} title="Edit" onClick={() => openEdit(c)}>
                  <Pencil className="h-3.5 w-3.5" />
                </Button>
                {isAdmin && c.manager && (
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={`Reset ${c.name} manager password`}
                    title="Reset Manager Password"
                    isLoading={resetPasswordMutation.isPending && resetPasswordMutation.variables?.id === c.id}
                    onClick={async () => {
                      const ok = await confirm({
                        title: `Reset ${toTitle(c.manager?.full_name || "Manager")}'s Password?`,
                        message: "Their current password stops working at once. You'll see the new temporary password once, to hand over.",
                        confirmLabel: "Reset Password",
                      });
                      if (ok) resetPasswordMutation.mutate(c);
                    }}
                  >
                    <KeyRound className="h-3.5 w-3.5" />
                  </Button>
                )}
                <Button size="sm" variant="outline" onClick={() => navigate(`/admin/service-centers/${c.id}/capacity`)}>
                  <CalendarClock className="h-3.5 w-3.5" /> Capacity
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={c.is_active ? `Pause ${c.name}` : `Resume ${c.name}`}
                  title={c.is_active ? "Pause (keeps all records)" : "Resume"}
                  isLoading={toggleActiveMutation.isPending && toggleActiveMutation.variables?.id === c.id}
                  disabled={toggleActiveMutation.isPending}
                  onClick={async () => {
                    // One tap used to switch a live center off — new bookings,
                    // coverage and slots for its area stop at once.
                    const ok = await confirm(
                      c.is_active
                        ? {
                            title: `Pause ${toTitle(c.name)}?`,
                            message:
                              "Customers in its area can't book until it's resumed. Bookings already made are not cancelled, and every record (bookings, money, salary, franchise) stays exactly as it is.",
                            confirmLabel: "Pause",
                            tone: "danger",
                          }
                        : { title: `Resume ${toTitle(c.name)}?`, message: "It starts taking bookings for its area right away.", confirmLabel: "Resume" }
                    );
                    if (ok) toggleActiveMutation.mutate(c);
                  }}
                >
                  <Power className="h-3.5 w-3.5" />
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={`Archive ${c.name}`}
                  title="Archive (keeps all records)"
                  isLoading={archiveMutation.isPending && archiveMutation.variables?.id === c.id}
                  onClick={async () => {
                    const ok = await confirm({
                      title: `Archive ${toTitle(c.name)}?`,
                      message:
                        "Nothing is deleted. Every booking, plan, payment, salary and franchise record stays, and the center still shows as \"Archived\" wherever history is viewed. It stops taking new bookings, and you can restore it later. Archiving isn't possible while it still has live bookings, staff, active plans or societies — pause it instead.",
                      confirmLabel: "Archive",
                      tone: "danger",
                    });
                    if (ok) archiveMutation.mutate(c);
                  }}
                >
                  <Archive className="h-3.5 w-3.5 text-[var(--color-error)]" />
                </Button>
              </div>
            ),
          },
        ]}
      />

      {copyFor && (
        <CopyCityDialog
          city={copyFor.city}
          cities={copyFor.cities}
          intro={`${toTitle(copyFor.city)} is a new city. Copy the services it will sell, then edit its prices under Services. Close this to keep it on the primary prices.`}
          onClose={() => setCopyFor(null)}
        />
      )}

      <ManagerCredentialsDialog
        credentials={credentials?.data ?? null}
        centerName={credentials?.centerName}
        heading={credentials?.heading}
        onClose={() => setCredentials(null)}
      />
      <AddManagerDialog center={addFor} onClose={() => setAddFor(null)} onCreated={afterManagerAdded} />
      {managerMissed && (
        <Modal open onClose={() => setManagerMissed(null)} title="Center Saved — Manager Not Created" maxWidth="max-w-md">
          <div className="space-y-3">
            <p className="text-sm text-[var(--color-text-primary)]">{managerMissed.error}</p>
            <p className="text-sm text-[var(--color-text-secondary)]">{toTitle(managerMissed.center.name)} is saved. Add its manager again with a different number or email.</p>
            <div className="grid grid-cols-2 gap-2">
              <Button type="button" variant="outline" onClick={() => setManagerMissed(null)}>
                Later
              </Button>
              <Button
                type="button"
                onClick={() => {
                  setAddFor(managerMissed.center);
                  setManagerMissed(null);
                }}
              >
                Add Manager
              </Button>
            </div>
          </div>
        </Modal>
      )}

      <Modal open={open} onClose={closeModal} title={editing ? "Edit Service Center" : "Add Service Center"} maxWidth="max-w-xl">
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            setError("");
            const problem = validateOperation(op, editing?.operation, !!editing);
            if (problem) return setError(problem);
            if (!editing && isAdmin && managerMode === "new") {
              if (newManager.full_name.trim().length < 2) return setError("Enter the manager's name, or choose Add Later.");
              if (!validateIndianMobile(newManager.phone)) return setError("Enter the manager's 10-digit mobile number, or choose Add Later.");
            }
            editing ? updateMutation.mutate() : createMutation.mutate();
          }}
        >
          <Input label="Center Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
          <Input label="Address" value={form.address} onChange={(e) => setForm({ ...form, address: e.target.value })} required />
          <div className="grid grid-cols-2 gap-3">
            <Input label="City" value={form.city} onChange={(e) => setForm({ ...form, city: e.target.value })} required />
            <Input label="State" value={form.state} onChange={(e) => setForm({ ...form, state: e.target.value })} required />
          </div>
          <Input label="Pincode" value={form.pincode} onChange={(e) => setForm({ ...form, pincode: e.target.value })} required />

          <div className="rounded-xl border border-dashed border-gray-300 p-4">
            <div className="mb-3 flex items-center justify-between">
              <p className="text-sm font-medium text-[var(--color-text-primary)]">Dispatch Coordinates</p>
              <Button type="button" size="sm" variant="outline" isLoading={locating} onClick={useMyLocation}>
                <LocateFixed className="h-3.5 w-3.5" /> Use My Location
              </Button>
            </div>
            <MapPicker
              latitude={form.latitude ? Number(form.latitude) : null}
              longitude={form.longitude ? Number(form.longitude) : null}
              onChange={(lat, lng) => setForm((f) => ({ ...f, latitude: String(lat), longitude: String(lng) }))}
            />
            <Input
              className="mt-3"
              label="Radius (Km)"
              type="number"
              min={1}
              value={form.radius_km}
              onChange={(e) => setForm({ ...form, radius_km: e.target.value })}
            />
            <p className="mt-2 text-xs text-[var(--color-text-secondary)]">
              Bookings within this radius auto-route here by distance; if left blank, dispatch falls back to pincode matching.
            </p>
          </div>

          <Input
            label="Service Pincodes (Comma Separated)"
            value={form.service_pincodes}
            onChange={(e) => setForm({ ...form, service_pincodes: e.target.value })}
            hint="e.g. 452001, 452002, 452010"
            required
          />
          <div className="grid grid-cols-2 gap-3">
            <Input label="Contact Phone" value={form.contact_phone} onChange={(e) => setForm({ ...form, contact_phone: e.target.value })} />
            <Input label="Contact Email" value={form.contact_email} onChange={(e) => setForm({ ...form, contact_email: e.target.value })} />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <Input label="Opens At" type="time" value={form.working_hours_start} onChange={(e) => setForm({ ...form, working_hours_start: e.target.value })} />
            <Input label="Closes At" type="time" value={form.working_hours_end} onChange={(e) => setForm({ ...form, working_hours_end: e.target.value })} />
          </div>

          <div className="rounded-xl border border-dashed border-gray-300 p-4">
            <p className="mb-1 text-sm font-medium text-[var(--color-text-primary)]">Booking Slot Duration</p>
            <p className="mb-3 text-xs text-[var(--color-text-secondary)]">
              Customers book into admin-generated slots (e.g. 9:00 AM – 12:00 PM) within the hours above — this only controls how
              long each slot is. Leave blank to use the platform-wide default from Pricing &amp; wallets.
            </p>
            <Input
              label="Slot Duration (Min)"
              type="number"
              min={5}
              placeholder="Platform default"
              className="max-w-xs"
              value={form.slot_duration_minutes}
              onChange={(e) => setForm({ ...form, slot_duration_minutes: e.target.value })}
            />
            <p className="mt-2 text-xs text-[var(--color-text-secondary)]">
              Daily booking limits, per-slot capacity, and capacity scheduling are all managed from this center's{" "}
              <span className="font-medium text-[var(--color-text-primary)]">Capacity</span> page, not here.
              {editing && (
                <>
                  {" "}
                  <button type="button" className="font-medium text-[var(--color-primary)] hover:underline" onClick={() => navigate(`/admin/service-centers/${editing.id}/capacity`)}>
                    Open Capacity →
                  </button>
                </>
              )}
            </p>
          </div>

          {editing || !isAdmin ? (
            <Select label="Manager" value={form.manager_id} onChange={(e) => setForm({ ...form, manager_id: e.target.value })}>
              <option value="">Not Assigned</option>
              {(managers?.data || []).map((m) => (
                <option key={m.id} value={m.id}>
                  {m.full_name}
                </option>
              ))}
            </Select>
          ) : (
            <div className="space-y-3 rounded-xl border border-[#E4E9F1] p-3.5">
              <div>
                <p className="text-sm font-semibold text-[var(--color-text-primary)]">Center Manager</p>
                <p className="text-xs text-[var(--color-text-secondary)]">The manager signs in with their mobile number and a temporary password you get after saving.</p>
              </div>
              <div className="grid grid-cols-3 gap-1 rounded-xl bg-[#EEF3FA] p-1" role="tablist">
                {([["new", "New Manager"], ["existing", "Existing"], ["later", "Add Later"]] as const).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    role="tab"
                    aria-selected={managerMode === key}
                    onClick={() => setManagerMode(key)}
                    className={`min-h-[40px] rounded-lg text-sm font-semibold ${managerMode === key ? "bg-white text-[var(--color-text-primary)] shadow-sm" : "text-[var(--color-text-secondary)]"}`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              {managerMode === "new" && (
                <div className="space-y-3">
                  <Input label="Manager Name" value={newManager.full_name} onChange={(e) => setNewManager({ ...newManager, full_name: e.target.value })} />
                  <div className="grid grid-cols-2 gap-3">
                    <Input label="Mobile Number" inputMode="numeric" value={newManager.phone} onChange={(e) => setNewManager({ ...newManager, phone: e.target.value })} />
                    <Input label="Email (Optional)" type="email" value={newManager.email} onChange={(e) => setNewManager({ ...newManager, email: e.target.value })} />
                  </div>
                </div>
              )}
              {managerMode === "existing" && (
                <Select label="Manager" value={form.manager_id} onChange={(e) => setForm({ ...form, manager_id: e.target.value })}>
                  <option value="">Not Assigned</option>
                  {(managers?.data || []).map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.full_name}
                    </option>
                  ))}
                </Select>
              )}
              {managerMode === "later" && <p className="text-xs text-[var(--color-text-secondary)]">The center will show "No Manager Yet" with an Add Manager button until you add one.</p>}
            </div>
          )}

          <CenterOperationFields value={op} onChange={setOp} center={editing} />

          {error && <p role="alert" className="text-sm text-[var(--color-error)]">{error}</p>}
          <Button type="submit" className="w-full" isLoading={createMutation.isPending || updateMutation.isPending}>
            {editing ? "Save Changes" : "Add Service Center"}
          </Button>
        </form>
      </Modal>
    </div>
  );
}
