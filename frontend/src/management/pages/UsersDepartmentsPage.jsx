import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client.js";
import { useAuth } from "../../auth/AuthContext.jsx";
import { Card, Drawer, MultiSelect, PageState, Pill } from "../components.jsx";
import Icon from "../icons.jsx";
import CardList from "../../shell/CardList.jsx";
import ScrollTable from "../../shell/ScrollTable.jsx";
import { MgmtHead } from "../ManagementShell.jsx";
import { FilterBody, FilterHead, TableExport, TableTools, useTableFilters } from "../tableFilters.jsx";

// Settings > Users & Departments (design D8 of management-layout-v2). Every visit reads the BigQuery member table.
// Management can add a user, change departments, role and name, switch a user off or on, and remove a user (7 Dec 2026).
const BASE = "/api/management/members";
const ROLE_LABEL = { planner: "Planner", admin: "Admin", management: "Management" };
function UsersTable({ rows, labelOf, onEdit }) {
  const columns = useMemo(() => [
    { id: "name", label: "Name", rowHeader: true, cell: (m) => <><div>{m.name}{m.isYou && <small> (you)</small>}</div><small>{m.email}</small></> },
    { id: "email", label: "Email" },
    { id: "role", label: "Role", get: (m) => ROLE_LABEL[m.role] ?? m.role },
    { id: "departments", label: "Departments", get: (m) => m.departments.map((d) => labelOf(d.department)).join(", "),
      cell: (m) => m.departments.map((d) => <span key={d.department} className={`m-chip${d.active ? "" : " is-off"}`}>{labelOf(d.department)}</span>) },
    { id: "status", label: "Status", get: (m) => (m.active ? "Active" : "Inactive"),
      cell: (m) => <><Pill tone={m.active ? "green" : "slate"}>{m.active ? "Active" : "Inactive"}</Pill>{m.managedOutside && <small className="m-outside">Managed outside the directory</small>}</> },
    { id: "updatedAt", label: "Last changed", text: (m) => (m.updatedAt ? new Date(m.updatedAt).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : ""), cell: (m) => <><div>{when(m.updatedAt)}</div><small>{m.updatedBy ?? "—"}</small></> },
    { id: "actions", label: <span className="sr-only">Actions</span>, sort: false, filter: false, export: false,
      cell: (m) => <button type="button" className="m-link" disabled={m.managedOutside} aria-label={`Edit ${m.name}`} onClick={() => onEdit(m)}>Edit</button> },
  ], [labelOf, onEdit]);
  const tf = useTableFilters(rows, columns, { column: "name", dir: "asc" }, undefined, { id: "users" });
  return (
    <>
      <div className="m-card-tools"><TableTools t={tf} noun="users" /><TableExport t={tf} title="Users" /></div>
      <ScrollTable label="Users">
        <table className="m-table">
          <FilterHead t={tf} />
          <FilterBody t={tf} rowKey={(m) => m.email} empty="No users yet." />
        </table>
      </ScrollTable>
    </>
  );
}

const when = (iso) => (iso ? new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "—");
const same = (a, b) => a.length === b.length && a.every((x) => b.includes(x));

function Field({ id, label, error, children, hint }) {
  return (
    <div className="m-field">
      <label htmlFor={id}>{label}</label>
      {children}
      {hint && <small className="m-hint">{hint}</small>}
      {error && <p className="m-error" role="alert">{error}</p>}
    </div>
  );
}

/** Add (member = null) or edit one member. Saves, then hands the saved member to onSaved; Remove user hands the
 * answer to onRemoved. */
function MemberForm({ member, data, onClose, onSaved, onRemoved }) {
  const adding = !member;
  const deptOptions = data.departments.map((d) => ({ value: d.id, label: d.label }));
  const [form, setForm] = useState(() => ({
    email: member?.email ?? "", name: member?.name ?? "", role: member?.role ?? "planner",
    departments: member?.activeDepartments.filter((d) => d !== "ALL") ?? [], active: member?.active ?? true,
  }));
  const [version, setVersion] = useState(member?.version ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null); // { message, field }
  const [conflict, setConflict] = useState(null); // the member as it is now
  const [confirm, setConfirm] = useState(null); // the sentence to confirm before saving
  const [removing, setRemoving] = useState(false); // the Remove user confirmation is open
  const set = (patch) => { setForm((f) => ({ ...f, ...patch })); setError(null); };
  const label = (id) => data.departments.find((d) => d.id === id)?.label ?? id;

  const removed = adding ? [] : member.activeDepartments.filter((d) => d !== "ALL" && !form.departments.includes(d));
  const deactivating = !adding && member.active && !form.active;

  const send = async () => {
    setSaving(true); setError(null); setConfirm(null);
    try {
      const body = { name: form.name, role: form.role, departments: form.departments };
      const out = adding
        ? await api(BASE, { method: "POST", body: { email: form.email, ...body } })
        : await api(`${BASE}/${encodeURIComponent(member.email)}`, { method: "PATCH", body: { expectedVersion: version, ...body, active: form.active } });
      onSaved(out);
    } catch (e) {
      const detail = e.data?.detail;
      if (e.status === 409 && detail?.current) { setConflict(detail.current); setError({ message: e.message }); }
      else setError({ message: e.message || "Could not save.", field: detail?.field });
    } finally { setSaving(false); }
  };
  // Remove user (client, 7 Dec 2026): the user leaves the member table and is signed out; they can be added again later
  const remove = async () => {
    setSaving(true); setError(null);
    try {
      const out = await api(`${BASE}/${encodeURIComponent(member.email)}?expectedVersion=${encodeURIComponent(version)}`, { method: "DELETE" });
      onRemoved(out, member);
    } catch (e) {
      const detail = e.data?.detail;
      setRemoving(false);
      if (e.status === 409 && detail?.current) setConflict(detail.current);
      setError({ message: e.message || "Could not remove this user." });
    } finally { setSaving(false); }
  };
  const submit = (e) => {
    e.preventDefault();
    if (saving) return;
    const parts = [];
    if (removed.length) parts.push(`${form.name || member.name} will stop seeing ${removed.map(label).join(", ")} straight away.`);
    if (deactivating) parts.push(`${form.name || member.name} will be switched off and signed out.`);
    if (parts.length) setConfirm(parts.join(" ")); else send();
  };
  const reload = () => {  // take the values someone else saved, and the version they carry
    setForm({ email: conflict.email, name: conflict.name, role: conflict.role, departments: conflict.activeDepartments.filter((d) => d !== "ALL"), active: conflict.active });
    setVersion(conflict.version); setConflict(null); setError(null);
  };

  const fieldError = (name) => (error?.field === name ? error.message : null);
  return (
    <Drawer title={adding ? "Add user" : `Edit ${member.name}`} onClose={onClose}>
      <form className="m-form" onSubmit={submit} noValidate>
        <Field id="mu-email" label="Email" error={fieldError("email")}>
          <input id="mu-email" type="email" value={form.email} onChange={(e) => set({ email: e.target.value })} readOnly={!adding} required />
        </Field>
        <Field id="mu-name" label="Name" error={fieldError("name")}>
          <input id="mu-name" type="text" value={form.name} onChange={(e) => set({ name: e.target.value })} required />
        </Field>
        <Field id="mu-role" label="Role" error={fieldError("role")}
          hint={member?.isYou ? "Your own role stays Management." : "Management sees every department and can manage users."}>
          <select id="mu-role" value={form.role} onChange={(e) => set({ role: e.target.value })} disabled={member?.isYou}>
            {data.roles.map((r) => <option key={r} value={r}>{ROLE_LABEL[r] ?? r}</option>)}
          </select>
        </Field>
        <div className="m-field">
          <MultiSelect label="Departments" allLabel={form.role === "management" ? "All departments" : "Choose departments"} noun="departments"
            value={form.departments} onChange={(v) => set({ departments: v })} options={deptOptions} wide />
          {fieldError("departments") && <p className="m-error" role="alert">{fieldError("departments")}</p>}
          {form.role === "management" && <small className="m-hint">A management user with no department sees all of them.</small>}
        </div>
        {!adding && (
          <div className="m-field m-field-row">
            <label htmlFor="mu-active">Active</label>
            <input id="mu-active" type="checkbox" role="switch" checked={form.active} disabled={member.isYou}
              onChange={(e) => set({ active: e.target.checked })} />
            {fieldError("active") && <p className="m-error" role="alert">{fieldError("active")}</p>}
          </div>
        )}
        {error && !error.field && <p className="m-error" role="alert">{error.message}</p>}
        {conflict && (
          <div className="m-conflict" role="alert">
            <p>Now saved: {conflict.name}, {ROLE_LABEL[conflict.role]}, {conflict.activeDepartments.map(label).join(", ") || "no department"},
              {conflict.active ? " active" : " inactive"}.</p>
            <button type="button" className="m-link" onClick={reload}>Use these values and try again</button>
          </div>
        )}
        {confirm && (
          <div className="m-confirm" role="alertdialog" aria-label="Confirm change">
            <p>{confirm}</p>
            <button type="button" className="m-export" onClick={send}>Yes, save</button>
            <button type="button" className="m-link" onClick={() => setConfirm(null)}>Go back</button>
          </div>
        )}
        {removing && (
          <div className="m-confirm is-danger" role="alertdialog" aria-label="Confirm remove user">
            <p>Remove {member.name} ({member.email})? They will be signed out and can no longer sign in. Their past changes stay
              in the history, and they can be added again later.</p>
            <button type="button" className="m-remove" onClick={remove} disabled={saving}>{saving ? "Removing…" : "Yes, remove user"}</button>
            <button type="button" className="m-link" onClick={() => setRemoving(false)}>Go back</button>
          </div>
        )}
        <div className="m-form-actions">
          <button type="submit" className="m-export" disabled={saving}>{saving ? "Saving…" : adding ? "Add user" : "Save changes"}</button>
          <button type="button" className="m-link" onClick={onClose}>Cancel</button>
          {!adding && !member.isYou && !member.managedOutside && (
            <button type="button" className="m-remove" disabled={saving || removing} onClick={() => { setConfirm(null); setRemoving(true); }}>Remove user</button>
          )}
        </div>
      </form>
    </Drawer>
  );
}

export default function UsersDepartmentsPage() {
  const { profile } = useAuth();
  const allowed = (profile?.capabilities ?? []).includes("manage-members");
  const [state, setState] = useState({ data: null, loading: allowed, error: null });
  const [q, setQ] = useState("");
  const [dept, setDept] = useState("");
  const [showOff, setShowOff] = useState(false);
  const [editing, setEditing] = useState(undefined); // undefined: closed, null: adding, member: editing
  const [flash, setFlash] = useState("");
  const phone = false;  // client, 28 Nov 2026: phones get the table too (scrolls both ways), not cards

  const load = useCallback(() => {
    setState((s) => ({ ...s, loading: true, error: null }));
    return api(BASE)
      .then((data) => setState({ data, loading: false, error: null }))
      .catch((error) => setState((s) => ({ ...s, loading: false, error })));
  }, []);
  useEffect(() => { if (allowed) load(); }, [allowed, load]);

  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (state.data?.members ?? []).filter((m) => (showOff || m.active)
      && (!needle || m.name.toLowerCase().includes(needle) || m.email.includes(needle))
      && (!dept || m.activeDepartments.includes(dept) || (dept === "ALL" && m.role === "management")));
  }, [state.data, q, dept, showOff]);

  if (!allowed) {
    return <div className="m-state" role="alert">You do not have access to Users & Departments. <Link to="/settings">Back to Settings</Link></div>;
  }
  const labelOf = (id) => (id === "ALL" ? "All departments" : state.data?.departments.find((d) => d.id === id)?.label ?? id);
  const saved = (out) => {
    setEditing(undefined);
    setFlash(out.note ?? `Saved. ${out.member.name}'s access is updated.`);
    load();
  };
  const removedUser = (out, member) => {
    setEditing(undefined);
    setFlash(`${member.name} was removed and can no longer sign in.${out.note ? ` ${out.note}` : ""}`);
    load();
  };

  return (
    <>
      <div className="m-intro">
        <MgmtHead icon="users" title="Users & Departments" description="Who can sign in, which departments they see, and their role. Changes apply straight away." />
        <p><Link to="/settings" className="m-link">← Settings</Link></p>
      </div>
      <PageState loading={state.loading && !state.data} error={state.error} onRetry={load}>
        {state.data && (
          <Card id="m-users" icon="users" title="Users" subtitle={`${state.data.members.length} in the member table`}
            action={<button type="button" className="m-export" onClick={() => setEditing(null)}><Icon name="plus" size={16} /> Add user</button>}>
            {flash && <p className="m-flash" role="status">{flash}</p>}
            <div className="m-users-tools">
              <input type="search" aria-label="Search users" placeholder="Search by name or email" value={q} onChange={(e) => setQ(e.target.value)} />
              <select aria-label="Filter by department" value={dept} onChange={(e) => setDept(e.target.value)}>
                <option value="">All departments</option>
                {state.data.departments.map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
              </select>
              <label className="m-check"><input type="checkbox" checked={showOff} onChange={(e) => setShowOff(e.target.checked)} /> Show inactive</label>
            </div>
            {phone && (
              <CardList label="Users" rows={rows} rowKey={(m) => m.email} title={(m) => ({ main: <>{m.name}{m.isYou && <small> (you)</small>}</>, sub: m.email, aria: m.name })}
                titleKeys={["name"]} keyKeys={["role", "status", "departments", "edit"]} empty="No users match."
                columns={[
                  { key: "role", label: "Role", cell: (m) => ROLE_LABEL[m.role] ?? m.role },
                  { key: "status", label: "Status", cell: (m) => <><Pill tone={m.active ? "green" : "slate"}>{m.active ? "Active" : "Inactive"}</Pill>{m.managedOutside && <small className="m-outside">Managed outside the directory</small>}</> },
                  { key: "departments", label: "Departments", cell: (m) => m.departments.map((d) => <span key={d.department} className={`m-chip${d.active ? "" : " is-off"}`}>{labelOf(d.department)}</span>) },
                  { key: "changed", label: "Last changed", cell: (m) => `${when(m.updatedAt)}${m.updatedBy ? ` · ${m.updatedBy}` : ""}` },
                  { key: "edit", label: "Edit", cell: (m) => <button type="button" className="m-link m-card-edit" disabled={m.managedOutside} aria-label={`Edit ${m.name}`} onClick={() => setEditing(m)}>Edit {m.name}</button> },
                ]} />
            )}
            {!phone && <UsersTable rows={rows} labelOf={labelOf} onEdit={setEditing} />}
          </Card>
        )}
      </PageState>
      {editing !== undefined && state.data && (
        <MemberForm member={editing} data={state.data} onClose={() => setEditing(undefined)} onSaved={saved} onRemoved={removedUser} />
      )}
    </>
  );
}
