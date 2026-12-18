import type { ServiceCenter, SupervisorPermissions, SupervisorSection } from "../../types";

/** Labels + order must match backend app.core.permissions.SUPERVISOR_SECTIONS. */
export const SUPERVISOR_SECTION_LABELS: Record<SupervisorSection, string> = {
  bookings: "Bookings",
  shop_orders: "Shop Orders",
  shop_inventory: "Shop Catalogue & Stock",
  whatsapp: "WhatsApp",
  service_centers: "Service Centers",
  service_zones: "Service Zones",
  services: "Services",
  plans_societies: "Plans & Societies",
  finance: "Finance",
  customer_care: "Customer Care",
  website: "Website",
  reports: "Reports",
};

/** Sections a center_scope restriction actually narrows — must match
 *  backend app.core.permissions.CENTER_SCOPED_SECTIONS. Everything else is
 *  platform-wide the moment it's switched on, regardless of center_scope. */
const CENTER_SCOPED_SECTIONS: SupervisorSection[] = ["bookings", "service_centers", "service_zones"];

export const emptySupervisorPermissions = (): SupervisorPermissions =>
  Object.fromEntries(Object.keys(SUPERVISOR_SECTION_LABELS).map((k) => [k, { view: false, edit: false }])) as SupervisorPermissions;

/** Tick what this Supervisor can see and change — nothing not ticked here is
 *  reachable on their account, whatever else is added to the system later. */
export function SupervisorPermissionsEditor({ value, onChange }: { value: SupervisorPermissions; onChange: (next: SupervisorPermissions) => void }) {
  const set = (section: SupervisorSection, field: "view" | "edit", checked: boolean) => {
    const sheet = { ...value[section], [field]: checked };
    if (field === "edit" && checked) sheet.view = true; // edit implies view — same rule the server enforces
    if (field === "view" && !checked) sheet.edit = false;
    onChange({ ...value, [section]: sheet });
  };

  return (
    <div className="space-y-2">
      <p className="text-sm font-medium text-[var(--color-text-primary)]">Access</p>
      <div className="overflow-hidden rounded-xl border border-gray-200">
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-gray-50 text-left text-xs font-semibold uppercase tracking-wide text-[var(--color-text-secondary)]">
              <th className="px-3 py-2">Section</th>
              <th className="w-16 px-3 py-2 text-center">View</th>
              <th className="w-16 px-3 py-2 text-center">Edit</th>
            </tr>
          </thead>
          <tbody>
            {(Object.keys(SUPERVISOR_SECTION_LABELS) as SupervisorSection[]).map((section) => (
              <tr key={section} className="border-t border-gray-100">
                <td className="px-3 py-2">
                  {SUPERVISOR_SECTION_LABELS[section]}
                  {CENTER_SCOPED_SECTIONS.includes(section) && (
                    <span className="ml-1.5 text-xs text-[var(--color-text-secondary)]">(center-restricted)</span>
                  )}
                </td>
                <td className="px-3 py-2 text-center">
                  <input
                    type="checkbox"
                    aria-label={`${SUPERVISOR_SECTION_LABELS[section]} — View`}
                    className="h-4 w-4 accent-black"
                    checked={value[section]?.view ?? false}
                    onChange={(e) => set(section, "view", e.target.checked)}
                  />
                </td>
                <td className="px-3 py-2 text-center">
                  <input
                    type="checkbox"
                    aria-label={`${SUPERVISOR_SECTION_LABELS[section]} — Edit`}
                    className="h-4 w-4 accent-black"
                    checked={value[section]?.edit ?? false}
                    onChange={(e) => set(section, "edit", e.target.checked)}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** All Centers vs a picked few — narrows Bookings / Service Centers /
 *  Service Zones to exactly the centers checked here; every other
 *  switched-on section above stays platform-wide regardless. `value: null`
 *  means "All Centers" (same breadth an admin gets). */
export function CenterScopePicker({
  value,
  onChange,
  centers,
}: {
  value: string[] | null;
  onChange: (next: string[] | null) => void;
  centers: ServiceCenter[];
}) {
  const restricted = value !== null;
  return (
    <div className="space-y-2">
      <p className="text-sm font-medium text-[var(--color-text-primary)]">Service Centers Covered</p>
      <p className="text-xs text-[var(--color-text-secondary)]">
        Narrows the center-restricted sections above (Bookings, Service Centers, Service Zones) to the centers picked here. Every other
        switched-on section stays platform-wide either way.
      </p>
      <label className="flex items-center gap-2 text-sm">
        <input type="radio" name="center-scope-mode" className="h-4 w-4 accent-black" checked={!restricted} onChange={() => onChange(null)} />
        All Service Centers
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="radio"
          name="center-scope-mode"
          className="h-4 w-4 accent-black"
          checked={restricted}
          onChange={() => onChange(value ?? [])}
        />
        Specific Service Centers
      </label>
      {restricted && (
        <div className="max-h-48 space-y-1 overflow-y-auto rounded-xl border border-gray-200 p-2">
          {centers.length === 0 && <p className="px-1 py-1 text-sm text-[var(--color-text-secondary)]">No service centers yet.</p>}
          {centers.map((c) => {
            const checked = (value || []).includes(c.id);
            return (
              <label key={c.id} className="flex items-center gap-2 px-1 py-1 text-sm">
                <input
                  type="checkbox"
                  className="h-4 w-4 accent-black"
                  checked={checked}
                  onChange={(e) => {
                    const next = e.target.checked ? [...(value || []), c.id] : (value || []).filter((id) => id !== c.id);
                    onChange(next);
                  }}
                />
                {c.name}
              </label>
            );
          })}
        </div>
      )}
    </div>
  );
}
