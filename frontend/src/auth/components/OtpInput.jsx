import { useEffect, useRef } from "react";
import { copy } from "../copy.js";

// Six single-digit boxes. Digits only, auto-advance, Backspace moves back, arrows move, paste fills all boxes.
// `value` is the code typed so far (a string of up to `length` digits); `onChange` receives the new string.
export default function OtpInput({ length = 6, value, onChange, invalid = false, disabled = false, focusSignal = 0 }) {
  const refs = useRef([]);
  const focusAt = (i) => {
    const el = refs.current[Math.max(0, Math.min(length - 1, i))];
    if (el) { el.focus(); el.select?.(); }
  };

  useEffect(() => { if (focusSignal) focusAt(0); }, [focusSignal]); // eslint-disable-line react-hooks/exhaustive-deps

  const digits = Array.from({ length }, (_, i) => value[i] || "");
  const commit = (next) => onChange(next.join("").slice(0, length));

  const onInput = (i, e) => {
    const typed = e.target.value.replace(/\D/g, "");
    if (!typed) return;
    if (typed.length > 1) { fill(i, typed); return; } // autofill delivered several digits at once
    const next = [...digits];
    next[i] = typed;
    commit(next);
    if (i < length - 1) focusAt(i + 1);
  };

  const fill = (start, text) => {
    const clean = text.replace(/\D/g, "");
    if (!clean) return;
    const next = [...digits];
    for (let k = 0; k < clean.length && start + k < length; k += 1) next[start + k] = clean[k];
    commit(next);
    focusAt(Math.min(start + clean.length, length - 1));
  };

  const onKeyDown = (i, e) => {
    if (e.key === "Backspace") {
      e.preventDefault();
      const next = [...digits];
      if (next[i]) { next[i] = ""; commit(next); } else if (i > 0) { next[i - 1] = ""; commit(next); focusAt(i - 1); }
    } else if (e.key === "ArrowLeft") { e.preventDefault(); focusAt(i - 1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); focusAt(i + 1); }
    else if (e.key.length === 1 && !/\d/.test(e.key) && !e.ctrlKey && !e.metaKey) e.preventDefault(); // digits only
  };

  const onPaste = (i, e) => {
    e.preventDefault();
    fill(i, e.clipboardData.getData("text"));
  };

  return (
    <div className={`otp${invalid ? " otp--invalid" : ""}`} role="group" aria-label={copy.otp.label}>
      {digits.map((d, i) => (
        <input
          key={i} ref={(el) => { refs.current[i] = el; }} className="otp-box" type="text" inputMode="numeric"
          pattern="[0-9]*" maxLength={i === 0 ? length : 1} value={d} disabled={disabled}
          autoComplete={i === 0 ? "one-time-code" : "off"} aria-label={copy.otp.digit(i + 1, length)}
          aria-invalid={invalid ? "true" : undefined}
          onChange={(e) => onInput(i, e)} onKeyDown={(e) => onKeyDown(i, e)} onPaste={(e) => onPaste(i, e)}
          onFocus={(e) => e.target.select()}
        />
      ))}
    </div>
  );
}
