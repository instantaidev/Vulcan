import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import AuthLayout from "../AuthLayout.jsx";
import { useAuth } from "../AuthContext.jsx";
import Banner from "../components/Banner.jsx";
import Button from "../components/Button.jsx";
import Checkbox from "../components/Checkbox.jsx";
import PasswordField from "../components/PasswordField.jsx";
import TextField from "../components/TextField.jsx";
import { copy, mmss } from "../copy.js";
import { safeReturnTo } from "../returnTo.js";
import useResetFlow from "../useResetFlow.js";

export default function LoginScreen() {
  const { config, signIn, sessionExpired } = useAuth();
  const flow = useResetFlow();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const location = useLocation();
  const returnTo = safeReturnTo(params.get("returnTo"));

  // No data source control on this screen (the design has none). /login?dataSource=sap picks another enabled source;
  // anything else, or a source that is not enabled, falls back to the default.
  const wanted = params.get("dataSource");
  const dataSource = (config?.dataSources || []).some((s) => s.id === wanted && s.enabled) ? wanted : (config?.defaultDataSource || "simulated");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [remember, setRemember] = useState(false);
  const [errors, setErrors] = useState({});
  const notice = typeof location.state?.notice === "string" ? location.state.notice : null; // set by the reset flow
  const [banner, setBanner] = useState(notice ? { variant: "info", text: notice } : null); // { variant, text }
  const [submitting, setSubmitting] = useState(false);
  const [lockUntil, setLockUntil] = useState(0);
  const [now, setNow] = useState(Date.now());
  const emailRef = useRef(null);
  const passwordRef = useRef(null);
  const inFlight = useRef(false);

  useEffect(() => { emailRef.current?.focus(); }, []);
  useEffect(() => { flow?.clear(); }, []); // eslint-disable-line react-hooks/exhaustive-deps  (Back to Login lands here)

  const lockLeft = Math.max(0, Math.ceil((lockUntil - now) / 1000));
  useEffect(() => {
    if (!lockUntil) return undefined;
    const t = setInterval(() => {
      const current = Date.now();
      setNow(current);
      if (current >= lockUntil) setLockUntil(0);
    }, 1000);
    return () => clearInterval(t);
  }, [lockUntil]);

  const lock = (seconds) => {
    const until = Date.now() + Math.max(1, seconds) * 1000;
    setNow(Date.now());
    setLockUntil(until);
  };

  const showError = (err) => {
    if (err.status === 429 && err.code !== "too_many_requests") {
      if (err.retryAfter) lock(err.retryAfter); else setBanner({ variant: "danger", text: copy.login.lockedNow });
    } else if (err.status === 401) {
      setBanner({ variant: "danger", text: copy.login.invalid });
    } else if (err.code === "network" || err.status === 0) {
      setBanner({ variant: "danger", text: copy.login.network });
    } else {
      setBanner({ variant: "danger", text: err.message });
    }
  };

  const submit = async (e) => {
    e.preventDefault();
    if (inFlight.current || lockLeft > 0) return;
    const next = {};
    if (!email.trim()) next.email = copy.login.emailRequired;
    if (!password) next.password = copy.login.passwordRequired;
    setErrors(next);
    setBanner(null);
    if (next.email) { emailRef.current?.focus(); return; }
    if (next.password) { passwordRef.current?.focus(); return; }

    inFlight.current = true;
    setSubmitting(true);
    try {
      const profile = await signIn({ email: email.trim(), password, remember, dataSource });
      navigate(returnTo || profile.home, { replace: true });
    } catch (err) {
      showError(err);
      if (err.status === 401 || err.status === 429) { setPassword(""); passwordRef.current?.focus(); }
    } finally {
      inFlight.current = false;
      setSubmitting(false);
    }
  };

  const [mm, ss] = mmss(lockLeft);
  const adminHref = config?.adminContact
    ? `mailto:${config.adminContact}?subject=${encodeURIComponent(copy.login.contactSubject)}` : null;

  return (
    <AuthLayout screen="login">
      <div className="auth-main">
      <div className="auth-head">
        <h1 className="auth-title" tabIndex={-1}>{copy.login.title}</h1>
        <p className="auth-sub">{copy.login.sub}</p>
      </div>

      <form className="auth-form" noValidate onSubmit={submit}>
        {sessionExpired && !banner && lockLeft === 0 && <Banner variant="info">{sessionExpired === "network" ? copy.login.networkOnly : copy.login.sessionExpired}</Banner>}
        {lockLeft > 0 && <Banner role="timer">{copy.login.locked(mm, ss)}</Banner>}
        {banner && lockLeft === 0 && <Banner variant={banner.variant}>{banner.text}</Banner>}

        <div className="auth-block">
        <div className="auth-fields">
          <TextField ref={emailRef} label={copy.login.emailLabel} type="email" name="email" autoComplete="username"
            inputMode="email" placeholder={copy.login.emailPlaceholder} value={email} error={errors.email}
            onChange={(e) => setEmail(e.target.value)} />
          <PasswordField ref={passwordRef} label={copy.login.passwordLabel} name="password" autoComplete="current-password"
            placeholder={copy.login.passwordPlaceholder} value={password} error={errors.password}
            onChange={(e) => setPassword(e.target.value)} />
        </div>

        <div className="auth-row">
          <Checkbox label={copy.login.remember} checked={remember} onChange={setRemember} />
          <Link to="/forgot-password" state={{ email: email.trim() }} className="link-button">{copy.login.forgot}</Link>
        </div>
        </div>

        <Button loading={submitting} disabled={lockLeft > 0}>{copy.login.submit}</Button>
      </form>
      </div>

      <p className="auth-foot">
        {copy.login.noAccount}{" "}
        {adminHref ? <a href={adminHref}>{copy.login.contact}</a> : <span className="auth-foot--link">{copy.login.contact}</span>}
      </p>
    </AuthLayout>
  );
}
