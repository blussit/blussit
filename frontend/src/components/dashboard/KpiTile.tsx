import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight } from "lucide-react";
import { InfoTip } from "../admin/kpi/charts";

type Size = "hero" | "medium" | "small";

const SHELL: Record<Size, string> = {
  hero: "p-4 sm:p-5",
  medium: "p-3.5 sm:p-4",
  small: "px-3.5 py-3",
};
const VALUE: Record<Size, string> = {
  hero: "mt-2.5 text-[26px] sm:text-[32px]",
  medium: "mt-2 text-[22px] sm:text-[26px]",
  small: "mt-1 text-[18px]",
};

/**
 * One KPI: a name, ONE number, a comparison, and a one-line basis. Every number is handed in by the API — a tile never computes.
 * Same 16px radius / 1px border on every size; hover only changes the border colour.
 */
export function KpiTile({
  label,
  value,
  delta,
  hint,
  tip,
  size = "medium",
  tone = "default",
  onClick,
  to,
}: {
  label: string;
  value: ReactNode;
  /** A <DeltaPill/> or similar, shown before the hint. */
  delta?: ReactNode;
  hint?: ReactNode;
  tip?: string;
  size?: Size;
  tone?: "default" | "warning" | "error" | "muted";
  onClick?: () => void;
  to?: string;
}) {
  const valueTone = { default: "text-[#0E1A33]", warning: "text-[#B45309]", error: "text-[#B42318]", muted: "text-[#9AA3B2]" }[tone];
  const body = (
    <>
      <span className="flex items-start justify-between gap-2">
        <span className="flex min-w-0 items-center gap-1.5 text-[13px] font-medium text-[#5F6878]">
          <span className="min-w-0 break-words">{label}</span>
          {tip && <InfoTip text={tip} />}
        </span>
        {(onClick || to) && <ArrowUpRight className="h-3.5 w-3.5 shrink-0 text-[#9AA3B2] transition-colors group-hover:text-[#0E1A33]" aria-hidden />}
      </span>
      <span className={`font-mono-num block break-words font-bold leading-none ${VALUE[size]} ${valueTone}`}>{value}</span>
      {(delta || hint) && (
        <span className="mt-1.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-[#5F6878]">
          {delta}
          {hint}
        </span>
      )}
    </>
  );
  const cls = `group flex h-full min-w-0 flex-col rounded-2xl border border-[#E4E9F1] bg-white text-left transition-colors ${SHELL[size]}`;
  if (to) return <Link to={to} className={`${cls} hover:border-[#0E1A33]`}>{body}</Link>;
  if (onClick) return <button type="button" onClick={onClick} className={`${cls} hover:border-[#0E1A33]`}>{body}</button>;
  return <div className={cls}>{body}</div>;
}
