// Calls to /api/auth/*. Errors are ApiError instances with `status`, `code`, `retryAfter` and `data`.
import { api } from "../api/client.js";

const post = (path, body) => api(path, { method: "POST", body, auth: true });

export const getConfig = () => api("/api/auth/config", { auth: true });
export const getSession = () => api("/api/auth/session", { auth: true });
export const login = ({ email, password, remember, dataSource }) =>
  post("/api/auth/login", { email, password, remember: Boolean(remember), ...(dataSource ? { dataSource } : {}) });
export const logout = () => post("/api/auth/logout");
export const saveProfile = (body) => api("/api/me/profile", { method: "PUT", body, auth: true });
export const getPreferences = () => api("/api/me/preferences", { auth: true });
export const savePreferences = (body) => api("/api/me/preferences", { method: "PUT", body, auth: true });
export const forgot = (email) => post("/api/auth/password/forgot", { email });
export const resend = (email) => post("/api/auth/password/otp/resend", { email });
export const verify = (email, code) => post("/api/auth/password/otp/verify", { email, code });
export const resetPassword = ({ resetToken, newPassword, confirmPassword }) =>
  post("/api/auth/password/reset", { resetToken, newPassword, confirmPassword });
