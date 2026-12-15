import "@fontsource-variable/inter";
import "./auth.css";
import hero from "../assets/auth/login-hero.jpg";
import logo from "../assets/auth/login-logo.png";
import { copy } from "./copy.js";

// The shared two-panel layout of the auth screens: hero left, form right. Below 900 px the hero is a logo bar.
// `screen` picks the design's per-page values (logo position, form top offset, heading gap): login | forgot | otp |
// newpw | updated. `centered` centres the heading block, as the OTP and Password Updated designs do.
export default function AuthLayout({ children, screen = "forgot", centered = false }) {
  return (
    <div className={`auth auth--${screen}`}>
      <a className="auth-skip" href="#auth-form">{copy.skipLink}</a>
      <div className="auth-hero" style={{ "--auth-hero-image": `url(${hero})` }}>
        <div className="auth-hero-shade" aria-hidden="true" />
        <img className="auth-logo" src={logo} alt={copy.hero.logoAlt} width="272" height="128" />
        <div className="auth-hero-text">
          <p className="auth-hero-title">{copy.hero.title}</p>
          <p className="auth-hero-sub">{copy.hero.sub}</p>
        </div>
      </div>
      <main className="auth-panel" id="auth-form">
        <div className={`auth-column${centered ? " auth-column--center" : ""}`}>{children}</div>
      </main>
    </div>
  );
}
