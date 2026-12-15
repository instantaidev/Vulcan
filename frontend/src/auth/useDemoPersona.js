import { useCallback, useEffect, useState } from "react";
import { api, getPersonaId, setPersonaId } from "../api/client.js";

// The previous simulated login (AUTH_MODE=demo): the chosen persona id lives in sessionStorage and is sent as X-Persona.
export default function useDemoPersona(enabled) {
  const [personaId, setId] = useState(getPersonaId);
  const [profile, setProfile] = useState(null);
  const [loading, setLoading] = useState(Boolean(getPersonaId()));

  const logout = useCallback(() => {
    setPersonaId(null);
    setId(null);
    setProfile(null);
    setLoading(false);
  }, []);

  const login = useCallback((id) => {
    setPersonaId(id);
    setId(id);
    setLoading(true);
  }, []);

  useEffect(() => {
    if (!enabled || !personaId) return undefined;
    let cancelled = false;
    setLoading(true);
    api("/api/me")
      .then((p) => { if (!cancelled) { setProfile(p); setLoading(false); } })
      .catch(() => { if (!cancelled) logout(); });
    return () => { cancelled = true; };
  }, [enabled, personaId, logout]);

  return { personaId, profile, loading: enabled && loading, login, logout };
}
