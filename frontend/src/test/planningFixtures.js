// Backend-shaped payloads for the planning pages (see backend/app/planning/pages.py and models.to_dict).
import { fakeServer, LOCAL_CONFIG } from "./fakeServer.js";

// Every planning page, as in the catalog (backend/app/personas_catalog.py). Used as a persona that has them all.
export const PLANNING_VIEWS = [
  { id: "opening-sheet", label: "Sales Summary", path: "/planning/sales-summary", entity: "sales-plan", kind: "dashboard", group: null, icon: "dashboard", status: "active" },
  { id: "sales-plan", label: "Planning Week update", path: "/planning/sales-plan", entity: "sales-plan", kind: "table", group: null, icon: "calendar", status: "active" },
  { id: "delays", label: "Delay", path: "/planning/delays", entity: "sales-plan", kind: "dashboard", group: null, icon: "alert", status: "active" },
  { id: "plan-overview", label: "Sales Overview", path: "/planning/sales-overview", entity: "sales-plan", kind: "dashboard", group: null, icon: "dashboard", status: "active" },
  { id: "reports", label: "Reports", path: "/planning/reports", entity: "sales-plan", kind: "dashboard", group: null, icon: "report", status: "active" },
  { id: "customer-delays", label: "Customer delays", path: "/planning/customer-delays", entity: "sales-plan", kind: "dashboard", group: null, icon: "clock", status: "active" },
];
// The department personas: the three sheets of the client's spreadsheet.
export const SHEET_VIEWS = PLANNING_VIEWS.slice(0, 3);
/** Management-audience planning roles (department-admin) have no Sales Summary since 10 Dec 2026: Planning Week, Delay. */
export const MGMT_SHEET_VIEWS = PLANNING_VIEWS.slice(1, 3);

export const planner = (over = {}) => ({
  id: "mmp-planner", name: "Anita Desai", role: "MMP Planner", initials: "AD", description: "d", home: "/planning/sales-overview",
  scopeLabel: "MMP", entities: ["sales-plan"], tools: [], capabilities: ["plan-edit", "delay-edit", "email-reports"], audience: "management", // the first design; see employeePlanner
  dataSource: "simulated", views: PLANNING_VIEWS, ...over,
});

/** The Employee portal: the MMP planner with its three sheets and Settings (audience employee gets the second design). */
export const SETTINGS_VIEW = { id: "settings", label: "Settings", path: "/settings", entity: "sales-plan", kind: "page", group: null, icon: "settings", status: "active" };
export const employeePlanner = (over = {}) => planner({ audience: "employee", home: "/planning/sales-summary", views: [...SHEET_VIEWS, SETTINGS_VIEW],
  fullName: "Mitul Planner", email: "mitul@vulcan.com", designation: null, memberSince: "2025-01-15", organisation: "Vulcan Technologies", location: null, ...over });

/** The MMP planner as configured: three sheets, home Sales Summary. */
export const sheetPlanner = (over = {}) => planner({ home: "/planning/sales-plan", views: MGMT_SHEET_VIEWS, ...over });

/** The admin: every department, each with the three sheets. */
export const admin = () => planner({ id: "department-admin", name: "Meera Kapoor", role: "Admin", scopeLabel: "All departments",
  capabilities: ["all-departments", "email-reports"], audience: "management", home: "/planning/sales-plan", views: MGMT_SHEET_VIEWS });

export const head = () => planner({ id: "department-admin", name: "Meera Kapoor", role: "Sales Head", scopeLabel: "All divisions", capabilities: ["email-reports"], audience: "management" });

const statuses = [
  { id: "planned", label: "PLANNED", tone: "slate" }, { id: "design", label: "DESIGN", tone: "indigo" }, { id: "mkt-approval", label: "MKT APPROVAL", tone: "yellow" },
  { id: "qa-review", label: "QA REVIEW", tone: "purple" }, { id: "in-production", label: "IN PRODUCTION", tone: "green" }, { id: "ready", label: "READY", tone: "green" },
  { id: "hold", label: "HOLD", tone: "red" }, { id: "dispatched", label: "DISPATCHED", tone: "green", system: true },
];

export const context = (over = {}) => ({
  source: "simulated", asOf: "2026-09-24", asOfPinned: true, currentFy: 2026,
  fyList: [{ fy: 2026, label: "FY 26-27" }, { fy: 2025, label: "FY 25-26" }],
  currentWeek: { fy: 2026, week: 26, label: "W26", start: "2026-09-23", end: "2026-09-29", range: "23 Sep — 29 Sep" },
  months: {
    2026: ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"].map((label, i) => {
      const ym = i < 9 ? `2026-${String(i + 4).padStart(2, "0")}` : `2027-${String(i - 8).padStart(2, "0")}`;
      return { month: ym, label, frozen: ym <= "2026-09" };
    }),
    2025: ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"].map((label, i) => ({
      month: i < 9 ? `2025-${String(i + 4).padStart(2, "0")}` : `2026-${String(i - 8).padStart(2, "0")}`, label, frozen: true })),
  },
  frozen: {}, frozenThrough: "2026-09", frozenThroughLabel: "Sep 26 and earlier frozen",
  divisions: [{ id: "MMP", label: "MMP" }, { id: "GEARS", label: "Gears" }],
  customers: [{ id: "C-1001", name: "MPP Industries", division: "MMP" }, { id: "C-2001", name: "Siemens Energy", division: "GEARS" }],
  statuses, categories: [{ id: "design", label: "Design" }, { id: "raw-material", label: "Raw Material" }],
  reasons: [{ id: "design-hold", label: "Design hold", category: "design", counts: true }, { id: "raw-material", label: "Raw material", category: "raw-material", counts: true },
            { id: "customer-clearance", label: "Waiting for Customer clearance", category: "external", counts: false }],
  graceWeeks: 1, dispatchTag: "SL10", capabilities: ["plan-edit", "delay-edit", "email-reports"],
  notifications: { openDelaysWithoutReason: 4 }, sourceInfo: { source: "simulated", syncedAt: null, asOfPinned: true }, unavailableFields: [],
  ...over,
});

export const line = (over = {}) => ({
  lineId: "45000982/010/1", salesOrder: "45000982", item: "010", scheduleLine: "1", customerId: "C-1001", customerName: "MPP Industries", division: "MMP",
  designNo: "DSN-2490-A", repeat: "R", material: "M1", product: "Insulated Panel V2", qty: 1200, unit: "Sq Ft", unitPrice: 1875, value: 2250000, currency: "INR",
  customerDeliveryDate: "2026-10-09", dispatchDate: null, sapStatus: "A", plannedFy: 2026, plannedWeek: 28, plannedWeekLabel: "W28",
  plannedWeekStart: "2026-10-07", plannedWeekEnd: "2026-10-13", plannedMonth: "2026-10", status: "in-production", statusLabel: "IN PRODUCTION",
  sapStatusLabel: "Shopfloor", remarks: "Critical batch", delayReason: null, delayReasonLabel: null, delayCategory: null, delayRemarks: "", communicatedWeek: null,
  communicatedFy: null, version: 0, updatedBy: null, updatedAt: null, dispatched: false, lateByWeeks: -2.7, isDelayed: false, withinGrace: false,
  countedDelay: false, notCounted: null, overdue: false, locked: false, customerSlipWeeks: 0, unavailableFields: [], ...over,
});

export const lines = () => ({
  source: "simulated", asOf: "2026-09-24", asOfPinned: true, page: 1, pageSize: 25, total: 3, unavailableFields: [],
  summary: { lines: 3, value: 5_520_000, overdue: 1, complete: 0 },
  items: [
    line(),
    line({ lineId: "45001004/020/1", salesOrder: "45001004", item: "020", customerName: "ISS Global Ltd", designNo: "DSN-3112-X", repeat: "N", product: "Structural Beam S1", qty: 450,
           unit: "Meters", value: 1_820_000, plannedWeek: 29, plannedWeekLabel: "W29", status: "design", statusLabel: "DESIGN", remarks: "" }),
    line({ lineId: "45000100/010/1", salesOrder: "45000100", item: "010", customerName: "FAB Eng. Works", designNo: "DSN-1", repeat: "R", product: "Standard Joint P4", qty: 3000, unit: "Units",
           value: 1_450_000, plannedWeek: 24, plannedWeekLabel: "W24", status: "in-production", statusLabel: "IN PRODUCTION", locked: true, overdue: true, remarks: "Late" }),
  ],
});

export const overview = () => ({
  source: "simulated", asOf: "2026-09-24", asOfPinned: true, fy: 2026, fyLabel: "FY 26-27", filters: { division: "", customer: "", from: "2026-10" },
  cards: {
    quarterTarget: { quarter: 2, label: "Q2", plan: 151_600_000, dispatched: 109_800_000, progress: 72.4 },
    totalPlan: { value: 459_400_000, label: "Fiscal Year 2026-2027" },
    dispatchedYtd: { value: 217_700_000, yoyPercent: 12.4 },
    deadlinesRisk: { count: 21, value: 40_473_698 },
  },
  rolling: {
    months: [{ month: "2026-10", label: "OCT 26" }, { month: "2026-11", label: "NOV 26" }, { month: "2026-12", label: "DEC 26" }],
    rows: [
      { kind: "subtotal", division: "MMP", customer: "Division Subtotal", months: [58_400_000, 61_200_000, 49_500_000], total: 169_100_000 },
      { kind: "customer", division: "MMP", customer: "Tata Steel Limited", months: [21_000_000, 24_500_000, 18_000_000], total: 63_500_000 },
    ],
    grandTotal: { months: [58_400_000, 61_200_000, 49_500_000], total: 169_100_000 },
  },
  deadlines: [
    { week: "W26", customer: "Tata Steel Limited", soLine: "SO-48292/1", lineId: "SO-48292/1/1", status: { id: "in-production", label: "IN PRODUCTION", tone: "green" }, overdue: false, value: 4_500_000 },
    { week: "W26", customer: "JSW Steel", soLine: "SO-48310/4", lineId: "SO-48310/4/1", status: { id: "hold", label: "HOLD", tone: "red" }, overdue: false, value: 8_200_000 },
  ],
  deadlinesTotal: 21,
  quarters: [
    { quarter: 1, label: "Q1", plan: 108_000_000, dispatched: 107_900_000, efficiency: 98.9, frozen: true },
    { quarter: 2, label: "Q2", plan: 151_600_000, dispatched: 109_800_000, efficiency: 72.2, frozen: true },
    { quarter: 3, label: "Q3", plan: 122_500_000, dispatched: 0, efficiency: 0, frozen: false },
    { quarter: 4, label: "Q4", plan: 77_300_000, dispatched: 0, efficiency: 0, frozen: false },
  ],
  fyPlanTotal: 459_400_000, currency: "INR", unavailableFields: [],
});

const delayLine = (over) => line({ isDelayed: true, countedDelay: true, overdue: true, locked: true, lateByWeeks: 3, plannedWeekLabel: "W23", plannedWeek: 23, plannedWeekEnd: "2026-09-08",
  sapStatusLabel: "Shopfloor", ...over });

export const delays = () => ({
  source: "simulated", asOf: "2026-09-24", asOfPinned: true, fy: 2026, month: null, currentWeek: "W26", windowLabel: "W1-W26", graceWeeks: 1,
  kpis: { openDelays: 4, dispatchedLate: 11, averageDelay: 4.7, topReason: { category: "design", label: "Design", rising: true } },
  distribution: [{ category: "raw-material", label: "Raw Material", count: 6, share: 30 }, { category: "design", label: "Design", count: 14, share: 70 }],
  items: [
    delayLine({ lineId: "SO-4812/10/1", salesOrder: "SO-4812", item: "10", customerName: "Siemens Energy", designNo: "D-882-X9", delayReason: "design-hold", delayReasonLabel: "Design hold",
                remarks: "Customer changed specs", communicatedWeek: "W25" }),
    delayLine({ lineId: "SO-5011/10/1", salesOrder: "SO-5011", item: "10", customerName: "Mitsubishi", designNo: "M-901-A1", dispatched: true, dispatchDate: "2026-09-18", status: "dispatched",
                statusLabel: "DISPATCHED", sapStatusLabel: "Shipped", lateByWeeks: 0.7, countedDelay: false, notCounted: "Not counted (within 1 week)", plannedWeekEnd: "2026-09-13" }),
    delayLine({ lineId: "SO-4905/01/1", salesOrder: "SO-4905", item: "01", customerName: "GE Power", designNo: "G-720-Y2", delayReason: null, lateByWeeks: 4 }),
  ],
  page: 1, pageSize: 25, total: 3, unavailableFields: [],
});

export const customerDelays = () => ({
  source: "simulated", asOf: "2026-09-24", asOfPinned: true, fy: 2026, filters: { division: null, customer: null }, selected: null, selectedName: null,
  kpis: { openDelays: 12, valueAtRisk: 21_700_000, dispatchedLate: 25, delayRate: 28.2, salesOrders: 116 },
  customers: [
    { customerId: "C-4002", customer: "L&T Ltd (Power)", division: "MMP", divisionId: "MMP", sos: 34, salesPlan: 28_800_000, dispatched: 15_600_000, openDelays: 5, valueAtRisk: 13_200_000, lateDispatches: 12, topReason: "Design", topReasonId: "design" },
    { customerId: "C-3002", customer: "TMEIC India", division: "Gears", divisionId: "GEARS", sos: 18, salesPlan: 8_910_000, dispatched: 6_500_000, openDelays: 3, valueAtRisk: 2_410_000, lateDispatches: 6, topReason: "Raw Material", topReasonId: "raw-material" },
    { customerId: "C-4004", customer: "Customer D", division: "MMP", divisionId: "MMP", sos: 9, salesPlan: 1_520_000, dispatched: 1_520_000, openDelays: 0, valueAtRisk: 0, lateDispatches: 1, topReason: null, topReasonId: null },
  ],
  oldest: [
    { lineId: "SO-2023-994/10/1", soLine: "SO-2023-994/10", plannedWeek: "W2", plannedMonth: "Apr", lateByWeeks: 24, reason: "Design change", status: { id: "hold", label: "HOLD", tone: "red" }, value: 1_840_000 },
    { lineId: "SO-2023-014/01/1", soLine: "SO-2023-014/01", plannedWeek: "W26", plannedMonth: "Sep", lateByWeeks: 0, reason: null, status: { id: "ready", label: "READY", tone: "green" }, value: 1_580_000 },
  ],
  reasons: [{ category: "design", label: "Design", count: 8 }, { category: "raw-material", label: "Raw Material", count: 10 }], currency: "INR",
});

export const opening = () => ({
  source: "simulated", asOf: "2026-09-24", asOfPinned: true, fy: 2026, fyLabel: "FY 26-27", division: null, currentMonth: "2026-09",
  months: [["2026-09", "Sep", 62_516_000], ["2026-10", "Oct", 57_151_766], ["2026-11", "Nov", 36_026_080], ["2026-12", "Dec", 29_321_979],
    ["2027-01", "Jan", 30_000_000], ["2027-02", "Feb", 25_000_000], ["2027-03", "Mar", 22_300_000]].map(([month, label, value]) => ({ month, label, value })),
  quarters: [[1, "April - May - June", 108_000_000], [2, "July - Aug - Sep", 151_600_000], [3, "Oct - Nov - Dec", 122_500_000], [4, "Jan - Feb - March", 77_300_000]]
    .map(([quarter, months, value]) => ({ quarter, label: `Q${quarter}`, months, value })),
  totalSalesTillDate: 217_700_000, totalPendingSales: 238_150_000,
  frozenTargetCurrent: { month: "2026-09", label: "Sep 26", value: 62_516_000, frozen: true, freezesOn: "2026-08-28" },
  frozenTargetNext: { month: "2026-10", label: "Oct 26", value: null, frozen: false, freezesOn: "2026-09-28" },
  delayOrders: 7,
  efficiency: ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"].map((label, i) => {
    const month = i < 9 ? `2026-${String(i + 4).padStart(2, "0")}` : `2027-${String(i - 8).padStart(2, "0")}`;
    const frozen = month <= "2026-09";
    return { month, label, frozen, value: frozen ? [98, 99, 100, 90, 80, 40][i] : null };
  }),
  currency: "INR", unavailableFields: [],
});

export const reports = () => ({
  source: "simulated", asOf: "2026-09-24", asOfPinned: true, month: "2026-09", monthLabel: "Sep 26", filters: { customer: null, from: "2026-10" },
  note: "Simulated data for demonstration, as of 24 Sep 2026", connector: "SIMULATED DATA", generatedAt: "2026-09-24T09:42:00+00:00",
  rolling: { title: "Oct 26 - Dec 26", rows: [
    { month: "2026-10", label: "October 2026", lines: 82, planValue: 57_151_766, dispatched: null },
    { month: "2026-11", label: "November 2026", lines: 60, planValue: 36_026_080, dispatched: null },
    { month: "2026-12", label: "December 2026", lines: 52, planValue: 29_321_979, dispatched: null } ],
    total: { lines: 194, planValue: 122_499_825, dispatched: 0 } },
  fixed: { month: "2026-09", frozen: true, freezeNote: null, total: 62_516_000, weeks: [
    { week: "W23", plan: 8_906_301, dispatched: 6_279_824, overdue: 2_626_476, current: false },
    { week: "W26", plan: 19_891_096, dispatched: 7_191_096, overdue: 0, current: true },
    { week: "W27", plan: 15_044_914, dispatched: 0, overdue: 0, current: false } ] },
  cards: { totalValueQuarter: { quarter: "Q2", value: 151_600_090, fyTarget: 459_399_928 }, dispatchedQuarter: { value: 109_800_117, achievementPercent: 72.4 },
           pendingPlan: { value: 227_741_139 }, overdue: { value: 22_054_091 } },
  weekly: [{ week: "W26", weekIndex: 1, fy: 2026, weekNo: 26, current: true, value: 4_800_000 }, { week: "W27", weekIndex: 2, fy: 2026, weekNo: 27, current: false, value: 2_200_000 }],
  currency: "INR", unavailableFields: [],
});

/** A fake backend for a signed-in planning persona. `extra` overrides or adds routes. */
export function planningBackend(profile = planner(), extra = {}) {
  return fakeServer({
    "GET /api/auth/config": { ...LOCAL_CONFIG, audiences: ["employee", "management"],
      dataSources: [{ id: "simulated", label: "Simulated data", enabled: true }, { id: "sap", label: "SAP connector", enabled: true }], defaultDataSource: "simulated" },
    "GET /api/auth/session": profile,
    "POST /api/auth/logout": { status: 204 },
    "GET /api/health": { ok: true, mode: "simulated" },
    "GET /api/live/status": { enabled: false },
    // As for the real backend: a department persona's context lists only their department; "All ..." personas see both.
    "GET /api/planning/context": context({ capabilities: profile.capabilities, ...(/^All/.test(profile.scopeLabel ?? "") ? {} : { divisions: [{ id: "MMP", label: "MMP", dataNote: null, lineCount: 5 }] }) }),
    "GET /api/planning/overview": overview(),
    "GET /api/planning/opening": opening(),
    "GET /api/planning/lines": lines(),
    "GET /api/planning/delays": delays(),
    "GET /api/planning/delays/by-customer": customerDelays(),
    "GET /api/planning/reports": reports(),
    ...extra,
  });
}

/** The MMP planner's backend: as for the real persona, the context lists only their department. */
export const mmpBackend = (extra = {}) => planningBackend(sheetPlanner(), {
  "GET /api/planning/context": context({ capabilities: sheetPlanner().capabilities, divisions: [{ id: "MMP", label: "MMP" }] }),
  ...extra,
});
