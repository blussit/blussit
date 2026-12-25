import { useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Camera, RefreshCw } from "lucide-react";
import { payrollApi } from "../../api/payroll";
import { uploadApi } from "../../api/upload";
import { PayFields, emptyPayDraft, payDraftError, payDraftToPayload, type PayDraft } from "../payroll/PayFields";
import { useDefaultCaptainPay } from "../payroll/useDefaultCaptainPay";
import { Button, Input, Modal, Select } from "../ui";
import { getErrorMessage } from "../../lib/api-client";
import { validateIndianMobile } from "../../lib/validators";
import { centerLabel } from "../../lib/centerLabel";
import type { ServiceCenter } from "../../types";

const emptyForm = { full_name: "", email: "", phone: "", password: "", photo_url: "" };
const randomTempPassword = () => `Cap${Math.random().toString(36).slice(2, 8)}${Math.floor(Math.random() * 90 + 10)}`;

/** A new captain with their pay terms. A manager adds to their own center; an admin picks the center. */
export function AddCaptainModal({ open, onClose, centerId, centers }: { open: boolean; onClose: () => void; centerId: string; centers?: ServiceCenter[] }) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState(emptyForm);
  const [center, setCenter] = useState(centerId);
  const [pay, setPay] = useState<PayDraft>(() => emptyPayDraft());
  const [payPrefilled, setPayPrefilled] = useState(false);
  const [error, setError] = useState("");
  const [uploading, setUploading] = useState(false);
  const photoInput = useRef<HTMLInputElement>(null);

  const forCenter = centers ? center : centerId;
  // The center's suggested pay, when it has one — a prefill, never forced.
  const { defaultPay } = useDefaultCaptainPay(forCenter, open);
  useEffect(() => {
    if (!open) {
      setCenter(centerId);
      setForm(emptyForm);
      setPay(emptyPayDraft());
      setPayPrefilled(false);
      setError("");
    }
  }, [open, centerId]);
  useEffect(() => {
    if (!open || payPrefilled || !defaultPay) return;
    setPay(emptyPayDraft(defaultPay));
    setPayPrefilled(true);
  }, [open, payPrefilled, defaultPay]);

  const create = useMutation({
    mutationFn: () =>
      payrollApi.createCaptain({
        full_name: form.full_name,
        email: form.email.trim().toLowerCase() || undefined,
        phone: validateIndianMobile(form.phone) || form.phone,
        password: form.password,
        photo_url: form.photo_url || undefined,
        service_center_id: centers ? center : undefined,
        pay: payDraftToPayload(pay),
      }),
    onSuccess: () => {
      for (const key of ["center-captains-page", "center-captains-list", "admin-captains", "payroll-captains"]) queryClient.invalidateQueries({ queryKey: [key] });
      onClose();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  return (
    <Modal open={open} onClose={onClose} title="Add Captain">
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          setError("");
          if (create.isPending) return;
          // The same rules the server applies — said before the round trip.
          if (centers && !center) return setError("Choose the service center.");
          if (form.full_name.trim().length < 2) return setError("Enter the captain's full name.");
          if (!validateIndianMobile(form.phone)) return setError("Enter a valid 10-digit mobile number.");
          if (form.email.trim() && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email.trim())) return setError("Enter a valid email or leave it blank.");
          if (form.password.length < 8) return setError("The password needs at least 8 characters.");
          const payError = payDraftError(pay);
          if (payError) return setError(payError);
          create.mutate();
        }}
      >
        {/* The customer sees this photo on "Your captain", so it is asked for up front. */}
        <div className="flex items-center gap-4">
          <button
            type="button"
            onClick={() => photoInput.current?.click()}
            className="flex h-16 w-16 shrink-0 items-center justify-center overflow-hidden rounded-full border-2 border-dashed border-gray-300 bg-gray-50 text-gray-400"
            aria-label="Add profile photo"
          >
            {form.photo_url ? <img src={form.photo_url} alt="Captain" className="h-full w-full object-cover" /> : uploading ? <RefreshCw className="h-5 w-5 animate-spin" /> : <Camera className="h-5 w-5" />}
          </button>
          <p className="text-xs text-[var(--color-text-secondary)]">
            <span className="block text-sm font-medium text-[var(--color-text-primary)]">Profile Photo</span>
            Customers see it when this captain is assigned.
          </p>
          <input
            ref={photoInput}
            type="file"
            accept="image/*"
            className="hidden"
            onChange={async (e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (!file) return;
              setUploading(true);
              try {
                const url = await uploadApi.photo(file, { optimize: true });
                setForm((f) => ({ ...f, photo_url: url }));
              } catch (err) {
                setError(getErrorMessage(err));
              } finally {
                setUploading(false);
              }
            }}
          />
        </div>

        {centers && (
          <Select label="Service Center" value={center} onChange={(e) => { setCenter(e.target.value); setPayPrefilled(false); }}>
            <option value="">Choose A Center</option>
            {centers.map((c) => (
              <option key={c.id} value={c.id}>
                {centerLabel(c)}
              </option>
            ))}
          </Select>
        )}
        <Input label="Full Name" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} required />
        <Input label="Phone Number" inputMode="tel" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} placeholder="9876543210" hint="Job alerts and the customer's call button use it." required />
        <Input label="Email (Optional)" type="email" autoCapitalize="none" autoCorrect="off" spellCheck={false} value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value.toLowerCase() })} />
        <div className="flex items-end gap-2">
          <Input label="Temporary Password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} hint="At least 8 characters." required />
          <Button type="button" variant="outline" className="mb-6 shrink-0" onClick={() => setForm({ ...form, password: randomTempPassword() })}>
            Generate
          </Button>
        </div>
        <PayFields value={pay} onChange={setPay} prefilled={payPrefilled} />
        {error && <p role="alert" className="text-sm text-[var(--color-error)]">{error}</p>}
        <Button type="submit" className="w-full" disabled={uploading} isLoading={create.isPending}>
          Add Captain
        </Button>
      </form>
    </Modal>
  );
}
