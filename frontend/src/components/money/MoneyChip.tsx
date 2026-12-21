import { AlertTriangle, CheckCircle2, Wrench } from "lucide-react";
import { CHIP_LABELS, type MoneyChip as Chip } from "../../api/moneyCheck";

const STYLE: Record<Chip, string> = {
  clean: "bg-gray-100 text-gray-600",
  check: "bg-amber-50 text-amber-800",
  fix: "bg-amber-100 text-amber-900",
  decide: "bg-red-50 text-[var(--color-error)]",
};

/** The Money Check chip: shown only when something is off (a clean booking stays quiet). Staff lists only. */
export function MoneyChip({ chip, codes, showClean = false }: { chip?: Chip | null; codes?: string[]; showClean?: boolean }) {
  if (!chip || (chip === "clean" && !showClean)) return null;
  const Icon = chip === "clean" ? CheckCircle2 : chip === "fix" ? Wrench : AlertTriangle;
  return (
    <span
      data-testid="money-chip"
      title={codes?.length ? `Checks: ${codes.join(", ")}` : undefined}
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${STYLE[chip]}`}
    >
      <Icon className="h-3 w-3" aria-hidden /> {CHIP_LABELS[chip]}
    </span>
  );
}

/** The worst chip of a visit's cars. */
export function worstChip(chips: (Chip | null | undefined)[]): Chip | null {
  for (const c of ["decide", "fix", "check"] as const) if (chips.includes(c)) return c;
  return chips.includes("clean") ? "clean" : null;
}
