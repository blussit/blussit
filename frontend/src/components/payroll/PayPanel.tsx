import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { CalendarCheck, Coins, Fuel, HandCoins, Minus, PackageCheck, Wallet } from "lucide-react";
import { Button, ErrorState, Input, Modal } from "../ui";
import { payrollApi, type PayrollCaptainDetail, type PayrollStatement } from "../../api/payroll";
import { getErrorMessage } from "../../lib/api-client";
import { cleanAmountInput, rupeesText, toPaise } from "../../lib/paise";
import { CommissionsTab } from "./CommissionsTab";
import { DepositKitTab } from "./DepositKitTab";
import { AllowanceModal, DeductModal } from "./PaymentModals";
import { CashFromCaptainCard, ReceiveCashModal } from "./CashFromCaptain";
import { CashMismatchesButton } from "./CashMismatches";
import { useAuth } from "../../context/AuthContext";
import { OwedBreakdownCard } from "./OwedBreakdown";
import { PayWizard } from "./PayWizard";
import { PaymentsTab } from "./PaymentsTab";
import { TermsTab } from "./TermsTab";
import { Banner, BasisBadge, Dues, Fact, FRANCHISE_BANNER, ledgerLabel, MonthPicker, SkeletonRows, TabStrip, monthLabel, termsLine } from "./payrollUi";
import { usePayrollWrite } from "./usePayrollWrite";

export const PAY_TABS = [
  { key: "summary", label: "Summary" },
  { key: "commissions", label: "Commissions" },
  { key: "payments", label: "Payments" },
  { key: "terms", label: "Terms" },
] as const;
export type PayTab = (typeof PAY_TABS)[number]["key"];

/** The "Pay" tab of a captain's profile: what is owed, and everything that changes it. The server decides who may see whom. */
export function PayPanel({ captainId, month, onMonthChange, tab, onTab }: { captainId: string; month: string; onMonthChange: (m: string) => void; tab: PayTab; onTab: (t: PayTab) => void }) {
  const detailQuery = useQuery({ queryKey: ["payroll-captain", captainId], queryFn: () => payrollApi.captain(captainId) });
  const statementQuery = useQuery({ queryKey: ["payroll-statement", captainId, month], queryFn: () => payrollApi.statement(captainId, month) });
  const detail = detailQuery.data;

  if (detailQuery.isLoading) return <SkeletonRows rows={5} />;
  if (detailQuery.isError || !detail) {
    return <ErrorState message="Couldn't load this captain's pay." busy={detailQuery.isFetching} onRetry={() => void detailQuery.refetch()} />;
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="flex flex-wrap items-center gap-2 text-sm text-[var(--color-text-secondary)]">
          <BasisBadge basis={detail.pay.basis} /> {termsLine(detail.pay)}
        </p>
        <MonthPicker value={month} onChange={onMonthChange} />
      </div>

      {!detail.finance_impact && <Banner>{FRANCHISE_BANNER}</Banner>}
      {detail.pay.basis === "legacy" && (
        <Banner tone="warning">
          This captain is still on the old per-job fee. Open Terms to set salary or commission — nothing is rewritten for work already done.
        </Banner>
      )}

      <div className="[&_[role=tab]]:flex-1 [&_[role=tab]]:justify-center [&_[role=tab]]:px-0.5 [&_[role=tab]]:text-[13px] sm:[&_[role=tab]]:flex-none sm:[&_[role=tab]]:px-3 sm:[&_[role=tab]]:text-sm">
        <TabStrip tabs={PAY_TABS.map((t) => ({ ...t, badge: t.key === "commissions" && detail.pending_commissions > 0 }))} value={tab} onChange={onTab} />
      </div>

      {tab === "summary" && <SummaryTab detail={detail} month={month} statement={statementQuery} onGo={onTab} />}
      {tab === "commissions" && <CommissionsTab detail={detail} month={month} />}
      {tab === "payments" && <PaymentsTab detail={detail} />}
      {tab === "terms" && (
        <div className="space-y-6">
          <TermsTab detail={detail} />
          <div className="border-t border-gray-100 pt-4">
            <p className="mb-3 text-sm font-semibold text-[var(--color-text-primary)]">Deposit And Kit</p>
            <DepositKitTab detail={detail} />
          </div>
        </div>
      )}
    </div>
  );
}

type StatementQuery = ReturnType<typeof useQuery<PayrollStatement>>;

function SummaryTab({ detail, month, statement, onGo }: { detail: PayrollCaptainDetail; month: string; statement: StatementQuery; onGo: (t: PayTab) => void }) {
  const [paying, setPaying] = useState(false);
  const [taking, setTaking] = useState(false);
  const [allowing, setAllowing] = useState(false);
  const [deducting, setDeducting] = useState(false);
  const [finalizing, setFinalizing] = useState(false);
  const isAdmin = useAuth().user?.role === "admin";
  const s = statement.data;
  const cash = useQuery({ queryKey: ["payroll-cash", detail.id], queryFn: () => payrollApi.cash(detail.id) }).data;
  const held = cash?.held_paise || 0;
  const owedBreakdown = useQuery({ queryKey: ["payroll-owed", detail.id], queryFn: () => payrollApi.owed(detail.id) }).data;
  const markedUnpaid = owedBreakdown?.marked_without_payment_paise || 0;
  const basis = detail.pay.basis;
  // Salary is added to what is owed when the month is paid, so say it is waiting.
  const salaryWaiting = basis === "salary" && s?.salary && !s.salary.finalized ? s.salary.computed_paise : 0;
  const salaryStale = !!s?.salary?.finalized && s.salary.finalized_paise != null && s.salary.finalized_paise !== s.salary.computed_paise;

  return (
    <div className="space-y-4">
      <div className="rounded-2xl border border-gray-100 p-4" data-testid="pay-hero">
        <p className="text-[13px] font-semibold text-[var(--color-text-secondary)]">{detail.dues_paise < 0 ? "Paid Ahead" : "Owed To Captain"}</p>
        <Dues paise={Math.abs(detail.dues_paise)} className="text-2xl" />
        <p className="mt-0.5 text-xs text-[var(--color-text-secondary)]">
          {detail.dues_paise < 0 ? "Comes off the next payment." : salaryWaiting > 0 ? `Plus ${rupeesText(salaryWaiting)} salary for ${monthLabel(month)}, added when you pay it.` : detail.dues_paise ? "After deductions and money already paid." : "Nothing is owed right now."}
        </p>
        {markedUnpaid > 0 && (
          <p className="mt-2 text-xs text-[var(--color-text-secondary)]" data-testid="owed-marked-note">
            Not counted: {rupeesText(markedUnpaid)} on bookings marked Already Paid. Mark them unpaid in the Commissions tab to owe them again.
          </p>
        )}
        <Button className="mt-3 w-full" onClick={() => (basis === "legacy" ? onGo("terms") : setPaying(true))}>
          <HandCoins className="h-4 w-4" /> {basis === "legacy" ? "Set Pay Terms" : basis === "commission" ? "Pay Commission" : "Pay Salary"}
        </Button>
        <div className="mt-2 grid grid-cols-3 gap-2">
          <ActionButton icon={Coins} label="Take Cash" note={held > 0 ? rupeesText(held) : "None"} disabled={held <= 0} onClick={() => setTaking(true)} />
          <ActionButton icon={Fuel} label="Pay Allowance" note="Expense" onClick={() => setAllowing(true)} />
          <ActionButton icon={Minus} label="Deduct Amount" note="From Pay" onClick={() => setDeducting(true)} />
        </div>
        {isAdmin && <CashMismatchesButton captainId={detail.id} />}
      </div>

      <CashFromCaptainCard captainId={detail.id} />

      <OwedBreakdownCard captainId={detail.id} />

      {statement.isLoading ? (
        <SkeletonRows rows={2} />
      ) : statement.isError || !s ? (
        <ErrorState message="Couldn't load this month." busy={statement.isFetching} onRetry={() => void statement.refetch()} />
      ) : (
        <>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Fact label={`Earned In ${monthLabel(month)}`}>
              <span className="font-mono-num">{rupeesText(s.earned_paise)}</span>
            </Fact>
            <Fact label={`Paid In ${monthLabel(month)}`}>
              <span className="font-mono-num">{rupeesText(s.paid_paise)}</span>
            </Fact>
          </div>

          <div className="rounded-2xl border border-gray-100 p-4">
            <p className="mb-2 text-sm font-semibold text-[var(--color-text-primary)]">How {monthLabel(month)} Adds Up</p>
            <dl className="space-y-1.5 text-sm">
              {detail.pay.basis === "salary" || s.salary_paise > 0 ? <Row label="Salary" value={rupeesText(s.salary_paise)} /> : null}
              {detail.pay.basis !== "salary" || s.commission_paise > 0 ? <Row label="Commission" value={rupeesText(s.commission_paise)} /> : null}
              {s.allowance_paise !== 0 && <Row label="Petrol And Allowances" value={rupeesText(s.allowance_paise)} />}
              {s.adjustments_paise !== 0 && <Row label="Bonus And Deductions" value={rupeesText(s.adjustments_paise)} />}
              <Row label="Total Earned" value={rupeesText(s.earned_paise)} strong />
            </dl>
          </div>

          {s.salary && (detail.pay.basis === "salary" || s.salary.finalized) && (
            <div className="rounded-2xl border border-gray-100 p-4">
              <p className="mb-2 flex items-center gap-2 text-sm font-semibold text-[var(--color-text-primary)]">
                <CalendarCheck className="h-4 w-4 text-[#5F6878]" /> Salary From Attendance
                {s.salary.finalized && <span className="rounded-full bg-[#E8F0FE] px-2 py-0.5 text-[11px] font-semibold text-[#0A66F0]">Finalized</span>}
              </p>
              <dl className="space-y-1.5 text-sm">
                <Row label="Working Days In The Month" value={String(s.salary.expected_working_days)} />
                <Row label="Days Counted As Paid" value={`${s.salary.paid_days}`} />
                <Row label="Salary Per Day" value={rupeesText(s.salary.day_rate_paise)} />
                {s.salary.petrol_paise > 0 && <Row label="Petrol" value={rupeesText(s.salary.petrol_paise)} />}
                <Row label="Worked Out From Attendance" value={rupeesText(s.salary.computed_paise)} />
                {s.salary.finalized && s.salary.finalized_paise != null && <Row label="Finalized Amount" value={rupeesText(s.salary.finalized_paise)} strong />}
              </dl>
              {salaryStale && (
                <button type="button" className="mt-2 text-sm font-semibold text-[#0A66F0] hover:underline" onClick={() => setFinalizing(true)}>
                  Attendance Changed — Update This Month's Salary
                </button>
              )}
            </div>
          )}

          {s.entries.length > 0 && (
            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <p className="text-sm font-semibold text-[var(--color-text-primary)]">Recent Entries</p>
                <button type="button" className="text-xs font-semibold text-[#0A66F0] hover:underline" onClick={() => onGo("payments")}>
                  See All
                </button>
              </div>
              <ul className="divide-y divide-gray-100 rounded-xl border border-gray-100">
                {s.entries.slice(0, 5).map((e) => (
                  <li key={e.id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
                    <span className="min-w-0 truncate text-[var(--color-text-primary)]">
                      {ledgerLabel(e)}
                      {e.booking_number ? ` · ${e.booking_number}` : ""}
                    </span>
                    <span className="font-mono-num font-semibold">{rupeesText(e.amount_paise)}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}

      <div className="flex flex-wrap gap-4 text-xs text-[var(--color-text-secondary)]">
        <span className="inline-flex items-center gap-1">
          <Wallet className="h-3.5 w-3.5" /> Deposit Held: <span className="font-mono-num font-semibold text-[var(--color-text-primary)]">{rupeesText(detail.deposit_held_paise)}</span>
        </span>
        <span className="inline-flex items-center gap-1">
          <PackageCheck className="h-3.5 w-3.5" /> Kit: <span className="font-semibold text-[var(--color-text-primary)]">{!detail.kit_provided ? "None" : detail.kit_returned ? "Returned" : "With Captain"}</span>
        </span>
      </div>

      <PayWizard captain={detail} open={paying} onClose={() => setPaying(false)} />
      <ReceiveCashModal captainId={detail.id} captainName={detail.full_name} heldPaise={held} open={taking} onClose={() => setTaking(false)} />
      <AllowanceModal captain={detail} open={allowing} onClose={() => setAllowing(false)} />
      <DeductModal captain={detail} open={deducting} onClose={() => setDeducting(false)} />
      <FinalizeModal captainId={detail.id} month={month} computed={statement.data?.salary?.computed_paise} open={finalizing} onClose={() => setFinalizing(false)} />
    </div>
  );
}

function ActionButton({ icon: Icon, label, note, disabled, onClick }: { icon: typeof Coins; label: string; note: string; disabled?: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className="flex min-h-[72px] flex-col items-center justify-center gap-1 rounded-xl border border-[#E4E9F1] bg-white px-1 py-2 text-center hover:border-[#0A66F0] disabled:opacity-50 disabled:hover:border-[#E4E9F1]"
    >
      <Icon className="h-4 w-4 text-[#0A66F0]" aria-hidden="true" />
      <span className="text-[12.5px] font-semibold leading-tight text-[var(--color-text-primary)]">{label}</span>
      <span className="text-[11px] text-[var(--color-text-secondary)]">{note}</span>
    </button>
  );
}

function Row({ label, value, strong }: { label: string; value: string; strong?: boolean }) {
  return (
    <div className={`flex items-center justify-between gap-3 ${strong ? "border-t border-gray-100 pt-1.5 font-semibold" : ""}`}>
      <dt className="text-[var(--color-text-secondary)]">{label}</dt>
      <dd className="font-mono-num text-[var(--color-text-primary)]">{value}</dd>
    </div>
  );
}

function FinalizeModal({ captainId, month, computed, open, onClose }: { captainId: string; month: string; computed?: number; open: boolean; onClose: () => void }) {
  return (
    <Modal open={open} onClose={onClose} title={`Finalize ${monthLabel(month)}`}>
      <FinalizeForm captainId={captainId} month={month} computed={computed || 0} onClose={onClose} />
    </Modal>
  );
}

function FinalizeForm({ captainId, month, computed, onClose }: { captainId: string; month: string; computed: number; onClose: () => void }) {
  const write = usePayrollWrite();
  const [amount, setAmount] = useState(String(Math.round(computed / 100)));
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const payable = toPaise(amount);
  const changed = payable !== null && payable !== computed;
  const mutation = useMutation({
    mutationFn: () => payrollApi.finalize(captainId, month, changed ? { override_amount_paise: payable!, reason: reason.trim() } : {}),
    onSuccess: (res) => {
      write.ok(res.data.posted ? "Month Finalized" : "Already Up To Date", res.message);
      onClose();
    },
    onError: (err) => setError(getErrorMessage(err)),
  });
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        setError("");
        if (payable === null) return setError("Enter the salary in whole rupees.");
        if (changed && reason.trim().length < 3) return setError("A reason is required when you change the worked-out amount.");
        if (!mutation.isPending) mutation.mutate();
      }}
    >
      <p className="text-sm text-[var(--color-text-secondary)]">
        Adds the salary for this month to what the captain is owed. Finalizing again later only adds the difference. Attendance worked out <span className="font-mono-num font-semibold text-[var(--color-text-primary)]">{rupeesText(computed)}</span>.
      </p>
      <Input label="Salary Payable (₹)" inputMode="numeric" value={amount} onChange={(e) => setAmount(cleanAmountInput(e.target.value))} />
      {changed && <Input label="Reason For The Change" maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Agreed to pay full month" />}
      {error && (
        <p role="alert" className="text-sm text-[var(--color-error)]">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="button" variant="outline" className="flex-1" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" className="flex-1" isLoading={mutation.isPending}>
          Finalize Month
        </Button>
      </div>
    </form>
  );
}
