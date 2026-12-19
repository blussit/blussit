import { useEffect, useRef, useState } from "react";
import { useAuth } from "../../context/AuthContext";
import { authApi, guestAuthApi } from "../../api/auth";
import { tokenStorage } from "../../lib/api-client";
import { otpErrorMessage, sendOtpCode, sentVia, widgetVerifyOtp, type BackendChannel, type OtpChannel } from "../../lib/otpWidget";
import { OtpSmsButton } from "../shared/OtpSmsButton";
import { Modal, OtpInput, Spinner } from "../ui";

/**
 * The visitor's login inside the plan checkout: the SAME code the Log In page
 * uses (POST /auth/otp-login — WhatsApp / SMS code or the SMS widget), asked
 * for the number they just typed. A new number becomes an account with the
 * name from the form; an existing customer is simply signed in (the typed
 * name is ignored by the server). Staff and business numbers are refused
 * there. On success the session is live and `onLoggedIn` carries on to pay —
 * nothing the visitor filled in is touched.
 */
export function PlanLoginModal({
  open,
  phone,
  name,
  onClose,
  onEditNumber,
  onLoggedIn,
}: {
  open: boolean;
  /** 10-digit mobile, already validated. */
  phone: string;
  /** The name typed in the form — used only when the number has no account yet. */
  name: string;
  onClose: () => void;
  onEditNumber: () => void;
  onLoggedIn: () => void;
}) {
  const { refreshUser } = useAuth();
  const [otp, setOtp] = useState("");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [cooldown, setCooldown] = useState(0);
  const [channel, setChannel] = useState<OtpChannel | null>(null);
  const [delivered, setDelivered] = useState<BackendChannel | null>(null);
  // Refs, not state: a pasted code fires onComplete and a tap can land in the same tick.
  const sendingRef = useRef(false);
  const verifyingRef = useRef(false);
  const handledOpen = useRef(false);
  const lastSentPhone = useRef<string | null>(null);

  const send = async (order?: OtpChannel[], wanted: BackendChannel = "whatsapp") => {
    if (sendingRef.current) return;
    sendingRef.current = true;
    setSending(true);
    setError("");
    setOtp("");
    try {
      const sent = await sendOtpCode(phone, (ch) => authApi.requestOtp(phone, ch), order, wanted);
      setChannel(sent.channel);
      if (sent.delivered) setDelivered(sent.delivered);
      else if (sent.channel === "widget") setDelivered(null);
      setCooldown(sent.cooldown);
      lastSentPhone.current = phone;
    } catch (err) {
      setError(otpErrorMessage(err));
      setCooldown(0); // nothing went out — let them retry now
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  };

  useEffect(() => {
    if (!open) {
      handledOpen.current = false;
      return;
    }
    if (handledOpen.current) return;
    handledOpen.current = true;
    // Closed and reopened moments after a send: that code is still coming.
    if (lastSentPhone.current === phone && cooldown > 0) {
      setError("");
      return;
    }
    void send();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, phone]);

  useEffect(() => {
    if (cooldown <= 0) return;
    const t = setTimeout(() => setCooldown((c) => c - 1), 1000);
    return () => clearTimeout(t);
  }, [cooldown]);

  const verify = async (code: string) => {
    const clean = code.trim();
    if (clean.length < 6 || verifyingRef.current || sendingRef.current) return;
    verifyingRef.current = true;
    setVerifying(true);
    setError("");
    try {
      const proof = channel === "widget" ? { access_token: await widgetVerifyOtp(clean) } : { otp: clean };
      const result = await guestAuthApi.otpLogin({ phone, ...proof, full_name: name });
      if ("needs_name" in result) throw new Error("Please enter your name and try again.");
      tokenStorage.set(result.access_token, result.refresh_token);
      await refreshUser();
      setOtp("");
      onLoggedIn();
    } catch (err) {
      setError(otpErrorMessage(err));
      setOtp("");
    } finally {
      verifyingRef.current = false;
      setVerifying(false);
    }
  };

  const resendOrder: OtpChannel[] | undefined = channel ? [channel, channel === "widget" ? "backend" : "widget"] : undefined;
  const via = sentVia(delivered, channel);

  return (
    <Modal open={open} onClose={onClose} title="Verify Your Mobile" maxWidth="max-w-sm">
      <div className="space-y-4">
        <p className="text-sm text-gray-600">
          {sending ? "Sending a code to " : "Enter the 6-digit code sent to "}
          <span className="font-semibold text-[#0E1A33]">+91 {phone}</span>
        </p>
        {!sending && channel && via && (
          <p className="-mt-2 text-xs font-medium text-[var(--color-text-secondary)]" data-testid="otp-sent-via">
            {via}
          </p>
        )}

        <OtpInput value={otp} onChange={setOtp} autoFocus disabled={verifying} onComplete={(code) => void verify(code)} />
        {error && (
          <p role="alert" className="text-sm text-[var(--color-error)]">
            {error}
          </p>
        )}

        <button
          type="button"
          className="flex h-[50px] w-full items-center justify-center gap-2 rounded-[14px] btn-gold font-display text-[15px] font-bold text-[#0E1A33] transition disabled:cursor-not-allowed disabled:opacity-60"
          disabled={otp.length < 6 || sending || verifying}
          onClick={() => void verify(otp)}
          data-testid="plan-otp-verify"
        >
          {verifying && <Spinner className="h-4 w-4 text-[#0E1A33]" />}
          Verify &amp; Pay
        </button>

        <div className="flex items-center justify-between text-xs text-[var(--color-text-secondary)]">
          <button type="button" className="font-semibold text-[#0A66F0] hover:underline" onClick={onEditNumber} disabled={verifying}>
            Edit Number
          </button>
          {cooldown > 0 ? (
            <span>Resend in {cooldown}s</span>
          ) : (
            <button type="button" className="font-semibold text-[#0A66F0] hover:underline disabled:opacity-50" disabled={sending || verifying} onClick={() => void send(resendOrder, delivered ?? "whatsapp")}>
              Resend Code
            </button>
          )}
        </div>
        {channel === "backend" && (
          <div className="text-center text-xs">
            <OtpSmsButton cooldown={cooldown} disabled={sending || verifying} onClick={() => void send(["backend", "widget"], "sms")} />
          </div>
        )}
      </div>
    </Modal>
  );
}
