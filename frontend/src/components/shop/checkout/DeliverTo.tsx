import { useState } from "react";
import { ChevronDown, MapPin, Plus } from "lucide-react";
import { ErrorState, Spinner } from "../../ui";
import { ShopAddressCard } from "../address/ShopAddressCard";
import { ShopAddressForm } from "../address/ShopAddressForm";
import { streetLine } from "../../../lib/shopAddress";
import { MUTED, NAVY, RULE } from "../tokens";
import type { DeliveryChoice } from "./useDeliveryAddress";

/** The chosen address on one card; "Change" opens the rest of the address book underneath. */
export function DeliverTo({ d, error }: { d: DeliveryChoice; error?: string | null }) {
  const { book, selected } = d;
  const open = d.expanded && !d.formOpen;
  const [full, setFull] = useState(false);
  const compact = !d.formOpen && !open && !!selected;
  return (
    <section aria-label="Delivery address" className={`rounded-[16px] border bg-white ${compact ? "px-3.5 py-2.5" : "p-4"}`} style={{ borderColor: error ? "#F0A9A2" : RULE }}>
      <div className="flex items-center justify-between gap-3">
        <h2 className={`flex items-center gap-1.5 font-bold ${compact ? "text-[13.5px]" : "text-[15px]"}`}><MapPin className="h-4 w-4" aria-hidden="true" />{d.formOpen ? (d.editing?.id ? "Edit Address" : "Delivery Address") : "Deliver To"}</h2>
        {!d.formOpen && selected && (
          <button type="button" onClick={() => d.setExpanded(!d.expanded)} aria-expanded={open} className="flex h-8 items-center gap-1 rounded-full border px-3 text-[12.5px] font-semibold" style={{ borderColor: RULE }}>
            {open ? "Close" : "Change"}<ChevronDown className={`h-4 w-4 transition-transform duration-200 ${open ? "rotate-180" : ""}`} aria-hidden="true" />
          </button>
        )}
      </div>

      {book.loading ? <Spinner /> : book.error ? <ErrorState message="Couldn't load your saved addresses." onRetry={() => void book.retry()} /> : d.formOpen ? (
        <form className="mt-4" noValidate onSubmit={(e) => { e.preventDefault(); void d.save(); }}>
          <ShopAddressForm value={d.form} onChange={d.setForm} showErrors={d.tried} isDefault={d.makeDefault || d.empty} onDefaultChange={d.setMakeDefault} />
          <div className="mt-5 flex flex-wrap items-center gap-3">
            <button type="submit" disabled={book.save.isPending} className="h-11 rounded-xl px-6 text-[14px] font-bold text-white disabled:opacity-60" style={{ backgroundColor: NAVY }}>{book.save.isPending ? "Saving" : "Save Address"}</button>
            {!d.empty && <button type="button" onClick={d.closeForm} className="min-h-[44px] text-[13.5px] font-semibold underline underline-offset-4">Cancel</button>}
          </div>
        </form>
      ) : open ? (
        <div className="mt-3 space-y-3">
          <div className="space-y-3" role="radiogroup" aria-label="Saved delivery addresses">
            {book.list.map((a) => <ShopAddressCard key={a.id} a={a} selected={a.id === selected?.id} onSelect={() => d.pick(a.id)} onEdit={() => d.openForm(a)} onDelete={() => void book.remove(a)} />)}
          </div>
          <button type="button" onClick={() => d.openForm(null)} className="flex h-12 w-full items-center justify-center gap-2 rounded-xl border-2 border-dashed text-[14px] font-semibold" style={{ borderColor: NAVY, color: NAVY }}><Plus className="h-4 w-4" aria-hidden="true" />Add New Address</button>
        </div>
      ) : selected ? (
        <div className="mt-0.5 text-[13px] leading-snug">
          <div className="flex items-baseline gap-2">
            <p className={`min-w-0 flex-1 ${full ? "break-words" : "truncate"}`}>{streetLine(selected)}, {selected.city}, {selected.state} {selected.pincode}</p>
            <button type="button" onClick={() => setFull(!full)} aria-expanded={full} className="shrink-0 py-1 text-[12px] font-semibold underline underline-offset-4" style={{ color: MUTED }}>{full ? "See Less" : "See More"}</button>
          </div>
          {full && <p className="text-[12px]" style={{ color: MUTED }}>{[selected.name, selected.phone, selected.alt_phone].filter(Boolean).join(", ")} ({selected.address_type === "office" ? "Office" : "Home"})</p>}
        </div>
      ) : null}
      {error && <p className="mt-3 rounded-xl bg-[#FEF3F2] px-3.5 py-2.5 text-[13.5px] text-[#B42318]" role="alert">{error}</p>}
    </section>
  );
}
