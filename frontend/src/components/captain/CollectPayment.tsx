/**
 * Collect at the end (founder spec 1.5): once the visit is done, if it
 * still owes money the captain sees "Collect ₹X" and two choices —
 *
 *   Cash   → "I Collected ₹X Cash" → POST /payments/collect/cash quoting X
 *            (409 AMOUNT_DUE_CHANGED → refetch, show the new amount; a
 *            wallet_credit in the answer = the customer also paid online).
 *   Online → Razorpay QR for exactly what's due, polled until paid.
 *
 * The visit's status is polled the whole time, so a customer paying from
 * their own phone hides the choices. Nothing due → "Fully Paid". Prepaid
 * with nothing paid yet → no Cash (the backend refuses it too). Every
 * amount is the server's amount_due; the backend answers for the whole
 * visit, so a multi-car visit pays once.
 *
 * "Add Discount" (founder 2026-12-20): a small on-the-spot discount (₹5/10/20 or
 * another amount, capped by the admin's limit) the captain can give BEFORE he
 * takes the money — the bill, the due and the manager's books all follow, so the
 * cash he takes is exactly what the customer pays. The server decides whether
 * the block shows (`discount.can_give`) and how much is left.
 */
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import QRCode from "qrcode";
import { Banknote, CheckCircle2, QrCode, RefreshCw, Tag, Wallet } from "lucide-react";
import { captainOnsiteApi, type CollectState } from "../../api/captainOnsite";
import { getErrorCode, getErrorMessage } from "../../lib/api-client";
import { translateCaptainError } from "../../lib/captainErrorTranslations";
import { useCaptainTranslation } from "../../context/i18n/CaptainI18nContext";
import type { Booking } from "../../types";
import axios from "axios";
import { paymentOf, rupees } from "./jobState";
import { Btn, Notice, Panel } from "./ui";

type Mode = "choose" | "cash" | "qr" | "discount";

export function CollectPayment({ cars, anchor }: { cars: Booking[]; anchor: Booking }) {
  const { t, language } = useCaptainTranslation();
  const queryClient = useQueryClient();
  const pay = paymentOf(cars);
  const [mode, setMode] = useState<Mode>("choose");
  const [qr, setQr] = useState<string | null>(null);
  const [changed, setChanged] = useState(false);
  const [error, setError] = useState("");
  const [cashDone, setCashDone] = useState<CollectState | null>(null);
  const [paidLive, setPaidLive] = useState(false);
  // On-the-spot discount: the amount being typed / picked, one key per attempt (a double tap can't give it twice).
  const [discountAmount, setDiscountAmount] = useState("");
  const [discountGiven, setDiscountGiven] = useState<number | null>(null);
  const discountKey = useRef("");
  // "Customer Giving Less?": what the customer hands over at the door. Empty = the full amount on screen.
  const [given, setGiven] = useState("");
  // While the shortfall discount is landing the amount on screen moves on purpose — that must not bounce him back to the choices.
  const settling = useRef(false);
  // A fast double tap must not open AND confirm the cash in one go.
  const openedAt = useRef(0);

  const owes = pay.due > 0.004;
  const live = useQuery({
    queryKey: ["collect-status", anchor.id],
    queryFn: () => captainOnsiteApi.collectStatus(anchor.id),
    enabled: owes && !cashDone,
    // Fast while the QR is up; slower otherwise, so a payment the customer
    // makes from their own phone still clears the screen.
    refetchInterval: mode === "qr" ? 4000 : 15000,
  });

  const refreshAll = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ["my-jobs"] }),
      queryClient.invalidateQueries({ queryKey: ["captain-visit"] }),
      queryClient.invalidateQueries({ queryKey: ["my-wallet"] }),
    ]);

  useEffect(() => {
    if (live.data?.payment_status === "paid" && owes) {
      setPaidLive(true);
      void refreshAll();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live.data?.payment_status]);

  // What is due now: the live answer when it says something is owed, else the cars.
  const due = live.data && live.data.payment_status !== "paid" && (live.data.amount ?? 0) > 0 ? (live.data.amount as number) : pay.due;
  // The amount on screen is frozen when Cash is opened — that is what he quotes.
  const [quoted, setQuoted] = useState(0);
  // The due moved while the cash confirm was open (paid online, an add-on):
  // back to the choices with the new amount — never confirm a stale one.
  useEffect(() => {
    if (mode === "cash" && !cash.isPending && !settling.current && Math.abs(due - quoted) > 0.004) {
      setMode("choose");
      setChanged(true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [due]);

  const fail = (e: unknown) => setError(axios.isAxiosError(e) ? translateCaptainError(getErrorMessage(e), language) : getErrorMessage(e));

  const cash = useMutation({
    mutationFn: (amount: number) => captainOnsiteApi.collectCash(anchor.id, amount),
    onMutate: () => setError(""),
    onSuccess: async (res) => {
      setCashDone(res);
      await refreshAll();
      queryClient.invalidateQueries({ queryKey: ["collect-status", anchor.id] });
    },
    onError: async (e) => {
      if (getErrorCode(e) === "AMOUNT_DUE_CHANGED") {
        setChanged(true);
        setMode("choose");
        await Promise.all([live.refetch(), refreshAll()]);
        return;
      }
      fail(e);
    },
  });
  const discountState = live.data?.discount;
  const discountMax = discountState?.can_give ? discountState.remaining : 0;
  const discountValue = /^\d+$/.test(discountAmount) ? Number(discountAmount) : 0;
  const discountOk = discountValue >= 1 && discountValue <= discountMax;
  const discount = useMutation({
    mutationFn: (amount: number) => captainOnsiteApi.giveDiscount(anchor.id, amount, discountKey.current),
    onMutate: () => setError(""),
    onSuccess: async (res) => {
      setDiscountGiven(res.amount);
      setDiscountAmount("");
      setChanged(false);
      const fromShortfall = settling.current;
      if (!fromShortfall) setMode("choose");
      await refreshAll();
      await live.refetch();
      queryClient.invalidateQueries({ queryKey: ["collect-status", anchor.id] });
      if (fromShortfall) {
        // Straight back to the cash step with what is due NOW — he collects exactly what the customer is giving.
        setQuoted(res.amount_due_after);
        setGiven("");
        openedAt.current = Date.now();
        settling.current = false;
      }
    },
    onError: async (e) => {
      settling.current = false;
      if (getErrorCode(e) === "STALE_BOOKING") {
        setChanged(true);
        setMode("choose");
        await Promise.all([live.refetch(), refreshAll()]);
        return;
      }
      fail(e);
    },
  });
  // Cash step: what the customer is handing over versus the amount on screen.
  const givenNum = /^\d+$/.test(given) ? Number(given) : quoted;
  const shortfall = mode === "cash" && given !== "" && givenNum >= 1 && givenNum < quoted ? Math.round(quoted - givenNum) : 0;
  const shortfallOk = shortfall >= 1 && !!discountState?.can_give && shortfall <= discountMax;
  const link = useMutation({
    mutationFn: () => captainOnsiteApi.collectLink(anchor.id),
    onMutate: () => setError(""),
    onSuccess: async (res) => {
      setQr(await QRCode.toDataURL(res.short_url, { width: 280, margin: 1 }));
      setMode("qr");
    },
    onError: fail,
  });

  if (cashDone) {
    const credit = Number(cashDone.refund_due) || 0;
    return (
      <div className="space-y-2" data-testid="captain-collect-done">
        <Notice tone="green" icon={<CheckCircle2 className="h-4 w-4" />}>
          <span className="font-bold">{t("captain.collect.cashDone").replace("{amount}", rupees(cashDone.amount ?? quoted))}</span>
        </Notice>
        {credit > 0 && (
          <Notice tone="blue" icon={<Wallet className="h-4 w-4" />}>
            {t("captain.collect.walletCredit").replace("{amount}", rupees(credit))}
          </Notice>
        )}
      </div>
    );
  }
  if (paidLive || (mode === "qr" && live.data?.payment_status === "paid")) {
    return (
      <div data-testid="captain-collect-done">
        <Notice tone="green" icon={<CheckCircle2 className="h-4 w-4" />}>
          <span className="font-bold">{t("captain.collect.paid")}</span>
        </Notice>
      </div>
    );
  }
  if (!owes) {
    return (
      <div data-testid="captain-collect-done">
        <Notice tone="green" icon={<CheckCircle2 className="h-4 w-4" />}>
          {pay.plan ? t("captain.v2.pay.plan") : <span className="font-bold">{t("captain.money.fullyPaid")}</span>}
        </Notice>
      </div>
    );
  }

  return (
    <Panel className="p-4">
      <div data-testid="captain-collect">
        <p className="tabular-nums text-[28px] font-extrabold leading-tight text-[#0E1A33]" data-testid="captain-collect-amount">
          {t("captain.collect.title").replace("{amount}", rupees(mode === "cash" ? quoted : due))}
        </p>
        {changed && (
          <div className="mt-2">
            <Notice tone="amber" icon={<RefreshCw className="h-4 w-4" />}>{t("captain.collect.changed")}</Notice>
          </div>
        )}
        {pay.prepaid && mode !== "qr" && <p className="mt-1 text-sm font-semibold text-[#9A6400]">{t("captain.v2.pay.prepaidNoCash")}</p>}

        {mode === "choose" && (
          <div className={`mt-3 grid gap-2 ${pay.prepaid ? "grid-cols-1" : "grid-cols-2"}`}>
            {!pay.prepaid && (
              <Btn
                variant="outline"
                className="min-h-[64px] text-[16px]"
                disabled={cash.isPending || link.isPending}
                onClick={() => {
                  openedAt.current = Date.now();
                  setQuoted(due);
                  setGiven("");
                  setError("");
                  setChanged(false);
                  setMode("cash");
                }}
              >
                <Banknote className="h-5 w-5" /> {t("captain.collect.cash")}
              </Btn>
            )}
            <Btn
              variant="secondary"
              className="min-h-[64px] text-[16px]"
              loading={link.isPending}
              disabled={cash.isPending}
              onClick={() => {
                setChanged(false);
                link.mutate();
              }}
            >
              {!link.isPending && <QrCode className="h-5 w-5" />} {t("captain.collect.online")}
            </Btn>
          </div>
        )}

        {mode === "choose" && discountState?.can_give && (
          <button
            type="button"
            className="mt-3 inline-flex min-h-[44px] items-center gap-2 rounded-xl px-1 text-[15px] font-bold text-[#0A66F0] active:opacity-70"
            data-testid="captain-discount-open"
            onClick={() => {
              discountKey.current =
                typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
              setDiscountAmount("");
              setError("");
              setMode("discount");
            }}
          >
            <Tag className="h-4 w-4" /> {t("captain.discount.add")}
          </button>
        )}
        {mode === "choose" && discountGiven !== null && (
          <div className="mt-2" data-testid="captain-discount-done">
            <Notice tone="green" icon={<CheckCircle2 className="h-4 w-4" />}>
              <span className="font-bold">{t("captain.discount.done").replace("{amount}", rupees(discountGiven))}</span>
            </Notice>
          </div>
        )}

        {mode === "discount" && (
          <div className="mt-3 space-y-3" data-testid="captain-discount">
            <p className="text-[15px] font-bold text-[#0E1A33]">{t("captain.discount.title")}</p>
            <p className="text-sm font-medium text-[#5F6878]">{t("captain.discount.hint").replace("{max}", rupees(discountMax))}</p>
            <div className="flex flex-wrap gap-2">
              {[5, 10, 20].filter((n) => n <= discountMax).map((n) => (
                <button
                  key={n}
                  type="button"
                  disabled={discount.isPending}
                  onClick={() => setDiscountAmount(String(n))}
                  data-testid={`captain-discount-chip-${n}`}
                  className={`min-h-[48px] min-w-[72px] rounded-2xl border px-4 text-[16px] font-bold transition-colors ${
                    discountAmount === String(n) ? "border-[#0A66F0] bg-[#E8F0FE] text-[#0A66F0]" : "border-[#E4E9F1] bg-white text-[#0E1A33]"
                  }`}
                >
                  {rupees(n)}
                </button>
              ))}
            </div>
            <label className="block">
              <span className="text-sm font-semibold text-[#5F6878]">{t("captain.discount.custom")}</span>
              <input
                inputMode="numeric"
                autoComplete="off"
                value={discountAmount}
                onChange={(e) => setDiscountAmount(e.target.value.replace(/\D/g, "").slice(0, 4))}
                disabled={discount.isPending}
                data-testid="captain-discount-input"
                className="mt-1 min-h-[52px] w-full rounded-2xl border border-[#E4E9F1] px-4 text-[18px] font-bold tabular-nums text-[#0E1A33] outline-none focus:border-[#0A66F0]"
              />
            </label>
            {discountValue > discountMax && (
              <p className="text-sm font-medium text-[#B91C1C]" role="alert">{t("captain.discount.tooMuch").replace("{max}", rupees(discountMax))}</p>
            )}
            {discountOk && (
              <p className="tabular-nums text-[15px] font-bold text-[#0E1A33]">{t("captain.discount.pays").replace("{amount}", rupees(Math.max(0, due - discountValue)))}</p>
            )}
            <Btn
              variant="primary"
              className="min-h-[56px] w-full text-[16px]"
              loading={discount.isPending}
              disabled={!discountOk}
              onClick={() => {
                if (discount.isPending || !discountOk) return;
                discount.mutate(discountValue);
              }}
              data-testid="captain-discount-confirm"
            >
              {t("captain.discount.confirm").replace("{amount}", rupees(discountValue))}
            </Btn>
            <Btn variant="outline" className="w-full" disabled={discount.isPending} onClick={() => setMode("choose")}>
              {t("captain.common.back")}
            </Btn>
          </div>
        )}

        {mode === "cash" && (
          <div className="mt-3 space-y-2">
            <p className="text-sm font-medium text-[#5F6878]">{t("captain.collect.cashHint")}</p>
            {discountState?.enabled && (
              <label className="block" data-testid="captain-giving">
                <span className="text-sm font-semibold text-[#5F6878]">{t("captain.collect.giving")}</span>
                <input
                  inputMode="numeric"
                  autoComplete="off"
                  value={given}
                  placeholder={String(Math.round(quoted))}
                  onChange={(e) => setGiven(e.target.value.replace(/\D/g, "").slice(0, 6))}
                  disabled={cash.isPending || discount.isPending}
                  data-testid="captain-giving-input"
                  className="mt-1 min-h-[52px] w-full rounded-2xl border border-[#E4E9F1] px-4 text-[18px] font-bold tabular-nums text-[#0E1A33] outline-none focus:border-[#0A66F0]"
                />
                {shortfall === 0 && <span className="mt-1 block text-xs font-medium text-[#5F6878]">{t("captain.collect.givingHint").replace("{amount}", rupees(quoted))}</span>}
              </label>
            )}
            {shortfall >= 1 && shortfallOk && (
              <Btn
                variant="outline"
                className="min-h-[56px] w-full text-[16px]"
                loading={discount.isPending}
                disabled={cash.isPending}
                onClick={() => {
                  if (discount.isPending) return;
                  discountKey.current =
                    typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
                  settling.current = true;
                  discount.mutate(shortfall);
                }}
                data-testid="captain-shortfall-discount"
              >
                <Tag className="h-4 w-4" /> {t("captain.collect.givingLess").replace("{amount}", rupees(shortfall))}
              </Btn>
            )}
            {shortfall >= 1 && !shortfallOk && (
              <p className="text-sm font-semibold text-[#B91C1C]" role="alert" data-testid="captain-shortfall-refused">
                {t("captain.collect.askManager")}
              </p>
            )}
            {shortfall >= 1 && shortfallOk && <p className="text-xs font-medium text-[#5F6878]">{t("captain.collect.mustMatch")}</p>}
            <Btn
              variant="success"
              className="min-h-[60px] w-full text-[16px]"
              loading={cash.isPending}
              disabled={shortfall >= 1}
              onClick={() => {
                if (cash.isPending || shortfall >= 1 || Date.now() - openedAt.current < 600) return;
                cash.mutate(quoted);
              }}
              data-testid="captain-collect-cash-confirm"
            >
              {!cash.isPending && <Banknote className="h-5 w-5" />}
              {t("captain.collect.confirmCash").replace("{amount}", rupees(quoted))}
            </Btn>
            <Btn variant="outline" className="w-full" disabled={cash.isPending} onClick={() => setMode("choose")}>
              {t("captain.common.back")}
            </Btn>
          </div>
        )}

        {mode === "qr" && qr && (
          <div className="mt-3 text-center">
            <p className="text-sm font-semibold text-[#5F6878]">{t("captain.collect.scan").replace("{amount}", rupees(due))}</p>
            <img src={qr} alt="Payment QR" className="mx-auto mt-2 h-60 w-60 rounded-2xl border border-[#E4E9F1]" />
            <p className="mt-2 flex items-center justify-center gap-2 text-sm font-semibold text-[#5F6878]">
              <span className="h-2 w-2 animate-pulse rounded-full bg-[#0A66F0]" /> {t("captain.payment.waiting_payment")}
            </p>
            <Btn variant="outline" className="mt-2 w-full" onClick={() => setMode("choose")}>
              {t("captain.common.back")}
            </Btn>
          </div>
        )}

        {error && (
          <p className="mt-2 text-sm font-medium text-[#B91C1C]" role="alert">
            {error}
          </p>
        )}
      </div>
    </Panel>
  );
}
