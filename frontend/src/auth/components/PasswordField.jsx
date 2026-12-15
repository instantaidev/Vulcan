import { forwardRef, useState } from "react";
import { copy } from "../copy.js";
import { EyeIcon, EyeOffIcon } from "./icons.jsx";
import TextField from "./TextField.jsx";

// Password input with a show/hide toggle (a real button with aria-pressed).
const PasswordField = forwardRef(function PasswordField(props, ref) {
  const [visible, setVisible] = useState(false);
  return (
    <TextField ref={ref} {...props} type={visible ? "text" : "password"} className="field--password">
      <button
        type="button" className="field-toggle" aria-pressed={visible}
        aria-label={visible ? copy.login.hide : copy.login.show}
        onClick={() => setVisible((v) => !v)}
      >
        {visible ? <EyeIcon /> : <EyeOffIcon />}
      </button>
    </TextField>
  );
});

export default PasswordField;
