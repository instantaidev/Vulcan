import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import AuthLayout from "../AuthLayout.jsx";
import { useAuth } from "../AuthContext.jsx";
import * as authApi from "../authApi.js";
import Banner from "../components/Banner.jsx";
import Button from "../components/Button.jsx";
import TextField from "../components/TextField.jsx";
import { copy } from "../copy.js";
import useResetFlow from "../useResetFlow.js";

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

// "Forgot your Password ?": asks for the work email and sends the code. The email typed on Login arrives in
// `location.state` (never in the URL). An unknown account looks exactly like a known one.
export default function ForgotPasswordScreen() {
  const { config } = useAuth();
  const flow = useResetFlow();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState(typeof location.state?.email === "string" ? location.state.email : "");
  const [error, setError] = useState("");
  const [banner, setBanner] = useState(null); // { variant, text }
  const [busy, setBusy] = useState(false);
  const emailRef = useRef(null);
  const inFlight = useRef(false);

  useEffect(() => { emailRef.current?.focus(); }, []);

  const delivery = config?.otpChannel === "whatsapp" ? "whatsapp" : "email";

  const submit = async (e) => {
    e.preventDefault();
    if (inFlight.current) return;
    setBanner(null);
    const address = email.trim();
    if (!EMAIL_RE.test(address)) {
      setError(copy.forgot.emailRequired);
      emailRef.current?.focus();
      return;
    }
    setError("");
    inFlight.current = true;
    setBusy(true);
    try {
      const res = await authApi.forgot(address);
      flow.start(address, { resendSeconds: res?.resendSeconds ?? config?.resendSeconds ?? 30, delivery });
      navigate("/forgot-password/verify");
    } catch (err) {
      if (err.code === "too_many_requests" && err.status === 429) {
        // Asked a moment ago: the code from before is still valid. Same screen, same countdown.
        flow.start(address, { resendSeconds: err.retryAfter ?? config?.resendSeconds ?? 30, delivery });
        navigate("/forgot-password/verify");
      } else if (err.code === "network" || err.status === 0) {
        setBanner({ variant: "danger", text: copy.forgot.network });
      } else {
        setBanner({ variant: "danger", text: err.message });
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  return (
    <AuthLayout screen="forgot">
      <div className="auth-main">
        <div className="auth-head">
          <h1 className="auth-title" tabIndex={-1}>{copy.forgot.title}</h1>
          <p className="auth-sub">{copy.forgot.sub}</p>
        </div>

        <form className="auth-form" noValidate onSubmit={submit}>
          {banner && <Banner variant={banner.variant}>{banner.text}</Banner>}
          <div className="auth-block">
            <TextField ref={emailRef} label={copy.forgot.emailLabel} type="email" name="email" autoComplete="username"
              inputMode="email" placeholder={copy.forgot.emailPlaceholder} value={email} error={error}
              onChange={(e) => setEmail(e.target.value)} />
          </div>
          <Button loading={busy}>{copy.forgot.submit}</Button>
        </form>
      </div>

      <p className="auth-back">
        Back to <Link to="/login" aria-label={copy.forgot.back}>Login</Link>
      </p>
    </AuthLayout>
  );
}
