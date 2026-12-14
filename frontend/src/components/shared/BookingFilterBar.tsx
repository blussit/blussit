import type { ReactNode } from "react";
import { Input, Select } from "../ui";
import { Filters } from "./Filters";
import type { SortOrder } from "../../lib/useBookingFilters";

export function BookingFilterBar({
  search,
  onSearchChange,
  sortOrder,
  onSortOrderChange,
  dateFrom,
  onDateFromChange,
  dateTo,
  onDateToChange,
  searchPlaceholder = "Booking # or customer name",
  extra,
  extraActive = 0,
  onExtraClear,
}: {
  search: string;
  onSearchChange: (v: string) => void;
  sortOrder: SortOrder;
  onSortOrderChange: (v: SortOrder) => void;
  dateFrom: string;
  onDateFromChange: (v: string) => void;
  dateTo: string;
  onDateToChange: (v: string) => void;
  searchPlaceholder?: string;
  /** More fields (wash type), with how many of them are set. */
  extra?: ReactNode;
  extraActive?: number;
  onExtraClear?: () => void;
}) {
  return (
    <Filters
      search={search}
      onSearch={onSearchChange}
      placeholder={searchPlaceholder}
      active={extraActive + (dateFrom ? 1 : 0) + (dateTo ? 1 : 0) + (sortOrder !== "newest" ? 1 : 0)}
      onClear={() => {
        onDateFromChange("");
        onDateToChange("");
        onSortOrderChange("newest");
        onExtraClear?.();
      }}
    >
      {extra}
      <Select label="Sort" value={sortOrder} onChange={(e) => onSortOrderChange(e.target.value as SortOrder)}>
        <option value="newest">Newest First</option>
        <option value="oldest">Oldest First</option>
      </Select>
      <Input label="From" type="date" value={dateFrom} max={dateTo || undefined} onChange={(e) => onDateFromChange(e.target.value)} />
      <Input label="To" type="date" value={dateTo} min={dateFrom || undefined} onChange={(e) => onDateToChange(e.target.value)} />
    </Filters>
  );
}
