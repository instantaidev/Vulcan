import { useEffect, useRef, useState } from "react";

/**
 * A scroll region for a summary table. On a phone (see phone.css) its first column stays in place while the other
 * columns scroll, and a "Scroll for more →" hint shows when the table is wider than the screen, until the user scrolls it.
 * It keeps the `m-table-wrap` class, so the management table styles still apply.
 */
export default function ScrollTable({ label, className = "", children }) {
  const box = useRef(null);
  const [wide, setWide] = useState(false);
  const [moved, setMoved] = useState(false);
  useEffect(() => {
    const el = box.current;
    if (!el) return undefined;
    const measure = () => setWide(el.scrollWidth > el.clientWidth + 2);
    measure();
    if (typeof ResizeObserver === "undefined") return undefined;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    if (el.firstElementChild) ro.observe(el.firstElementChild);
    return () => ro.disconnect();
  }, []);
  return (
    <div className="st">
      <div ref={box} className={`m-table-wrap st-box ${className}`} role="region" tabIndex={0} aria-label={label ? `${label}, scrollable` : undefined}
        onScroll={(e) => { if (e.currentTarget.scrollLeft > 4) setMoved(true); }}>
        {children}
      </div>
      {wide && !moved && <p className="st-hint" aria-hidden="true">Scroll for more →</p>}
    </div>
  );
}
