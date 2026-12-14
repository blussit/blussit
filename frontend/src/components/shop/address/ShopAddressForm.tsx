import { useEffect, useRef, type ChangeEvent, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, CircleAlert } from "lucide-react";
import { Select } from "../../ui/Select";
import { MUTED, NAVY, RULE, IVORY } from "../tokens";
import { INDIAN_STATES } from "../../../lib/indianStates";
import { addressErrors, isPincode } from "../../../lib/shopAddress";
import { shopApi, type DeliveryAddress } from "../../../api/shop";

const inputCls = "h-12 w-full rounded-xl border bg-white px-4 text-[15px] outline-none transition-shadow placeholder:text-[#94A3B8] focus:shadow-[0_0_0_3px_rgba(35,64,142,0.22)] aria-[invalid=true]:!border-[#B42318]";
const DIGITS: Partial<Record<keyof DeliveryAddress, number>> = { phone: 10, alt_phone: 10, pincode: 6 };

interface Props {
  value: DeliveryAddress;
  onChange: (next: DeliveryAddress) => void;
  showErrors: boolean;
  isDefault: boolean;
  onDefaultChange: (on: boolean) => void;
}

/** A delivery address the way the courier needs it. The pincode comes first: it fills in the city and state and says
 *  straight away whether the parcel can get there. */
export function ShopAddressForm({ value: f, onChange, showErrors, isDefault, onDefaultChange }: Props) {
  const errors = addressErrors(f);
  const fill = useRef(false); // fill city and state only after the customer types a pincode, never over a loaded address
  const pinOk = isPincode(f.pincode);
  const { data: pin, isFetching } = useQuery({ queryKey: ["shop-pincode", f.pincode], queryFn: () => shopApi.pincode(f.pincode), enabled: pinOk, staleTime: 600_000, retry: false });

  useEffect(() => {
    if (!fill.current || !pin || pin.pincode !== f.pincode) return;
    fill.current = false;
    if (pin.city || pin.state) onChange({ ...f, city: pin.city || f.city, state: pin.state || f.state });
  }, [pin, f, onChange]);

  const set = (k: keyof DeliveryAddress) => (e: ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
    const max = DIGITS[k];
    const v = max ? e.target.value.replace(/\D/g, "").slice(0, max) : e.target.value;
    if (k === "pincode") fill.current = true;
    onChange({ ...f, [k]: v });
  };

  const field = (k: keyof DeliveryAddress, label: string, node: (props: Record<string, unknown>) => ReactNode, className = "") => {
    const error = showErrors ? errors[k] : undefined;
    return (
      <div className={className}>
        <label className="mb-1.5 block text-[13.5px] font-semibold" style={{ color: NAVY }} htmlFor={`addr-${k}`}>{label}</label>
        {node({ id: `addr-${k}`, value: f[k], onChange: set(k), "aria-invalid": !!error, "aria-describedby": error ? `addr-${k}-error` : undefined, className: inputCls, style: { borderColor: RULE } })}
        {error && <p id={`addr-${k}-error`} className="mt-1 text-[12.5px] text-[#B42318]" role="alert">{error}</p>}
      </div>
    );
  };

  const status = !pinOk ? null : isFetching ? <span style={{ color: MUTED }}>Checking delivery...</span>
    : pin && !pin.deliverable ? <span className="flex items-start gap-1.5 text-[#B42318]"><CircleAlert className="mt-px h-4 w-4 shrink-0" aria-hidden="true" />{pin.message}</span>
    : pin?.checked ? <span className="flex items-start gap-1.5 text-[#15803D]"><Check className="mt-px h-4 w-4 shrink-0" strokeWidth={3} aria-hidden="true" />We deliver to {pin.city || f.pincode}</span>
    : null;

  return (
    <div className="space-y-6">
      <fieldset className="space-y-4">
        <legend className="mb-3 text-[15px] font-bold" style={{ color: NAVY }}>Where Should We Deliver?</legend>
        <div className="grid gap-4 sm:grid-cols-3">
          <div>
            {field("pincode", "Pincode", (p) => <input {...p} inputMode="numeric" autoComplete="postal-code" placeholder="6 digits" />)}
          </div>
          {field("city", "City", (p) => <input {...p} autoComplete="address-level2" maxLength={60} />)}
          {field("state", "State", (p) => <Select id={p.id as string} value={f.state} onChange={set("state")} aria-label="State" autoComplete="address-level1" className="!h-12 !text-[15px]">{INDIAN_STATES.map((s) => <option key={s} value={s}>{s}</option>)}</Select>)}
        </div>
        {status && <p className="-mt-2 text-[13px] font-medium" aria-live="polite">{status}</p>}
        {field("line1", "House Or Flat Number And Building", (p) => <input {...p} autoComplete="address-line1" maxLength={100} placeholder="Flat 302, Shanti Residency" />)}
        {field("line2", "Road, Area Or Colony", (p) => <input {...p} autoComplete="address-line2" maxLength={150} placeholder="AB Road, Vijay Nagar" />)}
        {field("landmark", "Landmark (Optional)", (p) => <input {...p} maxLength={100} placeholder="Opposite the water tank" />)}
      </fieldset>

      <fieldset className="space-y-4">
        <legend className="mb-3 text-[15px] font-bold" style={{ color: NAVY }}>Who Will Receive It?</legend>
        {field("name", "Full Name", (p) => <input {...p} autoComplete="name" maxLength={80} />)}
        <div className="grid gap-4 sm:grid-cols-2">
          {field("phone", "Mobile Number", (p) => <input {...p} inputMode="numeric" autoComplete="tel-national" placeholder="10-digit number" />)}
          {field("alt_phone", "Alternate Number (Optional)", (p) => <input {...p} inputMode="numeric" placeholder="If we can't reach you" />)}
        </div>
      </fieldset>

      <div>
        <p className="mb-1.5 text-[13.5px] font-semibold" style={{ color: NAVY }} id="addr-type">Address Type</p>
        <div className="flex gap-2" role="radiogroup" aria-labelledby="addr-type">
          {(["home", "office"] as const).map((t) => (
            <button key={t} type="button" role="radio" aria-checked={f.address_type === t} onClick={() => onChange({ ...f, address_type: t })} className="h-11 min-w-[104px] rounded-xl border-2 px-4 text-[14px] font-semibold" style={{ borderColor: f.address_type === t ? NAVY : RULE, backgroundColor: f.address_type === t ? IVORY : "#fff", color: NAVY }}>
              {t === "home" ? "Home" : "Office"}
            </button>
          ))}
        </div>
        <label className="mt-4 flex cursor-pointer items-center gap-2.5 text-[14px]" style={{ color: NAVY }}>
          <input type="checkbox" checked={isDefault} onChange={(e) => onDefaultChange(e.target.checked)} className="h-4 w-4 accent-[#0F1A3A]" />
          Use this as my default delivery address
        </label>
      </div>
    </div>
  );
}
