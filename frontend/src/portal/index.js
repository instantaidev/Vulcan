// Parts shared by the Employee and Management portals (design D2 of management-portal-redesign). They are defined in
// src/employee and exported from here so both portals import one copy; the Employee portal's own imports are unchanged.
export { SyncPill, EmpHead } from "../employee/EmployeeShell.jsx";
export { DonutRing, BarPairs, HBarList, COLORS, shortInr, niceScale } from "../employee/components/charts.jsx";
export { svg } from "../employee/assets.js";
