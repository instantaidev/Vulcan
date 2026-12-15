import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "../../auth/AuthContext.jsx";
import * as authApi from "../../auth/authApi.js";
import { svg } from "../assets.js";
import { EmpHead } from "../EmployeeShell.jsx";
import { monthYearOf } from "../format.js";

// Settings: profile banner, Profile Update, Security, Notifications, Need Help and Logout (design: Settings page).
// Live: name and designation, change password (through the OTP reset flow), the three notification switches, support, logout.
// Drawn but inert: phone number (not stored), Two-Factor Authentication and Active Sessions ("Coming soon").
const icon = (name) => svg("settings", name);
const DESIGNATIONS = ["Planner", "Senior Planner", "Planning Manager", "Production Planner"];
const PREFS = [
  { key: "emailNotifications", icon: "mail1", title: "Email Notifications", text: "Receive updates via email." },
  { key: "dashboardAlerts", icon: "bell2", title: "Dashboard Alerts", text: "Get notified about important changes." },
  { key: "marketingUpdates", icon: "bell2", title: "Marketing Updates", text: "Receive product and feature updates." },
];

function Switch({ on, onChange, label, disabled, coming }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={disabled} className={`e-switch${on ? " is-on" : ""}`} onClick={() => onChange?.(!on)}>
      <i />{coming && <span className="sr-only"> Coming soon</span>}
    </button>
  );
}

export default function SettingsPage() {
  const { profile, authMode, config, updateProfile, logout } = useAuth();
  const navigate = useNavigate();
  const live = authMode === "local";
  const [name, setName] = useState(profile.fullName || profile.name || "");
  const [designation, setDesignation] = useState(profile.designation || "");
  const [saving, setSaving] = useState(false);
  const [note, setNote] = useState(null); // { ok, text }
  const [prefs, setPrefs] = useState(null);
  const [prefError, setPrefError] = useState("");
  const person = profile.fullName || profile.name;

  useEffect(() => {
    if (!live) return undefined;
    let cancelled = false;
    authApi.getPreferences().then((p) => { if (!cancelled) setPrefs(p); }).catch(() => { if (!cancelled) setPrefError("Could not load your notification settings."); });
    return () => { cancelled = true; };
  }, [live]);

  const save = async (e) => {
    e.preventDefault();
    if (!live || saving) return;
    if (!name.trim()) { setNote({ ok: false, text: "Enter your name." }); return; }
    setSaving(true); setNote(null);
    try {
      updateProfile(await authApi.saveProfile({ fullName: name, designation }));
      setNote({ ok: true, text: "Profile saved." });
    } catch (err) {
      setNote({ ok: false, text: err.message || "Could not save your profile." });
    } finally { setSaving(false); }
  };

  const toggle = async (key, value) => {
    const before = prefs;
    setPrefs({ ...prefs, [key]: value }); setPrefError("");
    try { setPrefs(await authApi.savePreferences({ [key]: value })); } catch { setPrefs(before); setPrefError("Could not save that setting. Try again."); }
  };

  const signOut = async () => { await logout(); navigate("/login"); };
  const support = config?.adminContact ? `mailto:${config.adminContact}?subject=${encodeURIComponent("Support request")}` : null;

  return (
    <>
      <EmpHead title="Settings" description="Manage your profile, preferences and account settings." icon={icon("settings2")} />
      <section className="e-profile" aria-label="Your profile">
        <img className="e-wave e-wave--a" src={icon("banner-wave0")} alt="" /><img className="e-wave e-wave--b" src={icon("banner-wave1")} alt="" />
        <div className="e-avatar-back"><span className="e-avatar-big" aria-hidden="true">{(person[0] || "?").toUpperCase()}</span>
          <span className="e-photo" aria-hidden="true"><img src={icon("camera0")} alt="" /></span></div>
        <div className="e-identity">
          <h2>{person}</h2>
          <p className="e-mail"><img src={icon("mail0")} alt="" />{profile.email}</p>
          <span className="e-role"><img src={icon("briefcase-business0")} alt="" />{profile.designation || profile.role}</span>
        </div>
        <span className="e-id-divider" aria-hidden="true" />
        <div className="e-meta">
          <div><span className="e-meta-icon"><img src={icon("building-20")} alt="" /></span><p>{profile.organisation}</p></div>
          <div><span className="e-meta-icon"><img src={icon("map-pin0")} alt="" /></span><p>{profile.location || "Not set"}</p></div>
          <div><span className="e-meta-icon"><img src={icon("calendar-days1")} alt="" /></span><p>Member Since <br />{monthYearOf(profile.memberSince)}</p></div>
        </div>
      </section>

      <div className="e-panels">
        <div className="e-row e-account">
          <form className="e-box e-update" onSubmit={save} aria-label="Profile Update">
            <div className="e-box-head"><span className="e-circle"><img src={icon("user-round0")} alt="" /></span><h2>Profile Update</h2></div>
            <div className="e-fields">
              <label className="e-field-label" htmlFor="e-name">Full Name</label>
              <input id="e-name" className="e-field" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />
              <label className="e-field-label" htmlFor="e-email">Email Address</label>
              <input id="e-email" className="e-field is-muted" value={profile.email || ""} readOnly />
              <label className="e-field-label" htmlFor="e-phone">Phone Number</label>
              <input id="e-phone" className="e-field is-muted" value="" placeholder="Not stored yet" disabled />
              <label className="e-field-label" htmlFor="e-desig">Designation</label>
              <span className="e-field-wrap">
                <input id="e-desig" className="e-field" list="e-designations" value={designation} maxLength={80} placeholder={profile.role} onChange={(e) => setDesignation(e.target.value)} />
                <datalist id="e-designations">{DESIGNATIONS.map((d) => <option key={d} value={d} />)}</datalist>
                <img className="e-field-chev" src={icon("chevron-down1")} alt="" />
              </span>
            </div>
            <button type="submit" className="e-save" disabled={!live || saving}><img src={icon("save0")} alt="" /> {saving ? "Saving…" : "Save Changes"}</button>
            {note && <p className={`e-note ${note.ok ? "is-ok" : "is-err"}`} role={note.ok ? "status" : "alert"}>{note.text}</p>}
            {!live && <p className="e-note">Sign in with an account to change your profile.</p>}
          </form>

          <section className="e-box e-security" aria-label="Security">
            <div className="e-box-head e-box-head--pad"><span className="e-circle"><img src={icon("shield-check0")} alt="" /></span><h2>Security</h2></div>
            {live ? (
              <Link to="/forgot-password" state={{ email: profile.email }} className="e-option">
                <span className="e-ocircle"><img src={icon("lock-keyhole0")} alt="" /></span>
                <span className="e-ocopy"><b>Change Password</b><small>Update your password regularly for security.</small></span>
                <img className="e-chev" src={icon("chevron-right0")} alt="" />
              </Link>
            ) : (
              <div className="e-option is-off" aria-disabled="true"><span className="e-ocircle"><img src={icon("lock-keyhole0")} alt="" /></span>
                <span className="e-ocopy"><b>Change Password</b><small>Update your password regularly for security.</small></span></div>
            )}
            <div className="e-option is-soon" aria-disabled="true">
              <span className="e-ocircle e-ocircle--green"><img src={icon("shield-check1")} alt="" /></span>
              <span className="e-ocopy"><b>Two-Factor Authentication</b><small>Add an extra layer of security.</small></span>
              <span className="e-soon">Coming soon</span>
              <Switch on={false} label="Two-Factor Authentication" disabled coming />
            </div>
            <div className="e-option e-option--last is-soon" aria-disabled="true">
              <span className="e-ocircle"><img src={icon("log-out0")} alt="" /></span>
              <span className="e-ocopy"><b>Active Sessions</b><small>Manage your active devices.</small></span>
              <span className="e-soon">Coming soon</span>
              <img className="e-chev" src={icon("chevron-right0")} alt="" />
            </div>
          </section>
        </div>

        <div className="e-row e-lower">
          <section className="e-box e-notify" aria-label="Notifications">
            <div className="e-box-head e-box-head--sm"><span className="e-circle e-circle--sm"><img src={icon("bell1")} alt="" /></span><h2>Notifications</h2></div>
            {PREFS.map((p) => (
              <div className="e-pref" key={p.key}>
                <span className="e-pcircle"><img src={icon(p.icon)} alt="" /></span>
                <span className="e-pcopy"><b>{p.title}</b><small>{p.text}</small></span>
                <Switch on={prefs ? prefs[p.key] : false} label={p.title} disabled={!live || !prefs} onChange={(v) => toggle(p.key, v)} />
              </div>
            ))}
            {prefError && <p className="e-note is-err" role="alert">{prefError}</p>}
          </section>
          <div className="e-help">
            <section className="e-support" aria-label="Need Help?">
              <span className="e-support-icon"><img src={icon("headset0")} alt="" /></span>
              <div><h2>Need Help?</h2><p>Our support team is here to help you.</p></div>
              {support ? <a className="e-contact" href={support}>Contact Support <img src={icon("chevron-right2")} alt="" /></a>
                : <span className="e-contact is-off" aria-disabled="true">Contact Support <img src={icon("chevron-right2")} alt="" /></span>}
            </section>
            <button type="button" className="e-logout" onClick={signOut}><img src={icon("log-out1")} alt="" /> Logout</button>
          </div>
        </div>
      </div>
    </>
  );
}
