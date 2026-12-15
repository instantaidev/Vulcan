import { useEffect, useRef, useState } from "react";
import { sleep, useAgentRegistry } from "./AgentRegistry.jsx";

const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

// Shows where the assistant is acting: a pointer glides to the element, clicks, and the element flashes.
export default function GhostCursor() {
  const registry = useAgentRegistry();
  const [pos, setPos] = useState(null);
  const [clicks, setClicks] = useState(0);
  const [visible, setVisible] = useState(false);
  const hideTimer = useRef(null);
  const lastPos = useRef({ x: window.innerWidth - 80, y: window.innerHeight - 80 });

  useEffect(() => {
    const flash = (el) => {
      el.classList.add("agent-flash");
      setTimeout(() => el.classList.remove("agent-flash"), 1400);
    };

    const clickOn = async (el, { click = true } = {}) => {
      let rect = el.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) return; // hidden element: nothing to show
      const offscreen = rect.top < 60 || rect.bottom > window.innerHeight - 20;
      if (offscreen) {
        el.scrollIntoView({ block: "center", behavior: reducedMotion() ? "auto" : "smooth" });
        await sleep(reducedMotion() ? 0 : 450);
        rect = el.getBoundingClientRect();
      }
      const x = Math.min(Math.max(rect.left + Math.min(rect.width / 2, 90), 8), window.innerWidth - 24);
      const y = Math.min(Math.max(rect.top + rect.height / 2, 8), window.innerHeight - 24);

      if (reducedMotion()) { // no movement: just highlight
        flash(el);
        return;
      }
      clearTimeout(hideTimer.current);
      setVisible(true);
      setPos(lastPos.current); // start where we last were, then glide
      await sleep(30);
      setPos({ x, y });
      lastPos.current = { x, y };
      await sleep(450);
      if (click) { setClicks((c) => c + 1); await sleep(220); }
      flash(el);
      hideTimer.current = setTimeout(() => setVisible(false), 1600);
    };

    registry.setCursor({ clickOn, flash });
    return () => { registry.setCursor(null); clearTimeout(hideTimer.current); };
  }, [registry]);

  if (!visible || !pos) return null;
  return (
    <div className="ghost-cursor" style={{ transform: `translate(${pos.x}px, ${pos.y}px)` }} aria-hidden="true">
      <svg width="22" height="22" viewBox="0 0 24 24"><path d="M4 2l16 9-7 2-3 7z" fill="#7c3aed" stroke="#fff" strokeWidth="1.5" strokeLinejoin="round" /></svg>
      {clicks > 0 && <span key={clicks} className="ghost-ripple" />}
    </div>
  );
}
