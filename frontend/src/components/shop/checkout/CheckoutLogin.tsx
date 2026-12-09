import { useEffect, useRef, useState } from "react";
import { ArrowRight, Smartphone } from "lucide-react";
import { OtpInput } from "../../ui";
import { OtpSmsButton } from "../../shared/OtpSmsButton";
import { useAuth } from "../../../context/AuthContext";
import { authApi, guestAuthApi } from "../../../api/auth";
import { tokenStorage } from "../../../lib/api-client";
import { cleanMobileInput, validateIndianMobile } from "../../../lib/validators";
import { otpErrorMessage, sendOtpCode, sentVia, widgetVerifyOtp, type BackendChannel, type OtpChannel } from "../../../lib/otpWidget";
import { MUTED, NAVY, RULE } from "../tokens";

const input = "h-12 w-full rounded-xl border bg-white px-4 text-[16px] outline-none transition-shadow placeholder:text-[#94A3B8] focus:shadow-[0_0_0_3px_rgba(184,144,43,0.25)]";

/**
 * Step 1 of checkout, in place: mobile number, then the 6-digit code, then (first visit only) the name.
 * Same proof the Log In page uses (WhatsApp/SMS code, or the SMS widget), so there is one login system - it just
 * happens inside the checkout instead of sending the customer away.
 */
export function CheckoutLogin({ onDone }: { onDone: () => void }) {
  const { refreshUser } = useAuth();
  const [phone, setPhone] = useState("");
  const [otp, setOtp] = useState("");
  const [step, setStep] = useState<"phone" | "code" | "name">("phone");
  const [name, setName] = useState("");
  const proof = useRef<{ phone: string; otp?: string; access_token?: string } | null>(null);
  const [channel, setChannel] = useState<OtpChannel | null>(null);
  const [delivered, setDelivered] = useState<BackendChannel | null>(null);
  const [cooldown, setCooldown] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const verifying = useRef(false);

  useEffect(() => {
    if (cooldown <= 0) return;
    const t = setTimeout(() => setCooldown((c) => c - 1), 1000);
    return () => clearTimeout(t);
  }, [cooldown]);

  const send = async (e?: React.FormEvent, order: OtpChannel[] = ["backend", "widget"], wanted: BackendChannel = "whatsapp") => {
    e?.preventDefault();
    if (busy) return;
    const n = validateIndianMobile(phone);
    if (!n) return setError("Enter a valid 10-digit mobile number.");
    setError("");
    setBusy(true);
    try {
      const sent = await sendOtpCode(n, (ch) => authApi.requestOtp(n, ch), order, wanted);
      setChannel(sent.channel);
      setDelivered(sent.channel === "widget" ? "sms" : (sent.delivered ?? delivered));
      setCooldown(sent.cooldown);
      setOtp("");
      setStep("code");
    } catch (err) {
      setError(otpErrorMessage(err));
      setCooldown(0);
    } finally {
      setBusy(false);
    }
  };

  const finish = async (access: string, refresh: string) => {
    tokenStorage.set(access, refresh);
    await refreshUser();
    onDone();
  };

  const verify = async (code = otp) => {
    const clean = code.trim();
    if (clean.length < 6 || verifying.current) return;
    verifying.current = true;
    const n = validateIndianMobile(phone) || phone.trim();
    setError("");
    setBusy(true);
    try {
      const payload = channel === "widget" ? { phone: n, access_token: await widgetVerifyOtp(clean) } : { phone: n, otp: clean };
      const r = await guestAuthApi.otpLogin(payload);
      if ("needs_name" in r) {
        proof.current = payload;
        setStep("name");
        return;
      }
      await finish(r.access_token, r.refresh_token);
    } catch (err) {
      setError(otpErrorMessage(err));
      setOtp("");
    } finally {
      verifying.current = false;
      setBusy(false);
    }
  };

  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    const full = name.trim().replace(/\s+/g, " ");
    if (full.length < 2) return setError("Enter your name.");
    if (!proof.current || busy) return;
    setError("");
    setBusy(true);
    try {
      const r = await guestAuthApi.otpLogin({ ...proof.current, full_name: full });
      if ("needs_name" in r) throw new Error("Please try again.");
      await finish(r.access_token, r.refresh_token);
    } catch (err) {
      setError(otpErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const change = () => {
    proof.current = null;
    setName("");
    setStep("phone");
    setOtp("");
    setChannel(null);
    setDelivered(null);
    setCooldown(0);
    setError("");
  };
  const cta = "mt-4 flex h-12 w-full items-center justify-center gap-2 rounded-xl btn-gold text-[15px] font-bold disabled:opacity-60";
  const via = sentVia(delivered, channel);

  return (
    <section aria-label="Login" className="rounded-[20px] border bg-white p-5 md:p-6" style={{ borderColor: RULE }}>
      <h2 className="flex items-center gap-2 text-[20px] font-semibold" style={{ color: NAVY }}>
        <Smartphone className="h-5 w-5" aria-hidden="true" />
        {step === "phone" ? "Login Or Sign Up" : step === "code" ? "Enter The Code" : "Almost There"}
      </h2>
      <p className="mt-1 text-[13.5px]" style={{ color: MUTED }}>
        {step === "phone" ? "Use your mobile number. No password needed." : step === "code" ? `We sent a 6-digit code to +91 ${phone}.` : "Tell us your name to create your account."}
      </p>

      {step === "phone" && (
        <form onSubmit={(e) => void send(e)} className="mt-4">
          <div className="flex items-center gap-2">
            <span className="flex h-12 items-center rounded-xl border bg-gray-50 px-3 text-[15px] font-semibold" style={{ borderColor: RULE }}>+91</span>
            <input value={phone} onChange={(e) => setPhone(cleanMobileInput(e.target.value))} inputMode="numeric" autoComplete="tel-national" autoFocus placeholder="Mobile number" aria-label="Mobile number" className={input} style={{ borderColor: RULE }} />
          </div>
          {error && <p className="mt-3 rounded-lg bg-[#FEF3F2] px-3 py-2 text-[13px] text-[#B42318]" role="alert">{error}</p>}
          <button type="submit" disabled={busy} className={cta} style={{ color: NAVY }}>{busy ? "Sending Code" : "Continue"}<ArrowRight className="h-4 w-4" aria-hidden="true" /></button>
          <p className="mt-3 text-center text-[12px]" style={{ color: MUTED }}>By continuing you agree to our <a href="/terms" className="underline">Terms</a> and <a href="/privacy-policy" className="underline">Privacy Policy</a>.</p>
        </form>
      )}

      {step === "code" && (
        <div className="mt-4">
          <OtpInput value={otp} onChange={setOtp} autoFocus disabled={busy} onComplete={(c) => void verify(c)} />
          {error && <p className="mt-3 rounded-lg bg-[#FEF3F2] px-3 py-2 text-[13px] text-[#B42318]" role="alert">{error}</p>}
          <button type="button" disabled={busy || otp.trim().length < 6} onClick={() => void verify()} className={cta} style={{ color: NAVY }}>{busy ? "Verifying" : "Verify And Continue"}</button>
          {via && <p className="mt-2 text-center text-[12px]" style={{ color: MUTED }}>{via}</p>}
          <div className="mt-3 flex items-center justify-between text-[13px]">
            {cooldown > 0 ? <span style={{ color: MUTED }}>Resend in {cooldown}s</span> : <button type="button" className="font-semibold underline underline-offset-4" style={{ color: NAVY }} disabled={busy} onClick={() => void send(undefined, channel === "widget" ? ["widget", "backend"] : ["backend", "widget"], delivered ?? "whatsapp")}>Resend Code</button>}
            <button type="button" className="font-semibold underline underline-offset-4" style={{ color: MUTED }} onClick={change} disabled={busy}>Change Number</button>
          </div>
          {channel === "backend" && <div className="mt-2 text-center text-[12px]"><OtpSmsButton cooldown={cooldown} disabled={busy} onClick={() => void send(undefined, ["backend", "widget"], "sms")} /></div>}
        </div>
      )}

      {step === "name" && (
        <form onSubmit={create} className="mt-4">
          <input value={name} onChange={(e) => setName(e.target.value)} autoFocus maxLength={100} autoComplete="name" placeholder="Full name" aria-label="Full name" className={input} style={{ borderColor: RULE }} />
          {error && <p className="mt-3 rounded-lg bg-[#FEF3F2] px-3 py-2 text-[13px] text-[#B42318]" role="alert">{error}</p>}
          <button type="submit" disabled={busy} className={cta} style={{ color: NAVY }}>{busy ? "Creating Account" : "Create Account And Continue"}</button>
          <button type="button" onClick={change} disabled={busy} className="mt-3 block w-full text-center text-[13px] font-semibold" style={{ color: MUTED }}>Change Number</button>
        </form>
      )}
    </section>
  );
}
