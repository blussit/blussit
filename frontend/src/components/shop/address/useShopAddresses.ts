import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useConfirm } from "../../../context/ConfirmContext";
import { useToast } from "../../../context/ToastContext";
import { getErrorMessage } from "../../../lib/api-client";
import { shopApi, type DeliveryAddress, type SavedAddress } from "../../../api/shop";

/** The customer's saved delivery addresses and the things that can be done to them. */
export function useShopAddresses(userId: string | undefined) {
  const client = useQueryClient();
  const toast = useToast();
  const confirm = useConfirm();
  const key = ["shop-addresses", userId ?? ""];
  const query = useQuery({ queryKey: key, queryFn: shopApi.addresses, enabled: !!userId });
  const refresh = () => client.invalidateQueries({ queryKey: key });
  const failed = (title: string) => (e: unknown) => toast.push({ tone: "error", title, message: getErrorMessage(e) });

  const save = useMutation({
    mutationFn: ({ id, body }: { id: string | null; body: DeliveryAddress & { is_default: boolean } }) => (id ? shopApi.updateAddress(id, body) : shopApi.addAddress(body)),
    onSuccess: refresh,
    onError: failed("Couldn't save the address"),
  });
  const makeDefault = useMutation({ mutationFn: shopApi.defaultAddress, onSuccess: refresh, onError: failed("Couldn't change the default") });
  const del = useMutation({ mutationFn: shopApi.deleteAddress, onSuccess: refresh, onError: failed("Couldn't delete the address") });
  const remove = async (a: SavedAddress) => {
    if (await confirm({ title: "Delete this address?", message: `${a.name}, ${a.line1}, ${a.city} ${a.pincode}. Past orders are not changed.`, confirmLabel: "Delete" })) del.mutate(a.id);
  };

  return { list: query.data ?? [], loading: !!userId && query.isLoading, fetched: query.isFetched, error: query.isError, retry: query.refetch, save, makeDefault, remove };
}
