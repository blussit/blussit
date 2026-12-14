import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button, Input, Modal } from "../ui";
import { bookingApi } from "../../api/booking";
import { getErrorMessage } from "../../lib/api-client";
import { refreshBookings } from "../../lib/bookingActions";
import { useToast } from "../../context/ToastContext";
import type { Booking } from "../../types";

/**
 * "Notes & Contact": customer notes and the alternate contact of a booking
 * that isn't completed or cancelled. Time, captain, services and money have
 * their own buttons.
 */
export function EditBookingModal({
  booking,
  onClose,
}: {
  booking: Booking | null;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const { push: pushToast } = useToast();
  const [notes, setNotes] = useState("");
  const [altName, setAltName] = useState("");
  const [altPhone, setAltPhone] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    if (booking) {
      setNotes(booking.customer_notes || "");
      setAltName(booking.alternate_contact_name || "");
      setAltPhone(booking.alternate_contact_phone || "");
      setError("");
    }
    // A fresh form per booking — a background refresh must not wipe typing.
  }, [booking?.id]);

  const mutation = useMutation({
    mutationFn: () =>
      bookingApi.updateDetails(booking!.id, {
        customer_notes: notes,
        alternate_contact_name: altName,
        alternate_contact_phone: altPhone,
      }),
    onSuccess: () => {
      void refreshBookings(queryClient);
      pushToast({ tone: "success", title: "Booking Updated" });
      onClose();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  return (
    <Modal open={!!booking} onClose={onClose} title={`Notes & Contact · ${booking?.booking_number || ""}`}>
      <div className="space-y-4">
        {booking?.booking_group_id && (
          <p className="-mt-1 text-xs text-gray-400">This visit has more than one vehicle — the notes and contact below apply to all of them.</p>
        )}
        <Input label="Customer Notes" value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Anything the captain should know" />
        <Input label="Alternate Contact Name" value={altName} onChange={(e) => setAltName(e.target.value)} />
        <Input label="Alternate Contact Phone" value={altPhone} onChange={(e) => setAltPhone(e.target.value)} placeholder="10-digit mobile" />
        {error && <p className="text-sm text-[var(--color-error)]">{error}</p>}
        <Button className="w-full" isLoading={mutation.isPending} onClick={() => mutation.mutate()}>
          Save Changes
        </Button>
      </div>
    </Modal>
  );
}
