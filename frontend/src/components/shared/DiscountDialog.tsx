import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { BadgePercent } from "lucide-react";
import { adjustmentApi, newIdempotencyKey, type DiscountResult, type StaffBooking } from "../../api/staffBookings";
import { getErrorCode, getErrorMessage } from "../../lib/api-client";
import { refreshBookings } from "../../lib/bookingActions";
import { useToast } from "../../context/ToastContext";
import { useConfirm } from "../../context/ConfirmContext";
import { Button, Input, Modal } from "../ui";

const rupees = (n: number) => `₹${(Number(n) || 0).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;

/**
 * Manager / admin: give, raise, lower or remove a discount on a booking that
 * already exists. A target amount (or a percent of the bill) with a short
 * reason; a live preview shows the booking's total and amount due before and
 * after, and any refund due (a discount never goes to the wallet) — then a
 * confirm shows the same numbers once more. Retrying is safe (one idempotency
 * key per dialog); a booking that changed meanwhile is refused with a clear line.
 */
export function DiscountDialog({
  cars,
  car,
  open,
  onClose,
}: {
  /** Every live car of the visit (one entry for a single booking). */
  cars: StaffBooking[];
  /** The car the drawer is on. */
  car: StaffBooking;
  open: boolean;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const { push: pushToast } = useToast();
  const confirm = useConfirm();
  const isVisit = cars.length > 1;
  const [scope, setScope] = useState<"booking" | "visit">("booking");
  const [mode, setMode] = useState<"amount" | "percent">("amount");
  const [value, setValue] = useState("");
  const [reason, setReason] = useState("");
  const [payback, setPayback] = useState<"auto" | "none">("auto");
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<DiscountResult | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const keyRef = useRef(newIdempotencyKey());

  const scoped = scope === "visit" ? cars : [car];
  const current = scoped.reduce((sum, c) => sum + (Number(c.manager_discount) || 0), 0);
  const total = scoped.reduce((sum, c) => sum + (Number(c.total_amount) || 0), 0);
  // The captain still holds cash he took for this booking: the extra can come off it instead of going to the wallet.
  const captainCash = (preview?.captain_cash_held ?? 0) > 0;

  useEffect(() => {
    if (!open) return;
    setScope(isVisit ? "visit" : "booking");
    setMode("amount");
    setValue("");
    setReason("");
    setPayback("auto");
    setError("");
    setPreview(null);
    keyRef.current = newIdempotencyKey();
  }, [open, car.id, isVisit]);
  // The box starts on what is given today.
  useEffect(() => {
    if (open) setValue(current > 0 ? String(current) : "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, scope]);

  const body = useMemo(() => {
    const n = Number(value);
    if (value.trim() === "" || !Number.isFinite(n) || n < 0) return null;
    if (mode === "amount" && !Number.isInteger(n)) return null;
    if (mode === "percent" && n > 100) return null;
    if (reason.trim().length < 5) return null;
    return { [mode === "amount" ? "amount" : "percent"]: n, reason: reason.trim(), scope: isVisit ? scope : "booking", payback, expected_version: car.version } as const;
  }, [value, mode, reason, scope, isVisit, car.version, payback]);

  // Live preview: the real transaction, aborted (dry_run).
  useEffect(() => {
    if (!open || !body) {
      setPreview(null);
      return;
    }
    let live = true;
    setPreviewing(true);
    const timer = window.setTimeout(() => {
      adjustmentApi
        .discount(car.id, { ...body, dry_run: true })
        .then((r) => live && (setPreview(r), setError("")))
        .catch((e) => live && (setPreview(null), setError(getErrorMessage(e))))
        .finally(() => live && setPreviewing(false));
    }, 450);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [open, body, car.id]);

  const save = useMutation({
    mutationFn: () => adjustmentApi.discount(car.id, { ...body!, idempotency_key: keyRef.current }),
    onSuccess: (r) => {
      void refreshBookings(queryClient);
      pushToast({ tone: "success", title: r.discount_after > 0 ? `Discount Of ${rupees(r.discount_after)} Saved` : "Discount Removed", message: r.message });
      onClose();
    },
    onError: (e) => setError(getErrorCode(e) === "STALE_BOOKING" ? "This booking changed while you were looking at it — close this and open it again." : getErrorMessage(e)),
  });

  const apply = async () => {
    if (!body || !preview) return;
    const ok = await confirm({
      title: preview.discount_after > 0 ? "Apply This Discount?" : "Remove The Discount?",
      message:
        `Discount ${rupees(preview.discount_before)} → ${rupees(preview.discount_after)}. ` +
        `Total ${rupees(total)} → ${rupees(preview.total_after)}. Amount due → ${rupees(preview.amount_due_after)}.` +
        ((preview.captain_cash_shift ?? 0) > 0 ? ` ${rupees(preview.captain_cash_shift ?? 0)} comes off the cash the captain holds.` : "") +
        ((preview.refund_due ?? 0) > 0 ? ` ${rupees(preview.refund_due ?? 0)} was already paid online — it becomes a refund due, NOT wallet money.` : "") +
        " The customer is told.",
      confirmLabel: "Yes, Save It",
      tone: "default",
    });
    if (ok) save.mutate();
  };

  const unchanged = !!preview && !preview.changed;
  return (
    <Modal open={open} onClose={onClose} title={current > 0 ? "Change Discount" : "Give Discount"} maxWidth="max-w-md">
      <div className="space-y-4">
        <p className="text-sm text-[var(--color-text-secondary)]">
          For <span className="font-mono-num font-semibold text-[#0E1A33]">{car.booking_number}</span>
          {isVisit && scope === "visit" ? ` and the other ${cars.length - 1} vehicle${cars.length > 2 ? "s" : ""} on this visit` : ""}. Bill now{" "}
          <span className="font-mono-num font-semibold">{rupees(total)}</span>
          {current > 0 && (
            <>
              , discount given <span className="font-mono-num font-semibold">{rupees(current)}</span>
            </>
          )}
          .
        </p>
        {isVisit && (
          <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Where To Apply It">
            {(["visit", "booking"] as const).map((s) => (
              <button
                key={s}
                type="button"
                role="radio"
                aria-checked={scope === s}
                onClick={() => setScope(s)}
                className={`min-h-11 rounded-xl border px-3 text-sm font-medium transition-colors ${scope === s ? "border-black bg-[var(--color-primary-light)] text-black" : "border-gray-200 text-gray-600 hover:border-gray-400"}`}
              >
                {s === "visit" ? "Whole Visit" : "This Vehicle Only"}
              </button>
            ))}
          </div>
        )}
        <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Discount In">
          {(["amount", "percent"] as const).map((m) => (
            <button
              key={m}
              type="button"
              role="radio"
              aria-checked={mode === m}
              onClick={() => {
                setMode(m);
                setValue("");
              }}
              className={`min-h-11 rounded-xl border px-3 text-sm font-medium transition-colors ${mode === m ? "border-black bg-[var(--color-primary-light)] text-black" : "border-gray-200 text-gray-600 hover:border-gray-400"}`}
            >
              {m === "amount" ? "Rupees (₹)" : "Percent (%)"}
            </button>
          ))}
        </div>
        <Input
          label={mode === "amount" ? "Discount Amount (₹)" : "Discount (% Of The Bill)"}
          inputMode={mode === "amount" ? "numeric" : "decimal"}
          autoFocus
          value={value}
          onChange={(e) => setValue(mode === "amount" ? e.target.value.replace(/\D/g, "").slice(0, 8) : e.target.value.replace(/[^\d.]/g, "").slice(0, 6))}
          placeholder="0"
          hint={current > 0 ? "This is the total discount on the booking — set 0 to remove it." : "Whole rupees; it can't be more than the bill."}
        />
        <Input
          label="Reason"
          value={reason}
          maxLength={300}
          onChange={(e) => setReason(e.target.value)}
          placeholder="Customer waited 40 minutes for the captain"
          hint="A short reason (at least 5 characters) — it stays in the booking's history."
        />
        {preview && ((preview.refund_due ?? 0) > 0 || (preview.not_credited ?? 0) > 0 || (preview.captain_cash_shift ?? 0) > 0) && (
          <div data-testid="discount-payback" className="space-y-2">
            <p className="text-sm font-medium text-[#0E1A33]">The Customer Has Already Paid — What About The Extra?</p>
            {captainCash && (
              <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Extra Money Already Paid">
                {([["auto", "Captain's Cash"], ["none", "Discount Only"]] as const).map(([k, label]) => (
                  <button
                    key={k}
                    type="button"
                    role="radio"
                    aria-checked={payback === k}
                    onClick={() => setPayback(k)}
                    className={`min-h-11 rounded-xl border px-3 text-sm font-medium transition-colors ${payback === k ? "border-black bg-[var(--color-primary-light)] text-black" : "border-gray-200 text-gray-600 hover:border-gray-400"}`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            )}
            <p className="text-xs text-[var(--color-text-secondary)]">
              {payback === "auto" && captainCash
                ? "The customer paid less at the door: the extra comes off the cash the captain holds, so Take Cash shows the new amount."
                : "A discount is never added to the customer's wallet. The bill just drops; any extra they paid online is flagged as a refund for an admin to settle."}
            </p>
          </div>
        )}
        {preview && body && (
          <div className="rounded-xl border border-[#F3E5B5] bg-white p-3 text-sm" data-testid="discount-preview">
            <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-[var(--color-text-secondary)]">After This Change</p>
            <p>
              Total <span className="font-mono-num font-semibold">{rupees(total)}</span> →{" "}
              <span className="font-mono-num font-semibold">{rupees(preview.total_after)}</span>
            </p>
            <p>
              Amount Due <span className="font-mono-num font-semibold">{rupees(preview.amount_due_after)}</span>
            </p>
            {(preview.captain_cash_shift ?? 0) > 0 && (
              <p className="text-[var(--color-text-secondary)]">
                {rupees(preview.captain_cash_shift ?? 0)} comes off the cash the captain holds.
              </p>
            )}
            {(preview.refund_due ?? 0) > 0 && (
              <p className="text-[var(--color-text-secondary)]">
                {rupees(preview.refund_due ?? 0)} was already paid online — a refund due, not added to the wallet.
              </p>
            )}
            {unchanged && <p className="text-[var(--color-text-secondary)]">That is already the discount.</p>}
          </div>
        )}
        {previewing && !preview && <p className="text-xs text-[var(--color-text-secondary)]">Checking The Numbers…</p>}
        {error && (
          <p role="alert" className="text-sm text-[var(--color-error)]">
            {error}
          </p>
        )}
        <div className="flex gap-2">
          <Button variant="outline" className="min-h-11 flex-1" onClick={onClose}>
            Back
          </Button>
          <Button className="min-h-11 flex-1" isLoading={save.isPending} disabled={!body || !preview || unchanged || previewing} onClick={apply}>
            <BadgePercent className="h-4 w-4" /> Save Discount
          </Button>
        </div>
      </div>
    </Modal>
  );
}
