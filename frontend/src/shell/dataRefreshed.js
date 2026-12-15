import { useEffect, useRef } from "react";

// "The SAP data was refreshed" (9 Dec 2026): the Refresh from SAP button raises it when a refresh it watched finishes;
// every page's data loader and the planning context reload quietly, so nobody has to refresh the browser.
export const DATA_REFRESHED = "vulcan:data-refreshed";

export function announceDataRefreshed() {
  window.dispatchEvent(new Event(DATA_REFRESHED));
}

/** Calls `onRefreshed` whenever fresh SAP data was announced (the latest callback, without re-subscribing). */
export function useOnDataRefreshed(onRefreshed) {
  const cb = useRef(onRefreshed);
  cb.current = onRefreshed;
  useEffect(() => {
    const handler = () => cb.current?.();
    window.addEventListener(DATA_REFRESHED, handler);
    return () => window.removeEventListener(DATA_REFRESHED, handler);
  }, []);
}
