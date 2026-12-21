import { Button, Modal } from "../ui";
import { toTitle } from "../../lib/titleCase";
import type { CityRenamePlan } from "../../api/admin";

/**
 * Confirm step when an admin renames a service center's city. The city is the name its price lists are filed under, so
 * the rename carries them to the new name in the same save — this says exactly what moves before anything is written.
 */
export function CityRenameDialog({
  plan,
  busy,
  error,
  onCancel,
  onConfirm,
}: {
  plan: CityRenamePlan | null;
  busy: boolean;
  error: string;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const lines: string[] = [];
  if (plan) {
    const lists = plan.services_moved + plan.combos_moved;
    if (plan.mode === "join") {
      lines.push(`${toTitle(plan.new_city)} already has price lists from another center. This center will use them.`);
    } else {
      if (lists) {
        const parts = [
          plan.services_moved ? `${plan.services_moved} ${plan.services_moved === 1 ? "Service" : "Services"}` : "",
          plan.combos_moved ? `${plan.combos_moved} ${plan.combos_moved === 1 ? "Combo" : "Combos"}` : "",
        ].filter(Boolean);
        lines.push(`${parts.join(" and ")} with their own prices move to ${toTitle(plan.new_city)}.`);
      } else {
        lines.push("No price lists to move.");
      }
      if (plan.mode === "copy") lines.push(`Another center still uses ${toTitle(plan.old_city)}, so its lists stay too.`);
      if (plan.conflicts) {
        const names = plan.conflict_names.slice(0, 4).map(toTitle).join(", ");
        lines.push(`${plan.conflicts} ${plan.conflicts === 1 ? "item already has" : "items already have"} a list under ${toTitle(plan.new_city)}${names ? ` (${names}${plan.conflicts > 4 ? "…" : ""})` : ""}. ${plan.conflicts === 1 ? "It is" : "They are"} kept in a backup, not deleted.`);
      }
      if (plan.tiers === "moves") lines.push("This city's plan discount tiers move too.");
    }
    if (plan.plans_relabelled) lines.push(`${plan.plans_relabelled} ${plan.plans_relabelled === 1 ? "plan keeps" : "plans keep"} working under the new name.`);
    if (plan.bookings_relabelled) lines.push(`${plan.bookings_relabelled} ${plan.bookings_relabelled === 1 ? "booking is" : "bookings are"} relabelled.`);
  }
  return (
    <Modal open={!!plan} onClose={busy ? () => {} : onCancel} title="Rename City?" maxWidth="max-w-md" layer="z-[60]">
      {plan && (
        <div className="space-y-4">
          <p className="text-sm text-[var(--color-text-primary)]">
            <span className="text-[var(--color-text-secondary)] line-through">{toTitle(plan.old_city)}</span> → <span className="font-semibold">{toTitle(plan.new_city)}</span>
          </p>
          <p className="text-sm text-[var(--color-text-secondary)]">Price lists are saved under the city's name, so renaming moves them with it. Prices customers see stay exactly the same.</p>
          <ul className="space-y-1.5 rounded-xl border border-[#F3E5B5] bg-[#FFFBEA] p-3 text-sm text-[var(--color-text-primary)]">
            {lines.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
          {error && <p role="alert" className="text-sm text-[var(--color-error)]">{error}</p>}
          <div className="grid grid-cols-2 gap-2">
            <Button type="button" variant="outline" disabled={busy} onClick={onCancel}>
              Cancel
            </Button>
            <Button type="button" isLoading={busy} onClick={onConfirm}>
              Rename And Save
            </Button>
          </div>
        </div>
      )}
    </Modal>
  );
}
