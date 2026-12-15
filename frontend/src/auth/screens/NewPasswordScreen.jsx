import { useEffect, useRef, useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import AuthLayout from "../AuthLayout.jsx";
import { useAuth } from "../AuthContext.jsx";
import * as authApi from "../authApi.js";
import Banner from "../components/Banner.jsx";
import Button from "../components/Button.jsx";
import PasswordField from "../components/PasswordField.jsx";
import { copy } from "../copy.js";
import useResetFlow from "../useResetFlow.js";

export default function NewPasswordScreen() {
  const { config } = useAuth();
  const flow = useResetFlow();
  const navigate = useNavigate();
  const min = config?.passwordMinLength ?? 12;
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [errors, setErrors] = useState({});
  const [banner, setBanner] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const headingRef = useRef(null);
  const passwordRef = useRef(null);
  const confirmRef = useRef(null);
  const inFlight = useRef(false);

  useEffect(() => { headingRef.current?.focus(); }, []);

  // Unreachable without proving the code: no reset token, no screen.
  if (!flow?.resetToken) return <Navigate to="/login" replace />;

  const submit = async (e) => {
    e.preventDefault();
    if (inFlight.current) return;
    setBanner(null);
    const next = {};
    if (!password) next.password = copy.newPassword.required;
    else if (password.length < min) next.password = copy.newPassword.tooShort(min);
    else if (confirm !== password) next.confirm = copy.newPassword.mismatch;
    setErrors(next);
    if (next.password) { passwordRef.current?.focus(); return; }
    if (next.confirm) { confirmRef.current?.focus(); return; }

    inFlight.current = true;
    setSubmitting(true);
    try {
      await authApi.resetPassword({ resetToken: flow.resetToken, newPassword: password, confirmPassword: confirm });
      navigate("/password-updated", { replace: true });
    } catch (err) {
      if (err.code === "password_policy" || err.code === "password_reused") {
        setErrors({ password: err.message });
        passwordRef.current?.focus();
      } else if (err.code === "password_mismatch") {
        setErrors({ confirm: err.message });
        confirmRef.current?.focus();
      } else if (err.code === "reset_token_invalid") {
        navigate("/login", { replace: true, state: { notice: copy.newPassword.tokenExpired } });
      } else if (err.code === "network" || err.status === 0) {
        setBanner({ variant: "danger", text: copy.newPassword.network });
      } else {
        setBanner({ variant: "danger", text: err.message });
      }
    } finally {
      inFlight.current = false;
      setSubmitting(false);
    }
  };

  return (
    <AuthLayout screen="newpw">
      <div className="auth-main">
      <div className="auth-head">
        <h1 className="auth-title" tabIndex={-1} ref={headingRef}>{copy.newPassword.title}</h1>
        <p className="auth-sub">{copy.newPassword.sub}</p>
      </div>

      <form className="auth-form" noValidate onSubmit={submit}>
        {banner && <Banner variant={banner.variant}>{banner.text}</Banner>}
        <div className="auth-block">
        <div className="auth-fields">
          <PasswordField ref={passwordRef} label={copy.newPassword.passwordLabel} name="new-password"
            autoComplete="new-password" placeholder={copy.newPassword.passwordPlaceholder} value={password}
            error={errors.password} onChange={(e) => setPassword(e.target.value)} />
          <PasswordField ref={confirmRef} label={copy.newPassword.confirmLabel} name="confirm-password"
            autoComplete="new-password" placeholder={copy.newPassword.confirmPlaceholder} value={confirm}
            error={errors.confirm} onChange={(e) => setConfirm(e.target.value)} />
        </div>
        <PasswordRules min={min} password={password} confirm={confirm} email={flow.email} />
        </div>
        <Button loading={submitting}>{copy.newPassword.submit}</Button>
      </form>
      </div>
    </AuthLayout>
  );
}

// The rules the server enforces (app/auth/services/password_policy.py), shown while the user types. Length, email
// and match are checked here as they type; "common" and "reuse" can only be checked by the server on submit.
function PasswordRules({ min, password, confirm, email }) {
  const r = copy.newPassword.rules;
  const local = (email || "").split("@")[0].trim().toLowerCase();
  const rows = [
    { key: "length", text: r.length(min), ok: password.length >= min },
    { key: "email", text: r.email, ok: password.length > 0 && !(local.length >= 3 && password.toLowerCase().includes(local)) },
    { key: "common", text: r.common, ok: null },
    { key: "reuse", text: r.reuse, ok: null },
    { key: "match", text: r.match, ok: confirm.length > 0 && confirm === password },
  ];
  return (
    <div className="auth-rules" aria-live="polite">
      <p className="auth-rules-title">{copy.newPassword.rulesTitle}</p>
      <ul>
        {rows.map(({ key, text, ok }) => (
          <li key={key} className={ok === true ? "is-met" : ""} data-rule={key}>
            <span className="auth-rules-mark" aria-hidden="true">{ok === true ? "✓" : "•"}</span>
            <span>{text}{ok === true && <span className="sr-only"> (done)</span>}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
