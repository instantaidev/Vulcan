import { useEffect, useRef, useState } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import AuthLayout from "../AuthLayout.jsx";
import { useAuth } from "../AuthContext.jsx";
import * as authApi from "../authApi.js";
import Banner from "../components/Banner.jsx";
import Button from "../components/Button.jsx";
import OtpInput from "../components/OtpInput.jsx";
import { copy, mmss, otpInstruction } from "../copy.js";
import useResetFlow from "../useResetFlow.js";

export default function OtpScreen() {
  const { config } = useAuth();
  const flow = useResetFlow();
  const navigate = useNavigate();
  const length = config?.otpLength ?? 6;
  const resendSeconds = config?.resendSeconds ?? 30;

  const [code, setCode] = useState("");
  const [banner, setBanner] = useState(null); // { variant, text }
  const [invalid, setInvalid] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [resending, setResending] = useState(false);
  const [announce, setAnnounce] = useState("");
  const [focusSignal, setFocusSignal] = useState(0);
  const [now, setNow] = useState(Date.now());
  const headingRef = useRef(null);
  const inFlight = useRef(false);

  useEffect(() => { headingRef.current?.focus(); }, []);
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);

  if (!flow?.email) return <Navigate to="/login" replace />;

  const left = Math.max(0, Math.ceil((flow.resendAt - now) / 1000));
  const [mm, ss] = mmss(left);

  const failure = (err) => {
    if (err.code === "otp_invalid") {
      const n = err.data?.attemptsLeft;
      setBanner({ variant: "danger", text: typeof n === "number" ? copy.otp.invalid(n) : copy.otp.invalidNoCount });
    } else if (err.code === "otp_expired") setBanner({ variant: "danger", text: copy.otp.expired });
    else if (err.code === "otp_locked") setBanner({ variant: "danger", text: copy.otp.locked });
    else if (err.code === "network" || err.status === 0) setBanner({ variant: "danger", text: copy.otp.network });
    else setBanner({ variant: "danger", text: err.message });
  };

  const verify = async (e) => {
    e.preventDefault();
    if (inFlight.current) return;
    if (code.length !== length) {
      setInvalid(true);
      setBanner({ variant: "danger", text: copy.otp.incomplete });
      return;
    }
    inFlight.current = true;
    setSubmitting(true);
    setBanner(null);
    setInvalid(false);
    try {
      const { resetToken } = await authApi.verify(flow.email, code);
      flow.setToken(resetToken);
      navigate("/reset-password", { replace: true });
    } catch (err) {
      failure(err);
      setInvalid(true);
      setCode("");
      setFocusSignal((n) => n + 1);
    } finally {
      inFlight.current = false;
      setSubmitting(false);
    }
  };

  const resend = async () => {
    if (resending || left > 0) return;
    setResending(true);
    setBanner(null);
    try {
      const res = await authApi.resend(flow.email);
      flow.restartCountdown(res?.resendSeconds ?? resendSeconds);
      setNow(Date.now());
      setCode("");
      setInvalid(false);
      setAnnounce(copy.otp.resent);
      setFocusSignal((n) => n + 1);
    } catch (err) {
      if (err.status === 429) {
        flow.restartCountdown(err.retryAfter ?? resendSeconds);
        setNow(Date.now());
        setBanner({ variant: "info", text: err.retryAfter && err.retryAfter > 120 ? copy.otp.limited : copy.otp.cooldown });
      } else failure(err);
    } finally {
      setResending(false);
    }
  };

  const back = () => flow.clear();

  return (
    <AuthLayout screen="otp" centered>
      <div className="auth-main">
      <div className="auth-head">
        <h1 className="auth-title" tabIndex={-1} ref={headingRef}>{copy.otp.title}</h1>
        <p className="auth-sub">{otpInstruction(flow.delivery)}</p>
      </div>

      <form className="auth-form" noValidate onSubmit={verify}>
        {banner && <Banner variant={banner.variant}>{banner.text}</Banner>}
        <div className="auth-block">
        <div className="otp-group">
          <span className="otp-label" id="otp-label">{copy.otp.label}</span>
          <OtpInput length={length} value={code} onChange={(v) => { setCode(v); if (invalid) setInvalid(false); }}
            invalid={invalid} disabled={submitting} focusSignal={focusSignal} />
        </div>
        <p className="otp-resend">
          {left > 0 ? copy.otp.resendIn(mm, ss) : (
            <button type="button" className="link-button" onClick={resend} disabled={resending}>{copy.otp.resend}</button>
          )}
        </p>
        </div>
        <Button loading={submitting} disabled={code.length !== length}>{copy.otp.submit}</Button>
      </form>
      </div>

      <p className="auth-back">
        Back to <Link to="/login" onClick={back} aria-label={copy.otp.back}>Login</Link>
      </p>
      <p className="sr-only" role="status" aria-live="polite">{announce}</p>
    </AuthLayout>
  );
}
