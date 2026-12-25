import { cn } from "../../lib/cn";

/** A quiet placeholder block. Size it with className; the pulse is opacity-only (see `.skeleton` in index.css). */
export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("skeleton", className)} />;
}

/** `rows` stacked line-blocks (the old payroll/list loader). */
export function SkeletonRows({ rows = 4 }: { rows?: number }) {
  return (
    <div className="space-y-2" aria-busy="true">
      {Array.from({ length: rows }).map((_, i) => (
        <Skeleton key={i} className="h-12 rounded-xl" />
      ))}
    </div>
  );
}

/** Desktop table placeholder — same frame, header strip and 49px row height as DataTable's real rows. */
export function TableSkeleton({ rows = 6, cols = 5 }: { rows?: number; cols?: number }) {
  return (
    <div className="overflow-x-auto rounded-2xl border border-[var(--color-card-border)] bg-white" aria-busy="true">
      <table className="w-full min-w-[640px] text-left text-sm">
        <thead>
          <tr className="border-b border-[var(--color-card-border)]">
            {Array.from({ length: cols }).map((_, c) => (
              <th key={c} className="px-4 py-3">
                <span className="skeleton block h-4 w-16 rounded-md" />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {Array.from({ length: rows }).map((_, r) => (
            <tr key={r} className="border-b border-[var(--ui-row-line,#EEF2F7)] last:border-0">
              {Array.from({ length: cols }).map((_, c) => (
                <td key={c} className="px-4 py-3.5">
                  <span className={cn("skeleton block h-5 rounded-md", c === 0 ? "w-3/4" : "w-1/2")} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Phone card-list placeholder — same card chrome as DataTable's <md cards. */
export function CardListSkeleton({ rows = 4 }: { rows?: number }) {
  return (
    <ul className="space-y-2.5" aria-busy="true">
      {Array.from({ length: rows }).map((_, i) => (
        <li key={i} className="h-[104px] rounded-2xl border border-[var(--color-card-border)] bg-white p-3.5">
          <div className="space-y-2">
            <span className="skeleton block h-5 w-2/3 rounded-md" />
            <div className="grid grid-cols-2 gap-x-4 gap-y-1.5">
              <span className="skeleton block h-9 rounded-md" />
              <span className="skeleton block h-9 rounded-md" />
            </div>
          </div>
        </li>
      ))}
    </ul>
  );
}
