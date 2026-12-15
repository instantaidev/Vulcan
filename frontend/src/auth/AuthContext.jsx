import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { setAuthMode, setUnauthorizedHandler } from "../api/client.js";
import * as authApi from "./authApi.js";
import useDemoPersona from "./useDemoPersona.js";

// One context for both modes. `usePersona()` (used by the existing views and the app shell) is the same hook:
//   { personaId, profile, loading, login, logout }
// plus the new fields { ready, authMode, config, authenticated, signIn, sessionExpired, ... }.
const Ctx = createContext(null);
export const PROFILE_REFRESH_MS = 60_000;
export const useAuth = () => useContext(Ctx);
export const usePersona = useAuth;

export function AuthProvider({ children }) {
  const [config, setConfig] = useState(null);
  const [configError, setConfigError] = useState(null);
  const authMode = config?.authMode ?? null;

  const [session, setSession] = useState({ profile: null, checked: false });
  const [sessionExpired, setSessionExpired] = useState(false);
  const demo = useDemoPersona(authMode === "demo");

  const loadConfig = useCallback(() => {
    setConfigError(null);
    authApi.getConfig()
      .then((c) => { setAuthMode(c.authMode); setConfig(c); })
      .catch((e) => setConfigError(e));
  }, []);
  useEffect(() => { loadConfig(); }, [loadConfig]);

  // Local mode: ask the server who we are (the cookie decides).
  useEffect(() => {
    if (authMode !== "local") return undefined;
    let cancelled = false;
    authApi.getSession()
      .then((profile) => { if (!cancelled) setSession({ profile, checked: true }); })
      .catch((err) => {
        if (cancelled) return;
        if (err?.code === "network_not_allowed") setSessionExpired("network");
        setSession({ profile: null, checked: true });
      });
    return () => { cancelled = true; };
  }, [authMode]);

  // Roles live in BigQuery and change without a restart (change move-app-store-to-bigquery): re-read who we are on every page
  // change and once a minute, so a removed view or capability disappears from the sidebar and the controls without a reload.
  const { pathname } = useLocation();
  const signedIn = authMode === "local" && Boolean(session.profile);
  const lastRead = useRef(Date.now());
  const refreshProfile = useCallback(() => {
    lastRead.current = Date.now();
    authApi.getSession()
      .then((profile) => setSession((cur) => (cur.profile && JSON.stringify(cur.profile) === JSON.stringify(profile) ? cur : { profile, checked: true })))
      .catch((err) => {  // a 401 is handled by the unauthorized handler; other errors keep what we have
        if (err?.code === "network_not_allowed") { setSessionExpired("network"); setSession({ profile: null, checked: true }); }
      });
  }, []);
  useEffect(() => {
    if (!signedIn || Date.now() - lastRead.current < 10_000) return;  // not more than once per 10 s on quick navigation
    refreshProfile();
  }, [pathname]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!signedIn) return undefined;
    const timer = setInterval(refreshProfile, PROFILE_REFRESH_MS);
    return () => clearInterval(timer);
  }, [signedIn, refreshProfile]);

  const signOutLocal = useCallback(() => {
    setSession({ profile: null, checked: true });
  }, []);

  // A 401 from any API call while signed in means the session ended.
  useEffect(() => {
    setUnauthorizedHandler((err) => {
      if (authMode === "local") {
        setSessionExpired(err?.code === "network_not_allowed" ? "network" : true);
        signOutLocal();
      } else {
        demo.logout();
      }
      return err;
    });
  }, [authMode, demo.logout, signOutLocal]); // eslint-disable-line react-hooks/exhaustive-deps

  const signIn = useCallback(async (credentials) => {
    const profile = await authApi.login(credentials);
    setSessionExpired(false);
    setSession({ profile, checked: true });
    return profile;
  }, []);

  // The Settings page saved the user's name or designation: show the new profile without signing in again.
  const updateProfile = useCallback((profile) => setSession({ profile, checked: true }), []);

  const logout = useCallback(async () => {
    if (authMode === "local") {
      try { await authApi.logout(); } catch { /* the cookie is cleared or the server is gone: either way we leave */ }
      setSessionExpired(false);
      signOutLocal();
    } else {
      demo.logout();
    }
  }, [authMode, demo.logout, signOutLocal]); // eslint-disable-line react-hooks/exhaustive-deps

  const value = useMemo(() => {
    const local = authMode === "local";
    const profile = local ? session.profile : demo.profile;
    return {
      ready: Boolean(config) && (!local || session.checked),
      configError, retryConfig: loadConfig,
      authMode, config,
      profile,
      personaId: local ? profile?.id ?? null : demo.personaId,
      loading: local ? !session.checked : demo.loading,
      authenticated: Boolean(local ? session.profile : demo.personaId),
      login: demo.login, // demo mode: choose a persona
      signIn, // local mode: email + password
      logout,
      updateProfile,
      sessionExpired, clearSessionExpired: () => setSessionExpired(false),
    };
  }, [authMode, config, configError, loadConfig, session, demo, signIn, logout, updateProfile, sessionExpired]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

/** Guard for the dashboards: no session means the login screen, remembering where the user wanted to go. */
export function RequirePersona({ children }) {
  const { ready, authenticated, authMode, profile, loading, configError, retryConfig } = useAuth();
  const location = useLocation();
  if (configError) {
    return (
      <div className="center-note" role="alert">
        Could not reach the backend. <button className="ghost" onClick={retryConfig}>Try again</button>
      </div>
    );
  }
  if (!ready) return <div className="center-note">Loading…</div>;
  if (!authenticated) {
    const returnTo = authMode === "local" ? `?returnTo=${encodeURIComponent(location.pathname + location.search)}` : "";
    return <Navigate to={`/login${returnTo}`} replace />;
  }
  if (loading || !profile) return <div className="center-note">Loading…</div>;
  return children;
}
