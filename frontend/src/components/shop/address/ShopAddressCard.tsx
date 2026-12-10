import { IVORY, MUTED, NAVY, RULE } from "../tokens";
import { streetLine } from "../../../lib/shopAddress";
import type { SavedAddress } from "../../../api/shop";

interface Props {
  a: SavedAddress;
  /** Given, the card is a choice (checkout); without it, it is just listed. */
  onSelect?: () => void;
  selected?: boolean;
  onEdit: () => void;
  onDelete: () => void;
  onMakeDefault?: () => void;
}

const action = "min-h-[36px] text-[13px] font-semibold underline underline-offset-4";

export function ShopAddressCard({ a, onSelect, selected, onEdit, onDelete, onMakeDefault }: Props) {
  const body = (
    <>
      {onSelect && <input type="radio" name="delivery-address" checked={!!selected} onChange={onSelect} className="mt-1 h-4 w-4 shrink-0 accent-[#0F1A3A]" />}
      <span className="min-w-0 flex-1 break-words text-[14.5px] leading-snug">
        <span className="flex flex-wrap items-center gap-2">
          <b>{a.name}</b>
          <span className="rounded-full border px-2 py-px text-[11.5px] font-semibold" style={{ borderColor: RULE }}>{a.address_type === "office" ? "Office" : "Home"}</span>
          {a.is_default && <span className="rounded-full bg-green-50 px-2 py-px text-[11.5px] font-semibold text-green-700">Default</span>}
        </span>
        <span className="mt-1 block">{streetLine(a)}</span>
        <span className="block">{a.city}, {a.state} {a.pincode}</span>
        <span className="mt-1 block text-[13.5px]" style={{ color: MUTED }}>{[a.phone, a.alt_phone].filter(Boolean).join(", ")}</span>
      </span>
    </>
  );
  return (
    <div className="rounded-[20px] border-2 p-4" style={{ borderColor: selected ? NAVY : RULE, backgroundColor: selected ? IVORY : "#fff", color: NAVY }}>
      {onSelect ? <label className="flex cursor-pointer items-start gap-3">{body}</label> : <div className="flex items-start gap-3">{body}</div>}
      <div className={`mt-2 flex flex-wrap gap-x-5 ${onSelect ? "pl-7" : ""}`}>
        <button type="button" onClick={onEdit} className={action}>Edit</button>
        <button type="button" onClick={onDelete} className={action} style={{ color: MUTED }}>Delete</button>
        {onMakeDefault && !a.is_default && <button type="button" onClick={onMakeDefault} className={action} style={{ color: MUTED }}>Make Default</button>}
      </div>
    </div>
  );
}
