import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, MessageCircle, PenLine, Phone } from "lucide-react";
import { btn, card } from "../../customer/ui";
import { BUSINESS } from "../../../seo/content";
import { getErrorMessage } from "../../../lib/api-client";
import { whenIst } from "../../../lib/shopOrder";
import { shopApi, type CustomerOrder, type HelpTopic } from "../../../api/shop";

const WA = import.meta.env.VITE_WHATSAPP_NUMBER || "918962288774";
const TOPICS: { id: HelpTopic; label: string }[] = [
  { id: "where_is_my_order", label: "Where Is My Order" },
  { id: "damaged_or_wrong", label: "Damaged Or Wrong Item" },
  { id: "return_or_replace", label: "Return Or Replace" },
  { id: "payment_or_refund", label: "Payment Or Refund" },
  { id: "other", label: "Something Else" },
];

/** Talk to the team about this order: WhatsApp and phone for a quick answer, or a written request that gets a reply right here. */
export function OrderHelp({ o }: { o: CustomerOrder }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [topic, setTopic] = useState<HelpTopic>(o.status === "shipped" ? "where_is_my_order" : "other");
  const [message, setMessage] = useState("");
  const [err, setErr] = useState("");
  const send = useMutation({
    mutationFn: () => shopApi.askForHelp(o.id, { topic, message: message.trim() }),
    onSuccess: (order) => { qc.setQueryData(["shop-my-order", o.id], order); setMessage(""); setOpen(false); setErr(""); },
    onError: (e) => setErr(getErrorMessage(e)),
  });
  const wa = `https://wa.me/${WA}?text=${encodeURIComponent(`Hi Blussit, I need help with my order ${o.order_no} (${o.status_label}).`)}`;
  const canWrite = o.status !== "pending_payment";
  const valid = message.trim().length >= 5;
  return (
    <section className={`${card} p-5`} aria-labelledby="order-help-h">
      <h2 id="order-help-h" className="font-display text-[17px] font-bold text-[#0E1A33]">Need Help With This Order?</h2>
      <p className="mt-0.5 text-sm text-[#5F6878]">Our team replies on WhatsApp and here. Quote {o.order_no}.</p>
      <div className="mt-4 grid gap-2.5 sm:grid-cols-3">
        <a href={wa} target="_blank" rel="noopener noreferrer" className={btn("soft", "md", "w-full")}><MessageCircle className="h-4 w-4" />WhatsApp Us</a>
        <a href={BUSINESS.phoneHref} className={btn("outline", "md", "w-full")}><Phone className="h-4 w-4" />Call Us</a>
        {canWrite && <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open} className={btn("outline", "md", "w-full")}><PenLine className="h-4 w-4" />Write To Us</button>}
      </div>

      {open && (
        <form onSubmit={(e) => { e.preventDefault(); setErr(""); if (valid) send.mutate(); }} className="mt-4 space-y-3 rounded-xl bg-[#F7FAFF] p-4">
          <fieldset>
            <legend className="text-sm font-semibold text-[#0E1A33]">What Is It About?</legend>
            <div className="mt-2 flex flex-wrap gap-2">
              {TOPICS.map((t) => (
                <label key={t.id} className={`cursor-pointer rounded-full border px-3.5 py-2 text-[13px] font-semibold transition-colors has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-[#0A66F0] ${topic === t.id ? "border-[#0A66F0] bg-[#E8F0FE] text-[#0A66F0]" : "border-[#D5DDEA] bg-white text-[#0E1A33] hover:bg-gray-50"}`}>
                  <input type="radio" name="help-topic" value={t.id} checked={topic === t.id} onChange={() => setTopic(t.id)} className="sr-only" />{t.label}
                </label>
              ))}
            </div>
          </fieldset>
          <div>
            <label htmlFor="help-msg" className="text-sm font-semibold text-[#0E1A33]">Your Message</label>
            <textarea id="help-msg" value={message} onChange={(e) => setMessage(e.target.value)} rows={3} maxLength={600} placeholder="Tell us what happened" className="mt-1.5 w-full rounded-xl border border-[#D5DDEA] bg-white px-3 py-2.5 text-sm outline-none focus:border-[#0A66F0]" />
            <p className="mt-1 text-right text-xs text-[#8A94A6]">{message.length}/600</p>
          </div>
          {err && <p className="text-sm text-[#B42318]" role="alert">{err}</p>}
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setOpen(false)} className={btn("ghost", "md")}>Cancel</button>
            <button type="submit" disabled={!valid || send.isPending} className={btn("primary", "md")}>{send.isPending ? "Sending" : "Send To Our Team"}</button>
          </div>
        </form>
      )}

      {o.help.length > 0 && (
        <ul className="mt-5 space-y-3" aria-label="Your requests">
          {[...o.help].reverse().map((h) => (
            <li key={h.id} className="rounded-xl border border-[#E4E9F1] p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-[13.5px] font-semibold text-[#0E1A33]">{h.topic_label}</p>
                <span className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold ${h.status === "resolved" ? "bg-green-50 text-green-700" : "bg-amber-50 text-amber-700"}`}>{h.status === "resolved" && <CheckCircle2 className="h-3.5 w-3.5" />}{h.status === "resolved" ? "Resolved" : "We're On It"}</span>
              </div>
              <p className="mt-1 text-sm text-[#3A4456]">{h.message}</p>
              <p className="mt-0.5 text-xs text-[#8A94A6]">{whenIst(h.at)}</p>
              {h.reply && (
                <div className="mt-3 rounded-lg bg-[#EEF3FA] px-3 py-2.5 text-sm text-[#0E1A33]">
                  <p className="text-xs font-semibold text-[#0A66F0]">Blussit Team{h.replied_at ? ` · ${whenIst(h.replied_at)}` : ""}</p>
                  <p className="mt-0.5">{h.reply}</p>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
