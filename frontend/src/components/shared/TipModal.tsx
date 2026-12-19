import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { HandCoins } from "lucide-react";
import { staffBookingApi, TIP_METHOD_LABELS, type TipMethod } from "../../api/staffBookings";
import { getErrorMessage } from "../../lib/api-client";
import { refreshBookings } from "../../lib/bookingActions";
import { useToast } from "../../context/ToastContext";
import { Button, Input, Modal } from "../ui";
import { Switch } from "../ui/Switch";
import type { Booking } from "../../types";

/** Cash / Online pair for a tip — the tip's own method (MONEY-2),
 *  independent of how the job was paid. 44px taps. */
export function TipMethodToggle({ value, onChange, className = "" }: { value: TipMethod; onChange: (m: TipMethod) => void; className?: string }) {
  return (
    <div className={`grid grid-cols-2 gap-2 ${className}`} role="radiogroup" aria-label="How Was The Tip Given?">
      {(["cash", "online"] as const).map((m) => (
        <button
          key={m}
          type="button"
          role="radio"
          aria-checked={value === m}
          onClick={() => onChange(m)}
          className={`min-h-11 rounded-xl border px-3 text-sm font-medium transition-colors ${
            value === m ? "border-black bg-[var(--color-primary-light)] text-black" : "border-gray-200 text-gray-600 hover:border-gray-400"
          }`}
        >
          {TIP_METHOD_LABELS[m]}
        </button>
      ))}
    </div>
  );
}

/**
 * Manager/admin: add or change the tip a customer gave on a finished job
 * (a manager's own or a captain's). One tip per visit, in whole rupees, added to the job's total and
 * revenue; 0 removes it. The tip carries its own method (cash / online).
 * When the job has a captain, the tip can be shared with him — none, the
 * whole tip or an amount — chosen right here, when the tip is added.
 */
export function TipModal({
  booking,
  currentTip,
  currentMethod,
  currentShare = 0,
  onClose,
}: {
  booking: Booking | null;
  currentTip: number;
  /** The saved tip's method (a tip without one is cash). */
  currentMethod?: TipMethod | null;
  /** Rupees of the saved tip that already go to the captain. */
  currentShare?: number;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const { push: pushToast } = useToast();
  const [amount, setAmount] = useState("");
  const [method, setMethod] = useState<TipMethod>("cash");
  const [error, setError] = useState("");
  const [share, setShare] = useState(false);
  const [shareAll, setShareAll] = useState(true);
  const [shareAmount, setShareAmount] = useState("");
  const savedMethod: TipMethod = currentMethod === "online" ? "online" : "cash";
  useEffect(() => {
    if (booking) {
      setAmount(currentTip > 0 ? String(currentTip) : "");
      setMethod(savedMethod);
      setShare(currentShare > 0);
      setShareAll(currentShare <= 0 || currentShare >= currentTip);
      setShareAmount(currentShare > 0 ? String(currentShare) : "");
      setError("");
    }
  }, [booking, currentTip, savedMethod, currentShare]);

  // The captain this tip could go to: the one who washed it (or, on a job the
  // manager did, the captain whose commission was logged). Not a manager's own job.
  const captainId = !booking || booking.self_assigned ? null : booking.completed_by_role === "manager" ? booking.commission_captain_id || null : booking.captain_id || null;
  const tip = Math.round(Number(amount) || 0);
  const wanted = share && captainId && tip > 0 ? (shareAll ? tip : Math.round(Number(shareAmount) || 0)) : 0;
  const shareProblem = share && captainId && tip > 0 && !shareAll ? (wanted <= 0 ? "Enter The Captain's Amount." : wanted > tip ? "The Captain's Share Can't Be More Than The Tip." : "") : "";
  const save = useMutation({
    mutationFn: () => staffBookingApi.setTip(booking!.id, tip, method, captainId ? wanted : undefined),
    onSuccess: () => {
      void refreshBookings(queryClient);
      pushToast({
        tone: "success",
        title: tip > 0 ? `Tip Of ₹${tip} Saved (${TIP_METHOD_LABELS[method]})${wanted > 0 ? ` · ₹${wanted} To The Captain` : ""}` : "Tip Removed",
      });
      onClose();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  const unchanged = tip === currentTip && (tip === 0 || method === savedMethod) && (!captainId || wanted === Math.round(currentShare));
  return (
    <Modal open={!!booking} onClose={onClose} title={currentTip > 0 ? "Edit Tip" : "Add Tip"} maxWidth="max-w-sm">
      {booking && (
        <div className="space-y-4">
          <p className="text-sm text-[var(--color-text-secondary)]">
            The tip the customer gave for <span className="font-mono-num font-semibold text-[#0E1A33]">{booking.booking_number}</span>
            {booking.booking_group_id ? " (the whole visit)" : ""}. It&apos;s added to the job&apos;s total and your revenue.
          </p>
          <Input
            label="Tip Amount (₹)"
            inputMode="numeric"
            autoFocus
            value={amount}
            onChange={(e) => setAmount(e.target.value.replace(/\D/g, "").slice(0, 6))}
            placeholder="0"
            hint={currentTip > 0 ? "Set 0 to remove the tip." : undefined}
          />
          {tip > 0 && (
            <div>
              <p className="mb-1.5 text-sm font-medium text-[#0E1A33]">Tip Given In</p>
              <TipMethodToggle value={method} onChange={setMethod} />
            </div>
          )}
          {tip > 0 && captainId && (
            <div className="space-y-2">
              <Switch checked={share} onChange={setShare} label="Share With Captain" />
              {share && (
                <>
                  <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="How Much To Share">
                    {([[true, "Whole Tip"], [false, "Amount"]] as const).map(([whole, label]) => (
                      <button
                        key={label}
                        type="button"
                        role="radio"
                        aria-checked={shareAll === whole}
                        onClick={() => setShareAll(whole)}
                        className={`min-h-11 rounded-xl border px-3 text-sm font-medium transition-colors ${
                          shareAll === whole ? "border-black bg-[var(--color-primary-light)] text-black" : "border-gray-200 text-gray-600 hover:border-gray-400"
                        }`}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                  {!shareAll && (
                    <Input
                      label="Captain's Share (₹)"
                      inputMode="numeric"
                      value={shareAmount}
                      onChange={(e) => setShareAmount(e.target.value.replace(/\D/g, "").slice(0, 6))}
                      placeholder="0"
                    />
                  )}
                  {!shareProblem && wanted > 0 && (
                    <p className="text-sm font-semibold text-[#0E1A33]">
                      Captain Gets ₹{wanted} · Blussit Keeps ₹{tip - wanted}
                    </p>
                  )}
                  {shareProblem && <p className="text-sm text-[var(--color-error)]">{shareProblem}</p>}
                </>
              )}
            </div>
          )}
          {error && <p className="text-sm text-[var(--color-error)]">{error}</p>}
          <div className="flex gap-2">
            <Button variant="outline" className="min-h-11 flex-1" onClick={onClose}>
              Back
            </Button>
            <Button className="min-h-11 flex-1" isLoading={save.isPending} disabled={unchanged || !!shareProblem} onClick={() => save.mutate()}>
              <HandCoins className="h-4 w-4" /> Save Tip
            </Button>
          </div>
        </div>
      )}
    </Modal>
  );
}
