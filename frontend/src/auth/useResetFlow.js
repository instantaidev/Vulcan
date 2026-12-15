import { createContext, createElement, useCallback, useContext, useMemo, useState } from "react";

// State of the forgot-password flow. In memory only: never in the URL, localStorage or sessionStorage,
// so a page refresh in the middle returns to the login screen.
const Ctx = createContext(null);

const EMPTY = { email: "", resendAt: 0, delivery: "email", resetToken: "" };

export function ResetFlowProvider({ children }) {
  const [flow, setFlow] = useState(EMPTY);

  const start = useCallback((email, { resendSeconds = 30, delivery = "email" } = {}) => {
    setFlow({ email, resendAt: Date.now() + resendSeconds * 1000, delivery, resetToken: "" });
  }, []);
  const restartCountdown = useCallback((seconds) => {
    setFlow((f) => ({ ...f, resendAt: Date.now() + seconds * 1000 }));
  }, []);
  const setToken = useCallback((resetToken) => setFlow((f) => ({ ...f, resetToken })), []);
  const clear = useCallback(() => setFlow(EMPTY), []);

  const value = useMemo(() => ({ ...flow, start, restartCountdown, setToken, clear }),
    [flow, start, restartCountdown, setToken, clear]);
  return createElement(Ctx.Provider, { value }, children);
}

export default function useResetFlow() {
  return useContext(Ctx);
}
