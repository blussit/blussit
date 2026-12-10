import { useState } from "react";
import { Plus } from "lucide-react";
import { ErrorState, Spinner } from "../../components/ui";
import { btn, card, PageHeader } from "../../components/customer/ui";
import { ShopAddressCard } from "../../components/shop/address/ShopAddressCard";
import { ShopAddressForm } from "../../components/shop/address/ShopAddressForm";
import { useShopAddresses } from "../../components/shop/address/useShopAddresses";
import { useAuth } from "../../context/AuthContext";
import { addressErrors, addressFields, BLANK_ADDRESS } from "../../lib/shopAddress";
import type { DeliveryAddress, SavedAddress } from "../../api/shop";

/** Delivery Addresses: where product parcels go. Wash bookings keep their own addresses. */
export default function ShopAddressesPage() {
  const { user } = useAuth();
  const book = useShopAddresses(user?.id);
  const [editing, setEditing] = useState<{ id: string | null } | null>(null);
  const [f, setF] = useState<DeliveryAddress>(BLANK_ADDRESS);
  const [isDefault, setDefault] = useState(false);
  const [tried, setTried] = useState(false);

  const open = (a: SavedAddress | null) => {
    setF(a ? addressFields(a) : { ...BLANK_ADDRESS, name: user?.full_name ?? "", phone: (user?.phone ?? "").replace(/\D/g, "").slice(-10) });
    setDefault(a?.is_default ?? false);
    setTried(false);
    setEditing({ id: a?.id ?? null });
  };
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    setTried(true);
    if (Object.keys(addressErrors(f)).length) return;
    book.save.mutate({ id: editing!.id, body: { ...addressFields(f), is_default: isDefault } }, { onSuccess: () => setEditing(null) });
  };

  return (
    <div className="mx-auto max-w-2xl space-y-5">
      <PageHeader back="/app/profile" title={editing ? (editing.id ? "Edit Address" : "New Address") : "Delivery Addresses"} />
      {editing ? (
        <form onSubmit={submit} noValidate className={`${card} p-5`}>
          <ShopAddressForm value={f} onChange={setF} showErrors={tried} isDefault={isDefault} onDefaultChange={setDefault} />
          <div className="mt-6 flex gap-3">
            <button type="submit" disabled={book.save.isPending} className={btn("primary", "md", "flex-1")}>{book.save.isPending ? "Saving" : "Save Address"}</button>
            <button type="button" onClick={() => setEditing(null)} className="h-11 rounded-xl border border-[#D5DDEA] px-5 text-sm font-semibold text-[#0E1A33] hover:bg-gray-50">Cancel</button>
          </div>
        </form>
      ) : book.loading ? <Spinner /> : book.error ? <ErrorState message="Couldn't load your addresses." onRetry={() => void book.retry()} /> : (
        <>
          <p className="text-sm text-[#5F6878]">Used for product orders only. Your wash booking addresses are separate.</p>
          {book.list.map((a) => <ShopAddressCard key={a.id} a={a} onEdit={() => open(a)} onDelete={() => void book.remove(a)} onMakeDefault={() => book.makeDefault.mutate(a.id)} />)}
          {!book.list.length && <p className="rounded-2xl border border-dashed border-[#CFDCF0] bg-[#F7FAFF] px-6 py-8 text-center text-sm text-[#5F6878]">No delivery address saved yet.</p>}
          <button type="button" onClick={() => open(null)} className={btn("primary", "md", "w-full")}><Plus className="mr-1.5 h-4 w-4" />Add New Address</button>
        </>
      )}
    </div>
  );
}
