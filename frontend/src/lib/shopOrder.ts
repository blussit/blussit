import type { CustomerOrder } from "../api/shop";

export const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;
const IST = "Asia/Kolkata";
/** A time with no zone suffix is UTC (that is how the server stores it); without this a browser would read it as local time. */
const parse = (iso: string) => new Date(/T\d{2}:\d{2}.*(Z|[+-]\d{2}:?\d{2})$/.test(iso) || iso.length === 10 ? iso : `${iso}Z`);

/** "10 Dec, 9:20 AM" in Indian time, 12-hour clock. */
export const whenIst = (iso: string) => parse(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", hour12: true, timeZone: IST }).replace(/\b(am|pm)\b/, (m) => m.toUpperCase());
/** "Sat, 20 Dec" for a date-only value (expected delivery) or a timestamp. */
export const dayIst = (iso: string) => (iso.length === 10 ? new Date(`${iso}T12:00:00+05:30`) : parse(iso)).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", timeZone: IST });

/** The delivery promise shown at checkout: 4 to 5 days from today, as dates ("18 - 19 Dec"). The order page shows the courier's own date once it is booked. */
export const DELIVERY_DAYS = [4, 5] as const;
export const deliveryWindow = (now = Date.now()) => {
  const [from, to] = DELIVERY_DAYS.map((d) => new Date(now + d * 86_400_000).toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: IST }));
  const [fromDay, fromMonth] = from.split(" ");
  return fromMonth === to.split(" ")[1] ? `${fromDay} – ${to}` : `${from} – ${to}`;
};

export const PAYMENT_LABEL: Record<string, string> = { pending: "Waiting For Payment", paid: "Paid", cod_pending: "Pay When It Arrives", cod_collected: "Paid", refunded: "Refunded" };

/** The plain-words headline and sentence at the top of an order. */
export function orderHeadline(o: CustomerOrder): { title: string; text: string } {
  const at = (s: string) => o.timeline.find((t) => t.status === s)?.at;
  switch (o.status) {
    case "pending_payment":
      return { title: "Confirming Your Payment", text: "This page updates by itself. If money was deducted, please don't pay again." };
    case "confirmed":
      return { title: "Order Confirmed", text: "We are getting it ready to pack." };
    case "packed":
      return { title: "Packed And Ready", text: "It goes out with the courier soon." };
    case "shipped":
      return { title: "On The Way", text: o.shipment?.expected_delivery ? `Expected by ${dayIst(o.shipment.expected_delivery)}.` : o.shipment?.courier ? `With ${o.shipment.courier}.` : "Our team is bringing it to you." };
    case "delivered":
      return { title: "Delivered", text: at("delivered") ? `Delivered on ${whenIst(at("delivered")!)}.` : "Your order has been delivered." };
    case "cancelled":
      return { title: "Order Cancelled", text: [o.cancel_reason && o.cancel_reason !== "Cancelled by customer" ? o.cancel_reason : "", o.payment.status === "refunded" ? "Your refund has been sent to your payment method." : o.payment.refund_status === "refund_due" ? "Your refund is being processed." : ""].filter(Boolean).join(" ") || "This order was cancelled." };
    case "returned":
      return { title: "Order Returned", text: o.payment.status === "refunded" ? "Your refund has been sent to your payment method." : o.payment.refund_status === "refund_due" ? "Your refund is being processed." : "We have received the return." };
    default:
      return { title: o.status_label, text: "" };
  }
}

/** Where the order is in plain words for a list row, for example "Arriving Sat, 20 Dec". */
export function orderGlance(o: CustomerOrder): string {
  if (o.status === "shipped") return o.shipment?.expected_delivery ? `Arriving ${dayIst(o.shipment.expected_delivery)}` : "On the way";
  if (o.status === "delivered") { const d = o.timeline.find((t) => t.status === "delivered")?.at; return d ? `Delivered ${dayIst(d)}` : "Delivered"; }
  if (o.status === "confirmed") return "We are preparing it";
  if (o.status === "packed") return "Packed, going out soon";
  if (o.status === "pending_payment") return "Waiting for payment";
  return "";
}
