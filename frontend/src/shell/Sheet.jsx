import { useCallback, useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import useFocusTrap from "./useFocusTrap.js";

/**
 * A bottom sheet for phones: a scrim and a panel fixed to the bottom of the screen (at most 85% of its height, scrolling
 * inside). Focus moves in and is trapped; Escape, the scrim and the Close button call `onClose`. It renders into the
 * closest `.emp` root (so it keeps the portal styles) or the body.
 */
export default function Sheet({ title, onClose, children, footer, anchor, className = "" }) {
  const ref = useRef(null);
  // The focus trap restarts when its close callback changes; keep that callback stable, or every re-render of the page
  // (each keystroke in a filter) would move focus back to the first field of the sheet.
  const latest = useRef(onClose);
  latest.current = onClose;
  const close = useCallback(() => latest.current?.(), []);
  useFocusTrap(ref, true, close);
  useEffect(() => {
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { document.body.style.overflow = prev; };
  }, []);
  const root = anchor?.current?.closest?.(".emp") ?? document.querySelector(".emp") ?? document.body;
  return createPortal(
    <>
      <div className="sheet-scrim" onClick={onClose} aria-hidden="true" />
      <div ref={ref} className={`sheet ${className}`} role="dialog" aria-modal="true" aria-label={title}>
        <span className="sheet-grip" aria-hidden="true" />
        <div className="sheet-head">
          <h2>{title}</h2>
          <button type="button" className="sheet-close" onClick={onClose} aria-label="Close">×</button>
        </div>
        <div className="sheet-body">{children}</div>
        {footer && <div className="sheet-foot">{footer}</div>}
      </div>
    </>,
    root,
  );
}
