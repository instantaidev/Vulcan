import { useEffect, useRef } from "react";
import { useNavigate } from "react-router-dom";
import AuthLayout from "../AuthLayout.jsx";
import Button from "../components/Button.jsx";
import { CheckIcon } from "../components/icons.jsx";
import { copy } from "../copy.js";
import useResetFlow from "../useResetFlow.js";

export default function PasswordUpdatedScreen() {
  const flow = useResetFlow();
  const navigate = useNavigate();
  const headingRef = useRef(null);

  useEffect(() => {
    flow?.clear(); // the email and the reset token are gone as soon as this screen shows
    headingRef.current?.focus();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <AuthLayout screen="updated" centered>
      <div className="success-mark"><CheckIcon /></div>
      <div className="auth-main">
        <div className="auth-head">
          <h1 className="auth-title" tabIndex={-1} ref={headingRef}>{copy.updated.title}</h1>
          <p className="auth-sub">{copy.updated.sub}</p>
        </div>
        <Button type="button" onClick={() => navigate("/login", { replace: true })}>{copy.updated.submit}</Button>
      </div>
    </AuthLayout>
  );
}
