import { useState } from "react";
import { Button, Input, Modal } from "../../ui";
import { getErrorMessage } from "../../../lib/api-client";
import type { Shipment } from "../../../api/shop";
import type { ShipmentInput } from "../../../api/shopAdmin";

export const COURIERS = ["Delhivery", "India Post", "Blue Dart", "DTDC", "Own Delivery"];

export interface ShipmentValues extends ShipmentInput {
  note: string;
}

/**
 * Courier details for an order. Every field is optional on purpose: a hand delivery inside Indore has no tracking number.
 * "ship" asks for them while marking an order Shipped; "edit" changes them afterwards.
 */
export function ShipmentDialog({ mode, initial, initialNote = "", onSubmit, onClose }: { mode: "ship" | "edit"; initial?: Shipment | null; initialNote?: string; onSubmit: (v: ShipmentValues) => Promise<unknown>; onClose: () => void }) {
  const [courier, setCourier] = useState(initial?.courier ?? "");
  const [trackingNo, setTrackingNo] = useState(initial?.tracking_no ?? "");
  const [trackingUrl, setTrackingUrl] = useState(initial?.tracking_url ?? "");
  const [expected, setExpected] = useState(initial?.expected_delivery ?? "");
  const [note, setNote] = useState(initialNote);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const urlBad = trackingUrl.trim() !== "" && !/^https?:\/\/\S+$/.test(trackingUrl.trim());

  const submit = async () => {
    setBusy(true);
    setErr("");
    try {
      await onSubmit({ courier: courier.trim(), tracking_no: trackingNo.trim(), tracking_url: trackingUrl.trim(), expected_delivery: expected || null, note: note.trim() });
    } catch (e) {
      setErr(getErrorMessage(e));
      setBusy(false);
    }
  };

  return (
    <Modal open onClose={onClose} title={mode === "ship" ? "Mark Shipped" : "Edit Delivery Details"} maxWidth="max-w-md">
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (!urlBad) void submit(); }}>
        <p className="text-sm text-[var(--color-text-secondary)]">{mode === "ship" ? "Tell the customer who is bringing the parcel. All of this is optional." : "The customer sees these details on their order."}</p>
        <div>
          <Input label="Courier" list="ship-couriers" value={courier} onChange={(e) => setCourier(e.target.value)} maxLength={60} placeholder="Delhivery" autoComplete="off" />
          <datalist id="ship-couriers">{COURIERS.map((c) => <option key={c} value={c} />)}</datalist>
        </div>
        <Input label="Tracking Number (Optional)" value={trackingNo} onChange={(e) => setTrackingNo(e.target.value)} maxLength={60} autoComplete="off" />
        <Input label="Tracking Link (Optional)" value={trackingUrl} onChange={(e) => setTrackingUrl(e.target.value)} maxLength={300} placeholder="https://" inputMode="url" hint="Delhivery links are made automatically from the number." error={urlBad ? "The link must start with https://" : undefined} />
        <Input label="Expected Delivery (Optional)" type="date" value={expected} onChange={(e) => setExpected(e.target.value)} />
        {mode === "ship" && <Input label="Note (Only You See This)" value={note} onChange={(e) => setNote(e.target.value)} maxLength={300} />}
        {err && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
        <div className="flex justify-end gap-2 pt-1">
          <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
          <Button type="submit" isLoading={busy} disabled={urlBad}>{mode === "ship" ? "Mark Shipped" : "Save Details"}</Button>
        </div>
      </form>
    </Modal>
  );
}
