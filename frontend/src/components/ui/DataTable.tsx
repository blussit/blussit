import type { ReactNode } from "react";
import { CardListSkeleton, TableSkeleton } from "./Skeleton";
import { EmptyState } from "./EmptyState";
import { ErrorState } from "./ErrorState";

export interface Column<T> {
  header: string;
  accessor: (row: T) => ReactNode;
  className?: string;
  /** On a phone card, give this value the full width (messages, item lists). */
  wide?: boolean;
}

function autoCard<T>(columns: Column<T>[], row: T) {
  const [first, ...rest] = columns;
  const actions = rest.find((c) => c.header === "");
  const fields = rest.filter((c) => c.header !== "");
  return (
    <div className="space-y-2 text-sm">
      <div className="min-w-0 break-words">{first.accessor(row)}</div>
      {fields.length > 0 && (
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5">
          {fields.map((c) => (
            <div key={c.header} className={`min-w-0 break-words ${c.wide ? "col-span-2" : ""}`}>
              <dt className="text-xs text-[var(--ui-muted,#5F6878)]">{c.header}</dt>
              <dd>{c.accessor(row)}</dd>
            </div>
          ))}
        </dl>
      )}
      {actions && <div className="flex flex-wrap justify-end gap-2 border-t border-[var(--ui-row-line,#EEF2F7)] pt-2">{actions.accessor(row)}</div>}
    </div>
  );
}

export function DataTable<T extends { id: string }>({
  columns,
  data,
  isLoading,
  emptyTitle = "Nothing Here Yet",
  emptyDescription,
  onRowClick,
  error,
  onRetry,
  mobileCard = "auto",
}: {
  columns: Column<T>[];
  data: T[];
  isLoading?: boolean;
  emptyTitle?: string;
  emptyDescription?: string;
  /** When set, the whole row opens `row` (e.g. a detail drawer) instead of
   * requiring a separate small "View" button/icon — the row itself IS the
   * click target. Any column that renders its own interactive element
   * (a button, another link) should stopPropagation() in its own handler
   * so it doesn't also fire the row click. */
  onRowClick?: (row: T) => void;
  /** The read behind `data` failed (and there's nothing cached to show):
   *  an error card with "Try Again" instead of a misleading empty state. */
  error?: unknown;
  onRetry?: () => void;
  /** Below the `md` breakpoint each row is a card (a wide table scrolls sideways on a phone and hides its last columns).
   *  "auto" (the default) builds it from the columns: the first is the title, the column with an empty header is the action
   *  buttons, the rest are label/value pairs. */
  mobileCard?: "auto" | ((row: T) => ReactNode);
}) {
  if (isLoading) {
    return (
      <>
        <div className="md:hidden">
          <CardListSkeleton />
        </div>
        <div className="hidden md:block">
          <TableSkeleton cols={Math.max(columns.length, 1)} />
        </div>
      </>
    );
  }
  if (error && !data.length) return <ErrorState message="Couldn't load this list." onRetry={onRetry} />;
  if (!data.length) return <EmptyState title={emptyTitle} description={emptyDescription} />;

  // Console table: hairline frame, quiet grey header, and a cool
  // row hover so a clickable row reads as clickable without borders or
  // shadows shouting on every line.
  const table = (
    <div className="overflow-x-auto rounded-2xl border border-[var(--color-card-border)] bg-white">
      <table className="w-full min-w-[640px] text-left text-sm">
        <thead>
          <tr className="border-b border-[var(--color-card-border)]">
            {columns.map((col) => (
              <th key={col.header} className="px-4 py-3 text-xs font-medium text-[var(--ui-muted,#5F6878)]">
                {col.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.map((row) => (
            <tr
              key={row.id}
              className={`border-b border-[var(--ui-row-line,#EEF2F7)] last:border-0 transition-colors ${onRowClick ? "cursor-pointer hover:bg-[var(--ui-row-hover,#F7F9FC)] active:bg-[var(--ui-icon-bg,#EEF3FA)]" : ""}`}
              onClick={onRowClick ? () => onRowClick(row) : undefined}
            >
              {columns.map((col) => (
                <td key={col.header} className={`px-4 py-3.5 text-[var(--ui-ink,#0E1A33)] ${col.className || ""}`}>
                  {col.accessor(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
  return (
    <>
      <ul className="space-y-2.5 md:hidden">
        {data.map((row) => (
          <li
            key={row.id}
            className={`rounded-2xl border border-[var(--color-card-border)] bg-white p-3.5 ${onRowClick ? "cursor-pointer active:bg-[var(--ui-icon-bg,#EEF3FA)]" : ""}`}
            onClick={onRowClick ? () => onRowClick(row) : undefined}
          >
            {mobileCard === "auto" ? autoCard(columns, row) : mobileCard(row)}
          </li>
        ))}
      </ul>
      <div className="hidden md:block">{table}</div>
    </>
  );
}
