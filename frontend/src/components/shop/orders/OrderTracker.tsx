import { Check, Copy, ExternalLink, Package, RotateCcw, Truck, X, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { btn } from "../../customer/ui";
import { dayIst, whenIst } from "../../../lib/shopOrder";
import type { CustomerOrder } from "../../../api/shop";

interface Step { key: string; label: string; icon: LucideIcon; at?: string; state: "done" | "current" | "todo" | "bad" }

const FLOW: { key: string; label: string; icon: LucideIcon }[] = [
  { key: "confirmed", label: "Order Confirmed", icon: Check },
  { key: "packed", label: "Packed", icon: Package },
  { key: "shipped", label: "Shipped", icon: Truck },
  { key: "delivered", label: "Delivered", icon: Check },
];

function stepsFor(o: CustomerOrder): Step[] {
  const at = (s: string) => [...o.timeline].reverse().find((t) => t.status === s)?.at;
  if (o.status === "pending_payment") return [{ key: "pay", label: "Waiting For Payment", icon: Check, state: "current", at: at("pending_payment") }, ...FLOW.map((f) => ({ ...f, state: "todo" as const }))];
  const rank = FLOW.findIndex((f) => f.key === o.status);
  if (o.status === "cancelled" || o.status === "returned") {
    const reached = FLOW.filter((f) => at(f.key)).map((f) => ({ ...f, state: "done" as const, at: at(f.key) }));
    const end: Step = o.status === "cancelled" ? { key: "cancelled", label: "Cancelled", icon: X, state: "bad", at: at("cancelled") } : { key: "returned", label: "Returned", icon: RotateCcw, state: "bad", at: at("returned") };
    return [...reached, end];
  }
  return FLOW.map((f, i) => ({ ...f, at: at(f.key), state: i < rank || o.status === "delivered" ? "done" : i === rank ? "current" : "todo" }));
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState(false);
  return (
    <button type="button" aria-label={label} onClick={() => { void navigator.clipboard?.writeText(text).then(() => { setDone(true); window.setTimeout(() => setDone(false), 1800); }); }} className="inline-flex h-8 items-center gap-1 rounded-lg px-2 text-[12.5px] font-semibold text-[#0A66F0] hover:bg-[#E8F0FE]">
      {done ? <><Check className="h-3.5 w-3.5" />Copied</> : <><Copy className="h-3.5 w-3.5" />Copy</>}
    </button>
  );
}

/** The parcel's courier, number and expected date, with a button to the courier's tracking page. */
export function ShipmentCard({ o }: { o: CustomerOrder }) {
  const s = o.shipment;
  if (!s) return null;
  const own = !s.courier && !s.tracking_no;
  return (
    <div className="rounded-xl border border-[#E4E9F1] bg-[#F7FAFF] p-3.5 text-sm">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5">
        <p><span className="text-[#5F6878]">Delivered By </span><b className="text-[#0F1A3A]">{own ? "Blussit Team" : s.courier || "Courier"}</b></p>
        {s.expected_delivery && o.status !== "delivered" && <p><span className="text-[#5F6878]">Expected </span><b className="text-[#0F1A3A]">{dayIst(s.expected_delivery)}</b></p>}
      </div>
      {s.tracking_no && (
        <p className="mt-1.5 flex flex-wrap items-center gap-x-2"><span className="text-[#5F6878]">Tracking Number</span><b className="font-mono text-[13.5px] tracking-wide text-[#0F1A3A]">{s.tracking_no}</b><CopyButton text={s.tracking_no} label="Copy tracking number" /></p>
      )}
      {s.tracking_url && o.status !== "delivered" && (
        <a href={s.tracking_url} target="_blank" rel="noopener noreferrer" className={btn("primary", "md", "mt-3")}><ExternalLink className="h-4 w-4" />Track Parcel</a>
      )}
    </div>
  );
}

/** Vertical order timeline: what has happened (with the time), what is happening now, what is next. */
export function OrderTracker({ o }: { o: CustomerOrder }) {
  const steps = stepsFor(o);
  return (
    <ol aria-label="Order progress">
      {steps.map((s, i) => {
        const last = i === steps.length - 1;
        const tone = s.state === "done" ? "bg-[#16A34A] text-white" : s.state === "current" ? "border-2 border-[#0A66F0] bg-white text-[#0A66F0]" : s.state === "bad" ? "bg-[#C62828] text-white" : "border border-[#D5DDEA] bg-white text-[#B7C0CF]";
        const Icon = s.icon;
        return (
          <li key={s.key} className="relative flex gap-3.5 pb-6 last:pb-0" aria-current={s.state === "current" ? "step" : undefined}>
            {!last && <span className="absolute left-[17px] top-9 h-[calc(100%-2.25rem)] w-0.5 rounded-full" style={{ backgroundColor: s.state === "done" ? "#16A34A" : "#E4E9F1" }} aria-hidden="true" />}
            <span className={`relative z-10 flex h-9 w-9 shrink-0 items-center justify-center rounded-full ${tone}`}><Icon className="h-[18px] w-[18px]" strokeWidth={2.4} aria-hidden="true" /></span>
            <div className="min-w-0 flex-1 pt-1">
              <p className={`text-[15px] font-semibold leading-tight ${s.state === "todo" ? "text-[#8A94A6]" : "text-[#0F1A3A]"}`}>{s.label}</p>
              <p className="mt-0.5 text-[13px] text-[#5F6878]">{s.at ? whenIst(s.at) : s.state === "current" ? "In progress" : "Not yet"}</p>
              {s.key === "shipped" && s.state !== "todo" && <div className="mt-2.5"><ShipmentCard o={o} /></div>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
