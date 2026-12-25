import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MapPin, Pencil, Plus, Trash2 } from "lucide-react";
import { addressApi } from "../../api/profile";
import { Badge, Button, Card, EmptyState, ErrorState, Input, Modal, Skeleton } from "../../components/ui";
import { LocationPicker, type LocationValue } from "../../components/shared/LocationPicker";
import { getErrorMessage } from "../../lib/api-client";
import { useConfirm } from "../../context/ConfirmContext";
import { PageHeader } from "../../components/customer/ui";

const emptyForm = {
  label: "Home",
  line1: "",
  landmark: "",
  city: "",
  state: "",
  pincode: "",
  latitude: null as number | null,
  longitude: null as number | null,
  is_default: false,
};

/** "75, New Palasia, Indore, Madhya Pradesh - 452001": the saved line1 already
 *  carries the pin's area and city, so a city/state that is already one of its
 *  comma-separated parts (any case) isn't repeated. */
function addressLine(a: { line1: string; city: string; state: string; pincode: string }) {
  const parts = a.line1.split(",").map((p) => p.trim()).filter(Boolean);
  const seen = new Set(parts.map((p) => p.toLowerCase()));
  for (const extra of [a.city, a.state]) {
    const t = (extra || "").trim();
    if (t && !seen.has(t.toLowerCase())) {
      parts.push(t);
      seen.add(t.toLowerCase());
    }
  }
  return `${parts.join(", ")}${a.pincode ? ` - ${a.pincode}` : ""}`;
}

export default function AddressesPage() {
  const queryClient = useQueryClient();
  const confirm = useConfirm();
  const { data: addresses, isLoading, isError, isFetching, refetch } = useQuery({ queryKey: ["addresses"], queryFn: addressApi.list });
  const [open, setOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState(emptyForm);
  const [location, setLocation] = useState<LocationValue | null>(null);
  const [mapsDown, setMapsDown] = useState(false);
  const [error, setError] = useState("");
  const [deleteError, setDeleteError] = useState("");

  const createMutation = useMutation({
    mutationFn: () => {
      const payload = {
        ...form,
        // The pin's area/city ride along once — an edited address already
        // carries them in line1, and re-pinning used to append them again.
        line1: location
          ? [form.line1.trim(), ...[location.area, location.city].filter((part) => part && !form.line1.toLowerCase().includes(part.toLowerCase()))]
              .filter(Boolean)
              .join(", ")
          : form.line1,
        latitude: form.latitude ?? undefined,
        longitude: form.longitude ?? undefined,
      };
      // Edit = same form, PUT — no more delete-and-re-add to fix a typo.
      return editingId ? addressApi.update(editingId, payload) : addressApi.create(payload);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["addresses"] });
      setOpen(false);
      setEditingId(null);
      setForm(emptyForm);
      setLocation(null);
      setError("");
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const deleteMutation = useMutation({
    mutationFn: addressApi.remove,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["addresses"] });
      setDeleteError("");
    },
    // e.g. the backend now refuses to delete an address an active booking
    // still references — surfaced here rather than silently doing nothing.
    onError: (err) => setDeleteError(getErrorMessage(err)),
  });

  const handleDelete = async (id: string, label: string) => {
    if (!(await confirm({ title: `Remove "${label}"?`, message: "This can't be undone.", tone: "danger" }))) return;
    setDeleteError("");
    deleteMutation.mutate(id);
  };

  return (
    <div className="space-y-6">
      <PageHeader
        back="/app/settings"
        title="My Addresses"
        right={
          <Button variant="info" onClick={() => setOpen(true)}>
            <Plus className="h-4 w-4" />
            <span className="sm:hidden">Add</span>
            <span className="hidden sm:inline">Add Address</span>
          </Button>
        }
      />

      {deleteError && <p className="text-sm text-[var(--color-error)]">{deleteError}</p>}

      {isLoading ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-busy="true">
          {[0, 1, 2].map((i) => <Skeleton key={i} className="h-32" />)}
        </div>
      ) : isError && !addresses ? (
        <ErrorState message="Couldn't load your addresses." busy={isFetching} onRetry={() => void refetch()} />
      ) : !addresses?.length ? (
        <EmptyState icon={MapPin} title="No Addresses Yet" action={<Button variant="info" onClick={() => setOpen(true)}>Add Address</Button>} />
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {addresses.map((a) => (
            <Card key={a.id} className="p-5">
              <div className="flex items-start justify-between">
                <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-[#EEF3FA] text-[#0E1A33]">
                  <MapPin className="h-5 w-5" />
                </span>
                <div className="-mr-2 -mt-1 flex items-center">
                  {a.is_default && <span className="mr-1"><Badge>Default</Badge></span>}
                  <button
                    title="Edit"
                    aria-label={`Edit ${a.label}`}
                    onClick={() => {
                      setEditingId(a.id);
                      setLocation(null);
                      setForm({
                        label: a.label,
                        line1: a.line1,
                        landmark: a.landmark || "",
                        city: a.city,
                        state: a.state,
                        pincode: a.pincode,
                        latitude: a.latitude ?? null,
                        longitude: a.longitude ?? null,
                        is_default: !!a.is_default,
                      });
                      setError("");
                      setOpen(true);
                    }}
                    className="flex h-10 w-10 items-center justify-center rounded-full text-gray-400 hover:text-[#0E1A33]"
                  >
                    <Pencil className="h-4 w-4" />
                  </button>
                  <button title="Remove" aria-label={`Remove ${a.label}`} onClick={() => handleDelete(a.id, a.label)} className="flex h-10 w-10 items-center justify-center rounded-full text-gray-400 hover:text-[var(--color-error)]">
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
              </div>
              <h3 className="mt-3 font-semibold text-[#0E1A33]">{a.label}</h3>
              <p className="mt-0.5 text-sm text-gray-600">
                {addressLine(a)}
              </p>
              {a.latitude == null && (
                <p className="mt-1.5 text-xs text-amber-700">No map pin — edit to add one.</p>
              )}
            </Card>
          ))}
        </div>
      )}

      <Modal
        open={open}
        onClose={() => {
          setOpen(false);
          setEditingId(null);
          setForm(emptyForm);
          setLocation(null);
        }}
        title={editingId ? "Edit Address" : "Add An Address"}
        maxWidth="max-w-xl"
      >
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            setError("");
            // The API needs a 6-digit pincode on every address. It comes from the map
            // pin; when the pin has none (or the map is down) the box below asks for it.
            if (!/^\d{6}$/.test(form.pincode.trim())) {
              setError("Enter a valid 6-digit pincode.");
              return;
            }
            createMutation.mutate();
          }}
        >
          <div>
            <p className="mb-1.5 text-sm font-medium text-[var(--color-text-primary)]">Pin Your Exact Location</p>
            <LocationPicker
              value={location}
              onUnavailable={() => setMapsDown(true)}
              onChange={(v) => {
                setLocation(v);
                setForm((f) => ({
                  ...f,
                  latitude: v.latitude,
                  longitude: v.longitude,
                  city: v.city || "Indore",
                  state: v.state || "Madhya Pradesh",
                  pincode: v.pincode || f.pincode,
                }));
              }}
            />
          </div>
          <Input label="Label (e.g. Home, Office)" value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} required />
          <Input label="House / Flat, Gali No." placeholder="e.g. 75, Gali No. 2" value={form.line1} onChange={(e) => setForm({ ...form, line1: e.target.value })} required />
          <Input label="Landmark (Optional)" value={form.landmark} onChange={(e) => setForm({ ...form, landmark: e.target.value })} />
          {mapsDown && (
            <div className="grid grid-cols-2 gap-3">
              <Input label="City" value={form.city} onChange={(e) => setForm({ ...form, city: e.target.value })} required />
              <Input label="State" value={form.state} onChange={(e) => setForm({ ...form, state: e.target.value })} required />
            </div>
          )}
          {(mapsDown || !!editingId || (form.latitude != null && !location?.pincode)) && (
            <Input
              label="Pincode"
              value={form.pincode}
              onChange={(e) => setForm({ ...form, pincode: e.target.value.replace(/\D/g, "").slice(0, 6) })}
              inputMode="numeric"
              pattern="[0-9]{6}"
              maxLength={6}
              autoComplete="postal-code"
              title="6-digit pincode"
              required
            />
          )}
          <label className="flex items-center gap-2 text-sm text-[var(--color-text-secondary)]">
            <input type="checkbox" checked={form.is_default} onChange={(e) => setForm({ ...form, is_default: e.target.checked })} />
            Set As Default Address
          </label>
          {error && <p className="text-sm text-[var(--color-error)]">{error}</p>}
          {!mapsDown && form.latitude == null && (
            <p className="text-xs text-amber-700">Pin your location on the map first.</p>
          )}
          <Button type="submit" variant="info" className="w-full" disabled={!editingId && !mapsDown && form.latitude == null} isLoading={createMutation.isPending}>
            {editingId ? "Save Changes" : "Add Address"}
          </Button>
        </form>
      </Modal>
    </div>
  );
}
