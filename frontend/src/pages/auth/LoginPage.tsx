import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Helmet } from "react-helmet-async";
import { motion, useReducedMotion } from "framer-motion";
import { PublicNavbar } from "../../components/layout/PublicNavbar";
import { OtpInput } from "../../components/ui";
import { useAuth } from "../../context/AuthContext";
import { authApi, guestAuthApi } from "../../api/auth";
import { getErrorMessage, tokenStorage } from "../../lib/api-client";
import { roleHomePath } from "../../lib/roleHome";
import { cleanMobileInput, validateIndianMobile } from "../../lib/validators";
import { otpErrorMessage, sendOtpCode, sentVia, widgetVerifyOtp, type BackendChannel, type OtpChannel } from "../../lib/otpWidget";
import { OtpSmsButton } from "../../components/shared/OtpSmsButton";
import { GoogleSignInButton } from "../../components/shared/GoogleSignInButton";
import type { UserRole } from "../../types";

/**
 * Login (quick-booking model): customers sign in with their phone number
 * and a one-time code — there is no customer password any more, and
 * logging in is optional (only to see bookings/passes; booking itself
 * never needs it). Staff (admin/manager/captain) keep email + password
 * behind the "Staff login" switch.
 */
export default function LoginPage() {
  const { login, refreshUser } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const shouldReduceMotion = useReducedMotion();

  const [staff, setStaff] = useState(false);
  // -- customer (OTP) --
  const [phone, setPhone] = useState("");
  const [otp, setOtp] = useState("");
  const [otpStep, setOtpStep] = useState<"phone" | "code" | "name">("phone");
  // A first visit: the proven code/token is kept while the name is asked.
  const [fullName, setFullName] = useState("");
  const proof = useRef<{ phone: string; otp?: string; access_token?: string } | null>(null);
  const [channel, setChannel] = useState<OtpChannel | null>(null);
  const [delivered, setDelivered] = useState<BackendChannel | null>(null);
  const [cooldown, setCooldown] = useState(0);
  const verifying = useRef(false);
  // -- staff (password) --
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);

  const [error, setError] = useState("");
  const [isLoading, setIsLoading] = useState(false);

  useEffect(() => {
    setError("");
  }, [staff, otpStep]);

  useEffect(() => {
    if (cooldown <= 0) return;
    const t = setTimeout(() => setCooldown((c) => c - 1), 1000);
    return () => clearTimeout(t);
  }, [cooldown]);

  const routeState = location.state as { from?: { pathname?: string; search?: string; hash?: string }; notice?: string | null } | null;
  // Why the last session ended, when the server said (e.g. a suspended
  // account) — instead of a silent bounce to this page.
  const sessionNotice = routeState?.notice || "";

  const landAfterLogin = (role: UserRole) => {
    // Honor the deep-link ProtectedRoute captured (state.from) — but only
    // for the customer portal; staff always land on their own home. The
    // query and hash ride along (e.g. /app/book?repeat=…).
    const from = routeState?.from;
    const target = from?.pathname ? `${from.pathname}${from.search || ""}${from.hash || ""}` : "";
    navigate(target && role === "customer" ? target : roleHomePath(role), { replace: true });
  };

  // order: the first send tries the backend first — its answer doubles as
  // the account check (no account / staff number stop right there) and it
  // costs nothing when WhatsApp can't reach the number, so the MSG91 widget
  // (SMS) takes over at once. Resend retries whichever channel delivered.
  const sendCode = async (e?: React.FormEvent, order: OtpChannel[] = ["backend", "widget"], wanted: BackendChannel = "whatsapp") => {
    e?.preventDefault();
    if (isLoading) return;
    const normalized = validateIndianMobile(phone);
    if (!normalized) {
      setError("Enter a valid 10-digit mobile number.");
      return;
    }
    setError("");
    setIsLoading(true);
    try {
      const sent = await sendOtpCode(normalized, (ch) => authApi.requestOtp(normalized, ch), order, wanted);
      setChannel(sent.channel);
      setDelivered(sent.channel === "widget" ? "sms" : (sent.delivered ?? delivered));
      setCooldown(sent.cooldown);
      setOtp("");
      setOtpStep("code");
    } catch (err) {
      const message = otpErrorMessage(err);
      setError(message);
      setCooldown(0);
    } finally {
      setIsLoading(false);
    }
  };

  const verifyCode = async (code = otp) => {
    const clean = code.trim();
    if (clean.length < 6 || verifying.current) return;
    verifying.current = true;
    const normalized = validateIndianMobile(phone) || phone.trim();
    setError("");
    setIsLoading(true);
    try {
      const payload = channel === "widget" ? { phone: normalized, access_token: await widgetVerifyOtp(clean) } : { phone: normalized, otp: clean };
      const result = await guestAuthApi.otpLogin(payload);
      if ("needs_name" in result) {
        // Code is right but there's no account yet — ask the name next.
        proof.current = payload;
        setOtpStep("name");
        return;
      }
      tokenStorage.set(result.access_token, result.refresh_token);
      const user = await refreshUser();
      landAfterLogin(user?.role || result.user.role);
    } catch (err) {
      setError(otpErrorMessage(err));
      setOtp("");
    } finally {
      verifying.current = false;
      setIsLoading(false);
    }
  };

  const createAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    const name = fullName.trim().replace(/\s+/g, " ");
    if (name.length < 2) {
      setError("Enter your name.");
      return;
    }
    if (!proof.current || isLoading) return;
    setError("");
    setIsLoading(true);
    try {
      const result = await guestAuthApi.otpLogin({ ...proof.current, full_name: name });
      if ("needs_name" in result) throw new Error("Please try again.");
      tokenStorage.set(result.access_token, result.refresh_token);
      const user = await refreshUser();
      landAfterLogin(user?.role || result.user.role);
    } catch (err) {
      setError(otpErrorMessage(err));
    } finally {
      setIsLoading(false);
    }
  };

  const changeNumber = () => {
    proof.current = null;
    setFullName("");
    setOtpStep("phone");
    setOtp("");
    setChannel(null);
    setDelivered(null);
    setCooldown(0);
  };

  const staffSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setIsLoading(true);
    try {
      const user = await login(identifier.trim().toLowerCase(), password);
      landAfterLogin(user.role);
    } catch (err) {
      const message = getErrorMessage(err);
      setError(/invalid credentials/i.test(message) ? "Incorrect email/phone or password" : message);
    } finally {
      setIsLoading(false);
    }
  };

  const inputClass =
    "h-[44px] w-full rounded-[9px] border border-[#D8E6F7] bg-white px-4 text-[13px] text-[#111111] outline-none transition-all placeholder:text-[#9AA1AD] focus:border-[#1677FF] focus:ring-4 focus:ring-[#1677FF]/10";
  const ctaClass =
    "group relative mt-4 flex h-[48px] w-full items-center justify-center rounded-[10px] bg-[#1677FF] cursor-pointer text-[14px] font-bold text-white shadow-[0_8px_20px_rgba(22,119,255,0.18)] transition-all hover:bg-[#1268E8] disabled:cursor-not-allowed disabled:opacity-60";

  return (
    <motion.main
      initial={{ opacity: 0, y: shouldReduceMotion ? 0 : 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.35, ease: "easeOut" }}
      className="flex min-h-dvh flex-col bg-[#F6FAFF] text-[#0B1F4B]"
    >
      <Helmet>
        <title>Log In | Blussit</title>
      </Helmet>
      <PublicNavbar />

      <section className="flex flex-1 items-center justify-center px-4 py-10">
        <div className="w-full max-w-[420px] rounded-[20px] border border-[#DCEBFF] bg-white px-6 py-8 shadow-[0_16px_46px_rgba(20,92,160,0.10)] sm:px-8 sm:py-9">
          <Link to="/" aria-label="Blussit home" className="mb-6 flex w-full flex-col items-center">
            <img src="/img/blussit-logo-480.webp" alt="BLUSSIT" width={480} height={63} className="h-auto w-[142px] object-contain" />
            <span className="mt-1 text-center text-[11px] font-bold uppercase leading-tight tracking-[0.06em] text-[#0A66F0]">
              Premium Car Wash At Your Doorstep.
            </span>
          </Link>
          {sessionNotice && (
            <p role="status" className="mb-5 rounded-lg border border-[#DCEBFF] bg-[#F4F8FF] px-3 py-2 text-center text-[12.5px] font-medium text-[#0E1A33]">
              {sessionNotice}
            </p>
          )}

          {!staff ? (
            <>
              <div className="mb-6 text-center">
                <h1 className="text-[26px] font-bold leading-[1.08] tracking-[-0.03em] text-[#0B1F4B]">
                  {otpStep === "phone" ? "Welcome Back!" : otpStep === "name" ? "Almost There!" : "Enter Your Code"}
                </h1>
                <p className="mt-1 text-[13px] leading-5 text-[#747C8A]">
                  {otpStep === "phone"
                    ? "Log in with your mobile number to see your bookings and passes."
                    : otpStep === "name"
                      ? "Your number is verified. Tell us your name to finish creating your account."
                      : `We sent a 6-digit code to +91 ${phone}${delivered === "sms" ? " by SMS" : delivered === "whatsapp" ? " on WhatsApp" : ""}.`}
                </p>
              </div>

              {otpStep === "phone" ? (
                <form onSubmit={sendCode}>
                  <label className="block">
                    <span className="mb-1 block text-[12.5px] font-semibold text-[#0B1F4B]">Mobile Number</span>
                    <input
                      type="tel"
                      inputMode="numeric"
                      value={phone}
                      onChange={(e) => setPhone(cleanMobileInput(e.target.value))}
                      required
                      autoComplete="tel"
                      placeholder="10-digit mobile number"
                      className={inputClass}
                    />
                  </label>
                  {error && <div className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[11px] font-medium text-red-700">{error}</div>}
                  <button type="submit" disabled={isLoading} className={ctaClass}>
                    <span>{isLoading ? "Sending Code…" : "Send Code"}</span>
                    {!isLoading && <span className="absolute right-5 text-[18px] font-normal transition-transform duration-200 group-hover:translate-x-1">→</span>}
                  </button>
                </form>
              ) : otpStep === "name" ? (
                <form onSubmit={createAccount}>
                  <label className="block">
                    <span className="mb-1 block text-[12.5px] font-semibold text-[#0B1F4B]">Your Name</span>
                    <input
                      type="text"
                      value={fullName}
                      onChange={(e) => setFullName(e.target.value)}
                      required
                      autoFocus
                      maxLength={100}
                      autoComplete="name"
                      placeholder="Full name"
                      className={inputClass}
                    />
                  </label>
                  {error && <div className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[11px] font-medium text-red-700">{error}</div>}
                  <button type="submit" disabled={isLoading} className={ctaClass}>
                    <span>{isLoading ? "Creating Account…" : "Continue"}</span>
                  </button>
                  <button type="button" className="mt-3 block w-full text-center text-[12px] font-medium text-[#737B88] hover:text-[#111]" onClick={changeNumber} disabled={isLoading}>
                    Change Number
                  </button>
                </form>
              ) : (
                <div>
                  <OtpInput value={otp} onChange={setOtp} autoFocus disabled={isLoading} onComplete={(code) => void verifyCode(code)} />
                  {error && <div className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[11px] font-medium text-red-700">{error}</div>}
                  <button type="button" disabled={isLoading || otp.trim().length < 6} onClick={() => void verifyCode()} className={ctaClass}>
                    <span>{isLoading ? "Verifying…" : "Log In"}</span>
                  </button>
                  {sentVia(delivered, channel) && (
                    <p className="mt-2 text-center text-[12px] font-medium text-[#737B88]" data-testid="otp-sent-via">
                      {sentVia(delivered, channel)}
                    </p>
                  )}
                  <div className="mt-3 flex items-center justify-between text-[12px]">
                    {cooldown > 0 ? (
                      <span className="font-medium text-[#737B88]">Resend in {cooldown}s</span>
                    ) : (
                      <span className="flex items-center gap-3">
                        <button
                          type="button"
                          className="font-semibold text-[#1677FF] hover:text-[#0F5FD1] disabled:opacity-50"
                          onClick={() => void sendCode(undefined, channel === "widget" ? ["widget", "backend"] : ["backend", "widget"], delivered ?? "whatsapp")}
                          disabled={isLoading}
                        >
                          Resend Code
                        </button>
                      </span>
                    )}
                    <button type="button" className="font-medium text-[#737B88] hover:text-[#111]" onClick={changeNumber} disabled={isLoading}>
                      Change Number
                    </button>
                  </div>
                  {channel === "backend" && (
                    <div className="mt-2 text-center text-[12px]">
                      <OtpSmsButton cooldown={cooldown} disabled={isLoading} onClick={() => void sendCode(undefined, ["backend", "widget"], "sms")} />
                    </div>
                  )}
                </div>
              )}

              <div className="mt-3">
                <GoogleSignInButton />
              </div>

              <p className="mt-4 text-center text-[12px] text-[#737B88]">
                New here? No sign-up needed —{" "}
                <Link to="/book" className="-my-2 inline-block py-2 font-semibold text-[#1677FF] hover:text-[#0F5FD1]">
                  just book a wash
                </Link>{" "}
                and your account is created for you.
              </p>
              <p className="mt-2 text-center text-[11px] text-[#9AA1AD]">
                <button type="button" onClick={() => setStaff(true)} className="-my-2 px-2 py-2 underline underline-offset-2 hover:text-[#1677FF]">
                  Staff Login
                </button>
              </p>
            </>
          ) : (
            <>
              <div className="mb-6 text-center">
                <h1 className="text-[26px] font-bold leading-[1.08] tracking-[-0.03em] text-[#0B1F4B]">Staff Login</h1>
                <p className="mt-1 text-[13px] leading-5 text-[#747C8A]">Admin, manager and captain accounts.</p>
              </div>
              <form onSubmit={staffSubmit}>
                <label className="block">
                  <span className="mb-1 block text-[12.5px] font-semibold text-[#0B1F4B]">Email Or Phone</span>
                  <input type="text" value={identifier} onChange={(e) => setIdentifier(e.target.value.toLowerCase())} required autoComplete="username" autoCapitalize="none" autoCorrect="off" spellCheck={false} placeholder="Enter email or phone number" className={inputClass} />
                </label>
                <label className="mt-3 block">
                  <span className="mb-1 block text-[12.5px] font-semibold text-[#0B1F4B]">Password</span>
                  <div className="relative">
                    <input
                      type={showPassword ? "text" : "password"}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      required
                      autoComplete="current-password"
                      placeholder="Enter your password"
                      className={`${inputClass} pr-[70px]`}
                    />
                    <button type="button" onClick={() => setShowPassword((v) => !v)} className="absolute right-3 top-1/2 -translate-y-1/2 text-[11px] font-semibold text-[#4A5057]">
                      {showPassword ? "Hide" : "Show"}
                    </button>
                  </div>
                </label>
                <div className="mt-3 text-right">
                  <Link to="/forgot-password" className="text-[12.5px] font-semibold text-[#1677FF] transition-colors hover:text-[#0F5FD1]">
                    Forgot Password?
                  </Link>
                </div>
                {error && <div className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[11px] font-medium text-red-700">{error}</div>}
                <button type="submit" disabled={isLoading} className={ctaClass}>
                  <span>{isLoading ? "Logging In…" : "Login"}</span>
                </button>
              </form>
              <p className="mt-4 text-center text-[11px] text-[#9AA1AD]">
                <button type="button" onClick={() => setStaff(false)} className="-my-2 px-2 py-2 underline underline-offset-2 hover:text-[#1677FF]">
                  Customer Login (OTP)
                </button>
              </p>
            </>
          )}
        </div>
      </section>
    </motion.main>
  );
}
