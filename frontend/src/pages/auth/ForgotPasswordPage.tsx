import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { motion, useReducedMotion } from "framer-motion";
import { Helmet } from "react-helmet-async";
import { PublicNavbar } from "../../components/layout/PublicNavbar";
import { authApi, otpWidgetApi } from "../../api/auth";
import { CheckCircle2 } from "lucide-react";
import { otpErrorMessage, sendOtpCode, sentVia, widgetVerifyOtp, type BackendChannel, type OtpChannel } from "../../lib/otpWidget";
import { OtpSmsButton } from "../../components/shared/OtpSmsButton";
import { validateIndianMobile } from "../../lib/validators";


export default function ForgotPasswordPage() {
  const shouldReduceMotion = useReducedMotion();

  const [step, setStep] = useState<"request" | "reset" | "done">("request");
  const [identifier, setIdentifier] = useState("");
  const [otp, setOtp] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [channel, setChannel] = useState<OtpChannel | null>(null);
  const [delivered, setDelivered] = useState<BackendChannel | null>(null);
  const [cooldown, setCooldown] = useState(0);
  // Only a typed phone can fall back to the MSG91 widget (SMS) — for an
  // email we don't know (and must not reveal) the number on file.
  const phone = validateIndianMobile(identifier);

  useEffect(() => {
    if (cooldown <= 0) return;
    const t = setTimeout(() => setCooldown((c) => c - 1), 1000);
    return () => clearTimeout(t);
  }, [cooldown]);

  const sendCode = async (order?: OtpChannel[], wanted: BackendChannel = "whatsapp") => {
    if (isLoading) return;
    setError("");
    setIsLoading(true);
    try {
      const sent = await sendOtpCode(
        phone || "",
        (ch) => authApi.forgotPassword(phone || identifier.trim(), ch),
        order ?? (phone ? ["backend", "widget"] : ["backend"]),
        wanted,
      );
      setChannel(sent.channel);
      setDelivered(sent.channel === "widget" ? "sms" : (sent.delivered ?? delivered));
      setCooldown(sent.cooldown);
      setOtp("");
      setStep("reset");
    } catch (err) {
      setError(otpErrorMessage(err));
      setCooldown(0);
    } finally {
      setIsLoading(false);
    }
  };

  const requestOtp = (e: React.FormEvent) => {
    e.preventDefault();
    void sendCode();
  };

  const resetPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isLoading) return;
    setError("");
    setIsLoading(true);
    try {
      if (channel === "widget" && phone) {
        await otpWidgetApi.resetPassword({ access_token: await widgetVerifyOtp(otp.trim()), phone, new_password: newPassword });
      } else {
        await authApi.resetPassword({ identifier: phone || identifier.trim(), otp: otp.trim(), new_password: newPassword });
      }
      setStep("done");
    } catch (err) {
      setError(otpErrorMessage(err));
    } finally {
      setIsLoading(false);
    }
  };

  const sentTo = delivered === "sms" ? "by SMS to" : delivered === "whatsapp" ? "on WhatsApp to" : "to";

  return (
    <motion.main 
      initial={{ opacity: 0, x: shouldReduceMotion ? 0 : -10 }}
      animate={{ opacity: 1, x: 0 }}
      transition={{ duration: 0.35, ease: "easeOut" }}
      className="flex min-h-dvh flex-col bg-[#F6FAFF] text-[#0B1F4B]"
    >
      <Helmet>
        <title>Reset Password | Blussit</title>
        <meta name="robots" content="noindex" />
      </Helmet>
      <PublicNavbar />
      <section className="flex flex-1 items-center justify-center px-4 py-10">
        <div className="w-full max-w-[420px] rounded-[20px] border border-[#DCEBFF] bg-white px-6 py-8 shadow-[0_16px_46px_rgba(20,92,160,0.10)] sm:px-8 sm:py-9">
          <div className="flex w-full flex-col">
            <Link to="/" aria-label="Blussit home" className="mb-6 flex w-full flex-col items-center">
              <img src="/img/blussit-logo-480.webp" alt="BLUSSIT" width={480} height={63} className="h-auto w-[142px] object-contain" />
              <span className="mt-1 text-center text-[11px] font-bold uppercase leading-tight tracking-[0.06em] text-[#0A66F0]">
                Premium Car Wash At Your Doorstep.
              </span>
            </Link>
            {step === "request" && (
              <>
                <div className="mb-6 text-center">
                  <h1 className="text-[26px] font-bold leading-[1.08] tracking-[-0.03em] text-[#0E1A33]">
                    Reset Your Password
                  </h1>
                  <p className="mt-1 text-[13px] leading-5 text-[#747C8A]">
                    Enter your email or phone to receive a reset code.
                  </p>
                </div>
                <form onSubmit={requestOtp}>
                  <label className="block">
                    <span className="mb-1 block text-[12.5px] font-semibold text-[#0E1A33]">
                      Email Or Phone Number
                    </span>
                    <div className="relative">
                      <div className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2">
                        <PersonIcon />
                      </div>
                      <input
                        type="text"
                        value={identifier}
                        onChange={(e) => setIdentifier(e.target.value.toLowerCase())}
                        required
                        autoCapitalize="none"
                        autoCorrect="off"
                        spellCheck={false}
                        placeholder="Enter your email or phone"
                        className="h-[43px] w-full rounded-[9px] border border-[#D8E6F7] bg-white pl-[48px] pr-4 text-[12.5px] text-[#111111] outline-none transition-all placeholder:text-[#9AA1AD] focus:border-[#0A66F0] focus:ring-4 focus:ring-[#0A66F0]/10"
                      />
                    </div>
                  </label>
                  {error && (
                    <div className="mt-2.5 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[11px] font-medium text-red-700">
                      {error}
                    </div>
                  )}
                  <button
                    type="submit"
                    disabled={isLoading}
                    className="group relative mt-4 flex h-[48px] w-full items-center justify-center rounded-[10px] bg-[#0A66F0] cursor-pointer text-[14px] font-bold text-white shadow-[0_8px_20px_rgba(10,102,240,0.18)] transition-all hover:bg-[#0857D0] hover:shadow-[0_10px_24px_rgba(10,102,240,0.23)] disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    <span>{isLoading ? "Sending…" : "Send Reset Code"}</span>
                  </button>
                </form>
              </>
            )}

            {step === "reset" && (
              <>
                <div className="mb-6 text-center">
                  <h1 className="text-[26px] font-bold leading-[1.08] tracking-[-0.03em] text-[#0E1A33]">
                    Enter Reset Code
                  </h1>
                  <p className="mt-1 text-[13px] leading-5 text-[#747C8A]">
                    We sent a 6-digit code {sentTo} {phone ? <span className="font-medium">+91 {phone}</span> : <>the number on file for <span className="font-medium">{identifier}</span></>}.
                  </p>
                  {sentVia(delivered, channel) && (
                    <p className="mt-1 text-[12px] font-medium text-[#737B88]" data-testid="otp-sent-via">{sentVia(delivered, channel)}</p>
                  )}
                  <p className="mt-1 text-[12px] leading-4 text-[#9AA1AD]">No code? Staff accounts are reset by your admin or manager.</p>
                </div>
                <form onSubmit={resetPassword}>
                  <label className="block">
                    <span className="mb-1 block text-[12.5px] font-semibold text-[#0E1A33]">
                      Reset Code
                    </span>
                    <div className="relative">
                      <div className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2">
                        <PersonIcon />
                      </div>
                      <input
                        type="text"
                        inputMode="numeric"
                        autoComplete="one-time-code"
                        value={otp}
                        onChange={(e) => setOtp(e.target.value.replace(/\D/g, "").slice(0, 6))}
                        required
                        placeholder="6-digit code"
                        className="h-[43px] w-full rounded-[9px] border border-[#D8E6F7] bg-white pl-[48px] pr-4 text-[12.5px] text-[#111111] outline-none transition-all placeholder:text-[#9AA1AD] focus:border-[#0A66F0] focus:ring-4 focus:ring-[#0A66F0]/10"
                      />
                    </div>
                  </label>
                  <label className="mt-3 block">
                    <span className="mb-1 block text-[12.5px] font-semibold text-[#0E1A33]">
                      New Password
                    </span>
                    <div className="relative">
                      <div className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2">
                        <LockIcon />
                      </div>
                      <input
                        type={showPassword ? "text" : "password"}
                        value={newPassword}
                        onChange={(e) => setNewPassword(e.target.value)}
                        required
                        placeholder="At least 8 characters"
                        className="h-[43px] w-full rounded-[9px] border border-[#D8E6F7] bg-white pl-[48px] pr-[48px] text-[12.5px] text-[#111111] outline-none transition-all placeholder:text-[#9AA1AD] focus:border-[#0A66F0] focus:ring-4 focus:ring-[#0A66F0]/10"
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword((value) => !value)}
                        className="absolute right-4 top-1/2 -translate-y-1/2 text-[#222] transition-opacity hover:opacity-60"
                      >
                        {showPassword ? <EyeOffIcon /> : <EyeIcon />}
                      </button>
                    </div>
                    {newPassword.length > 0 && newPassword.length < 8 && (
                      <span className="mt-1 block text-[11px] font-medium text-[var(--color-error)]">Enter at least 8 characters.</span>
                    )}
                  </label>
                  {error && (
                    <div className="mt-2.5 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[11px] font-medium text-red-700">
                      {error}
                    </div>
                  )}
                  <div className="mt-3 flex items-center justify-between text-[12px]">
                    {cooldown > 0 ? (
                      <span className="font-medium text-[#737B88]">Resend in {cooldown}s</span>
                    ) : (
                      <button
                        type="button"
                        className="font-semibold text-[#0A66F0] hover:text-[#0857D0] disabled:opacity-50"
                        disabled={isLoading}
                        onClick={() => void sendCode(channel === "widget" ? ["widget", "backend"] : undefined, delivered ?? "whatsapp")}
                      >
                        Resend Code
                      </button>
                    )}
                    <button
                      type="button"
                      className="font-medium text-[#737B88] hover:text-[#111]"
                      disabled={isLoading}
                      onClick={() => {
                        setStep("request");
                        setOtp("");
                        setError("");
                        setChannel(null);
                        setCooldown(0);
                      }}
                    >
                      Change Email / Phone
                    </button>
                  </div>
                  {channel === "backend" && (
                    <div className="mt-2 text-center text-[12px]">
                      <OtpSmsButton cooldown={cooldown} disabled={isLoading} onClick={() => void sendCode(["backend"], "sms")} />
                    </div>
                  )}
                  <button
                    type="submit"
                    disabled={isLoading || otp.length < 6 || newPassword.length < 8}
                    className="group relative mt-4 flex h-[48px] w-full items-center justify-center rounded-[10px] bg-[#0A66F0] cursor-pointer text-[14px] font-bold text-white shadow-[0_8px_20px_rgba(10,102,240,0.18)] transition-all hover:bg-[#0857D0] hover:shadow-[0_10px_24px_rgba(10,102,240,0.23)] disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    <span>{isLoading ? "Resetting…" : "Reset Password"}</span>
                  </button>
                </form>
              </>
            )}

            {step === "done" && (
              <div className="text-center pb-2">
                <CheckCircle2 className="mx-auto mt-2 h-10 w-10 text-[#009A65]" />
                <h1 className="mt-4 text-[24px] font-bold leading-[1.08] tracking-[-0.03em] text-[#0E1A33]">
                  Password Reset
                </h1>
                <p className="mt-2 text-[13px] leading-5 text-[#747C8A]">
                  You can now log in with your new password.
                </p>
                <Link to="/login" className="group relative mt-6 flex h-[48px] w-full items-center justify-center rounded-[10px] bg-[#0A66F0] cursor-pointer text-[14px] font-bold text-white shadow-[0_8px_20px_rgba(10,102,240,0.18)] transition-all hover:bg-[#0857D0] hover:shadow-[0_10px_24px_rgba(10,102,240,0.23)]">
                  <span>Back To Login</span>
                </Link>
              </div>
            )}

            {step !== "done" && (
              <p className="mt-5 text-center text-[12px] text-[#737B88]">
                Remember your password?{" "}
                <Link
                  to="/login"
                  className="-my-2 inline-block py-2 font-semibold text-[#0A66F0] hover:text-[#0857D0]"
                >
                  Log In
                </Link>
              </p>
            )}

          </div>
        </div>
      </section>
    </motion.main>
  );
}

/* =========================================================
   ICONS
========================================================= */

function PersonIcon() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="8" r="3.6" stroke="#111" strokeWidth="1.8" />
      <path
        d="M4.5 20C5.5 15.8 8.4 13.5 12 13.5C15.6 13.5 18.5 15.8 19.5 20"
        stroke="#111"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
    </svg>
  );
}

function LockIcon() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect
        x="5"
        y="10"
        width="14"
        height="11"
        rx="2"
        stroke="#111"
        strokeWidth="1.8"
      />
      <path
        d="M8 10V7C8 4.8 9.8 3 12 3C14.2 3 16 4.8 16 7V10"
        stroke="#111"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
    </svg>
  );
}

function EyeIcon() {
  return (
    <svg width="21" height="21" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M2.5 12C4.5 7.8 7.8 5.5 12 5.5C16.2 5.5 19.5 7.8 21.5 12C19.5 16.2 16.2 18.5 12 18.5C7.8 18.5 4.5 16.2 2.5 12Z"
        stroke="#111"
        strokeWidth="1.8"
      />
      <circle cx="12" cy="12" r="3" stroke="#111" strokeWidth="1.8" />
    </svg>
  );
}

function EyeOffIcon() {
  return (
    <svg width="21" height="21" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M3 3L21 21"
        stroke="#111"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
      <path
        d="M10.6 5.8C11.05 5.7 11.52 5.65 12 5.65C16.2 5.65 19.5 7.9 21.5 12C20.7 13.65 19.65 15.05 18.4 16.1"
        stroke="#111"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
      <path
        d="M6.25 7.3C4.65 8.4 3.4 9.95 2.5 12C4.5 16.1 7.8 18.35 12 18.35C13.25 18.35 14.4 18.15 15.45 17.75"
        stroke="#111"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
    </svg>
  );
}
