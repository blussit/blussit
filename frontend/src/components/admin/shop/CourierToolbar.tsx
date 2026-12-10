import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw, Truck } from "lucide-react";
import { Button, Input, Modal } from "../../ui";
import { useToast } from "../../../context/ToastContext";
import { getErrorMessage } from "../../../lib/api-client";
import { shopAdminApi } from "../../../api/shopAdmin";

const todayIst = () => new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });

function PickupDialog({ waiting, location, onClose }: { waiting: number; location: string; onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [day, setDay] = useState(todayIst);
  const [time, setTime] = useState("16:00");
  const [count, setCount] = useState(String(waiting || 1));
  const [err, setErr] = useState("");
  const send = useMutation({
    mutationFn: () => shopAdminApi.courierPickup({ pickup_date: day, pickup_time: time, package_count: Number(count) }),
    onSuccess: () => { toast.push({ tone: "success", title: "Pickup Requested" }); void qc.invalidateQueries({ queryKey: ["shop-courier"] }); onClose(); },
    onError: (e) => setErr(getErrorMessage(e)),
  });
  return (
    <Modal open onClose={onClose} title="Request A Pickup" maxWidth="max-w-md">
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); send.mutate(); }}>
        <p className="text-sm text-[var(--color-text-secondary)]">Delhivery sends someone to {location}. Pack and label the parcels first.</p>
        <div className="grid grid-cols-2 gap-3">
          <Input label="Date" type="date" min={todayIst()} value={day} onChange={(e) => setDay(e.target.value)} />
          <Input label="Time" type="time" value={time} onChange={(e) => setTime(e.target.value)} />
        </div>
        <Input label="Number Of Parcels" type="number" min={1} value={count} onChange={(e) => setCount(e.target.value)} />
        {err && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
        <div className="flex justify-end"><Button type="submit" isLoading={send.isPending} disabled={!day || !time || !(Number(count) >= 1)}>Request Pickup</Button></div>
      </form>
    </Modal>
  );
}

/** Orders page actions for the courier: refresh every parcel and call the pickup. Hidden until Delhivery is set up. */
export function CourierToolbar() {
  const toast = useToast();
  const qc = useQueryClient();
  const [pickup, setPickup] = useState(false);
  const { data } = useQuery({ queryKey: ["shop-courier"], queryFn: shopAdminApi.courier, refetchInterval: 60_000 });
  const refresh = useMutation({
    mutationFn: shopAdminApi.courierRefreshAll,
    onSuccess: (r) => { toast.push({ tone: "success", title: r.checked ? `Checked ${r.checked}, ${r.changed} Changed` : "No Parcels On The Way" }); void qc.invalidateQueries({ queryKey: ["shop-orders"] }); void qc.invalidateQueries({ queryKey: ["shop-courier"] }); },
    onError: (e) => toast.push({ tone: "error", title: "Delhivery", message: getErrorMessage(e) }),
  });
  if (!data?.connected || !data.pickup_location_name) return null;
  const last = data.last_pickup;
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-xl border border-[#E4E9F1] bg-white p-3">
      <div className="min-w-0 flex-1 text-sm">
        <p className="font-semibold">{data.awaiting_pickup} {data.awaiting_pickup === 1 ? "parcel" : "parcels"} waiting for pickup</p>
        <p className="text-xs text-[var(--color-text-secondary)]">{last ? `Last pickup asked for ${last.date} at ${last.time} (${last.count}). ` : ""}Booking new orders {data.auto_book ? "automatically" : "by hand"}.</p>
      </div>
      <Button size="sm" variant="outline" isLoading={refresh.isPending} onClick={() => refresh.mutate()}><RefreshCw className="mr-1.5 h-3.5 w-3.5" />Refresh Courier Status</Button>
      <Button size="sm" onClick={() => setPickup(true)}><Truck className="mr-1.5 h-3.5 w-3.5" />Request Pickup</Button>
      {pickup && <PickupDialog waiting={data.awaiting_pickup} location={data.pickup_location_name} onClose={() => setPickup(false)} />}
    </div>
  );
}
