import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Pencil, Trash2 } from "lucide-react";
import { Button, Input, Modal } from "../ui";
import { payrollApi, type LedgerEntry } from "../../api/payroll";
import { getErrorMessage } from "../../lib/api-client";
import { cleanAmountInput, rupeesInput, rupeesText, toPaise } from "../../lib/paise";
import { CommissionEditForm } from "./CommissionsTab";
import { SkeletonRows } from "./payrollUi";
import { usePayrollWrite } from "./usePayrollWrite";

/** What an admin can do to one ledger row, in plain words. */
export function entryCanChange(e: LedgerEntry): "manual" | "commission" | null {
  if (e.voided || e.voids || e.replaces) return null;
  if (e.manual && ["bonus", "deduction", "allowance", "commission_adjust"].includes(e.kind)) return "manual";
  if (e.kind === "commission" && e.booking_id) return "commission";
  return null;
}

/** Edit and Delete for one row. Hand-made entries: amount / note / delete. A booking's commission: the booking's own commission editor. */
export function EntryActions({ entry, isAdmin }: { entry: LedgerEntry; isAdmin: boolean }) {
  const [mode, setMode] = useState<"edit" | "delete" | "commission" | null>(null);
  const can = entryCanChange(entry);
  if (!isAdmin || !can) return null;
  return (
    <>
      <Button size="sm" variant="ghost" aria-label={`Edit ${entry.note || entry.kind}`} onClick={() => setMode(can === "commission" ? "commission" : "edit")}>
        <Pencil className="h-3.5 w-3.5" /> Edit
      </Button>
      {can === "manual" && (
        <Button size="sm" variant="ghost" className="text-[var(--color-error)]" aria-label={`Delete ${entry.note || entry.kind}`} onClick={() => setMode("delete")}>
          <Trash2 className="h-3.5 w-3.5" /> Delete
        </Button>
      )}
      <Modal open={mode === "edit"} onClose={() => setMode(null)} title="Edit Entry">
        {mode === "edit" && <EditForm entry={entry} onClose={() => setMode(null)} />}
      </Modal>
      <Modal open={mode === "delete"} onClose={() => setMode(null)} title="Delete Entry?">
        {mode === "delete" && <DeleteForm entry={entry} onClose={() => setMode(null)} />}
      </Modal>
      <Modal open={mode === "commission"} onClose={() => setMode(null)} title={`Commission — ${entry.booking_number || ""}`}>
        {mode === "commission" && <CommissionLoader bookingId={entry.booking_id!} onClose={() => setMode(null)} />}
      </Modal>
    </>
  );
}

function CommissionLoader({ bookingId, onClose }: { bookingId: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ["payroll-booking-money", bookingId], queryFn: () => payrollApi.bookingCaptainMoney(bookingId) });
  if (q.isLoading) return <SkeletonRows rows={3} />;
  if (!q.data?.commission) return <p className="text-sm text-[var(--color-text-secondary)]">This booking has no commission to change.</p>;
  return <CommissionEditForm row={q.data.commission} onClose={onClose} />;
}

function EditForm({ entry, onClose }: { entry: LedgerEntry; onClose: () => void }) {
  const write = usePayrollWrite();
  const [amount, setAmount] = useState(rupeesInput(Math.abs(entry.amount_paise)));
  const [note, setNote] = useState(entry.note || "");
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const paise = toPaise(amount);
  const mutation = useMutation({
    mutationFn: () =>
      payrollApi.editEntry(entry.id, {
        ...(paise !== null && paise !== Math.abs(entry.amount_paise) ? { amount_paise: paise } : {}),
        ...(note.trim() !== (entry.note || "") ? { note: note.trim() } : {}),
        reason: reason.trim(),
      }),
    onSuccess: (res) => {
      write.ok("Entry Changed", res.message);
      onClose();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        setError("");
        if (paise === null || paise <= 0) return setError("Enter the amount in whole rupees.");
        if (note.trim().length < 3) return setError("A note is required.");
        if (paise === Math.abs(entry.amount_paise) && note.trim() === (entry.note || "")) return setError("Change the amount or the note first.");
        if (reason.trim().length < 3) return setError("Say why you are changing it.");
        if (!mutation.isPending) mutation.mutate();
      }}
    >
      <p className="text-sm text-[var(--color-text-secondary)]">
        {entry.amount_paise < 0 ? "This is money taken from the captain" : "This is money added for the captain"} ({rupeesText(Math.abs(entry.amount_paise))}). The old line stays on record as replaced.
      </p>
      <Input label="Amount (₹)" inputMode="numeric" value={amount} onChange={(e) => setAmount(cleanAmountInput(e.target.value))} autoFocus />
      <Input label="Note" maxLength={300} value={note} onChange={(e) => setNote(e.target.value)} />
      <Input label="Why Are You Changing It?" maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Typed the wrong amount" />
      {error && (
        <p role="alert" className="text-sm text-[var(--color-error)]">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="button" variant="outline" className="flex-1" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" className="flex-1" isLoading={mutation.isPending}>
          Save Change
        </Button>
      </div>
    </form>
  );
}

function DeleteForm({ entry, onClose }: { entry: LedgerEntry; onClose: () => void }) {
  const write = usePayrollWrite();
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const mutation = useMutation({
    mutationFn: () => payrollApi.deleteEntry(entry.id, reason.trim()),
    onSuccess: (res) => {
      write.ok("Entry Deleted", res.message);
      onClose();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });
  return (
    <div className="space-y-4">
      <p className="text-sm text-[var(--color-text-secondary)]">
        {entry.note || "This entry"} ({entry.amount_paise < 0 ? "−" : "+"}
        {rupeesText(Math.abs(entry.amount_paise))}) comes off the captain's account — what he is owed {entry.amount_paise < 0 ? "goes up" : "goes down"} by that much. It stays on record, marked deleted.
      </p>
      <Input label="Why Are You Deleting It?" maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} autoFocus />
      {error && (
        <p role="alert" className="text-sm text-[var(--color-error)]">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button variant="outline" className="flex-1" onClick={onClose}>
          Keep It
        </Button>
        <Button variant="danger" className="flex-1" disabled={reason.trim().length < 3} isLoading={mutation.isPending} onClick={() => mutation.mutate()}>
          Delete Entry
        </Button>
      </div>
    </div>
  );
}
