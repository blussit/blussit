import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CreditCard, HandCoins } from "lucide-react";
import type { TicketPayState } from "../../api/payment";
import { getErrorMessage } from "../../lib/api-client";
import { Button, Modal } from "../ui";

/**
 * Shown when the online payment of a just-made booking did not go through (the window was closed, the bank said no).
 * Exactly two ways forward, so nobody is left at a dead end: try the payment again, or pay on delivery — which
 * turns the held booking into a normal cash booking, confirmed on the spot. Pay On Delivery is left out when the
 * server says this booking can't be paid in cash (a prepaid offer, a plan's paid extras, an item that needs online).
 *
 * Used by every place that holds a booking for payment: the booking flow (a confirmation ticket — no login needed) and
 * the booking page (the signed-in customer). Each hands over how to read the booking's state and how to switch it to cash.
 */
export interface PayChoiceApi {
  /** Stable id for caching the state (the ticket, or the booking id). */
  key: string;
  state: () => Promise<TicketPayState>;
  switchToCash: () => Promise<unknown>;
}

export function PayOrCashDialog({
  api,
  reason,
  info,
  slotLabel,
  onRetry,
  onCashDone,
  onAlreadySettled,
  onClose,
}: {
  api: PayChoiceApi;
  /** The bank's / checkout's reason, when there is one. */
  reason?: string | null;
  /** The payment is being confirmed (or parked for review): no choices, just the message. */
  info?: string | null;
  /** "29 Dec 2026 · 4:00 PM – 6:00 PM" */
  slotLabel?: string;
  onRetry: () => void;
  onCashDone: () => void;
  /** The booking is no longer waiting for payment (paid through the WhatsApp link meanwhile). */
  onAlreadySettled: () => void;
  /** Left without choosing — the booking stays held; the confirmation page carries the pay link. */
  onClose: () => void;
}) {
  const [cashing, setCashing] = useState(false);
  const [error, setError] = useState("");
  const { data: state } = useQuery({
    queryKey: ["pay-choice-state", api.key],
    queryFn: () => api.state(),
    refetchOnWindowFocus: false,
    retry: 1,
  });

  useEffect(() => {
    if (state && !state.awaiting_payment) onAlreadySettled();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state?.awaiting_payment]);

  const minutesLeft = state?.hold_until ? Math.max(0, Math.ceil((new Date(state.hold_until).getTime() - new Date(state.now).getTime()) / 60000)) : null;
  const cashRefusal = state?.cash_refusal ?? null;

  const payOnDelivery = async () => {
    if (cashing) return;
    setCashing(true);
    setError("");
    try {
      await api.switchToCash();
      onCashDone();
    } catch (err) {
      setError(getErrorMessage(err));
      setCashing(false);
    }
  };

  return (
    <Modal open onClose={onClose} title={info ? "Confirming Your Payment" : "Payment Not Completed"} maxWidth="max-w-sm" layer="z-[60]">
      {info ? (
        <div className="space-y-4">
          <p className="text-sm text-[var(--color-text-secondary)]">{info}</p>
          <Button className="w-full" onClick={onClose}>
            Continue
          </Button>
        </div>
      ) : (
        <div className="space-y-4">
          <div className="space-y-1">
            <p className="text-sm text-[var(--color-text-primary)]">{reason || "The payment window was closed before paying."}</p>
            {minutesLeft !== null && minutesLeft > 0 ? (
              <p className="text-xs text-[var(--color-text-secondary)]">
                Your slot is held for {minutesLeft} more {minutesLeft === 1 ? "minute" : "minutes"}
                {slotLabel ? ` · ${slotLabel}` : ""}.
              </p>
            ) : slotLabel ? (
              <p className="text-xs text-[var(--color-text-secondary)]">{slotLabel}</p>
            ) : null}
          </div>
          {error && (
            <p role="alert" className="text-sm text-[var(--color-error)]">
              {error}
            </p>
          )}
          <div className="space-y-2">
            <Button className="w-full" onClick={onRetry} disabled={cashing}>
              <CreditCard className="h-4 w-4" /> Try Again
            </Button>
            {!cashRefusal && (
              <Button variant="outline" className="w-full" onClick={payOnDelivery} isLoading={cashing}>
                <HandCoins className="h-4 w-4" /> Pay On Delivery
              </Button>
            )}
          </div>
          {cashRefusal && <p className="text-xs text-[var(--color-text-secondary)]">{cashRefusal}</p>}
        </div>
      )}
    </Modal>
  );
}
