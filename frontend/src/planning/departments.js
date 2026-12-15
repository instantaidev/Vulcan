// Which department a planning page shows, and what to show when it has no lines (backend: pages.context, planning.yaml data_note).

export const DEFAULT_NOTE = "No order lines for this department yet.";
export const NO_DEPARTMENTS_NOTE = "No departments are assigned to your account yet. Ask an administrator to add you.";

const SHEET_VIEWS = new Set(["opening-sheet", "sales-plan", "delays", "settings"]);

/**
 * The per-department sidebar: for the admin (all-departments) and for anyone who belongs to more than one department.
 * The second rule applies to the department sheets only: a persona with the overview, reports or customer pages keeps its
 * flat sidebar, because those pages have a department filter of their own.
 */
export const isByDepartment = (capabilities = [], divisions = [], views = null) =>
  capabilities.includes("all-departments") || (divisions.length > 1 && (views === null || views.every((v) => SHEET_VIEWS.has(v.id))));

/**
 * The department a page shows: `?division=`, or the only one the user has. `param` is what the URL asked for (send it to the API only then: a single-department user's scope already limits the data). `empty` is true when that department has no lines
 * (lineCount 0) or when the user has no department at all; `note` is the text for the empty state.
 */
export function departmentState(context, requested = "") {
  const divisions = context?.divisions ?? [];
  if (context && divisions.length === 0) return { division: "", param: requested, label: null, empty: true, note: NO_DEPARTMENTS_NOTE };
  const division = requested || (divisions.length === 1 ? divisions[0].id : "");
  const found = divisions.find((d) => d.id === division);
  const empty = Boolean(found) && found.lineCount === 0;
  return { division, param: requested, label: found?.label ?? null, empty, note: empty ? found.dataNote || DEFAULT_NOTE : null };
}
