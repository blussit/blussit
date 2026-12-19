import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Check, Copy } from "lucide-react";
import { adminServiceCenterApi, type CenterManagerCredentials } from "../../api/admin";
import { Button, Input, Modal } from "../ui";
import { getErrorMessage } from "../../lib/api-client";
import { validateIndianMobile } from "../../lib/validators";
import { useToast } from "../../context/ToastContext";
import { toTitle } from "../../lib/titleCase";
import type { ServiceCenter } from "../../types";

const loginUrl = () => `${window.location.origin}/login`;

function CopyRow({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  const { push } = useToast();
  const [done, setDone] = useState(false);
  const copy = () => {
    void navigator.clipboard?.writeText(value).then(() => {
      setDone(true);
      push({ tone: "success", title: `${label} Copied` });
      setTimeout(() => setDone(false), 1500);
    }).catch(() => undefined);
  };
  return (
    <div className="flex items-center justify-between gap-3 rounded-xl border border-[#E4E9F1] px-3.5 py-2.5">
      <div className="min-w-0">
        <p className="text-xs text-[var(--color-text-secondary)]">{label}</p>
        <p className={`truncate text-[15px] font-semibold text-[var(--color-text-primary)] ${mono ? "font-mono-num tracking-wide" : ""}`}>{value}</p>
      </div>
      <Button type="button" size="sm" variant="outline" aria-label={`Copy ${label}`} onClick={copy}>
        {done ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
      </Button>
    </div>
  );
}

/** The manager's login, shown once: after creating a manager or resetting their password. */
export function ManagerCredentialsDialog({
  credentials,
  centerName,
  heading = "Manager Created",
  onClose,
}: {
  credentials: CenterManagerCredentials | null;
  centerName?: string;
  heading?: string;
  onClose: () => void;
}) {
  const { push } = useToast();
  if (!credentials) return null;
  const message =
    `Blussit manager login${centerName ? ` — ${toTitle(centerName)}` : ""}\n` +
    `Login: ${loginUrl()}\nID: ${credentials.login_id}\nTemporary password: ${credentials.temp_password}\n` +
    "You will be asked to choose your own password at the first login.";
  return (
    <Modal open onClose={onClose} title={heading} maxWidth="max-w-md">
      <div className="space-y-3">
        <p className="text-sm text-[var(--color-text-secondary)]">
          {toTitle(credentials.manager.full_name || "Manager")}
          {centerName ? ` · ${toTitle(centerName)}` : ""}
        </p>
        <CopyRow label="Login Page" value={loginUrl()} />
        <CopyRow label="Login ID" value={credentials.login_id} />
        <CopyRow label="Temporary Password" value={credentials.temp_password} mono />
        <p className="rounded-xl bg-[#FFF8E1] px-3.5 py-2.5 text-sm font-medium text-[#7A5B00]">
          Shown Only Once — Copy It Now. They Choose Their Own Password At The First Login.
        </p>
        {credentials.whatsapp_sent !== undefined && (
          <p className="text-sm text-[var(--color-text-secondary)]">
            {credentials.whatsapp_sent ? "The password was also sent on WhatsApp." : "WhatsApp didn't go out — give them the password yourself."}
          </p>
        )}
        <div className="grid grid-cols-2 gap-2 pt-1">
          <Button
            type="button"
            variant="outline"
            onClick={() => void navigator.clipboard?.writeText(message).then(() => push({ tone: "success", title: "Login Details Copied" })).catch(() => undefined)}
          >
            <Copy className="h-4 w-4" /> Copy All
          </Button>
          <Button type="button" onClick={onClose}>
            Done
          </Button>
        </div>
      </div>
    </Modal>
  );
}

/** A center with no manager yet: three fields, then the login is shown once. */
export function AddManagerDialog({
  center,
  onClose,
  onCreated,
}: {
  center: ServiceCenter | null;
  onClose: () => void;
  onCreated: (credentials: CenterManagerCredentials, center: ServiceCenter) => void;
}) {
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [email, setEmail] = useState("");
  const [error, setError] = useState("");
  const create = useMutation({
    mutationFn: () =>
      adminServiceCenterApi.addManager(center!.id, { full_name: name.trim(), phone: validateIndianMobile(phone) || phone.trim(), ...(email.trim() ? { email: email.trim() } : {}) }),
    onSuccess: (credentials) => {
      onCreated(credentials, center!);
      setName("");
      setPhone("");
      setEmail("");
    },
    onError: (err) => setError(getErrorMessage(err)),
  });
  if (!center) return null;
  const close = () => {
    setError("");
    onClose();
  };
  return (
    <Modal open onClose={close} title={`Add Manager — ${toTitle(center.name)}`} maxWidth="max-w-md">
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          setError("");
          if (name.trim().length < 2) return setError("Enter the manager's name.");
          if (!validateIndianMobile(phone)) return setError("Enter a valid 10-digit mobile number.");
          create.mutate();
        }}
      >
        <Input label="Manager Name" value={name} onChange={(e) => setName(e.target.value)} required />
        <Input label="Mobile Number" value={phone} onChange={(e) => setPhone(e.target.value)} inputMode="numeric" required />
        <Input label="Email (Optional)" type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
        <p className="text-xs text-[var(--color-text-secondary)]">A temporary password is created for you to hand over. They choose their own at the first login.</p>
        {error && <p role="alert" className="text-sm text-[var(--color-error)]">{error}</p>}
        <Button type="submit" className="w-full" isLoading={create.isPending}>
          Create Manager
        </Button>
      </form>
    </Modal>
  );
}
