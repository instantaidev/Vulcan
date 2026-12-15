import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import Sheet from "../../shell/Sheet.jsx";
import useIsPhone from "../../shell/useIsPhone.js";

/** A filter's pop-up, drawn above the table (not clipped by its scroll box) and kept next to its column: under the
 * button when there is room, above it otherwise, scrolling inside when the window is short. Closes on a click outside
 * or Escape. Rendered into the page's `.emp` root so it keeps the Employee styles. */
export function FilterPopover({ anchor, onClose, className, label, children }) {
  const phone = useIsPhone();
  const pop = useRef(null);
  const [pos, setPos] = useState({ top: -9999, left: -9999, maxHeight: undefined });
  const place = () => {
    const a = anchor.current, p = pop.current;
    if (phone || !a || !p) return;
    const r = a.getBoundingClientRect();
    const gap = 4, margin = 8, vw = window.innerWidth, vh = window.innerHeight;
    const w = p.offsetWidth, h = p.scrollHeight;
    const left = Math.max(margin, Math.min(r.right - w, vw - w - margin));
    const below = vh - r.bottom - gap - margin, above = r.top - gap - margin;
    let top, maxHeight;
    if (h <= below || below >= above) { top = r.bottom + gap; maxHeight = below; }
    else { maxHeight = above; top = Math.max(margin, r.top - gap - Math.min(h, above)); }
    const next = { top: Math.round(top), left: Math.round(left), maxHeight: Math.round(Math.max(120, maxHeight)) };
    setPos((cur) => (cur.top === next.top && cur.left === next.left && cur.maxHeight === next.maxHeight ? cur : next));
  };
  useLayoutEffect(place);  // after every render: the week list can grow when a month is picked
  useEffect(() => {
    if (phone) return undefined;  // on a phone the picker is a bottom sheet with its own close handling
    const outside = (e) => {
      if (pop.current?.contains(e.target) || anchor.current?.contains(e.target)) return;
      onClose();
    };
    const esc = (e) => { if (e.key === "Escape") onClose(); };
    const move = () => place();
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", esc);
    window.addEventListener("resize", move);
    window.addEventListener("scroll", move, true);
    return () => {
      document.removeEventListener("mousedown", outside);
      document.removeEventListener("keydown", esc);
      window.removeEventListener("resize", move);
      window.removeEventListener("scroll", move, true);
    };
  });
  const root = anchor.current?.closest(".emp") ?? document.body;
  if (phone) return <Sheet title={label} onClose={onClose} anchor={anchor} className={`sheet--picker ${className ?? ""}`}>{children}</Sheet>;
  return createPortal(
    <div ref={pop} className={`e-ym-pop ${className ?? ""}`} role="dialog" aria-label={label}
      style={{ position: "fixed", top: pos.top, left: pos.left, maxHeight: pos.maxHeight }}>
      {children}
    </div>,
    root,
  );
}

