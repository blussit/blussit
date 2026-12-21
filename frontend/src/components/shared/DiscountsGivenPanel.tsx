import { useMemo, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { adminServiceCenterApi } from "../../api/admin";
import { discountApi, type DiscountReport } from "../../api/discounts";
import { Panel, SegmentedTabs, Select, StatCard } from "../ui";
import { centerLabel } from "../../lib/centerLabel";
import { todayIST } from "../../lib/date";

/**
 * Discounts Given — what staff and the city rule took off, per period, center
 * and person. Revenue and finance elsewhere always count what was actually
 * charged; this shows what was waived (list price vs discount vs net).
 *   scope "finance" — Admin Finance, scope "admin" — Admin dashboard,
 *   scope "center"  — a manager's own center (centerId fixed).
 * Pass `from`/`to` (and `centerId` for admin scopes) to follow the page's own
 * filters; otherwise the panel has its own period tabs.
 */
const PRESETS = [
  { key: "7d", label: "7 Days" },
  { key: "month", label: "This Month" },
  { key: "last", label: "Last Month" },
  { key: "30d", label: "30 Days" },
] as const;
type Preset = (typeof PRESETS)[number]["key"];

const shift = (day: string, by: number) => {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + by);
  return d.toISOString().slice(0, 10);
};

function rangeOf(preset: Preset): { from: string; to: string } {
  const today = todayIST();
  if (preset === "7d") return { from: shift(today, -6), to: today };
  if (preset === "30d") return { from: shift(today, -29), to: today };
  const firstThis = `${today.slice(0, 8)}01`;
  if (preset === "month") return { from: firstThis, to: today };
  const lastDay = shift(firstThis, -1);
  return { from: `${lastDay.slice(0, 8)}01`, to: lastDay };
}

const rupees = (n?: number | null) => `₹${Math.round(Number(n || 0)).toLocaleString("en-IN")}`;
const roleLabel = (r?: string | null) => (r === "admin" ? "Admin" : r === "manager" ? "Manager" : r ? r.charAt(0).toUpperCase() + r.slice(1) : "");

export function DiscountsGivenPanel({
  scope,
  centerId,
  from,
  to,
  className,
}: {
  scope: "finance" | "admin" | "center";
  /** center scope: the manager's center. Admin scopes: optional fixed center from the host page's own filter. */
  centerId?: string;
  from?: string;
  to?: string;
  className?: string;
}) {
  const [preset, setPreset] = useState<Preset>("month");
  const [centerPick, setCenterPick] = useState("");
  const [staffPick, setStaffPick] = useState("");
  const hostRange = from && to ? { from, to } : null;
  const range = useMemo(() => hostRange ?? rangeOf(preset), [hostRange?.from, hostRange?.to, preset]); // eslint-disable-line react-hooks/exhaustive-deps
  const center = scope === "center" ? centerId : centerId || centerPick || undefined;

  const centers = useQuery({
    queryKey: ["discount-centers"],
    queryFn: () => adminServiceCenterApi.list({ page: 1, page_size: 100, include_archived: true }),
    enabled: scope !== "center" && !centerId,
    staleTime: 5 * 60_000,
  });

  const fetcher = (staff?: string): Promise<DiscountReport> =>
    scope === "center"
      ? discountApi.center(centerId || "", { ...range, staff_id: staff })
      : (scope === "finance" ? discountApi.finance : discountApi.admin)({ ...range, service_center_id: center, staff_id: staff });

  // The people list always comes from the unfiltered report, so picking one
  // person doesn't shrink the choices.
  const base = useQuery({
    queryKey: ["discounts-given", scope, center || "", range.from, range.to],
    queryFn: () => fetcher(),
    enabled: scope !== "center" || !!centerId,
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  });
  const one = useQuery({
    queryKey: ["discounts-given", scope, center || "", range.from, range.to, staffPick],
    queryFn: () => fetcher(staffPick),
    enabled: !!staffPick,
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  });
  const data = staffPick ? one.data : base.data;
  const people = (base.data?.by_staff ?? []).filter((r) => r.staff_id);

  const actions = (
    <>
      {!hostRange && <SegmentedTabs label="Period" tabs={PRESETS} value={preset} onChange={setPreset} />}
      {scope !== "center" && !centerId && (
        <Select compact aria-label="Service Center" value={centerPick} onChange={(e) => setCenterPick(e.target.value)}>
          <option value="">All Centers</option>
          {(centers.data?.data ?? []).map((c) => (
            <option key={c.id} value={c.id}>{centerLabel(c)}</option>
          ))}
        </Select>
      )}
      <Select compact aria-label="Staff" value={staffPick} onChange={(e) => setStaffPick(e.target.value)}>
        <option value="">All Staff</option>
        {people.map((p) => (
          <option key={p.staff_id!} value={p.staff_id!}>{p.staff_name}{p.role ? ` (${roleLabel(p.role)})` : ""}</option>
        ))}
      </Select>
    </>
  );

  const plans = data?.plans;
  return (
    <Panel title="Discounts Given" description="Plans (city discount + staff extra) and booking discounts — revenue already counts what was charged" actions={actions} className={className}>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatCard label="Total Given" value={data ? rupees(data.total_given) : "—"} hint="City discount + staff discounts" />
        <StatCard label="Given By Staff" value={data ? rupees(data.given_by_staff) : "—"} hint="Plan extras + booking discounts" />
        <StatCard label="City Discount" value={plans ? rupees(plans.tier_discount) : "—"} hint="Automatic, by number of washes" />
        <StatCard label="Booking Discounts" value={data ? rupees(data.bookings.amount) : "—"} hint={data ? `${data.bookings.count} Booking${data.bookings.count === 1 ? "" : "s"}` : undefined} />
      </div>
      {data?.refund_due && data.refund_due.amount > 0 && (
        <p className="mt-3 text-xs font-semibold text-amber-800" data-testid="discounts-refund-due">
          Refund Due {rupees(data.refund_due.amount)} On {data.refund_due.count} Booking{data.refund_due.count === 1 ? "" : "s"} — paid online above a discounted bill. Never added to a wallet; settle it by hand.
        </p>
      )}
      {plans && plans.count > 0 && (
        <p className="mt-3 text-xs text-[var(--color-text-secondary)]" data-testid="discounts-plan-line">
          {plans.count} Plan{plans.count === 1 ? "" : "s"} Sold · List {rupees(plans.list_price)} − Discount {rupees(plans.discount_total)} = Charged {rupees(plans.net)}
          {plans.extra_discount > 0 ? ` · Extra ${rupees(plans.extra_discount)} (${rupees(plans.extra_percent_discount)} from %, ${rupees(plans.extra_amount_discount)} in ₹)` : ""}
          {plans.refunded ? ` · ${rupees(plans.refunded)} Refunded` : ""}
        </p>
      )}

      {data && data.by_staff.length > 0 ? (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[34rem] text-left text-sm">
            <thead className="text-xs text-[var(--color-text-secondary)]">
              <tr>
                <th className="py-2 pr-3 font-medium">Given By</th>
                <th className="py-2 pr-3 text-right font-medium">Plans</th>
                <th className="py-2 pr-3 text-right font-medium">Plan Discount</th>
                <th className="py-2 pr-3 text-right font-medium">Bookings</th>
                <th className="py-2 pr-3 text-right font-medium">Booking Discount</th>
                <th className="py-2 text-right font-medium">Total</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--color-card-border)]">
              {data.by_staff.map((r) => (
                <tr key={r.staff_id ?? "auto"}>
                  <td className="py-2 pr-3">
                    <span className="font-medium text-[var(--ui-ink,#0E1A33)]">{r.staff_name}</span>
                    {r.role && <span className="ml-1.5 text-xs text-[var(--color-text-secondary)]">{roleLabel(r.role)}</span>}
                  </td>
                  <td className="font-mono-num py-2 pr-3 text-right">{r.plans}</td>
                  <td className="font-mono-num py-2 pr-3 text-right">{rupees(r.staff_id ? r.plan_extra_discount : r.plan_tier_discount)}</td>
                  <td className="font-mono-num py-2 pr-3 text-right">{r.bookings}</td>
                  <td className="font-mono-num py-2 pr-3 text-right">{rupees(r.booking_discount)}</td>
                  <td className="font-mono-num py-2 text-right font-semibold">{rupees(r.total)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="mt-4 text-sm text-[var(--color-text-secondary)]">{base.isLoading ? "Loading…" : "No discounts given in this period."}</p>
      )}

      {scope !== "center" && !centerId && data && data.by_center.length > 1 && (
        <div className="mt-5 overflow-x-auto">
          <p className="mb-1 text-xs font-semibold text-[var(--color-text-secondary)]">By Center</p>
          <table className="w-full min-w-[30rem] text-left text-sm">
            <tbody className="divide-y divide-[var(--color-card-border)]">
              {data.by_center.map((r) => (
                <tr key={r.service_center_id ?? "none"}>
                  <td className="py-2 pr-3 font-medium text-[var(--ui-ink,#0E1A33)]">{r.center_name || "Unknown Center"}</td>
                  <td className="font-mono-num py-2 pr-3 text-right text-xs text-[var(--color-text-secondary)]">
                    City {rupees(r.plan_tier_discount)} · Staff {rupees(r.plan_extra_discount + r.booking_discount)}
                  </td>
                  <td className="font-mono-num py-2 text-right font-semibold">{rupees(r.total)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
