import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { featuresApi } from "../../../api/features";
import { SwitchTrack } from "../../ui/Switch";
import { useAuth } from "../../../context/AuthContext";
import { useToast } from "../../../context/ToastContext";
import { useConfirm } from "../../../context/ConfirmContext";
import { getErrorMessage } from "../../../lib/api-client";
import { cn } from "../../../lib/cn";

/**
 * The shop's Live switch, at the top of every Shop admin page. Offline = customers see Coming Soon while
 * the admin keeps editing and testing everything; Live = open to everyone. Only the admin flips it.
 */
export function ShopLiveBar() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const toast = useToast();
  const confirm = useConfirm();
  const { data } = useQuery({ queryKey: ["features"], queryFn: featuresApi.get, staleTime: 60_000 });
  const live = data?.shop_live === true;
  const toggle = useMutation({
    mutationFn: (next: boolean) => featuresApi.setShopLive(next),
    onSuccess: (res) => {
      queryClient.setQueryData(["features"], (old: unknown) => ({ ...(old as object), shop_live: res.data.shop_live }));
      toast.push({ tone: "success", title: res.data.shop_live ? "Shop Is Live" : "Shop Is Offline", message: res.message });
    },
    onError: (err) => toast.push({ tone: "error", title: "That didn't work", message: getErrorMessage(err) }),
  });
  const flip = async () => {
    const next = !live;
    const ok = await confirm({
      title: next ? "Put The Shop Live?" : "Take The Shop Offline?",
      message: next
        ? "Customers will see your products and can order right away."
        : "Customers will see Coming Soon. Orders already placed are not affected, and you can still see and edit everything.",
      confirmLabel: next ? "Yes, Go Live" : "Yes, Go Offline",
      tone: next ? "default" : "danger",
    });
    if (ok) toggle.mutate(next);
  };
  if (!data) return null;
  const isAdmin = user?.role === "admin";
  return (
    <div className={cn("mb-4 flex items-center justify-between gap-3 rounded-xl border px-4 py-3", live ? "border-[#BBF7D0] bg-[#F0FDF4]" : "border-[#FDE68A] bg-[#FFFBEB]")}>
      <div className="min-w-0">
        <p className="text-sm font-bold text-[var(--color-text-primary)]">{live ? "Shop Is Live" : "Shop Is Offline"}</p>
        <p className="text-[13px] text-[var(--color-text-secondary)]">{live ? "Customers can see and order everything." : "Only Admins Can See It"}</p>
      </div>
      {isAdmin && (
        <button type="button" role="switch" aria-checked={live} aria-label="Shop live" disabled={toggle.isPending} onClick={() => void flip()} className="shrink-0 disabled:opacity-60">
          <SwitchTrack checked={live} />
        </button>
      )}
    </div>
  );
}
