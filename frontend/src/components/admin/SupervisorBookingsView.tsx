import { useEffect, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { bookingApi } from "../../api/booking";
import { DataTable, Select, StatusBadge } from "../ui";
import type { Column } from "../ui/DataTable";
import { BookingDetailDrawer } from "../shared/BookingDetailDrawer";
import { Pager } from "../shared/ListControls";
import { toSlabs, type BookingSlab } from "../../lib/bookingGroups";
import { format, formatSlot } from "../../lib/date";
import { toTitle } from "../../lib/titleCase";
import type { Booking } from "../../types";

/**
 * A supervisor's bookings list: every booking in the centers they cover, newest
 * first, read-only. (The admin's center-by-center queue runs on manager-only
 * endpoints, which a supervisor can't call — this uses GET /bookings, which their
 * Bookings permission and center scope already govern.)
 */
export default function SupervisorBookingsView() {
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Booking | null>(null);
  useEffect(() => setPage(1), [status]);

  const { data, isLoading, isFetching, error, refetch } = useQuery({
    queryKey: ["supervisor-bookings", status, page],
    queryFn: () => bookingApi.all({ status: status || undefined, page, page_size: 25 }),
    placeholderData: keepPreviousData,
  });
  const slabs = toSlabs(data?.data || []).map((slab) => ({ ...slab, id: slab.key }));

  const columns: Column<BookingSlab & { id: string }>[] = [
    { header: "Booking #", accessor: (s) => <span className="font-mono-num">{s.isVisit ? s.bookings.map((b) => b.booking_number).join(" · ") : s.primary.booking_number}</span> },
    { header: "Customer", accessor: (s) => s.primary.customer_name || "—" },
    { header: "Service", accessor: (s) => toTitle(s.serviceLabel) },
    { header: "Slot", accessor: (s) => `${format(s.primary.scheduled_date)} · ${formatSlot(s.primary.scheduled_slot)}` },
    { header: "Status", accessor: (s) => <StatusBadge status={s.primary.status} /> },
    { header: "Total", accessor: (s) => <span className="font-mono-num">₹{s.totalAmount}</span> },
  ];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Bookings</h1>
        <div className="w-48">
          <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All Statuses</option>
            <option value="pending">Pending</option>
            <option value="assigned">Assigned</option>
            <option value="captain_on_the_way">On The Way</option>
            <option value="service_started">In Progress</option>
            <option value="completed">Completed</option>
            <option value="cancelled">Cancelled</option>
            <option value="rescheduled">Rescheduled</option>
          </Select>
        </div>
      </div>
      <DataTable<BookingSlab & { id: string }>
        isLoading={isLoading}
        data={slabs}
        error={error}
        onRetry={() => void refetch()}
        emptyTitle="No Bookings"
        onRowClick={(s) => setSelected(s.primary)}
        columns={columns}
      />
      {data?.meta && <Pager page={page} totalPages={data.meta.total_pages} total={data.meta.total} onPage={setPage} busy={isFetching} />}
      <BookingDetailDrawer booking={selected} onClose={() => setSelected(null)} />
    </div>
  );
}
