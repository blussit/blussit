import { streetLine } from "../../../lib/shopAddress";
import type { ShopOrder } from "../../../api/shopAdmin";

const esc = (v: unknown) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c] as string);
const INR = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

/** A printable packing slip (no prices on the item list the courier sees, only what to put in the box and where it goes). Opens the print dialog. */
export function printPackingSlip(o: ShopOrder): boolean {
  const w = window.open("", "_blank", "width=820,height=900");
  if (!w) return false;
  const a = o.address;
  const rows = o.items.map((i, n) => `<tr><td>${n + 1}</td><td>${esc(i.name)}${i.size_label ? ` <small>${esc(i.size_label)}</small>` : ""}${i.kind === "combo" ? " <small>(Combo)</small>" : ""}</td><td class="r">${i.qty}</td></tr>`).join("");
  const cod = o.payment.method === "cod" && o.payment.status !== "cod_collected";
  const notes = (o.admin_notes ?? []).map((n) => `<li>${esc(n.text)}</li>`).join("");
  w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>Packing Slip ${esc(o.order_no)}</title>
<style>body{font:14px/1.45 system-ui,Arial,sans-serif;color:#0e1a33;margin:28px}h1{font-size:22px;margin:0 0 2px}small{color:#5f6878}table{width:100%;border-collapse:collapse;margin:14px 0}th,td{text-align:left;padding:7px 6px;border-bottom:1px solid #d9dee8}.r{text-align:right}.box{border:2px solid #0e1a33;border-radius:8px;padding:12px 14px;margin:14px 0}.cod{font-size:18px;font-weight:700}@media print{button{display:none}}</style></head><body>
<h1>Packing Slip</h1><p><b>${esc(o.order_no)}</b> · ${esc(new Date(o.created_at).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }))}</p>
<div class="box"><b>Ship To</b><br>${esc(a.name)} · ${esc([a.phone, a.alt_phone].filter(Boolean).join(", "))}<br>${esc(streetLine(a))}<br>${esc(a.city)}, ${esc(a.state)} ${esc(a.pincode)}</div>
${cod ? `<div class="box cod">Collect Cash On Delivery: ${INR(o.total)}</div>` : ""}
<table><thead><tr><th>#</th><th>Item</th><th class="r">Qty</th></tr></thead><tbody>${rows}</tbody></table>
${notes ? `<p><b>Notes</b></p><ul>${notes}</ul>` : ""}
<p><small>Thank you for shopping with Blussit.</small></p>
<button onclick="window.print()">Print</button>
<script>window.onload=function(){setTimeout(function(){window.print()},250)}</script></body></html>`);
  w.document.close();
  return true;
}
